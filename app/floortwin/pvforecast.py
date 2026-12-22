"""PV forecast formats beyond the attribute ``watts`` (0.103.0, option ``pv_forecast_formats``).

Switched off, ``pv_forecast_entity`` is one sensor whose attribute ``watts`` maps times to W, read as
before.  Switched on:

- Solcast: ``detailedForecast`` (half hours) or ``detailedHourly``: entries with ``period_start`` and
  ``pv_estimate``, the *mean* power of the period in kW, so the value belongs to its middle;
- generic lists of entries with a time and a power (``TIME_START`` / ``TIME_POINT``, ``POWER``);
- several sensors, separated by commas: today and tomorrow follow each other, two roof areas add up,
  the same forecast entered twice counts once;
- a time without an offset is local time (Home Assistant's zone) instead of UTC.

What FloorTwin learned about the forecast (time shift, factor per hour) belongs to its source: with
other sensors both start again (:func:`note_source`).
"""

from __future__ import annotations

import json
import logging
import os
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, NamedTuple, Optional, Tuple

import numpy as np

from . import config
from .i18n import N_

LOGGER = logging.getLogger(__name__)

STATE_FILE = "pv_forecast_source.json"
TIME_START = ("period_start", "start", "start_time", "from")      # start of a period: mean power
TIME_POINT = ("datetime", "time", "timestamp")                    # a moment: power at that time
POWER = {"pv_estimate": 1000.0, "watts": 1.0, "watt": 1.0, "power_w": 1.0, "kw": 1000.0, "power_kw": 1000.0}
POWER_BY_UNIT = ("power", "pv_power", "value")                    # in the sensor's unit, only W or kW
LISTS = ("forecast", "forecasts", "data")                         # looked at first, then every other list
GAP_H = 3.0                  # periods further apart: no sun in between (forecasts often leave the night out)
WATTS, SOLCAST, LIST = N_("Attribut „watts“"), N_("Solcast"), N_("Liste mit Zeit und Leistung")
Series = Dict[datetime, float]


class Forecast(NamedTuple):
    fmt: str                 # WATTS, SOLCAST or LIST
    series: Series           # UTC → W
    step_h: float


def enabled() -> bool:
    return bool(getattr(config, "PV_FORECAST_FORMATS", False))


def split(text: Any) -> List[str]:
    """The entities of the option, each once."""
    return list(dict.fromkeys(e.strip() for e in str(text or "").replace(";", ",").split(",") if e.strip()))


def entities() -> List[str]:
    """The configured sensors; switched off the option is one entity, as it was."""
    text = str(getattr(config, "PV_FORECAST_ENTITY", "") or "")
    return split(text) if enabled() else ([text] if text else [])


def _time(value: Any) -> Optional[datetime]:
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        try:
            return datetime.fromtimestamp(value / (1000.0 if value > 1e11 else 1.0), tz=timezone.utc)
        except (OverflowError, OSError, ValueError):
            return None
    try:
        ts = datetime.fromisoformat(str(value))
    except ValueError:
        return None
    if ts.tzinfo is None:
        from . import location
        ts = ts.replace(tzinfo=location.tz())
    return ts.astimezone(timezone.utc)


def _power(value: Any) -> Optional[float]:
    try:
        v = float(value)
    except (TypeError, ValueError):
        return None
    return v if np.isfinite(v) else None


def _step_h(times: List[datetime]) -> float:
    gaps = [(b - a).total_seconds() / 3600.0 for a, b in zip(times, times[1:])]
    return float(min(1.0, np.median(gaps))) if gaps else 1.0


def _close(points: Series, step: float) -> Series:
    """Zero before, after and in the long gaps of a list of periods."""
    out, times, d = dict(points), sorted(points), timedelta(hours=step)
    for a, b in zip([None] + times, times + [None]):
        if a is None or b is None or (b - a) >= timedelta(hours=GAP_H):
            if a is not None and points[a] > 0:
                out.setdefault(a + d, 0.0)
            if b is not None and points[b] > 0:
                out.setdefault(b - d, 0.0)
    return out


def _from_list(rows: Any, unit: str) -> Optional[Tuple[Series, float]]:
    """(series, step) of a list of entries with a time and a power, else None."""
    if not isinstance(rows, list) or not rows or not all(isinstance(r, dict) for r in rows):
        return None
    keys = {str(k).lower() for k in rows[0]}
    start = next((k for k in TIME_START if k in keys), None)
    at = start or next((k for k in TIME_POINT if k in keys), None)
    power = next((k for k in POWER if k in keys), None)
    factor = POWER.get(power or "")
    if power is None:
        power = next((k for k in POWER_BY_UNIT if k in keys), None)
        factor = {"w": 1.0, "kw": 1000.0}.get(unit.strip().lower())
    if at is None or power is None or factor is None:
        return None
    points: Series = {}
    for r in rows:
        r = {str(k).lower(): v for k, v in r.items()}
        ts, v = _time(r.get(at)), _power(r.get(power))
        if ts is not None and v is not None:
            points[ts] = max(0.0, v * factor)
    if not points:
        return None
    step = _step_h(sorted(points))
    if start:
        points = {ts + timedelta(hours=step / 2.0): v for ts, v in points.items()}
    return _close(points, step), step


def parse(st: Any) -> Optional[Forecast]:
    """The forecast in the attributes of one entity, None when no known format is found."""
    attrs = st.get("attributes") if isinstance(st, dict) else None
    if not isinstance(attrs, dict):
        return None
    watts = attrs.get("watts")
    if isinstance(watts, dict):
        points = {ts: v for ts, v in ((_time(k), _power(w)) for k, w in watts.items()) if ts is not None and v is not None}
        return Forecast(WATTS, points, _step_h(sorted(points))) if points else None
    for name in ("detailedForecast", "detailedHourly"):
        got = _from_list(attrs.get(name), "kW")
        if got:
            return Forecast(SOLCAST, *got)
    unit = str(attrs.get("unit_of_measurement") or "")
    for name in [n for n in LISTS if n in attrs] + [n for n in attrs if n not in LISTS]:
        got = _from_list(attrs[name], unit)
        if got:
            return Forecast(LIST, *got)
    return None


def _same(a: Series, b: Series) -> bool:
    """The same forecast twice: every common time has the same power, some of it above zero."""
    common = a.keys() & b.keys()
    return sum(1 for t in common if a[t] > 0) >= 3 and all(abs(a[t] - b[t]) < 0.5 for t in common)


def combine(parts: List[Forecast]) -> Series:
    """Sum of the forecasts where they overlap; each counts only within its own time range."""
    merged: List[Forecast] = []
    for p in parts:
        i = next((i for i, m in enumerate(merged) if _same(m.series, p.series)), None)
        if i is None:
            merged.append(p)
        else:
            merged[i] = Forecast(p.fmt, {**p.series, **merged[i].series}, min(p.step_h, merged[i].step_h))
    if len(merged) == 1:
        return merged[0].series
    grid = sorted({t for m in merged for t in m.series})
    xs = np.array([t.timestamp() for t in grid])
    total = np.zeros(len(grid))
    for m in merged:
        times = sorted(m.series)
        x = np.array([t.timestamp() for t in times])
        half = m.step_h * 1800.0 + 1.0
        inside = (xs >= x[0] - half) & (xs <= x[-1] + half)
        total += np.where(inside, np.interp(xs, x, [m.series[t] for t in times]), 0.0)
    return dict(zip(grid, (float(v) for v in total)))


def series(states: Dict[str, Any]) -> Series:
    """Forecast [W] by time (UTC) from all configured sensors; {} without a readable one."""
    parts = [p for p in (parse((states or {}).get(e)) for e in entities()) if p is not None]
    return combine(parts) if parts else {}


def count(st: Any) -> int:
    """Entries with a forecast FloorTwin reads with the current setting (setup check and picker)."""
    if not enabled():
        watts = ((st or {}).get("attributes") or {}).get("watts") if isinstance(st, dict) else None
        return len(watts) if isinstance(watts, dict) else 0
    p = parse(st)
    return len(p.series) if p else 0


# ------------------------------------------------------------------ the learned corrections' source
def _path() -> str:
    from . import fit
    return os.path.join(fit.data_dir(), STATE_FILE)


def _load() -> Dict[str, Any]:
    try:
        with open(_path(), encoding="utf-8") as fh:
            data = json.load(fh)
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def since() -> float:
    """Log rows before this time belong to another source (0: none)."""
    if not enabled():
        return 0.0
    try:
        return float(_load().get("since") or 0.0)
    except (TypeError, ValueError):
        return 0.0


def note_source(now: float) -> bool:
    """Remember the configured sensors; with other ones (feature on) the corrections start again."""
    source = ",".join(sorted(entities()))
    st = _load()
    if not source or st.get("source") == source:
        return False
    changed = enabled() and bool(st.get("source"))
    st.update(source=source, **({"since": now} if changed else {}))
    try:
        os.makedirs(os.path.dirname(_path()), exist_ok=True)
        with open(_path() + ".tmp", "w", encoding="utf-8") as fh:
            json.dump(st, fh)
        os.replace(_path() + ".tmp", _path())
    except OSError:
        LOGGER.debug("PV forecast source not saved", exc_info=True)
        return False
    if changed:
        from . import pvprofile, pvshift
        for mod in (pvshift, pvprofile):
            mod.restart()
        LOGGER.info("PV forecast from %s: time shift and hourly correction are learned again", source)
    return changed
