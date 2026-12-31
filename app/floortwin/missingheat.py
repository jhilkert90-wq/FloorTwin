"""Heat the model lacks (0.97.0), in the plan with ``two_node_missing_heat`` (0.121.0, under trial).

On the owner's logs (08.–22.12.2026) the forecast with the *measured* weather and heat still ended
too cold 12–24 h ahead.  The observer hides it: every cycle the return temperature pulls the screed
estimate up again (+0.25 kW on average) and the disturbance takes part of it out of the room
(−0.1 kW).  The missing heat is the sum of what the filter adds: the corrections of the screed and
the room plus the disturbance.  The screed correction alone counts too much (offline replay: only
half of it fitted the room 24 h ahead).  It is applied at the screed, where it appears.

Without the option nothing here reaches a plan, a forecast or a controller:

* once a day it learns the mean of that sum over the last ``LEARN_DAYS`` days (``current_kw``), and every
  cycle row keeps the value in force (``missing_heat_kw``);
* once a day it replays the logged days: from every start it simulates the room with the inputs that
  were really measured afterwards, with and without the value *known at the start*, and compares the
  room 6, 12 and 24 h later.  Measured inputs, not the plan's: the plan is replaced every 10 minutes,
  so its heat is not what the house got, and comparing with it would mix two errors.

With the option the storage plan, the room expected along it and the heat forecast count the learned value
(:func:`in_plan`) in place of the observer's disturbance, unless that daily check says the forecast is not
better with it.  Controller C and the comfort start keep the disturbance.
"""

from __future__ import annotations

import json
import logging
import os
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

import numpy as np

from . import config
from . import model as tn
from . import solar
from .observer import logged_sun_kw

LOGGER = logging.getLogger(__name__)

STATE_FILE = "missing_heat.json"
LEARN_DAYS = 7
MIN_HOURS = 60.0             # logged hours behind the mean (about 3 days)
MAX_KW = 0.5
EVAL_DAYS = 14
MIN_EVAL_DAYS = 5
LEADS_H = (6, 12, 24)
START_EVERY_S = 1800.0
GAP_S = 900.0                # a grid step without a cycle within this counts as missing
MAX_GAP_STEPS = 3
BETTER_SHARE = 0.95          # the error 12 and 24 h ahead must fall by 5 % …
COLDER_K, COLDER_OK_K = 0.05, 0.15   # … and the worst 5 % (room colder than expected) must stay within
                             # 0.15 K or not grow by more than 0.05 K
SETS = ("ordinary", "balance", "weather", "balance_weather")      # fit.set_name()
_CACHE: Dict[str, Any] = {}


def _path() -> str:
    from . import fit
    return os.path.join(fit.data_dir(), STATE_FILE)


def state() -> Dict[str, Any]:
    if not _CACHE:
        try:
            with open(_path(), encoding="utf-8") as fh:
                data = json.load(fh)
            if isinstance(data, dict):
                _CACHE.update(data)
        except (OSError, ValueError):
            pass
    return _CACHE


def _save(st: Dict[str, Any]) -> None:
    try:
        os.makedirs(os.path.dirname(_path()), exist_ok=True)
        with open(_path() + ".tmp", "w", encoding="utf-8") as fh:
            json.dump(st, fh)
        os.replace(_path() + ".tmp", _path())
    except OSError:
        LOGGER.debug("Missing heat not saved", exc_info=True)


def reset() -> None:
    """Tests: forget the learned value."""
    _CACHE.clear()


def current_kw() -> Optional[float]:
    """The learned missing heat [kW], None without enough data or when another set is in charge (0.99.0:
    it is what *one* parameter set lacks)."""
    if float(state().get("balance") or 0.0) != _set():
        return None
    v = state().get("kw")
    return float(v) if isinstance(v, (int, float)) else None


def in_plan() -> Optional[float]:
    """0.121.0: the missing heat [kW] the storage plan counts instead of the disturbance; None: not used
    (switched off, nothing learned, not better in the daily check, or the plan carries no unexplained heat)."""
    from . import forecast
    if not config.TWO_NODE_MISSING_HEAT or not forecast.carry_in_plan() or state().get("better") is False:
        return None
    return current_kw()


def room_steps(p: tn.TwoNodeParams, kw: float, n: int) -> np.ndarray:
    """What ``kw`` more heat in the screed, where it is missing, gives to the room per step [kW]: it arrives with
    the screed's time constant r · cs."""
    tau = max(1e-6, float(p.r) * float(p.cs))
    return float(kw) * (1.0 - np.exp(-(np.arange(n) + 0.5) * tn.STEP_H / tau))


def _set() -> float:
    """Number of the parameter set in charge, as the rows of the log are marked (0.111.0: four of them)."""
    from . import fit
    return float(SETS.index(fit.set_name()))


def _num(v: Any) -> float:
    return float(v) if isinstance(v, (int, float)) and not isinstance(v, bool) else np.nan


def read_rows(log_path: str, since: float) -> Dict[str, np.ndarray]:
    """The columns this module needs from the cycle log and its rotated part, sorted by time."""
    cols = ("t", "room", "outdoor", "pv_kw", "sun", "fireplace", "valve", "wind", "heat_kwh",
            "x_room", "x_screed", "dist", "dist_slow", "corr_screed", "corr_room", "corr_h", "missing_kw", "balance",
            "profile_kw", "presence_kw")
    out: List[List[float]] = []
    for path in (log_path + ".1", log_path):
        try:
            fh = open(path, encoding="utf-8", errors="replace")
        except OSError:
            continue
        with fh:
            for line in fh:
                try:
                    r = json.loads(line)
                    t = datetime.fromisoformat(str(r["ts"])).timestamp()
                except (ValueError, KeyError, TypeError):
                    continue
                m = r.get("meas")
                if t < since or not isinstance(m, dict):
                    continue
                st, obs = r.get("state") or {}, r.get("observer") or {}
                m = {**m, "pv_kw": logged_sun_kw(m)}          # 0.106.0: the estimate without a PV sensor
                if "pv" in (m.get("missing") or []):          # 0.108.2: no reading, not 0 kW
                    m["pv_kw"] = None
                out.append([t] + [_num(m.get(k)) for k in cols[1:8]]
                           + [_num((r.get("energy") or {}).get("heat_kwh"))]
                           + [_num(st.get(k)) for k in ("room", "screed", "dist_kw", "dist_slow_kw")]
                           + [_num(obs.get("corr_screed_kw")), _num(obs.get("corr_room_kw")),
                              _num(obs.get("corr_h")), _num(r.get("missing_heat_kw")),
                              float(SETS.index(r["params_set"])) if r.get("params_set") in SETS else 0.0, _num(st.get("profile_kw")),
                              _num(m.get("presence_kw"))])
    out.sort(key=lambda v: v[0])
    a = np.array(out, dtype=float).reshape(-1, len(cols))
    return {k: a[:, i] for i, k in enumerate(cols)}


def learn(rows: Dict[str, np.ndarray]) -> Dict[str, Any]:
    """Time-weighted mean of the heat the observer adds [kW]: corrections plus disturbance."""
    lack = rows["corr_screed"] + rows["corr_room"] + rows["dist"]
    ok = np.isfinite(lack) & np.isfinite(rows["corr_h"]) & (rows["corr_h"] > 0)
    hours = float(rows["corr_h"][ok].sum())
    if hours < MIN_HOURS:
        return {"kw": None, "hours": round(hours, 1)}
    kw = float((lack[ok] * rows["corr_h"][ok]).sum() / hours)
    return {"kw": round(float(np.clip(kw, -MAX_KW, MAX_KW)), 3), "hours": round(hours, 1)}


def evaluate(rows: Dict[str, np.ndarray], p: tn.TwoNodeParams) -> Dict[str, Any]:
    """Room error with and without the missing heat, both simulated with the measured inputs."""
    from . import forecast, gains
    from .observer import disturbance_series

    t = rows["t"]
    if len(t) < 2:
        return {"leads": {}, "days": 0}
    dt_s = tn.STEP_H * 3600.0
    grid = np.arange(np.ceil(t[0] / dt_s) * dt_s, t[-1], dt_s)
    n = int(round(max(LEADS_H) / tn.STEP_H))
    if len(grid) < int(round(min(LEADS_H) / tn.STEP_H)) + 1:
        return {"leads": {}, "days": 0}

    def held(key: str, default: Optional[float] = None) -> np.ndarray:
        ok = np.isfinite(rows[key])
        if not ok.any():
            return np.full(len(grid), np.nan if default is None else default)
        return np.interp(grid, t[ok], rows[key][ok])

    room, outdoor = held("room"), held("outdoor")
    pv, sun, fire, valve, wind = (held(k, 0.0) for k in ("pv_kw", "sun", "fireplace", "valve", "wind"))
    edges = np.append(grid, grid[-1] + dt_s)
    heat = np.diff(np.interp(edges, t, np.cumsum(np.nan_to_num(rows["heat_kwh"])))) / tn.STEP_H
    i = np.clip(np.searchsorted(t, grid), 1, len(t) - 1)
    near = np.minimum(np.abs(t[i] - grid), np.abs(grid - t[i - 1]))
    bad = (near > GAP_S) | ~np.isfinite(rows["heat_kwh"][i])     # row i holds the energy of this step
    gain = np.asarray(tn.gains_kw(p, pv, sun, fire, afternoon_share=tn.afternoon(grid + dt_s / 2.0),
                                  season=solar.season(grid)))
    if p.lag_h > 0:                               # 0.111.0
        gain = gain + tn.lag_gain(p, tn.lagged(outdoor, p.lag_h), outdoor)
    gain = gain + held("presence_kw", 0.0)        # 0.114.0
    coef = gains._coef()
    if coef is not None:
        gain = gain + gains.basis(((grid + dt_s / 2.0) / 3600.0) % 24.0) @ coef

    starts, last = [], -np.inf
    for k in np.flatnonzero(np.isfinite(rows["missing_kw"]) & np.isfinite(rows["x_room"]) & np.isfinite(rows["x_screed"])):
        g = int(round((t[k] - grid[0]) / dt_s))
        if t[k] - last >= START_EVERY_S - 60.0 and 0 <= g < len(grid) - 1:
            starts.append((k, g))
            last = t[k]
    if not starts:
        return {"leads": {}, "days": 0}
    ks, gs = np.array([s[0] for s in starts]), np.array([s[1] for s in starts])
    idx = gs[:, None] + np.arange(n)[None, :]
    inside = idx < len(grid) - 1
    idx = np.minimum(idx, len(grid) - 2)
    missing = np.cumsum(bad[idx] | ~inside, axis=1) > MAX_GAP_STEPS
    g_w = g_now = gain[idx]
    if forecast.carry_in_plan():                 # today's forecast carries the disturbance on
        now_part = np.zeros(len(gs)) if coef is None else gains.basis((t[ks] / 3600.0) % 24.0) @ coef
        now_part = np.where(np.isfinite(rows["profile_kw"][ks]), 0.0, now_part)      # 0.109.0: not in the disturbance
        g_now = g_w + np.stack([disturbance_series(np.nan_to_num(rows["dist"][k]), rows["dist_slow"][k], n,
                                                 profile_now=float(v)) for k, v in zip(ks, now_part)])
    kw = rows["missing_kw"][ks]
    # today's forecast; the missing heat in place of the disturbance (it contains its mean); neither
    sims = [tn.simulate(p, rows["x_room"][ks], rows["x_screed"][ks], outdoor[idx], g,
                        power=heat[idx] + add[:, None], valve=valve[idx], wind=wind[idx])[0]
            for g, add in ((g_now, 0.0 * kw), (g_w, kw), (g_w, 0.0 * kw))]
    out: Dict[str, Any] = {}
    for lead in LEADS_H:
        j = int(round(lead / tn.STEP_H)) - 1
        ok = ~missing[:, j] & inside[:, j]
        if not ok.any():
            continue
        errs = [room[idx[ok, j] + 1] - s[ok, j] for s in sims]          # actual − expected
        shift = sims[1][ok, j] - sims[2][ok, j]
        # the share of the correction that would have fitted best (1 = all of it, 0.5 = half)
        best = float((errs[2] * shift).sum() / (shift ** 2).sum()) if (shift ** 2).sum() > 1e-9 else None
        out[str(lead)] = {"n": int(ok.sum()), "mae": round(float(np.mean(np.abs(errs[0]))), 4),
                          "mae_corr": round(float(np.mean(np.abs(errs[1]))), 4),
                          "bias": round(float(np.mean(errs[0])), 4), "bias_corr": round(float(np.mean(errs[1])), 4),
                          "p5": round(float(np.percentile(errs[0], 5)), 4),
                          "p5_corr": round(float(np.percentile(errs[1], 5)), 4),
                          "best_share": None if best is None else round(best, 2)}
    full = ~missing[:, -1] & inside[:, -1]
    return {"leads": out, "days": len({int(v // 86400) for v in t[ks][full]})}


def verdict(ev: Dict[str, Any]) -> Optional[bool]:
    """Would the correction have made the forecast better?  None: too few days."""
    leads = ev.get("leads") or {}
    if int(ev.get("days") or 0) < MIN_EVAL_DAYS or not all(str(h) in leads for h in LEADS_H):
        return None
    far = [leads["12"], leads["24"]]
    return bool(leads["6"]["mae_corr"] <= leads["6"]["mae"] * 1.02
                and all(v["mae_corr"] <= v["mae"] * BETTER_SHARE for v in far)
                and all(v["p5_corr"] >= min(v["p5"] - COLDER_K, -COLDER_OK_K) for v in leads.values()))


def maybe_learn(log_path: str, now: Optional[float] = None, force: bool = False) -> Optional[Dict[str, Any]]:
    """Learn and check at most once a day (cheap otherwise)."""
    now_dt = datetime.fromtimestamp(now, tz=timezone.utc) if now is not None else datetime.now(timezone.utc)
    day = now_dt.strftime("%Y-%m-%d")
    second = _set()
    if not force and state().get("day") == day and float(state().get("balance") or 0.0) == second:
        return None
    from .observer import active_params
    ts = now_dt.timestamp()
    rows = read_rows(log_path, ts - EVAL_DAYS * 86400.0)
    same = rows["balance"] == second                 # 0.99.0: only what the set in charge lacked
    rows["corr_h"] = np.where(same, rows["corr_h"], np.nan)
    rows["missing_kw"] = np.where(same, rows["missing_kw"], np.nan)
    recent = rows["t"] >= ts - LEARN_DAYS * 86400.0
    res = learn({k: v[recent] for k, v in rows.items()})
    ev = evaluate(rows, active_params()[0])
    _CACHE.clear()
    _CACHE.update(res, eval=ev, better=verdict(ev), day=day, balance=second, updated_at=now_dt.isoformat())
    _save(_CACHE)
    LOGGER.info("Missing heat: %s from %.0f h%s",
                "–" if res["kw"] is None else f"{res['kw']:+.2f} kW", res["hours"],
                "".join(f"; {h} h: {v['mae']:.3f} → {v['mae_corr']:.3f} K" for h, v in ev["leads"].items()))
    return dict(_CACHE)
