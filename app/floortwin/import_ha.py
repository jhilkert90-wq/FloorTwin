"""Where Home Assistant takes over from the history import, and whether both agree (0.106.1).

Home Assistant's own values come first: from a sensor's first real value there, the overlay
(:mod:`floortwin.history_overlay`) serves Home Assistant and the import only fills the time before.  That
first value is searched once, when the import is applied or the fit store is rebuilt, and kept in the
manifest (``ha``), so the many requests of a relearn still skip Home Assistant inside the import.

While both cover the same days they are compared.  An import that lacks a second inverter, or that averages
the rooms in another way than the configured sensor, teaches the model wrong numbers without any error.
"""

from __future__ import annotations

import logging
from datetime import datetime, timezone
from typing import Any, Callable, Dict, List, Optional, Tuple

import numpy as np

from . import history_overlay as ho
from . import influx_import as ii

LOGGER = logging.getLogger(__name__)

DAY = 86400.0
MAX_FAILS = 5                 # failed requests in a row: Home Assistant does not answer
CHECK_DAYS = 10               # newest common days that are compared
MIN_HOURS = 24.0              # common time needed for a statement
POWER_SHARE = 0.15            # warn from this relative difference of the energies ...
MIN_KWH = 5.0                 # ... of at least this much energy
TEMP_K = 0.15                 # warn from this mean difference [K]
CHECKED = {"pv_power_entity": "power", "thermal_power_entity": "power", "power_consumption_entity": "power",
           "indoor_temp_entity": "temp", "outdoor_temp_entity": "temp", "outlet_temp_entity": "temp",
           "inlet_temp_entity": "temp"}


def _dt(t: float) -> datetime:
    return datetime.fromtimestamp(t, tz=timezone.utc)


def _value(state: Any, binary: bool) -> float:
    """A real value of the sensor, NaN for "unavailable" and the like."""
    s = str(state if state is not None else "").strip().lower()
    if binary:
        return float(s in ("on", "true", "1")) if s and s not in ("unavailable", "unknown", "none") else np.nan
    try:
        v = float(s)
    except ValueError:
        return np.nan
    return v if np.isfinite(v) else np.nan


def _rows(client: Any, wanted: Dict[str, Dict[str, Any]], start: float, end: float
          ) -> Optional[Dict[str, List[Tuple[float, float]]]]:
    """``{target: [(epoch, value)]}`` from Home Assistant itself; None when it did not answer."""
    out: Dict[str, List[Tuple[float, float]]] = {tg: [] for tg in wanted}
    plain = [tg for tg in wanted if "#" not in tg]
    if plain:
        raw = client.get_history_bulk(sorted({wanted[tg]["entity"] for tg in plain}), _dt(start), _dt(end))
        if raw is None:
            return None
        by_entity: Dict[str, List[Dict[str, Any]]] = {}
        for hist in raw:
            eid = next((r.get("entity_id") for r in hist if r.get("entity_id")), None)
            if eid:
                by_entity.setdefault(eid, []).extend(hist)
        for tg in plain:
            for r in by_entity.get(wanted[tg]["entity"], []):
                ts = r.get("last_changed") or r.get("last_updated")
                if ts:
                    out[tg].append((ho._ts(ts), _value(r.get("state"), bool(wanted[tg].get("binary")))))
    for tg in wanted:
        if "#" in tg:
            hist = client.get_attribute_history(wanted[tg]["entity"], tg.split("#")[1], _dt(start), _dt(end))
            if hist is None:
                return None
            out[tg] = [(ho._ts(ts), float(v)) for ts, v in hist]
    return {tg: sorted(v) for tg, v in out.items()}


def first_values(client: Any, targets: Dict[str, Dict[str, Any]], start: float, end: float
                 ) -> Optional[Dict[str, float]]:
    """Time of the first real value in Home Assistant per target, day by day so that no answer gets large.

    The day after must have one too (Home Assistant repeats an unchanged state at the start of a request),
    so a few stray rows long ago do not switch the import off."""
    found: Dict[str, float] = {}
    seen: Dict[str, float] = {}
    fails, t = 0, start
    while t < end and len(found) < len(targets):
        rows = _rows(client, {tg: i for tg, i in targets.items() if tg not in found}, t, min(t + DAY, end))
        fails = fails + 1 if rows is None else 0
        if fails >= MAX_FAILS:
            return None
        for tg, hist in (rows or {}).items():
            first = next((ts for ts, v in hist if np.isfinite(v)), None)
            if first is None:
                seen.pop(tg, None)
            elif tg in seen:
                found[tg] = seen[tg]
            else:
                seen[tg] = max(first, t)
        t += DAY
    return {**seen, **found}                              # seen only: began on the last day of the import


def compare(kind: str, imp: Tuple[np.ndarray, np.ndarray], ha: Tuple[np.ndarray, np.ndarray], start: float,
            end: float) -> Optional[Dict[str, Any]]:
    """Import against Home Assistant over the minutes both know; None when there is too little."""
    a, b = (ii.to_minutes(np.asarray(t, dtype=float), np.asarray(v, dtype=float), start, end).to_numpy()
            for t, v in (imp, ha))
    ok = np.isfinite(a) & np.isfinite(b)
    hours = float(ok.sum()) / 60.0
    if hours < MIN_HOURS:
        return None
    ma, mb = float(a[ok].mean()), float(b[ok].mean())
    out: Dict[str, Any] = {"hours": round(hours, 1), "import": round(ma, 3), "ha": round(mb, 3), "kind": kind}
    if kind == "power":
        if max(abs(ma), abs(mb)) * hours / 1000.0 < MIN_KWH:
            return None
        rel = (ma - mb) / max(abs(mb), 1e-6)
        out.update(rel=round(rel, 3), differs=abs(rel) >= POWER_SHARE)
    else:
        out.update(diff=round(ma - mb, 3), differs=abs(ma - mb) >= TEMP_K)
    return out


def known() -> bool:
    """Whether the hand-over was searched already (0.107.0); an import applied before 0.106.1, or a search
    Home Assistant did not answer, has none and is searched again every night.  True without an import."""
    man = ii.load_manifest()
    return not man or not man.get("from") or "ha" in man


def update(client: Any, progress: Optional[Callable[[], None]] = None) -> Dict[str, Any]:
    """Search the hand-over of every imported sensor, compare the common days, keep both in the manifest."""
    man = ii.load_manifest()
    if not man:
        return {"status": "skipped", "reason": "no import"}
    client = client._client if isinstance(client, ho.HistoryOverlay) else client      # never the import itself
    targets = {}
    for tg, info in (man.get("targets") or {}).items():
        entity = ii.option_entity(tg)
        if entity and info.get("to"):
            targets[tg] = {"entity": entity, "binary": bool(info.get("binary")), "from": float(info["from"]),
                           "to": float(info["to"])}
    if not targets:
        return {"status": "ok", "targets": 0}
    found = first_values(client, targets, min(i["from"] for i in targets.values()),
                         max(i["to"] for i in targets.values()))
    if found is None:
        return {"status": "error", "reason": "Home Assistant history not available"}
    man["ha"] = {tg: {"entity": targets[tg]["entity"], "from": t} for tg, t in found.items()}
    man["check"] = {}
    arrays = (ho._state() or {}).get("arrays") or {}
    for tg in [k for k in CHECKED if k in found and k in arrays]:
        end = targets[tg]["to"]
        start = max(found[tg], targets[tg]["from"], end - CHECK_DAYS * DAY)
        hist: List[Tuple[float, float]] = []
        t = start
        while t < end:                                    # day by day here too
            day = (_rows(client, {tg: targets[tg]}, t, min(t + DAY, end)) or {}).get(tg, [])
            if len({v for _, v in day if np.isfinite(v)}) < 2:
                day = [(t, np.nan)]                       # stands still all day: a dead sensor is no measure
            hist += day
            t += DAY
        if end > start and hist:
            res = compare(CHECKED[tg], arrays[tg], tuple(np.asarray(x) for x in zip(*sorted(hist))), start, end)
            if res:
                man["check"][tg] = res
    ii.update_manifest(ha=man["ha"], check=man["check"])      # the areas may have changed meanwhile (0.108.0)
    differs = sorted(tg for tg, c in man["check"].items() if c["differs"])
    LOGGER.info("History import: Home Assistant takes over for %d of %d sensors%s", len(found), len(targets),
                f"; import differs: {', '.join(differs)}" if differs else "")
    return {"status": "ok", "targets": len(found), "differs": differs,
            "replaced": sum(t < targets[tg]["to"] for tg, t in found.items())}
