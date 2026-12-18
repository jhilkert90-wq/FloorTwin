"""Room models and the weighted room mean (0.84.0, stage 1).

The house model, its fit and the observer stay on the reference sensor (``indoor_temp_entity``).
For every room of the balancing setup with a sensor, a first-order model describes its deviation
from the reference, d = T_room − T_ref::

    d(t+1) − d(t) = a·d + b_fire·fire + b_pv·PV + b_heat·heat + b_out·(T_out − T_ref) + k

(per 10-min step; τ = −1/(6·a) hours).  The owner's rooms (Oct–Nov): WZ +0.46 K with a fire,
the north baths −0.3 K on sunny afternoons, τ 4–16 h.

Control (``room_control_mode``): the weighted mean of the room errors
E_w = Σ w·(T_i − target − off_i) / Σ w is held at 0 by shifting the reference target:
target_ref(t) = target − Σ w·(d̂_i(t) − off_i) / Σ w, limited to ±``room_control_max_shift_k``.
"""

from __future__ import annotations

import json
import logging
import math
import os
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Sequence

import numpy as np
import pandas as pd

from . import config

LOGGER = logging.getLogger(__name__)

GRID_FILE = "rooms_grid.csv.gz"
MODEL_FILE = "rooms_model.json"
KEEP_DAYS = 60
STEPS_PER_H = 6
FEATURES = ("fire", "pv", "heat", "dout")
TAU_MIN_H, TAU_MAX_H = 2.0, 48.0
VAL_DAYS = 7
HORIZON_STEPS = 18             # 3 h: validation horizon
MIN_TRAIN_ROWS = 6 * 24 * 5    # five days of clean rows
SPIKE_K = 0.15                 # |value − 70-min median| above this: shower / airing jump, dropped
HUBER_K = 0.02                 # K per step: Huber threshold of the residual
LIVE_GAIN = 0.3                # live state: share of the innovation taken per cycle
LIVE_CLIP_K = 0.2              # ... and the innovation is clipped (a shower does not move it)
LIVE_SNAP_K = 0.5              # 0.85.2: |measured − prediction| above this ...
LIVE_SNAP_CYCLES = 6           # ... this many cycles in a row (≈ 30 min): state set to the measurement
MODEL_VERSION = 2              # 0.85.1: heat in kW (0.84.0 divided the store's kW by 1000 again)
PATH_CLIP_K = 3.0              # forecast deviation never beyond this (last guard)


def data_dir() -> str:
    return str(config.DATA_DIR)


def _path(name: str) -> str:
    return os.path.join(data_dir(), name)


# ---------------------------------------------------------------------------
# Rooms and weights from the balancing setup
# ---------------------------------------------------------------------------
def setup_rooms() -> List[Any]:
    """Rooms of the balancing setup that have a sensor (``balance.Room``)."""
    try:
        from . import balance_job
        setup = balance_job.setup_of(balance_job.load())
    except Exception:
        LOGGER.debug("Room setup unavailable", exc_info=True)
        return []
    return [r for r in (setup.rooms if setup else []) if getattr(r, "entity", "")]


WEIGHTS_FILE = "rooms_weights.json"
MAX_WEIGHT = 5.0


def default_weight(room: Any) -> float:
    """1 for a room with a sensor and role regulate / passive, else 0 (SZ, Ankleide …)."""
    return 1.0 if getattr(room, "entity", "") and getattr(room, "role", "") in ("regulate", "passive") else 0.0


def load_weights() -> Dict[str, float]:
    """Weights set on the dashboard (Diagnose → Räume); rooms not listed use ``default_weight``."""
    try:
        with open(_path(WEIGHTS_FILE), encoding="utf-8") as fh:
            raw = json.load(fh)
        return {str(k): float(v) for k, v in (raw or {}).items()}
    except (OSError, ValueError, TypeError, AttributeError):
        return {}


def save_weights(w: Dict[str, float]) -> Dict[str, float]:
    clean_w = {str(k): round(float(min(MAX_WEIGHT, max(0.0, float(v)))), 2) for k, v in w.items()
               if v is not None and math.isfinite(float(v))}
    os.makedirs(data_dir(), exist_ok=True)
    tmp = _path(WEIGHTS_FILE + ".tmp")
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(clean_w, fh, indent=1, sort_keys=True)
    os.replace(tmp, _path(WEIGHTS_FILE))
    return clean_w


def weights(rooms: Sequence[Any], stored: Optional[Dict[str, float]] = None) -> Dict[str, float]:
    """Control weight of every room (stored value, else the default)."""
    stored = load_weights() if stored is None else stored
    return {r.name: float(stored.get(r.name, default_weight(r))) for r in rooms}


OFFSETS_FILE = "rooms_offsets.json"
MAX_OFFSET_K = 2.0


def load_offsets() -> Dict[str, float]:
    """0.84.1: each room's own offset to the global target (room control only)."""
    try:
        with open(_path(OFFSETS_FILE), encoding="utf-8") as fh:
            raw = json.load(fh)
        return {str(k): float(v) for k, v in (raw or {}).items()}
    except (OSError, ValueError, TypeError, AttributeError):
        return {}


def save_offsets(o: Dict[str, float]) -> Dict[str, float]:
    clean_o = {str(k): round(round(float(min(MAX_OFFSET_K, max(-MAX_OFFSET_K, float(v)))) / 0.05) * 0.05, 2)
               for k, v in o.items() if v is not None and math.isfinite(float(v))}
    os.makedirs(data_dir(), exist_ok=True)
    tmp = _path(OFFSETS_FILE + ".tmp")
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(clean_o, fh, indent=1, sort_keys=True)
    os.replace(tmp, _path(OFFSETS_FILE))
    return clean_o


def default_offset(room: Any) -> float:
    """Start value: the circuit setup's target offset (clipped to ±2 K)."""
    return float(min(MAX_OFFSET_K, max(-MAX_OFFSET_K, float(getattr(room, "target_offset_k", 0.0) or 0.0))))


def offsets(rooms: Sequence[Any], stored: Optional[Dict[str, float]] = None) -> Dict[str, float]:
    """Offset of every room to the global target (stored value, else the setup's)."""
    stored = load_offsets() if stored is None else stored
    return {r.name: float(stored.get(r.name, default_offset(r))) for r in rooms}


# ---------------------------------------------------------------------------
# Grid: 10-min room temperatures from HA history
# ---------------------------------------------------------------------------
def load_grid() -> pd.DataFrame:
    path = _path(GRID_FILE)
    if not os.path.exists(path):
        return pd.DataFrame(index=pd.DatetimeIndex([], tz="UTC", name="ts"))
    df = pd.read_csv(path, index_col="ts")
    df.index = pd.to_datetime(df.index, utc=True, format="ISO8601")
    return df.sort_index()


def save_grid(df: pd.DataFrame, now: Optional[datetime] = None) -> None:
    os.makedirs(data_dir(), exist_ok=True)
    now = now or datetime.now(timezone.utc)
    df = df[df.index >= pd.Timestamp(now) - pd.Timedelta(days=KEEP_DAYS)].sort_index()
    df.index.name = "ts"
    tmp = _path(GRID_FILE + ".tmp")
    df.to_csv(tmp, compression="gzip")
    os.replace(tmp, _path(GRID_FILE))


def ingest(ha_client: Any, grid: pd.DataFrame, rooms: Sequence[Any],
           now: Optional[datetime] = None) -> tuple:
    """Add the room sensors' history since the last row (at most ``KEEP_DAYS``) to ``grid``."""
    from . import data as tdd
    from .fit import parse_history
    now = now or datetime.now(timezone.utc)
    ents = {r.name: r.entity for r in rooms}
    if not ents:
        return grid, {"status": "skipped", "reason": "no room sensors"}
    end = pd.Timestamp(now) - pd.Timedelta(minutes=10)
    start = end - pd.Timedelta(days=KEEP_DAYS)
    known = [c for c in ents if c in grid.columns]
    if len(grid) and len(known) == len(ents):
        start = max(start, grid.index.max() - pd.Timedelta(hours=1))
    start = pd.Timestamp(start).floor(tdd.GRID)
    t, rows = start, 0
    while t < end:
        t_end = min(end, t + pd.Timedelta(days=1))
        raw = ha_client.get_history_bulk(list(ents.values()), (t - pd.Timedelta(minutes=10)).to_pydatetime(),
                                         t_end.to_pydatetime(), timeout=300)
        if raw is None:
            return grid, {"status": "error", "reason": f"history request failed at {t.isoformat()}", "rows": rows}
        events = parse_history(raw, ents)
        idx = tdd.grid_index(t, t_end)
        if len(idx):
            lo, hi = idx[0] - pd.Timedelta(tdd.GRID), idx[-1]
            part = pd.DataFrame(index=idx)
            for name, ev in events.items():
                part[name], _ = tdd.minutes_to_grid(tdd.events_to_minutes(ev, lo, hi), idx)
            grid = part.combine_first(grid) if len(grid) else part
            rows += len(part)
        t = t_end
    grid = grid[~grid.index.duplicated(keep="first")].sort_index()
    return grid, {"status": "ok", "from": start.isoformat(), "to": end.isoformat(), "rows": rows}


# ---------------------------------------------------------------------------
# Cleaning and features
# ---------------------------------------------------------------------------
def clean(series: pd.Series) -> pd.Series:
    """Drop shower and airing jumps: values far from the 70-min centred median."""
    med = series.rolling(7, center=True, min_periods=3).median()
    return series.where((series - med).abs() <= SPIKE_K)


def features(house: pd.DataFrame) -> pd.DataFrame:
    """Inputs per 10-min row from the house store (fit grid: P already in kW, PV in W → kW)."""
    fire = house["fireplace"].fillna(0.0) if "fireplace" in house else pd.Series(0.0, index=house.index)
    return pd.DataFrame({
        "fire": fire.clip(0.0, 1.0),
        "pv": house["PV"].fillna(0.0).clip(lower=0.0) / 1000.0 if "PV" in house else 0.0,
        "heat": house["P"].fillna(0.0).clip(lower=0.0) if "P" in house else 0.0,
        "dout": house["AT"] - house["RT"],
    }, index=house.index)


def _huber_lstsq(A: np.ndarray, y: np.ndarray, iters: int = 6) -> np.ndarray:
    w = np.ones(len(y))
    coef = np.zeros(A.shape[1])
    for _ in range(iters):
        sw = np.sqrt(w)
        coef = np.linalg.lstsq(A * sw[:, None], y * sw, rcond=None)[0]
        r = np.abs(y - A @ coef)
        w = np.where(r <= HUBER_K, 1.0, HUBER_K / np.maximum(r, 1e-12))
    return coef


def simulate(coef: Dict[str, float], d0: float, X: np.ndarray) -> np.ndarray:
    """Deviation per step for inputs ``X`` (rows: fire, pv, heat, dout); [d after step 1, ...].

    0.85.1: inputs are clipped to the range the model was learned on (``x_lo`` / ``x_hi``) and the
    path to ±``PATH_CLIP_K`` – an input in other units can no longer run away."""
    X = np.asarray(X, float)
    if coef.get("x_lo") is not None and coef.get("x_hi") is not None and len(X):
        X = np.clip(X, np.asarray(coef["x_lo"], float), np.asarray(coef["x_hi"], float))
    a = float(coef.get("a", 0.0))
    b = np.array([float(coef.get(k, 0.0)) for k in FEATURES])
    k = float(coef.get("k", 0.0))
    out = np.empty(len(X))
    d = float(d0)
    for i, x in enumerate(X):
        d = float(np.clip(d + a * d + float(np.dot(b, x)) + k, -PATH_CLIP_K, PATH_CLIP_K))
        out[i] = d
    return out


def _fit_coef(rows: pd.DataFrame) -> Dict[str, Any]:
    """Huber fit of d(t+1) − d(t) = a·d + b·x + k on ``rows``; τ kept within 2–48 h."""
    y = (rows["dn"] - rows["d"]).to_numpy()
    A = np.c_[rows["d"].to_numpy(), rows[list(FEATURES)].to_numpy(), np.ones(len(rows))]
    coef = _huber_lstsq(A, y)
    a_lo, a_hi = -1.0 / (STEPS_PER_H * TAU_MIN_H), -1.0 / (STEPS_PER_H * TAU_MAX_H)
    if not a_lo <= coef[0] <= a_hi:                      # τ outside 2–48 h: fix a, refit the rest
        a = float(np.clip(coef[0], a_lo, a_hi))
        rest = _huber_lstsq(A[:, 1:], y - a * A[:, 0])
        coef = np.r_[a, rest]
    return {"a": float(coef[0]), **{k: float(v) for k, v in zip(FEATURES, coef[1:5])}, "k": float(coef[5]),
            "x_lo": [float(v) for v in rows[list(FEATURES)].quantile(0.01)],
            "x_hi": [float(v) for v in rows[list(FEATURES)].quantile(0.99)]}


def fit_room(d: pd.Series, X: pd.DataFrame, usable: pd.Series) -> Dict[str, Any]:
    """Fit one room's deviation model; validate it on the last ``VAL_DAYS`` against a constant."""
    df = pd.concat({"d": d, "dn": d.shift(-1), "use": usable & usable.shift(-1, fill_value=False)}, axis=1)
    df = df.join(X)
    df = df[df["use"].astype(bool)].dropna()
    if len(df) < MIN_TRAIN_ROWS:
        return {"status": "too_little_data", "rows": int(len(df)), "accepted": False}
    split = df.index.max() - pd.Timedelta(days=VAL_DAYS)
    train = df[df.index <= split]
    if len(train) < MIN_TRAIN_ROWS // 2:
        train = df
    c = _fit_coef(train)
    # validation: 3-h simulation from every 30-min start in the last VAL_DAYS against "stays as now"
    full = pd.concat({"d": d, "use": usable}, axis=1).join(X)
    val = full[full.index > split]
    dv, ok, Xv = val["d"].to_numpy(), val["use"].to_numpy(dtype=bool), val[list(FEATURES)].fillna(0.0).to_numpy()
    em, ec = [], []
    for i in range(0, len(val) - HORIZON_STEPS, 3):
        j = i + HORIZON_STEPS
        if not (ok[i] and ok[j]) or math.isnan(dv[i]) or math.isnan(dv[j]):
            continue
        em.append(abs(simulate(c, dv[i], Xv[i:j])[-1] - dv[j]))
        ec.append(abs(dv[i] - dv[j]))
    mae_m = float(np.mean(em)) if em else None
    mae_c = float(np.mean(ec)) if ec else None
    accepted = mae_m is not None and mae_c is not None and len(em) >= 50 and mae_m <= mae_c
    refit = False
    if accepted and len(df) > len(train):               # 0.85.2: keep the newest days in the model
        c, refit = _fit_coef(df), True
    return {"status": "ok", "coef": c, "refit_all": refit, "tau_h": round(-1.0 / (STEPS_PER_H * c["a"]), 1),
            "fire_k_per_h": round(c["fire"] * STEPS_PER_H, 3), "pv_k_per_h_kw": round(c["pv"] * STEPS_PER_H, 4),
            "heat_k_per_h_kw": round(c["heat"] * STEPS_PER_H, 4), "out_k_per_h_k": round(c["dout"] * STEPS_PER_H, 4),
            "mae3h_model": None if mae_m is None else round(mae_m, 3),
            "mae3h_const": None if mae_c is None else round(mae_c, 3),
            "val_starts": len(em), "rows": int(len(train)), "accepted": bool(accepted),
            "mean_d": round(float(df["d"].iloc[-6 * 24 * 3:].mean()), 3)}


def fit_all(house: pd.DataFrame, grid: pd.DataFrame, rooms: Sequence[Any],
            now: Optional[datetime] = None) -> Dict[str, Any]:
    """Fit every room with data in ``grid`` against the house store's reference room."""
    now = now or datetime.now(timezone.utc)
    if not len(house) or not len(grid):
        return {"status": "skipped", "reason": "no data", "rooms": {}}
    X = features(house)
    usable = house["ok"].astype(bool) & (house["dhw"].fillna(0.0) < 0.5 if "dhw" in house else True)
    out: Dict[str, Any] = {}
    for r in rooms:
        if r.name not in grid.columns:
            out[r.name] = {"status": "no_history", "accepted": False}
            continue
        t_room = clean(grid[r.name].reindex(house.index))
        d = t_room - house["RT"]
        out[r.name] = fit_room(d, X, usable & d.notna())
    return {"status": "ok", "version": MODEL_VERSION, "fitted_at": pd.Timestamp(now).isoformat(), "rooms": out}


def save_model(model: Dict[str, Any]) -> None:
    os.makedirs(data_dir(), exist_ok=True)
    tmp = _path(MODEL_FILE + ".tmp")
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(model, fh, indent=1, default=float)
    os.replace(tmp, _path(MODEL_FILE))


def load_model() -> Dict[str, Any]:
    """The stored room models; one of another version (0.84.0: heat units) counts as not learned."""
    try:
        with open(_path(MODEL_FILE), encoding="utf-8") as fh:
            m = json.load(fh)
    except (OSError, ValueError):
        return {}
    if not isinstance(m, dict) or m.get("version") != MODEL_VERSION:
        return {}
    return m


def mode() -> str:
    m = str(getattr(config, "ROOM_CONTROL_MODE", "shadow") or "shadow").lower()
    return m if m in ("off", "shadow", "active") else "shadow"


def nightly(ha_client: Any, house: pd.DataFrame, now: Optional[datetime] = None) -> Dict[str, Any]:
    """Nightly job: room history → grid → models (called after the house fit's ingest)."""
    if mode() == "off":
        return {"status": "skipped", "reason": "room_control_mode off"}
    rooms = setup_rooms()
    if not rooms:
        return {"status": "skipped", "reason": "no rooms with sensors in the balancing setup"}
    grid, info = ingest(ha_client, load_grid(), rooms, now)
    save_grid(grid, now)
    model = fit_all(house, grid, rooms, now)
    model["ingest"] = info
    save_model(model)
    acc = [n for n, m in model.get("rooms", {}).items() if m.get("accepted")]
    LOGGER.info("Room models: %d rooms, %d accepted (%s)", len(model.get("rooms", {})), len(acc), ", ".join(acc))
    return {"status": model.get("status"), "rooms": len(model.get("rooms", {})), "accepted": acc, "ingest": info}


# ---------------------------------------------------------------------------
# Live: deviation state, forecast, target shift
# ---------------------------------------------------------------------------
def live_update(st: Dict[str, Any], name: str, measured: Optional[float], coef: Optional[Dict[str, float]],
                x_now: Sequence[float], epoch: Optional[str] = None) -> Optional[float]:
    """Filtered deviation of one room (``st`` keeps it); a shower or an open window moves it little.

    ``st[name]`` is ``{"d", "epoch", "miss"}`` (a bare float from 0.84/0.85.1 is read as ``d``).
    A new model (``epoch`` = its ``fitted_at``) restarts the state at the measurement, and so does a
    measurement that stays more than ``LIVE_SNAP_K`` away for ``LIVE_SNAP_CYCLES`` cycles in a row.
    """
    raw = st.get(name)
    if isinstance(raw, dict):
        prev, ep, miss = raw.get("d"), raw.get("epoch"), int(raw.get("miss") or 0)
    else:
        prev, ep, miss = raw, None, 0
    prev = None if prev is None or not math.isfinite(float(prev)) else float(prev)
    if measured is None or not math.isfinite(float(measured)):
        return prev
    meas = float(measured)
    if prev is None or (epoch is not None and ep != epoch):
        st[name] = {"d": meas, "epoch": epoch, "miss": 0}
        return meas
    pred = float(simulate(coef, prev, np.array([x_now]))[-1]) if coef else prev
    miss = miss + 1 if abs(meas - pred) > LIVE_SNAP_K else 0
    if miss >= LIVE_SNAP_CYCLES:
        d, miss = meas, 0
    else:
        d = pred + LIVE_GAIN * float(np.clip(meas - pred, -LIVE_CLIP_K, LIVE_CLIP_K))
    st[name] = {"d": d, "epoch": epoch if epoch is not None else ep, "miss": miss}
    return d


def horizon_inputs(n: int, *, fire: np.ndarray, pv_kw: np.ndarray, heat_kw: np.ndarray,
                   ta: np.ndarray, room_ref: float) -> np.ndarray:
    """Inputs per step over the horizon (rows: fire, pv, heat, dout)."""
    def fit(a, fill=0.0):
        a = np.asarray(a, float)[:n]
        return np.r_[a, np.full(n - len(a), a[-1] if len(a) else fill)]
    return np.c_[fit(fire), fit(pv_kw), fit(heat_kw), fit(ta) - float(room_ref)]


def target_shift(rooms: Sequence[Any], model: Dict[str, Any], dev_now: Dict[str, float],
                 X: np.ndarray, max_shift: float, w: Optional[Dict[str, float]] = None,
                 off: Optional[Dict[str, float]] = None) -> Dict[str, Any]:
    """Shift of the reference target per step and the forecast per room.

    shift(t) = −Σ w·(d̂_i(t) − off_i) / Σ w, limited to ±``max_shift``.  Rooms without a live
    deviation are left out; a room whose model was not accepted keeps its deviation constant."""
    n = len(X)
    mrooms = (model or {}).get("rooms", {})
    num = np.zeros(n)
    wsum = 0.0
    per: Dict[str, Any] = {}
    for r in rooms:
        d0 = dev_now.get(r.name)
        if d0 is None:
            continue
        m = mrooms.get(r.name) or {}
        path = simulate(m["coef"], d0, X) if m.get("accepted") and m.get("coef") else np.full(n, float(d0))
        wi = float((w or {}).get(r.name, 0.0))
        o = float(off[r.name]) if off is not None and r.name in off else default_offset(r)
        per[r.name] = {"d": round(float(d0), 3), "d_1h": round(float(path[min(n, 6) - 1]), 3) if n else None,
                       "d_3h": round(float(path[min(n, 18) - 1]), 3) if n else None, "weight": wi,
                       "offset_k": o, "model": bool(m.get("accepted"))}
        if wi > 0:
            num += wi * (path - o)
            wsum += wi
    if wsum <= 0:
        return {"shift": np.zeros(n), "rooms": per, "weight_sum": 0.0, "limited": False, "raw0": 0.0}
    raw = -num / wsum
    shift = np.clip(raw, -abs(max_shift), abs(max_shift))
    return {"shift": shift, "rooms": per, "weight_sum": wsum, "limited": bool(np.any(shift != raw)),
            "raw0": float(raw[0]) if n else 0.0}
