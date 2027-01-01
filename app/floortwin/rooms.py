"""Room models and the weighted room mean (0.84.0, stage 1).

The house model, its fit and the observer stay on the reference sensor (``indoor_temp_entity``).
For every room of the balancing setup with a sensor, a first-order model describes its deviation
from the reference, d = T_room − T_ref::

    d(t+1) − d(t) = a·d + b_fire·fire + b_pv·PV + b_heat·heat + b_out·(T_out − T_ref) + k

0.86.0: a room may learn PV separately before and after local noon (b_pv_am, b_pv), when that
predicts it clearly better; recent days weigh more (half-life 14 days).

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

from . import config, location, solar, standstill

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
LIVE_SNAP_CYCLES = 6           # ... this many cycles in a row (≈ 1 h): state set to the measurement
LIVE_STEADY_N = 6              # 0.87.5: ... but only when the last this many measurements ...
LIVE_SNAP_STEADY_K = 0.05      # ... vary less than this (std): a level change, not a shower or airing
MODEL_VERSION = 2              # 0.85.1: heat in kW (0.84.0 divided the store's kW by 1000 again)
PATH_CLIP_K = 3.0              # forecast deviation never moves more than this from its start (last guard)
RECENT_HALFLIFE_D = 14.0       # 0.86.0: fit weight halves every 14 days back
SPLIT_MARGIN = 0.98            # PV split morning/afternoon only if its 3-h error is ≥ 2 % lower
ACCEPT_MARGIN = 0.98           # a model only counts if its 3-h error is ≥ 2 % below "stays as now"
FIRE_MAX = 2.0                 # 0.107.0: the fire's share as in the control (fireplace.SHARE_MAX), not on/off
BALANCE_DAYS = 21              # 0.87.0: days of corrected daily room temperatures kept for the balancing
BALANCE_MIN_ROWS = 72          # ... a day counts with at least 12 h of usable rows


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


SENSORS_FILE = "rooms_sensors.json"          # 0.108.2: which sensor each room's history comes from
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


def forget_changed(grid: pd.DataFrame, rooms: Sequence[Any]) -> pd.DataFrame:
    """0.108.2: the grid without rooms whose sensor is another one now; :func:`ingest` then reads the
    new sensor's own history (before, both were mixed for up to ``KEEP_DAYS`` days)."""
    try:
        with open(_path(SENSORS_FILE), encoding="utf-8") as fh:
            old = json.load(fh)
        old = old if isinstance(old, dict) else {}
    except (OSError, ValueError):
        old = {}
    now = {r.name: str(r.entity) for r in rooms}
    moved = [n for n, e in now.items() if n in grid.columns and old.get(n) not in (None, e)]
    if moved:
        LOGGER.info("Room models: other sensor for %s – its history is read afresh", ", ".join(moved))
        grid = grid.drop(columns=moved)
    if now != old:
        os.makedirs(data_dir(), exist_ok=True)
        with open(_path(SENSORS_FILE + ".tmp"), "w", encoding="utf-8") as fh:
            json.dump(now, fh, indent=1, sort_keys=True)
        os.replace(_path(SENSORS_FILE + ".tmp"), _path(SENSORS_FILE))
    return grid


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


def sun_share(times: Any, model: Dict[str, Any]) -> Any:
    """0.105.0: factor on the PV for the season; 1 for models learned without the yearly course."""
    ref = solar.reference(*model["sun_window"]) if model.get("sun_window") else 0.0
    return solar.season(times) / ref if ref > 0.0 else 1.0


def features(house: pd.DataFrame, model: Optional[Dict[str, Any]] = None) -> pd.DataFrame:
    """Inputs per 10-min row from the house store (fit grid: P already in kW, PV in W → kW)."""
    share = sun_share(np.array([t.timestamp() for t in house.index]), model) if (model or {}).get("sun_window") else 1.0
    fire = house["fireplace"].fillna(0.0) if "fireplace" in house else pd.Series(0.0, index=house.index)
    return pd.DataFrame({
        "fire": fire.clip(0.0, FIRE_MAX),
        "pv": house["PV"].fillna(0.0).clip(lower=0.0) / 1000.0 * share if "PV" in house else 0.0,
        "heat": house["P"].fillna(0.0).clip(lower=0.0) if "P" in house else 0.0,
        "dout": house["AT"] - house["RT"],
        "am": morning(house.index),
    }, index=house.index)


def morning(index: Any) -> np.ndarray:
    """1.0 for times before local noon (Home Assistant's time zone), else 0.0."""
    idx = pd.DatetimeIndex(index)
    if idx.tz is None:
        idx = idx.tz_localize("UTC")
    return (idx.tz_convert(location.time_zone()).hour < 12).astype(float)


def _huber_lstsq(A: np.ndarray, y: np.ndarray, iters: int = 6,
                 weights: Optional[np.ndarray] = None) -> np.ndarray:
    base = np.ones(len(y)) if weights is None else np.asarray(weights, float)
    w = base
    coef = np.zeros(A.shape[1])
    for _ in range(iters):
        sw = np.sqrt(w)
        coef = np.linalg.lstsq(A * sw[:, None], y * sw, rcond=None)[0]
        r = np.abs(y - A @ coef)
        w = base * np.where(r <= HUBER_K, 1.0, HUBER_K / np.maximum(r, 1e-12))
    return coef


def simulate(coef: Dict[str, float], d0: float, X: np.ndarray) -> np.ndarray:
    """Deviation per step for inputs ``X`` (rows: fire, pv, heat, dout); [d after step 1, ...].

    0.85.1: inputs are clipped to the range the model was learned on (``x_lo`` / ``x_hi``) and the
    path to ±``PATH_CLIP_K`` around the start value (0.86.0; before, the absolute deviation, which
    forced a room permanently 3.7 K below the reference to −3 K). ``X`` may carry a 5th column
    ``am`` (1 before local noon) for a model with a PV split."""
    X = np.asarray(X, float)
    if X.size == 0:
        return np.empty(0)
    X = np.atleast_2d(X)
    nf = len(FEATURES)
    am = X[:, nf] if X.shape[1] > nf else np.zeros(len(X))
    X = X[:, :nf]
    if coef.get("x_lo") is not None and coef.get("x_hi") is not None and len(X):
        X = np.clip(X, np.asarray(coef["x_lo"], float), np.asarray(coef["x_hi"], float))
    a = float(coef.get("a", 0.0))
    b = np.array([float(coef.get(k, 0.0)) for k in FEATURES])
    k = float(coef.get("k", 0.0))
    # 0.86.0: PV before local noon with its own coefficient (``pv`` is then the afternoon one)
    pv_extra = (float(coef["pv_am"]) - b[1]) * am * X[:, 1] if coef.get("pv_am") is not None else np.zeros(len(X))
    out = np.empty(len(X))
    d0 = float(d0)
    d = d0
    for i, x in enumerate(X):
        d = d + a * d + float(np.dot(b, x)) + float(pv_extra[i]) + k
        d = float(np.clip(d, d0 - PATH_CLIP_K, d0 + PATH_CLIP_K))     # 0.86.0: around the start
        out[i] = d
    return out


def _fit_coef(rows: pd.DataFrame, split: bool = False) -> Dict[str, Any]:
    """Huber fit of d(t+1) − d(t) = a·d + b·x + k on ``rows``; τ kept within 2–48 h.

    Rows are weighted 0.5^(age / ``RECENT_HALFLIFE_D``) from the newest one.  With ``split`` PV is
    two regressors: ``pv_am`` (before local noon) and ``pv`` (afternoon)."""
    y = (rows["dn"] - rows["d"]).to_numpy()
    Xf = rows[list(FEATURES)].to_numpy(dtype=float)
    am = rows["am"].to_numpy(dtype=float) if "am" in rows else np.zeros(len(rows))
    if split:
        Xf = np.c_[Xf, Xf[:, 1] * am]
        Xf[:, 1] = Xf[:, 1] * (1.0 - am)
    nb = Xf.shape[1]
    A = np.c_[rows["d"].to_numpy(), Xf, np.ones(len(rows))]
    age_d = (rows.index.max() - rows.index).total_seconds().to_numpy() / 86400.0
    wts = 0.5 ** (age_d / RECENT_HALFLIFE_D)
    coef = _huber_lstsq(A, y, weights=wts)
    a_lo, a_hi = -1.0 / (STEPS_PER_H * TAU_MIN_H), -1.0 / (STEPS_PER_H * TAU_MAX_H)
    if not a_lo <= coef[0] <= a_hi:                      # τ outside 2–48 h: fix a, refit the rest
        a = float(np.clip(coef[0], a_lo, a_hi))
        rest = _huber_lstsq(A[:, 1:], y - a * A[:, 0], weights=wts)
        coef = np.r_[a, rest]
    c = {"a": float(coef[0]), **{k: float(v) for k, v in zip(FEATURES, coef[1:5])}, "k": float(coef[1 + nb]),
         "x_lo": [float(v) for v in rows[list(FEATURES)].quantile(0.01)],
         "x_hi": [float(v) for v in rows[list(FEATURES)].quantile(0.99)]}
    if split:
        c["pv_am"] = float(coef[5])
    return c


def _validate(c: Dict[str, Any], dv: np.ndarray, ok: np.ndarray, Xv: np.ndarray) -> tuple:
    """3-h simulation from every 30-min start against "stays as now": (model errors, constant errors)."""
    em, ec = [], []
    for i in range(0, len(dv) - HORIZON_STEPS, 3):
        j = i + HORIZON_STEPS
        if not (ok[i] and ok[j]) or math.isnan(dv[i]) or math.isnan(dv[j]):
            continue
        em.append(abs(simulate(c, dv[i], Xv[i:j])[-1] - dv[j]))
        ec.append(abs(dv[i] - dv[j]))
    return em, ec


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
    # validation: 3-h simulation from every 30-min start in the last VAL_DAYS against "stays as now"
    full = pd.concat({"d": d, "use": usable}, axis=1).join(X)
    val = full[full.index > split]
    cols = list(FEATURES) + (["am"] if "am" in val else [])
    dv, ok, Xv = val["d"].to_numpy(), val["use"].to_numpy(dtype=bool), val[cols].fillna(0.0).to_numpy()
    c = _fit_coef(train)
    em, ec = _validate(c, dv, ok, Xv)
    mae_m = float(np.mean(em)) if em else None
    mae_split = None
    has_split = "am" in train and (train["pv"] * train["am"]).abs().sum() > 0 \
        and (train["pv"] * (1.0 - train["am"])).abs().sum() > 0
    if has_split and mae_m is not None:                  # 0.86.0: PV before / after local noon
        cs = _fit_coef(train, split=True)
        es, _ = _validate(cs, dv, ok, Xv)
        mae_split = float(np.mean(es)) if es else None
        if mae_split is not None and mae_split <= SPLIT_MARGIN * mae_m:
            c, em, mae_m = cs, es, mae_split
    pv_split = c.get("pv_am") is not None
    mae_c = float(np.mean(ec)) if ec else None
    accepted = mae_m is not None and mae_c is not None and len(em) >= 50 and mae_m <= ACCEPT_MARGIN * mae_c
    refit = False
    if accepted and len(df) > len(train):               # 0.85.2: keep the newest days in the model
        c, refit = _fit_coef(df, split=pv_split), True
    return {"status": "ok", "coef": c, "refit_all": refit, "pv_split": pv_split,
            "pv_am_k_per_h_kw": round(c["pv_am"] * STEPS_PER_H, 4) if pv_split else None,
            "mae3h_split": None if mae_split is None else round(mae_split, 3), "tau_h": round(-1.0 / (STEPS_PER_H * c["a"]), 1),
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
    # 0.105.0: with the yearly course the sun of the season the rooms are learned in counts as 1
    sun = {"sun_window": [house.index[0].isoformat(), house.index[-1].isoformat()]} if solar.enabled() else {}
    X = features(house, sun)
    usable = house["ok"].astype(bool) & (house["dhw"].fillna(0.0) < 0.5 if "dhw" in house else True)
    out: Dict[str, Any] = {}
    for r in rooms:
        if r.name not in grid.columns:
            out[r.name] = {"status": "no_history", "accepted": False}
            continue
        t_room = clean(grid[r.name].reindex(house.index))
        d = t_room - house["RT"]
        out[r.name] = fit_room(d, X, usable & d.notna())
    return {"status": "ok", "version": MODEL_VERSION, "fitted_at": pd.Timestamp(now).isoformat(), "rooms": out, **sun}


def disturbance_response(coef: Dict[str, Any], X: pd.DataFrame) -> np.ndarray:
    """Part of a room's deviation caused by the fireplace and the sun, per row (K).

    The model's own first-order filter driven only by the fire and PV terms (PV split aware):
    e(t+1) = (1 + a)·e(t) + b_fire·fire + b_pv(am)·PV."""
    fire = X["fire"].fillna(0.0).to_numpy(float)
    pv = X["pv"].fillna(0.0).to_numpy(float)
    am = X["am"].fillna(0.0).to_numpy(float) if "am" in X else np.zeros(len(X))
    b_pv = float(coef.get("pv", 0.0))
    b_am = float(coef["pv_am"]) if coef.get("pv_am") is not None else b_pv
    u = float(coef.get("fire", 0.0)) * fire + (b_am * am + b_pv * (1.0 - am)) * pv
    keep = 1.0 + float(coef.get("a", 0.0))
    e = np.zeros(len(u))
    for i in range(1, len(u)):
        e[i] = keep * e[i - 1] + u[i - 1]
    return e


def _noise(s: pd.Series) -> Optional[float]:
    """Day-to-day noise of a daily series: std of the first difference / √2 (robust to a drift)."""
    s = s.dropna()
    return round(float(s.diff().std() / math.sqrt(2.0)), 4) if len(s) >= 4 else None


def balance_input(house: pd.DataFrame, grid: pd.DataFrame, model: Dict[str, Any], rooms_: Sequence[Any],
                  now: Optional[datetime] = None) -> Dict[str, Any]:
    """0.87.0: daily room temperatures for the circuit balancing (last ``BALANCE_DAYS`` days).

    Per room and local day: ``day`` = mean of the usable rows, ``corr`` = the same with the
    fireplace and sun response of the room model removed (accepted models only), ``night`` =
    02–06 h without a fire in the 3 h before (what the balancing uses today).  ``source`` is
    ``corrected`` where the corrected days are less noisy than the raw ones, else ``day``."""
    now = now or datetime.now(timezone.utc)
    if not len(house) or not len(grid):
        return {"rooms": {}}
    start = pd.Timestamp(now) - pd.Timedelta(days=BALANCE_DAYS + 2)
    h = house[house.index >= start]
    if not len(h):
        return {"rooms": {}}
    X = features(h, model)
    usable = h["ok"].astype(bool) & (h["dhw"].fillna(0.0) < 0.5 if "dhw" in h else True)
    loc = h.index.tz_convert(location.time_zone())
    day = pd.Index([str(d) for d in loc.date])
    night = pd.Series((loc.hour >= 2) & (loc.hour < 6), index=h.index) \
        & ~(X["fire"].rolling(18, min_periods=1).max() > 0)
    today = str(pd.Timestamp(now).tz_convert(location.time_zone()).date())
    mrooms = model.get("rooms") or {}
    out: Dict[str, Any] = {}
    for r in rooms_:
        if r.name not in grid.columns:
            continue
        t_room = clean(grid[r.name].reindex(h.index))
        ok = usable & t_room.notna()
        if not ok.any():
            continue
        m = mrooms.get(r.name) or {}
        corr = t_room - disturbance_response(m["coef"], X) if m.get("accepted") and m.get("coef") else None
        cnt = t_room[ok].groupby(day[ok.to_numpy()]).size()
        full = cnt[cnt >= BALANCE_MIN_ROWS].index
        full = [d for d in full if d != today]
        s_day = t_room[ok].groupby(day[ok.to_numpy()]).mean().reindex(full)
        s_corr = corr[ok].groupby(day[ok.to_numpy()]).mean().reindex(full) if corr is not None else None
        nm = (ok & night).to_numpy()
        s_night = t_room[nm].groupby(day[nm]).mean().reindex(full) if nm.any() else pd.Series(dtype=float)
        n_day, n_corr, n_night = _noise(s_day), (_noise(s_corr) if s_corr is not None else None), _noise(s_night)
        src = "corrected" if n_corr is not None and n_day is not None and n_corr <= n_day else "day"
        out[r.name] = {
            "days": {d: {"day": round(float(s_day[d]), 3),
                         "corr": None if s_corr is None else round(float(s_corr[d]), 3),
                         "night": None if d not in s_night.index or pd.isna(s_night[d]) else round(float(s_night[d]), 3)}
                     for d in full},
            "noise_day": n_day, "noise_corr": n_corr, "noise_night": n_night, "source": src}
    return {"rooms": out, "days": BALANCE_DAYS}


def balance_temps(since: Optional[Any] = None, stored: Optional[Dict[str, Any]] = None) -> Dict[str, Dict[str, Any]]:
    """Mean daily temperature per room for the balancing from the stored ``balance_input``: the
    room's chosen source over the whole days after ``since`` (a revision's settle time)."""
    model = stored if stored is not None else load_model()
    bi = ((model or {}).get("balance_input") or {}).get("rooms") or {}
    first = None
    if since is not None:
        ts = pd.Timestamp(since)
        ts = ts.tz_localize("UTC") if ts.tzinfo is None else ts
        first = str((ts.tz_convert(location.time_zone()) + pd.Timedelta(days=1)).date())
    out: Dict[str, Dict[str, Any]] = {}
    for name, info in bi.items():
        key = "corr" if info.get("source") == "corrected" else "day"
        vals = [v[key] for d, v in sorted((info.get("days") or {}).items())
                if (first is None or d >= first) and v.get(key) is not None]
        if vals:
            out[name] = {"temp": float(np.mean(vals)), "days": len(vals), "source": info.get("source")}
    return out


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
    kept = forget_changed(load_grid(), rooms)
    grid, info = ingest(ha_client, kept, rooms, now)
    save_grid(grid, now)
    grid = standstill.without_rooms(grid, {r.name: str(r.entity) for r in rooms})      # 0.134.0
    model = fit_all(house, grid, rooms, now)
    model["ingest"] = info
    try:                                              # 0.87.0: input for the circuit balancing
        model["balance_input"] = balance_input(house, grid, model, rooms, now)
    except Exception as exc:  # noqa: BLE001 – the room models stay usable without it
        LOGGER.warning("Room balance input failed: %s", exc)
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

    ``st[name]`` is ``{"d", "epoch", "miss", "hist"}`` (a bare float from 0.84/0.85.1 is read as
    ``d``). A new model (``epoch`` = its ``fitted_at``) restarts the state at the measurement, and so
    does a measurement that stays more than ``LIVE_SNAP_K`` away for ``LIVE_SNAP_CYCLES`` cycles in a
    row – since 0.87.5 only when the last ``LIVE_STEADY_N`` measurements are steady (std below
    ``LIVE_SNAP_STEADY_K``): a shower or airing moves and swings, a real level change holds still
    (owner data: 47 snaps in 60 days before, 8 after, same accuracy).
    """
    raw = st.get(name)
    if isinstance(raw, dict):
        prev, ep, miss = raw.get("d"), raw.get("epoch"), int(raw.get("miss") or 0)
        hist = [float(v) for v in (raw.get("hist") or []) if v is not None and math.isfinite(float(v))]
    else:
        prev, ep, miss, hist = raw, None, 0, []
    prev = None if prev is None or not math.isfinite(float(prev)) else float(prev)
    if measured is None or not math.isfinite(float(measured)):
        return prev
    meas = float(measured)
    hist = (hist + [meas])[-LIVE_STEADY_N:]
    if prev is None or (epoch is not None and ep != epoch):
        st[name] = {"d": meas, "epoch": epoch, "miss": 0, "hist": [round(v, 4) for v in hist]}
        return meas
    pred = float(simulate(coef, prev, np.array([x_now]))[-1]) if coef else prev
    miss = miss + 1 if abs(meas - pred) > LIVE_SNAP_K else 0
    steady = len(hist) >= LIVE_STEADY_N and float(np.std(hist)) < LIVE_SNAP_STEADY_K
    if miss >= LIVE_SNAP_CYCLES and steady:
        d, miss = meas, 0
    else:
        d = pred + LIVE_GAIN * float(np.clip(meas - pred, -LIVE_CLIP_K, LIVE_CLIP_K))
    st[name] = {"d": d, "epoch": epoch if epoch is not None else ep, "miss": miss,
                "hist": [round(v, 4) for v in hist]}
    return d


def horizon_inputs(n: int, *, fire: np.ndarray, pv_kw: np.ndarray, heat_kw: np.ndarray,
                   ta: np.ndarray, room_ref: float, start: Any = None) -> np.ndarray:
    """Inputs per step over the horizon (columns: fire, pv, heat, dout and, with ``start``, am).

    ``start`` (epoch seconds or a timestamp) is the time of the first step; ``am`` is 1 for steps
    before local noon (models with a PV split)."""
    def fit(a, fill=0.0):
        a = np.asarray(a, float)[:n]
        return np.r_[a, np.full(n - len(a), a[-1] if len(a) else fill)]
    X = np.c_[fit(fire), fit(pv_kw), fit(heat_kw), fit(ta) - float(room_ref)]
    if start is None:
        return X
    t0 = pd.Timestamp(start, unit="s", tz="UTC") if isinstance(start, (int, float)) else pd.Timestamp(start)
    if t0.tzinfo is None:
        t0 = t0.tz_localize("UTC")
    idx = pd.date_range(t0, periods=n, freq="10min")
    return np.c_[X, morning(idx)]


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
