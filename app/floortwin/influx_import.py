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
* wide CSV (e.g. Grafana, or the legacy add-on's ``sensordaten`` / ``RT`` exports): one time
  column and one column per series (read with pandas in chunks, 0.41.0);
* Home Assistant history export: ``entity_id,state,last_changed`` (0.41.0).  Older times are hourly means
  stamped with the end of the hour (0.106.1).

Files: ``<data_dir>/import/files`` (uploads, or copied there by hand for large exports).
"""

from __future__ import annotations

import csv
import gzip
import io
import itertools
import json
import logging
import math
import os
import re
import shutil
import time
import zipfile
from datetime import datetime, timezone
from typing import Any, Dict, Iterable, Iterator, List, Optional, Tuple

import numpy as np
import pandas as pd

from . import config, location
from .i18n import N_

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
    "wind_speed_entity": "wind",                           # 0.76.0
    "return_valve_entities": "binary",                     # 0.42.0: the first listed return valve
    "openweathermap_temp_entity#humidity": "humidity",     # attribute of the weather entity
    "helper:dhw_heat": "power",                            # only for derivations
    "helper:heating_heat": "power",
    "helper:cooling_heat": "power",                        # cooling heat removed, positive (day classes)
    "helper:basement_temp": "room",                        # 0.43.1: basement room -> return valve substitute
}
# 0.108.0: areas that use the import or are separated from it (only Home Assistant).  "pv" is the one sensor
# wherever it is read; the others are the calculations of that area, because they share most sensors.
AREAS = ("house", "pv", "heat_pump", "dhw", "fireplace", "statistics")
HELPERS = ("helper:dhw_heat", "helper:heating_heat", "helper:cooling_heat", "helper:basement_temp")
# Column names of the legacy add-on's CSV exports ("sensordaten", "RT"; data.py) -> target (0.41.0)
NAME_HINTS: Dict[str, str] = {
    "AT": "outdoor_temp_entity", "VLT": "outlet_temp_entity", "RLT": "inlet_temp_entity",
    "Pth": "thermal_power_entity", "Pth_WW": "helper:dhw_heat", "Pth_H": "helper:heating_heat",
    "Pth_PC": "helper:cooling_heat", "Hz": "hp_compressor_frequency_entity",
    "BT16": "hp_evaporator_temperature_entity", "BT53": "fireplace_temp_entity",
    "Pel": "power_consumption_entity", "Vol": "flow_rate_entity", "WW": "dhw_load_temp_entity",
    "WWo": "dhw_top_temp_entity", "time_to_defrost": "hp_time_to_defrost_entity",
    "Sonnenschutz_aktiv": "sun_protection_entity", "RT": "indoor_temp_entity",
    "RT_Keller": "helper:basement_temp", "Wind": "wind_speed_entity",
}
# Return valve from the basement temperature (owner 2026-12-05: the basement heating valve opens
# when RT_Keller is below 20 °C or when the basement is aired and its temperature falls fast)
VALVE_DEFAULTS = {"cold_c": 20.0, "hyst_k": 0.2, "drop_k": 0.5, "drop_min": 30, "max_min": 240}
VALVE_MOSTLY_OPEN = 0.5        # 0.43.2: warn on the import page above this open share
VALVE_RECOVER_K = 0.1           # an airing opening ends once the basement is back within this
ROOM_TARGET = "indoor_temp_entity"

LIMITS = {"room": (5.0, 35.0), "temp": (-40.0, 95.0), "power": (-20000.0, 60000.0), "freq": (0.0, 150.0),
          "humidity": (0.0, 100.0), "minutes": (0.0, 10000.0), "flow": (0.0, 10000.0), "binary": (0.0, 1.0),
          "wind": (0.0, 250.0)}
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
DHW_BRIDGE_MIN = 15             # ... dips this short inside a charge (a defrost) are bridged
COOLING_MIN_KWH = 0.5           # cooling day: at least this much cooling heat (Pth_PC)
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


def list_files(directory: Optional[str] = None) -> List[Dict[str, Any]]:
    d = directory or files_dir()
    if not os.path.isdir(d):
        return []
    return [{"name": n, "bytes": os.path.getsize(os.path.join(d, n))} for n in sorted(os.listdir(d))
            if os.path.isfile(os.path.join(d, n)) and not n.startswith(".")
            and not n.endswith(".part")]


UPLOAD_BLOCK = 1 << 20


def save_upload(name: str, data: Any, directory: Optional[str] = None) -> str:
    """Store an upload in ``files/``: bytes or a file-like object (copied in 1 MB blocks, so a large
    upload is not held in memory a second time); written to ``.part`` first, then renamed."""
    d = directory or files_dir()
    os.makedirs(d, exist_ok=True)
    path = os.path.join(d, os.path.basename(name) or "upload.csv")
    tmp = path + ".part"
    with open(tmp, "wb") as fh:
        if isinstance(data, (bytes, bytearray, memoryview)):
            fh.write(data)
        else:
            if hasattr(data, "seek"):
                data.seek(0)
            shutil.copyfileobj(data, fh, UPLOAD_BLOCK)
    os.replace(tmp, path)
    return path


def remove_file(name: str, directory: Optional[str] = None) -> None:
    try:
        os.remove(os.path.join(directory or files_dir(), os.path.basename(name)))
    except OSError:
        pass


# -- reading ---------------------------------------------------------------------------------------
EARLIEST = 1104537600.0          # 2005: InfluxDB stamps an aggregate without a time with 1970
UNREADABLE = "unreadable"        # layout of a file that could not be read


def _text(raw: Any) -> io.TextIOWrapper:
    """0.133.1: text as Excel (UTF-8 with a mark) and PowerShell (UTF-16) save it, too."""
    utf16 = raw.peek(2)[:2] in (b"\xff\xfe", b"\xfe\xff")
    return io.TextIOWrapper(raw, encoding="utf-16" if utf16 else "utf-8-sig", errors="replace", newline="")


def _separator(line: str) -> str:
    """0.133.1: a German Excel separates with semicolons, a copied table with tabs."""
    return max(",;\t", key=line.count)


def _unique(names: List[str]) -> List[str]:
    """Two columns of the same name: the second gets a number (before, no file could be read)."""
    out: List[str] = []
    for n in (h.strip() for h in names):
        k = sum(1 for o in out if o == n or o.startswith(f"{n}_"))
        out.append(f"{n}_{k + 1}" if n and n in out else n or " " * (len(out) + 1))
    return out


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
                yield n, _text(raw)
        return
    yield os.path.basename(path), _text(gzip.open(path, "rb") if path.lower().endswith(".gz") else open(path, "rb"))


def file_layout(path: str) -> str:
    """0.94.0: the layout of an uploaded file's first CSV (``fit_grid`` for FloorTwin's own grid)."""
    try:
        for _name, stream in _text_streams(path):
            try:
                for line in stream:
                    if line.strip():
                        return detect_layout(line)
            finally:
                stream.close()
    except (OSError, ValueError, zipfile.BadZipFile, EOFError):
        return "unknown"
    return "empty"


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


def _parse_stream(stream: Iterable[str], col: _Collector, sep: str = ",") -> str:
    """Parse one CSV stream into ``col``; returns the detected layout."""
    reader = csv.reader(stream, delimiter=sep)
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


_OFFSET_RE = re.compile(r"(?:Z|[+-]\d{2}:?\d{2})$", re.IGNORECASE)   # an ISO time with its zone


def _to_epoch(times: List[str]) -> np.ndarray:
    """Epoch seconds of influx time stamps (ns / µs / ms / s integers or ISO strings)."""
    s = pd.Series(times, dtype="object")
    num = pd.to_numeric(s, errors="coerce")
    if num.notna().all():
        v = num.to_numpy(dtype="float64")
        mx = float(np.nanmax(np.abs(v))) if len(v) else 0.0
        div = 1e9 if mx > 1e17 else 1e6 if mx > 1e14 else 1e3 if mx > 1e11 else 1.0
        return v / div
    txt = s.dropna().astype(str).str.strip()
    if len(txt) and not txt.str.contains(_OFFSET_RE).any():
        # 0.95.1: times without an offset (e.g. Grafana's formatted export) are local clock times of
        # Home Assistant's zone; before they were read as UTC, one or two hours off.  The repeated
        # hour of the autumn change cannot be told apart and is dropped.
        ts = pd.to_datetime(s, errors="coerce", format="ISO8601")
        if ts.isna().all():
            ts = pd.to_datetime(s, errors="coerce", dayfirst=True)
        if getattr(ts.dt, "tz", None) is None:
            ts = ts.dt.tz_localize(location.tz(), ambiguous="NaT", nonexistent="NaT")
        ts = ts.dt.tz_convert("UTC")
    else:
        ts = pd.to_datetime(s, utc=True, errors="coerce", format="ISO8601")
        if ts.isna().all():
            ts = pd.to_datetime(s, utc=True, errors="coerce", dayfirst=True)
    out = (ts - pd.Timestamp("1970-01-01", tz="UTC")).dt.total_seconds().to_numpy(dtype="float64")
    return out


WIDE_CHUNK_ROWS = 20000
_WORDS = {"on": 1.0, "true": 1.0, "home": 1.0, "open": 1.0, "heat": 1.0, "heating": 1.0,
          "off": 0.0, "false": 0.0, "not_home": 0.0, "closed": 0.0, "idle": 0.0}


FIT_GRID_COLUMNS = {"ts", "ok", "rt"}      # 0.94.0: FloorTwin's own fit grid (``two_node_seed.csv.gz``)


def detect_layout(first_line: str) -> str:
    """Layout of a CSV from its first non-empty line."""
    if first_line.lstrip().startswith("#"):
        return "influx2"
    low = [c.strip().lower() for c in next(csv.reader([first_line], delimiter=_separator(first_line)), [])]
    if low and low[0] == "ts" and FIT_GRID_COLUMNS <= set(low):
        return "fit_grid"
    if "_time" in low and "_value" in low:
        return "influx2"
    if low and low[0] == "name" and "time" in low:
        return "influx1"
    if "entity_id" in low and "state" in low and ("last_changed" in low or "last_updated" in low):
        return "ha_history"
    return "wide"


def _numeric(col: pd.Series) -> np.ndarray:
    """Vectorised :func:`_num` for a string column (NaN where not a number)."""
    num = pd.to_numeric(col, errors="coerce")
    rest = num.isna() & col.notna()
    if rest.any():
        r = col[rest].astype(str).str.strip().str.lower()
        words = r.map(_WORDS)
        comma = pd.to_numeric(r.where(r.str.count(",") == 1).str.replace(",", ".", regex=False), errors="coerce")
        num[rest] = words.fillna(comma)
    v = num.to_numpy(dtype="float64", copy=True)
    v[~np.isfinite(v)] = np.nan
    return v


def _read_wide(stream: io.TextIOBase, header: List[str], add, sep: str = ",") -> None:
    """Wide CSV with pandas in chunks: one time column, one series per other column."""
    header = _unique(header)
    tcol = next((h for h in header if h.lower() in ("time", "_time", "timestamp", "date", "datetime", "zeit")),
                header[0])
    for chunk in pd.read_csv(stream, header=None, names=header, dtype=str, chunksize=WIDE_CHUNK_ROWS,
                             skip_blank_lines=True, on_bad_lines="skip", sep=sep):
        t = _to_epoch(chunk[tcol].tolist())
        ok_t = np.isfinite(t)
        for h in header:
            if h == tcol or not h.strip():
                continue
            v = _numeric(chunk[h])
            ok = ok_t & np.isfinite(v)
            if ok.any():
                add(h, t[ok], v[ok], None)


def _hourly_means(t: np.ndarray) -> np.ndarray:
    """Rows of a Home Assistant export that are hourly means, not single readings (0.106.1): neighbours in
    time that both stand exactly on the hour, in a run with at least one step of one hour.  A sensor with
    readings in between keeps its times.  Unchanged values are left out of the export."""
    out = np.zeros(len(t), dtype=bool)
    order = np.argsort(t, kind="stable")
    s = t[order]
    on = np.mod(s, 3600.0) == 0.0
    edges = np.flatnonzero(np.diff(np.concatenate([[0], on.astype(int), [0]])))
    for a, b in zip(edges[::2], edges[1::2]):             # runs of rows on the hour
        out[order[a:b]] = bool((np.diff(s[a:b]) == 3600.0).any())
    return out


def _read_ha_history(stream: io.TextIOBase, header: List[str], add, sep: str = ",") -> None:
    """HA history export ``entity_id,state,last_changed``: one series per entity."""
    header = _unique(header)
    low = {h.lower(): h for h in header}
    tcol = low.get("last_changed") or low.get("last_updated")
    for chunk in pd.read_csv(stream, header=None, names=header, dtype=str, chunksize=WIDE_CHUNK_ROWS,
                             skip_blank_lines=True, on_bad_lines="skip", sep=sep):
        t = _to_epoch(chunk[tcol].tolist())
        v = _numeric(chunk[low["state"]])
        ok = np.isfinite(t) & np.isfinite(v)
        ents = chunk[low["entity_id"]].to_numpy()
        for e in pd.unique(ents[ok]):
            sel = ok & (ents == e)
            ts = t[sel]
            add(str(e).strip(), np.where(_hourly_means(ts), ts - 3600.0, ts), v[sel], None)


def read_files(paths: Iterable[str]) -> Tuple[Dict[str, Dict[str, Any]], Dict[str, str]]:
    """All series of the files: ``{sid: {"t": epoch s, "v": values, "unit": str}}`` (sorted, merged
    over files, duplicate times dropped) and the layout per file (0.133.1: a broken one is ``UNREADABLE``)."""
    series: Dict[str, Dict[str, Any]] = {}
    layouts: Dict[str, str] = {}
    latest = time.time() + 86400.0

    def add(sid: str, t: np.ndarray, v: np.ndarray, unit: Optional[str], name: str) -> None:
        # 0.133.1: a stray 1970 made decades of minutes, a time in the future hid Home Assistant until then
        ok = (t >= EARLIEST) & (t <= latest)
        t, v = t[ok], v[ok]
        if not len(t):
            return
        cur = series.setdefault(sid, {"t": [], "v": [], "unit": unit, "files": []})
        cur["t"].append(np.asarray(t, dtype="float64"))
        cur["v"].append(np.asarray(v, dtype="float32"))          # float32: years of 2-min rows
        if name not in cur["files"]:
            cur["files"].append(name)
        if not cur.get("unit"):
            cur["unit"] = unit

    def read(path: str) -> None:
        for name, stream in _text_streams(path):
            try:
                first = ""
                for line in stream:
                    if line.strip():
                        first = line
                        break
                if not first:
                    layouts[name] = "empty"
                    continue
                layout, sep = detect_layout(first), _separator(first)
                layouts[name] = layout
                if layout == "fit_grid":
                    continue                           # handled by the nightly fit (``seed/``), not here
                if layout == "wide":
                    _read_wide(stream, next(csv.reader([first], delimiter=sep)), lambda *a, name=name: add(*a, name), sep)
                elif layout == "ha_history":
                    _read_ha_history(stream, next(csv.reader([first], delimiter=sep)), lambda *a, name=name: add(*a, name), sep)
                else:
                    col = _Collector()
                    layouts[name] = _parse_stream(itertools.chain([first], stream), col, sep)
                    for sid, ts in col.times.items():
                        t = _to_epoch(ts)
                        v = np.asarray(col.values[sid], dtype="float64")
                        ok = np.isfinite(t)
                        add(sid, t[ok], v[ok], col.units.get(sid), name)
            finally:
                stream.close()

    for path in paths:
        try:
            read(path)
        except (OSError, EOFError, ValueError, RuntimeError, NotImplementedError, csv.Error, zipfile.BadZipFile) as exc:
            LOGGER.warning("History import: %s not readable (%s)", os.path.basename(path), exc)
            layouts[os.path.basename(path)] = UNREADABLE
    out: Dict[str, Dict[str, Any]] = {}
    for sid, s in series.items():
        t = np.concatenate(s["t"]) if s["t"] else np.zeros(0)
        v = np.concatenate(s["v"]).astype("float64") if s["v"] else np.zeros(0)
        if not len(t):
            continue                                   # an empty series is no series
        order = np.argsort(t, kind="stable")
        t, v = t[order], v[order]
        keep = np.r_[t[1:] != t[:-1], True]            # duplicate time: the last value wins
        s.update(t=t[keep], v=v[keep])
        if (s.get("unit") or "").strip() in ("°F", "F"):                 # 0.133.1: FloorTwin works in °C
            s.update(v=(s["v"] - 32.0) / 1.8, unit="°C")
        out[sid] = s
    return out, layouts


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
    """Mask of points to drop: outside the physical limits; room temperatures also by a Hampel
    filter.  Heat pump temperatures, power and frequency get none: BT16 during a defrost, BT53 at
    a fire start, the supply at a DHW switch, defrost dips and starts are real (owner data 0.41.0)."""
    lo, hi = LIMITS.get(kind, (-1e12, 1e12))
    bad = ~np.isfinite(v) | (v < lo) | (v > hi)
    if kind == "room" and len(v) >= 5:             # 0.41.0: heat pump temperatures jump for real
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
    known = {option_entity(k): k for k in TARGETS if not k.startswith("helper:") and "#" not in k}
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
        target = suggest(sid, known)
        rows.append({
            "id": sid, "file": fname, "unit": s.get("unit"), "kind": kind, "files": sorted(set(s["files"])),
            "from": float(t[0]), "to": float(t[-1]), "points": int(len(t)), "step_s": round(median_step(t), 1),
            "gaps": len(g), "gap_hours": round(sum(b - a for a, b in g) / 3600.0, 1),
            "outliers": int(outliers(t, v, TARGETS[target] if target else kind).sum()),
            "suggested": target, "factor": unit_factor(s.get("unit"), target),
            "min": float(np.nanmin(v)), "max": float(np.nanmax(v)),
        })
    out = {"analysed_at": datetime.now(timezone.utc).isoformat(), "layouts": layouts, "series": rows,
           "global_gaps": global_gaps(series)}
    _write_json(_p("analysis.json"), out)
    LOGGER.info("History import: %d series analysed from %d files", len(rows), len(layouts))
    return out


def option_entity(target: str) -> str:
    """Entity of a target's option; the comma list of return valves gives its first entry."""
    raw = str(getattr(config, target.split("#")[0].upper(), "") or "")
    return raw.split(",")[0].strip() if "," in raw else raw


def suggest(sid: str, known: Optional[Dict[str, str]] = None) -> Optional[str]:
    """Suggested target of a series: a configured entity first, then the legacy column names
    (only for configured options; helper columns always)."""
    if known is None:
        known = {option_entity(k): k for k in TARGETS
                 if not k.startswith("helper:") and "#" not in k}
        known.pop("", None)
    ent = next((e for e in known if sid == e or sid == e.split(".", 1)[-1]), None)
    if ent:
        return known[ent]
    weather = str(config.OPENWEATHERMAP_TEMP_ENTITY or "")
    if weather and sid in (f"{weather}.humidity", f"{weather.split('.', 1)[-1]}.humidity"):
        return "openweathermap_temp_entity#humidity"
    hint = NAME_HINTS.get(sid.strip())
    if hint == "helper:basement_temp" or (hint is None and "keller" in sid.lower()
                                           and sid.split(".", 1)[0] not in ("binary_sensor", "switch")):
        # 0.43.1: only useful as the return valve substitute
        return "helper:basement_temp" if option_entity("return_valve_entities") else None
    if hint and (hint.startswith("helper:") or option_entity(hint)):
        return hint
    return None


def load_analysis() -> Optional[Dict[str, Any]]:
    return _read_json(_p("analysis.json"))


def _load_series(row: Dict[str, Any]) -> Tuple[np.ndarray, np.ndarray]:
    with np.load(os.path.join(_series_dir(), row["file"])) as z:
        return z["t"].astype("float64"), z["v"].astype("float64")


# -- mapping (Speichern) ------------------------------------------------------------------------------
def default_mapping(analysis: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    analysis = analysis or load_analysis() or {"series": []}
    return {"assign": {r["id"]: {"target": r.get("suggested"), "factor": r.get("factor", 1.0), "weight": 1.0}
                       for r in analysis["series"]},
            "rt_method": "mean",
            "derive": {"defrost": True, "fireplace": True, "dhw": True, "thermal": True, "valve": True},
            "valve": dict(VALVE_DEFAULTS),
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
    base["valve"].update({k: v for k, v in (m.get("valve") or {}).items() if k in VALVE_DEFAULTS})
    base["saved_at"] = m.get("saved_at")
    base["separated"] = [a for a in AREAS if a in (m.get("separated") or ())]
    return base


def save_mapping(mapping: Dict[str, Any]) -> None:
    m = dict(mapping)
    m["saved_at"] = datetime.now(timezone.utc).isoformat()
    _write_json(_p("mapping.json"), m)


def wanted_separated() -> List[str]:
    """0.108.0: areas the owner separated from the import; none while the option is off."""
    if not config.IMPORT_AREAS:
        return []
    off = (_read_json(_p("mapping.json")) or {}).get("separated") or ()
    return [a for a in AREAS if a in off]


def save_separated(areas: Iterable[str]) -> None:
    """Keep the choice next to the column mapping (used at the next "Übernehmen" too)."""
    m = _read_json(_p("mapping.json")) or {}             # as saved: the analysis may be gone
    off = set(areas)
    m["separated"] = [a for a in AREAS if a in off]
    _write_json(_p("mapping.json"), m)


def update_manifest(**keys: Any) -> Optional[Dict[str, Any]]:
    """Change some keys of the applied import; None without one."""
    man = load_manifest()
    if not man:
        return None
    man.update(keys)
    _write_json(_p("manifest.json"), man)
    from . import history_overlay
    history_overlay.reset_cache()
    return man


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


def weighted_median(m: np.ndarray, w: np.ndarray) -> np.ndarray:
    """Row-wise weighted median of ``m`` (NaN = no value in that row)."""
    w = np.broadcast_to(np.asarray(w, dtype="float64"), m.shape)
    ww = np.where(np.isnan(m), 0.0, w)
    order = np.argsort(np.where(np.isnan(m), np.inf, m), axis=1, kind="stable")
    ms = np.take_along_axis(m, order, axis=1)
    cw = np.cumsum(np.take_along_axis(ww, order, axis=1), axis=1)
    tot = cw[:, -1]
    idx = np.argmax(cw >= tot[:, None] / 2.0 - 1e-12, axis=1)
    out = ms[np.arange(len(m)), idx]
    out[tot <= 0] = np.nan
    return out


def combine_rooms(parts: List[Tuple[np.ndarray, np.ndarray]], method: str,
                  weights: Optional[List[float]] = None) -> Tuple[np.ndarray, np.ndarray]:
    """Weighted mean or median per minute over the rooms that have a value then (as the HA
    template; weights 0.41.0)."""
    if weights is None:
        weights = [1.0] * len(parts)
    keep = [i for i, (t, _) in enumerate(parts) if len(t) and weights[i] > 0]
    parts = [parts[i] for i in keep]
    weights = [float(weights[i]) for i in keep]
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
    m = mins.to_numpy(dtype="float64")
    w = np.asarray(weights)
    if method == "median":
        vals = weighted_median(m, w)
    else:
        ww = np.where(np.isnan(m), 0.0, w)
        tot = ww.sum(axis=1)
        with np.errstate(invalid="ignore", divide="ignore"):
            vals = np.where(tot > 0, np.nansum(m * w, axis=1) / tot, np.nan)
    return changes(pd.Series(vals, index=mins.index), 2)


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


def bridge(flag: pd.Series, max_minutes: int) -> pd.Series:
    """``flag`` with off-runs of at most ``max_minutes`` between two on-runs set on."""
    f = flag.fillna(False).astype(bool)
    run = (f != f.shift()).cumsum()
    size = f.groupby(run).transform("size")
    first_on = f.idxmax() if f.any() else None
    last_on = f[::-1].idxmax() if f.any() else None
    if first_on is None:
        return f
    inner = (f.index > first_on) & (f.index < last_on)
    return f | (~f & (size <= max_minutes) & inner)


def valve_from_basement(temp: pd.Series, cold_c: float = VALVE_DEFAULTS["cold_c"],
                        hyst_k: float = VALVE_DEFAULTS["hyst_k"], drop_k: float = VALVE_DEFAULTS["drop_k"],
                        drop_min: int = VALVE_DEFAULTS["drop_min"],
                        max_min: int = VALVE_DEFAULTS["max_min"]) -> pd.Series:
    """Open state (1/0, NaN where the temperature is unknown) of the basement heating valve from
    the basement temperature per minute (0.43.1).

    * cold: open below ``cold_c``, closed again above ``cold_c + hyst_k`` (thermostat);
    * aired: a fall of ``drop_k`` within ``drop_min`` minutes opens it until the basement is back
      within ``VALVE_RECOVER_K`` of the value before the fall, at most ``max_min`` minutes.
    """
    v = temp.to_numpy(dtype=float)
    n = len(v)
    out = np.zeros(n)
    on = False
    for i in range(n):                                   # thermostat with hysteresis
        if not np.isfinite(v[i]):
            continue
        if v[i] < cold_c:
            on = True
        elif v[i] > cold_c + hyst_k:
            on = False
        out[i] = 1.0 if on else 0.0
    w = max(1, int(drop_min))
    roll_max = pd.Series(v).rolling(w + 1, min_periods=2).max().to_numpy()
    i = 0
    while i < n:
        if not (np.isfinite(v[i]) and np.isfinite(roll_max[i]) and roll_max[i] - v[i] >= drop_k):
            i += 1
            continue
        ref = roll_max[i]
        start = max(0, i - w)
        seg = v[start:i + 1]
        k = start + int(np.flatnonzero(seg == np.nanmax(seg))[-1])   # the fall started after the last maximum
        j = k + 1
        while j < n and j - k <= max_min and not (np.isfinite(v[j]) and j > i and v[j] >= ref - VALVE_RECOVER_K):
            out[j] = 1.0
            j += 1
        i = j + 1
    return pd.Series(np.where(np.isfinite(v), out, np.nan), index=temp.index)


def valve_agreement(real: pd.Series, derived: pd.Series) -> Optional[Dict[str, float]]:
    """How well the derived valve matches the real one where both are known (0.43.1)."""
    both = real.notna() & derived.notna()
    if int(both.sum()) < 60:
        return None
    r, d = real[both] > 0.5, derived[both] > 0.5
    return {"minutes": int(both.sum()), "agree": round(float((r == d).mean()), 3),
            "open_real": round(float(r.mean()), 3), "open_derived": round(float(d.mean()), 3)}


def derive(built: Dict[str, Tuple[np.ndarray, np.ndarray]], flags: Dict[str, bool],
           valve_cfg: Optional[Dict[str, Any]] = None) -> Dict[str, Dict[str, Any]]:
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
        out["thermal_power_entity"] = {"t": t, "v": v, "from": N_("Heiz- + WW-Wärmeleistung")}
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
            out["defrost_status_entity"] = {"t": t, "v": v, "from": N_("Wärmeleistung negativ")}
        elif "hp_evaporator_temperature_entity" in built:
            sp = span(["hp_evaporator_temperature_entity"])
            bt16 = minutes("hp_evaporator_temperature_entity", *sp)
            freq = minutes("hp_compressor_frequency_entity", *sp)
            run = (freq.fillna(0.0) > hpprofile.RUNNING_HZ) if freq is not None else True
            flag = ((bt16 > BT16_DEFROST_C) & run).astype(float).where(bt16.notna())
            t, v = changes(flag, 0)
            out["defrost_status_entity"] = {"t": t, "v": v, "from": N_("Verdampfer (BT16) > +5 °C")}
    if flags.get("fireplace", True) and "fireplace_status_entity" not in built and "fireplace_temp_entity" in built:
        sp = span(["fireplace_temp_entity"])
        temp = minutes("fireplace_temp_entity", *sp)
        t, v = changes((temp > FIRE_ON_C).astype(float).where(temp.notna()), 0)
        out["fireplace_status_entity"] = {"t": t, "v": v, "from": N_("Kamintemperatur > 55 °C")}
    if flags.get("dhw", True) and "dhw_status_entity" not in built and "helper:dhw_heat" in built:
        sp = span(["helper:dhw_heat"])
        heat = minutes("helper:dhw_heat", *sp)
        on = bridge(heat > DHW_HEAT_ON_W, DHW_BRIDGE_MIN)      # a defrost inside a charge: −7 kW
        t, v = changes(on.astype(float).where(heat.notna()), 0)
        out["dhw_status_entity"] = {"t": t, "v": v, "from": N_("WW-Wärmeleistung > 0,2 kW")}
    if flags.get("valve", True) and "helper:basement_temp" in built:
        cfg = dict(VALVE_DEFAULTS, **{k: v for k, v in (valve_cfg or {}).items() if k in VALVE_DEFAULTS})
        sp = span(["helper:basement_temp"])
        temp = minutes("helper:basement_temp", *sp)
        flag = valve_from_basement(temp, float(cfg["cold_c"]), float(cfg["hyst_k"]), float(cfg["drop_k"]),
                                   int(cfg["drop_min"]), int(cfg["max_min"]))
        src = f"Kellertemperatur < {cfg['cold_c']:g} °C oder schneller Abfall (Lüften)"
        agreement = real_from = None
        if "return_valve_entities" in built and len(built["return_valve_entities"][0]):
            rt, rv = built["return_valve_entities"]
            agreement = valve_agreement(to_minutes(rt, rv, *sp), flag)
            real_from = float(np.nanmin(rt))                  # 0.53.0: learning starts here
            t_d, v_d = changes(flag, 0)
            t, v = join_series([(rt, rv), (t_d, v_d)])        # the real valve wins in its own time
            src = "Ventil-Spalte, davor " + src
        else:
            t, v = changes(flag, 0)
        out["return_valve_entities"] = {"t": t, "v": v, "from": src, "agreement": agreement, "real_from": real_from,
                                        "open_share": round(float(np.nanmean(flag.to_numpy())), 3)
                                        if flag.notna().any() else None}
    return out


DAY_CLASSES = ("heating", "cooling", "neutral")


def classify_days(built: Dict[str, Tuple[np.ndarray, np.ndarray]]) -> Dict[str, Any]:
    """Class of every local day (0.41.0): ``heating`` (daily mean outdoor < 18 °C and ≥ 1 kWh floor
    heat; without heat data outdoor < 15 °C), ``cooling`` (≥ 0.5 kWh cooling heat and more than the
    floor heat; without a cooling column a net negative thermal power) or ``neutral``.  All days stay stored; the overlay serves heating days
    to the heating calculations (owner: leave summer out, keep it for cooling).

    Returns the class per day and, per non-heating class, the intervals of those days."""
    keys = [k for k in ("outdoor_temp_entity", "thermal_power_entity", "helper:heating_heat",
                        "helper:cooling_heat") if k in built and len(built[k][0])]
    if not any(k in keys for k in ("outdoor_temp_entity", "thermal_power_entity", "helper:heating_heat")):
        return {"days": {}, "intervals": {}, "method": "none"}
    start = min(float(built[k][0][0]) for k in keys)
    end = max(float(built[k][0][-1]) for k in keys)
    tz = datetime.now().astimezone().tzinfo

    def mins(k: str) -> Optional[pd.Series]:
        return to_minutes(*built[k], start, end) if k in keys else None

    out = mins("outdoor_temp_entity")
    hh = mins("helper:heating_heat")
    if hh is not None:
        heat = hh                                       # Pth_H: the floor's own heat
    else:
        heat = mins("thermal_power_entity")
        if heat is not None and "dhw_status_entity" in built:
            dhw = to_minutes(*built["dhw_status_entity"], start, end)
            heat = heat.where(~(dhw.fillna(0.0) > 0.5) | (heat < 0), 0.0)   # 0.77.0: defrost heat is the floor's
    cool = mins("helper:cooling_heat")
    pth = mins("thermal_power_entity")
    nan = pd.Series(np.nan, index=(out if out is not None else heat if heat is not None else cool).index)
    frame = pd.DataFrame({
        "out": out if out is not None else nan,
        "heat": heat.clip(lower=0.0) / 60000.0 if heat is not None else nan,
        "net": heat / 60000.0 if heat is not None else nan,
        "cool": cool.clip(lower=0.0) / 60000.0 if cool is not None else nan,
        "pth": pth / 60000.0 if pth is not None else nan})
    frame.index = frame.index.tz_convert(tz)
    daily = frame.groupby(frame.index.date).agg(out=("out", "mean"), heat=("heat", "sum"), net=("net", "sum"),
                                                n_heat=("heat", "count"), cool=("cool", "sum"),
                                                pth=("pth", "sum"), n_pth=("pth", "count"))
    days: Dict[str, str] = {}
    intervals: Dict[str, List[List[float]]] = {}
    for d, r in daily.iterrows():
        has_heat = heat is not None and r["n_heat"] > 0
        if not np.isnan(r["out"]) and has_heat:
            ok = r["out"] < HEATING_OUTDOOR_C and r["heat"] >= HEATING_MIN_KWH
        elif not np.isnan(r["out"]):
            ok = r["out"] < HEATING_OUTDOOR_ONLY_C
        else:
            ok = has_heat and r["heat"] >= HEATING_MIN_KWH
        if cool is not None:                            # cooling heat (Pth_PC) beats the floor heat
            cooling = r["cool"] >= COOLING_MIN_KWH and r["cool"] >= r["heat"]
        else:                                           # without it: the thermal power net negative
            cooling = pth is not None and r["n_pth"] > 0 and r["pth"] <= -COOLING_MIN_KWH
        cls = "heating" if ok and not cooling else "cooling" if cooling else "neutral"
        days[d.isoformat()] = cls
        if cls == "heating":
            continue
        a0 = pd.Timestamp(d).tz_localize(tz)
        a, b = a0.timestamp(), (a0 + pd.Timedelta(days=1)).timestamp()
        lst = intervals.setdefault(cls, [])
        if lst and abs(lst[-1][1] - a) < 1:
            lst[-1][1] = b
        else:
            lst.append([a, b])
    method = "outdoor+heat" if heat is not None and out is not None else "heat" if heat is not None else "outdoor"
    return {"days": days, "intervals": intervals, "method": method}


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
    weights: Dict[str, List[float]] = {}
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
        weights.setdefault(target, []).append(float(a.get("weight", 1.0) if a.get("weight") is not None else 1.0))
        s = stats.setdefault(target, {"columns": [], "outliers": 0, "gaps": 0})
        s["columns"].append(row["id"])
        s["outliers"] += st["outliers"]
        s["gaps"] += st["gaps"]
    built: Dict[str, Tuple[np.ndarray, np.ndarray]] = {}
    for target, parts in by_target.items():
        if target == ROOM_TARGET and len(parts) > 1:
            built[target] = combine_rooms(parts, mapping.get("rt_method", "mean"), weights[target])
            stats[target]["combined"] = mapping.get("rt_method", "mean")
            stats[target]["weights"] = dict(zip(stats[target]["columns"], weights[target]))
        else:
            built[target] = join_series(parts)
    derived = derive(built, mapping.get("derive") or {}, mapping.get("valve"))
    for target, d in derived.items():
        built[target] = (d["t"], d["v"])
        stats[target] = {"columns": stats.get(target, {}).get("columns", []), "derived_from": d["from"],
                         "outliers": 0, "gaps": 0}
        for key in ("agreement", "open_share", "real_from"):
            if d.get(key) is not None:
                stats[target][key] = d[key]
    classes = classify_days(built)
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
                               entity=option_entity(opt),
                               attribute=target.split("#")[1] if "#" in target else None,
                               binary=TARGETS[target] == "binary",
                               **{"from": float(np.nanmin(t)), "to": float(np.nanmax(t))})
    counts = {c: sum(1 for x in classes["days"].values() if x == c) for c in DAY_CLASSES}
    manifest = {"applied_at": datetime.now(timezone.utc).isoformat(), "targets": targets,
                "intervals": classes["intervals"], "heating_only": bool(mapping.get("heating_only", True)),
                "days_heating": counts["heating"], "days_cooling": counts["cooling"],
                "days_neutral": counts["neutral"], "days_not_suitable": counts["cooling"] + counts["neutral"],
                "day_classes": classes["days"], "classification": classes["method"],
                "rt_method": mapping.get("rt_method", "mean"), "separated": wanted_separated(),
                "from": min((x["from"] for x in targets.values()), default=None),
                "to": max((x["to"] for x in targets.values()), default=None)}
    _write_json(_p("manifest.json"), manifest)
    from . import history_overlay
    history_overlay.reset_cache()
    LOGGER.info("History import built: %d sensors, %d heating, %d cooling, %d neutral days", len(targets),
                counts["heating"], counts["cooling"], counts["neutral"])
    return {"status": "ok", **{k: manifest[k] for k in ("from", "to", "days_heating", "days_cooling",
                                                        "days_neutral", "days_not_suitable")},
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
