"""Hourly outdoor temperature and PV forecasts, turned into model inputs."""

from __future__ import annotations

import logging
import time
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional

import numpy as np

from . import config
from . import model as tn
from .observer import Measurement, disturbance_profile

LOGGER = logging.getLogger(__name__)
_WEATHER_CACHE: Dict[str, Any] = {"t": 0.0, "values": [], "points": []}
WEATHER_CACHE_S = 30 * 60
WEATHER_HOURS = 48          # always fetch the longest horizon (load forecast)


def outdoor_hourly(ha: Any, n: int, now_value: Optional[float],
                   now: Optional[datetime] = None) -> List[float]:
    """[now, +1 h, ..., +n h] outdoor temperatures (forecast, gaps filled).

    With timestamps (``get_hourly_forecast_points``) the forecast is interpolated
    to now + h, whatever hour the weather entity starts with and however old the
    cache is.  Without timestamps the entries are taken as +1 h, +2 h, ...
    """
    if time.time() - _WEATHER_CACHE["t"] > WEATHER_CACHE_S or not (_WEATHER_CACHE["values"]
                                                                    or _WEATHER_CACHE["points"]):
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
        if points or values:
            _WEATHER_CACHE.update(t=time.time(), values=values, points=points)
    now_ts = (now or datetime.now(timezone.utc)).timestamp()
    points = _WEATHER_CACHE.get("points") or []
    if points:
        xs = np.array([t for t, _ in points], dtype=float)
        ys = np.array([v for _, v in points], dtype=float)
        order = np.argsort(xs)
        xs, ys = xs[order], ys[order]
        fc = [float(np.interp(now_ts + h * 3600.0, xs, ys)) for h in range(1, n + 1)]
    else:
        fc = list(_WEATHER_CACHE["values"][:n])
    first = now_value if now_value is not None else (fc[0] if fc else 5.0)
    out = [first] + fc
    while len(out) < n + 1:
        out.append(out[-1])
    return out


def _pv_series(states: Dict[str, Any]) -> Dict[datetime, float]:
    entity = config.PV_FORECAST_ENTITY
    st = states.get(entity) if entity and states else None
    watts = (st or {}).get("attributes", {}).get("watts") if st else None
    series: Dict[datetime, float] = {}
    if not isinstance(watts, dict):
        return series
    for ts_str, w in watts.items():
        try:
            ts = datetime.fromisoformat(str(ts_str))
            if ts.tzinfo is None:
                ts = ts.replace(tzinfo=timezone.utc)
            series[ts.astimezone(timezone.utc)] = float(w)
        except (TypeError, ValueError):
            continue
    return series


def pv_hourly_w(states: Dict[str, Any], n: int, now: Optional[datetime] = None) -> List[float]:
    """Electrical PV forecast [W] at +1 h ... +n h (linear interpolation)."""
    series = _pv_series(states)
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


MIN_FIRE_REMAINING_H = 0.5
FIRE_GAP_S = 3600.0          # off for less than this: the same fire (flue temperature around the threshold)
# fire start / last seen on (epoch s); loaded from and saved to the FloorTwin state by the cycle
FIRE_STATE: Dict[str, Any] = {}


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


def horizon_inputs(p: tn.TwoNodeParams, m: Measurement, ha: Any, states: Dict[str, Any],
                   horizon_h: int, disturbance_kw: float = 0.0, now: Optional[datetime] = None):
    """Outdoor temperature and room gains per 10-min step over the horizon."""
    n = int(round(horizon_h / tn.STEP_H))
    ta_h = outdoor_hourly(ha, horizon_h, m.outdoor, now)
    pv_fc = pv_hourly_w(states, horizon_h, now)
    pv_h = [m.pv_kw * 1000.0] + (pv_fc + [0.0] * horizon_h)[:horizon_h]
    ta = tn.hourly_to_steps(ta_h, n)
    pv = tn.hourly_to_steps([max(0.0, v) for v in pv_h], n) / 1000.0
    fire = np.zeros(n)
    if m.fireplace:
        times = fireplace_times(states, now)
        remaining = times["remaining_h"] if times else float(config.FIREPLACE_DURATION_HOURS)
        fire[: int(round(remaining / tn.STEP_H))] = 1.0
    gain = tn.gains_kw(p, pv, m.sun, fire) + disturbance_kw * disturbance_profile(n)
    return ta, gain
