"""Learn the COP map (outdoor × supply) from the Home Assistant history (0.24.0).

The COP map of 0.22.0 learns online, one cycle at a time.  This job fills it from the history
right away – once when it is still empty (first start with this version), and again whenever the
dashboard asks for it (*Aus dem Verlauf neu lernen*: the map is rebuilt, nothing is counted twice).

The history (thermal power, electrical power, outdoor, supply, DHW) of the last
``two_node_fit_window_days`` is cut into 10-minute intervals and booked exactly like the online
learning (``loadforecast.energies_from_events`` → ``add_cop_map_observation``, net of defrost).
Only heating intervals count: heat delivered > 0 and outdoor below ``MAX_OUTDOOR_C``.

The job runs in a background thread and writes ``two_node_data/cop_map_history.json``; the
control loop (which owns the state) takes the result over in its next cycle (:func:`merge`).
"""

from __future__ import annotations

import bisect
import json
import logging
import os
import threading
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

import pandas as pd

from . import config
from . import loadforecast as lf

LOGGER = logging.getLogger(__name__)

RESULT_FILE = "cop_map_history.json"
FLAG_FILE = "cop_map_relearn"
STEP_S = 600.0
MAX_OUTDOOR_C = 18.0
RETRY_S = 3600.0


def _dir() -> str:
    from . import fit
    return fit.data_dir()


def entities() -> Dict[str, str]:
    m = {"power_w": str(config.THERMAL_POWER_ENTITY_ID or ""), "el_w": str(config.POWER_CONSUMPTION_ENTITY or ""),
         "outdoor": str(config.OUTDOOR_TEMP_ENTITY_ID or ""), "supply": str(config.ACTUAL_OUTLET_TEMP_ENTITY_ID or ""),
         "dhw": str(config.DHW_STATUS_ENTITY or "")}
    return {k: v for k, v in m.items() if v}


def configured() -> bool:
    return all(k in entities() for k in ("power_w", "el_w", "outdoor", "supply"))


def request_relearn() -> None:
    """Dashboard: rebuild the map from the history in the next cycle."""
    os.makedirs(_dir(), exist_ok=True)
    with open(os.path.join(_dir(), FLAG_FILE), "w", encoding="utf-8") as fh:
        fh.write(datetime.now(timezone.utc).isoformat())


def _slice(series: List[tuple], times: List[float], a: float, b: float) -> List[tuple]:
    """Events in [a, b) plus the one holding at ``a``."""
    i = max(0, bisect.bisect_right(times, a) - 1)
    j = bisect.bisect_left(times, b)
    return series[i:j]


def _mean(series: List[tuple], times: List[float], a: float, b: float) -> Optional[float]:
    """Time-weighted mean of a held signal over [a, b)."""
    ev = _slice(series, times, a, b)
    total = known = 0.0
    for k, (t, v) in enumerate(ev):
        lo = max(a, t)
        hi = min(b, ev[k + 1][0] if k + 1 < len(ev) else b)
        if hi > lo and v is not None:
            total += v * (hi - lo)
            known += hi - lo
    return total / known if known >= 0.5 * (b - a) else None


def bins_from_events(events: Dict[str, list], since: float, until: float) -> Dict[str, Any]:
    """COP-map bins from HA history events ({key: [(timestamp, value)]}) over [since, until)."""
    series = {k: sorted((lf._epoch(t), v) for t, v in (v or [])) for k, v in events.items()}
    times = {k: [t for t, _ in s] for k, s in series.items()}
    state: Dict[str, Any] = {}
    t = since - since % STEP_S
    intervals = 0
    while t + STEP_S <= until:
        a, b = t, t + STEP_S
        t = b
        ev = {k: _slice(series[k], times[k], a, b) for k in ("power_w", "el_w", "dhw") if k in series}
        en = lf.energies_from_events(ev, a, b)
        if not en or en.get("el_known_hours", 0.0) < 0.5 * en["hours"] or en["heat_kwh"] <= 0:
            continue
        out = _mean(series["outdoor"], times["outdoor"], a, b)
        sup = _mean(series["supply"], times["supply"], a, b)
        if out is None or sup is None or out >= MAX_OUTDOOR_C or en.get("heat_hours", 0.0) <= 0:
            continue
        lf.add_cop_map_observation(state, outdoor_c=out, supply_c=sup, heat_kwh=en["heat_kwh"],
                                   electric_kwh=en["el_heat_kwh"], elapsed_hours=en["heat_hours"],
                                   timestamp=datetime.fromtimestamp(b, tz=timezone.utc))
        intervals += 1
    return {"bins": state.get("cop_map", {}), "intervals": intervals}


def relearn(ha_client: Any, now: Optional[datetime] = None, since: Optional[datetime] = None) -> Dict[str, Any]:
    """Rebuild the map from the history of the fit window; writes the result file.

    ``since`` (0.40.0, history import): start there; days older than the fit window count with
    ``hpprofile.IMPORT_OLD_WEIGHT``."""
    from .hpprofile import IMPORT_OLD_WEIGHT
    from .fit import parse_history
    now = now or datetime.now(timezone.utc)
    ents = entities()
    end = pd.Timestamp(now)
    end = (end.tz_convert("UTC") if end.tzinfo else end.tz_localize("UTC")).floor("10min")
    win_start = end - pd.Timedelta(days=int(config.TWO_NODE_FIT_WINDOW_DAYS))
    start = win_start
    if since is not None:
        s0 = pd.Timestamp(since)
        start = min(start, (s0.tz_convert("UTC") if s0.tzinfo else s0.tz_localize("UTC")).floor("10min"))
    bins: Dict[str, Any] = {}
    intervals = chunks = 0
    t = start
    while t < end:
        t_end = min(end, t + pd.Timedelta(days=1))
        if t < win_start:
            t_end = min(t_end, win_start)
        w = 1.0 if t >= win_start else IMPORT_OLD_WEIGHT
        raw = ha_client.get_history_bulk(list(ents.values()), (t - pd.Timedelta(hours=1)).to_pydatetime(),
                                         t_end.to_pydatetime(), timeout=300)
        if raw is None:
            return {"status": "error", "reason": f"history request failed at {t.isoformat()}"}
        events = parse_history(raw, ents)
        if all(events.get(k) for k in ("power_w", "el_w", "outdoor", "supply")):
            res = bins_from_events(events, t.timestamp(), t_end.timestamp())
            for key, b in res["bins"].items():        # merge the day into the map
                tgt = bins.setdefault(key, {f: 0.0 for f in ("heat_kwh", "electric_kwh", "hours",
                                                             "temp_energy_kwh", "supply_energy_kwh")})
                for f in ("heat_kwh", "electric_kwh", "hours", "temp_energy_kwh", "supply_energy_kwh"):
                    tgt[f] += w * b[f]
                tgt["updated_at"] = b["updated_at"]
            intervals += res["intervals"]
        chunks += 1
        t = t_end
    out = {"status": "ok", "until": end.isoformat(), "from": start.isoformat(), "days": chunks,
           "intervals": intervals, "bins": bins}
    os.makedirs(_dir(), exist_ok=True)
    path = os.path.join(_dir(), RESULT_FILE)
    with open(path + ".tmp", "w", encoding="utf-8") as fh:
        json.dump(out, fh, default=float)
    os.replace(path + ".tmp", path)
    LOGGER.info("COP map from the history: %d intervals in %d bins (%s .. %s)", intervals, len(bins),
                out["from"], out["until"])
    return out


def merge(lstate: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """Control loop: take a finished history result over (it replaces the map)."""
    path = os.path.join(_dir(), RESULT_FILE)
    try:
        with open(path, encoding="utf-8") as fh:
            res = json.load(fh)
    except (OSError, ValueError):
        return None
    try:
        os.remove(path)
    except OSError:
        pass
    if res.get("status") != "ok":
        return None
    bins = res.get("bins") or {}
    # the online bins hold no time split, so the history result replaces them; the few cycles
    # booked while the job ran (after "until") are dropped rather than counted twice
    lstate["cop_map"] = bins
    lstate["cop_map_history"] = {k: res.get(k) for k in ("from", "until", "days", "intervals")}
    return lstate["cop_map_history"]


_LOCK = threading.Lock()
_THREAD: Optional[threading.Thread] = None
_LAST_TRY: Optional[float] = None


def maybe_start(ha_client: Any, lstate: Dict[str, Any]) -> bool:
    """Start the history job once (map never filled from the history) or when the dashboard asked."""
    global _THREAD, _LAST_TRY
    if not configured() or (_THREAD is not None and _THREAD.is_alive()):
        return False
    flag = os.path.join(_dir(), FLAG_FILE)
    asked = os.path.exists(flag)
    if not asked and lstate.get("cop_map_history"):
        return False
    now = datetime.now(timezone.utc).timestamp()
    if not asked and _LAST_TRY is not None and now - _LAST_TRY < RETRY_S:
        return False
    with _LOCK:
        if _THREAD is not None and _THREAD.is_alive():
            return False
        _LAST_TRY = now
        if asked:
            try:
                os.remove(flag)
            except OSError:
                pass

        def _run():
            try:
                relearn(ha_client)
            except Exception:                    # pragma: no cover - logged, never fatal
                LOGGER.exception("COP map from the history failed")

        _THREAD = threading.Thread(target=_run, name="cop-map-history", daemon=True)
        _THREAD.start()
    return True


def running() -> bool:
    return _THREAD is not None and _THREAD.is_alive()
