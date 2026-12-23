"""History overlay: imported InfluxDB history served as if it came from Home Assistant (0.40.0).

Every calculation reads the history through ``get_history_bulk`` / ``get_attribute_history`` of
the HA client.  :func:`floortwin.ha.create_ha_client` wraps the client in :class:`HistoryOverlay`
when an import was applied (:mod:`floortwin.influx_import`).  For an entity whose sensor is in the
import, the overlay answers from the import inside the time it covers and from HA outside it.  Where HA
has values of its own it comes first (0.106.1, :mod:`floortwin.import_ha`): the import ends at the first one;
days that are not suitable for heating (summer) are served as "unavailable" unless a calculation
asks for them (:func:`day_classes`, 0.41.0).  0.108.0: a calculation names its area (:func:`area`); an area the
owner separated from the import (``separated`` in the manifest) sees Home Assistant alone.  The sensor is
resolved through the current configuration, so the import follows a renamed entity.
"""

from __future__ import annotations

import logging
import os
import contextlib
import threading
from datetime import datetime, timezone
from typing import Any, Dict, FrozenSet, Iterable, Iterator, List, Optional, Tuple

import numpy as np


LOGGER = logging.getLogger(__name__)

_CACHE: Dict[str, Any] = {}
_LOCK = threading.Lock()
_CTX = threading.local()
ALL_CLASSES = frozenset(("heating", "cooling", "neutral"))
PV_TARGET = "pv_power_entity"


@contextlib.contextmanager
def day_classes(classes: Iterable[str]) -> Iterator[None]:
    """Serve only imported days of these classes in this thread (default: heating days; 0.41.0).
    ``dhw_calib`` reads all days, a cooling calculation the cooling days."""
    prev = getattr(_CTX, "classes", None)
    _CTX.classes = frozenset(classes)
    try:
        yield
    finally:
        _CTX.classes = prev


@contextlib.contextmanager
def area(name: str) -> Iterator[None]:
    """0.108.0: the reads of this thread belong to this area (``influx_import.AREAS``; default: the house)."""
    prev = getattr(_CTX, "area", None)
    _CTX.area = name
    try:
        yield
    finally:
        _CTX.area = prev


def separated() -> FrozenSet[str]:
    """Areas that do not use the import at present."""
    st = _state()
    return frozenset((st["manifest"].get("separated") or ()) if st else ())


def _hidden(st: Dict[str, Any], target: str) -> bool:
    """Whether this thread must not see the imported ``target``: its area, or the PV as a whole."""
    off = st["manifest"].get("separated") or ()
    return bool(off) and ((getattr(_CTX, "area", None) or "house") in off or (target == PV_TARGET and "pv" in off))


def _excluded(st: Dict[str, Any]) -> np.ndarray:
    """Intervals of the days this thread must not see (sorted)."""
    want = getattr(_CTX, "classes", None)
    if want is None:
        want = frozenset(("heating",)) if st["manifest"].get("heating_only", True) else ALL_CLASSES
    parts = [iv for cls, iv in st["intervals"].items() if cls not in want and len(iv)]
    if not parts:
        return np.zeros((0, 2))
    ex = np.concatenate(parts)
    return _merge_intervals(ex[np.argsort(ex[:, 0], kind="stable")])


def _merge_intervals(ex: np.ndarray) -> np.ndarray:
    """One interval per run of hidden days: a cooling day next to a neutral day used to give two
    touching intervals and two rows at the same time (0.41.2)."""
    out: List[List[float]] = []
    for a, b in ex.tolist():
        if out and a <= out[-1][1]:
            out[-1][1] = max(out[-1][1], b)
        else:
            out.append([a, b])
    return np.asarray(out, dtype=float).reshape(-1, 2)


def reset_cache() -> None:
    with _LOCK:
        _CACHE.clear()


def _state() -> Optional[Dict[str, Any]]:
    """Manifest and arrays (loaded once per process, reloaded when the manifest changes)."""
    from . import influx_import as ii
    path = os.path.join(ii.import_dir(), "manifest.json")
    try:
        mtime = os.path.getmtime(path)
    except OSError:
        return None
    with _LOCK:
        if _CACHE.get("mtime") == mtime:
            return _CACHE.get("state")
        man = ii.load_manifest()
        if not man:
            return None
        arrays = {}
        for target, info in (man.get("targets") or {}).items():
            try:
                with np.load(os.path.join(ii.applied_dir(), info["file"])) as z:
                    arrays[target] = (z["t"].astype("float64"), z["v"].astype("float64"))
            except (OSError, KeyError, ValueError):
                LOGGER.warning("History import: %s not readable", info.get("file"))
        intervals = {c: np.asarray(iv or [], dtype="float64").reshape(-1, 2)
                     for c, iv in (man.get("intervals") or {}).items()}
        if not intervals and man.get("excluded"):          # 0.40.0 manifest
            intervals = {"neutral": np.asarray(man["excluded"], dtype="float64").reshape(-1, 2)}
        state = {"manifest": man, "arrays": arrays, "intervals": intervals}
        _CACHE.update(mtime=mtime, state=state)
        return state


def _entity_of(target: str) -> str:
    from .influx_import import option_entity
    return option_entity(target)


def _ts(x: Any) -> float:
    if isinstance(x, (int, float)):
        return float(x)
    if isinstance(x, datetime):
        return (x if x.tzinfo else x.replace(tzinfo=timezone.utc)).timestamp()
    s = str(x).replace("Z", "+00:00")
    d = datetime.fromisoformat(s)
    return (d if d.tzinfo else d.replace(tzinfo=timezone.utc)).timestamp()


def _iso(t: float) -> str:
    return datetime.fromtimestamp(t, tz=timezone.utc).isoformat()


def _apply_excluded(t: np.ndarray, v: np.ndarray, excl: np.ndarray) -> Tuple[np.ndarray, np.ndarray]:
    """NaN over the excluded days; the value at each day's end comes back afterwards."""
    if not len(excl) or not len(t):
        return t, v
    keep = np.ones(len(t), dtype=bool)
    add_t, add_v = [], []
    for a, b in excl:
        if b < t[0] or a > t[-1]:
            continue
        keep &= ~((t >= a) & (t < b))
        add_t.append(a)
        add_v.append(np.nan)
        i = np.searchsorted(t, b, side="right") - 1
        if i >= 0 and (i + 1 >= len(t) or t[i + 1] > b):
            add_t.append(b)
            add_v.append(v[i])
    if not add_t:
        return t, v
    t2 = np.concatenate([t[keep], np.asarray(add_t)])
    v2 = np.concatenate([v[keep], np.asarray(add_v)])
    o = np.argsort(t2, kind="stable")
    t2, v2 = t2[o], v2[o]
    last = np.append(t2[1:] != t2[:-1], True)        # one row per time (the last), never duplicates
    return t2[last], v2[last]


def _handover(st: Dict[str, Any], target: str) -> float:
    """Time of the first value Home Assistant has itself (inf = none known, or found for another entity)."""
    h = (st["manifest"].get("ha") or {}).get(target) or {}
    return float(h["from"]) if h.get("from") and h.get("entity") == _entity_of(target) else float("inf")


def _range(st: Dict[str, Any], target: str) -> Optional[Tuple[float, float]]:
    """Time the import serves: to its end, or to just before Home Assistant's first value (0.106.1)."""
    t = st["arrays"][target][0]
    if not len(t):
        return None
    lo, hi = float(t[0]), min(float(t[-1]), _handover(st, target) - 1e-3)
    return (lo, hi) if hi >= lo else None


def imported(target: str, start: float, end: float) -> Optional[List[Tuple[float, float]]]:
    """(epoch s, value) of the import for [start, end] (with the state at ``start``), None when
    the target is not imported; NaN = unavailable."""
    st = _state()
    if not st or target not in st["arrays"] or _hidden(st, target):
        return None
    t, v = st["arrays"][target]
    served = _range(st, target)
    if served is None:
        return None
    lo, hi = served
    a, b = max(start, lo), min(end, hi)
    if a > b:
        return []
    i0 = max(0, np.searchsorted(t, a, side="right") - 1)
    i1 = np.searchsorted(t, b, side="right")
    ts, vs = t[i0:i1], v[i0:i1]
    ts, vs = _apply_excluded(ts, vs, _excluded(st))
    inw = ts <= b                                    # a restored value after an excluded run may lie past b
    ts, vs = ts[inw], vs[inw]
    if len(ts) and ts[0] < a:
        ts = ts.copy()
        ts[0] = a                                    # the state at the window start, as HA does
    return list(zip(ts.tolist(), vs.tolist()))


def coverage(target: str) -> Optional[Tuple[float, float]]:
    st = _state()
    if not st or target not in st["arrays"] or _hidden(st, target):
        return None
    return _range(st, target)


def import_ends(targets: Iterable[str]) -> Optional[float]:
    """0.108.0: until when the import can have been used for these sensors, whatever the areas say; None
    when none of them is imported."""
    st = _state()
    ends = [r[1] for r in (_range(st, tg) for tg in targets if tg in st["arrays"]) if r] if st else []
    return max(ends) if ends else None


def _state_str(v: float, binary: bool) -> str:
    if v is None or not np.isfinite(v):
        return "unavailable"
    if binary:
        return "on" if v > 0.5 else "off"
    return repr(round(float(v), 4))


class HistoryOverlay:
    """HA client with the imported history laid over its history requests."""

    def __init__(self, client: Any) -> None:
        self._client = client

    def __getattr__(self, name: str) -> Any:
        return getattr(self._client, name)

    def _targets(self, entity_ids: List[str]) -> Dict[str, str]:
        st = _state()
        if not st:
            return {}
        out = {}
        for target in st["arrays"]:
            if "#" in target or _hidden(st, target):
                continue
            eid = _entity_of(target)
            if eid and eid in entity_ids:
                out[eid] = target
        return out

    def get_history_bulk(self, entity_ids: List[str], start_time: datetime,
                         end_time: Optional[datetime] = None, timeout: float = 120) -> Optional[List[List[Dict[str, Any]]]]:
        ids = list(entity_ids)
        targets = self._targets(ids)
        if not targets:
            return self._client.get_history_bulk(ids, start_time, end_time, timeout=timeout)
        start = _ts(start_time)
        end = _ts(end_time) if end_time is not None else datetime.now(timezone.utc).timestamp()
        covs = {eid: coverage(tg) for eid, tg in targets.items()}
        inside = all(eid in covs and covs[eid] and covs[eid][0] <= start and end <= covs[eid][1] for eid in ids)
        if inside:
            raw: List[List[Dict[str, Any]]] = []          # wholly in the import: no HA request
        else:
            raw = self._client.get_history_bulk(ids, start_time, end_time, timeout=timeout)
            if raw is None:
                return None
        by_eid: Dict[str, List[Dict[str, Any]]] = {}
        for hist in raw or []:
            eid = next((r.get("entity_id") for r in hist if r.get("entity_id")), None)
            if eid:
                by_eid[eid] = list(hist)
        st = _state()
        for eid, target in targets.items():
            lo, hi = covs[eid] or (None, None)
            rows = []
            for r in by_eid.get(eid, []):
                ts = r.get("last_changed") or r.get("last_updated")
                try:
                    tt = _ts(ts)
                except (TypeError, ValueError):
                    continue
                if lo is not None and lo <= tt <= hi:
                    continue                             # the import covers this time
                rows.append((tt, {"entity_id": eid, "state": r.get("state"), "last_changed": ts}))
            binary = bool(((st or {}).get("manifest") or {}).get("targets", {}).get(target, {}).get("binary"))
            for tt, v in imported(target, start, end) or []:
                rows.append((tt, {"entity_id": eid, "state": _state_str(v, binary), "last_changed": _iso(tt)}))
            rows.sort(key=lambda x: x[0])
            by_eid[eid] = [r for _, r in rows]
        return [by_eid[e] for e in ids if by_eid.get(e)]

    def get_attribute_history(self, entity_id: str, attribute: str, start_time: datetime,
                              end_time: Optional[datetime] = None, timeout: float = 120) -> Optional[List[tuple]]:
        st = _state()
        target = None
        if st:
            target = next((tg for tg in st["arrays"] if "#" in tg and tg.split("#")[1] == attribute
                           and _entity_of(tg) == entity_id and not _hidden(st, tg)), None)
        if target is None:
            return self._client.get_attribute_history(entity_id, attribute, start_time, end_time, timeout=timeout)
        start = _ts(start_time)
        end = _ts(end_time) if end_time is not None else datetime.now(timezone.utc).timestamp()
        lo, hi = coverage(target) or (None, None)
        out: List[tuple] = []
        if lo is None or start < lo or end > hi:
            raw = self._client.get_attribute_history(entity_id, attribute, start_time, end_time, timeout=timeout)
            for ts, v in raw or []:
                try:
                    tt = _ts(ts)
                except (TypeError, ValueError):
                    continue
                if lo is None or not (lo <= tt <= hi):
                    out.append((ts, v))
        for tt, v in imported(target, start, end) or []:
            if np.isfinite(v):
                out.append((_iso(tt), float(v)))
        out.sort(key=lambda x: _ts(x[0]))
        return out
