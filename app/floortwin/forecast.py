"""Hourly outdoor temperature and PV forecasts, turned into model inputs."""

from __future__ import annotations

import json
import logging
import math
import os
import time
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional, Sequence

import numpy as np

from . import config, solar, sunestimate
from . import model as tn
from .observer import Measurement, disturbance_series

LOGGER = logging.getLogger(__name__)
_WEATHER_CACHE: Dict[str, Any] = {"t": 0.0, "values": [], "points": [], "humidity": [], "wind": [], "sky": [], "cond": []}
WEATHER_CACHE_S = 30 * 60
WEATHER_RETRY_S = 5 * 60    # 0.133.1: a weather service that does not answer is asked again only after this time
_TRIED: Dict[str, Any] = {"t": 0.0, "ha": None}       # the last attempt without an answer
WEATHER_HOURS = 48          # always fetch the longest horizon (load forecast)

# Outdoor forecast bias (0.27.0).  The legacy add-on shifted every forecast hour by the full
# current difference "measured − forecast now".  Here the difference is split: a lasting part
# (sensor location, slow EWMA) applies to all hours, the rest fades with
# ``outdoor_forecast_bias_decay_hours`` (owner's log 2026-12-02/03: forecast 0.45 K too warm
# at +1…+3 h, gone at +6 h).
BIAS_FILE = "outdoor_bias.json"
BIAS_LONG_TAU_H = 48.0       # lasting offset learned over about two days
BIAS_NOW_TAU_H = 20.0 / 60   # the current error smoothed over ~20 min (sensor noise)
BIAS_MAX_K = 5.0             # never shift more than this
BIAS_MAX_GAP_H = 1.0         # longer gaps count as one hour
_BIAS: Dict[str, Any] = {}


def _bias_path() -> str:
    from . import fit
    return os.path.join(fit.data_dir(), BIAS_FILE)


def bias_state() -> Dict[str, Any]:
    if not _BIAS:
        try:
            with open(_bias_path(), encoding="utf-8") as fh:
                _BIAS.update(json.load(fh))
        except (OSError, ValueError):
            pass
        _BIAS.setdefault("long_k", 0.0)
        _BIAS.setdefault("now_k", 0.0)
    # 0.108.2: the error belongs to one sensor and one weather service – with another it starts again
    source = [str(config.OUTDOOR_TEMP_ENTITY or ""), str(config.OPENWEATHERMAP_TEMP_ENTITY or "")]
    if _BIAS.get("source") not in (None, source):
        LOGGER.info("Outdoor forecast: another sensor or weather service – its error is learned again")
        _BIAS.clear()
        _BIAS.update(long_k=0.0, now_k=0.0)
    _BIAS["source"] = source
    return _BIAS


def _untimed(now: Optional[float] = None) -> List[float]:
    """The forecast of a service without timestamps from the next hour on; hours gone by since it came are dropped."""
    age_h = ((time.time() if now is None else now) - float(_WEATHER_CACHE["t"])) / 3600.0
    return list(_WEATHER_CACHE["values"][max(0, int(age_h)):])


def _forecast_at(ts: float) -> Optional[float]:
    points = _WEATHER_CACHE.get("points") or []
    if not points or ts > max(t for t, _ in points) + 3600.0:      # an old forecast says nothing about now
        return None
    xs = np.array([t for t, _ in points], dtype=float)
    ys = np.array([v for _, v in points], dtype=float)
    order = np.argsort(xs)
    return float(np.interp(ts, xs[order], ys[order]))


def update_bias(measured: Optional[float], now: Optional[datetime] = None) -> Optional[Dict[str, Any]]:
    """Book the current error "measured − forecast now" (once per control cycle)."""
    ts = (now or datetime.now(timezone.utc)).timestamp()
    fc = _forecast_at(ts)
    if measured is None or fc is None:
        return None
    st = bias_state()
    err = float(measured) - fc
    last = st.get("t")
    dt = BIAS_MAX_GAP_H if last is None else min(BIAS_MAX_GAP_H, max(0.0, (ts - float(last)) / 3600.0))
    if last is None:
        st["now_k"] = err
        st["long_k"] = 0.0
    else:
        st["now_k"] += (err - st["now_k"]) * (1.0 - math.exp(-dt / BIAS_NOW_TAU_H))
        st["long_k"] += (st["now_k"] - st["long_k"]) * (1.0 - math.exp(-dt / BIAS_LONG_TAU_H))
        # 0.91.0: spread of the error around its lasting part (for the plan's reserve)
        st["var_k2"] = float(st.get("var_k2", 0.0)) + ((st["now_k"] - st["long_k"]) ** 2 - float(st.get("var_k2", 0.0))) \
            * (1.0 - math.exp(-dt / BIAS_LONG_TAU_H))
    st.update(t=ts, err_k=round(err, 3), forecast_now=round(fc, 2), measured=float(measured))
    try:
        os.makedirs(os.path.dirname(_bias_path()), exist_ok=True)
        with open(_bias_path() + ".tmp", "w", encoding="utf-8") as fh:
            json.dump(st, fh)
        os.replace(_bias_path() + ".tmp", _bias_path())
    except OSError:
        LOGGER.debug("Outdoor bias not saved", exc_info=True)
    return {"error_k": round(err, 2), "now_k": round(st["now_k"], 2), "lasting_k": round(st["long_k"], 2)}


def sigma_k() -> float:
    """0.91.0: spread (K, root of the smoothed squared error around the lasting part) of the outdoor
    forecast error; 0 while nothing is known."""
    st = bias_state()
    return max(0.0, min(BIAS_MAX_K, math.sqrt(max(0.0, float(st.get("var_k2", 0.0))))))


def bias_k(h: float, now_ts: Optional[float] = None) -> float:
    """Correction for forecast hour ``h`` (0 when switched off or unknown).

    0.108.2: with ``now_ts`` the error of the moment also fades while the outdoor sensor is missing."""
    if not config.OUTDOOR_FORECAST_BIAS_CORRECTION:
        return 0.0
    st = bias_state()
    if st.get("t") is None:
        return 0.0
    if now_ts is not None:
        h += max(0.0, (now_ts - float(st["t"])) / 3600.0 - BIAS_MAX_GAP_H)
    tau = max(0.1, float(config.OUTDOOR_FORECAST_BIAS_DECAY_HOURS))
    lasting = float(st["long_k"])
    corr = lasting + (float(st["now_k"]) - lasting) * math.exp(-h / tau)
    return max(-BIAS_MAX_K, min(BIAS_MAX_K, corr))


def weather_known(now: datetime, hours: float = 18.0) -> bool:
    """Does the weather forecast of the last request reach ``hours`` ahead?  Without one :func:`outdoor_hourly` repeats the value now."""
    points = _WEATHER_CACHE.get("points") or []
    if points:
        return max(t for t, _ in points) >= now.timestamp() + hours * 3600.0
    return len(_untimed()) >= hours


def pv_known(states: Dict[str, Any], now: datetime, hours: float = 12.0) -> bool:
    """Does the PV forecast reach ``hours`` ahead (0.138.0)?  Beyond its end :func:`pv_hourly_w` counts no sun."""
    series = _pv_series(states)
    return bool(series) and max(series).timestamp() >= now.timestamp() + hours * 3600.0


def outdoor_hourly(ha: Any, n: int, now_value: Optional[float],
                   now: Optional[datetime] = None) -> List[float]:
    """[now, +1 h, ..., +n h] outdoor temperatures (forecast, gaps filled).

    With timestamps (``get_hourly_forecast_points``) the forecast is interpolated
    to now + h, whatever hour the weather entity starts with and however old the
    cache is.  Without timestamps the entries are taken as +1 h, +2 h, ...
    """
    weather = str(config.OPENWEATHERMAP_TEMP_ENTITY or "")
    if _WEATHER_CACHE.get("entity") not in (None, weather):          # 0.108.2: another weather service
        _WEATHER_CACHE.update(t=0.0, values=[], points=[], humidity=[], wind=[], sky=[], cond=[], entity=None)
    old = not 0.0 <= time.time() - _WEATHER_CACHE["t"] <= WEATHER_CACHE_S or not (_WEATHER_CACHE["values"] or _WEATHER_CACHE["points"])
    # 0.133.1: a cycle asks several times; without this each of them waited for the time-out of every request
    waiting = _TRIED["ha"] is ha and 0.0 <= time.time() - _TRIED["t"] < WEATHER_RETRY_S
    if old and not waiting:
        points, values = [], []
        try:
            if hasattr(ha, "get_hourly_forecast_points"):
                points = ha.get_hourly_forecast_points(config.OPENWEATHERMAP_TEMP_ENTITY,
                                                       max(n, WEATHER_HOURS) + 2)
            if not points or any(t is None for t, _ in points):
                values = ha.get_hourly_forecast(config.OPENWEATHERMAP_TEMP_ENTITY, max(n, WEATHER_HOURS))
                points = []
        except Exception:
            LOGGER.debug("Weather forecast failed", exc_info=True)
        got = bool(points or values)
        _TRIED.update(t=0.0 if got else time.time(), ha=None if got else ha)
        humidity = []
        try:                                          # 0.28.0: humidity for the defrost profile
            if got and hasattr(ha, "get_hourly_forecast_humidity"):
                humidity = ha.get_hourly_forecast_humidity(config.OPENWEATHERMAP_TEMP_ENTITY,
                                                           max(n, WEATHER_HOURS) + 2) or []
        except Exception:
            LOGGER.debug("Humidity forecast failed", exc_info=True)
        wind_pts = []
        try:                                          # 0.76.0: wind for the wind heat loss
            from . import wind
            if got and wind.configured() and hasattr(ha, "get_hourly_forecast_wind"):
                wind_pts = ha.get_hourly_forecast_wind(config.OPENWEATHERMAP_TEMP_ENTITY,
                                                       max(n, WEATHER_HOURS) + 2) or []
        except Exception:
            LOGGER.debug("Wind forecast failed", exc_info=True)
        sky: List[Any] = []
        cond: List[Any] = []
        try:                                          # 0.106.0: clouds for the sun without a PV sensor
            from . import snowpv
            if got and (solar.estimated() or snowpv.enabled()) and hasattr(ha, "get_hourly_forecast_sky"):
                hourly = ha.get_hourly_forecast_sky(config.OPENWEATHERMAP_TEMP_ENTITY, max(n, WEATHER_HOURS) + 2) or []
                cond = [(t, what) for t, what, _ in hourly]                     # 0.141.0: snow
                if solar.estimated():
                    sky = [(t, k) for t, what, cover in hourly if (k := sunestimate.from_weather(what, cover)) is not None]
        except Exception:
            LOGGER.debug("Cloud forecast failed", exc_info=True)
        if got:
            _WEATHER_CACHE.update(t=time.time(), values=values, points=points, humidity=humidity, wind=wind_pts,
                                  sky=sky, cond=cond, entity=weather)
    now_ts = (now or datetime.now(timezone.utc)).timestamp()
    points = _WEATHER_CACHE.get("points") or []
    if points and max(t for t, _ in points) < now_ts:        # 0.133.1: all of it is over – the value now holds instead
        fc = []
    elif points:
        xs = np.array([t for t, _ in points], dtype=float)
        ys = np.array([v for _, v in points], dtype=float)
        order = np.argsort(xs)
        xs, ys = xs[order], ys[order]
        fc = [float(np.interp(now_ts + h * 3600.0, xs, ys)) + bias_k(h, now_ts) for h in range(1, n + 1)]
    else:
        fc = _untimed()[:n]
    first = now_value if now_value is not None else (fc[0] if fc else 5.0)
    out = [first] + fc
    while len(out) < n + 1:
        out.append(out[-1])
    return out


def conditions() -> List[Any]:
    """Weather condition per hour of the forecast in the cache: (epoch seconds, condition) (0.141.0)."""
    return list(_WEATHER_CACHE.get("cond") or [])


def outdoor_now(ha: Any, now: Optional[datetime] = None) -> Optional[float]:
    """Outdoor temperature now from the weather forecast, None without a forecast (0.56.0).

    Used when the outdoor sensor is missing; unlike :func:`outdoor_hourly` it never falls back
    to a fixed value, so a missing outdoor temperature stays visible.

    0.108.2: the forecast for *now* with the learned correction.  Before, it was the one for +1 h, and the
    correction learned from it in turn: up to 5 K off after some hours of a morning."""
    try:
        first = outdoor_hourly(ha, 1, None, now)[0]
    except Exception:
        LOGGER.debug("Weather forecast for the outdoor temperature failed", exc_info=True)
        return None
    if not _WEATHER_CACHE.get("points"):
        return float(first) if _untimed() else None
    ts = (now or datetime.now(timezone.utc)).timestamp()
    at = _forecast_at(ts)
    return None if at is None else at + bias_k(0.0, ts)


def wind_steps(n: int, now_ms: Optional[float], now: Optional[datetime] = None) -> Optional[np.ndarray]:
    """Wind [m/s] per 10-min step from now: the measured value fades into the cached forecast
    over the first 3 hours; None without either (0.76.0)."""
    t0 = (now or datetime.now(timezone.utc)).timestamp()
    pts = _WEATHER_CACHE.get("wind") or []
    if pts and max(t for t, _ in pts) < t0:                  # 0.133.1: an old forecast, all of it is over
        pts = []
    if not pts and now_ms is None:
        return None
    ts = t0 + np.arange(n) * tn.STEP_H * 3600.0
    if pts:
        xs = np.array([t for t, _ in pts], dtype=float)
        ys = np.array([v for _, v in pts], dtype=float)
        order = np.argsort(xs)
        fc = np.interp(ts, xs[order], ys[order])
    else:
        fc = np.full(n, float(now_ms))
    if now_ms is not None:
        w = np.clip(1.0 - (ts - t0) / (3 * 3600.0), 0.0, 1.0)
        fc = w * float(now_ms) + (1.0 - w) * fc
    return np.maximum(0.0, fc)


def humidity_hourly(n: int, now: Optional[datetime] = None) -> List[Optional[float]]:
    """[now, +1 h, ..., +n h] relative humidity from the cached weather forecast (None = unknown)."""
    pts = _WEATHER_CACHE.get("humidity") or []
    if not pts:
        return [None] * (n + 1)
    xs = np.array([t for t, _ in pts], dtype=float)
    ys = np.array([v for _, v in pts], dtype=float)
    order = np.argsort(xs)
    now_ts = (now or datetime.now(timezone.utc)).timestamp()
    return [float(np.interp(now_ts + h * 3600.0, xs[order], ys[order])) for h in range(n + 1)]


def _pv_series(states: Dict[str, Any], raw: bool = False, sun: bool = False) -> Dict[datetime, float]:
    """PV forecast [W] by time: moved by the learned shift (0.80.0) and, unless ``raw``, scaled by
    the learned factor of its local clock hour (0.96.0, :mod:`floortwin.pvprofile`).

    Electricity; ``sun`` (0.141.0): what the sun would make of it without snow on the modules, for the sun's heat."""
    from . import pvforecast, pvprofile, pvshift, snowpv         # 0.80.0: the forecast acts early (learned)
    series: Dict[datetime, float] = {}
    if pvforecast.enabled():                             # 0.103.0: more formats, several sensors
        points: Any = pvforecast.series(states)
    else:
        entity = config.PV_FORECAST_ENTITY
        st = states.get(entity) if entity and states else None
        points = (st or {}).get("attributes", {}).get("watts") if st else None
    if not isinstance(points, dict) or not points:
        return series
    shift = timedelta(minutes=pvshift.shift_min())
    snow = not raw and not sun and snowpv.any_ahead()
    fac = None if raw or not pvprofile.enabled() else pvprofile.factor_at
    for at, w in points.items():
        try:
            ts = at if isinstance(at, datetime) else datetime.fromisoformat(str(at))
            if ts.tzinfo is None:
                ts = ts.replace(tzinfo=timezone.utc)
            t = ts.astimezone(timezone.utc) + shift
            series[t] = float(w) * (fac(t) if fac else 1.0) * (snowpv.factor(t.timestamp()) if snow else 1.0)
        except (TypeError, ValueError):
            continue
    return series


def pv_hourly_w(states: Dict[str, Any], n: int, now: Optional[datetime] = None,
                raw: bool = False, sun: bool = False) -> List[float]:
    """Electrical PV forecast [W] at +1 h ... +n h (linear interpolation); ``raw``: without the
    hourly correction (0.96.0); ``sun``: see :func:`_pv_series`."""
    series = _pv_series(states, raw=raw, sun=sun)
    if not series:
        return []
    now = now or datetime.now(timezone.utc)
    times = sorted(series)
    xs = np.array([t.timestamp() for t in times])
    ys = np.array([series[t] for t in times])
    out = []
    for h in range(1, n + 1):
        t = (now + timedelta(hours=h)).timestamp()
        out.append(float(np.interp(t, xs, ys, left=ys[0], right=0.0)) if t <= xs[-1] + 3600 else 0.0)
    return out


def pv_at(states: Dict[str, Any], ts: float) -> Optional[float]:
    """The PV forecast [W] for this moment without snow on the modules; None without one (0.141.0)."""
    series = _pv_series(states, sun=True)
    times = sorted(series)
    if not times or not times[0].timestamp() - 3600.0 <= ts <= times[-1].timestamp() + 3600.0:
        return None
    return float(np.interp(ts, [t.timestamp() for t in times], [series[t] for t in times]))


def sun_steps(m: Measurement, states: Dict[str, Any], n: int, hours: int,
              now: Optional[datetime] = None) -> np.ndarray:
    """The sun behind the model's sun heat per 10-min step [kW]: measured now and forecast PV; without a
    PV sensor (0.106.0, ``sun_without_pv``) the estimate from the weather forecast.

    0.141.0: with snow on the modules (:mod:`floortwin.snowpv`) what they would deliver without it."""
    from . import snowpv
    est = getattr(m, "sun_est_kw", None)
    if est is not None and not snowpv.enabled():
        t0 = (now or datetime.now(timezone.utc)).timestamp()
        times = t0 + (np.arange(n) + 0.5) * tn.STEP_H * 3600.0
        return sunestimate.forecast_kw(times, t0, sunestimate.clearness_now(states, t0)[0],
                                       _WEATHER_CACHE.get("sky"))
    ahead = (pv_hourly_w(states, hours, now, sun=True) + [0.0] * hours)[:hours]
    # 0.108.2: a missing PV sensor is no hour without sun
    pv_h = [ahead[0] if ahead and "pv" in (getattr(m, "missing", None) or []) else (m.pv_kw if est is None else est) * 1000.0] + ahead
    return tn.hourly_to_steps([max(0.0, v) for v in pv_h], n) / 1000.0


def sun_heat_steps(p: tn.TwoNodeParams, m: Measurement, states: Dict[str, Any], n: int, now: Optional[datetime] = None) -> np.ndarray:
    """The sun's heat in the house per 10-min step [kW], measured now and forecast (0.145.0); as in :func:`horizon_inputs`."""
    from . import sunprofile
    t0 = (now or datetime.now(timezone.utc)).timestamp()
    times = t0 + (np.arange(n) + 0.5) * tn.STEP_H * 3600.0
    pv = sun_steps(m, states, n, int(math.ceil(n * tn.STEP_H)), now)
    sun = sunprofile.expected_steps(n, tn.STEP_H, float(m.sun or 0.0), now)
    return tn.gains_kw(p, pv, sun, 0.0, afternoon_share=tn.afternoon(times), season=solar.season(times)) - p.q0


MIN_FIRE_REMAINING_H = 0.5
FIRE_GAP_S = 3600.0          # off for less than this: the same fire (flue temperature around the threshold)
# fire start / last seen on (epoch s); loaded from and saved to the FloorTwin state by the cycle
FIRE_STATE: Dict[str, Any] = {}
# 0.35.0: the fire followed by the fireplace temperature (start, last interval above t0, peak)
FIRE_RUN: Dict[str, Any] = {}


def fireplace_times(states: Dict[str, Any], now: Optional[datetime] = None) -> Optional[Dict[str, float]]:
    """Burn time so far and assumed remaining burn time [h] while the fireplace is on.

    The start is the ``last_changed`` time of the fireplace entity (survives
    restarts).  If the entity was off for less than ``FIRE_GAP_S`` (the flue
    temperature flapping around the threshold), the earlier start is kept, so a
    flap does not restart the burn time.  Remaining = ``fireplace_duration_hours``
    − elapsed, at least 30 minutes while the entity is still on.  None when off.
    """
    entity = config.FIREPLACE_STATUS_ENTITY
    st = states.get(entity) if entity and states else None
    if not st or str(st.get("state", "")).lower() not in ("on", "true", "1", "heat"):
        return None
    now = now or datetime.now(timezone.utc)
    duration = float(config.FIREPLACE_DURATION_HOURS)
    try:
        since = datetime.fromisoformat(str(st.get("last_changed")).replace("Z", "+00:00")).timestamp()
    except (TypeError, ValueError):
        since = now.timestamp()
    start, last_on = FIRE_STATE.get("start"), FIRE_STATE.get("last_on")
    continued = (start is not None and last_on is not None and since - float(last_on) <= FIRE_GAP_S
                 and float(start) <= since)
    if not continued:
        start = since
    FIRE_STATE.update(start=float(start), last_on=max(float(last_on or 0.0), now.timestamp()))
    elapsed = max(0.0, (now.timestamp() - float(start)) / 3600.0)
    return {"elapsed_h": elapsed, "remaining_h": max(MIN_FIRE_REMAINING_H, duration - elapsed),
            "continued": bool(continued)}


def fire_steps(m: Measurement, states: Dict[str, Any], n: int, now: Optional[datetime] = None) -> np.ndarray:
    """Fireplace input (× gfp = kW) per 10-min step: the learned course of the burning fire (0.35.0)
    or, without the temperature, on for the assumed remaining burn time."""
    fire = np.zeros(n)
    if getattr(m, "fire_temp", None) is not None:
        from . import fireplace
        now_s = (now or datetime.now(timezone.utc)).timestamp()
        fire = np.concatenate([[m.fireplace], fireplace.forecast_share(FIRE_RUN, now_s, m.fire_temp, n - 1)])[:n]
    elif m.fireplace:
        times = fireplace_times(states, now)
        remaining = times["remaining_h"] if times else float(config.FIREPLACE_DURATION_HOURS)
        fire[: int(round(remaining / tn.STEP_H))] = 1.0
    return fire


def carry_in_plan() -> bool:
    """Whether the storage plan and the heat forecast expect the observer's disturbance to go on
    (``disturbance_forecast`` = ``fade``, default and the behaviour before 0.97.0).

    With ``off`` the room forecast 12–24 h ahead was better on the owner's logs (01.–22.12.2026) in
    three of four periods, but in the closed loop costs stayed the same and the room was below the band
    a little longer on 16.12., so it is an option only.  Controller C and the comfort start always
    carry it."""
    return str(getattr(config, "DISTURBANCE_FORECAST", "fade") or "fade").strip().lower() != "off"


def plan_disturbance_steps(p: tn.TwoNodeParams, n: int, disturbance_kw: float,
                           disturbance_slow_kw: Optional[float] = None, now: Optional[datetime] = None) -> np.ndarray:
    """The unexplained heat the storage plan expects per step: the missing heat of the last days if it is
    used (0.121.0, ``two_node_missing_heat``), else the observer's disturbance."""
    from . import missingheat
    kw = missingheat.in_plan()
    if kw is not None:
        return missingheat.room_steps(p, kw, n)
    return disturbance_steps(n, disturbance_kw, disturbance_slow_kw, now)


def disturbance_steps(n: int, disturbance_kw: float, disturbance_slow_kw: Optional[float] = None,
                      now: Optional[datetime] = None) -> np.ndarray:
    """The disturbance carried into the forecast per step (without the daily profile's share)."""
    from . import gains                                # 0.43.0: daily pattern of the unexplained heat
    # 0.109.0: with the pattern in the observer the disturbance does not contain it
    now_part = 0.0 if gains.in_observer() else gains.value_now(now)
    return disturbance_series(disturbance_kw, disturbance_slow_kw, n, profile_now=now_part)


def horizon_inputs(p: tn.TwoNodeParams, m: Measurement, ha: Any, states: Dict[str, Any],
                   horizon_h: int, disturbance_kw: float = 0.0, now: Optional[datetime] = None,
                   disturbance_slow_kw: Optional[float] = None, carry: bool = True, plan: bool = False):
    """Outdoor temperature and room gains per 10-min step over the horizon.

    ``carry`` (0.97.0): False leaves the current disturbance out (see :func:`carry_in_plan`).
    ``plan`` (0.121.0): for the storage plan, see :func:`plan_disturbance_steps`."""
    n = int(round(horizon_h / tn.STEP_H))
    ta_h = outdoor_hourly(ha, horizon_h, m.outdoor, now)
    ta = tn.hourly_to_steps(ta_h, n)
    pv = sun_steps(m, states, n, horizon_h, now)
    fire = fire_steps(m, states, n, now)
    t0 = (now or datetime.now(timezone.utc)).timestamp()
    times = t0 + (np.arange(n) + 0.5) * tn.STEP_H * 3600.0
    pm = tn.afternoon(times)
    from . import gains                                # 0.43.0: daily pattern of the unexplained heat
    prof = gains.expected_steps(n, tn.STEP_H, now)
    from . import sunprofile                           # 0.95.0: the sun protection's daily course
    sun = sunprofile.expected_steps(n, tn.STEP_H, float(m.sun or 0.0), now)
    gain = tn.gains_kw(p, pv, sun, fire, afternoon_share=pm, season=solar.season(times)) + prof
    if carry:
        gain = gain + (plan_disturbance_steps(p, n, disturbance_kw, disturbance_slow_kw, now) if plan
                       else disturbance_steps(n, disturbance_kw, disturbance_slow_kw, now))
    if getattr(p, "uw", 0.0) > 0 and m.room is not None:      # 0.76.0: wind heat loss (room ≈ now)
        w = wind_steps(n, getattr(m, "wind", None), now)
        if w is not None:
            gain = gain + tn.wind_gain(p, w, m.room, ta)
    if getattr(p, "lag_h", 0.0) > 0 and getattr(m, "outdoor_lag", None) is not None:      # 0.111.0: the walls' delay
        gain = gain + tn.lag_gain(p, tn.lagged(ta, p.lag_h, m.outdoor_lag), ta)
    if getattr(m, "presence_kw", None):                # 0.114.0: nobody at home, fading into the usual day
        from . import presence
        gain = gain + presence.expected_steps(n, m.presence_kw)
    # 0.92.3: the heat the return valves take (kv · valve) leaves the screed, not the room – it is
    # no longer subtracted here; callers pass valve_steps() to the simulation (``valve=``), the
    # controller and the storage plan.
    return ta, gain


def valve_steps(p: tn.TwoNodeParams, m: Measurement, horizon_h: int,
                now: Optional[datetime] = None, plan: bool = False) -> Optional[np.ndarray]:
    """Expected open share of the return valves per 10-min step (0.42.0), or None without kv.

    The model takes ``kv · share`` from the screed (:func:`floortwin.model.simulate`, ``valve=``),
    as the observer and the fit do.  ``plan`` (0.121.0): for the storage plan; while it counts the missing heat,
    a valve that has not moved for days is expected to stay (one hides the error of the other)."""
    if float(getattr(p, "kv", 0.0) or 0.0) <= 0.0:
        return None
    from . import missingheat, valves
    n = int(round(horizon_h / tn.STEP_H))
    v = valves.expected_steps(n, tn.STEP_H, float(getattr(m, "valve", 0.0) or 0.0), now,
                              steady=plan and missingheat.in_plan() is not None)
    return v if np.any(v > 0) else None


def sink_mean_kw(p: tn.TwoNodeParams, valve: Optional[Sequence[float]], k0: int, k1: int) -> float:
    """Mean valve heat [kW] over steps ``k0..k1`` (controller feed-forward window)."""
    if valve is None or float(getattr(p, "kv", 0.0) or 0.0) <= 0.0:
        return 0.0
    v = np.asarray(valve, dtype=float)[k0:max(k0 + 1, k1)]
    return float(p.kv) * float(np.mean(v)) if v.size else 0.0
