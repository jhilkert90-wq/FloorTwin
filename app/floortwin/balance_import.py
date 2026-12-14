"""Heating-circuit history import for the page Heizkreise (0.52.0).

Owner 2026-12-08: the nights of the balancing should also come from CSV files (several files, pick
which series are used and which sensor each one stands for), like the data import.  The files are
read with :func:`floortwin.influx_import.read_files` (InfluxDB CSV, HA history export, wide tables,
.gz / .zip).  The targets are the sensors of the balancing setup: room sensors, return sensors of
the circuits, supply sensors of the distributors.

Store ``<DATA_DIR>/balance_import/``: ``files/`` (uploads; 0.53.1: the data-import folder
``import/files`` is read too, ``selection.json`` says which files are used), ``series/`` (one .npz per series of the
last analysis), ``analysis.json``, ``mapping.json`` (series → {use, entity}), ``applied/`` (one .npz
per sensor) and ``manifest.json``.  :class:`Overlay` serves the applied series through
``get_history_bulk`` as if they came from Home Assistant (inside the time they cover; HA outside),
so the night evaluation reads them like any other night.
"""

from __future__ import annotations

import json
import logging
import os
import re
import threading
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Tuple

import numpy as np

from . import config
from . import influx_import as ii
from .i18n import N_, t

LOGGER = logging.getLogger(__name__)

DIR_NAME = "balance_import"
_CACHE: Dict[str, Any] = {}
_LOCK = threading.Lock()


# -- paths and files -------------------------------------------------------------------------------
def base_dir() -> str:
    return os.path.join(str(config.DATA_DIR), DIR_NAME)


def files_dir() -> str:
    return os.path.join(base_dir(), "files")


def _p(*names: str) -> str:
    return os.path.join(base_dir(), *names)


def _dirs() -> Dict[str, str]:
    return {"upload": files_dir(), "import": ii.files_dir()}


def load_selection() -> Dict[str, bool]:
    return {str(k): bool(v) for k, v in (_read_json(_p("selection.json")) or {}).items()}


def save_selection(sel: Dict[str, bool]) -> None:
    _write_json(_p("selection.json"), {str(k): bool(v) for k, v in sel.items()})


def list_files() -> List[Dict[str, Any]]:
    """0.53.1: own uploads and the files of the data-import folder (``import/files``, where large
    files are copied with Samba), each with its key ``<source>/<name>`` and whether it is used
    (selected unless deselected on the page)."""
    sel = load_selection()
    out = []
    for src, d in _dirs().items():
        for f in ii.list_files(d):
            key = f"{src}/{f['name']}"
            out.append({"key": key, "name": f["name"], "source": src, "path": os.path.join(d, f["name"]),
                        "bytes": f["bytes"], "use": sel.get(key, True)})
    return out


def save_upload(name: str, data: Any) -> str:
    return ii.save_upload(name, data, files_dir())


def remove_file(name: str) -> None:
    """Remove an own upload; files of the data-import folder belong to the model import and are
    never deleted from here."""
    ii.remove_file(name, files_dir())


def _read_json(path: str) -> Optional[Dict[str, Any]]:
    try:
        with open(path, encoding="utf-8") as fh:
            return json.load(fh)
    except (OSError, ValueError):
        return None


def _write_json(path: str, obj: Any) -> None:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path + ".tmp", "w", encoding="utf-8") as fh:
        json.dump(obj, fh, indent=1, default=float)
    os.replace(path + ".tmp", path)


def _safe(s: str) -> str:
    return re.sub(r"[^A-Za-z0-9_.-]", "_", s)[:80]


# -- targets ---------------------------------------------------------------------------------------
def targets(setup: Any) -> Dict[str, str]:
    """Sensor → label of the balancing setup (rooms, returns, supplies), in page order."""
    out: Dict[str, str] = {}
    if setup is None:
        return out
    for r in setup.rooms:
        if r.entity:
            out.setdefault(r.entity, t("Raum {name}", name=r.name))
    for c in setup.circuits:
        if c.return_entity:
            out.setdefault(c.return_entity, t("Rücklauf {name}", name=c.name))
    for d in setup.distributors:
        if d.supply_entity:
            out.setdefault(d.supply_entity, t("Vorlauf {name}", name=d.name))
    return out


def _obj(eid: str) -> str:
    return eid.split(".", 1)[1] if "." in eid else eid


def suggest(sid: str, entities: List[str]) -> Optional[str]:
    """The sensor a series most likely is: same entity id, the entity id plus a field, or the same
    object id (an InfluxDB tag without domain, a wide-table column)."""
    s = sid.strip()
    for e in entities:
        if s == e or s.startswith(e + ".") or s == _obj(e) or s.lower() == _obj(e).lower():
            return e
    return None


# -- analysis and mapping --------------------------------------------------------------------------
def analyse(setup: Any, keys: Optional[List[str]] = None) -> Dict[str, Any]:
    """Read the selected files (or ``keys``), keep every series and describe it (``analysis.json``)."""
    files = [f for f in list_files() if (f["key"] in keys if keys is not None else f["use"])]
    paths = [f["path"] for f in files]
    series, layouts = ii.read_files(paths)
    sdir = _p("series")
    os.makedirs(sdir, exist_ok=True)
    for f in os.listdir(sdir):
        os.remove(os.path.join(sdir, f))
    ents = list(targets(setup))
    rows = []
    for i, (sid, s) in enumerate(sorted(series.items())):
        t, v = s["t"], s["v"]
        fname = f"{i:04d}_{_safe(sid)}.npz"
        np.savez_compressed(os.path.join(sdir, fname), t=t, v=v)
        fin = v[np.isfinite(v)]
        rows.append({"id": sid, "file": fname, "unit": s.get("unit"), "files": sorted(set(s.get("files") or [])),
                     "from": float(t[0]), "to": float(t[-1]), "points": int(len(t)),
                     "step_s": round(ii.median_step(t), 1),
                     "min": float(fin.min()) if len(fin) else None, "max": float(fin.max()) if len(fin) else None,
                     "suggested": suggest(sid, ents)})
    out = {"analysed_at": datetime.now(timezone.utc).isoformat(), "files": [f["key"] for f in files],
           "layouts": layouts, "series": rows}
    _write_json(_p("analysis.json"), out)
    LOGGER.info("Heating-circuit import: %d series from %d files", len(rows), len(layouts))
    return out


def load_analysis() -> Optional[Dict[str, Any]]:
    return _read_json(_p("analysis.json"))


def load_mapping(analysis: Optional[Dict[str, Any]] = None) -> Dict[str, Dict[str, Any]]:
    """Series → {use, entity}; series not in the stored mapping get the suggestion (used if any)."""
    stored = _read_json(_p("mapping.json")) or {}
    analysis = analysis if analysis is not None else load_analysis()
    out: Dict[str, Dict[str, Any]] = {}
    for r in (analysis or {}).get("series", []):
        m = stored.get(r["id"])
        out[r["id"]] = ({"use": bool(m.get("use")), "entity": m.get("entity") or ""} if m
                        else {"use": bool(r.get("suggested")), "entity": r.get("suggested") or ""})
    return out


def save_mapping(mapping: Dict[str, Dict[str, Any]]) -> None:
    _write_json(_p("mapping.json"), mapping)


def apply(mapping: Optional[Dict[str, Dict[str, Any]]] = None) -> Dict[str, Any]:
    """Write one series per sensor from the used series (several series of one sensor are joined,
    the later file wins on equal times) and the manifest the overlay reads."""
    analysis = load_analysis() or {"series": []}
    mapping = mapping if mapping is not None else load_mapping(analysis)
    by_id = {r["id"]: r for r in analysis["series"]}
    parts: Dict[str, List[Tuple[np.ndarray, np.ndarray]]] = {}
    sources: Dict[str, List[str]] = {}
    for sid, m in mapping.items():
        if not m.get("use") or not m.get("entity") or sid not in by_id:
            continue
        with np.load(_p("series", by_id[sid]["file"])) as z:
            parts.setdefault(m["entity"], []).append((z["t"].astype("float64"), z["v"].astype("float64")))
        sources.setdefault(m["entity"], []).append(sid)
    adir = _p("applied")
    os.makedirs(adir, exist_ok=True)
    for f in os.listdir(adir):
        os.remove(os.path.join(adir, f))
    ents: Dict[str, Any] = {}
    for eid, ps in parts.items():
        t = np.concatenate([p[0] for p in ps])
        v = np.concatenate([p[1] for p in ps])
        order = np.argsort(t, kind="stable")
        t, v = t[order], v[order]
        keep = np.r_[t[1:] != t[:-1], True]
        t, v = t[keep], v[keep]
        if not len(t):
            continue
        fname = f"{_safe(eid)}.npz"
        np.savez_compressed(os.path.join(adir, fname), t=t, v=v)
        ents[eid] = {"file": fname, "from": float(t[0]), "to": float(t[-1]), "points": int(len(t)),
                     "sources": sources[eid]}
    man = {"applied_at": datetime.now(timezone.utc).isoformat(), "entities": ents}
    save_mapping(mapping)
    _write_json(_p("manifest.json"), man)
    return man


def clear() -> None:
    """Withdraw the applied import (the files and the analysis stay)."""
    for name in ("manifest.json",):
        try:
            os.remove(_p(name))
        except OSError:
            pass
    adir = _p("applied")
    if os.path.isdir(adir):
        for f in os.listdir(adir):
            os.remove(os.path.join(adir, f))


def load_manifest() -> Optional[Dict[str, Any]]:
    return _read_json(_p("manifest.json"))


# -- serving ---------------------------------------------------------------------------------------
def _state() -> Optional[Dict[str, Tuple[np.ndarray, np.ndarray]]]:
    path = _p("manifest.json")
    try:
        mtime = os.path.getmtime(path)
    except OSError:
        return None
    with _LOCK:
        if _CACHE.get("key") == (path, mtime):
            return _CACHE.get("arrays")
        man = load_manifest() or {}
        arrays = {}
        for eid, info in (man.get("entities") or {}).items():
            try:
                with np.load(_p("applied", info["file"])) as z:
                    arrays[eid] = (z["t"].astype("float64"), z["v"].astype("float64"))
            except (OSError, KeyError, ValueError):
                LOGGER.warning("Heating-circuit import: %s not readable", info.get("file"))
        _CACHE.update(key=(path, mtime), arrays=arrays)
        return arrays


def active() -> bool:
    return bool(_state())


def coverage() -> Optional[Tuple[float, float]]:
    """(first, last) epoch seconds over all applied sensors, None without an import."""
    st = _state()
    if not st:
        return None
    return min(float(t[0]) for t, _ in st.values()), max(float(t[-1]) for t, _ in st.values())


def _ts(x: Any) -> float:
    if isinstance(x, datetime):
        return (x if x.tzinfo else x.replace(tzinfo=timezone.utc)).timestamp()
    if isinstance(x, (int, float)):
        return float(x)
    d = datetime.fromisoformat(str(x).replace("Z", "+00:00"))
    return (d if d.tzinfo else d.replace(tzinfo=timezone.utc)).timestamp()


def _iso(t: float) -> str:
    return datetime.fromtimestamp(t, tz=timezone.utc).isoformat()


class Overlay:
    """HA client whose ``get_history_bulk`` answers the imported sensors from the import inside the
    time it covers (HA outside it); everything else is passed through."""

    def __init__(self, client: Any) -> None:
        self._client = client

    def __getattr__(self, name: str) -> Any:
        return getattr(self._client, name)

    def get_history_bulk(self, entity_ids: List[str], start_time: datetime, end_time: Optional[datetime] = None,
                         timeout: float = 120) -> Optional[List[List[Dict[str, Any]]]]:
        ids = list(entity_ids)
        st = _state() or {}
        mine = [e for e in ids if e in st]
        if not mine:
            return self._client.get_history_bulk(ids, start_time, end_time, timeout=timeout)
        start = _ts(start_time)
        end = _ts(end_time) if end_time is not None else datetime.now(timezone.utc).timestamp()
        inside = {e for e in mine if st[e][0][0] <= start and end <= st[e][0][-1]}
        ask = [e for e in ids if e not in inside]
        raw = self._client.get_history_bulk(ask, start_time, end_time, timeout=timeout) if ask else []
        if raw is None:
            if any(e not in st for e in ask):
                return None                      # HA failed for sensors the import does not have
            raw = []
        by_eid: Dict[str, List[Dict[str, Any]]] = {}
        for hist in raw:
            eid = next((r.get("entity_id") for r in hist if r.get("entity_id")), None)
            if eid:
                by_eid[eid] = list(hist)
        for eid in mine:
            t, v = st[eid]
            lo, hi = float(t[0]), float(t[-1])
            rows = []
            for r in by_eid.get(eid, []):
                ts = r.get("last_changed") or r.get("last_updated")
                try:
                    tt = _ts(ts)
                except (TypeError, ValueError):
                    continue
                if not lo <= tt <= hi:
                    rows.append((tt, r))         # HA outside the imported time
            a, b = max(start, lo), min(end, hi)
            if a <= b:
                i0 = max(0, int(np.searchsorted(t, a, side="right")) - 1)
                i1 = int(np.searchsorted(t, b, side="right"))
                for k in range(i0, i1):
                    tt = max(float(t[k]), a)     # the state at the window start, as HA does
                    val = v[k]
                    rows.append((tt, {"entity_id": eid, "state": "unavailable" if not np.isfinite(val)
                                      else repr(round(float(val), 4)), "last_changed": _iso(tt)}))
            rows.sort(key=lambda x: x[0])
            by_eid[eid] = [r for _, r in rows]
        return [by_eid[e] for e in ids if by_eid.get(e)]


def wrap(client: Any) -> Any:
    """The client with the heating-circuit import laid over it (unchanged without one)."""
    return Overlay(client) if active() else client
