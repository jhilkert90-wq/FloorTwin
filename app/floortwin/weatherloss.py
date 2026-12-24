"""Delay of the walls and wind loss, chosen and checked by FloorTwin itself (0.111.0, under trial).

The two-node model loses heat to the outdoor temperature of the moment.  Real walls pass a change on hours
later, and wind takes heat on top.  How much of either matters depends on the house, so nothing is set by hand:

* **delay** – a first-order lag of the outdoor temperature in the loss (:func:`floortwin.model.lagged`), its
  time constant searched between ``LAGS_H`` hours;
* **wind** – the loss ``uw`` (:func:`floortwin.model.wind_gain`), only with a wind sensor.

The ordinary fit judges 1 to 8 hours, where both hardly show.  Here whole days with the measured heat count
too (``heatbalance.criteria``), and the choice is made on data the candidates did not see: the fit window is
cut into ``FOLDS`` periods, each predicted by a model learned from the others.  A candidate is used only when
its room temperature 24 h ahead is better than that of the same model without delay and wind, by a share
(``MIN_GAIN``) *and* by more than the scatter between two-day blocks (``GAIN_Z``), and not worse 8 h ahead.

The choice is made again every ``CHOOSE_DAYS`` days; in between only the parameters follow, night by night.
The set builds on the one in charge without it (ordinary or with the heat balance).  The control uses it only
with ``two_node_weather_loss`` on (:func:`floortwin.fit.weather_active`).
"""

from __future__ import annotations

import logging
from dataclasses import replace
from datetime import datetime
from typing import Any, Dict, List, Optional, Tuple

import numpy as np
import pandas as pd

from . import config, gains, solar
from . import data as tdd
from . import fit as tf
from . import heatbalance as hb
from . import model as tn

LOGGER = logging.getLogger(__name__)

LAGS_H = (0.0, 4.0, 8.0, 16.0)       # first look; then halfway to the neighbours of the best one
MAX_LAG_H = 24.0
FOLDS = 5
MIN_DAYS = 21.0                      # shorter windows hold too little change of weather
MIN_TEST_DAYS = 40                   # day windows (they start every 2 h) the check needs at least
TRAIN_EVERY, DAY_EVERY, TEST_EVERY = 6, 18, 12     # a window every ... grid steps (10 min)
CHOOSE_DAYS = 7
CHECK_DAYS = 5.0                     # the observer must get along with the set on the newest days
MIN_GAIN = 0.05                      # 24 h ahead: at least this share better ...
GAIN_Z = 1.6                         # ... and this many standard errors of the two-day blocks
KEEP_GAIN = 0.0                      # once in use it stays as long as it is not worse
CHANGE_GAIN = 0.02                   # another delay, or the wind on top, must be better by this share
TOLERANCE_8H = 1.02
MAX_CURVE_K = 2.0                    # the heating curve may differ by this much from that of the set underneath
UW_START = 0.001                     # [kW/(K·m/s)] the search starts here, 0 is a bound
# Weak on purpose: the set in charge was learned from the same days, so holding on to it would let the model
# without delay and wind know the days it is checked on.  The nightly set uses the weight the check used.
PRIOR_WEIGHT = 0.003


class Fold:
    """One period: the windows of the others to learn from, its own to check with."""

    def __init__(self, g: pd.DataFrame, lo: Any, hi: Any):
        h = tdd.HORIZON * tn.STEP_H
        starts = tdd.window_starts(g, g.index[0], g.index[-1], every=TRAIN_EVERY)
        t = g.index[starts] if len(starts) else g.index[:0]
        before = t + pd.Timedelta(hours=h) < lo
        after = t - pd.Timedelta(hours=tdd.WARMUP * tn.STEP_H) > hi       # nor in the start of the simulation
        self.train = tdd.Windows(g, starts[before | after])
        self.test = tdd.Windows(g, starts[(t >= lo) & (t + pd.Timedelta(hours=h) <= hi)])
        days = hb.DayWindows(g, g.index[0], g.index[-1], DAY_EVERY)
        t = g.index[days.starts] if len(days) else g.index[:0]
        self.days = hb.DayWindows(g, g.index[0], g.index[-1], DAY_EVERY, only=days.starts[
            (t + pd.Timedelta(hours=24) < lo) | (t - pd.Timedelta(hours=tdd.WARMUP * tn.STEP_H) > hi)])
        self.test_days = hb.DayWindows(g, lo, hi, TEST_EVERY)
        self.extra = hb.criteria(self.train, self.days, hb.HeatRows(g, self.train))
        self.t_days = np.array([g.index[i].timestamp() for i in self.test_days.starts])
        self.calm = self.test_days.fire.sum(axis=1) <= 0.0 if len(self.test_days) else np.empty(0, dtype=bool)


def _fit(train: "tdd.Windows", base: tn.TwoNodeParams, extra: Any, fixed: set, lag_h: float, wind: bool) -> tn.TwoNodeParams:
    start = replace(base, lag_h=float(lag_h), uw=max(base.uw, UW_START) if wind else 0.0)
    held = set(fixed) | {"kv", "dpv", "gfp"} | (set() if wind else {"uw"})
    return tdd.fit(train, start, prior=start, prior_weight=PRIOR_WEIGHT, fixed=held, extra=extra)


def _pattern(p: tn.TwoNodeParams, train: "tdd.Windows") -> Optional[np.ndarray]:
    """The daily pattern the fits learn after a set: a delay must not be credited with what it explains."""
    return gains.fit_coefficients(p, train) if gains.enabled() and len(train) else None


def _errors(p: tn.TwoNodeParams, f: Fold) -> Tuple[np.ndarray, np.ndarray]:
    """|error| of the room 8 h ahead (from the supply) and 24 h ahead (with the measured heat) [K]."""
    c = _pattern(p, f.train)

    def extra(t0: np.ndarray, n: int) -> Any:
        return 0.0 if c is None else gains.basis(gains.step_hours(t0, n)) @ c

    e8 = (f.test.obs - tdd.predict(p, f.test, extra(f.test.t0, tdd.HORIZON)))[:, -1] if len(f.test) else np.empty(0)
    e24 = f.test_days.errors(p, extra(f.t_days, hb.DAY))[:, -1] if len(f.test_days) else np.empty(0)
    return np.abs(e8), np.abs(e24)


def _score(folds: List[Fold], base: tn.TwoNodeParams, fixed: set, lag_h: float, wind: bool, balance: bool) -> Dict[str, Any]:
    e8, e24, uw = [], [], []
    for f in folds:
        p = _fit(f.train, base, f.extra if balance else None, fixed, lag_h, wind)
        a, b = _errors(p, f)
        e8.append(a)
        e24.append(b)
        uw.append(p.uw)
    calm = np.concatenate([f.calm for f in folds])
    calm = calm if calm.sum() >= MIN_TEST_DAYS else np.ones(len(calm), dtype=bool)      # a fire hides the weather
    e = np.concatenate(e24)[calm]
    return {"lag_h": float(lag_h), "wind": bool(wind), "e24": e, "mae_24h": float(e.mean()),
            "mae_8h": float(np.concatenate(e8).mean()), "uw": float(np.mean(uw)),
            "t": np.concatenate([f.t_days for f in folds])[calm]}


def _gain(a: Dict[str, Any], b: Dict[str, Any]) -> Tuple[float, float]:
    """How much smaller the 24-h error of ``b`` is than that of ``a`` and its standard error [K]."""
    d, block = a["e24"] - b["e24"], np.floor(a["t"] / (2 * 86400.0)).astype(int)
    m = np.array([d[block == k].mean() for k in np.unique(block)])
    return float(d.mean()), float(m.std(ddof=1) / np.sqrt(len(m))) if len(m) > 1 else float("inf")


def choose(g: pd.DataFrame, base: tn.TwoNodeParams, fixed: set, balance: bool,
           previous: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """Search the delay, try the wind, and compare the best with the model without both."""
    edges = pd.date_range(g.index[0], g.index[-1], periods=FOLDS + 1)
    folds = [f for f in (Fold(g, a, b) for a, b in zip(edges, edges[1:]))
             if len(f.train) >= tf.MIN_TRAIN_WINDOWS // 2 and len(f.test) and len(f.test_days)]
    if len(folds) < 2 or sum(len(f.test_days) for f in folds) < MIN_TEST_DAYS:
        return {"status": "few_data"}
    base = replace(base, lag_h=0.0, uw=0.0)
    tried: Dict[Tuple[float, bool], Dict[str, Any]] = {}

    def score(lag_h: float, wind: bool) -> Dict[str, Any]:
        key = (round(float(lag_h), 1), wind)
        if key not in tried:
            tried[key] = _score(folds, base, fixed, key[0], wind, balance)
        return tried[key]

    def best_lag(wind: bool, lags: List[float]) -> Dict[str, Any]:
        found = min((score(v, wind) for v in lags), key=lambda s: s["mae_24h"])
        return found

    none = score(0.0, False)
    best = best_lag(False, list(LAGS_H))
    # halfway to the neighbours, on the side where the longest one was best also beyond
    around = {0.0: (2.0,), 4.0: (2.0, 6.0), 8.0: (6.0, 12.0), 16.0: (12.0, MAX_LAG_H)}[best["lag_h"]]
    best = best_lag(False, [best["lag_h"], *around])
    if "uw" not in fixed:
        # the wind changes what is left for the delay: also half of it and none
        windy = best_lag(True, sorted({0.0, round(best["lag_h"] / 2.0, 1), best["lag_h"]}))
        if windy["mae_24h"] < best["mae_24h"] * (1.0 - CHANGE_GAIN) and windy["uw"] < tdd.FIT_UB["uw"] * 0.98:
            best = windy
    used = bool((previous or {}).get("used"))
    if used:                                          # no change of the structure without a real reason
        old = score(float(previous["choice"]["lag_h"]), bool(previous["choice"]["wind"]) and "uw" not in fixed)
        if best["mae_24h"] > old["mae_24h"] * (1.0 - CHANGE_GAIN):
            best = old
    gain, se = _gain(none, best)
    if best is none:
        why = "none"
    elif used:
        why = "ok" if gain > KEEP_GAIN else "worse"
    elif gain < MIN_GAIN * none["mae_24h"]:
        why = "small"
    elif not gain >= GAIN_Z * se:
        why = "noise"
    else:
        why = "ok"
    if why == "ok" and best["mae_8h"] > none["mae_8h"] * TOLERANCE_8H:
        why = "worse_8h"

    def out(s: Dict[str, Any]) -> Dict[str, Any]:
        return {"lag_h": s["lag_h"], "wind": s["wind"], "uw": round(s["uw"], 5),
                "mae_8h": round(s["mae_8h"], 4), "mae_24h": round(s["mae_24h"], 4)}

    return {"status": "ok", "used": why == "ok", "why": why, "choice": out(best), "without": out(none),
            "gain_24h": round(gain, 4), "gain_24h_se": round(se, 4) if np.isfinite(se) else None,
            "days": round((g.index[-1] - g.index[0]).total_seconds() / 86400.0, 1),
            "tried": [out(s) for s in tried.values()]}


def _learn(g: pd.DataFrame, base: tn.TwoNodeParams, fixed: set, balance: bool, rec: Dict[str, Any],
           before: Optional[tn.TwoNodeParams]) -> Tuple[Optional[tn.TwoNodeParams], str]:
    """The set for the chosen structure from the whole window; ``before``: yesterday's, for the usual step limits."""
    lag_h, wind = float(rec["choice"]["lag_h"]), bool(rec["choice"]["wind"]) and "uw" not in fixed
    train = tdd.Windows(g, tdd.window_starts(g, g.index[0], g.index[-1], every=TRAIN_EVERY))
    extra = hb.criteria(train, hb.DayWindows(g, g.index[0], g.index[-1], DAY_EVERY), hb.HeatRows(g, train)) if balance else None
    new = _fit(train, base, extra, fixed, lag_h, wind)
    if before is not None and before.lag_h == new.lag_h and (before.uw > 0) == (new.uw > 0):
        new, _ = tf.limit_step(new, before, float(config.TWO_NODE_FIT_MAX_STEP))
        new, _ = tf.limit_curve(new, before)
    taus = tdd.eigen_time_constants(new)
    if not new.valid() or not (0.3 <= taus[0] and taus[1] <= 500.0):
        return None, "implausible"
    if tf.curve_change(replace(new, lag_h=0.0), base) > MAX_CURVE_K:
        return None, "implausible"
    names = [n for n in tdd.FIT_NAMES if n not in set(fixed) | {"kv", "dpv", "uw"}]
    if tf.bound_hits(new, names, tdd.Windows(g, np.empty(0, dtype=int)), {"gfp"}):
        return None, "bounds"
    s0 = tf.estimate_s0(g, new)
    new = new if s0 is None else replace(new, s0=s0)
    dist = tf.observer_disturbance(g[g.index >= g.index[-1] - pd.Timedelta(days=CHECK_DAYS)], new)
    if dist is not None and abs(dist) > tf.MAX_DIST_KW:
        return None, "disturbance"
    return new, "ok"


def nightly(store: pd.DataFrame, now: Optional[datetime] = None, fresh: bool = False) -> Dict[str, Any]:
    """Choose (every ``CHOOSE_DAYS`` days) and learn; writes ``params_weather.json``."""
    ts = pd.Timestamp(now or tf._now())
    balance = tf.balance_active()
    path = tf._path(tf.WEATHER_FILE)
    rec = tf._read_json(path) or {}
    if fresh or bool(rec.get("balance")) != balance:       # another sensor or another set to build on: from scratch
        rec = {}
    g, fire_temp, _ = tf.window_grid(store, ts)
    if len(g) < tdd.HORIZON + tdd.WARMUP + 50 or (g.index[-1] - g.index[0]).total_seconds() < MIN_DAYS * 86400.0:
        out = {"status": "few_data", "used": False, "balance": balance, "at": ts.isoformat()}
        tf._write_json(path, out)
        return out
    base = tf.load_set(tf.BALANCE_FILE if balance else tf.PARAMS_FILE) or tf.config_params()
    if fire_temp:
        from . import fireplace
        base = fireplace.params(base, balance=balance)
    base = base.with_sun_ref(solar.reference(g.index.min(), g.index.max()))
    train = tdd.Windows(g, tdd.window_starts(g, g.index[0], g.index[-1], every=TRAIN_EVERY))
    fixed, _ = tf.fixed_params(g, train, fire_temp)
    chosen_at = pd.Timestamp(rec["chosen_at"]) if rec.get("chosen_at") else None
    wind_gone = bool((rec.get("choice") or {}).get("wind")) and "uw" in fixed
    if chosen_at is None or wind_gone or ts - chosen_at >= pd.Timedelta(days=CHOOSE_DAYS) - pd.Timedelta(hours=2):
        found = choose(g, base, fixed, balance, rec)
        if found["status"] != "ok":
            out = {**found, "used": False, "balance": balance, "at": ts.isoformat()}
            tf._write_json(path, out)
            return out
        keep = {k: rec[k] for k in ("params",) if k in rec and found["used"]}
        rec = {**keep, **found, "chosen_at": ts.isoformat()}
    rec.update(balance=balance, at=ts.isoformat())
    if rec["used"]:
        new, why = _learn(g, base, fixed, balance, rec, tf.load_set(tf.WEATHER_FILE) if rec.get("params") else None)
        if new is None:                               # nothing usable: without it, and choose again tomorrow
            rec.update(used=False, why=why)
            rec.pop("params", None)
            rec.pop("chosen_at", None)
        else:
            tail = g[g.index >= g.index[-1] - pd.Timedelta(hours=96)]
            rec.update(params={k: round(getattr(new, k), 5) for k in (*tdd.PARAM_KEYS, "lag_h")},
                       accepted_at=ts.isoformat(), val_mae_4h=None, dist_start_kw=tf.dist_start(tail, new),
                       data_from=g.index.min().isoformat(), data_to=g.index.max().isoformat(),
                       **({"sun_estimated": True} if solar.estimated() else {}))
            if gains.enabled():
                gains.learn_profile(store, new, file=gains.PROFILE_FILE_WEATHER)
    else:
        rec.pop("params", None)
    tf._write_json(path, rec)
    LOGGER.info("Delay of the walls and wind: %s (%s), %s", "used" if rec["used"] else "not used", rec["why"], rec["choice"])
    return {k: v for k, v in rec.items() if k != "tried"}


def record() -> Optional[Dict[str, Any]]:
    """The last check for the dashboard, None before the first one."""
    return tf._read_json(tf._path(tf.WEATHER_FILE))
