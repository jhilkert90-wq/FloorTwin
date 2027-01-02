"""Snow on the PV modules (0.141.0, option ``pv_snow``, under trial).

Snow on the modules stops the electricity, not the sun's heat through the windows.  Without this module the PV
forecast promises power for heating and hot water that does not come, and the model, which reads the sun from the
PV power, believes the house gets no sun.

**Is there snow?**  The weather entity says when it snows, now and in its hourly forecast.  At ``LIES_C`` or colder the
snow stays.  It goes with the warmth above 0 °C and with the sun (``MELT_KH``), or as soon as the modules deliver again
what the sun makes possible (``CLEAR_SHARE``).  While they still deliver next to nothing by bright daylight, it stays.

**Electricity:** the forecast for hours with snow counts with the share the covered modules delivered so far
(``COVERED_SHARE`` until that is measured).  **Heat:** the sun behind the model's sun heat is what the modules would
deliver without snow: from a radiation reading (``irradiance_entity`` or the weather entity's ``shortwave_radiation``)
or the PV forecast.  It goes into ``Measurement.sun_est_kw``, as the sun of a house without PV does.

Nothing is learned from the PV of these hours: forecast shift and hourly factors skip them, the fits leave them out
(:func:`mask`).  It works for the storage plan and for controller C alike, both read the same inputs."""

from __future__ import annotations

import json
import logging
import os
import time
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Sequence, Tuple

import numpy as np
import pandas as pd

from . import config, solar

LOGGER = logging.getLogger(__name__)

SNOW = ("snowy", "snowy-rainy")
LIES_C = 1.0                 # snow at this temperature or below stays on the modules
MELT_KH = 12.0               # K·h above 0 °C until the modules are free ...
SUN_K = 4.0                  # ... full sun counts as so many K more
COVERED_SHARE = 0.1          # power of covered modules against free ones, until it is measured
CLEAR_SHARE = 0.5            # so much of the possible power: the modules are free
STILL_SHARE = 0.15           # by bright daylight still less than this: the snow is still there
BRIGHT_KW = 0.3              # "possible" power from which the modules say anything
CONFIRM = 2                  # readings in a row
MAX_AGE_H = 240.0            # without new snow for so long: something else is wrong with the PV
KEEP_DAYS = 90
HOURS = 48                   # as far as the plan looks at most
FILE = "snow_hours.json"
SCALE_DAYS = 30
NOW: Dict[str, Any] = {}     # what the forecasts of this cycle use (set by :func:`update`)
_SCALE: Dict[str, Any] = {}


def enabled() -> bool:
    return bool(getattr(config, "PV_SNOW", False)) and bool(str(config.PV_POWER_ENTITY or "").strip())


def _path() -> str:
    from . import fit
    return os.path.join(fit.data_dir(), FILE)


# ------------------------------------------------------------------ what the modules could deliver
def radiation_now(states: Dict[str, Any], now: float) -> Optional[float]:
    """Clearness 0 … 1 from a radiation reading, None without one or with the sun too low."""
    from . import sunestimate
    k, source = sunestimate.clearness_now(states, now)
    if source == "sensor":
        return k
    attrs = ((states or {}).get(str(config.OPENWEATHERMAP_TEMP_ENTITY or "")) or {}).get("attributes") or {}
    value = attrs.get("shortwave_radiation")
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not np.isfinite(value):
        return None
    ratio = float(sunestimate._ratio(now, float(value)))
    return float(np.clip(ratio, 0.0, 1.0)) if np.isfinite(ratio) else None


def scale(now: float) -> Optional[float]:
    """PV power of this house per unit of :func:`sunestimate.sun_kw`, from days without snow; None = not known."""
    day = int(now // 86400.0)
    if _SCALE.get("day") != day:
        _SCALE.update(day=day, value=None)
        try:
            from . import data, fit, sunestimate
            store = fit.load_store()
            if len(store):
                g = store[store.index >= store.index[-1] - pd.Timedelta(days=SCALE_DAYS)]
                est, pv = sunestimate.grid_kw(g.index), g["PV"].to_numpy(dtype=float) / 1000.0
                ok = np.isfinite(est) & np.isfinite(pv) & ~data.pv_outage(g) & ~mask(g.index)
                if est[ok].sum() / 6.0 > 5.0 and pv[ok].sum() > 0.0:
                    _SCALE["value"] = float(pv[ok].sum() / est[ok].sum())
        except Exception:                                          # noqa: BLE001 - the PV forecast is used instead
            LOGGER.debug("PV per sun unknown", exc_info=True)
    return _SCALE["value"]


def possible_kw(states: Dict[str, Any], now: float) -> Tuple[Optional[float], str]:
    """(PV power without snow at this moment [kW], where it comes from)."""
    from . import forecast, sunestimate
    k = radiation_now(states, now)
    unit = scale(now) if k is not None else None
    if k is not None and unit is not None:
        return float(sunestimate.sun_kw(now, k)) * unit, "radiation"
    v = forecast.pv_at(states, now)
    return (None, "none") if v is None else (max(0.0, v) / 1000.0, "forecast")


# ------------------------------------------------------------------ snow on the modules
def _falls(condition: Any, outdoor: Optional[float]) -> bool:
    return str(condition or "").strip().lower() in SNOW and (outdoor is None or float(outdoor) <= LIES_C)


def _warmth(t: float, outdoor: Optional[float], hours: float) -> float:
    """What melts the snow in these hours [K·h]."""
    warm = max(0.0, float(outdoor or 0.0))
    sun = float(solar.clear_sky(solar.position(t)[0])) if warm > 0.0 else 0.0
    return (warm + SUN_K * min(1.0, sun)) * hours


def ahead(st: Dict[str, Any], now: float, ta: Sequence[float], sky: Sequence[Tuple[float, Any]]) -> List[bool]:
    """Snow on the modules per hour from now; ``ta``: outdoor temperature now, +1 h …; ``sky``: (epoch, condition)."""
    lies, melt = bool(st.get("covered")), float(st.get("melt") or 0.0)
    out = []
    times = np.array([t for t, _ in sky], dtype=float)
    for h, t_out in enumerate(ta):
        at = now + h * 3600.0
        cond = None
        if len(times) and abs(times - at).min() <= 1800.0:
            cond = sky[int(np.argmin(abs(times - at)))][1]
        if h and _falls(cond, t_out):
            lies, melt = True, 0.0
        elif h and lies:
            melt += _warmth(at, t_out, 1.0)
            lies = melt < MELT_KH
        out.append(lies)
    return out


def update(st: Dict[str, Any], states: Dict[str, Any], now: float, pv_kw: Optional[float], outdoor: Optional[float],
           ta: Sequence[float], sky: Sequence[Tuple[float, Any]]) -> Dict[str, Any]:
    """One cycle: is there snow, what would the modules deliver.  ``st`` is kept in the state file; sets :data:`NOW`."""
    dt_h = min(1.0, max(0.0, (now - float(st["t"])) / 3600.0)) if st.get("t") else 0.0
    st["t"] = now
    weather = (states or {}).get(str(config.OPENWEATHERMAP_TEMP_ENTITY or "")) or {}
    possible, source = possible_kw(states, now)
    bright = possible is not None and possible >= BRIGHT_KW and pv_kw is not None
    share = float(pv_kw) / float(possible) if bright else None                                    # type: ignore[arg-type]
    if _falls(weather.get("state"), outdoor):
        if not st.get("covered"):
            st.update(covered=True, since=now, share=None, free=0)
        st.update(snow_at=now, melt=0.0)
    elif st.get("covered"):
        st["melt"] = float(st.get("melt") or 0.0) + _warmth(now, outdoor, dt_h)
        still = share is not None and share < STILL_SHARE
        if now - float(st.get("snow_at") or now) > MAX_AGE_H * 3600.0 or (st["melt"] >= MELT_KH and not still):
            st.update(covered=False, until=now)
    if st.get("covered") and share is not None:
        st["free"] = int(st.get("free") or 0) + 1 if share >= CLEAR_SHARE else 0
        if st["free"] >= CONFIRM:                       # also while it snows: the flakes do not stay
            st.update(covered=False, until=now)
        else:
            old = st.get("share")
            st["share"] = float(np.clip(share if old is None else 0.8 * float(old) + 0.2 * share, 0.0, CLEAR_SHARE))
    hours = ahead(st, now, ta, sky)
    NOW.clear()
    NOW.update(t=now, hours=hours, share=COVERED_SHARE if st.get("share") is None else float(st["share"]))
    sun = None
    if st.get("covered") and possible is not None:
        sun = max(float(pv_kw or 0.0), possible)
    return {"covered": bool(st.get("covered")), "hours": [int(v) for v in hours[:24]], "possible_kw": None if possible is None else round(possible, 3),
            "source": source, "share": round(NOW["share"], 2), "melt_kh": round(float(st.get("melt") or 0.0), 1), "sun_kw": sun}


def factor(ts: float) -> float:
    """Share of the PV forecast that will come as electricity at this time."""
    if not enabled() or not NOW.get("hours"):
        return 1.0
    h = int(round((ts - float(NOW["t"])) / 3600.0))
    hours = NOW["hours"]
    return float(NOW["share"]) if hours[min(len(hours) - 1, max(0, h))] else 1.0


def any_ahead() -> bool:
    return enabled() and any(NOW.get("hours") or [])


# ------------------------------------------------------------------ hours nothing is learned from
def _load() -> List[List[float]]:
    try:
        with open(_path(), encoding="utf-8") as fh:
            return [[float(a), float(b)] for a, b in json.load(fh)["periods"]]
    except (OSError, ValueError, KeyError, TypeError):
        return []


def remember(now: float, covered: bool) -> None:
    """Write down that the modules are covered at ``now`` (periods of 10-min steps)."""
    if not covered:
        return
    periods = [q for q in _load() if q[1] > now - KEEP_DAYS * 86400.0]
    if periods and 0.0 <= now - periods[-1][1] <= 3600.0:
        periods[-1][1] = now
    else:
        periods.append([now, now])
    try:
        os.makedirs(os.path.dirname(_path()), exist_ok=True)
        with open(_path() + ".tmp", "w", encoding="utf-8") as fh:
            json.dump({"periods": periods}, fh)
        os.replace(_path() + ".tmp", _path())
    except OSError:
        LOGGER.debug("Snow hours not saved", exc_info=True)


def mask(index: pd.DatetimeIndex) -> np.ndarray:
    """Rows with snow on the modules by daylight: their PV says nothing about the sun (always False while off)."""
    out = np.zeros(len(index), dtype=bool)
    if not enabled() or not len(index):
        return out
    periods = _load()
    if not periods:
        return out
    t = np.array([x.timestamp() for x in index], dtype=float)
    for a, b in periods:
        out |= (t >= a - 900.0) & (t <= b + 900.0)
    return out & (np.asarray(solar.position(t)[0]) > 0.05)


def periods(days: int = 30, now: Optional[float] = None) -> List[Tuple[datetime, datetime]]:
    """The last times with snow on the modules, newest first."""
    since = (time.time() if now is None else now) - days * 86400.0
    return [(datetime.fromtimestamp(a, tz=timezone.utc), datetime.fromtimestamp(b, tz=timezone.utc))
            for a, b in reversed(_load()) if b >= since]
