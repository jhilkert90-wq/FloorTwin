"""Controller C tunes itself (0.124.0, ``cascade_autotune``, under trial).

Controller C has three settings that nothing learned so far: gain, integral time and screed time.  Once a week the
nightly run replays the last weeks with every combination of ``KPS × TIS × SLABS`` and with the values in force:

* **house** – the learned two-node model; the heat it did not explain (:func:`prepare`) acts on the simulated room,
  controller C only knows what the observer had made of it by then;
* **heat pump** – the emulator :mod:`hpsim` (degree minutes, start, stop, smallest and largest heat) behind the
  same drive and safety chain as at runtime (``hpdrive``, ``controller.finalize``);
* **a screed that is not quite the learned one** (``PLANTS``) – so a setting that only suits the exact model loses.

:func:`costs` weighs distance to the target, time too cold, compressor starts and movement of the supply per day.
A combination replaces the values in force only when it is better on days it was not chosen on, by a share
(``MIN_GAIN``) and by more than the scatter between two-day blocks (``GAIN_Z``).

The result is learned while switched off, too; :func:`gains` hands it to the control only with the option on.
"""

from __future__ import annotations

import logging
import os
from dataclasses import dataclass, replace
from datetime import datetime
from typing import Any, Dict, List, Optional, Tuple

import numpy as np
import pandas as pd

from . import config, hpdelay, hpsim
from . import model as tn

LOGGER = logging.getLogger(__name__)

FILE = "controller_c.json"
KPS = (1.0, 2.0, 3.0, 4.0)
TIS = (0.0, 12.0, 24.0)              # 0 = no integral part
SLABS = (1.5, 2.5, 4.0, 6.0)
PLANTS = (0.75, 1.3)                 # screed capacity and resistance of the simulated house against the learned ones
DAYS = 28
MIN_DAYS = 7                         # days with floor heating (0.126.0, before 14: the owner wants a week to be enough)
CHOOSE_DAYS = 7
FOLDS = 4
MIN_GAIN = 0.05
GAIN_Z = 1.6
WARMUP_DAYS = 1
SMOOTH_STEPS = 19                    # the unexplained heat is a centred mean over about 3 h
NOISE_K = 0.01                       # room sensor
CALM_NOISE = 0.2                     # ... what of it is left in the observer's room (cascade_calm)
COLD_K = 0.1                         # further below the target than this counts twice more
W_COLD, W_START, W_MOVE = 2.0, 0.02, 0.0005      # K per K, K per start a day, K per K of supply movement a day

Gains = Tuple[float, float, float]
_CACHE: Dict[str, Any] = {}


# ---------------------------------------------------------------------------- the values in force
def options() -> Gains:
    """(gain, integral time [h], screed time [h]) from the options."""
    return (max(0.0, float(config.CASCADE_KP)), max(0.0, float(config.CASCADE_TI_HOURS)),
            max(0.5, float(config.CASCADE_SLAB_HOURS)))


def record() -> Optional[Dict[str, Any]]:
    """The last result, None before the first one (read again only when the file changed)."""
    from . import fit as tf
    path = tf._path(FILE)
    try:
        key = (path, os.stat(path).st_mtime_ns)
    except OSError:
        return None
    if _CACHE.get("key") != key:
        _CACHE.update(key=key, rec=tf._read_json(path))
    return _CACHE["rec"]


def tuned(rec: Optional[Dict[str, Any]]) -> Optional[Gains]:
    """The tuned values of ``rec``; none once the options they were found against have changed."""
    try:
        if rec and rec.get("values") and [round(v, 4) for v in options()] == rec.get("options"):
            kp, ti, slab = (float(v) for v in rec["values"])
            return kp, ti, max(0.5, slab)
    except (TypeError, ValueError):
        pass
    return None


def gains() -> Gains:
    """What controller C works with now."""
    return (tuned(record()) if config.CASCADE_AUTOTUNE else None) or options()


# ---------------------------------------------------------------------------- the replay
@dataclass
class Replay:
    """The recorded weeks as controller C and the simulated house need them, one value per 10 min."""
    ta: np.ndarray           # outdoor [°C]
    known: np.ndarray        # gains the model knows [kW]
    true: np.ndarray         # gains that explain the measured room [kW]
    dist: np.ndarray         # the observer's disturbance at that time and its slow part [kW]
    slow: np.ndarray
    fire: np.ndarray
    dhw: np.ndarray
    sink: np.ndarray         # heat the return valves take [kW]
    q_min: np.ndarray        # heat limits of the compressor, net of defrosts [kW]
    q_max: np.ndarray
    count: np.ndarray        # rows that count for the costs
    target: Any              # one value, or one per step
    gm: Optional[Dict[str, float]] = None        # the heat pump's degree minutes (hpsim.limits)
    warm: float = 0.0        # the compressor's warm-up before a start [min] (hpdelay)


def _column(g: pd.DataFrame, name: str) -> np.ndarray:
    return g[name].to_numpy(dtype=float) if name in g else np.full(len(g), np.nan)


def _filled(a: np.ndarray) -> np.ndarray:
    return pd.Series(a).interpolate(limit_direction="both").to_numpy(dtype=float)


def _heat_limits(ta: np.ndarray, p: tn.TwoNodeParams) -> Tuple[np.ndarray, np.ndarray]:
    from .planeval import _limits
    temps, back = np.unique(np.round(ta), return_inverse=True)
    lim = _limits([float(v) for v in temps]) or {}
    lo = lim.get("min_kw") or [float(config.HP_MIN_HEAT_KW)] * len(temps)
    hi = lim.get("max_kw") or [p.p_max] * len(temps)
    lo = np.asarray(lo, dtype=float)
    return lo[back], np.maximum(np.asarray(hi, dtype=float), lo + 0.1)[back]


def prepare(g: pd.DataFrame, p: tn.TwoNodeParams) -> Optional[Replay]:
    """The fit grid ``g`` (``fit.window_grid``) as a :class:`Replay`, None with too few usable rows."""
    from . import fit as tf
    from . import solar
    g = g.reindex(pd.date_range(g.index[0], g.index[-1], freq="10min"))
    obs = tf.observer_states(g, p)
    if obs is None or len(obs) < 144:
        return None
    obs = obs.reindex(g.index)
    room, ta, pv, sun, fire, dhw, valve, wind = (_column(g, c) for c in
                                                 ("RT", "AT", "PV", "sun", "fireplace", "dhw", "valve", "wind"))
    screed = obs["screed"].to_numpy(dtype=float)
    measured = np.isfinite(room) & np.isfinite(ta) & np.isfinite(screed)
    fire = np.nan_to_num(fire)
    t = np.array([v.timestamp() for v in g.index])
    ta = _filled(ta)
    known = np.asarray(tn.gains_kw(p, np.nan_to_num(pv) / 1000.0, np.nan_to_num(sun), fire, 0.0, tn.afternoon(t),
                                   season=np.array([solar.season(v) for v in t]) if p.sun_ref > 0 else 1.0), dtype=float)
    if p.lag_h > 0:
        known = known + tn.lag_gain(p, tn.lagged(ta, p.lag_h), ta)
    if p.uw > 0:
        known = known + tn.wind_gain(p, wind, _filled(room), ta)
    held = p.cr * np.diff(room) / tn.STEP_H - (screed[:-1] - room[:-1]) / p.r + p.u * (room[:-1] - ta[:-1])
    rest = pd.Series(np.append(held, np.nan) - known).rolling(SMOOTH_STEPS, center=True, min_periods=6).mean()
    heating = _column(g, "heating")
    heats = np.ones(len(g), dtype=bool) if np.isnan(heating).all() else heating > 0.5
    lo, hi = _heat_limits(ta, p)
    return Replay(ta=ta, known=known, true=known + np.nan_to_num(_filled(rest.to_numpy())),
                  dist=np.nan_to_num(_filled(obs["dist"].to_numpy())), slow=np.nan_to_num(_filled(obs["slow"].to_numpy())),
                  fire=fire, dhw=np.nan_to_num(dhw), sink=p.kv * np.nan_to_num(valve), q_min=lo, q_max=hi,
                  count=measured & heats & (fire <= 0.0), target=round(float(np.nanmedian(room)), 2))


WANTED_KW = 0.05            # less is no heat (cycle.PLAN_OFF_KW)


def after_dhw(begin: Optional[Dict[str, Any]] = None) -> bool:
    """``cascade_after_dhw`` works: it needs the heat pump's degree minutes, in a forecast also their value now."""
    return bool(config.CASCADE_AFTER_DHW and config.HP_START_ESTIMATE_ENTITY) and (begin is None or bool(begin.get("gm_known")))


def simulate(d: Replay, p: tn.TwoNodeParams, values: Gains, plant: float = 1.0,
             begin: Optional[Dict[str, Any]] = None) -> Dict[str, np.ndarray]:
    """Controller C with ``values`` in closed loop: room, screed, supply setpoint, heat and starts per step.

    ``begin`` (0.125.0): start from here instead of from rest – ``room``, ``screed``, ``hp`` (the emulator),
    ``state`` (controller C's), ``base`` (setpoint in force), ``heat`` (delivered now), ``precharge``
    (0.130.0: the planned hot water charge, ``start_h``, ``duration_h``, ``last_kw``)."""
    from . import controller, dhw, freqlimit, hpdrive
    from .observer import disturbance_profile
    n = len(d.ta)
    house = replace(p, cs=p.cs * plant, r=p.r * plant)
    ahead = max(1, int(round(2.0 * values[2] / tn.STEP_H)))
    cum = [np.concatenate([[0.0], np.cumsum(a)]) for a in (d.ta, d.known, d.sink)]
    stays = float(disturbance_profile(ahead).mean())
    window = int(round(controller.AFTER_DHW_H / tn.STEP_H))
    bounds = (float(config.CLAMP_MIN_ABS), float(config.CLAMP_MAX_ABS))
    capped = bool(config.HP_FREQ_LIMIT_ENABLED)
    target = np.broadcast_to(np.asarray(d.target, dtype=float), n)
    room = float(target[0])
    screed = max(room, tn.steady_state(house, room, d.ta[0], d.true[0])["slab"])
    hp, state, drive = hpsim.HeatPump(screed + 1.0, gm=d.gm, warm_min=d.warm), {}, {}      # type: ignore[var-annotated]
    base: Optional[float] = None
    heat = 0.0
    noise = np.random.default_rng(1).normal(0.0, NOISE_K, n)
    if config.CASCADE_CALM:                               # the observer's room carries little of the sensor's noise
        noise = noise * CALM_NOISE
    if begin:
        room, screed, hp = float(begin["room"]), float(begin["screed"]), begin["hp"]
        state = {k: v for k, v in (begin.get("state") or {}).items() if k in ("i", "ti", "pause_since")}
        if state.get("pause_since"):
            state["pause_since"] = float(state["pause_since"]) - float(begin.get("now") or 0.0)      # the replay starts at 0
        base, heat, noise = begin.get("base"), float(begin.get("heat") or 0.0), np.zeros(n)
    charge = dict((begin or {}).get("precharge") or {})
    leads = after_dhw(begin)                              # 0.132.0: the degree minutes are led during hot water
    charged, go_on_until = 0, -1                          # steps of the charge so far; the step up to which it goes on
    share = disturbance_profile(ahead + window + 1)

    def demand_soon(k: int, steps: int) -> bool:
        e = min(n, k + steps + ahead + 1)
        dist, slow = float(d.dist[k]), float(d.slow[k])
        slow = 0.0 if slow * dist <= 0 else slow if abs(slow) <= abs(dist) else dist
        return controller.demand_ahead(p, state, room + noise[k], screed, target[k:e], d.ta[k:e],
                                       d.known[k:e] + slow + (dist - slow) * share[:e - k], d.sink[k:e], start_h=0.0,
                                       window_h=steps * tn.STEP_H, values=values) >= WANTED_KW

    out = {k: np.zeros(n) for k in ("room", "screed", "setpoint", "heat", "starts")}
    for k in range(n):
        now, blocked, before, demand = k * 600.0, d.dhw[k] > 0.5, hp.starts, 0.0
        lo, hi = float(d.q_min[k]), float(d.q_max[k])
        if blocked:
            state["pause_since"] = None
            charged += 1
        else:
            if charged and leads:
                wanted = demand_soon(k, window)
                hp.after_hot_water(10 * charged, wanted, lo)
                go_on_until = k + window if wanted else -1
                base = hp.supply if wanted else base              # held at the supply once the target is reached
            charged = 0
            j = min(n, k + ahead)
            ta_ff, known, sink = ((c[j] - c[k]) / (j - k) for c in cum)
            dist, slow = float(d.dist[k]), float(d.slow[k])
            slow = 0.0 if slow * dist <= 0 else slow if abs(slow) <= abs(dist) else dist      # disturbance_series
            gain, boost = known + slow + (dist - slow) * stays, 0.0
            if charge:                                    # as cycle._dhw_precharge
                steady = float(tn.steady_state(p, float(target[k]), ta_ff, gain, sink)["power_kw"])
                boost = dhw.precharge_k(charge["start_h"] - k * tn.STEP_H, charge["duration_h"],
                                        dhw.precharge_kw(charge["last_kw"], steady), p.cs)
            c = controller.cascade(p, state, now, room + noise[k], float(target[k]), screed, ta_ff, gain,
                                   freeze=d.fire[k] > 0 or boost > 0, bounds=bounds, slab_boost=boost,
                                   sink_ff=sink, values=values)
            if c["off"] and k < go_on_until and demand_soon(k, go_on_until - k):
                controller.go_on(p, c, screed, lo)
            controller.calm_pause(p, c, state, now, room + noise[k], float(target[k]), screed, boost)
            if charge and boost <= 0:
                charge["last_kw"] = float(c["power_kw"] or 0.0)
            demand, est = float(c["power_kw"] or 0.0), hp.est()
            raw, info = hpdrive.drive(float(c["outlet_raw"]), demand, bool(c["off"]), supply=hp.supply, est=est,
                                      delivered_kw=heat, st=drive, now=now, min_heat_kw=lo, max_heat_kw=hi,
                                      freq_mode="cap" if capped else None,
                                      gm_target=freqlimit.gm_target(est, "cap") if capped else None)
            free = hpdrive.step_limit_free(info.get("phase"), raw, base, surplus=hpdrive.too_much(info),
                                           gm_down=bool(config.HP_GM_NO_STEP_LIMIT) and hpdrive.gm_pulled_down(info))
            base = float(controller.finalize(raw, None if free else base, bounds)["outlet"])
        heat = hp.minutes(10, hp.supply if base is None else base, screed, p.kw, lo, hi,
                          demand if capped else hi, blocked)
        out["room"][k], out["heat"][k], out["starts"][k] = room, heat, hp.starts - before      # state at the start
        out["screed"][k] = screed
        out["setpoint"][k] = hp.supply if base is None else base
        room, screed = (float(v) for v in tn.step(house, room, screed, d.ta[k], d.true[k], heat - d.sink[k]))
    out["end"] = np.array([room, screed])
    return out


def costs(d: Replay, runs: List[Dict[str, np.ndarray]]) -> Dict[str, np.ndarray]:
    """Per day (mean of ``runs``): the cost [K] and its parts; days with too few counted rows are NaN."""
    first, n = WARMUP_DAYS * 144, len(d.ta)
    days = (n - first) // 144
    cut = slice(first, first + days * 144)
    count = d.count[cut].reshape(days, 144)
    few = count.sum(axis=1) < 72
    parts: Dict[str, np.ndarray] = {k: np.zeros(days) for k in ("off_k", "cold_k", "starts", "move_k")}
    for r in runs:
        err = r["room"][cut].reshape(days, 144) - d.target
        rows = np.maximum(1, count.sum(axis=1))
        parts["off_k"] += (np.abs(err) * count).sum(axis=1) / rows / len(runs)
        parts["cold_k"] += (np.maximum(0.0, -err - COLD_K) * count).sum(axis=1) / rows / len(runs)
        parts["starts"] += r["starts"][cut].reshape(days, 144).sum(axis=1) / len(runs)
        moves = np.abs(np.diff(r["setpoint"], prepend=r["setpoint"][0]))
        parts["move_k"] += moves[cut].reshape(days, 144).sum(axis=1) / len(runs)
    for v in parts.values():
        v[few] = np.nan
    parts["cost"] = (parts["off_k"] + W_COLD * parts["cold_k"] + W_START * parts["starts"]
                     + W_MOVE * parts["move_k"])
    return parts


# ---------------------------------------------------------------------------- the choice
def _gain(a: np.ndarray, b: np.ndarray) -> Tuple[float, float]:
    """How much cheaper ``b`` is than ``a`` per day, and its standard error from two-day blocks."""
    d = a - b
    m = np.array([np.nanmean(d[i:i + 2]) for i in range(0, len(d), 2) if np.isfinite(d[i:i + 2]).any()])
    return float(np.nanmean(d)), float(m.std(ddof=1) / np.sqrt(len(m))) if len(m) > 1 else float("inf")


def choose(d: Replay, p: tn.TwoNodeParams, current: Gains) -> Dict[str, Any]:
    """Replay all combinations and compare the best one with ``current`` on days it was not chosen on."""
    grid = [current] + [v for v in ((kp, ti, s) for kp in KPS for ti in TIS for s in SLABS) if v != current]
    found = [costs(d, [simulate(d, p, v, f) for f in PLANTS]) for v in grid]
    cost = np.array([f["cost"] for f in found])
    good = np.isfinite(cost[0])
    if good.sum() < MIN_DAYS:
        return {"status": "few_data", "days": int(good.sum())}
    best = int(np.argmin(np.nanmean(cost, axis=1)))
    # held out: every period is judged with the combination that was best in the others
    held = np.full(cost.shape[1], np.nan)
    fold = np.arange(cost.shape[1]) * FOLDS // cost.shape[1]
    for f in range(FOLDS):
        if (good & (fold == f)).any() and (good & (fold != f)).any():
            pick = int(np.argmin(np.nanmean(cost[:, fold != f], axis=1)))
            held[fold == f] = cost[pick, fold == f]
    gain, se = _gain(cost[0], held)
    share = gain / max(1e-6, float(np.nanmean(cost[0])))
    why = ("same" if best == 0 else "small" if share < MIN_GAIN else "noise" if not gain >= GAIN_Z * se else "ok")

    def out(i: int) -> Dict[str, Any]:
        return {"values": [round(v, 4) for v in grid[i]],
                **{k: round(float(np.nanmean(v)), 4) for k, v in found[i].items()}}

    return {"status": "ok", "why": why, "days": int(good.sum()), "current": out(0), "best": out(best),
            "gain_share": round(share, 4), "gain": round(gain, 5), "gain_se": round(se, 5) if np.isfinite(se) else None}


def wanted() -> bool:
    """0.126.0: switched on without a result for the options in force – do not wait for the next night."""
    return bool(config.CASCADE_AUTOTUNE) and (record() or {}).get("options") != [round(v, 4) for v in options()]


def nightly(store: pd.DataFrame, now: Optional[datetime] = None) -> Dict[str, Any]:
    """Tune once in ``CHOOSE_DAYS`` days (at once after a change of the options); writes ``FILE``."""
    from . import fit as tf
    ts = pd.Timestamp(now or tf._now())
    path = tf._path(FILE)
    rec = tf._read_json(path) or {}
    opts = [round(v, 4) for v in options()]
    if rec.get("options") == opts and rec.get("at") and rec.get("status") == "ok" \
            and ts - pd.Timestamp(rec["at"]) < pd.Timedelta(days=CHOOSE_DAYS) - pd.Timedelta(hours=2):
        return {k: rec.get(k) for k in ("status", "why", "values", "at")}
    before = tuned(rec)
    p = tf.load_auto_params() or tf.config_params()
    g = tf.window_grid(store, ts)[0]
    g = g[g.index >= ts - pd.Timedelta(days=DAYS + WARMUP_DAYS)]
    from . import state as state_store
    d = prepare(g, p) if len(g) >= (MIN_DAYS + WARMUP_DAYS) * 144 else None
    if d is not None:
        saved = state_store.load()
        d.gm = hpsim.limits(saved.get("hp_gm"))
        d.warm = hpdelay.warm_up_min(saved.get("hp_delay")) if config.HP_DELAY_IN_PLAN else 0.0
    found = choose(d, p, before or options()) if d is not None else {"status": "few_data", "days": len(g) // 144}
    if found["status"] == "ok" and found["why"] == "ok":
        values: Optional[List[float]] = found["best"]["values"]
    else:
        values = None if before is None else [round(v, 4) for v in before]
    if values == opts:                                   # back at the options
        values = None
    out = {**found, "values": values, "options": opts, "at": ts.isoformat()}
    if values is not None:
        same = values == rec.get("values") and rec.get("since")
        out["since"] = rec["since"] if same else ts.isoformat()
    tf._write_json(path, out)
    LOGGER.info("Controller C tuning: %s (%s), values %s, options %s", out["status"], out.get("why"), values, opts)
    return out
