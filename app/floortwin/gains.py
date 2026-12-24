"""Daily gain profile (0.43.0): the part of the unexplained heat that repeats every day.

Export 2026-12-05: over 18 704 forecast windows the room ended 0.04–0.09 K warmer than forecast
for windows starting 04–10 h and 0.04 K colder at night, on weekdays and weekends alike and in
every outdoor temperature band.  People, cooking, showers and DHW losses follow the day, and the
observer's disturbance shows the same pattern (−1.1 … +0.3 kW within a day).

FloorTwin fits a smooth daily curve (``N_HARMONICS`` sine/cosine pairs over the hour of day,
UTC, so it has no daily mean: the level stays with the observer's slow disturbance) to the
multi-step room errors of the fit's training windows with the current parameters (ridge least
squares; the room responds linearly to an extra gain).  The curve is used only when it lowers the
validation MAE 4 h by ``MIN_GAIN``.  An estimate from single steps (observer innovations) was
tried first: the room sensor's resolution made it swing by 2–7 kW.  The forecast adds the curve
per step and takes the current value out of the fading part of the disturbance
(:func:`floortwin.observer.disturbance_series`).

0.109.0 (``two_node_profile_observer``, under trial): the observer takes the curve as known heat, so
the disturbance is the deviation from it and nothing is taken out.  Without it the filter hardly
follows a course within the day (it adapts over days), and taking the current value out put its
mirror image into the plan: on the owner's log of 24.12.2026 the heat expected for the next 24 h
went from −1.7 kWh at 17 h to +8.4 kWh at 3 h with the same disturbance.
"""

from __future__ import annotations

import json
import logging
import os
from datetime import datetime, timezone
from typing import Any, Dict, Optional

import numpy as np
import pandas as pd

from . import config
from . import model as tn

LOGGER = logging.getLogger(__name__)

PROFILE_FILE = "gain_profile.json"
PROFILE_FILE_BALANCE = "gain_profile_balance.json"    # 0.99.0: the pattern of the second set (heatbalance.py)
N_HARMONICS = 3              # 24 h, 12 h and 8 h
RIDGE = 1e-3                 # relative ridge weight
EPS_KW = 0.2                 # step for the sensitivities
MIN_GAIN = 0.01              # validation MAE 4 h must improve by this share
MAX_KW = 1.0                 # the curve is scaled down to stay within ±this
MIN_TRAIN, MIN_VAL = 200, 20


def enabled() -> bool:
    return bool(getattr(config, "TWO_NODE_GAIN_PROFILE", True))


PROFILE_FILE_WEATHER = "gain_profile_weather.json"    # 0.111.0: ... and of the set of weatherloss.py


def _path(balance: Optional[bool] = None) -> str:
    """0.99.0: each learned set has its own pattern (it is what that set leaves unexplained);
    ``balance`` None: the one of the set in charge."""
    from .fit import balance_active, data_dir, weather_active
    if balance is None and weather_active():
        return os.path.join(data_dir(), PROFILE_FILE_WEATHER)
    second = balance_active() if balance is None else balance
    return os.path.join(data_dir(), PROFILE_FILE_BALANCE if second else PROFILE_FILE)


def basis(hours: Any) -> np.ndarray:
    """Sine/cosine basis over the hour of day; shape ``hours.shape + (2 * N_HARMONICS,)``."""
    h = np.asarray(hours, dtype=float)[..., None] * (2.0 * np.pi / 24.0)
    k = np.arange(1, N_HARMONICS + 1)
    return np.concatenate([np.cos(k * h), np.sin(k * h)], axis=-1)


def step_hours(t0: np.ndarray, n: int, step_h: float = tn.STEP_H) -> np.ndarray:
    """Hour of day (UTC) in the middle of each step of windows starting at ``t0`` (epoch s)."""
    return (np.asarray(t0, dtype=float)[:, None] / 3600.0 + (np.arange(n) + 0.5) * step_h) % 24.0


def fit_coefficients(p: tn.TwoNodeParams, w: Any) -> np.ndarray:
    """Ridge least squares of the windows' room errors on the basis responses."""
    from . import data as tdd

    base = tdd.predict(p, w)
    b = basis(step_hours(w.t0, tdd.HORIZON))
    cols = [((tdd.predict(p, w, extra_gain=EPS_KW * b[..., j]) - base) / EPS_KW).ravel()
            for j in range(b.shape[-1])]
    a = np.stack(cols, axis=1)
    r = (w.obs - base).ravel()
    ata = a.T @ a
    lam = RIDGE * float(np.trace(ata)) / ata.shape[0]
    return np.linalg.solve(ata + lam * np.eye(ata.shape[0]), a.T @ r)


def learn_profile(store: pd.DataFrame, p: tn.TwoNodeParams, now: Optional[datetime] = None,
                  balance: bool = False, file: Optional[str] = None) -> Dict[str, Any]:
    """Fit, check and save the curve on the fit window; returns a summary for the fit status."""
    from . import data as tdd
    from .fit import data_dir, prepare_fit_grid, stride, window_days

    if store is None or not len(store):
        return {"status": "skipped", "reason": "no data"}
    now_ts = pd.Timestamp(now or store.index.max())
    wdays = window_days(now_ts)
    g = prepare_fit_grid(store[store.index >= now_ts - pd.Timedelta(days=wdays)])
    if len(g) < tdd.HORIZON + tdd.WARMUP + 50:
        return {"status": "skipped", "reason": "no data"}
    end = g.index.max()
    val_from = end - pd.Timedelta(days=int(config.TWO_NODE_FIT_VALIDATION_DAYS))
    train = tdd.Windows(g, tdd.window_starts(g, g.index.min(), val_from, every=stride(wdays)))
    val = tdd.Windows(g, tdd.window_starts(g, val_from - pd.Timedelta(hours=8), end))
    if len(train) < MIN_TRAIN or len(val) < MIN_VAL:
        return {"status": "skipped", "reason": f"too few windows ({len(train)}/{MIN_TRAIN}, {len(val)}/{MIN_VAL})"}
    coef = fit_coefficients(p, train)
    hourly = basis(np.arange(24) + 0.5) @ coef
    peak = float(np.abs(hourly).max())
    if peak > MAX_KW:
        coef, hourly = coef * (MAX_KW / peak), hourly * (MAX_KW / peak)
    mae_without = tdd.metrics(tdd.predict(p, val), val.obs)["4h"][0]
    mae_with = tdd.metrics(tdd.predict(p, val, extra_gain=basis(step_hours(val.t0, tdd.HORIZON)) @ coef),
                           val.obs)["4h"][0]
    active = bool(mae_with <= mae_without * (1.0 - MIN_GAIN))
    out = {"status": "ok" if active else "no_gain", "active": active,
           "coef": [round(float(c), 5) for c in coef], "hourly_kw": [round(float(v), 3) for v in hourly],
           "range_kw": round(float(hourly.max() - hourly.min()), 3), "hours": "UTC",
           "n_train": len(train), "n_val": len(val),
           "val_mae_4h": round(float(mae_with), 4), "val_mae_4h_without": round(float(mae_without), 4),
           "updated_at": now_ts.isoformat()}
    try:
        path = os.path.join(data_dir(), file) if file else _path(balance)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path + ".tmp", "w", encoding="utf-8") as fh:
            json.dump(out, fh)
        os.replace(path + ".tmp", path)
    except OSError:  # pragma: no cover - logged, never fatal
        LOGGER.warning("Gain profile not saved", exc_info=True)
    return out


def load_profile() -> Optional[Dict[str, Any]]:
    """The saved curve (also when it is not active, for the dashboard), or None."""
    try:
        with open(_path(), encoding="utf-8") as fh:
            data = json.load(fh)
    except (OSError, ValueError):
        return None
    coef = data.get("coef") if isinstance(data, dict) else None
    if not isinstance(coef, list) or len(coef) != 2 * N_HARMONICS:
        return None
    return data


def _coef() -> Optional[np.ndarray]:
    if not enabled():
        return None
    prof = load_profile()
    if prof is None or not prof.get("active"):
        return None
    return np.asarray(prof["coef"], dtype=float)


def in_observer() -> bool:
    """Whether the observer counts the curve as known heat (0.109.0)."""
    return enabled() and bool(getattr(config, "TWO_NODE_PROFILE_OBSERVER", False))


def observer_coef() -> Optional[np.ndarray]:
    """Coefficients for ``Observer.profile``: None while switched off or without an active curve."""
    return _coef() if in_observer() else None


def value_at(coef: Optional[np.ndarray], t: float) -> float:
    """Curve value [kW] at epoch ``t`` (0 without coefficients)."""
    return 0.0 if coef is None else float(basis((t / 3600.0) % 24.0) @ coef)


def _hour(now: Optional[datetime]) -> float:
    t = now or datetime.now(timezone.utc)
    return (t.timestamp() / 3600.0) % 24.0


def value_now(now: Optional[datetime] = None) -> float:
    c = _coef()
    return 0.0 if c is None else float(basis(_hour(now)) @ c)


def expected_steps(n: int, step_h: float = tn.STEP_H, now: Optional[datetime] = None) -> np.ndarray:
    """Curve value [kW] per simulation step (0 without an active curve or when switched off)."""
    c = _coef()
    if c is None or n <= 0:
        return np.zeros(max(0, n))
    return basis(_hour(now) + (np.arange(n) + 0.5) * step_h) @ c
