"""The screed as a heat storage: hourly LP planner (phase 1) – see plans/SCREED_STORAGE.md.

For the next ``storage_horizon_hours`` (blocks of one hour starting now) the
planner decides how much heat goes into the floor, split into a **grid** part
and a **PV** part, at the lowest electricity cost:

    min  Σ_h  price_h · Qg_h / COP_h  +  feed_in · Qpv_h / COP_h
         + comfort_weight · (K·h below target) + large penalty · (band violations)
         + smoothing · Σ_h |Q_h − Q_h−1|                         (no zig-zag, fewer starts)
         + TRACK_EUR_PER_KWH · Σ_h |Q_h − baseline_h|  (0.45.1: only hours without PV surplus, and
           only when both price offsets ≤ TRACK_BAND_K – then the night plan is controller C)
         + graduated deviation cost Σ_h f(|Q_h − baseline_h|), f convex piecewise linear (0.58.0:
           hours without PV surplus; small shifts are cheap, full power / off is expensive)

subject to (two-node model, linear in the heat; checked every 10 minutes)

* room ≥ target − ``price_expensive_offset_k``            (coast in expensive hours)
* room from the grid part alone ≤ target + ``price_cheap_offset_k``
* room from grid + PV ≤ target + ``pv_offset_k``          (only PV may charge higher)
  (upper limits are max(limit, baseline room): a room above them anyway – fireplace,
  sun – is no violation, and what controller C would do stays allowed)
* screed ≤ ``storage_max_screed_c``; supply = screed + Q/(η·ṁcp) ≤ ``clamp_max_abs``
* Qg + Qpv ≤ p_max;  Qpv ≤ COP · PV surplus (PV forecast − household)
* heat stored at the end ≥ the baseline's (no saving "on credit")

The baseline is controller C holding the target without storage (closed-loop
simulation); its cost with the same prices gives the expected saving.  Costs and
savings always cover the plan's first 24 h, also for a longer horizon, and the heat the
plan has stored more or less than the baseline at that point counts at the baseline's
mean cost per kWh (``stored_value``).  The COP
comes from the learned line at the forecast outdoor temperature and is lowered
by ``storage_cop_per_k`` per K of supply above the baseline: the electricity of an
hour is a convex function of its heat, modelled exactly with piecewise-linear
segments.  A screed charged above the baseline also raises the supply of the
ordinary heat in the following hours; that costs (linearised at the baseline
heat) ``k · Qb/COP · ΔTs`` per hour, and a screed below the baseline saves it.  The baseline (as hourly blocks) is always feasible, so the plan never
costs more than the baseline *including* the comfort term; a slightly negative
money saving means the plan spends a little to stay closer to the target than
the baseline does.
"""

from __future__ import annotations

import logging
import time
from datetime import datetime, timedelta
from typing import Any, Dict, List, Optional, Sequence, Tuple

import numpy as np

from . import config
from . import dfprofile
from . import model as tn
from .observer import rnd

LOGGER = logging.getLogger(__name__)
STEPS_PER_H = int(round(1.0 / tn.STEP_H))
VIOLATION_EUR_PER_KH = 5.0       # soft-constraint penalty (keeps the LP feasible)
TRACK_BAND_K = 0.05              # 0.45.1: both price offsets at most this = prices do not move the plan ...
TRACK_EUR_PER_KWH = 0.05         # ... then hours without PV surplus follow controller C's heat (per kWh off)
# 0.58.0: graduated cost of the deviation from controller C's heat in hours without PV surplus, as
# multiples of storage_deviation_cost_eur_per_kwh: up to 0.5 kW ×1, 0.5–1.5 kW ×3, above ×7.5.  A
# linear plan otherwise goes to its corners (full power in cheap hours, off in expensive ones).
DEV_TIERS = ((0.0, 1.0), (0.5, 3.0), (1.5, 7.5))
FLAT_PRICE_EUR_KWH = 0.30        # used for the grid when no prices are known


def flat_price() -> float:
    """0.90.0: the grid price when no hourly price is known – the fixed price option, else 0.30."""
    try:
        v = float(getattr(config, "FIXED_PRICE_EUR_KWH", 0.0) or 0.0)
    except (TypeError, ValueError):
        v = 0.0
    return v if v > 0 else FLAT_PRICE_EUR_KWH
VIOLATION_REPORT_KH = 0.01
HEAT_ON_KW = 0.05                # below this planned heat the heat pump is off (no supply to show)
EARLY_END_EUR = 0.10             # 0.131.0: what ending a decided pause early must be worth
TIE_START_EUR = 1e-4             # 0.131.0: of two equal starts the one that begins now
MILP_TIME_LIMIT_S = 8.0          # the on/off plan must be found within this time, else the LP is used
# 0.82.0: goals instead of weights (owner 2026-12-15: cost first, then few starts and long runs)
SOFT_START_EXTRA_KW = 0.2        # a run starts with at most the minimum heat + this
TIE_SMOOTH_EUR_PER_KW = 0.002    # goals: tiny tie-breaks against numerical zig-zag ...
TIE_CHANGE_EUR_PER_KWH = 0.003   # ... and against needless plan changes
STAGE_TIME_LIMIT_S = 4.0         # goals: time for each of the follow-up solves (starts, run hours)


def run_stats(heat: Sequence[float], running_now: Optional[bool], prefix: str) -> Dict[str, Any]:
    """Starts and longest run (hours) of an hourly heat profile."""
    on = [float(v) >= HEAT_ON_KW for v in heat]
    starts, run, longest, prev = 0, 0, 0, bool(running_now)
    for o in on:
        if o and not prev:
            starts += 1
        run = run + 1 if o else 0
        longest = max(longest, run)
        prev = o
    return {f"{prefix}_starts": starts, f"{prefix}_longest_run_h": longest}       # band violations below this (K·h) are numerical noise


def _responses(p: tn.TwoNodeParams, hours: int) -> tuple:
    """Room and screed response [K] per step to 1 kW of heat during hour h (zero start)."""
    n = hours * STEPS_PER_H
    unit = np.zeros((hours, n))
    for h in range(hours):
        unit[h, h * STEPS_PER_H:(h + 1) * STEPS_PER_H] = 1.0
    zeros = np.zeros((hours, n))
    tr, ts = tn.simulate(p, np.zeros(hours), np.zeros(hours), zeros, zeros, power=unit)
    return tr, ts                                    # shape (hours, steps)


def dear_hours_in(price: Sequence[float]) -> np.ndarray:
    """0.91.0: per hour, how many hours of its run of hours above the mean price have passed with
    it (1 in the first dear hour, 0 in an hour at or below the mean) – the room error of a wrong
    forecast grows over a dear stretch the plan cannot heat through cheaply."""
    pr = np.asarray(price, float)
    out = np.zeros(len(pr))
    if not len(pr):
        return out
    mean = float(np.mean(pr))
    for h in range(len(pr)):
        if pr[h] > mean + 1e-9:
            out[h] = 1.0 + (out[h - 1] if h else 0.0)
    return out


def hourly_means(values: np.ndarray, hours: int) -> np.ndarray:
    return np.asarray(values[:hours * STEPS_PER_H], dtype=float).reshape(hours, STEPS_PER_H).mean(axis=1)


SEGMENT_KW = 0.5                 # width of the piecewise-linear COP segments above the baseline heat


def _factor_at(q: float, marginal: Optional[Sequence[Sequence[float]]]) -> float:
    """Defrost cost factor of the heat piece at ``q`` (0.38.0; 1 = no extra cost)."""
    if not marginal:
        return 1.0
    for upto, f in marginal:
        if q <= float(upto) + 1e-9:
            return float(f)
    return float(marginal[-1][1])


PLAN_STEP_KW = 0.8      # 0.54.0: a jump of the planned heat above this gets an intermediate step
PLAN_STEP_MAX_AGE_S = 1200.0


def step_heat(q: float, prev: Optional[float], off_kw: float) -> Tuple[float, bool]:
    """Intermediate step (0.54.0, owner 2026-12-09): the plan is re-planned every cycle with hour 0
    = the next 60 min, so a power jump shows up as a jump of the current hour's heat.  When it
    differs from the heat applied in the previous cycle by more than ``PLAN_STEP_KW``, the middle
    is applied for this cycle (4 → 3 → 2.5 → 2 kW over 20–30 min).  Starts and stops (one side
    below ``off_kw``) stay direct; the next plan sees the real screed, so nothing is lost."""
    if prev is None or q < off_kw or float(prev) < off_kw or abs(q - float(prev)) <= PLAN_STEP_KW:
        return q, False
    return (q + float(prev)) / 2.0, True


FROST_BLEND_K = 1.0          # 0.62.0: defrost-profile COP fades into the COP line below FROST_MAX_C


def _segments(q_base: float, cop0: float, kw: float, p_max: float, cop_per_k: float,
              marginal: Optional[Sequence[Sequence[float]]] = None) -> List[tuple]:
    """(width kW, marginal kWh_el per kWh_th) of the convex electricity curve of one hour.

    el(Q) = Q / COP0 · (1 + k · max(0, Q − Qb) / kw): heat above the baseline needs a
    supply ≈ (Q − Qb)/kw higher, which costs ``storage_cop_per_k`` of COP per K.

    ``marginal`` (0.38.0, :func:`floortwin.dfprofile.marginal_factors`): ``[[q_upto, factor], …]``
    – the pieces are split at its breakpoints and each one's electricity is multiplied by the
    defrost cost factor (the top of the power range in wet frost weather).  Both factors are
    non-decreasing, so the curve stays convex.
    """
    qb = max(0.0, min(q_base, p_max))
    edges = [0.0]
    if qb > 0:
        edges.append(qb)
    q = qb
    while q < p_max - 1e-9:
        q = min(q + SEGMENT_KW, p_max)
        edges.append(q)
    if marginal:
        edges += [float(u) for u, _ in marginal if 1e-6 < float(u) < p_max - 1e-6]
        edges = sorted(set(round(e, 6) for e in edges))
    segs = []
    for a, b in zip(edges, edges[1:]):
        w = b - a
        if w <= 1e-9:
            continue
        mid = (a + b) / 2.0
        base = 1.0 / cop0 if b <= qb + 1e-9 else (1.0 + cop_per_k * (2.0 * mid - qb) / kw) / cop0
        segs.append((w, base * _factor_at(mid, marginal)))
    return segs


def _curve_segments(curve: Sequence[Sequence[float]], p_max: float) -> List[tuple]:
    """(width, kWh_el per kWh) pieces of a measured net-COP curve up to ``p_max`` (0.55.0)."""
    segs, prev = [], 0.0
    for upto, m in curve:
        b = min(float(upto), p_max)
        if b > prev + 1e-9:
            segs.append((b - prev, float(m)))
            prev = b
    if p_max > prev + 1e-9:
        segs.append((p_max - prev, float(curve[-1][1])))
    return segs


def _electricity(q: float, segs: List[tuple]) -> float:
    el, rest = 0.0, max(0.0, q)
    for w, m in segs:
        take = min(w, rest)
        el += take * m
        rest -= take
    return el


def _shared_electricity(q: float, segs: List[tuple], occ: float) -> float:
    """Electricity of ``q`` kWh of floor heat in an hour whose share ``occ`` is taken by hot water
    (0.96.2): the heat has to fit into the rest of the hour, so the power – and with it the piece of
    the cost curve – is higher.  Each piece holds only ``1 − occ`` of its width; heat beyond the last
    piece costs the last slope."""
    left = min(1.0, max(0.0, 1.0 - occ))
    cut = [(w * left, m) for w, m in segs]
    over = max(0.0, q - sum(w for w, _ in cut))
    return _electricity(q, cut) + (over * cut[-1][1] if cut else 0.0)


def hour_electricity(q: float, el_curve: Optional[Sequence[Sequence[float]]], cop: float) -> float:
    """Electricity of ``q`` kW heat for one hour: on the measured net-COP curve if there is one,
    else at a flat COP (0.82.0: the replay prices both runs like the plan does)."""
    if el_curve:
        return _electricity(q, _curve_segments(el_curve, max(float(q), float(el_curve[-1][0]))))
    return max(0.0, float(q)) / max(float(cop), 0.5)


def _keep_eur() -> float:
    from .dhw import KEEP_EUR
    return KEEP_EUR


def _share(a: float, b: float, h: int) -> float:
    """Share of the hour ``h`` between ``a`` and ``b`` [h]."""
    return max(0.0, min(b, h + 1.0) - max(a, float(h)))


def plan(p: tn.TwoNodeParams, *, room: float, screed: float, ta: np.ndarray, gain: np.ndarray,
         target: float, prices: Sequence[Optional[float]], pv_surplus_kw: Sequence[float],
         cop: Sequence[float], baseline_heat: np.ndarray,
         band: Optional[Dict[str, float]] = None, running_now: Optional[bool] = None,
         cop_per_k: Optional[Sequence[Optional[float]]] = None,
         heat_limits: Optional[Dict[str, Sequence[float]]] = None,
         prev_heat: Optional[Sequence[Optional[float]]] = None,
         run_hours_left: float = 0.0, dhw: Optional[Dict[str, Any]] = None,
         prices_q: Optional[Sequence[float]] = None, heat_now_kw: Optional[float] = None,
         start_hold: bool = False, target_shift: Optional[Sequence[float]] = None,
         ta_sigma_k: Optional[float] = None, valve: Optional[Sequence[float]] = None,
         start_delay_h: float = 0.0, runon_h: float = 0.0, runon_later_h: float = 0.0, pause_left_h: float = 0.0,
         fire_lift_k: float = 0.0) -> Dict[str, Any]:
    """Solve the storage plan.  ``ta``/``gain``/``baseline_heat`` are per 10-min step.

    ``band`` overrides the options for a what-if simulation (dashboard): keys
    ``expensive_k``, ``cheap_k``, ``pv_k``, ``comfort_weight``, ``smoothing``, ``start_cost``,
    ``min_run_hours``, ``min_heat_kw``.

    Since 0.20.0 every hour is "heat pump off" (0 kW) or "on" with at least ``hp_min_heat_kw``
    (the smallest stage really delivers that much); each start costs ``storage_start_cost_eur``
    and a started run lasts at least ``storage_min_run_hours``.  ``running_now`` (compressor
    running) means continuing costs no start.  ``cop_per_k`` (per hour, 0.22.0) is the learned
    relative COP loss per K of supply; hours without a value use ``storage_cop_per_k``.
    ``heat_limits`` (0.26.0, from the learned compressor profile at the forecast temperature):
    ``min_kw`` / ``max_kw`` per hour replace ``hp_min_heat_kw`` and the model's ``p_max`` (a
    ``min_heat_kw`` in ``band`` still overrides the minimum for the what-if simulation).  This makes the plan a MILP (HiGHS); if it finds no
    solution in time, the continuous LP of before is used (``solver: lp_fallback``).

    Plan stability (0.30.0): ``prev_heat`` is the previous plan shifted to this plan's hours; every
    kWh of deviation from it costs ``storage_plan_change_eur_per_kwh`` (full in the next
    ``CHANGE_FULL_H`` hours, fading to zero at ``CHANGE_ZERO_H``), so a new schedule must be clearly
    cheaper to replace the old one.  ``run_hours_left`` (compressor running for less than the
    minimum run) keeps the heat pump on for those hours – a not-yet-started start can still be
    withdrawn.

    Hot water (0.33.0): ``dhw`` from :func:`floortwin.dhw.prepare` – ``fixed_occ`` (share of each
    hour taken by a running / announced charge) and ``candidates`` (start, occupancy, electricity).
    Exactly one candidate is chosen (binary, a hard constraint: the charge is always planned); in an
    hour taken by DHW the floor gets only the rest of the hour (``Q ≤ p_max · (1 − occ)``) and a run
    may continue across it without a new start (``Q ≥ p_min · (on − occ)``).  0.34.0: a charge
    from standstill costs a compressor start (``U_j ≥ Z_j − on_before``), and a floor run that
    starts in or right after a DHW hour is no new start (the compressor already runs).

    Goals (0.82.0, ``storage_objective: goals``, the default): the cost is the electricity alone
    (smoothing, plan-change, deviation and start weights only as tiny tie-breaks).  Solved
    lexicographically: (1) cheapest plan C*; (2) fewest starts with cost ≤ C* + tolerance
    (``storage_cost_tolerance_pct``); (3) most run hours with that cost and those starts.
    Soft start (every objective): a run starts with at most the minimum heat + 0.2 kW and rises by
    at most ``storage_ramp_kw_per_h`` per hour (``heat_now_kw``: the running heat now, for hour 0);
    hours touched by hot water are exempt.  ``storage_objective: weights`` keeps the weights of
    before 0.82.0.

    ``start_hold`` (0.83.0): the heat pump is on in the first hour (comfort start, or a start already
    under way that may not be withdrawn – see :mod:`floortwin.comfortguard`).

    ``ta_sigma_k`` (0.91.0, :func:`floortwin.forecast.sigma_k`): with ``storage_reserve_k_per_k`` > 0
    the reserve of each hour grows by that × σ × the dear hours passed in its stretch
    (:func:`dear_hours_in`), so the plan enters a long dear stretch with a fuller screed (owner's 4.12.2026: forecast 1–3 K
    too warm, 12 h below the target, catching up at 0.83–1.03 €/kWh).

    ``valve`` (0.92.3, :func:`floortwin.forecast.valve_steps`): expected open share of the return
    valves per step.  ``kv · share`` leaves the screed in the free and the baseline run; the
    planned heat is what the heat pump delivers into the loop, as before.

    ``start_delay_h``, ``runon_h``, ``pause_left_h`` (0.131.0, :mod:`floortwin.hpdelay`, option ``hp_delay_in_plan``):
    a standing compressor gives no heat for so long after a start now (its share of the hours counts like hot water, but
    the start stays a start); after a stop, now or later, the compressor goes on at the smallest heat for ``runon_h``
    (``runon_later_h`` for the later ones; heat and electricity of the first hour of the pause on top of ``heat_kw``, reported as
    ``runon_kw``).  Every stop has to pay it: with the run-on on a stop now alone, stopping an hour later always looked cheaper; a pause that was decided lasts so much longer
    unless ending it is worth ``EARLY_END_EUR`` (the band's edge always is).

    ``fire_lift_k`` (0.141.0, ``forecast_course``): aim so much higher around a fire, band and comfort term alike.  The heat of
    a fire is the least certain of all gains, and the screed cools down meanwhile.  Not part of ``target_shift_k``.
    """
    band = band or {}

    def opt(key: str, default: float) -> float:
        v = band.get(key)
        return float(default if v is None else v)

    from scipy.optimize import linprog

    t0 = time.time()
    H = int(len(cop))
    n = H * STEPS_PER_H
    ta, gain = np.asarray(ta[:n], float), np.asarray(gain[:n], float)
    exp_k = max(0.0, opt("expensive_k", config.PRICE_EXPENSIVE_OFFSET_K))
    cheap_k = max(0.0, opt("cheap_k", config.PRICE_CHEAP_OFFSET_K))
    pv_k = opt("pv_k", config.PV_OFFSET_K)
    low = target - exp_k
    # 0.37.0: planning reserve above the lower edge (never more than the expensive offset)
    reserve = float(np.clip(opt("reserve_k", config.STORAGE_COMFORT_RESERVE_K), 0.0, exp_k))
    up_grid = target + cheap_k
    up_pv = target + max(pv_k, cheap_k, 0.0)
    # 0.84.0: weighted room mean – the band and the comfort term move per step with the shift of
    # the reference target (rooms.target_shift); since 0.95.5 the caller simulates the baseline heat
    # with the same shift, the heating curve keeps the plain target
    sh = np.zeros(n)
    if target_shift is not None and len(target_shift):
        ts_in = np.asarray(list(target_shift)[:n], float)
        sh = np.r_[ts_in, np.full(n - len(ts_in), ts_in[-1])]
    aim = sh + max(0.0, float(fire_lift_k))          # 0.141.0: what is planned for; ``sh`` alone is what gets reported as violated
    tgt_step = target + aim
    feed_in = float(config.FEED_IN_TARIFF_EUR_KWH)
    known = [float(v) for v in prices if v is not None]
    fill = float(np.mean(known)) if known else flat_price()
    plist = list(prices)[:H]
    price = np.array([float(v) if v is not None else fill for v in plist] + [fill] * max(0, H - len(plist)))
    surplus = np.clip(np.asarray(list(pv_surplus_kw)[:H] + [0.0] * max(0, H - len(pv_surplus_kw)), dtype=float),
                      0.0, None)
    # 0.91.0: more reserve before a long dear stretch, by the spread of the outdoor forecast error
    k_res = max(0.0, opt("reserve_k_per_k", config.STORAGE_RESERVE_K_PER_K))
    sigma = max(0.0, float(ta_sigma_k or 0.0))
    res_h = np.full(H, reserve)
    if k_res > 0 and sigma > 0:
        eff = np.where(surplus > 0.5, np.minimum(price, feed_in), price)
        res_h = np.clip(reserve + k_res * sigma * dear_hours_in(eff), reserve, max(exp_k, reserve))
    low_plan = low + np.repeat(res_h, STEPS_PER_H)
    cop0 = np.clip(np.asarray(cop, float), float(config.COP_MIN_VALUE), float(config.COP_MAX_VALUE))
    kw = p.kw if p.kw > 0 else 1.0
    k_fixed = max(0.0, float(config.STORAGE_COP_PER_K))
    learned = list(cop_per_k or [])[:H]
    k_cop = np.array([float(learned[h]) if h < len(learned) and learned[h] is not None else k_fixed
                      for h in range(H)])
    cop_loss_source = "learned" if any(v is not None for v in learned) else "option"
    max_screed = float(config.STORAGE_MAX_SCREED_C)
    clamp_max = float(config.CLAMP_MAX_ABS)
    dt = tn.STEP_H

    valve_a = None
    if valve is not None and float(getattr(p, "kv", 0.0) or 0.0) > 0.0:
        v = list(valve)[:n]
        valve_a = np.asarray(v + [0.0] * (n - len(v)), dtype=float)
    tr_free, ts_free = tn.simulate(p, room, screed, ta, gain, power=np.zeros(n), valve=valve_a)
    R, S = _responses(p, H)
    base_raw = hourly_means(np.asarray(baseline_heat[:n], float), H)
    lim = heat_limits or {}
    lim_min, lim_max = list(lim.get("min_kw") or [])[:H], list(lim.get("max_kw") or [])[:H]
    pmax_h = np.array([min(float(p.p_max), float(lim_max[h])) if h < len(lim_max) else float(p.p_max)
                       for h in range(H)])
    # 0.37.1: the compressor cannot give more than its learned maximum, whatever controller C asks
    # (before, the limit was lifted to C's demand: plan 5.9 kW at a 4.8-kW maximum, the drive wanted
    # 8.6 kW gross and wound its correction up).  The baseline is capped the same way, so it stays
    # exactly feasible for the LP.
    base_h = np.minimum(base_raw, pmax_h)
    baseline_capped_kwh = float(np.sum(base_raw - base_h))
    # baseline as hourly blocks (the planner's resolution) so it is exactly feasible for the LP
    trb, tsb = tn.simulate(p, room, screed, ta, gain, power=np.repeat(base_h, STEPS_PER_H), valve=valve_a)
    e_base_end = p.cr * trb[-1] + p.cs * tsb[-1]
    if band.get("min_heat_kw") is not None or not lim_min:
        pmin_h = np.full(H, opt("min_heat_kw", config.HP_MIN_HEAT_KW))
        limits_source = "option"
    else:
        pmin_h = np.array([float(lim_min[h]) if h < len(lim_min) else float(config.HP_MIN_HEAT_KW)
                           for h in range(H)])
        limits_source = "profile+defrost" if lim.get("defrost_factor_max") else "profile"
        if lim.get("freqlimit"):
            limits_source += "+freqlimit"
    pmin_h = np.clip(pmin_h, 0.0, pmax_h)
    # 0.38.0: defrost-dependent marginal cost (wet frost weather: the top of the power range
    # defrosts much more often, 60 → 70 Hz gave a marginal COP of ≈ 0.8 on the owner's NIBE)
    marg_all = list(lim.get("marginal") or [])[:H] if config.STORAGE_DEFROST_MARGINAL_COST else []
    marg_h = [marg_all[h] if h < len(marg_all) else None for h in range(H)]
    marginal_source = "defrost_profile" if any(marg_h) else "off" if not config.STORAGE_DEFROST_MARGINAL_COST else "none"
    # 0.55.0: in frost the electricity comes from the measured net COP per frequency (defrost
    # profile) – defrosts and the supply of that power included, so no COP line, defrost factor
    # or supply piece on top; cop0 becomes the curve's mean COP at the baseline heat
    elc_all = list(lim.get("el_curve") or [])[:H] if config.STORAGE_COP_FROM_DEFROST_PROFILE else []
    elc_h = [elc_all[h] if h < len(elc_all) and elc_all[h] else None for h in range(H)]
    cop_line = cop0.copy()
    try:
        ta_hourly = list(hourly_means(ta, H))
    except ValueError:
        ta_hourly = []
    for h in range(H):
        if elc_h[h]:
            qref = max(float(base_h[h]), float(elc_h[h][0][0]))
            cop0[h] = float(np.clip(qref / max(dfprofile.el_of(qref, elc_h[h]), 1e-9),
                                    float(config.COP_MIN_VALUE), float(config.COP_MAX_VALUE)))
            # 0.62.0: over the last FROST_BLEND_K below FROST_MAX_C the curve fades into the COP line
            # used above it – no step when the forecast crosses the frost limit
            t = float(ta_hourly[h]) if h < len(ta_hourly) and ta_hourly[h] is not None else None
            if t is not None and t > dfprofile.FROST_MAX_C - FROST_BLEND_K:
                w = min(1.0, (t - (dfprofile.FROST_MAX_C - FROST_BLEND_K)) / FROST_BLEND_K)
                want = (1.0 - w) * cop0[h] + w * float(cop_line[h])
                scale = cop0[h] / max(want, 1e-9)
                elc_h[h] = [[q, m * scale] for q, m in elc_h[h]]
                cop0[h] = want
    n_curve = sum(1 for v in elc_h if v)
    cop_source = "defrost_profile" if n_curve == H else ("mixed" if n_curve else "cop_line")
    segs = [_curve_segments(elc_h[h], float(pmax_h[h])) if elc_h[h] else
            _segments(base_h[h], cop0[h], kw, float(pmax_h[h]), float(k_cop[h]), marg_h[h]) for h in range(H)]
    seg_index = []                                       # (hour, width, marginal)
    for h in range(H):
        for w, m in segs[h]:
            seg_index.append((h, w, m))
    nS = len(seg_index)

    # variables: Qg[H], Qp[H], y[nS] (segments of Q = Qg + Qp), Epv[H] (PV electricity),
    #            slacks sLo, sG, sT, sS, d [n each], W[H−1] ≥ |Q_h − Q_h−1| (smoothing)
    iQg, iQp, iY, iE = 0, H, 2 * H, 2 * H + nS
    iLo = iE + H
    iG, iT, iS, iD = iLo + n, iLo + 2 * n, iLo + 3 * n, iLo + 4 * n
    iW = iLo + 5 * n
    nW = max(0, H - 1)
    iOn = iW + nW                                         # on/off per hour (binary)
    iSt = iOn + H                                         # start per hour (0..1)
    nv = iSt + H
    p_min = float(pmin_h[0]) if H else 0.0
    start_cost = max(0.0, opt("start_cost", config.STORAGE_START_COST_EUR))
    min_run = max(0, int(round(opt("min_run_hours", config.STORAGE_MIN_RUN_HOURS))))
    min_pause = max(0, int(round(opt("min_pause_hours", config.STORAGE_MIN_PAUSE_HOURS))))
    on_before = 1.0 if running_now else 0.0
    goals = str(band.get("objective") or config.STORAGE_OBJECTIVE) != "weights"
    tol = max(0.0, opt("tolerance_pct", config.STORAGE_COST_TOLERANCE_PCT)) / 100.0
    ramp = max(0.0, opt("ramp_kw", config.STORAGE_RAMP_KW_PER_H))
    if goals:
        start_cost = 0.0
        smooth, change = TIE_SMOOTH_EUR_PER_KW, TIE_CHANGE_EUR_PER_KWH
    else:
        smooth = max(0.0, opt("smoothing", config.STORAGE_SMOOTHING_EUR_PER_KW))
        change = max(0.0, opt("plan_change", config.STORAGE_PLAN_CHANGE_EUR_PER_KWH))
    prev = list(prev_heat or [])[:H]
    prev_h = np.array([float(prev[h]) if h < len(prev) and prev[h] is not None else np.nan for h in range(H)])
    w_change = np.where(np.isnan(prev_h), 0.0, change * change_weights(H))
    prev_h = np.nan_to_num(prev_h)
    iV = nv                                               # V[H] ≥ |Q_h − prev_h| (plan change)
    nv += H
    dhw = dhw or {}
    fixed_occ = np.array((list(dhw.get("fixed_occ") or []) + [0.0] * H)[:H], float)
    fixed_in = (fixed_occ > 1e-9).astype(float)
    delay = np.array([_share(0.0, 0.0 if running_now else float(start_delay_h or 0.0), h) for h in range(H)])
    if np.any(fixed_in):                                  # hot water: the compressor runs, the rest is not known
        delay, runon_h, pause_left_h = np.zeros(H), 0.0, 0.0
    tail = pmin_h * np.array([min(1.0, max(0.0, float((runon_h if h == 0 else runon_later_h) or 0.0))) for h in range(H)])      # kWh
    has_tail = bool(np.any(tail > 0))
    fixed_occ = np.minimum(1.0, fixed_occ + delay)        # Q ≤ p_max · (1 − share), Q ≥ p_min · (on − share)
    cands = list(dhw.get("candidates") or [])
    occ_c = np.array([(list(cd["occ"]) + [0.0] * H)[:H] for cd in cands], float).reshape(len(cands), H)
    iZ, nZ = nv, len(cands)                               # Z[nZ]: chosen DHW start (binary)
    nv += nZ
    iU = nv                                               # U[nZ]: DHW charge from standstill (start)
    nv += nZ
    # 0.45.1: owner 2026-12-06 – with the price offsets at ±0.01 K and only PV at +0.4 K the night plan
    # wanted 4.25 kW against controller C's 4.00 kW (the plan may ride up to C's own overshoot and
    # shifts heat by price there).  Hours without PV surplus then track the baseline heat; the weight
    # is above a price shift (Δprice / COP ≈ 0.03 €/kWh) and below what stored PV heat saves later.
    track = exp_k <= TRACK_BAND_K + 1e-9 and cheap_k <= TRACK_BAND_K + 1e-9
    track_h = [h for h in range(H) if track and surplus[h] <= 1e-6 and fixed_occ[h] <= 1e-9]
    iK = nv                                               # K[H] ≥ |Q_h − baseline_h| (tracked hours)
    nv += H
    # 0.58.0: graduated deviation cost – K2/K3 ≥ |Q_h − baseline_h| − 0.5 / 1.5 kW
    dev_eur = 0.0 if goals else max(0.0, opt("deviation_cost", config.STORAGE_DEVIATION_COST_EUR_PER_KWH))
    grad_h = [h for h in range(H) if dev_eur > 0 and surplus[h] <= 1e-6 and fixed_occ[h] <= 1e-9]
    iK2 = nv                                              # K2[H], K3[H]
    nv += 2 * H
    dhw_in = (occ_c > 1e-9).astype(float)                 # DHW touches hour h
    iX = nv                                               # 0.131.0: the decided pause ends early
    nv += 1
    iF = nv                                               # F[H] = on_h−1 − on_h: a pause begins, the compressor runs on
    nv += H
    c = np.zeros(nv)
    c[iX] = EARLY_END_EUR
    c[iV:iV + H] = w_change
    c[iK:iK + H] = [TRACK_EUR_PER_KWH if h in track_h else 0.0 for h in range(H)]
    for h in grad_h:
        w = [dev_eur * m for _, m in DEV_TIERS]
        c[iK + h] = max(c[iK + h], w[0])
        c[iK2 + h] = w[1] - w[0]
        c[iK2 + H + h] = w[2] - w[1]
    if nZ:
        from .dhw import KEEP_EUR as KEEP_START_EUR, candidate_cost
        for j, cd in enumerate(cands):
            c[iZ + j] = candidate_cost(cd, price, surplus, feed_in, prices_q)
            if cd.get("kept"):                            # 0.37.0: the start chosen before stays unless
                c[iZ + j] -= KEEP_START_EUR               # another one is clearly cheaper
    c[iU:iU + nZ] = start_cost
    for j, (h, w, m) in enumerate(seg_index):
        c[iY + j] = price[h] * m                          # all electricity at the grid price ...
    c[iE:iE + H] = feed_in - price                        # ... PV electricity replaces it by feed-in
    c[iLo:iLo + 4 * n] = VIOLATION_EUR_PER_KH * dt
    c[iD:iD + n] = max(0.0, opt("comfort_weight", config.STORAGE_COMFORT_WEIGHT)) * dt
    c[iW:iW + nW] = smooth
    c[iSt:iSt + H] = start_cost
    # Screed above the baseline raises the supply of the ordinary heat as well (0.15.1):
    # extra el_h ≈ k · Qb_h / COP0_h · mean ΔTs over hour h, linear in the heat.
    el_b0 = base_h / cop0
    pv_b0 = np.minimum(surplus, el_b0)
    eff_price = np.where(el_b0 > 1e-9, (price * (el_b0 - pv_b0) + feed_in * pv_b0) / np.maximum(el_b0, 1e-9), price)
    w_screed = k_cop * base_h / cop0                       # kWh el per K of screed per hour
    s_mean = S.reshape(H, H, STEPS_PER_H).mean(axis=2)     # [heat hour j, hour h] → mean screed response
    screed_cost = s_mean @ (eff_price * w_screed)          # € per kW of heat in hour j
    c[iQg:iQg + H] += screed_cost
    c[iQp:iQp + H] += screed_cost
    tail_el = tail / cop0
    c[iF:iF + H] = price * tail_el + screed_cost * tail

    def rows_for(qg=None, qp=None, slack=None, coef=-1.0):
        A = np.zeros((n, nv))
        if qg is not None:
            A[:, iQg:iQg + H] = qg
        if qp is not None:
            A[:, iQp:iQp + H] = qp
        if has_tail and (qg is not None or qp is not None):
            A[:, iF:iF + H] = (qg if qg is not None else qp) * tail
        if slack is not None:
            A[:, slack:slack + n] = coef * np.eye(n)
        return A

    Rt, St = R.T, S.T
    A_ub = [rows_for(-Rt, -Rt, iLo), rows_for(Rt, None, iG), rows_for(Rt, Rt, iT),
            rows_for(St, St, iS), rows_for(-Rt, -Rt, iD)]
    # Upper limits: the planned room may not get warmer than the band OR the baseline
    # (controller C), whichever is higher.  A room above the band anyway (fireplace,
    # sun) is no violation, and what C would do (e.g. pre-charging the screed while the
    # fire still burns) stays allowed – so the baseline is always feasible.
    b_ub = [tr_free - (low_plan + aim), np.maximum(up_grid + aim, trb) - tr_free,
            np.maximum(up_pv + aim, trb) - tr_free, np.maximum(max_screed, tsb) - ts_free, tr_free - tgt_step]
    extra_A, extra_b = [], []
    for h in range(H):
        # supply = screed + Q/kw ≤ clamp_max at the start AND the end of the hour (the screed
        # rises within it); never stricter than what the baseline itself needs
        ke = (h + 1) * STEPS_PER_H - 1
        ends = [(screed, np.zeros(H), screed) if h == 0 else
                (ts_free[h * STEPS_PER_H - 1], S[:, h * STEPS_PER_H - 1], tsb[h * STEPS_PER_H - 1]),
                (ts_free[ke], S[:, ke], tsb[ke])]
        for ts0, sens, ts_base in ends:
            r = np.zeros(nv)
            r[iQg:iQg + H] += sens; r[iQp:iQp + H] += sens
            r[iQg + h] += 1.0 / kw; r[iQp + h] += 1.0 / kw
            r[iF:iF + H] += sens * tail
            limit = max(clamp_max, ts_base + base_h[h] / kw)
            extra_A.append(r); extra_b.append(limit - ts0)
        r = np.zeros(nv)                                  # PV electricity ≤ electricity of the hour
        r[iE + h] = 1.0
        for j, (hh, w, m) in enumerate(seg_index):
            if hh == h:
                r[iY + j] = -m
        extra_A.append(r); extra_b.append(0.0)
        r = np.zeros(nv)                                  # PV heat ≤ COP0 · PV electricity
        r[iQp + h] = 1.0; r[iE + h] = -cop0[h]
        extra_A.append(r); extra_b.append(0.0)
    for h in range(1, H):                                 # ±(Q_h − Q_h−1) − W ≤ 0
        for sign in (1.0, -1.0):
            r = np.zeros(nv)
            r[iQg + h] = r[iQp + h] = sign
            r[iQg + h - 1] = r[iQp + h - 1] = -sign
            r[iW + h - 1] = -1.0
            extra_A.append(r); extra_b.append(0.0)
    for h in range(H):                                    # on/off, minimum heat, starts, minimum run
        r = np.zeros(nv)                                  # Q ≤ p_max · on
        r[iQg + h] = r[iQp + h] = 1.0; r[iOn + h] = -float(pmax_h[h])
        extra_A.append(r); extra_b.append(0.0)
        r = np.zeros(nv)                                  # Q ≥ p_min · (on − DHW share)
        r[iQg + h] = r[iQp + h] = -1.0; r[iOn + h] = float(pmin_h[h])
        r[iZ:iZ + nZ] = -float(pmin_h[h]) * occ_c[:, h]
        extra_A.append(r); extra_b.append(float(pmin_h[h]) * fixed_occ[h])
        if nZ or fixed_occ[h] > 0:                        # Q ≤ p_max · (1 − DHW share)
            r = np.zeros(nv)
            r[iQg + h] = r[iQp + h] = 1.0
            r[iZ:iZ + nZ] = float(pmax_h[h]) * (1.0 - delay[h]) * occ_c[:, h]
            extra_A.append(r); extra_b.append(float(pmax_h[h]) * max(0.0, 1.0 - fixed_occ[h]))
            # 0.96.2: the same cut for every piece of the cost curve (y_j ≤ width · (1 − DHW share)):
            # heat squeezed into the rest of the hour needs more power and must be priced as such
            if fixed_occ[h] > 1e-9 or np.any(occ_c[:, h] > 1e-9):
                for j, (hh, w, _) in enumerate(seg_index):
                    if hh == h:
                        r = np.zeros(nv)
                        r[iY + j] = 1.0
                        r[iZ:iZ + nZ] = w * (1.0 - delay[h]) * occ_c[:, h]
                        extra_A.append(r); extra_b.append(w * max(0.0, 1.0 - fixed_occ[h]))
        r = np.zeros(nv)                                  # start_h ≥ on_h − on_h−1 − DHW in h−1 / h
        r[iOn + h] = 1.0; r[iSt + h] = -1.0
        r[iZ:iZ + nZ] -= dhw_in[:, h]
        if h > 0:
            r[iOn + h - 1] = -1.0
            r[iZ:iZ + nZ] -= dhw_in[:, h - 1]
            extra_A.append(r); extra_b.append(min(1.0, fixed_in[h] + fixed_in[h - 1]))
        else:
            extra_A.append(r); extra_b.append(min(1.0, on_before + fixed_in[0]))
        for k in range(h + 1, min(H, h + min_run)):       # a run started at h lasts min_run hours
            r = np.zeros(nv)
            r[iSt + h] = 1.0; r[iOn + k] = -1.0
            extra_A.append(r); extra_b.append(0.0)
    for h in range(H):                                    # 0.110.0: a pause begun at h lasts min_pause hours
        for k in range(h + 1, min(H, h + min_pause)):     # on_h−1 − on_h + on_k ≤ 1, free around hot water
            r = np.zeros(nv)
            r[iOn + h] = -1.0; r[iOn + k] = 1.0
            r[iZ:iZ + nZ] = -np.max(dhw_in[:, h:k + 1], axis=1) if nZ else 0.0
            if h > 0:
                r[iOn + h - 1] = 1.0
            extra_A.append(r)
            extra_b.append(1.0 - (0.0 if h > 0 else on_before) + float(np.max(fixed_in[h:k + 1])))
    for h in range(min(H, int(np.ceil(max(0.0, float(pause_left_h or 0.0)) - 1.0 / 12.0)))):
        r = np.zeros(nv)                                  # 0.131.0: on during the decided pause = its early end, free after hot water
        r[iOn + h] = 1.0; r[iX] = -1.0
        r[iZ:iZ + nZ] = -np.max(dhw_in[:, :h + 1], axis=1) if nZ else 0.0
        extra_A.append(r); extra_b.append(0.0)
    for h in range(H if has_tail else 0):                 # F_h ≥ on_h−1 − on_h − DHW, F_h ≤ on_h−1, F_h ≤ 1 − on_h
        for a, b, z, rhs in ((1.0, -1.0, -1.0, 0.0), (-1.0, 0.0, 0.0, 0.0), (0.0, 1.0, 0.0, 1.0)):
            r = np.zeros(nv)
            r[iF + h] = -1.0 if a > 0 else 1.0
            r[iOn + h] += b
            if h > 0:
                r[iOn + h - 1] += a
            else:
                rhs -= a * on_before
            r[iZ:iZ + nZ] += z * dhw_in[:, h]
            extra_A.append(r); extra_b.append(rhs)
    if np.any(delay) and H > 1:                           # a start already begun and one an hour later cost the same: the first
        c[iOn] -= TIE_START_EUR
    ramp_A, ramp_b = [], []                               # 0.82.0: soft start (kept apart: may be relaxed)
    if ramp > 0:
        for h in range(H):
            # St is 0..1 and free of cost in the goals' first stage: tie it to a real start, or a
            # spurious "start" would lift the ramp limit (St ≤ on_h, St ≤ 1 − on_h−1)
            r = np.zeros(nv)
            r[iSt + h] = 1.0; r[iOn + h] = -1.0
            ramp_A.append(r); ramp_b.append(0.0)
            r = np.zeros(nv)
            r[iSt + h] = 1.0
            if h > 0:
                r[iOn + h - 1] = 1.0
                ramp_A.append(r); ramp_b.append(1.0)
            else:
                ramp_A.append(r); ramp_b.append(max(0.0, 1.0 - on_before))
            dhw_h = fixed_in[h] + (fixed_in[h - 1] if h > 0 else 0.0)
            room_kw = float(pmax_h[h] - pmin_h[h] - SOFT_START_EXTRA_KW)
            if room_kw > 0:                               # start hour: Q ≤ p_min + 0.2 (St = 1)
                r = np.zeros(nv)
                r[iQg + h] = r[iQp + h] = 1.0; r[iSt + h] = room_kw
                ramp_A.append(r); ramp_b.append(float(pmax_h[h]))
            if dhw_h > 0:                                 # a hot-water hour: the compressor runs anyway
                continue
            r = np.zeros(nv)                              # rise ≤ ramp (a start: from the minimum)
            r[iQg + h] = r[iQp + h] = 1.0
            r[iSt + h] = -(float(pmin_h[h]) + SOFT_START_EXTRA_KW)
            r[iZ:iZ + nZ] = -float(pmax_h[h]) * np.maximum(dhw_in[:, h], dhw_in[:, h - 1] if h > 0 else 0.0)
            if h > 0:
                r[iQg + h - 1] = r[iQp + h - 1] = -1.0
                ramp_A.append(r); ramp_b.append(ramp + float(pmin_h[h - 1] + SOFT_START_EXTRA_KW) * delay[h - 1])
            elif running_now and heat_now_kw is not None:
                # hour 0 is a mean over the next hour: a ramp from now reaches half of it on average
                ramp_A.append(r); ramp_b.append(max(float(heat_now_kw), float(pmin_h[0])) + ramp / 2.0)
    for j, cd in enumerate(cands):                        # U_j ≥ Z_j − on(before the charge)
        s0 = float(cd["start_h"])
        k0 = int(np.floor(s0 + 1e-9))
        prev_k = k0 if s0 - k0 > 1e-6 else k0 - 1         # the floor in the part of the hour before it
        variant = cd.get("variant")
        r = np.zeros(nv)
        r[iZ + j] = 1.0
        if variant == "cold":                             # 0.37.0: from standstill (with preheat): a start
            r[iU + j] = -1.0
            extra_A.append(r); extra_b.append(0.0)
            continue
        if variant != "warm":                             # warm: only while the compressor runs (U = 0)
            r[iU + j] = -1.0
        if prev_k >= 0:
            r[iOn + prev_k] = -1.0
            extra_A.append(r); extra_b.append(0.0)
        else:
            extra_A.append(r); extra_b.append(on_before)
    for h in range(H):                                    # V_h ≥ ±(Q_h − prev_h)
        if w_change[h] <= 0:
            continue
        for sign in (1.0, -1.0):
            r = np.zeros(nv)
            r[iQg + h] = r[iQp + h] = sign
            r[iV + h] = -1.0
            extra_A.append(r); extra_b.append(sign * prev_h[h])
    for h in grad_h:                                      # K2/K3 ≥ ±(Q_h − baseline_h) − tier
        for sign in (1.0, -1.0):
            for j, (kink, _) in enumerate(DEV_TIERS[1:]):
                r = np.zeros(nv)
                r[iQg + h] = r[iQp + h] = sign
                r[iK2 + j * H + h] = -1.0
                extra_A.append(r); extra_b.append(sign * float(base_h[h]) + kink)
    for h in sorted(set(track_h) | set(grad_h)):          # K_h ≥ ±(Q_h − baseline_h)
        for sign in (1.0, -1.0):
            r = np.zeros(nv)
            r[iQg + h] = r[iQp + h] = sign
            r[iK + h] = -1.0
            extra_A.append(r); extra_b.append(sign * float(base_h[h]))
    keep_on = int(np.ceil(max(0.0, float(run_hours_left)) - 1e-6)) if running_now else 0
    for h in range(min(H, keep_on)):                      # a young run lasts its minimum run (on_h ≥ 1)
        r = np.zeros(nv)
        r[iOn + h] = -1.0
        extra_A.append(r); extra_b.append(-1.0)
    if start_hold and H > 0:                              # 0.83.0: comfort start / start under way
        r = np.zeros(nv)
        r[iOn] = -1.0
        extra_A.append(r); extra_b.append(-1.0)
    r = np.zeros(nv)                                      # stored heat at the end ≥ baseline
    end = p.cr * R[:, -1] + p.cs * S[:, -1]
    r[iQg:iQg + H] = -end; r[iQp:iQp + H] = -end
    r[iF:iF + H] = -end * tail
    # the baseline does not know the DHW hours: the plan may end lower by the floor heat they take
    dhw_lost = float(np.sum(base_h * np.clip(fixed_occ, 0, 1))) + (
        float(np.max(occ_c @ base_h)) if nZ else 0.0)
    extra_A.append(r); extra_b.append(p.cr * tr_free[-1] + p.cs * ts_free[-1] - e_base_end + 1e-6 + dhw_lost)
    A = np.vstack(A_ub + [np.array(extra_A)])
    b = np.concatenate(b_ub + [np.array(extra_b)])
    A_eq = np.zeros((H, nv))                              # Σ segments = Qg + Qp
    for j, (h, w, m) in enumerate(seg_index):
        A_eq[h, iY + j] = 1.0
    for h in range(H):
        A_eq[h, iQg + h] = -1.0; A_eq[h, iQp + h] = -1.0
    bounds = ([(0.0, float(pmax_h[h])) for h in range(H)] * 2 + [(0.0, w) for _, w, _ in seg_index]
              + [(0.0, float(surplus[h])) for h in range(H)] + [(0.0, None)] * (5 * n + nW)
              + [(0.0, 1.0)] * (2 * H) + [(0.0, None)] * H + [(0.0, 1.0)] * (2 * nZ) + [(0.0, None)] * H
              + [(0.0, None)] * (2 * H) + [(0.0, 1.0)] * (1 + H))
    b_eq = np.zeros(H)
    if nZ:                                                # exactly one DHW start
        zrow = np.zeros((1, nv))
        zrow[0, iZ:iZ + nZ] = 1.0
        A_eq = np.vstack([A_eq, zrow])
        b_eq = np.concatenate([b_eq, [1.0]])
    solver = "milp"
    x = None
    stage_info: Dict[str, Any] = {}
    ramp_used = bool(ramp_A)
    A_all = np.vstack([A] + ([np.array(ramp_A)] if ramp_A else []))
    b_all = np.concatenate([b] + ([np.array(ramp_b)] if ramp_A else []))
    try:
        from scipy.optimize import Bounds, LinearConstraint, milp
        integrality = np.zeros(nv)
        integrality[iOn:iOn + H] = 1
        integrality[iZ:iZ + nZ] = 1
        lo, hi = np.array([bd[0] for bd in bounds], float), np.array([np.inf if bd[1] is None else bd[1]
                                                                       for bd in bounds], float)

        def solve(cc, extra=(), limit=MILP_TIME_LIMIT_S, AA=None, bb=None):
            cons = [LinearConstraint(A_all if AA is None else AA, -np.inf, b_all if bb is None else bb),
                    LinearConstraint(A_eq, b_eq, b_eq)] + list(extra)
            mres = milp(cc, integrality=integrality, bounds=Bounds(lo, hi), constraints=cons,
                        options={"time_limit": limit, "mip_rel_gap": 1e-3})
            return mres.x if mres.x is not None and mres.status in (0, 1) else None

        x = solve(c)
        if x is None and ramp_A:                          # the soft start made it infeasible: without it
            ramp_used = False
            A_all, b_all = A, b
            x = solve(c)
        if x is not None and goals:
            # 0.82.0: cost first, then fewest starts, then most run hours – each within the tolerance
            c_star = float(c @ x)
            # the calm plan may cost up to the tolerance more than the optimum, but never more than
            # heating without the store (controller C): "savings" stay ≥ the optimum's or ≥ 0
            c_eur = np.zeros(nv)
            c_eur[iY:iE + H] = c[iY:iE + H]
            c_eur[iQg:iQg + H] = screed_cost
            c_eur[iQp:iQp + H] = screed_cost
            el_b = np.array([_electricity(base_h[h], segs[h]) for h in range(H)])
            pv_b = np.minimum(surplus, el_b)
            gap = float(np.sum(price * (el_b - pv_b) + feed_in * pv_b)) - float(c_eur @ x)
            cap = c_star + min(abs(c_star) * tol, max(0.0, gap)) + 1e-4
            cost_cap = LinearConstraint(c.reshape(1, -1), -np.inf, cap)
            c2 = np.zeros(nv)
            c2[iSt:iSt + H] = 1.0
            c2[iU:iU + nZ] = 1.0
            hi[iX] = 1.0 if x[iX] > 1e-6 else 0.0         # fewer starts are no reason to end the pause early
            if nZ:                                        # 0.140.1: nor to move the hot water: its start stays the
                best = float(cands[int(np.argmax(x[iZ:iZ + nZ]))]["start_h"])        # cheapest one (price and PV)
                for j, cd in enumerate(cands):
                    if abs(float(cd["start_h"]) - best) > 1e-6:
                        hi[iZ + j] = hi[iU + j] = 0.0
            x2 = solve(c2 + 1e-4 * c, [cost_cap], STAGE_TIME_LIMIT_S)
            stage_info = {"cost_optimum_eur": round(c_star, 3), "tolerance_pct": round(tol * 100.0, 2)}
            if x2 is not None:
                x = x2
                n_st = float(np.sum(x2[iSt:iSt + H]) + np.sum(x2[iU:iU + nZ]))
                st_row = LinearConstraint(c2.reshape(1, -1), -np.inf, n_st + 1e-6)
                c3 = np.zeros(nv)
                c3[iOn:iOn + H] = -1.0
                x3 = solve(c3 + 1e-3 * c, [cost_cap, st_row], STAGE_TIME_LIMIT_S)
                if x3 is not None:
                    x = x3
                stage_info["stages"] = 3 if x3 is not None else 2
            else:
                stage_info["stages"] = 1
    except Exception:
        LOGGER.debug("Storage MILP failed", exc_info=True)
    if x is None:                                         # continuous plan without on/off (as before 0.20)
        solver = "lp_fallback"
        lp_bounds = bounds[:iOn] + [(0.0, 1.0)] * (2 * H) + [(0.0, None)] * H + [(0.0, 1.0)] * (2 * nZ) \
            + [(0.0, None)] * H + [(0.0, None)] * (2 * H) + [(0.0, 1.0)] * (1 + H)
        res = linprog(c, A_ub=A_all, b_ub=b_all, A_eq=A_eq, b_eq=b_eq, bounds=lp_bounds, method="highs")
        if res.status != 0 and ramp_A:
            ramp_used = False
            res = linprog(c, A_ub=A, b_ub=b, A_eq=A_eq, b_eq=b_eq, bounds=lp_bounds, method="highs")
        if res.status != 0:
            return {"status": "failed", "message": str(res.message)}
        x = res.x
    qg, qp, epv = x[iQg:iQg + H], x[iQp:iQp + H], x[iE:iE + H]
    q = qg + qp
    on0 = bool(x[iOn] > 0.5) if H else False
    runs_on = tail * x[iF:iF + H]                         # heat of the run-on per hour
    tr_plan = tr_free + Rt @ (q + runs_on)
    ts_plan = ts_free + St @ (q + runs_on)
    dts_mean = (ts_plan - tsb).reshape(H, STEPS_PER_H).mean(axis=1)
    occ_plan = fixed_occ + (occ_c[int(np.argmax(x[iZ:iZ + nZ]))] if nZ else 0.0)     # 0.96.2
    el = np.array([_shared_electricity(q[h], segs[h], occ_plan[h]) if occ_plan[h] > 1e-9 else
                   _electricity(q[h], segs[h]) for h in range(H)]) + w_screed * dts_mean
    el = np.maximum(el, 0.0)
    if has_tail:
        el = el + tail_el * x[iF:iF + H]
    el_pv = np.minimum(epv, el)
    el_grid = el - el_pv
    # report the PV/grid split from the PV electricity actually used (the LP split of Q is not
    # unique where the grid-band constraint does not bind)
    q_pv = np.minimum(q, el_pv * cop0) if np.any(el > 0) else np.zeros(H)
    qp, qg = q_pv, q - q_pv
    D = min(H, SAVINGS_H)                                  # 0.106.2: money always for the first 24 h
    plan_cost = float(np.sum((price * el_grid + feed_in * el_pv)[:D]))
    el_b = np.array([_electricity(base_h[h], segs[h]) for h in range(H)])    # same cost curve as the plan
    pv_b = np.minimum(surplus, el_b)
    base_cost = float(np.sum((price * (el_b - pv_b) + feed_in * pv_b)[:D]))
    # 0.106.2: heat stored after these hours against the baseline.  A 48-h plan charges for the
    # second day, a plan with a hot-water charge ends colder: neither is a loss or a saving
    d_end = D * STEPS_PER_H - 1
    stored_diff = float(p.cr * (tr_plan[d_end] - trb[d_end]) + p.cs * (ts_plan[d_end] - tsb[d_end]))
    stored_eur = stored_value(stored_diff, base_h[:D], base_cost, price[:D], cop0[:D])
    savings = base_cost - plan_cost + stored_eur
    # 0.75.0: heating along the heating curve – strictly by the outdoor temperature, no controller,
    # no storage, blind to sun, fire and PV gains – on the same electricity curve (COP by outdoor and
    # supply temperature); 0.90.0: its electricity is priced like the plan's (PV surplus share at the
    # feed-in tariff), as in the statistics
    # 0.132.1: an open return valve takes its heat from the curve's heat pump too, as from the plan's
    valve_h = np.zeros(H) if valve_a is None else float(p.kv) * hourly_means(valve_a, H)
    curve_q = np.array([curve_heat(p.u, p.q0, target, t, v) or 0.0 for t, v in zip(hourly_means(ta, H), valve_h)])
    el_c = np.array([_electricity(curve_q[h], segs[h])
                     + max(0.0, curve_q[h] - sum(w for w, _ in segs[h])) * (segs[h][-1][1] if segs[h] else 1.0 / 3.0)
                     for h in range(H)])           # heat beyond the plan's maximum at the last slope
    pv_c = np.minimum(surplus, el_c)
    curve_cost_v = float(np.sum((price * (el_c - pv_c) + feed_in * pv_c)[:D]))
    # 0.109.1: violated is the band itself; until then a plan that only used its planning reserve counted too
    below = np.maximum(0.0, low + sh - tr_plan)
    viol = float((np.sum(below) + np.sum(x[iG:iG + 3 * n])) * dt)
    reserve_used = float(np.sum(np.maximum(0.0, np.minimum(low_plan - low, low_plan + sh - tr_plan))) * dt)
    ts_start = np.concatenate([[screed], ts_plan[STEPS_PER_H - 1::STEPS_PER_H][:H - 1]])
    end_idx = np.arange(STEPS_PER_H - 1, n, STEPS_PER_H)
    dhw_out: Dict[str, Any] = {}
    if nZ or np.any(fixed_in):
        occ_tot = fixed_occ - delay
        el_dhw = np.array((list(dhw.get("fixed_el_kwh") or []) + [0.0] * H)[:H], float)
        dhw_cost = 0.0
        j = None
        fixed_heat = np.array((list(dhw.get("fixed_heat_occ") or fixed_occ) + [0.0] * H)[:H], float)
        heat_dhw = fixed_heat * float(dhw.get("fixed_rate_kw") or 0.0)     # 0.36.0: heat into the tank
        if nZ:
            j = int(np.argmax(x[iZ:iZ + nZ]))
            occ_tot = occ_tot + occ_c[j]
            dur = float(cands[j].get("charge_h") or cands[j].get("duration_h") or 0.0)
            h_occ = np.array((list(cands[j].get("heat_occ") or cands[j]["occ"]) + [0.0] * H)[:H], float)
            if dur > 0 and cands[j].get("heat_kwh") is not None:     # 0.37.0: no heat while preheating
                heat_dhw = heat_dhw + h_occ * float(cands[j]["heat_kwh"]) / dur
            el_dhw = el_dhw + np.array((list(cands[j]["el_kwh"]) + [0.0] * H)[:H], float)
            dhw_cost = float(c[iZ + j]) + (_keep_eur() if cands[j].get("kept") else 0.0)
        dhw_out = {"dhw_index": j, "dhw_start_h": cands[j]["start_h"] if j is not None else None,
                   "dhw_from_standstill": bool(j is not None and x[iU + j] > 0.5),
                   "dhw_preheat_h": cands[j].get("preheat_h") if j is not None else None,
                   "dhw_duration_h": cands[j]["duration_h"] if j is not None else None,
                   "dhw_occ": [rnd(v, 3) for v in occ_tot], "dhw_heat_kw": [rnd(v, 2) for v in heat_dhw], "dhw_el_kwh": [rnd(v, 3) for v in el_dhw],
                   "dhw_cost_eur": rnd(dhw_cost, 3)}
    return {
        **dhw_out,
        **({"start_now": on0, "start_delay_h": rnd(float(start_delay_h), 2), "start_delay_occ0": rnd(float(delay[0]), 3)}
           if np.any(delay) else {}),
        **({"runon_kw": [rnd(v, 2) for v in runs_on], "runon_kwh": rnd(float(runs_on[0]), 2)} if has_tail else {}),
        **({"pause_left_h": rnd(float(pause_left_h), 2), "pause_ended_early": bool(x[iX] > 0.5)} if pause_left_h else {}),
        "status": "ok" if viol < VIOLATION_REPORT_KH else "band_violated",
        "hours": H, "solve_ms": round((time.time() - t0) * 1000, 1),
        "heat_kw": [rnd(max(0.0, v)) for v in q], "heat_grid_kw": [rnd(max(0.0, v)) for v in qg],
        "heat_pv_kw": [rnd(max(0.0, v)) for v in qp],
        "el_grid_kwh": [rnd(v) for v in el_grid], "el_pv_kwh": [rnd(v) for v in el_pv],
        "price": [rnd(v, 4) for v in price], "pv_surplus_kw": [rnd(v) for v in surplus],
        "cop": [rnd(v, 2) for v in cop0], "cop_source": cop_source, "el_curve_hours": n_curve, "supply": [rnd(v, 1) for v in ts_start + q / kw],
        "room_end_of_hour": [rnd(tr_plan[i], 2) for i in end_idx],
        "screed_end_of_hour": [rnd(ts_plan[i], 2) for i in end_idx],
        "baseline_heat_kw": [rnd(v) for v in base_h],
        "baseline_room_end_of_hour": [rnd(trb[i], 2) for i in end_idx],
        "baseline_screed_end_of_hour": [rnd(tsb[i], 2) for i in end_idx],
        # expected supply per hour (mean screed of the hour + heat / kw); None = no heat (heat pump off)
        "supply_expected": [rnd(v, 1) if qq >= HEAT_ON_KW else None for v, qq in
                            zip(ts_plan.reshape(H, STEPS_PER_H).mean(axis=1) + q / kw, q)],
        "baseline_supply_expected": [rnd(v, 1) if qq >= HEAT_ON_KW else None for v, qq in
                                     zip(tsb.reshape(H, STEPS_PER_H).mean(axis=1) + base_h / kw, base_h)],
        "plan_cost_eur": round(plan_cost, 3), "baseline_cost_eur": round(base_cost, 3),
        "plan_cost_24h_eur": round(plan_cost, 3),          # 0.77.2: compared with a measured day
        "plan_starts_24h": run_stats(q[:24], running_now, "x")["x_starts"],
        "savings_eur": round(savings, 3),
        "savings_eur_per_day": round(savings * 24.0 / D, 3),
        "stored_diff_kwh": round(stored_diff, 2), "stored_diff_eur": round(stored_eur, 3),
        "curve_heat_kw": [rnd(v, 3) for v in curve_q], "curve_heat_kwh": round(float(np.sum(curve_q[:D])), 2),
        "curve_valve_kwh": round(float(np.sum(np.where(curve_q > 0, valve_h, 0.0)[:D])), 2),
        "curve_el_kwh": round(float(np.sum(el_c[:D])), 2), "curve_cost_eur": round(curve_cost_v, 3),
        "savings_vs_curve_eur": round(curve_cost_v - plan_cost, 3),
        "band_violation_kh": round(viol, 3), "below_band_k": round(float(np.max(below)), 3),
        "reserve_used_kh": round(reserve_used, 3), "track_c_hours": len(track_h),
        "deviation_cost_eur_per_kwh": rnd(dev_eur, 4), "deviation_cost_hours": len(grad_h),
        "deviation_from_c_kwh": rnd(float(np.sum(np.abs(q - base_h)))),
        "heat_changes_kw": rnd(float(np.sum(np.abs(np.diff(q))))),
        "baseline_heat_changes_kw": rnd(float(np.sum(np.abs(np.diff(base_h))))),
        "band": {"low": rnd(low, 2), "low_planned": rnd(low + reserve, 2), "reserve_k": rnd(reserve, 3),
                 "reserve_max_k": rnd(float(np.max(res_h)), 3), "fire_lift_k": rnd(max(0.0, float(fire_lift_k)), 3), "forecast_sigma_k": rnd(sigma, 2), "grid_high": rnd(up_grid, 2), "pv_high": rnd(up_pv, 2)},
        "target_shift_k": [rnd(v, 2) for v in hourly_means(sh, H)] if np.any(sh) else None,     # 0.84.0
        "cop_loss_per_k": [rnd(v, 4) for v in k_cop], "cop_loss_source": cop_loss_source,
        "solver": solver, "min_heat_kw": rnd(p_min, 2),
        "min_heat_kw_h": [rnd(v, 2) for v in pmin_h], "max_heat_kw_h": [rnd(v, 2) for v in pmax_h],
        "heat_limits_source": limits_source, "defrost_marginal_source": marginal_source,
        "defrost_marginal_max_h": [rnd(max(f for _, f in m), 2) if m else None for m in marg_h],
        "defrost_factor_min_h": list(lim.get("defrost_factor_min") or [])[:H],
        "defrost_factor_max_h": list(lim.get("defrost_factor_max") or [])[:H],
        "gross_max_heat_kw_h": [rnd(min(float(p.p_max), float(v)), 2) for v in (lim.get("gross_max_kw") or [])[:H]],
        "humidity": list(lim.get("humidity") or [])[:H], "outdoor": [rnd(v, 1) for v in hourly_means(ta, H)], "start_cost_eur": rnd(start_cost, 3),
        "min_run_hours": min_run, "min_pause_hours": min_pause, "running_now": bool(running_now), "start_hold": bool(start_hold),
        "objective": "goals" if goals else "weights", "ramp_kw_per_h": rnd(ramp, 2) if ramp_used else None,
        "soft_start_relaxed": bool(ramp_A) and not ramp_used, **stage_info,
        "plan_change_eur_per_kwh": rnd(change, 4), "run_hours_left": rnd(float(run_hours_left) if running_now else 0.0, 2),
        "plan_change_kwh": None if not prev else rnd(plan_change_kwh(q, prev, CHANGE_REPORT_H), 2),
        **run_stats(q, running_now, "plan"), **run_stats(base_h, running_now, "baseline"),
        "prices_known_hours": len(known),
        "baseline_capped_kwh": rnd(baseline_capped_kwh, 2),
    }


CHANGE_FULL_H = 3          # plan-change cost in full for the next hours ...
CHANGE_ZERO_H = 12         # ... fading to zero here: far hours follow new forecasts freely
CHANGE_REPORT_H = 6        # plan change reported over the next 6 h


def change_weights(H: int) -> np.ndarray:
    """Weight of the plan-change cost per hour (1 near, 0 far)."""
    h = np.arange(H, dtype=float)
    return np.clip((CHANGE_ZERO_H - h) / float(CHANGE_ZERO_H - CHANGE_FULL_H), 0.0, 1.0)


def shift_plan(prev_heat: Sequence[float], hours_elapsed: float, H: int) -> List[Optional[float]]:
    """The previous plan's hourly heat on this plan's hours (block h = [now+h, now+h+1)).

    Each new block takes the overlap-weighted mean of the old blocks; hours beyond the old plan are
    None (no cost there).
    """
    prev = [float(v or 0.0) for v in prev_heat]
    out: List[Optional[float]] = []
    for h in range(H):
        a, b = h + hours_elapsed, h + 1 + hours_elapsed
        if b > len(prev) + 1e-9 or a < -1e-9:
            out.append(None)
            continue
        tot = 0.0
        k = int(np.floor(a))
        while k < b - 1e-9 and k < len(prev):
            tot += prev[k] * (min(b, k + 1) - max(a, k))
            k += 1
        out.append(tot)
    return out


def plan_change_kwh(q: Sequence[float], prev: Sequence[Optional[float]], hours: int) -> float:
    """Σ |Q_h − prev_h| over the first ``hours`` hours that have a previous value."""
    return float(sum(abs(float(q[h]) - float(prev[h])) for h in range(min(hours, len(q), len(prev)))
                     if prev[h] is not None))


INPUTS_FILE = "plan_inputs.json"


def save_inputs(data: Dict[str, Any]) -> None:
    """Write the inputs of the current plan (atomic) for the dashboard simulation."""
    import json
    import os
    path = os.path.join(str(config.DATA_DIR), INPUTS_FILE)
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path + ".tmp", "w", encoding="utf-8") as fh:
            json.dump(data, fh)
        os.replace(path + ".tmp", path)
    except OSError:
        LOGGER.debug("Plan inputs not saved", exc_info=True)


def load_inputs() -> Optional[Dict[str, Any]]:
    import json
    import os
    try:
        with open(os.path.join(str(config.DATA_DIR), INPUTS_FILE), encoding="utf-8") as fh:
            return json.load(fh)
    except (OSError, ValueError):
        return None


def simulate(inputs: Dict[str, Any], band: Dict[str, float]) -> Dict[str, Any]:
    """Re-run the plan of ``inputs`` (saved by the control loop) with other band values."""
    from dataclasses import fields
    known = {f.name for f in fields(tn.TwoNodeParams)}
    p = tn.TwoNodeParams(**{k: float(v) for k, v in (inputs.get("params") or {}).items() if k in known})
    res = plan(p, room=float(inputs["room"]), screed=float(inputs["screed"]), ta=np.asarray(inputs["ta"]),
                gain=np.asarray(inputs["gain"]), target=float(inputs["target"]), prices=inputs["prices"],
                pv_surplus_kw=inputs["pv_surplus_kw"], cop=inputs["cop"],
                baseline_heat=np.asarray(inputs["baseline_heat"]), band=band,
                running_now=inputs.get("running_now"), cop_per_k=inputs.get("cop_per_k"),
                heat_limits=inputs.get("heat_limits"), prev_heat=inputs.get("prev_heat"),
                run_hours_left=float(inputs.get("run_hours_left") or 0.0), dhw=inputs.get("dhw"),
                prices_q=inputs.get("prices_q"), heat_now_kw=inputs.get("heat_now_kw"),
                start_hold=bool(inputs.get("start_hold")), target_shift=inputs.get("target_shift"),
                ta_sigma_k=inputs.get("ta_sigma_k"), valve=inputs.get("valve"),
                **{k: float(inputs.get(k) or 0.0) for k in ("start_delay_h", "runon_h", "runon_later_h", "pause_left_h", "fire_lift_k")})
    return res


def hourly_prices(now: datetime, hours: int) -> List[Optional[float]]:
    """Grid price per planning hour (block [now+h, now+h+1) → its clock hour)."""
    from .price import get_price_optimizer

    opt = get_price_optimizer()
    out: List[Optional[float]] = []
    for h in range(hours):
        # 0.39.0: mean of the quarters the block covers (before: the clock hour at its middle)
        try:
            out.append(opt.block_price(now + timedelta(hours=h), now + timedelta(hours=h + 1)))
        except Exception:
            out.append(None)
    return out


def quarter_prices(now: datetime, hours: int, block_prices: Sequence[Optional[float]]) -> List[float]:
    """Price per 15-min slot from ``now`` (0.39.0); slots beyond Tibber take their block's price
    (exchange forecast / pattern fill), unknown blocks the mean."""
    from .price import get_price_optimizer

    try:
        q = get_price_optimizer().quarter_prices(now, hours)
    except Exception:
        q = []
    known = [float(v) for v in block_prices if v is not None]
    fill = float(np.mean(known)) if known else flat_price()
    out = []
    for k in range(4 * hours):
        v = q[k] if k < len(q) else None
        if v is None:
            b = block_prices[k // 4] if k // 4 < len(block_prices) else None
            v = fill if b is None else b
        out.append(round(float(v), 5))
    return out


def hourly_pv_surplus_kw(states: Dict[str, Any], now: datetime, hours: int, pv_now_kw: float,
                         state: Optional[Dict[str, Any]] = None) -> List[float]:
    """PV forecast minus household consumption per planning hour [kW]; 0.95.0: the learned
    household per hour of day (``state``) and a home battery that fills first (``household``)."""
    from . import household
    house = household.hourly_kw(state, now, hours)
    surplus = [max(0.0, v - h) for v, h in zip(hourly_pv_kw(states, now, hours, pv_now_kw), house)]
    return household.after_battery(surplus, household.battery_room_kwh(states))


def hourly_pv_kw(states: Dict[str, Any], now: datetime, hours: int, pv_now_kw: float) -> List[float]:
    """0.76.1: electrical PV per planning hour [kW] – hour 0 the measurement, then the forecast."""
    from .forecast import _pv_series

    series = _pv_series(states)
    out = []
    if series:
        times = sorted(series)
        xs = np.array([t.timestamp() for t in times])
        ys = np.array([series[t] for t in times])
    for h in range(hours):
        if h == 0 or not series:
            pv_kw = pv_now_kw if h == 0 else 0.0
        else:
            mid = (now + timedelta(hours=h + 0.5)).timestamp()
            pv_kw = float(np.interp(mid, xs, ys, left=ys[0], right=0.0)) / 1000.0 if mid <= xs[-1] + 3600 else 0.0
        out.append(max(0.0, float(pv_kw or 0.0)))
    return out


def fire_saving(result: Dict[str, Any]) -> Dict[str, Any]:
    """0.73.1: what the planned fireplace heat saves – the heat the heat pump would otherwise give,
    turned into electricity at each hour's COP and priced at the hour's price.  The plan (and the
    baseline) already heat that much less, so this is contained in ``plan_cost_eur``, not on top.
    0.106.2: like the costs only the first 24 h."""
    fire = list(result.get("fire_kw") or [])[:SAVINGS_H]
    cop, price = list(result.get("cop") or []), list(result.get("price") or [])
    heat = el = eur = 0.0
    for h, f in enumerate(fire):
        if f is None or float(f) <= 0.0:
            continue
        c = cop[h] if h < len(cop) and cop[h] else None
        pr = price[h] if h < len(price) and price[h] is not None else None
        heat += float(f)
        if c is None or float(c) <= 0.0:
            continue
        e = float(f) / float(c)
        el += e
        eur += e * float(pr or 0.0)
    if heat <= 0.0:
        return {}
    return {"fire_heat_kwh": round(heat, 2), "fire_el_kwh": round(el, 2), "fire_saving_eur": round(eur, 3)}


SAVINGS_H = 24             # 0.106.2: costs and savings cover the plan's first 24 h, whatever its horizon


def stored_value(diff_kwh: float, base_heat: Sequence[float], base_cost: float, price: Sequence[float],
                 cop: Sequence[float]) -> float:
    """0.106.2: what the heat stored more (or less) than without the store is worth: the baseline's
    mean cost per kWh of heat; without baseline heat the mean of price ÷ COP. Never negative per kWh."""
    heat = float(np.sum(base_heat))
    if heat >= 1.0:
        per_kwh = base_cost / heat
    else:
        per_kwh = float(np.mean(np.asarray(price, float) / np.maximum(np.asarray(cop, float), 1.0)))
    return float(diff_kwh) * max(0.0, per_kwh)


def curve_heat(u: float, q0: float, target: float, outdoor: Optional[float], valve_kw: float = 0.0) -> Optional[float]:
    """0.75.0: the heat the heating curve gives by the outdoor temperature alone (no controller, no
    storage): the building's loss at the target minus the model's base gain, never below 0 – no
    sun, fireplace or PV.  ``valve_kw`` (0.132.1): what open return valves take out of the water
    (``kv · share``) while the curve heats; the plan, controller C and the measurement contain it."""
    if outdoor is None:
        return None
    q = float(u) * (float(target) - float(outdoor)) - float(q0)
    return q + max(0.0, float(valve_kw)) if q > 0.0 else 0.0


def curve_cost(result: Dict[str, Any], u: float, q0: float, target: float) -> Dict[str, Any]:
    """0.75.0: cost of heating along the heating curve over the plan's hours – heat ÷ the hour's
    COP (the measured hourly COP at that outdoor temperature, defrost included) × the hour's price.
    ``savings_vs_curve_eur`` = that cost − the plan's cost.  The plan itself computes it on its
    electricity curve (also the supply temperature); this simpler form is for rows logged before."""
    temps, cop, price = list(result.get("outdoor") or []), list(result.get("cop") or []), list(result.get("price") or [])
    n = len(result.get("heat_kw") or temps)
    heat_h: List[Optional[float]] = []
    heat = el = eur = 0.0
    priced = True
    for h in range(n):
        q = curve_heat(u, q0, target, temps[h] if h < len(temps) else None)
        heat_h.append(None if q is None else round(q, 3))
        if q is None:
            continue
        c = cop[h] if h < len(cop) and cop[h] else None
        if not c or float(c) <= 0:
            continue
        e = q / float(c)
        heat += q
        el += e
        pr = price[h] if h < len(price) else None
        if pr is None:
            priced = False
        else:
            eur += e * float(pr)
    if not any(v is not None for v in heat_h):
        return {}
    out: Dict[str, Any] = {"curve_heat_kw": heat_h, "curve_heat_kwh": round(heat, 2), "curve_el_kwh": round(el, 2)}
    if priced and price:
        out["curve_cost_eur"] = round(eur, 3)
        if result.get("plan_cost_eur") is not None:
            out["savings_vs_curve_eur"] = round(eur - float(result["plan_cost_eur"]), 3)
    return out


def _band_text(r: Dict[str, Any]) -> str:
    if r.get("status") == "band_violated":
        return "; band violated %.2f K·h, room up to %.2f K below it" % (r["band_violation_kh"], r.get("below_band_k") or 0.0)
    used = r.get("reserve_used_kh") or 0.0
    return "; planning reserve used %.2f K·h" % used if used >= VIOLATION_REPORT_KH else ""


def summary_line(r: Dict[str, Any]) -> str:
    if r.get("status") not in ("ok", "band_violated"):
        return f"Storage plan: {r.get('status')} ({r.get('message', '')})"
    heat = r["heat_kw"][:8]
    return ("Storage plan (%dh, %s ms): heat next hours %s kW (baseline %s), PV part %s kW; cost %.2f € vs %.2f € "
            "without storage → %+.2f €/day%s" % (r["hours"], r["solve_ms"], heat, r["baseline_heat_kw"][:8],
                                                r["heat_pv_kw"][:8], r["plan_cost_eur"], r["baseline_cost_eur"],
                                                r["savings_eur_per_day"], _band_text(r)))
