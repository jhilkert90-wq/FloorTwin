"""Nightly identification of the two-node model from Home Assistant history.

Steps (``python -m floortwin.fit``, started once per night by FloorTwin):

1. **Ingest** – fetch HA history since the last stored time stamp (normally the
   previous day), build the 10-min grid with :mod:`floortwin.data` and upsert
   it into a persistent store (``<data_dir>/two_node_data/grid.csv.gz``).
   Grid files dropped into ``two_node_data/seed/`` (CSV export of the fit
   script) are merged first; HA data wins where both exist.
2. **Fit** – last ``TWO_NODE_FIT_WINDOW_DAYS`` days, the newest
   ``TWO_NODE_FIT_VALIDATION_DAYS`` held out.  Warm start and a weak prior at
   the current auto parameters, U fixed when the outdoor range is too small.
3. **Checks** – enough data, no bound hit, validation not worse than the
   current set, per-night change limited, heating curve within 1 K, plausible
   time constants.  Accepted parameters go to ``params_auto.json``; every run
   is appended to ``fit_history.jsonl`` and summarised in ``fit_status.json``.

Taken over from the legacy add-on (src/two_node_fit.py).  Nothing here
changes control directly: with ``two_node_params_source: auto`` the controller
uses the accepted set from the next cycle on.
"""

from __future__ import annotations

import argparse
import glob
import json
import logging
import os
import shutil
import subprocess
import time
import sys
from dataclasses import replace
from datetime import datetime, timezone
from typing import Any, Dict, Iterable, List, Optional, Tuple

import numpy as np
import pandas as pd

from . import config, history_overlay, location, solar, standstill
from . import data as tdd
from . import model as tn

LOGGER = logging.getLogger(__name__)

STORE_FILE = "grid.csv.gz"
META_FILE = "store_meta.json"
PARAMS_FILE = "params_auto.json"
BALANCE_FILE = "params_balance.json"     # 0.99.0: the second set, fitted with the heat balance (heatbalance.py)
WEATHER_FILE = "params_weather.json"     # 0.111.0: the set with the walls' delay and the wind (weatherloss.py)
HISTORY_FILE = "fit_history.jsonl"
STATUS_FILE = "fit_status.json"
LAST_RUN_FILE = "fit_last_run.json"
WRITTEN = ("accepted", "kv_updated", "s0_updated")     # statuses that write params_auto.json
FLAG_FILE_NAME = "fit_flag"
PRIOR_WEIGHT = 0.05
WEAK_REL_SE = 1.0          # 0.59.0: standard error above the value = not told from zero ...
WEAK_SIGNIFICANCE = 2.0    # ... then it changes only by more than this many standard errors
KV_MIN_CHANGE = 0.02      # 0.53.0: a measured kv this far from the current one is taken on its own
MIN_TRAIN_WINDOWS = 200
MIN_VAL_WINDOWS = 50
MIN_AT_RANGE_K = 5.0
MAX_CURVE_CHANGE_K = 1.0
VAL_TOLERANCE = 1.02      # only for the very first auto set (current = config options)
GAIN_Z = 1.0              # 0.79.0: the 4-h gain must exceed this many block standard errors
MIN_GAIN = 0.005          # later sets must improve the validation MAE 4 h by >= 0.5 %
MAX_DIST_KW = 0.5         # mean observer disturbance on the validation days
S0_RANGE = (-3.0, 3.0)
S0_MIN_CHANGE = 0.05      # smaller s0 changes are not written
DIST_START_HOURS = 24.0   # 0.78.2: the observer of a new set starts with its mean disturbance of the
DIST_START_MAX = 1.0      # newest hours of the replay (clipped to ± this) instead of 0 [kW]
S0_DIST_TOL = 0.02        # 0.78.1: an s0 may raise |validation disturbance| by at most this [kW]
RUN_TIMEOUT_S = 1800


# ---------------------------------------------------------------------------
# Paths / small JSON helpers
# ---------------------------------------------------------------------------
def data_dir() -> str:
    return os.path.join(str(config.DATA_DIR), "two_node_data")


def flag_file() -> str:
    """Create this file to start a fit within one cycle (dashboard button)."""
    return _path(FLAG_FILE_NAME)


def _path(name: str) -> str:
    return os.path.join(data_dir(), name)


def _read_json(path: str) -> Optional[Dict[str, Any]]:
    try:
        with open(path, encoding="utf-8") as fh:
            return json.load(fh)
    except (OSError, ValueError):
        return None


def _write_json(path: str, obj: Dict[str, Any]) -> None:
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(obj, fh, indent=1, default=float)
    os.replace(tmp, path)


def _now() -> datetime:
    return datetime.now(timezone.utc)


# ---------------------------------------------------------------------------
# Store
# ---------------------------------------------------------------------------
def empty_store() -> pd.DataFrame:
    idx = pd.DatetimeIndex([], tz="UTC", name="ts")
    df = pd.DataFrame({c: pd.Series(dtype=float) for c in tdd.grid_columns()}, index=idx)
    df["ok"] = df["ok"].astype(bool)
    return df


def load_store() -> pd.DataFrame:
    path = _path(STORE_FILE)
    if not os.path.exists(path):
        return empty_store()
    df = pd.read_csv(path, index_col="ts")
    df.index = pd.to_datetime(df.index, utc=True, format="ISO8601")
    df["ok"] = df["ok"].astype(str).str.lower().isin(["true", "1", "1.0"])
    if "valve" not in df:                          # stores before 0.42.0
        df["valve"] = 0.0
    return fill_single_holes(df.sort_index())


def fill_single_holes(df: pd.DataFrame) -> pd.DataFrame:
    """Fill grid rows missing on their own (0.41.3).

    A rebuild in day chunks from an unaligned start lost one row per day (10:20), and a window
    needs 20 contiguous hours, so about 80 % of all windows were dropped.  A single missing row
    between two valid rows is filled by linear interpolation; longer gaps stay holes."""
    if len(df) < 3:
        return df
    full = pd.date_range(df.index.min(), df.index.max(), freq=tdd.GRID)
    if len(full) == len(df):
        return df
    g = df.reindex(full)
    missing = g["RT"].isna() & ~df.index.to_series().reindex(full).notna()
    prev_ok = g["ok"].shift(1).fillna(False).astype(bool)
    next_ok = g["ok"].shift(-1).fillna(False).astype(bool)
    single = missing & prev_ok & next_ok
    if not single.any():
        return df
    num = [c for c in df.columns if c != "ok"]
    interp = g[num].astype(float).interpolate(limit=1, limit_area="inside")
    for col in ["sun", "fireplace", "dhw", "heating", "valve"] + [c for c in interp if c.startswith("valve_")]:
        if col in interp:
            interp[col] = g[col].ffill(limit=1)
    filled = g.copy()
    filled.loc[single, num] = interp.loc[single, num]
    filled["ok"] = g["ok"].where(~single, True)
    keep = ~missing | single
    out = filled[keep].copy()
    out["ok"] = out["ok"].astype(bool)
    out.index.name = df.index.name
    return out


def import_start(area: str = "house") -> Optional[pd.Timestamp]:
    """Start of the applied history import (0.40.0) for this area; None without one, and when the area is
    separated from it (0.108.0) – then the fit window counts."""
    try:
        from . import influx_import
        man = influx_import.load_manifest()
        if man and area in (man.get("separated") or ()):
            return None
    except Exception:  # pragma: no cover - never fatal
        return None
    if not man or not man.get("from"):
        return None
    return pd.Timestamp(float(man["from"]), unit="s", tz="UTC").floor(tdd.GRID)


def history_days(now: Optional[datetime] = None, area: str = "house") -> int:
    """Days of history the store holds: the fit window, or the whole import (0.41.0)."""
    days = int(config.TWO_NODE_FIT_WINDOW_DAYS)
    start = import_start(area)
    if start is not None:
        days = max(days, int(np.ceil((pd.Timestamp(now or _now()) - start).total_seconds() / 86400.0)) + 1)
    return days


def window_days(now: Optional[datetime] = None) -> int:
    """Days the fit uses: ``two_node_fit_window_days``, or the whole store with
    ``two_node_fit_use_import`` (owner's choice after the window comparison, 0.41.0)."""
    if config.TWO_NODE_FIT_USE_IMPORT and import_start() is not None:
        return history_days(now)
    return int(config.TWO_NODE_FIT_WINDOW_DAYS)


def save_store(df: pd.DataFrame, fresh_fit_pending: bool = False) -> None:
    os.makedirs(data_dir(), exist_ok=True)
    keep_days = history_days() + 7
    cutoff = pd.Timestamp(_now()) - pd.Timedelta(days=keep_days)
    df = df[df.index >= cutoff].sort_index()
    out = df.reindex(columns=tdd.grid_columns())
    out["valve"] = out["valve"].fillna(0.0)
    out.index.name = "ts"
    tmp = _path(STORE_FILE + ".tmp")
    out.to_csv(tmp, compression="gzip")
    os.replace(tmp, _path(STORE_FILE))
    _write_json(_path(META_FILE), {
        "version": tdd.DATA_RULES_VERSION,
        "first_ts": out.index.min().isoformat() if len(out) else None,
        "last_ts": out.index.max().isoformat() if len(out) else None,
        "rows": int(len(out)), "updated_at": _now().isoformat(),
        "entities": entity_map(), "fresh_fit_pending": bool(fresh_fit_pending),
    })


def request_run() -> None:
    """Start the fit within one cycle."""
    os.makedirs(data_dir(), exist_ok=True)
    with open(flag_file(), "w", encoding="utf-8") as fh:
        fh.write(_now().isoformat())


def request_rebuild() -> None:
    """Rebuild the store from the history at the next run and start that run now (0.40.0)."""
    os.makedirs(data_dir(), exist_ok=True)
    meta = _read_json(_path(META_FILE)) or {}
    meta["rebuild_requested"] = True
    _write_json(_path(META_FILE), meta)
    request_run()


def sensor_changes(meta: Dict[str, Any]) -> Dict[str, List[Optional[str]]]:
    """Entities that differ from the ones the store was built with (0.39.0; {} for old metas)."""
    old = meta.get("entities")
    if not isinstance(old, dict):
        return {}
    new = entity_map()
    return {k: [old.get(k), new.get(k)] for k in sorted(set(old) | set(new)) if old.get(k) != new.get(k)}


def upsert(store: pd.DataFrame, new: pd.DataFrame, prefer_new: bool = True) -> pd.DataFrame:
    if new is None or not len(new):
        return store
    new = new.reindex(columns=tdd.grid_columns())
    new["valve"] = new["valve"].fillna(0.0)           # grids and seeds before 0.42.0
    if not len(store):
        return new.sort_index()
    if prefer_new:
        merged = pd.concat([store[~store.index.isin(new.index)], new])
    else:
        merged = pd.concat([store, new[~new.index.isin(store.index)]])
    return merged.sort_index()


def import_seeds(store: pd.DataFrame) -> Tuple[pd.DataFrame, List[str]]:
    """Merge grid files from ``seed/`` (existing store rows win) and archive them."""
    seed_dir = _path("seed")
    files = sorted(glob.glob(os.path.join(seed_dir, "*.csv*")))
    done = []
    for path in files:
        try:
            df = pd.read_csv(path, index_col="ts")
            df.index = pd.to_datetime(df.index, utc=True, format="ISO8601")
            df["ok"] = df["ok"].astype(str).str.lower().isin(["true", "1", "1.0"])
            store = upsert(store, df, prefer_new=False)
            archive = os.path.join(seed_dir, "imported")
            os.makedirs(archive, exist_ok=True)
            shutil.move(path, os.path.join(archive, os.path.basename(path)))
            done.append(os.path.basename(path))
            LOGGER.info("Two-node store: imported seed %s (%d rows)", path, len(df))
        except Exception as exc:
            LOGGER.warning("Two-node store: seed %s not imported: %s", path, exc)
    return store, done


# ---------------------------------------------------------------------------
# Ingest from Home Assistant
# ---------------------------------------------------------------------------
def entity_map() -> Dict[str, str]:
    m = {
        "room": config.INDOOR_TEMP_ENTITY_ID,
        "outdoor": config.OUTDOOR_TEMP_ENTITY_ID,
        "outlet": config.ACTUAL_OUTLET_TEMP_ENTITY_ID,
        "inlet": config.INLET_TEMP_ENTITY_ID,
        "power_w": config.THERMAL_POWER_ENTITY_ID,
        "pv_w": config.PV_POWER_ENTITY_ID,
        "dhw": config.DHW_STATUS_ENTITY_ID,
        "fireplace": config.FIREPLACE_STATUS_ENTITY_ID,
        "sun": config.SUN_PROTECTION_ENTITY_ID,
        "wind": str(getattr(config, "WIND_SPEED_ENTITY", "") or ""),   # 0.76.0
    }
    from . import valves
    for i, ent in enumerate(valves.entities()):         # 0.42.0: return valves
        m[f"valve{i}"] = ent
    if not m["power_w"]:
        # 0.98.0: without a heat meter the heat is flow × spread (as in the control loop).  The flow
        # sensor is read only then, so other installations keep their entity map (and their store).
        m["flow"] = str(config.FLOW_RATE_ENTITY or "")
    return {k: v for k, v in m.items() if v}


REQUIRED = ("room", "outdoor", "outlet", "inlet")
_OPTION_OF = {"room": "indoor_temp_entity", "outdoor": "outdoor_temp_entity",
              "outlet": "outlet_temp_entity", "inlet": "inlet_temp_entity"}


def required(entities: Dict[str, str]) -> List[str]:
    """Series the store needs; the thermal power only when its sensor is configured (0.98.0)."""
    return list(REQUIRED) + (["power_w"] if "power_w" in entities else [])


def missing_options() -> List[str]:
    """Options of sensors without which the nightly fit cannot learn (0.98.0, setup check)."""
    entities = entity_map()
    return [_OPTION_OF[k] for k in REQUIRED if k not in entities]


def _state_value(state: Any) -> Optional[float]:
    if state is None:
        return None
    s = str(state).strip().lower()
    if s in ("on", "true", "home", "open"):
        return 1.0
    if s in ("off", "false", "not_home", "closed"):
        return 0.0
    try:
        v = float(s)
    except ValueError:
        return None
    return v if np.isfinite(v) else None


def parse_history(raw: List[List[Dict[str, Any]]], entities: Dict[str, str]) -> Dict[str, list]:
    """HA history arrays -> {key: [(timestamp, value), ...]}."""
    by_entity: Dict[str, list] = {}
    for history in raw or []:
        eid = next((r.get("entity_id") for r in history if r.get("entity_id")), None)
        if eid is None:
            continue
        rows = []
        for rec in history:
            ts = rec.get("last_changed") or rec.get("last_updated")
            if ts is None:
                continue
            rows.append((pd.Timestamp(ts).tz_convert("UTC") if pd.Timestamp(ts).tzinfo
                         else pd.Timestamp(ts).tz_localize("UTC"), _state_value(rec.get("state"))))
        by_entity[eid] = rows
    return {key: by_entity.get(eid, []) for key, eid in entities.items()}


@history_overlay.area("house")
def ingest(ha_client: Any, store: pd.DataFrame, now: Optional[datetime] = None) -> Tuple[pd.DataFrame, Dict[str, Any]]:
    now = now or _now()
    entities = entity_map()
    need = required(entities)
    missing = [k for k in need if k not in entities]
    if missing:
        return store, {"status": "skipped", "reason": f"entities not configured: {missing}"}
    end = pd.Timestamp(now) - pd.Timedelta(minutes=10)
    days = history_days(now)                    # the whole import when one is applied (0.41.0)
    if len(store):
        start = store.index.max() - pd.Timedelta(hours=1)
    else:
        start = end - pd.Timedelta(days=days + 1)
    start = max(start, end - pd.Timedelta(days=days + 7))
    # 0.41.3: chunk borders on the grid; an unaligned start lost the row at every day border
    start = pd.Timestamp(start).floor(tdd.GRID)
    chunks, rows, empty = 0, 0, []
    from . import wind
    wind_f = wind.history_factor(ha_client) if "wind" in entities else 1.0
    t = start
    while t < end:
        t_end = min(end, t + pd.Timedelta(days=1))
        raw = ha_client.get_history_bulk(
            list(entities.values()), (t - pd.Timedelta(minutes=10)).to_pydatetime(),
            t_end.to_pydatetime(), timeout=300,
        )
        if raw is None:
            return store, {"status": "error", "reason": f"history request failed at {t.isoformat()}",
                           "chunks": chunks, "rows": rows}
        events = parse_history(raw, entities)
        if events.get("wind") and wind_f != 1.0:              # 0.76.0: the grid keeps m/s
            events["wind"] = [(t, None if v is None else v * wind_f) for t, v in events["wind"]]
        lacking = [k for k in need if not events.get(k)]
        if lacking:
            empty.append({"from": t.isoformat(), "missing": lacking})
        else:
            g = tdd.grid_from_events(events, t, t_end)
            store = upsert(store, g, prefer_new=True)
            rows += len(g)
        chunks += 1
        t = t_end
    return store, {"status": "ok", "from": start.isoformat(), "to": end.isoformat(),
                   "chunks": chunks, "rows": rows, "gaps": empty[:10]}


# ---------------------------------------------------------------------------
# Observer consistency (s0)
# ---------------------------------------------------------------------------
def observer_disturbance(g: pd.DataFrame, p: tn.TwoNodeParams, warmup_h: float = 24.0) -> Optional[float]:
    """Mean disturbance [kW] of the runtime observer replayed over the grid ``g``.

    Grid units: P in kW (interval mean, DHW = 0), PV in W.

    Same observer as at runtime (interval power = grid power), so a parameter
    set whose observer needs a large mean disturbance is inconsistent: with a
    wrong s0 the return-temperature measurement pulls the screed away from the
    energy balance, and the disturbance compensates.
    """
    dist = observer_disturbance_series(g, p, warmup_h)
    return float(dist.mean()) if dist is not None and len(dist) else None


def observer_disturbance_series(g: pd.DataFrame, p: tn.TwoNodeParams,
                                warmup_h: float = 24.0) -> Optional[pd.Series]:
    """Disturbance [kW] of the replayed observer per grid row after ``warmup_h``; rows during
    airing (0.43.0, observer ``in_dip``) are left out."""
    s = observer_states(g, p, warmup_h)
    if s is None:
        return None
    s = s[~s["dip"]]
    return s["dist"] if len(s) else None


def observer_states(g: pd.DataFrame, p: tn.TwoNodeParams, warmup_h: float = 0.0) -> Optional[pd.DataFrame]:
    """The replayed observer per grid row with a room temperature: ``screed``, ``dist``, its ``slow`` part [kW]
    and whether an airing ``dip`` was going on (0.124.0, before inside :func:`observer_disturbance_series`)."""
    from .observer import Measurement, Observer

    if g.empty:
        return None
    o = Observer()
    t_start = g.index[0].timestamp() + warmup_h * 3600.0
    rows: List[Tuple[float, float, float, bool]] = []
    times: List[pd.Timestamp] = []
    if "valve" not in g:
        g = g.assign(valve=0.0)
    if "wind" not in g:
        g = g.assign(wind=np.nan)
    cols = [g[c].to_numpy(dtype=float) for c in ("RT", "AT", "VLT", "RLT", "P", "PV", "sun", "fireplace", "dhw",
                                                   "valve", "wind")]
    for k, ts in enumerate(g.index):
        rt, at, vlt, rlt, pw, pv, sun, fire, dhw, valve, wnd = (c[k] for c in cols)
        if not np.isfinite(rt):
            continue
        power = float(pw) if np.isfinite(pw) else None      # grid P is in kW
        m = Measurement(room=float(rt), outdoor=float(at) if np.isfinite(at) else None,
                        outlet=float(vlt) if np.isfinite(vlt) else None,
                        inlet=float(rlt) if np.isfinite(rlt) else None, power_kw=power, flow_lpm=None,
                        pv_kw=max(0.0, float(pv)) / 1000.0 if np.isfinite(pv) else 0.0,
                        sun=float(sun) if np.isfinite(sun) else 0.0,
                        fireplace=float(fire) if np.isfinite(fire) else 0.0,
                        dhw=bool(np.isfinite(dhw) and dhw > 0.5),
                        valve=float(valve) if np.isfinite(valve) else 0.0,
                        wind=float(wnd) if np.isfinite(wnd) else None)
        now = ts.timestamp()
        o.observe(now, m, p, power)
        if o.ready and now >= t_start:
            rows.append((o.x[1], o.x[2], o.slow_dist, o.in_dip))
            times.append(ts)
    return pd.DataFrame(rows, index=pd.DatetimeIndex(times), columns=["screed", "dist", "slow", "dip"]) if rows else None


def estimate_s0(g: pd.DataFrame, p: tn.TwoNodeParams, iters: int = 8) -> Optional[float]:
    """s0 for which the replayed observer needs no disturbance on average.

    The mean disturbance falls monotonically with s0 (a higher s0 makes the
    observer's screed warmer, so less extra heat is needed), so bisection works.
    """
    lo, hi = S0_RANGE
    d_lo = observer_disturbance(g, replace(p, s0=lo))
    d_hi = observer_disturbance(g, replace(p, s0=hi))
    if d_lo is None or d_hi is None:
        return None
    if d_lo <= 0.0:
        return lo
    if d_hi >= 0.0:
        return hi
    for _ in range(iters):
        mid = 0.5 * (lo + hi)
        d = observer_disturbance(g, replace(p, s0=mid))
        if d is None:
            return None
        if d > 0.0:
            lo = mid
        else:
            hi = mid
    return round(0.5 * (lo + hi), 3)


# ---------------------------------------------------------------------------
# Parameters
# ---------------------------------------------------------------------------
def config_params() -> tn.TwoNodeParams:
    from .observer import params_from_config

    return params_from_config()


def load_set(name: str) -> Optional[tn.TwoNodeParams]:
    """The parameter set saved in the file ``name`` of the data folder, None if there is none."""
    data = _read_json(_path(name))
    if not data or "params" not in data:
        return None
    try:
        base = config_params()
        p = replace(base, **{k: float(data["params"][k]) for k in tdd.PARAM_KEYS
                             if k in data["params"] or k not in tdd.NEW_PARAM_KEYS})   # older sets lack them
        p = replace(p, lag_h=max(0.0, float(data["params"].get("lag_h") or 0.0)))      # 0.111.0
        # 0.105.0: the season the learned sun heat stands for (0 while ``sun_season`` is off)
        p = replace(p, sun_ref=solar.reference(data.get("data_from"), data.get("data_to")))
        if bool(data.get("sun_estimated")) != solar.estimated():
            p = replace(p, gpv=base.gpv, dpv=0.0)        # 0.106.0: learned per kW of another sun
        return p if p.valid() else None
    except (KeyError, TypeError, ValueError):
        return None


def balance_active() -> bool:
    """0.99.0: the control uses the set fitted with the heat balance (``two_node_fit_heat_balance``).

    Only when that set exists; until then the ordinary one stays in charge."""
    return (bool(config.TWO_NODE_FIT_HEAT_BALANCE) and str(config.TWO_NODE_PARAMS_SOURCE) == "auto"
            and load_set(BALANCE_FILE) is not None)


def weather_active() -> bool:
    """0.111.0: the control uses the set with the walls' delay and the wind (``two_node_weather_loss``).

    Only while FloorTwin's own check found that it predicts this house better, and only when it was learned
    from the set that would be in charge without it."""
    if not config.TWO_NODE_WEATHER_LOSS or str(config.TWO_NODE_PARAMS_SOURCE) != "auto":
        return False
    data = _read_json(_path(WEATHER_FILE)) or {}
    return bool(data.get("used")) and bool(data.get("balance")) == balance_active() and load_set(WEATHER_FILE) is not None


def set_name() -> str:
    """Name of the learned set in charge, as the cycle log marks it (``params_set``)."""
    name = [n for n, on in (("balance", balance_active()), ("weather", weather_active())) if on]
    return "_".join(name) or "ordinary"


def active_file() -> str:
    """File of the learned set in charge.  Every reader except the fits themselves goes through here."""
    if weather_active():
        return WEATHER_FILE
    return BALANCE_FILE if balance_active() else PARAMS_FILE


def auto_info() -> Dict[str, Any]:
    """The saved record of the learned set in charge ({} without one)."""
    return _read_json(_path(active_file())) or {}


def load_auto_params() -> Optional[tn.TwoNodeParams]:
    """The learned set in charge."""
    return load_set(active_file())


def auto_dist_start() -> float:
    """0.78.2: start disturbance [kW] of the current auto set (0 if unknown)."""
    try:
        v = float(auto_info().get("dist_start_kw") or 0.0)
    except (TypeError, ValueError):
        return 0.0
    return float(np.clip(v, -DIST_START_MAX, DIST_START_MAX)) if np.isfinite(v) else 0.0


def dist_start(g: pd.DataFrame, p: tn.TwoNodeParams, hours: float = DIST_START_HOURS) -> Optional[float]:
    """0.78.2: mean observer disturbance [kW] of ``p`` over the newest ``hours`` of ``g``.

    On a parameter change the runtime observer starts with this value: resetting it to 0 threw
    away a loss the new set is known to need and let the plan coast too long (owner, 15.12.)."""
    try:
        ser = observer_disturbance_series(g, p)
    except Exception:  # pragma: no cover - logged, never fatal
        LOGGER.warning("Start disturbance not computed", exc_info=True)
        return None
    if ser is None or not len(ser):
        return None
    last = ser[ser.index >= ser.index[-1] - pd.Timedelta(hours=hours)]
    return round(float(np.clip(last.mean(), -DIST_START_MAX, DIST_START_MAX)), 3)


def limit_step(new: tn.TwoNodeParams, cur: tn.TwoNodeParams, max_step: float,
               free: Iterable[str] = ()) -> Tuple[tn.TwoNodeParams, Dict[str, float]]:
    """Clip each parameter change to ``max_step`` of max(|current|, scale); ``free`` keys (kv with
    a direct estimate, 0.53.0) go straight to the new value."""
    changes, clipped = {}, {}
    free = set(free)
    for k in tdd.PARAM_KEYS:
        if k == "s0" or k in free or (k in tdd.NEW_PARAM_KEYS and getattr(cur, k) == 0.0):
            # s0: observer consistency offset, re-estimated every run; kv, dpv: first learned value
            changes[k] = getattr(new, k)
            continue
        a, b = getattr(cur, k), getattr(new, k)
        lim = max_step * max(abs(a), tdd.PRIOR_SCALE[k])
        d = float(np.clip(b - a, -lim, lim))
        changes[k] = a + d
        if abs(b - a) > lim + 1e-12:
            clipped[k] = round(b, 4)
    return replace(new, **changes), clipped


def curve_change(a: tn.TwoNodeParams, b: tn.TwoNodeParams) -> float:
    """Largest difference [K] of the two sets' heating curves."""
    ca, cb = tdd.heating_curve(a), tdd.heating_curve(b)
    return max(abs(ca[t] - cb[t]) for t in ca)


def limit_curve(new: tn.TwoNodeParams, cur: tn.TwoNodeParams,
                limit_k: float = MAX_CURVE_CHANGE_K) -> Tuple[tn.TwoNodeParams, float]:
    """``(set, share)``: the largest share of the step ``cur`` → ``new`` that changes the heating
    curve by at most ``limit_k`` (0.98.0).

    Before, a larger change rejected the whole set.  The same step came out again the next night,
    so a house whose start values were off never learned (simulated 9 kW house: 5 of 7 starts)."""
    if curve_change(cur, new) <= limit_k:
        return new, 1.0

    def part(share: float) -> tn.TwoNodeParams:
        vals = {k: getattr(cur, k) + share * (getattr(new, k) - getattr(cur, k))
                for k in tdd.PARAM_KEYS if k != "s0"}
        return replace(new, **vals)

    lo, hi = 0.0, 1.0
    for _ in range(30):
        mid = 0.5 * (lo + hi)
        if curve_change(cur, part(mid)) <= limit_k:
            lo = mid
        else:
            hi = mid
    return part(lo), lo


def airing_drop_k() -> float:
    """The fit's own airing filter (0.60.0, ``two_node_fit_airing_drop_k``, fall within an hour).

    Until 0.59.0 the fit used the observer's ``two_node_airing_drop_k`` / airing window; the owner's
    0.07 K in 20 min dropped 30 % of the training windows and made the fit slightly worse."""
    return float(getattr(config, "TWO_NODE_FIT_AIRING_DROP_K", 0.0) or 0.0)


def prepare_fit_grid(g: pd.DataFrame) -> pd.DataFrame:
    return tdd.prepare(g, airing_drop_k(), steps=tdd.DIP_LOOKBACK)


def fixed_params(g_train: pd.DataFrame, train: "tdd.Windows", fire_temp: bool) -> Tuple[set, Dict[str, Any]]:
    """Parameters the data cannot identify, kept at the current value.

    * ``u`` without enough outdoor temperature range;
    * ``kv`` (0.43.0) until the return valves were open ``MIN_VALVE_HOURS`` in the training rows
      (0.42.0 asked for a 2 % share, which a long window with a short valve history never reaches);
    * ``dpv`` (0.43.0) unless both halves of the day have ``MIN_SUN_SHARE`` sunny steps;
    * ``gfp`` while the fireplace module learns it from the fireplace temperature;
    * ``uw`` (0.76.0) without a wind sensor, or with wind values in less than ``MIN_WIND_SHARE`` of
      the training steps, or with a calm mean below ``MIN_WIND_MS``.
    """
    at_values = train.ta.ravel()
    at_range = float(np.percentile(at_values, 95) - np.percentile(at_values, 5)) if at_values.size else 0.0
    fixed = {"u"} if at_range < MIN_AT_RANGE_K else set()
    valve = g_train["valve"].fillna(0.0) if "valve" in g_train else pd.Series(dtype=float)
    valve_hours = float(valve.sum()) * tn.STEP_H
    valve_share = float(valve.mean()) if len(valve) else 0.0
    if valve_hours < tdd.MIN_VALVE_HOURS or valve_share > tdd.MAX_VALVE_SHARE:
        fixed.add("kv")        # 0.43.2: a valve open most of the time cannot be told apart from q0
    sunny = train.pv > tdd.SUNNY_KW
    pm = train.pm > 0.5
    am_share = float(sunny[~pm].mean()) if (~pm).any() else 0.0
    pm_share = float(sunny[pm].mean()) if pm.any() else 0.0
    if min(am_share, pm_share) < tdd.MIN_SUN_SHARE:
        fixed.add("dpv")
    if fire_temp:
        fixed.add("gfp")
    from . import wind
    w = g_train["wind"] if "wind" in g_train else pd.Series(dtype=float)
    wind_share = float(w.notna().mean()) if len(w) else 0.0
    wind_mean = float(w.mean()) if w.notna().any() else 0.0
    if not wind.configured() or wind_share < tdd.MIN_WIND_SHARE or wind_mean < tdd.MIN_WIND_MS:
        fixed.add("uw")
    info = {"at_range_k": round(at_range, 2), "valve_hours": round(valve_hours, 1),
            "wind_share": round(wind_share, 3), "wind_mean_ms": round(wind_mean, 2),
            "valve_share": round(valve_share, 4),
            "sun_share_morning": round(am_share, 3), "sun_share_afternoon": round(pm_share, 3)}
    return fixed, info


def bound_hits(p: tn.TwoNodeParams, names: List[str], fire: "tdd.Windows", fixed: set) -> List[str]:
    """Parameters at a bound.  eta = 1 and kv = 0 are physical limits ("no loss", "no measurable
    valve effect"), not signs of a bad fit."""
    hits = tdd.at_bounds(p, [n for n in names if n != "eta"] + (["gfp"] if len(fire) and "gfp" not in fixed else []))
    return [h for h in hits if not (h == "kv" and p.kv <= tdd.FIT_LB["kv"] + 1e-3)]


def _with_fire_share(store: pd.DataFrame) -> pd.DataFrame:
    """0.107.0: the store with the fire's strength from its temperature, as the control uses it live."""
    try:
        from . import fireplace
        return fireplace.apply(store) if fireplace.configured() else store
    except Exception:  # pragma: no cover - logged, never fatal
        LOGGER.warning("Fireplace temperature not applied to the room models", exc_info=True)
        return store


def window_grid(store: pd.DataFrame, now: pd.Timestamp) -> Tuple[pd.DataFrame, bool, Optional[float]]:
    """``(grid, fire_temp, kv_anchor)``: the fit window with everything the fits need."""
    g = store[store.index >= now - pd.Timedelta(days=window_days(now))]
    fire_temp = False
    try:                                  # 0.35.0: fireplace heat share from the temperature
        from . import fireplace
        if fireplace.configured():
            g2 = fireplace.apply(g)
            fire_temp = g2 is not g
            g = g2
    except Exception:  # pragma: no cover - logged, never fatal
        LOGGER.warning("Fireplace temperature not applied to the fit", exc_info=True)
    g = prepare_fit_grid(g)                           # 0.43.0: room dropouts, airing dips
    kv_anchor = None
    try:                                              # 0.53.0: switched circuits
        from . import valves
        if valves.configured() and "valve" in g:
            g = g.assign(valve=valves.effective(g))
            kv_anchor = valves.kv_total()
    except Exception:  # pragma: no cover - logged, never fatal
        LOGGER.warning("Switched circuits not applied to the fit", exc_info=True)
    return g, fire_temp, kv_anchor


def fit_once(store: pd.DataFrame, now: Optional[datetime] = None, fresh: bool = False) -> Dict[str, Any]:
    """Fit the window of ``store``.  ``fresh`` (0.39.0, first fit after a sensor change): the
    current set was learned with another sensor, so no step limit, no minimum gain and no limit
    of the heating-curve change – the validation, bounds and time-constant checks stay.  0.98.0:
    the same for the very first fit, whose current set is only a guess (options or house data)."""
    now = pd.Timestamp(now or _now())
    wdays = window_days(now)
    val_days = int(config.TWO_NODE_FIT_VALIDATION_DAYS)
    g, fire_temp, kv_anchor = window_grid(store, now)
    result: Dict[str, Any] = {"ts": now.isoformat(), "status": "rejected", "reasons": [],
                              "reason_codes": [], "fireplace_from_temp": fire_temp}
    if fresh:
        result["fresh_after_sensor_change"] = True
    codes = result["reason_codes"]
    if len(g) < tdd.HORIZON + tdd.WARMUP + 50:
        result["reasons"].append("not enough data in store")
        codes.append({"code": "no_data"})
        return result
    end = g.index.max()
    val_from = end - pd.Timedelta(days=val_days)
    # 0.79.0: clean hold-out – a training window predicts up to 8 h after its start, so training
    # starts end one horizon before the validation days, and validation windows start in them
    # (before, both overlapped by 8 h)
    train_to = val_from - pd.Timedelta(hours=tdd.HORIZON * tn.STEP_H)
    train = tdd.Windows(g, tdd.window_starts(g, g.index.min(), train_to, every=stride(wdays)))
    val = tdd.Windows(g, tdd.window_starts(g, val_from, end))
    fire = tdd.Windows(g, tdd.window_starts(g, g.index.min(), end, with_fireplace=True))
    result.update(data_from=g.index.min().isoformat(), data_to=end.isoformat(),
                  n_train=len(train), n_val=len(val), n_fireplace=len(fire))
    # 0.60.0: the validation over all windows, airing included (information only – the acceptance
    # stays on the filtered windows), and the share of training windows the airing filter drops
    g_all = g.assign(dip=False)
    val_all = tdd.Windows(g_all, tdd.window_starts(g_all, val_from, end))
    n_train_all = len(tdd.window_starts(g_all, g.index.min(), train_to, every=stride(wdays)))
    result.update(n_val_all=len(val_all), airing_windows_dropped=round(1.0 - len(train) / n_train_all, 3)
                  if n_train_all else 0.0)
    if len(train) < MIN_TRAIN_WINDOWS or len(val) < MIN_VAL_WINDOWS:
        codes.append({"code": "few_windows", "train": len(train), "min_train": MIN_TRAIN_WINDOWS,
                      "val": len(val), "min_val": MIN_VAL_WINDOWS})
        result["reasons"].append(f"too few windows (train {len(train)}/{MIN_TRAIN_WINDOWS}, "
                                 f"validation {len(val)}/{MIN_VAL_WINDOWS})")
        return result

    current = load_set(PARAMS_FILE)
    result["current_source"] = "auto" if current is not None else "config"
    if current is None and not fresh:
        fresh = result["first_fit"] = True
    current = current or config_params()
    if fire_temp:                         # gfp is the fireplace module's learned heat (fitted there)
        from . import fireplace
        current = fireplace.params(current, balance=False)
    current = current.with_sun_ref(solar.reference(g.index.min(), end))     # 0.105.0
    fixed, info = fixed_params(g[g.index < val_from], train, fire_temp)
    result.update(info, fixed=sorted(fixed))
    result["airing_rows"] = int(g["dip"].sum())
    # 0.53.0: the room temperature barely tells kv from q0 (owner's data: kv 0 … 0.3 kW fit equally
    # well), so the prior and the start of kv are the direct estimate from the heat-pump heat.
    prior = current
    if kv_anchor is not None and "kv" not in fixed:
        prior = replace(current, kv=kv_anchor)
        result["kv_anchor"] = kv_anchor
    x0 = prior

    raw = tdd.fit(train, current, fire, prior=prior, prior_weight=PRIOR_WEIGHT,
                  fixed=fixed, x0=x0)
    names = [n for n in tdd.FIT_NAMES if n not in fixed]
    # eta = 1 is the physical limit (water leaves at screed temperature) and
    # is reached by every fit so far; it is not a sign of a bad fit.
    hits = bound_hits(raw, names, fire, fixed)
    bound_fixed = [h for h in hits if h in tdd.NEW_PARAM_KEYS]
    if bound_fixed and len(bound_fixed) == len(hits):
        # 0.43.2: kv / dpv at a bound are not identifiable from these data – keep them and refit the
        # rest instead of rejecting the whole set (owner 2026-12-06: kv at its bound blocked the fit)
        fixed |= set(bound_fixed)
        result.update(fixed=sorted(fixed), bound_fixed=bound_fixed)
        raw = tdd.fit(train, current, fire, prior=prior, prior_weight=PRIOR_WEIGHT, fixed=fixed, x0=x0)
        names = [n for n in tdd.FIT_NAMES if n not in fixed]
        hits = bound_hits(raw, names, fire, fixed)
    # 0.59.0: a parameter the data cannot tell from zero (standard error above its value) keeps
    # its previous value unless the change is significant (WEAK_SIGNIFICANCE standard errors);
    # the rest is refitted around it.  Owner's grid: q0, kv, dpv (±0.05 kW around ~0).
    if not fresh and names:
        se = tdd.standard_errors(train, raw, names)
        weak = sorted(n for n, e in se.items()
                      if e > WEAK_REL_SE * abs(getattr(raw, n))
                      and abs(getattr(raw, n) - getattr(prior, n)) < WEAK_SIGNIFICANCE * e)
        result["std_err"] = {n: round(e, 4) for n, e in se.items()}
        if weak:
            fixed |= set(weak)
            result.update(fixed=sorted(fixed), weak_kept=weak)
            raw = tdd.fit(train, prior, fire, prior=prior, prior_weight=PRIOR_WEIGHT, fixed=fixed, x0=x0)
            names = [n for n in tdd.FIT_NAMES if n not in fixed]
            hits = bound_hits(raw, names, fire, fixed)
    if fresh:
        limited, clipped = raw, {}
    else:
        limited, clipped = limit_step(raw, current, float(config.TWO_NODE_FIT_MAX_STEP),
                                      free=("kv",) if "kv_anchor" in result else ())
        limited, share = limit_curve(limited, current)
        if share < 1.0:
            result["curve_step_share"] = round(share, 3)

    pred_cur, pred_new = tdd.predict(current, val), tdd.predict(limited, val)
    mae_cur = tdd.metrics(pred_cur, val.obs)
    mae_new = tdd.metrics(pred_new, val.obs)
    # 0.79.0: the gain at 4 h and its standard error from 8-h blocks (overlapping windows are not
    # independent: ~80 validation windows hold only a handful of independent periods)
    gain4, gain_se, n_blocks = tdd.paired_gain(val, pred_cur, pred_new)
    result.update(val_gain_4h=round(gain4, 5), val_gain_4h_se=None if not np.isfinite(gain_se) else round(gain_se, 5),
                  val_blocks=n_blocks)
    mae_all_cur = tdd.metrics(tdd.predict(current, val_all), val_all.obs)
    mae_all_new = tdd.metrics(tdd.predict(limited, val_all), val_all.obs)
    curve_cur, curve_new = tdd.heating_curve(current), tdd.heating_curve(limited)
    taus = tdd.eigen_time_constants(limited)
    reasons = result["reasons"]
    if hits:
        reasons.append(f"parameters at bounds: {hits}")
        codes.append({"code": "bounds", "params": hits})
    first_set = fresh                                 # no learned set yet, or a sensor changed
    new4, cur4 = mae_new["4h"][0], mae_cur["4h"][0]
    if new4 > cur4 * VAL_TOLERANCE:
        reasons.append(f"validation MAE 4h worse ({new4:.4f} > {cur4:.4f})")
        codes.append({"code": "worse", "new": round(new4, 4), "old": round(cur4, 4)})
    elif not first_set and new4 > cur4 * (1.0 - MIN_GAIN):
        # not better: keep the current set (no parameter random walk)
        reasons.append(f"no real improvement ({new4:.4f} vs {cur4:.4f}, at least {MIN_GAIN:.1%} needed)")
        codes.append({"code": "no_gain", "new": round(new4, 4), "old": round(cur4, 4), "min_gain": MIN_GAIN})
    elif not first_set and not (np.isfinite(gain_se) and gain4 >= GAIN_Z * gain_se):
        # 0.79.0: better on average, but not by more than the scatter between the 8-h blocks
        reasons.append(f"improvement within the noise ({gain4:.4f} K, standard error {gain_se:.4f} K)")
        codes.append({"code": "not_significant", "new": round(new4, 4), "old": round(cur4, 4),
                      "gain": round(gain4, 4), "se": None if not np.isfinite(gain_se) else round(gain_se, 4)})
    if not (0.3 <= taus[0] and taus[1] <= 500.0):
        reasons.append(f"implausible time constants {taus}")
        codes.append({"code": "tau", "taus": [round(t, 2) for t in taus]})
    if not limited.valid():
        reasons.append("invalid parameters")
        codes.append({"code": "invalid"})
    dynamic_ok = not reasons
    chosen = limited if dynamic_ok else current
    kv_only = False
    if (not dynamic_ok and kv_anchor is not None and "kv" not in fixed
            and abs(kv_anchor - current.kv) >= KV_MIN_CHANGE):
        # 0.53.0: kv is measured from the heat-pump heat, not identified by the room temperature –
        # take it alone when the rest of the set is not taken and the forecast stays as good
        cand = replace(current, kv=kv_anchor)
        mae_kv = tdd.metrics(tdd.predict(cand, val), val.obs)["4h"][0]
        result["val_mae_4h_kv_only"] = round(mae_kv, 4)
        if mae_kv <= cur4 * VAL_TOLERANCE and cand.valid():
            chosen, kv_only = cand, True

    # s0: observer consistency for the chosen set (training data only), then
    # the mean observer disturbance on the validation days as a check.
    g_train = g[g.index < val_from]
    g_val = g[g.index >= val_from - pd.Timedelta(hours=24)]
    s0_new = estimate_s0(g_train, chosen)
    s0_changed = s0_new is not None and abs(s0_new - current.s0) >= S0_MIN_CHANGE
    dist_val_old = observer_disturbance(g_val, current)
    keep = replace(chosen, s0=current.s0)
    dist_keep = dist_val_old if keep == current else observer_disturbance(g_val, keep)
    if s0_changed:
        cand = replace(chosen, s0=s0_new)
        dist_cand = observer_disturbance(g_val, cand)
        if (dist_cand is not None and dist_keep is not None
                and abs(dist_cand) > abs(dist_keep) + S0_DIST_TOL):
            # 0.78.1: an s0 that makes the validation days worse is not taken (it only absorbed
            # something else in the training data, e.g. a different PV scale)
            s0_changed = False
            chosen, dist_val = keep, dist_keep
            result["s0_rejected"] = round(s0_new, 4)
            codes.append({"code": "s0_worse", "s0": round(s0_new, 3), "new": round(dist_cand, 3),
                          "old": round(dist_keep, 3)})
            reasons.append(f"s0 {s0_new:+.2f} K would raise the unexplained heat on the validation days "
                           f"({dist_keep:+.2f} -> {dist_cand:+.2f} kW)")
        else:
            chosen, dist_val = cand, dist_cand
    else:
        if s0_new is not None:
            chosen = replace(chosen, s0=s0_new)
        dist_val = observer_disturbance(g_val, chosen) if chosen != current else dist_val_old
    result.update(s0_estimated=s0_new, s0_previous=round(current.s0, 4),
                  observer_dist_val_kw=None if dist_val is None else round(dist_val, 3),
                  observer_dist_val_kw_previous=None if dist_val_old is None else round(dist_val_old, 3))
    dist_ok = dist_val is None or abs(dist_val) <= MAX_DIST_KW
    if not dist_ok:
        reasons.append(f"observer needs {dist_val:+.2f} kW unexplained heat on the validation days")
        codes.append({"code": "disturbance", "value": round(dist_val, 3), "limit": MAX_DIST_KW})

    result.update(
        params_raw={k: round(getattr(raw, k), 4) for k in tdd.PARAM_KEYS},
        params_new={k: round(getattr(chosen, k), 4) for k in tdd.PARAM_KEYS},
        params_current={k: round(getattr(current, k), 4) for k in tdd.PARAM_KEYS},
        clipped=clipped if dynamic_ok else {}, bounds_hit=hits,
        val_mae_current={k: round(v[0], 4) for k, v in mae_cur.items()},
        val_mae_new={k: round(v[0], 4) for k, v in mae_new.items()},
        val_mae_all_current={k: round(v[0], 4) for k, v in mae_all_cur.items()},
        val_mae_all_new={k: round(v[0], 4) for k, v in mae_all_new.items()},
        curve_current={str(k): round(v, 2) for k, v in curve_cur.items()},
        curve_new={str(k): round(v, 2) for k, v in curve_new.items()},
        time_constants_h=[round(t, 1) for t in taus],
    )
    if dynamic_ok and dist_ok:
        result["status"] = "accepted"
    elif kv_only and (dist_ok or dist_val_old is None or abs(dist_val) < abs(dist_val_old)):
        result["status"] = "kv_updated"                # dynamics kept, the measured kv (and s0) taken
        result["params_new"] = {k: round(getattr(chosen, k), 4) for k in tdd.PARAM_KEYS}
        result["val_mae_new"] = dict(result["val_mae_current"], **{"4h": result["val_mae_4h_kv_only"]})
    elif s0_changed and chosen.valid() and (dist_ok or dist_val_old is None or abs(dist_val) < abs(dist_val_old)):
        # dynamics kept, only the observer offset is corrected
        result["status"] = "s0_updated"
        result["params_new"] = {k: round(getattr(replace(current, s0=chosen.s0), k), 4) for k in tdd.PARAM_KEYS}
        result["val_mae_new"] = result["val_mae_current"]
        result["val_mae_all_new"] = result["val_mae_all_current"]
    else:
        return result
    result["dist_start_kw"] = dist_start(g_val, replace(chosen, **result["params_new"]))
    _write_json(_path(PARAMS_FILE), {
        "params": result["params_new"], "accepted_at": now.isoformat(), "status": result["status"],
        "data_from": result["data_from"], "data_to": result["data_to"],
        **({"sun_estimated": True} if solar.estimated() else {}),
        "n_train": len(train), "n_val": len(val),
        "val_mae_4h": result["val_mae_new"]["4h"], "val_mae_4h_previous": result["val_mae_current"]["4h"],
        "observer_dist_val_kw": result["observer_dist_val_kw"],
        "fixed": result["fixed"], "clipped": result["clipped"],
        "weak_kept": result.get("weak_kept", []), "std_err": result.get("std_err", {}),
        "val_mae_4h_all_windows": result["val_mae_all_new"]["4h"],
        "airing_windows_dropped": result.get("airing_windows_dropped"),
        "dist_start_kw": result["dist_start_kw"],
    })
    return result


# ---------------------------------------------------------------------------
# Window comparison (0.41.0): 60 days against all heating days, the owner decides
# ---------------------------------------------------------------------------
COMPARE_FILE = "fit_compare.json"
COLD_DAYS = 7                 # the coldest heating days held out of both trainings
COLD_MIN_ROWS = 100           # a day needs this many valid 10-min rows (of 144)


def stride(days: int) -> int:
    """Window stride: every 3rd start up to 120 days, coarser beyond, so a long window costs at
    most about twice a 60-day fit."""
    return max(3, int(round(3 * days / 120.0)))


def compare_windows(store: pd.DataFrame, now: Optional[datetime] = None) -> Dict[str, Any]:
    """Fit ``two_node_fit_window_days`` and the whole store (all heating days) on the same
    holdouts – the newest validation days and the coldest heating days – and compare the MAE 4 h.
    Nothing is accepted; the result goes to ``fit_compare.json`` for the fit page."""
    t0 = time.monotonic()
    now = pd.Timestamp(now or _now())
    out: Dict[str, Any] = {"ts": now.isoformat(), "status": "error"}
    g = store
    fire_temp = False
    try:
        from . import fireplace
        if fireplace.configured():
            g2 = fireplace.apply(g)
            fire_temp = g2 is not g
            g = g2
    except Exception:  # pragma: no cover - logged, never fatal
        LOGGER.warning("Fireplace temperature not applied to the comparison", exc_info=True)
    g = prepare_fit_grid(g)
    if len(g) < tdd.HORIZON + tdd.WARMUP + 50:
        out["reason"] = "not enough data in store"
        _write_json(_path(COMPARE_FILE), out)
        return out
    end = g.index.max()
    val_from = end - pd.Timedelta(days=int(config.TWO_NODE_FIT_VALIDATION_DAYS))
    ok = g["ok"].to_numpy(dtype=bool)
    day = g.index.floor("D")
    daily = pd.DataFrame({"at": g["AT"].where(ok), "n": ok.astype(int)}, index=g.index).groupby(day).agg(
        at=("at", "mean"), n=("n", "sum"))
    cand = daily[(daily["n"] >= COLD_MIN_ROWS) & (daily.index < val_from.floor("D"))]
    cold = list(cand.sort_values("at").index[:COLD_DAYS])
    is_cold = np.asarray(day.isin(cold))
    hold = is_cold | np.asarray(g.index >= val_from - pd.Timedelta(hours=12))

    def masked(keep: np.ndarray) -> pd.DataFrame:
        h = g.copy()
        h["ok"] = ok & keep
        return h

    g_val = masked(np.ones(len(g), dtype=bool))
    val_new = tdd.Windows(g_val, tdd.window_starts(g_val, val_from - pd.Timedelta(hours=8), end))
    g_cold = masked(is_cold)
    val_cold = tdd.Windows(g_cold, tdd.window_starts(g_cold, g.index.min(), end, every=1))
    current = load_set(PARAMS_FILE) or config_params()
    if fire_temp:
        from . import fireplace
        current = fireplace.params(current, balance=False)
    short_days = int(config.TWO_NODE_FIT_WINDOW_DAYS)
    long_days = int(np.ceil((end - g.index.min()).total_seconds() / 86400.0))
    variants: Dict[str, Any] = {}
    for name, days in (("short", short_days), ("long", long_days)):
        t1 = time.monotonic()
        in_win = np.asarray(g.index >= end - pd.Timedelta(days=days))
        h = masked(in_win & ~hold)
        train = tdd.Windows(h, tdd.window_starts(h, g.index.min(), end, every=stride(days)))
        fire = tdd.Windows(h, tdd.window_starts(h, g.index.min(), end, with_fireplace=True))
        res: Dict[str, Any] = {"days": days, "n_train": len(train),
                               "from": g.index[in_win].min().isoformat() if in_win.any() else None}
        if len(train) < MIN_TRAIN_WINDOWS:
            res["reason"] = f"too few windows ({len(train)}/{MIN_TRAIN_WINDOWS})"
            variants[name] = res
            continue
        at = train.ta.ravel()
        fixed, _ = fixed_params(h[in_win & ~hold], train, fire_temp)
        p = tdd.fit(train, current, fire, prior=current, prior_weight=PRIOR_WEIGHT, fixed=fixed, x0=current)
        res.update(at_min=round(float(np.percentile(at, 1)), 1), at_max=round(float(np.percentile(at, 99)), 1),
                   fixed=sorted(fixed), params={k: round(getattr(p, k), 4) for k in tdd.PARAM_KEYS},
                   duration_s=round(time.monotonic() - t1, 1))
        for vname, val in (("mae_new", val_new), ("mae_cold", val_cold)):
            res[vname] = round(tdd.metrics(tdd.predict(p, val), val.obs)["4h"][0], 4) if len(val) else None
        variants[name] = res
    cur = {}
    for vname, val in (("mae_new", val_new), ("mae_cold", val_cold)):
        cur[vname] = round(tdd.metrics(tdd.predict(current, val), val.obs)["4h"][0], 4) if len(val) else None
    out.update(status="ok", variants=variants, current=cur, n_val_new=len(val_new), n_val_cold=len(val_cold),
               cold_days=[d.date().isoformat() for d in cold],
               cold_at=round(float(cand.loc[cold, "at"].mean()), 1) if cold else None,
               use_import=bool(config.TWO_NODE_FIT_USE_IMPORT),
               duration_s=round(time.monotonic() - t0, 1))
    s, l_ = variants.get("short", {}), variants.get("long", {})
    if s.get("mae_new") is not None and l_.get("mae_new") is not None:
        score = lambda v: (v["mae_new"] + (v["mae_cold"] if v.get("mae_cold") is not None else v["mae_new"])) / 2
        out["better"] = "long" if score(l_) < score(s) else "short"
    _write_json(_path(COMPARE_FILE), out)
    LOGGER.info("Fit window comparison: %s", {k: {x: v.get(x) for x in ("days", "mae_new", "mae_cold")}
                                              for k, v in variants.items()})
    return out


def request_compare() -> None:
    """Dashboard / import job: run the window comparison with the next fit run, started now."""
    os.makedirs(data_dir(), exist_ok=True)
    meta = _read_json(_path(META_FILE)) or {}
    meta["compare_requested"] = True
    _write_json(_path(META_FILE), meta)
    request_run()


def load_compare() -> Optional[Dict[str, Any]]:
    return _read_json(_path(COMPARE_FILE))


# ---------------------------------------------------------------------------
# Run (subprocess entry point)
# ---------------------------------------------------------------------------
def _search_handover(ha_client: Any) -> Tuple[Any, Optional[Dict[str, Any]]]:
    """0.107.0: an import without a known hand-over to Home Assistant gets it now: ``(client, result)``.

    The result is None when there is nothing to search.  Without an answer nothing changes and the next
    night tries again."""
    from . import import_ha
    if import_ha.known():
        return ha_client, None
    try:
        if ha_client is None:
            from .ha import create_ha_client
            ha_client = create_ha_client()
        res = import_ha.update(ha_client)
    except Exception as exc:  # pragma: no cover - logged, never fatal
        LOGGER.exception("History import: hand-over to Home Assistant not searched")
        res = {"status": "error", "reason": str(exc)}
    if res.get("status") == "error":
        LOGGER.warning("History import: where Home Assistant's own values begin is still unknown (%s); "
                       "next try with the next nightly run", res.get("reason"))
    return ha_client, res


def run(do_ingest: bool = True, do_fit: bool = True, ha_client: Any = None) -> Dict[str, Any]:
    os.makedirs(data_dir(), exist_ok=True)
    started = _now()
    summary: Dict[str, Any] = {"started_at": started.isoformat()}
    meta = _read_json(_path(META_FILE)) or {}
    store = load_store()
    fresh = bool(meta.get("fresh_fit_pending"))
    changed = sensor_changes(meta) if do_ingest else {}
    if do_ingest and meta.get("rebuild_requested") and not changed:
        changed = {"history_import": [None, "rebuild"]}      # 0.40.0: rebuild through the import
    if do_ingest:
        ha_client, handover = _search_handover(ha_client)
        if handover is not None:
            summary["import_handover"] = handover
            if handover.get("replaced") and not changed:
                changed = {"history_import": [None, "home_assistant"]}
    if changed:
        # 0.39.0: ingest only appends after the newest row, so the old sensor would stay in the
        # window for up to 60 days and mix with the new one.  Rebuild from HA history instead
        # (as far back as the recorder keeps it); seeds hold the old sensor and are not re-imported.
        LOGGER.info("Two-node store: sensors changed (%s), rebuilding from HA history",
                    ", ".join(f"{k}: {a} → {b}" for k, (a, b) in changed.items()))
        store = empty_store()
        summary["sensor_change"] = changed
        # 0.76.0: a new wind sensor only adds a column – the other sensors did not change, so the
        # next fit stays an ordinary one (step limit, minimum gain)
        fresh = fresh or not set(changed) <= {"wind"}
    elif meta and meta.get("version") != tdd.DATA_RULES_VERSION:
        LOGGER.info("Two-node store: data rules changed, rebuilding from HA and seeds")
        store = empty_store()
        if "house" not in history_overlay.separated():       # 0.108.0: the seeds are imported data too
            for path in glob.glob(os.path.join(_path("seed"), "imported", "*.csv*")):
                shutil.copy(path, _path("seed"))
    store, seeds = import_seeds(store)
    summary["seeds"] = seeds
    if do_ingest:
        if ha_client is None:
            from .ha import create_ha_client

            ha_client = create_ha_client()
        if not len(store) and import_start() is not None and not meta.get("rebuild_requested") \
                and "import_handover" not in summary:
            try:                                # 0.106.1: a sensor changed – where does its own history begin?
                from . import import_ha
                import_ha.update(ha_client)
            except Exception:  # pragma: no cover - logged, never fatal
                LOGGER.exception("History import: hand-over to Home Assistant not updated")
        store, info = ingest(ha_client, store)
        summary["ingest"] = info
    if seeds or do_ingest:
        save_store(store, fresh_fit_pending=fresh)
    summary["store_rows"] = int(len(store))
    summary["store_from"] = store.index.min().isoformat() if len(store) else None
    summary["store_to"] = store.index.max().isoformat() if len(store) else None
    if do_ingest:
        try:                                    # compressor profile from the same history (0.24.0)
            from . import hpprofile
            if hpprofile.configured():
                summary["hp_profile"] = hpprofile.update(ha_client)
        except Exception as exc:  # pragma: no cover - logged, never fatal
            LOGGER.exception("Compressor profile update failed")
            summary["hp_profile"] = {"status": "error", "reason": str(exc)}
        try:                                    # defrost cycles from the same history (0.28.0)
            from . import dfprofile
            if dfprofile.configured():
                summary["defrost_profile"] = dfprofile.update(ha_client)
        except Exception as exc:  # pragma: no cover - logged, never fatal
            LOGGER.exception("Defrost profile update failed")
            summary["defrost_profile"] = {"status": "error", "reason": str(exc)}
        try:                                    # 0.106.0: how clear the sky was, from the same history
            from . import sunestimate
            summary["sun_estimate"] = sunestimate.nightly(ha_client, store)
        except Exception as exc:  # pragma: no cover - logged, never fatal
            LOGGER.exception("Sun estimate failed")
            summary["sun_estimate"] = {"status": "error", "reason": str(exc)}
    if solar.estimated():                       # the learning below sees the estimate instead of PV
        from . import sunestimate
        measured, store = store, sunestimate.apply(store)
    else:
        measured = store
    store = standstill.without(store)           # 0.134.0: not from a room sensor that stood still
    if do_fit:
        try:                                    # fireplace heat and course from its temperature (0.35.0)
            from . import fireplace
            if fireplace.configured():
                if do_ingest:
                    summary["fireplace_history"] = fireplace.fetch(ha_client)
                p_now = load_set(PARAMS_FILE) or config_params()
                summary["fireplace"] = fireplace.learn(store, p_now, balance=load_set(BALANCE_FILE))
        except Exception as exc:  # pragma: no cover - logged, never fatal
            LOGGER.exception("Fireplace learning failed")
            summary["fireplace"] = {"status": "error", "reason": str(exc)}
        try:                                    # 0.42.0: open share of the return valves per hour
            from . import valves
            if valves.configured():
                summary["valve_profile"] = valves.learn_profile(store)
                valves.save_hours(store)                # 0.132.1: for the heating curve in the statistics
        except Exception as exc:  # pragma: no cover - logged, never fatal
            LOGGER.exception("Valve profile failed")
            summary["valve_profile"] = {"status": "error", "reason": str(exc)}
        try:                                    # 0.95.0: daily course of the sun protection
            from . import sunprofile
            if sunprofile.configured():
                summary["sun_profile"] = sunprofile.learn_profile(store)
        except Exception as exc:  # pragma: no cover - logged, never fatal
            LOGGER.exception("Sun protection profile failed")
            summary["sun_profile"] = {"status": "error", "reason": str(exc)}
        if meta.get("compare_requested") and len(store):
            try:                                # 0.41.0: 60 days against all heating days
                summary["window_compare"] = {k: v for k, v in compare_windows(store).items() if k != "variants"}
            except Exception as exc:  # pragma: no cover - logged, never fatal
                LOGGER.exception("Fit window comparison failed")
                summary["window_compare"] = {"status": "error", "reason": str(exc)}
            m2 = _read_json(_path(META_FILE)) or {}
            m2.pop("compare_requested", None)
            _write_json(_path(META_FILE), m2)
        try:
            summary["fit"] = fit_once(store, fresh=fresh)
            if fresh and summary["fit"].get("status") in WRITTEN and len(store):
                save_store(measured, fresh_fit_pending=False)        # the next fits are ordinary again
        except Exception as exc:  # pragma: no cover - logged, never fatal
            LOGGER.exception("Two-node fit failed")
            summary["fit"] = {"status": "error", "reasons": [str(exc)],
                              "reason_codes": [{"code": "error", "message": str(exc)}]}
        try:                                    # 0.99.0: the second set, compared every night
            from . import heatbalance
            summary["heat_balance"] = heatbalance.fit_once(store, fresh=fresh)
        except Exception as exc:  # pragma: no cover - logged, never fatal
            LOGGER.exception("Fit with the heat balance failed")
            summary["heat_balance"] = {"status": "error", "reason": str(exc)}
        try:                                    # 0.105.0: yearly course of the sun heat, checked per month
            from . import sunseason
            summary["sun_season"] = sunseason.nightly(store)
        except Exception as exc:  # pragma: no cover - logged, never fatal
            LOGGER.exception("Check of the sun heat's yearly course failed")
            summary["sun_season"] = {"status": "error", "reason": str(exc)}
        try:                                    # 0.43.0: daily pattern of the unexplained heat
            from . import gains
            if gains.enabled() and len(store):
                summary["gain_profile"] = gains.learn_profile(store, load_set(PARAMS_FILE) or config_params())
                second = load_set(BALANCE_FILE)          # 0.99.0: the pattern belongs to its set
                if second is not None:
                    summary["gain_profile_balance"] = gains.learn_profile(store, second, balance=True)
        except Exception as exc:  # pragma: no cover - logged, never fatal
            LOGGER.exception("Gain profile failed")
            summary["gain_profile"] = {"status": "error", "reason": str(exc)}
        try:                                    # 0.111.0: the walls' delay and the wind, on top of the set in charge
            from . import weatherloss
            summary["weather_loss"] = weatherloss.nightly(store, fresh=fresh)
        except Exception as exc:  # pragma: no cover - logged, never fatal
            LOGGER.exception("Fit of the walls' delay and the wind failed")
            summary["weather_loss"] = {"status": "error", "reason": str(exc)}
        try:                                    # 0.114.0: heat missing while nobody is at home (under trial)
            from . import presence
            if presence.configured() and len(store):
                summary["presence"] = presence.nightly(ha_client if do_ingest else None, store)
        except Exception as exc:  # pragma: no cover - logged, never fatal
            LOGGER.exception("Presence failed")
            summary["presence"] = {"status": "error", "reason": str(exc)}
        try:                                    # 0.124.0: controller C's settings, once a week (under trial)
            from . import ctune
            summary["controller_c"] = ctune.nightly(store)
        except Exception as exc:  # pragma: no cover - logged, never fatal
            LOGGER.exception("Tuning of controller C failed")
            summary["controller_c"] = {"status": "error", "reason": str(exc)}
        if do_ingest:
            try:                                # 0.84.0: room models against the reference room
                from . import rooms
                summary["room_models"] = rooms.nightly(ha_client, _with_fire_share(store))
            except Exception as exc:  # pragma: no cover - logged, never fatal
                LOGGER.exception("Room models failed")
                summary["room_models"] = {"status": "error", "reason": str(exc)}
    summary["finished_at"] = _now().isoformat()
    summary["duration_s"] = round((_now() - started).total_seconds(), 1)
    os.makedirs(data_dir(), exist_ok=True)
    with open(_path(HISTORY_FILE), "a", encoding="utf-8") as fh:
        fh.write(json.dumps(summary, default=float) + "\n")
    _write_json(_path(STATUS_FILE), summary)
    return summary


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--no-ingest", action="store_true", help="only fit on the stored data")
    ap.add_argument("--no-fit", action="store_true", help="only update the store")
    ap.add_argument("--controller-c", action="store_true", help="only tune controller C on the stored data")
    args = ap.parse_args(argv)
    config.load()
    location.load_saved()          # 0.105.0: own process – before, it learned with the default longitude
    logging.basicConfig(level=logging.INFO, format="%(asctime)s - %(levelname)s - %(message)s",
                        stream=sys.stdout, force=True)
    if args.controller_c:
        from . import ctune, sunestimate
        store = load_store()
        ctune.nightly(standstill.without(sunestimate.apply(store) if solar.estimated() else store))
        return 0
    summary = run(do_ingest=not args.no_ingest, do_fit=not args.no_fit)
    fit = summary.get("fit") or {}
    LOGGER.info("Two-node nightly run: store %s rows (%s .. %s), fit %s %s",
                summary.get("store_rows"), summary.get("store_from"), summary.get("store_to"),
                fit.get("status"), "; ".join(fit.get("reasons", [])))
    return 0


# ---------------------------------------------------------------------------
# Scheduler (called every cycle from the control loop; never blocks)
# ---------------------------------------------------------------------------
_PROC: Optional[subprocess.Popen] = None
_CTUNE_TRIED: Any = None                        # 0.126.0: the options controller C was tuned for at once, one try each
MAX_RUN_H = 20.0                                # 0.133.2: a run that takes longer hangs; before the next night's
_SPAWNED = 0.0                                  # time.monotonic() of the last start


def _spawn(*args: str) -> subprocess.Popen:
    """``floortwin.fit`` as a low-priority process of its own, so the control loop never waits."""
    global _SPAWNED
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    _trim_log(_path("fit_run.log"))
    _SPAWNED = time.monotonic()
    # The child keeps its own copy of the file descriptor; the parent closes its copy right away.
    with open(_path("fit_run.log"), "a", encoding="utf-8") as log:
        return subprocess.Popen([sys.executable, "-m", "floortwin.fit", *args], cwd=root, stdout=log,
                                stderr=subprocess.STDOUT,
                                preexec_fn=(lambda: os.nice(10)) if hasattr(os, "nice") else None)


def _trim_log(path: str, limit: int = 2_000_000, keep: int = 500_000) -> None:
    """0.133.1: the nightly run's output grew without an end; keep its newest part."""
    try:
        if os.path.getsize(path) <= limit:
            return
        with open(path, "rb") as fh:
            fh.seek(-keep, os.SEEK_END)
            tail = fh.read()
        with open(path, "wb") as fh:
            fh.write(tail[tail.find(b"\n") + 1:])
    except OSError:
        LOGGER.debug("fit_run.log not trimmed", exc_info=True)


def _tune_controller_c() -> Optional[str]:
    """Tune controller C as soon as it is switched on, when the data are there."""
    global _PROC, _CTUNE_TRIED
    from . import ctune
    if not ctune.wanted() or _CTUNE_TRIED == (ctune.options(), bool(config.CASCADE_COP)):
        return None
    _CTUNE_TRIED = (ctune.options(), bool(config.CASCADE_COP))
    try:
        _PROC = _spawn("--controller-c")
    except Exception as exc:
        LOGGER.warning("Tuning of controller C could not start: %s", exc)
        return None
    LOGGER.info("Controller C switched on: tuning with the stored days started")
    return "controller_c"


def _due(now_local: datetime, last: Optional[Dict[str, Any]]) -> bool:
    hh, mm = config.time_of_day(config.TWO_NODE_FIT_TIME, (3, 15))
    if (now_local.hour, now_local.minute) < (hh, mm):
        return False
    return not last or last.get("date") != now_local.date().isoformat()


def running() -> bool:
    """The nightly run is at work (only known to the process that started it).

    0.133.2: a run that hangs is ended after ``MAX_RUN_H``.  Before, no night learned any more and no import could be
    applied until the add-on was restarted."""
    if _PROC is None or _PROC.poll() is not None:
        return False
    if time.monotonic() - _SPAWNED < MAX_RUN_H * 3600.0:
        return True
    LOGGER.warning("The nightly run has taken more than %.0f h – ended, the next one can start", MAX_RUN_H)
    _PROC.kill()
    try:
        _PROC.wait(5.0)
    except subprocess.TimeoutExpired:            # waits for the disk: cannot be ended
        return True
    return False


def needs_s0_migration() -> bool:
    """True while the auto set was not produced by a FloorTwin fit with s0 consistency.

    Sets imported from the legacy add-on (or written before 0.4.1) carry a
    least-squares s0 that does not fit the observer; FloorTwin then fits once
    right away instead of waiting for the next night.
    """
    data = _read_json(_path(PARAMS_FILE))
    return bool(data and "params" in data and "observer_dist_val_kw" not in data)


def maybe_start(now_local: Optional[datetime] = None) -> Optional[str]:
    """Start the nightly run in a low-priority subprocess when it is due.

    Returns a short status string (for logging) or None when nothing happened.
    """
    global _PROC
    if not config.TWO_NODE_FIT_ENABLED:
        return None
    if running():
        return None
    if _PROC is not None:
        LOGGER.info("Two-node nightly fit finished (rc=%s)", _PROC.poll())
        _PROC = None
    from . import import_job
    if import_job.running():                    # 0.108.0: both write the profiles and the store's request
        return None
    now_local = now_local or datetime.now().astimezone()
    last = _read_json(_path(LAST_RUN_FILE))
    forced = os.path.exists(flag_file())
    today = now_local.date().isoformat()
    migrate = needs_s0_migration() and not (last and last.get("migration_date") == today)
    if not forced and not migrate and not _due(now_local, last):
        return _tune_controller_c()
    if forced:
        try:
            os.remove(flag_file())
        except OSError:
            return None
    run_info = {"date": today, "started_at": now_local.isoformat(), "forced": forced}
    if migrate:
        run_info["migration_date"] = today        # at most one migration run per day
    _write_json(_path(LAST_RUN_FILE), run_info)
    try:
        _PROC = _spawn()
    except Exception as exc:
        LOGGER.warning("Two-node nightly fit could not start: %s", exc)
        return None
    LOGGER.info("🧱 Two-node nightly fit started (%s)",
                "manual" if forced else ("s0 migration of the imported parameter set" if migrate else "scheduled"))
    return "started"


def status() -> Optional[Dict[str, Any]]:
    return _read_json(_path(STATUS_FILE))


if __name__ == "__main__":
    sys.exit(main())
