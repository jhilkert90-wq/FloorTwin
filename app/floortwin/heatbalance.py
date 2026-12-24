"""Second parameter set, fitted with the measured heat as well (0.99.0, under trial).

The ordinary fit (:mod:`floortwin.fit`) sees the supply and the room only.  On the owner's data its
model put about 35 % more heat into the floor than the heat pump measured, and learned a heat loss
that was too high to make up for it (0.123 instead of 0.10 … 0.11 kW/K from a daily balance).  At
the supply the two errors cancel; the storage plan, which counts kWh, is off.

This fit adds two criteria to the same least squares:

* **day windows** – 24 h simulated with the *measured* heat, compared 8, 16 and 24 h later: over a
  day the heat that went in must equal the loss plus what room and screed kept;
* **heat into the floor** – the mean heat the model computes from the supply over 8 h against the
  measured one.

It runs every night after the ordinary fit, keeps its own file (``params_balance.json``) with the
same limits per night, and is compared with the ordinary set on the held-out days.  The control
uses it only with ``two_node_fit_heat_balance`` on (:func:`floortwin.fit.balance_active`).
"""

from __future__ import annotations

import logging
from dataclasses import replace
from datetime import datetime
from typing import Any, Dict, List, Optional

import numpy as np
import pandas as pd

from . import config, solar
from . import data as tdd
from . import fit as tf
from . import model as tn

LOGGER = logging.getLogger(__name__)

DAY = 144                        # steps of a day window
DAY_LEADS = np.array([48, 96, 144])
DAY_EVERY = 18                   # training: a day window every 3 h
W_DAY = 1.0                      # weight of the day windows against the 8-h windows (equal share) ...
DAY_SCALE = 0.5                  # ... their errors are about twice as large
W_HEAT = 0.15                    # weight of 1 kW heat error per window against 1 K room error; 0.4 overshot on new days
MIN_DAY_WINDOWS = 60
MIN_VAL_DAY_WINDOWS = 8
FIRST_TOLERANCE = 1.10           # first set against the ordinary one, 4 h ahead
HISTORY_NIGHTS = 14


class DayWindows:
    """24-h windows with the measured heat; every step needs room, outdoor and heat."""

    def __init__(self, g: pd.DataFrame, t_from: Any, t_to: Any, every: int, only: Optional[np.ndarray] = None):
        n, w = len(g), tdd.WARMUP
        col = {k: g[k].to_numpy(dtype=float) for k in ("RT", "AT", "P", "PV", "sun", "fireplace")}
        col["valve"] = g["valve"].to_numpy(dtype=float) if "valve" in g else np.zeros(n)
        col["wind"] = g["wind"].to_numpy(dtype=float) if "wind" in g else np.full(n, np.nan)
        t = np.array([x.timestamp() for x in g.index])
        pm = tn.afternoon(t) if n else np.empty(0)
        bad = ~(np.isfinite(col["RT"]) & np.isfinite(col["AT"]) & np.isfinite(col["P"]))
        bad |= ~np.isfinite(col["PV"]) | tdd.pv_outage(g)            # 0.108.2: sunshine nobody measured
        if "dip" in g:
            bad |= g["dip"].to_numpy(dtype=bool)
        holes = np.concatenate([[0], np.cumsum(bad)])
        i = np.arange(w, max(w, n - DAY), every)
        if len(i):
            whole = np.isclose(t[i + DAY] - t[i - w], (DAY + w) * tn.STEP_H * 3600.0)
            # airing inside a window is no reason to drop it (a day is long), at its start or end it is
            ends = ~(bad[i] | bad[i + DAY])
            few = (holes[i + DAY + 1] - holes[i - w]) <= DAY // 12
            inside = (t[i] >= pd.Timestamp(t_from).timestamp()) & (t[i + DAY] <= pd.Timestamp(t_to).timestamp())
            i = i[whole & ends & few & inside]
        if only is not None:                          # 0.111.0: a selection of the starts
            i = i[np.isin(i, only)]
        self.starts = i
        for key, x in col.items():                    # the few holes left inside: interpolated, or 0
            ok = np.isfinite(x)
            col[key] = np.interp(t, t[ok], x[ok]) if key in ("RT", "AT", "P", "PV") and ok.any() else np.nan_to_num(x)
        self.w = tdd.Windows(g.assign(**{k: col[k] for k in ("RT", "AT", "P", "valve")}), i)

        def take(key: str) -> np.ndarray:
            x = col[key]
            return np.stack([x[j + 1:j + 1 + DAY] for j in i]) if len(i) else np.empty((0, DAY))

        self.room, self.ta, self.heat = take("RT"), take("AT"), take("P")
        self.pv, self.sun, self.fire = take("PV") / 1000.0, take("sun"), take("fireplace")
        self.valve, self.wind = take("valve"), take("wind")
        self.pm = np.stack([pm[j + 1:j + 1 + DAY] for j in i]) if len(i) else np.empty((0, DAY))
        yearly = solar.season(t)                                       # 0.105.0
        self.season = np.stack([yearly[j + 1:j + 1 + DAY] for j in i]) if len(i) else np.empty((0, DAY))

    def __len__(self) -> int:
        return len(self.starts)

    def errors(self, p: tn.TwoNodeParams, extra: Any = None) -> np.ndarray:
        """Measured − simulated room at ``DAY_LEADS`` with the measured heat [K]; ``extra``: gain per step [kW]."""
        if not len(self):
            return np.empty((0, len(DAY_LEADS)))
        room, _ = tn.simulate(p, self.w.rt0, tdd.screed_at_start(p, self.w), self.ta,
                              tn.gains_kw(p, self.pv, self.sun, self.fire, afternoon_share=self.pm, season=self.season)
                              + self.w.lag_gain(p, DAY) + (0.0 if extra is None else extra),
                              power=self.heat, valve=self.valve, wind=self.wind)
        return (self.room - room)[:, DAY_LEADS - 1]


class HeatRows:
    """Mean measured heat of the 8-h windows and the model's from the supply."""

    def __init__(self, g: pd.DataFrame, w: "tdd.Windows"):
        self.w = w
        p = g["P"].to_numpy(dtype=float)
        n = tdd.HORIZON
        cut = np.stack([p[i + 1:i + 1 + n] for i in w.starts]) if len(w) else np.empty((0, n))
        ok = np.isfinite(cut)
        self.ok = ok.sum(axis=1) >= 0.9 * n
        self.measured = np.where(self.ok, np.nansum(np.where(ok, cut, 0.0), axis=1) / np.maximum(1, ok.sum(axis=1)), 0.0)

    def errors(self, p: tn.TwoNodeParams) -> np.ndarray:
        """Model − measured mean heat per window [kW] (0 where the heat is not measured)."""
        w = self.w
        if not len(w):
            return np.empty(0)
        start = tdd.screed_at_start(p, w)
        _, ts = tn.simulate(p, w.rt0, start, w.ta, tn.gains_kw(p, w.pv, w.sun, w.fire, afternoon_share=w.pm, season=w.season)
                            + w.lag_gain(p),
                            outlet=w.outlet, heating=w.heating, valve=w.valve, wind=w.wind)
        heat = tn.planned_power(p, w.outlet, np.column_stack([start, ts[:, :-1]]), w.heating)
        return np.where(self.ok, heat.mean(axis=1) - self.measured, 0.0)


def criteria(train: "tdd.Windows", days: DayWindows, heat: HeatRows):
    """The further residuals for :func:`floortwin.data.fit`, scaled to the size of the training set."""
    n = max(1, train.obs.size)
    w_day = W_DAY * DAY_SCALE * np.sqrt(n / max(1, len(days) * len(DAY_LEADS)))
    w_heat = W_HEAT * np.sqrt(n / max(1, len(train)))

    def extra(p: tn.TwoNodeParams) -> np.ndarray:
        return np.concatenate([w_day * days.errors(p).ravel(), w_heat * heat.errors(p)])

    return extra


def scores(p: tn.TwoNodeParams, val: "tdd.Windows", days: DayWindows, heat: HeatRows) -> Dict[str, Any]:
    """Errors of one set on the held-out days, and its curve."""
    mae = tdd.metrics(tdd.predict(p, val), val.obs)
    e, h = days.errors(p), heat.errors(p)[heat.ok]
    curve = tdd.heating_curve(p)
    return {"u": round(p.u, 4), "mae_4h": round(mae["4h"][0], 4), "mae_8h": round(mae["8h"][0], 4),
            "mae_24h": round(float(np.abs(e[:, -1]).mean()), 4) if len(e) else None,
            "bias_24h": round(float(e[:, -1].mean()), 4) if len(e) else None,
            "heat_kw": round(float(np.abs(h).mean()), 3) if len(h) else None,
            "curve": {str(k): round(v, 2) for k, v in curve.items()}}


def _save(p: tn.TwoNodeParams, res: Dict[str, Any], old: Dict[str, Any], g_val: pd.DataFrame, now: pd.Timestamp) -> None:
    history = [h for h in old.get("nights") or [] if h.get("day") != res["night"]["day"]] + [res["night"]]
    data = {**old, "nights": history[-HISTORY_NIGHTS:]}
    if res["status"] == "accepted":
        data.update(params=res["params_new"], accepted_at=now.isoformat(), status="accepted",
                    val_mae_4h=res["new"]["mae_4h"], observer_dist_val_kw=res["observer_dist_val_kw"],
                    dist_start_kw=tf.dist_start(g_val, p), data_from=res["data_from"], data_to=res["data_to"],
                    **({"sun_estimated": True} if solar.estimated() else {}))
    tf._write_json(tf._path(tf.BALANCE_FILE), data)


def fit_once(store: pd.DataFrame, now: Optional[datetime] = None, fresh: bool = False) -> Dict[str, Any]:
    """Fit, check and save the second set and compare it with the ordinary one."""
    ts = pd.Timestamp(now or tf._now())
    g, fire_temp, kv_anchor = tf.window_grid(store, ts)
    res: Dict[str, Any] = {"ts": ts.isoformat(), "status": "rejected", "reasons": []}
    if len(g) < tdd.HORIZON + tdd.WARMUP + 50:
        res["reasons"].append("not enough data in store")
        return res
    end = g.index.max()
    val_from = end - pd.Timedelta(days=int(config.TWO_NODE_FIT_VALIDATION_DAYS))
    every = tf.stride(tf.window_days(ts))
    train = tdd.Windows(g, tdd.window_starts(g, g.index.min(), val_from - pd.Timedelta(hours=tdd.HORIZON * tn.STEP_H),
                                             every=every))
    val = tdd.Windows(g, tdd.window_starts(g, val_from, end))
    days = DayWindows(g, g.index.min(), val_from, DAY_EVERY)
    val_days = DayWindows(g, val_from, end, 3)
    heat, val_heat = HeatRows(g, train), HeatRows(g, val)
    res.update(data_from=g.index.min().isoformat(), data_to=end.isoformat(), n_train=len(train), n_val=len(val),
               n_days=len(days), n_val_days=len(val_days))
    if (len(train) < tf.MIN_TRAIN_WINDOWS or len(val) < tf.MIN_VAL_WINDOWS or len(days) < MIN_DAY_WINDOWS
            or len(val_days) < MIN_VAL_DAY_WINDOWS):
        res["reasons"].append("too few windows")
        return res

    def with_fire(p: tn.TwoNodeParams, balance: bool) -> tn.TwoNodeParams:
        if not fire_temp:
            return p
        from . import fireplace
        return fireplace.params(p, balance=balance)

    old = tf._read_json(tf._path(tf.BALANCE_FILE)) or {}
    own = tf.load_set(tf.BALANCE_FILE)
    first = own is None or fresh
    ordinary = with_fire(tf.load_set(tf.PARAMS_FILE) or tf.config_params(), False)
    current = with_fire(own, True) if own is not None else ordinary
    ref = solar.reference(g.index.min(), end)                          # 0.105.0
    ordinary, current = ordinary.with_sun_ref(ref), current.with_sun_ref(ref)
    fixed, _ = tf.fixed_params(g[g.index < val_from], train, fire_temp)
    prior = replace(current, kv=kv_anchor) if kv_anchor is not None and "kv" not in fixed else current
    fire = tdd.Windows(g, tdd.window_starts(g, g.index.min(), end, with_fireplace=True))
    extra = criteria(train, days, heat)

    def solve(base: tn.TwoNodeParams) -> tn.TwoNodeParams:
        return tdd.fit(train, base, fire, prior=prior, prior_weight=tf.PRIOR_WEIGHT, fixed=fixed, x0=prior, extra=extra)

    raw = solve(prior)
    names = [n for n in tdd.FIT_NAMES if n not in fixed]
    hits = tf.bound_hits(raw, names, fire, fixed)
    # kv, dpv, q0 as in the ordinary fit: at a bound or not told from zero = kept, the rest refitted
    keep: List[str] = [h for h in hits if h in tdd.NEW_PARAM_KEYS]
    if names:
        se = tdd.standard_errors(train, raw, names)
        keep += [n for n, e in se.items() if n in ("q0", "kv", "dpv", "uw") and n not in keep
                 and e > tf.WEAK_REL_SE * abs(getattr(raw, n))
                 and abs(getattr(raw, n) - getattr(prior, n)) < tf.WEAK_SIGNIFICANCE * e]
    if keep:
        fixed = set(fixed) | set(keep)
        raw = solve(prior)
        names = [n for n in tdd.FIT_NAMES if n not in fixed]
        hits = tf.bound_hits(raw, names, fire, fixed)
    if first:
        new = raw
    else:
        new, _ = tf.limit_step(raw, current, float(config.TWO_NODE_FIT_MAX_STEP),
                               free=("kv",) if kv_anchor is not None and "kv" not in fixed else ())
        new, share = tf.limit_curve(new, current)
        if share < 1.0:
            res["curve_step_share"] = round(share, 3)
    s_new, s_cur = scores(new, val, val_days, val_heat), scores(current, val, val_days, val_heat)
    reasons = res["reasons"]
    if hits:
        reasons.append(f"parameters at bounds: {hits}")
    taus = tdd.eigen_time_constants(new)
    if not new.valid() or not (0.3 <= taus[0] and taus[1] <= 500.0):
        reasons.append(f"implausible time constants {taus}")
    tol = FIRST_TOLERANCE if first else tf.VAL_TOLERANCE
    if s_new["mae_4h"] > s_cur["mae_4h"] * tol:
        reasons.append(f"validation MAE 4h worse ({s_new['mae_4h']:.4f} > {s_cur['mae_4h']:.4f})")
    better = [k for k in ("mae_24h", "heat_kw") if s_new[k] is not None and s_cur[k] is not None
              and s_new[k] < s_cur[k] * (1.0 - tf.MIN_GAIN)]
    if not better:
        reasons.append("no real improvement over a day or of the heat")
    g_val = g[g.index >= val_from - pd.Timedelta(hours=24)]
    if not reasons:
        s0 = tf.estimate_s0(g[g.index < val_from], new)
        if s0 is not None:
            new = replace(new, s0=s0)
        dist = tf.observer_disturbance(g_val, new)
        res["observer_dist_val_kw"] = None if dist is None else round(dist, 3)
        if dist is not None and abs(dist) > tf.MAX_DIST_KW:
            reasons.append(f"observer needs {dist:+.2f} kW unexplained heat on the validation days")
    if not reasons:
        res["status"] = "accepted"
    chosen = new if res["status"] == "accepted" else current
    res.update(first=first, better=better, new=s_new, current=s_cur, kept=sorted(set(keep)),
               params_new={k: round(getattr(chosen, k), 4) for k in tdd.PARAM_KEYS})
    if own is not None or res["status"] == "accepted":
        # the night's comparison: the set now valid against the ordinary one, both on the held-out days
        res["night"] = {"day": str(end.date()), "balance": s_new if res["status"] == "accepted" else s_cur,
                        "ordinary": scores(ordinary, val, val_days, val_heat)}
        _save(chosen, res, old, g_val, ts)
    LOGGER.info("Fit with the heat balance: %s %s", res["status"], "; ".join(reasons))
    return res


def comparison() -> Optional[Dict[str, Any]]:
    """Means over the last nights, both sets: ``{nights, balance: {...}, ordinary: {...}}``; None before
    the first set.  The heating curves are those of the last night."""
    nights = (tf._read_json(tf._path(tf.BALANCE_FILE)) or {}).get("nights") or []
    if not nights:
        return None
    out: Dict[str, Any] = {"nights": len(nights), "day": nights[-1]["day"]}
    for who in ("balance", "ordinary"):
        rows = [n[who] for n in nights]
        out[who] = {"u": rows[-1]["u"], "curve": rows[-1]["curve"]}
        for k in ("mae_4h", "mae_24h", "heat_kw"):
            vals = [r[k] for r in rows if r.get(k) is not None]
            out[who][k] = float(np.mean(vals)) if vals else None
    return out
