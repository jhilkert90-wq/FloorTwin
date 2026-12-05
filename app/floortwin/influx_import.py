"""History import from InfluxDB exports (0.40.0).

The owner keeps years of Home Assistant history in InfluxDB, while the HA recorder keeps only days.
This module reads CSV exports (several files, any of the usual layouts), finds every series, lines
them up in time, removes outliers, marks gaps, and – after the owner has given each series a sensor
of the current configuration on the dashboard – builds one cleaned series per sensor.  The history
overlay (:mod:`floortwin.history_overlay`) then serves them to every calculation that reads the HA
history.

Layouts detected:

* InfluxDB 1.x CLI / Chronograf (``influx -format csv``): ``name,tags,time,<fields>`` or
  ``name,time,<fields>``, repeated header lines for every series; the HA integration writes the
  unit as measurement, ``entity_id`` as tag and the state as field ``value`` (``state`` for text);
* InfluxDB 2.x annotated CSV: ``#datatype`` lines, ``_time,_value,_field,_measurement,entity_id``;
* wide CSV (e.g. Grafana): one time column and one column per series.

Files: ``<data_dir>/import/files`` (uploads, or copied there by hand for large exports).
"""

from __future__ import annotations

import csv
import gzip
import io
import json
import logging
import math
import os
import re
import zipfile
from datetime import datetime, timezone
from typing import Any, Dict, Iterable, Iterator, List, Optional, Tuple

import numpy as np
import pandas as pd

from . import config

LOGGER = logging.getLogger(__name__)

# -- targets: the sensors of the configuration a series can be given -------------------------------
# kind: room / temp / power (W) / freq / binary / humidity / minutes / flow
TARGETS: Dict[str, str] = {
    "indoor_temp_entity": "room",
    "outdoor_temp_entity": "temp",
    "outlet_temp_entity": "temp",
    "inlet_temp_entity": "temp",
    "flow_rate_entity": "flow",
    "thermal_power_entity": "power",
    "power_consumption_entity": "power",
    "pv_power_entity": "power",
    "hp_compressor_frequency_entity": "freq",
    "hp_source_temperature_entity": "temp",
    "hp_evaporator_temperature_entity": "temp",
    "hp_time_to_defrost_entity": "minutes",
    "defrost_status_entity": "binary",
    "dhw_status_entity": "binary",
    "dhw_load_temp_entity": "temp",
    "dhw_top_temp_entity": "temp",
    "disinfection_status_entity": "binary",
    "fireplace_status_entity": "binary",
    "fireplace_temp_entity": "temp",
    "sun_protection_entity": "binary",
    "openweathermap_temp_entity#humidity": "humidity",     # attribute of the weather entity
    "helper:dhw_heat": "power",                            # only for derivations
    "helper:heating_heat": "power",
}
HELPERS = ("helper:dhw_heat", "helper:heating_heat")
ROOM_TARGET = "indoor_temp_entity"

LIMITS = {"room": (5.0, 35.0), "temp": (-40.0, 95.0), "power": (-20000.0, 60000.0), "freq": (0.0, 150.0),
          "humidity": (0.0, 100.0), "minutes": (0.0, 10000.0), "flow": (0.0, 10000.0), "binary": (0.0, 1.0)}
HAMPEL_WINDOW = "30min"
HAMPEL_K = 5.0                  # |x − median| > K · 1.4826 · MAD ...
HAMPEL_MIN_K = 2.0              # ... and more than this many K
GAP_MIN_S = 3600.0              # an analog series silent this long (or 20 median steps) has a gap
GAP_STEPS = 20.0
GLOBAL_GAP_S = 1800.0           # all series silent this long: HA was down
HEATING_OUTDOOR_C = 18.0        # heating day: daily mean outdoor below this ...
HEATING_MIN_KWH = 1.0           # ... and at least this much floor heat
HEATING_OUTDOOR_ONLY_C = 15.0   # without thermal power: outdoor alone
BT16_DEFROST_C = 5.0            # evaporator above this while running = defrost (substitute)
FIRE_ON_C = 55.0                # fireplace temperature above this = burning (substitute)
DHW_HEAT_ON_W = 200.0           # DHW heat above this = charging (substitute)
TAG_COLUMNS = {"entity_id", "domain", "friendly_name", "friendly_name_str", "source", "unit_of_measurement",
               "unit_of_measurement_str", "device_class", "device_class_str", "state_class", "state_class_str",
               "icon", "icon_str", "host", "attribution", "attribution_str"}


# -- paths -----------------------------------------------------------------------------------------
def import_dir() -> str:
    return os.path.join(str(config.DATA_DIR), "import")


def files_dir() -> str:
    return os.path.join(import_dir(), "files")


def _p(name: str) -> str:
    return os.path.join(import_dir(), name)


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


def list_files() -> List[Dict[str, Any]]:
    d = files_dir()
    if not os.path.isdir(d):
        return []
    return [{"name": n, "bytes": os.path.getsize(os.path.join(d, n))} for n in sorted(os.listdir(d))
            if os.path.isfile(os.path.join(d, n)) and not n.startswith(".")]


def save_upload(name: str, data: bytes) -> str:
    os.makedirs(files_dir(), exist_ok=True)
    path = os.path.join(files_dir(), os.path.basename(name) or "upload.csv")
    with open(path, "wb") as fh:
        fh.write(data)
    return path


def remove_file(name: str) -> None:
    try:
        os.remove(os.path.join(files_dir(), os.path.basename(name)))
    except OSError:
        pass


# -- reading ---------------------------------------------------------------------------------------
def _text_streams(path: str) -> Iterator[Tuple[str, io.TextIOBase]]:
    """(name, text stream) of a file; zip archives give one stream per CSV inside."""
    if path.lower().endswith(".zip"):
        with zipfile.ZipFile(path) as zf:
            for n in zf.namelist():
                if n.endswith("/") or not n.lower().endswith((".csv", ".txt", ".csv.gz")):
                    continue
                raw = zf.open(n)
                if n.lower().endswith(".gz"):
                    raw = gzip.GzipFile(fileobj=raw)
                yield n, io.TextIOWrapper(raw, encoding="utf-8", errors="replace", newline="")
        return
    if path.lower().endswith(".gz"):
        yield os.path.basename(path), io.TextIOWrapper(gzip.open(path, "rb"), encoding="utf-8", errors="replace",
                                                       newline="")
        return
    yield os.path.basename(path), open(path, encoding="utf-8", errors="replace", newline="")


def _num(s: str) -> Optional[float]:
    if s is None:
        return None
    t = s.strip().lower()
    if t in ("on", "true", "home", "open", "heat", "heating"):
        return 1.0
    if t in ("off", "false", "not_home", "closed", "idle"):
        return 0.0
    if not t or t in ("unavailable", "unknown", "none", "nan", "null"):
        return None
    try:
        v = float(t.replace(",", ".")) if t.count(",") == 1 and "." not in t else float(t)
    except ValueError:
        return None
    return v if math.isfinite(v) else None


def _tags(s: str) -> Dict[str, str]:
    out = {}
    for part in (s or "").split(","):
        if "=" in part:
            k, v = part.split("=", 1)
            out[k.strip()] = v.strip()
    return out


class _Collector:
    def __init__(self) -> None:
        self.times: Dict[str, List[str]] = {}
        self.values: Dict[str, List[float]] = {}
        self.units: Dict[str, str] = {}

    def add(self, sid: str, t: str, v: Optional[float], unit: Optional[str] = None) -> None:
        if v is None or not t:
            return
        self.times.setdefault(sid, []).append(t)
        self.values.setdefault(sid, []).append(v)
        if unit and sid not in self.units:
            self.units[sid] = unit


def _sid(entity: Optional[str], domain: Optional[str], measurement: Optional[str], field: str) -> str:
    """Series id: the HA entity (``domain.object_id``; the HA influx integration stores the object id
    as tag ``entity_id`` and the domain as tag ``domain``), else the measurement; plus the field
    unless it is the state itself."""
    if entity:
        base = f"{domain}.{entity}" if domain and "." not in entity else entity
    else:
        base = measurement or "series"
    if field.lower() in ("value", "state", "_value", ""):
        return base
    return f"{base}.{field}"


def _looks_unit(m: str) -> bool:
    return bool(m) and (m in ("°C", "°F", "W", "kW", "kWh", "Wh", "%", "Hz", "min", "h", "l/min", "l/h", "m³/h",
                              "K", "A", "V") or not re.fullmatch(r"[a-z_]+", m))


def _parse_stream(stream: Iterable[str], col: _Collector) -> str:
    """Parse one CSV stream into ``col``; returns the detected layout."""
    reader = csv.reader(stream)
    header: Optional[List[str]] = None
    layout = "unknown"
    for row in reader:
        if not row or all(not c.strip() for c in row):
            continue
        first = row[0].strip()
        if first.startswith("#"):
            layout = "influx2"
            header = None
            continue
        low = [c.strip().lower() for c in row]
        is_head = ("_time" in low and "_value" in low) or (low[0] == "name" and "time" in low)
        if header is None or is_head:               # influx repeats the header for every series
            header = [c.strip() for c in row]
            if "_time" in low and "_value" in low:
                layout = "influx2"
            elif low[0] == "name" and "time" in low:
                layout = "influx1"
            elif layout == "unknown":
                layout = "wide"
            continue
        rec = dict(zip(header, row))
        hl = {h.lower(): h for h in header}
        if layout == "influx2":
            ent = rec.get(hl.get("entity_id", ""), "") or None
            dom = rec.get(hl.get("domain", ""), "") or None
            meas = rec.get(hl.get("_measurement", ""), "") or None
            field = rec.get(hl.get("_field", ""), "value")
            col.add(_sid(ent, dom, meas, field), rec.get(hl["_time"], ""), _num(rec.get(hl["_value"], "")),
                    meas if meas and _looks_unit(meas) else None)
        elif layout == "influx1":
            meas = rec.get(hl["name"], "") or None
            tags = _tags(rec.get(hl.get("tags", ""), "")) if "tags" in hl else {}
            ent = tags.get("entity_id") or rec.get(hl.get("entity_id", ""), "") or None
            dom = tags.get("domain") or rec.get(hl.get("domain", ""), "") or None
            t = rec.get(hl["time"], "")
            for h in header:
                k = h.lower()
                if k in ("name", "tags", "time") or k in TAG_COLUMNS or k.endswith("_str"):
                    continue
                v = _num(rec.get(h, ""))
                if v is None:
                    continue
                col.add(_sid(ent, dom, meas, "value" if k == "state" else h), t, v,
                        meas if meas and _looks_unit(meas) else None)
        else:                                       # wide: first time-like column + series columns
            tcol = next((h for h in header if h.lower() in ("time", "_time", "timestamp", "date", "datetime", "zeit")),
                        header[0])
            t = rec.get(tcol, "")
            for h in header:
                if h == tcol:
                    continue
                col.add(h.strip(), t, _num(rec.get(h, "")))
    return layout


def _to_epoch(times: List[str]) -> np.ndarray:
    """Epoch seconds of influx time stamps (ns / µs / ms / s integers or ISO strings)."""
    s = pd.Series(times, dtype="object")
    num = pd.to_numeric(s, errors="coerce")
    if num.notna().all():
        v = num.to_numpy(dtype="float64")
        mx = float(np.nanmax(np.abs(v))) if len(v) else 0.0
        div = 1e9 if mx > 1e17 else 1e6 if mx > 1e14 else 1e3 if mx > 1e11 else 1.0
        return v / div
    ts = pd.to_datetime(s, utc=True, errors="coerce", format="ISO8601")
    if ts.isna().all():
        ts = pd.to_datetime(s, utc=True, errors="coerce", dayfirst=True)
    out = (ts - pd.Timestamp("1970-01-01", tz="UTC")).dt.total_seconds().to_numpy(dtype="float64")
    return out


def read_files(paths: Iterable[str]) -> Tuple[Dict[str, Dict[str, Any]], Dict[str, str]]:
    """All series of the files: ``{sid: {"t": epoch s, "v": values, "unit": str}}`` (sorted, merged
    over files, duplicate times dropped) and the layout per file."""
    series: Dict[str, Dict[str, Any]] = {}
    layouts: Dict[str, str] = {}
    for path in paths:
        for name, stream in _text_streams(path):
            col = _Collector()
            try:
                layouts[name] = _parse_stream(stream, col)
            finally:
                stream.close()
            for sid, ts in col.times.items():
                t = _to_epoch(ts)
                v = np.asarray(col.values[sid], dtype="float64")
                ok = np.isfinite(t)
                cur = series.setdefault(sid, {"t": [], "v": [], "unit": col.units.get(sid), "files": []})
                cur["t"].append(t[ok])
                cur["v"].append(v[ok])
                cur["files"].append(name)
                if not cur.get("unit"):
                    cur["unit"] = col.units.get(sid)
    for sid, s in series.items():
        t = np.concatenate(s["t"]) if s["t"] else np.zeros(0)
        v = np.concatenate(s["v"]) if s["v"] else np.zeros(0)
        order = np.argsort(t, kind="stable")
        t, v = t[order], v[order]
        if len(t):
            keep = np.r_[t[1:] != t[:-1], True]        # duplicate time: the last value wins
            t, v = t[keep], v[keep]
        s.update(t=t, v=v)
    return series, layouts


# -- analysis ----------------------------------------------------------------------------------------
def is_binary(v: np.ndarray) -> bool:
    u = np.unique(v[np.isfinite(v)])
    return 0 < len(u) <= 2 and set(u.tolist()) <= {0.0, 1.0}


def guess_kind(unit: Optional[str], v: np.ndarray) -> str:
    if is_binary(v):
        return "binary"
    u = (unit or "").strip()
    if u in ("°C", "°F", "K"):
        return "temp"
    if u in ("W", "kW"):
        return "power"
    if u == "Hz":
        return "freq"
    if u == "%":
        return "humidity"
    if u in ("min",):
        return "minutes"
    return "other"


def median_step(t: np.ndarray) -> float:
    d = np.diff(t)
    d = d[d > 0]
    return float(np.median(d)) if len(d) else 60.0


def gap_threshold(t: np.ndarray) -> float:
    return max(GAP_MIN_S, GAP_STEPS * median_step(t))


def gaps(t: np.ndarray, binary: bool) -> List[Tuple[float, float]]:
    """(last point before, first point after) of every gap of an analog series."""
    if binary or len(t) < 2:
        return []
    thr = gap_threshold(t)
    idx = np.where(np.diff(t) > thr)[0]
    return [(float(t[i]), float(t[i + 1])) for i in idx]


def global_gaps(series: Dict[str, Dict[str, Any]]) -> List[Tuple[float, float]]:
    """Times when no series wrote anything for ``GLOBAL_GAP_S`` (HA down)."""
    allt = [s["t"] for s in series.values() if len(s["t"])]
    if not allt:
        return []
    u = np.unique(np.concatenate(allt))
    idx = np.where(np.diff(u) > GLOBAL_GAP_S)[0]
    return [(float(u[i]), float(u[i + 1])) for i in idx]


def outliers(t: np.ndarray, v: np.ndarray, kind: str) -> np.ndarray:
    """Mask of points to drop: outside the physical limits; temperatures also by a Hampel filter
    (power and frequency not: defrost dips and starts are real)."""
    lo, hi = LIMITS.get(kind, (-1e12, 1e12))
    bad = ~np.isfinite(v) | (v < lo) | (v > hi)
    if kind in ("room", "temp") and len(v) >= 5:
        s = pd.Series(v, index=pd.to_datetime(t, unit="s", utc=True))
        s = s[~s.index.duplicated()]
        med = s.rolling(HAMPEL_WINDOW, center=True, min_periods=3).median()
        mad = (s - med).abs().rolling(HAMPEL_WINDOW, center=True, min_periods=3).median()
        dev = (s - med).abs()
        lim = np.maximum(HAMPEL_K * 1.4826 * mad.fillna(0.0), HAMPEL_MIN_K)
        hb = (dev > lim).fillna(False).to_numpy()
        if len(hb) == len(bad):
            bad = bad | hb
    return bad


def unit_factor(unit: Optional[str], target: Optional[str]) -> float:
    """Suggested factor from the series' unit to the sensor's unit (power sensors are in W)."""
    if target and TARGETS.get(target) == "power" and (unit or "").strip() == "kW":
        return 1000.0
    return 1.0


def _series_dir() -> str:
    return _p("series")


def _safe(sid: str) -> str:
    return re.sub(r"[^A-Za-z0-9_.-]", "_", sid)[:150]


def analyse(paths: Optional[List[str]] = None) -> Dict[str, Any]:
    """Read all files, cache the series and describe them (``analysis.json``)."""
    if paths is None:
        paths = [os.path.join(files_dir(), f["name"]) for f in list_files()]
    series, layouts = read_files(paths)
    os.makedirs(_series_dir(), exist_ok=True)
    for f in os.listdir(_series_dir()):
        os.remove(os.path.join(_series_dir(), f))
    known = {str(getattr(config, k.upper(), "") or ""): k for k in TARGETS if not k.startswith("helper:") and "#" not in k}
    known.pop("", None)
    rows = []
    for i, (sid, s) in enumerate(sorted(series.items())):
        t, v = s["t"], s["v"]
        if not len(t):
            continue
        fname = f"{i:04d}_{_safe(sid)}.npz"
        np.savez_compressed(os.path.join(_series_dir(), fname), t=t, v=v)
        kind = guess_kind(s.get("unit"), v)
        g = gaps(t, kind == "binary")
        ent = next((e for e in known if sid == e or sid == e.split(".", 1)[-1]), None)
        target = known.get(ent) if ent else None
        weather = str(config.OPENWEATHERMAP_TEMP_ENTITY or "")
        if target is None and weather and sid in (f"{weather}.humidity", f"{weather.split('.', 1)[-1]}.humidity"):
            target = "openweathermap_temp_entity#humidity"
        rows.append({
            "id": sid, "file": fname, "unit": s.get("unit"), "kind": kind, "files": sorted(set(s["files"])),
            "from": float(t[0]), "to": float(t[-1]), "points": int(len(t)), "step_s": round(median_step(t), 1),
            "gaps": len(g), "gap_hours": round(sum(b - a for a, b in g) / 3600.0, 1),
            "outliers": int(outliers(t, v, "room" if target == ROOM_TARGET else kind).sum()),
            "suggested": target, "factor": unit_factor(s.get("unit"), target),
            "min": float(np.nanmin(v)), "max": float(np.nanmax(v)),
        })
    out = {"analysed_at": datetime.now(timezone.utc).isoformat(), "layouts": layouts, "series": rows,
           "global_gaps": global_gaps(series)}
    _write_json(_p("analysis.json"), out)
    LOGGER.info("History import: %d series analysed from %d files", len(rows), len(layouts))
    return out


def load_analysis() -> Optional[Dict[str, Any]]:
    return _read_json(_p("analysis.json"))


def _load_series(row: Dict[str, Any]) -> Tuple[np.ndarray, np.ndarray]:
    with np.load(os.path.join(_series_dir(), row["file"])) as z:
        return z["t"].astype("float64"), z["v"].astype("float64")


# -- mapping (Speichern) ------------------------------------------------------------------------------
def default_mapping(analysis: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    analysis = analysis or load_analysis() or {"series": []}
    return {"assign": {r["id"]: {"target": r.get("suggested"), "factor": r.get("factor", 1.0)}
                       for r in analysis["series"]},
            "rt_method": "mean", "derive": {"defrost": True, "fireplace": True, "dhw": True, "thermal": True},
            "heating_only": True}


def load_mapping() -> Dict[str, Any]:
    m = _read_json(_p("mapping.json"))
    base = default_mapping()
    if not m:
        return base
    base["assign"].update({k: v for k, v in (m.get("assign") or {}).items() if k in base["assign"]})
    for k in ("rt_method", "heating_only"):
        if k in m:
            base[k] = m[k]
    base["derive"].update(m.get("derive") or {})
    base["saved_at"] = m.get("saved_at")
    return base


def save_mapping(mapping: Dict[str, Any]) -> None:
    m = dict(mapping)
    m["saved_at"] = datetime.now(timezone.utc).isoformat()
    _write_json(_p("mapping.json"), m)


# -- build (Übernehmen) -------------------------------------------------------------------------------
def _clean(t: np.ndarray, v: np.ndarray, kind: str, glob: List[Tuple[float, float]]) -> Tuple[np.ndarray, np.ndarray, Dict[str, int]]:
    """Drop outliers and add NaN markers at gaps (series and global); binary series hold their
    value across their own pauses but not across a global gap."""
    bad = outliers(t, v, kind)
    t, v = t[~bad], v[~bad]
    binary = kind == "binary"
    marks_t, marks_v = [], []
    step = max(60.0, median_step(t)) if len(t) > 1 else 60.0
    for a, b in gaps(t, binary):
        marks_t.append(a + step)
        marks_v.append(np.nan)
    for a, b in glob:
        if len(t) and t[0] <= a <= t[-1]:
            marks_t.append(a + 60.0)
            marks_v.append(np.nan)
            if binary:                              # hold the value again after the outage
                i = np.searchsorted(t, b, side="right") - 1
                if i >= 0 and (i + 1 >= len(t) or t[i + 1] > b):
                    marks_t.append(b)
                    marks_v.append(v[i])
    if marks_t:
        t = np.concatenate([t, np.asarray(marks_t)])
        v = np.concatenate([v, np.asarray(marks_v)])
        o = np.argsort(t, kind="stable")
        t, v = t[o], v[o]
    return t, v, {"outliers": int(bad.sum()), "gaps": len(gaps(t[np.isfinite(v)], binary))}


def _epoch(idx: pd.DatetimeIndex) -> np.ndarray:
    """Epoch seconds of a DatetimeIndex, whatever its resolution (s / ms / ns)."""
    return idx.as_unit("s").asi8.astype("float64")


def to_minutes(t: np.ndarray, v: np.ndarray, start: float, end: float) -> pd.Series:
    """1-min step-hold of an event series (NaN markers end the hold)."""
    idx = pd.date_range(pd.to_datetime(math.floor(start / 60) * 60, unit="s", utc=True),
                        pd.to_datetime(math.ceil(end / 60) * 60, unit="s", utc=True), freq="1min")
    if not len(t):
        return pd.Series(np.nan, index=idx)
    pos = np.searchsorted(t, _epoch(idx), side="right") - 1
    vals = np.where(pos >= 0, v[np.clip(pos, 0, len(v) - 1)], np.nan)
    return pd.Series(vals, index=idx)


def changes(s: pd.Series, decimals: int = 3) -> Tuple[np.ndarray, np.ndarray]:
    """Event arrays of a minute series: only changes (NaN starts a gap)."""
    v = s.to_numpy(dtype="float64")
    r = np.round(v, decimals)
    keep = np.ones(len(r), dtype=bool)
    if len(r) > 1:
        same = (r[1:] == r[:-1]) | (np.isnan(r[1:]) & np.isnan(r[:-1]))
        keep[1:] = ~same
    t = _epoch(s.index)[keep]
    return t.astype("float64"), r[keep]


def combine_rooms(parts: List[Tuple[np.ndarray, np.ndarray]], method: str) -> Tuple[np.ndarray, np.ndarray]:
    """Mean or median per minute over the rooms that have a value then (as the HA template)."""
    parts = [(t, v) for t, v in parts if len(t)]
    if not parts:
        return np.zeros(0), np.zeros(0)
    start = min(float(t[0]) for t, _ in parts)
    end = max(float(t[-1]) for t, _ in parts)
    cols = []
    for t, v in parts:
        m = to_minutes(t, v, start, end)
        stop = float(t[-1]) + (gap_threshold(t) if len(t) > 1 else GAP_MIN_S)
        m[_epoch(m.index) > stop] = np.nan           # a room whose series ends drops out
        cols.append(m)
    mins = pd.concat(cols, axis=1)
    agg = mins.median(axis=1, skipna=True) if method == "median" else mins.mean(axis=1, skipna=True)
    return changes(agg, 2)


def join_series(parts: List[Tuple[np.ndarray, np.ndarray]]) -> Tuple[np.ndarray, np.ndarray]:
    """Series of one sensor from several columns: the first covers its time, later ones fill the rest."""
    parts = [(t, v) for t, v in parts if len(t)]
    if not parts:
        return np.zeros(0), np.zeros(0)
    if len(parts) == 1:
        return parts[0]
    t_out, v_out = parts[0]
    for t, v in parts[1:]:
        lo, hi = float(t_out[0]), float(t_out[-1])
        sel = (t < lo) | (t > hi)
        t_out = np.concatenate([t_out, t[sel]])
        v_out = np.concatenate([v_out, v[sel]])
        o = np.argsort(t_out, kind="stable")
        t_out, v_out = t_out[o], v_out[o]
    return t_out, v_out


def derive(built: Dict[str, Tuple[np.ndarray, np.ndarray]], flags: Dict[str, bool]) -> Dict[str, Dict[str, Any]]:
    """Substitute sensors for targets without a column of their own (owner, 0.40.0)."""
    from . import hpprofile
    out: Dict[str, Dict[str, Any]] = {}

    def minutes(key: str, start: float, end: float) -> Optional[pd.Series]:
        if key not in built or not len(built[key][0]):
            return None
        return to_minutes(*built[key], start, end)

    def span(keys: List[str]) -> Optional[Tuple[float, float]]:
        ts = [built[k][0] for k in keys if k in built and len(built[k][0])]
        if not ts:
            return None
        return min(float(t[0]) for t in ts), max(float(t[-1]) for t in ts)

    if flags.get("thermal", True) and "thermal_power_entity" not in built and \
            ("helper:heating_heat" in built or "helper:dhw_heat" in built):
        sp = span(["helper:heating_heat", "helper:dhw_heat"])
        h = minutes("helper:heating_heat", *sp)
        d = minutes("helper:dhw_heat", *sp)
        tot = (h if h is not None else 0.0) + (d.fillna(0.0) if d is not None else 0.0) if h is not None else d
        t, v = changes(tot, 0)
        out["thermal_power_entity"] = {"t": t, "v": v, "from": "Heiz- + WW-Wärmeleistung"}
        built["thermal_power_entity"] = (t, v)
    if flags.get("defrost", True) and "defrost_status_entity" not in built:
        if "thermal_power_entity" in built:
            sp = span(["thermal_power_entity"])
            heat = minutes("thermal_power_entity", *sp) / 1000.0
            freq = minutes("hp_compressor_frequency_entity", *sp)
            if freq is None:
                freq = pd.Series(hpprofile.RUNNING_HZ + 1.0, index=heat.index)
            flag = hpprofile.defrost_from_heat(heat, freq).astype(float).where(heat.notna())
            t, v = changes(flag, 0)
            out["defrost_status_entity"] = {"t": t, "v": v, "from": "Wärmeleistung negativ"}
        elif "hp_evaporator_temperature_entity" in built:
            sp = span(["hp_evaporator_temperature_entity"])
            bt16 = minutes("hp_evaporator_temperature_entity", *sp)
            freq = minutes("hp_compressor_frequency_entity", *sp)
            run = (freq.fillna(0.0) > hpprofile.RUNNING_HZ) if freq is not None else True
            flag = ((bt16 > BT16_DEFROST_C) & run).astype(float).where(bt16.notna())
            t, v = changes(flag, 0)
            out["defrost_status_entity"] = {"t": t, "v": v, "from": "Verdampfer (BT16) > +5 °C"}
    if flags.get("fireplace", True) and "fireplace_status_entity" not in built and "fireplace_temp_entity" in built:
        sp = span(["fireplace_temp_entity"])
        temp = minutes("fireplace_temp_entity", *sp)
        t, v = changes((temp > FIRE_ON_C).astype(float).where(temp.notna()), 0)
        out["fireplace_status_entity"] = {"t": t, "v": v, "from": "Kamintemperatur > 55 °C"}
    if flags.get("dhw", True) and "dhw_status_entity" not in built and "helper:dhw_heat" in built:
        sp = span(["helper:dhw_heat"])
        heat = minutes("helper:dhw_heat", *sp)
        t, v = changes((heat > DHW_HEAT_ON_W).astype(float).where(heat.notna()), 0)
        out["dhw_status_entity"] = {"t": t, "v": v, "from": "WW-Wärmeleistung > 0,2 kW"}
    return out


def classify_days(built: Dict[str, Tuple[np.ndarray, np.ndarray]]) -> Dict[str, Any]:
    """Heating-suitable local days: daily mean outdoor < 18 °C and ≥ 1 kWh floor heat (owner:
    leave summer out).  Returns the classes per day and the excluded intervals."""
    if "outdoor_temp_entity" not in built and "thermal_power_entity" not in built:
        return {"days": {}, "excluded": [], "method": "none"}
    keys = [k for k in ("outdoor_temp_entity", "thermal_power_entity") if k in built and len(built[k][0])]
    start = min(float(built[k][0][0]) for k in keys)
    end = max(float(built[k][0][-1]) for k in keys)
    tz = datetime.now().astimezone().tzinfo
    out = to_minutes(*built["outdoor_temp_entity"], start, end) if "outdoor_temp_entity" in built else None
    heat = to_minutes(*built["thermal_power_entity"], start, end) if "thermal_power_entity" in built else None
    if heat is not None and "dhw_status_entity" in built:
        dhw = to_minutes(*built["dhw_status_entity"], start, end)
        heat = heat.where(~(dhw.fillna(0.0) > 0.5), 0.0)
    frame = pd.DataFrame({"out": out if out is not None else np.nan,
                          "heat": heat.clip(lower=0.0) / 1000.0 / 60.0 if heat is not None else np.nan})
    frame.index = frame.index.tz_convert(tz)
    daily = frame.groupby(frame.index.date).agg(out=("out", "mean"), heat=("heat", "sum"),
                                                n_heat=("heat", "count"))
    days, excluded = {}, []
    for d, r in daily.iterrows():
        has_heat = heat is not None and r["n_heat"] > 0
        if not np.isnan(r["out"]) and has_heat:
            ok = r["out"] < HEATING_OUTDOOR_C and r["heat"] >= HEATING_MIN_KWH
        elif not np.isnan(r["out"]):
            ok = r["out"] < HEATING_OUTDOOR_ONLY_C
        else:
            ok = has_heat and r["heat"] >= HEATING_MIN_KWH
        days[d.isoformat()] = "heating" if ok else "not_suitable"
        if not ok:
            a = pd.Timestamp(d).tz_localize(tz)
            b = a + pd.Timedelta(days=1)
            if excluded and abs(excluded[-1][1] - a.timestamp()) < 1:
                excluded[-1][1] = b.timestamp()
            else:
                excluded.append([a.timestamp(), b.timestamp()])
    return {"days": days, "excluded": excluded, "method": "outdoor+heat" if heat is not None else "outdoor"}


def applied_dir() -> str:
    return _p("applied")


def build(mapping: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """Build one cleaned series per sensor from the saved mapping; writes ``applied/`` and the
    manifest the history overlay serves."""
    analysis = load_analysis()
    if not analysis:
        return {"status": "error", "reason": "no analysis – analyse the files first"}
    mapping = mapping or load_mapping()
    glob = [tuple(g) for g in analysis.get("global_gaps") or []]
    by_target: Dict[str, List[Tuple[np.ndarray, np.ndarray]]] = {}
    stats: Dict[str, Dict[str, Any]] = {}
    for row in analysis["series"]:
        a = (mapping.get("assign") or {}).get(row["id"]) or {}
        target = a.get("target")
        if not target or target not in TARGETS:
            continue                                     # only columns with a sensor are taken over
        t, v = _load_series(row)
        v = v * float(a.get("factor") or 1.0)
        kind = TARGETS[target]
        t, v, st = _clean(t, v, kind, glob)
        by_target.setdefault(target, []).append((t, v))
        s = stats.setdefault(target, {"columns": [], "outliers": 0, "gaps": 0})
        s["columns"].append(row["id"])
        s["outliers"] += st["outliers"]
        s["gaps"] += st["gaps"]
    built: Dict[str, Tuple[np.ndarray, np.ndarray]] = {}
    for target, parts in by_target.items():
        if target == ROOM_TARGET and len(parts) > 1:
            built[target] = combine_rooms(parts, mapping.get("rt_method", "mean"))
            stats[target]["combined"] = mapping.get("rt_method", "mean")
        else:
            built[target] = join_series(parts)
    derived = derive(built, mapping.get("derive") or {})
    for target, d in derived.items():
        built[target] = (d["t"], d["v"])
        stats[target] = {"columns": [], "derived_from": d["from"], "outliers": 0, "gaps": 0}
    classes = classify_days(built) if mapping.get("heating_only", True) else {"days": {}, "excluded": [],
                                                                               "method": "off"}
    d = applied_dir()
    os.makedirs(d, exist_ok=True)
    for f in os.listdir(d):
        os.remove(os.path.join(d, f))
    targets = {}
    for target, (t, v) in built.items():
        if target.startswith("helper:") or not len(t):
            continue
        fname = _safe(target.replace("#", "__")) + ".npz"
        np.savez_compressed(os.path.join(d, fname), t=t.astype("float64"), v=v.astype("float32"))
        opt = target.split("#")[0]
        targets[target] = dict(stats.get(target, {}), file=fname, points=int(len(t)),
                               entity=str(getattr(config, opt.upper(), "") or ""),
                               attribute=target.split("#")[1] if "#" in target else None,
                               binary=TARGETS[target] == "binary",
                               **{"from": float(np.nanmin(t)), "to": float(np.nanmax(t))})
    n_heat = sum(1 for c in classes["days"].values() if c == "heating")
    manifest = {"applied_at": datetime.now(timezone.utc).isoformat(), "targets": targets,
                "excluded": classes["excluded"], "days_heating": n_heat,
                "days_not_suitable": len(classes["days"]) - n_heat, "day_classes": classes["days"],
                "classification": classes["method"], "rt_method": mapping.get("rt_method", "mean"),
                "from": min((x["from"] for x in targets.values()), default=None),
                "to": max((x["to"] for x in targets.values()), default=None)}
    _write_json(_p("manifest.json"), manifest)
    from . import history_overlay
    history_overlay.reset_cache()
    LOGGER.info("History import built: %d sensors, %d heating days, %d days left out", len(targets), n_heat,
                manifest["days_not_suitable"])
    return {"status": "ok", **{k: manifest[k] for k in ("from", "to", "days_heating", "days_not_suitable")},
            "targets": sorted(targets)}


def load_manifest() -> Optional[Dict[str, Any]]:
    return _read_json(_p("manifest.json"))


def remove_applied() -> None:
    """Forget the applied import (the overlay serves HA alone again)."""
    try:
        os.remove(_p("manifest.json"))
    except OSError:
        pass
    d = applied_dir()
    if os.path.isdir(d):
        for f in os.listdir(d):
            os.remove(os.path.join(d, f))
    from . import history_overlay
    history_overlay.reset_cache()
