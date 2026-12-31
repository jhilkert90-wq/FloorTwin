"""Drive the NIBE through its degree minutes (GM) so that the wanted heat really arrives.

The NIBE does not deliver heat in proportion to "outlet − screed".  It integrates
degree minutes, GM += (supply − required supply) per minute, capped at +100:

* compressor off until GM ≤ ``gm_start`` (e.g. −200);
* then standard frequency, a medium step and finally maximum power the deeper
  the GM go – the depth of the GM sets the power;
* off again at GM > 0.

Controller C (or the storage plan) decides the wanted heat ``demand_kw`` and an
outlet from the planning model (screed + heat / kw).  This module adapts that
outlet to the heat pump (0.16.0):

* **no heat wanted:** while the compressor still runs, C's deep "no heat" outlet
  (screed − ``off_margin_k``) lets the GM rise quickly above 0 so it stops; once
  it stands, the outlet goes just below the *measured* supply
  (``hp_off_below_supply_k``), so the GM rise slowly instead of by several GM
  per minute – the next start does not have to work off a mountain of GM;
* **heat wanted, compressor off:** the start is planned.  The allowed delay is
  ``hp_start_max_delay_min`` (longer for demands below ``hp_min_heat_kw``: these
  wait and then run a block at minimum power).  With the start-estimate sensor
  the outlet is set so the GM reach ``gm_start`` in time:
  supply + (GM now − GM start) / remaining minutes.  Without the sensor the
  outlet rises with the heat not delivered since the demand started;
* **compressor running:** the heat actually delivered (interval mean) is
  compared with the wanted heat; the shortfall is integrated into an outlet
  correction (``hp_heat_feedback_k_per_kwh``), so a shortfall raises the
  required supply (deeper GM, higher stage) and a surplus lowers it.  The heat
  pump is not steered towards GM 0 – it gets as much as the house needs.
"""

from __future__ import annotations

import math
from typing import Any, Dict, Optional

from . import config, heatwindow

RUNNING_KW = 0.3            # measured heat above this = compressor running (without the sensor)
MIN_REMAINING_MIN = 10.0    # never plan a start sooner than this (one cycle)
CORR_MIN_K, CORR_MAX_K = -4.0, 6.0
RUN_FLOOR_BELOW_K = 0.5     # running and heat wanted: setpoint at least supply − this (GM rise slowly) ...
RUN_NEAR_STOP_GM = -60.0    # ... and at the supply once the GM come this close to the stop (0)
RUN_STOP_MARGIN_GM = 30.0   # 0.26.1: deep GM may rise faster – the stop (GM 0, less this margin) ...
RUN_MIN_TO_STOP_MIN = 60.0  # ... must stay at least this many minutes away
RUN_FLOOR_MAX_BELOW_K = 6.0
DEFROST_FREEZE_AFTER_MIN = 10.0   # 0.26.2: feedback frozen only during and just after the defrost signal
FEEDBACK_P_K_PER_KW = 0.7   # 0.26.1: proportional part of the delivered-heat feedback (stage changes)
NO_SENSOR_BASE_K = 1.0      # without the sensor: start push above the supply ...
NO_SENSOR_K_PER_KWH = 1.0   # ... plus this per kWh of heat not delivered


def _num(v: Any) -> Optional[float]:
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    return f if math.isfinite(f) else None


def gm_limits(attrs: Optional[Dict[str, Any]] = None) -> Dict[str, Optional[float]]:
    """Degree minutes at which the compressor starts and stops and how far below the start they end
    (0.125.0): the heat pump's own values (attributes ``gm_start``, ``gm_stop``,
    ``gm_aux_start_difference`` of ``hp_start_estimate_entity``) first, then the options.  ``start`` is
    None while neither knows it."""
    a = attrs or {}
    start, stop, aux = (_num(a.get(k)) for k in ("gm_start", "gm_stop", "gm_aux_start_difference"))
    if start is not None and start >= 0.0:
        start = None                                      # 0 = not read yet, above it a cooling value
    if start is None and float(config.HP_GM_START) < 0.0:
        start = float(config.HP_GM_START)
    if stop is None:
        stop = float(config.HP_GM_STOP)
    if start is not None and stop <= start:
        stop = 0.0                                        # cannot be: the heat pump would never run
    if aux is None or aux < 10.0:
        aux = float(config.HP_GM_AUX_START_DIFFERENCE)
    return {"start": start, "stop": stop, "aux": aux}


def aux_difference(est: Optional[Dict[str, Any]]) -> float:
    """The aux heat's start difference: from the sensor, else the option."""
    v = (est or {}).get("gm_aux")
    return float(config.HP_GM_AUX_START_DIFFERENCE) if v is None else float(v)


def read_start_estimate(states: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """State and attributes of ``hp_start_estimate_entity`` (e.g. sensor.wp_minuten_bis_start_heizen)."""
    entity = str(config.HP_START_ESTIMATE_ENTITY or "")
    st = states.get(entity) if entity and states else None
    if not st:
        return None
    a = st.get("attributes") or {}
    known = _num(a.get("gm_now")) is not None or _num(a.get("gm_start")) is not None
    gm = gm_limits(a) if known else {}
    out = {
        "minutes_to_start": _num(st.get("state")),
        "status": str(a.get("status") or "").lower() or None,
        "gm_now": _num(a.get("gm_now")),
        "gm_start": gm.get("start"),
        "gm_stop": gm.get("stop"),
        "gm_aux": gm.get("aux"),
        "supply": _num(a.get("supply_actual_c")),
        "required_supply": _num(a.get("required_supply_c")),
        "expected_runtime_min": _num(a.get("expected_runtime_min")),
    }
    return out if any(v is not None for v in out.values()) else None


def is_running(est: Optional[Dict[str, Any]], delivered_kw: Optional[float], defrost: bool = False) -> bool:
    """Compressor running?  An explicit status of the start-estimate sensor wins; otherwise the
    measured heat.  During a defrost (0.26.4) the heat is negative while the compressor runs in
    reverse: the run goes on afterwards without a start, so it counts as running – before, every
    plan made during a defrost started a fresh run lasting ``storage_min_run_hours``."""
    if est and est.get("status") in ("running", "heating", "on"):
        return True
    if est and est.get("status") in ("waiting", "off", "idle", "stopped"):
        return False
    if defrost:
        return True
    return delivered_kw is not None and delivered_kw >= RUNNING_KW


def minutes_to_start(est: Optional[Dict[str, Any]], supply: Optional[float], setpoint: float) -> Optional[float]:
    """Minutes until the GM reach ``gm_start`` at ``setpoint`` (None = unknown, inf = never)."""
    if not est or est.get("gm_now") is None or est.get("gm_start") is None or supply is None:
        return None
    gap = est["gm_now"] - est["gm_start"]
    if gap <= 0:
        return 0.0
    rate = setpoint - supply                    # GM fall by this per minute
    return gap / rate if rate > 1e-6 else math.inf


SURPLUS_KW = 0.3            # running: delivered this much above the wanted heat = "too much"


def step_limit_free(phase: Optional[str], raw: float, base: Optional[float], surplus: bool = False,
                    gm_down: bool = False) -> bool:
    """The step limit is not applied where the new setpoint only steers the degree minutes the
    wanted way (0.19.2): start push up while waiting, stopping down while the compressor runs,
    soft off up towards the supply while it stands, and (0.26.3) down while the compressor runs
    and delivers too much – a lower setpoint only brings the stage down; the run floor still
    keeps it from stopping.

    ``gm_down`` (0.110.0, ``hp_gm_no_step_limit``): the compressor runs and the degree minutes stand above
    their target – up without the limit, or the setpoint stays below the supply and they rise further
    (owner 2026-12-24 06:35: 27.1 instead of 32.9 °C at 29.1 °C supply, GM −204 → −179)."""
    if base is None:
        return False
    return ((phase == "waiting_for_start" and raw > base) or (phase == "stopping" and raw < base)
            or (phase == "running" and gm_down and raw > base)
            or (phase == "off" and raw > base) or (phase == "running" and surplus and raw < base))


GM_FLOOR_HOLD_K = 2.0      # at the GM floor: setpoint at most this far above the supply (owner: 2 K)
GM_FLOOR_NEAR = 10.0       # GM within this of gm_start − aux start difference = highest stage


def at_gm_floor(est: Optional[Dict[str, Any]]) -> bool:
    """The GM stand at the heat pump's floor (gm_start − ``hp_gm_aux_start_difference``)."""
    if not est or est.get("gm_now") is None or est.get("gm_start") is None:
        return False
    floor = float(est["gm_start"]) - aux_difference(est)
    return float(est["gm_now"]) <= floor + GM_FLOOR_NEAR


def gm_pulled_down(info: Dict[str, Any]) -> bool:
    """Drive info: the setpoint pulls the degree minutes of the running compressor down to their target."""
    return info.get("phase") == "running" and bool(info.get("freq_mode")) and (info.get("gm_push_k") or 0.0) > 0.0


def too_much(info: Dict[str, Any]) -> bool:
    """Drive info: running and delivering clearly more than wanted."""
    d, w = info.get("delivered_kw"), info.get("demand_kw")
    return info.get("phase") == "running" and d is not None and w is not None and d > w + SURPLUS_KW


DHW_GM_BELOW = 20.0        # 0.37.0: during hot water the GM are steered to gm_start − this ...
DHW_GM_FLOOR_MARGIN = 50.0  # ... but at least this far above the floor (gm_start − aux start difference)
DHW_GM_MIN = 15.0          # the GM gap is closed in about this many minutes ...
DHW_GM_MAX_K = 10.0        # ... with the setpoint at most this far from the measured supply
DHW_GM_DEADBAND = 10.0     # GM this close to the target: setpoint = supply (hold)


def dhw_gm_target(gm_start: float, aux: float) -> Dict[str, float]:
    """GM to reach during hot water: just below gm_start, safely above the heat pump's floor."""
    floor = float(gm_start) - float(aux)
    return {"target": max(float(gm_start) - DHW_GM_BELOW, floor + DHW_GM_FLOOR_MARGIN), "floor": floor}


def dhw_gm_push(gap: float) -> float:
    """Setpoint above the measured supply [K] that brings the GM to the target, ``gap`` = GM − target."""
    return 0.0 if abs(gap) < DHW_GM_DEADBAND else min(DHW_GM_MAX_K, max(-DHW_GM_MAX_K, gap / DHW_GM_MIN))


GM_TARGET_BAND = 10.0      # 0.44.0: GM within this of the target = hold (setpoint at the supply)
GM_TARGET_MIN = 20.0       # reach the target in about this many minutes ...
GM_PUSH_MIN_K, GM_PUSH_MAX_K = 0.5, 6.0   # ... with a push of at least / at most this
GM_LAG_TARGET_MIN = 8.0    # 0.61.2: compressor lagging the cap – reach the target in about this many minutes
GM_LAG_PUSH_MIN_K = 1.5    # ... with a push of at least this, and no hold band above the target
GM_RISE_MAX_K = 3.0        # 0.55.2: 20–25 Hz range – the GM rise to the shallow target this fast at most


def gm_steer(supply: float, gm_now: float, target: float, mode: Optional[str] = None,
             lagging: bool = False) -> tuple:
    """(setpoint, push K) that moves the degree minutes to ``target`` (0.44.0, frequency limit).

    GM fall by (setpoint − supply) per minute: above the target the setpoint goes up to
    ``GM_PUSH_MAX_K`` above the supply (the target in about ``GM_TARGET_MIN`` minutes), within
    ``GM_TARGET_BAND`` it stays at the supply (GM hold), below the target it goes just below the
    supply so the GM rise slowly – never towards the stop at once.

    ``lagging`` (0.61.2, cap mode): the compressor stays below the cap – the GM go to the target in
    about ``GM_LAG_TARGET_MIN`` minutes with at least ``GM_LAG_PUSH_MIN_K`` and no hold band above
    it (the NIBE reaches its highest stage only deep in the GM; owner 2026-12-10)."""
    gap = gm_now - target
    if lagging and mode == "cap" and gap > 0:
        push = min(GM_PUSH_MAX_K, max(GM_LAG_PUSH_MIN_K, gap / GM_LAG_TARGET_MIN))
    elif gap > GM_TARGET_BAND:
        push = min(GM_PUSH_MAX_K, max(GM_PUSH_MIN_K, gap / GM_TARGET_MIN))
    elif gap < -GM_TARGET_BAND and mode == "low":
        # 0.55.2: the 20–25 Hz range only works at its shallow GM – at 0.5 K the GM rose 0.8 GM/min,
        # 70 GM took 1.5 h (owner 2026-12-09); now in about GM_TARGET_MIN, never deeper than 3 K
        push = -min(GM_RISE_MAX_K, max(RUN_FLOOR_BELOW_K, -gap / GM_TARGET_MIN))
    elif gap < -GM_TARGET_BAND:
        push = -RUN_FLOOR_BELOW_K
    else:
        push = 0.0
    return supply + push, push


def drive(raw: float, demand_kw: float, off: bool, *, supply: Optional[float],
          est: Optional[Dict[str, Any]], delivered_kw: Optional[float], st: Dict[str, Any],
          now: float, frozen: bool = False, plan_heat_kw: Optional[list] = None,
          plan_min_kw: Optional[list] = None, min_heat_kw: Optional[float] = None,
          max_heat_kw: Optional[float] = None, freq_mode: Optional[str] = None,
          gm_target: Optional[float] = None, freq_lagging: bool = False,
          push_to: Optional[float] = None, setpoint: Optional[float] = None) -> tuple:
    """(adapted outlet, info).  ``st`` is persisted (correction, waiting time).

    ``plan_heat_kw`` (storage plan executed, hourly blocks from now): the start is due at the
    latest at the first planned hour with at least ``hp_min_heat_kw`` (0.19.2) – not only after
    the delay that the small heat of the current hour would allow.  ``plan_min_kw`` (0.26.0) is
    the plan's minimum heat per hour (from the compressor profile); it replaces ``hp_min_heat_kw``
    for that test.  ``min_heat_kw`` (0.26.3) is the smallest continuous heat now (from the
    compressor profile at the current outdoor temperature); it replaces ``hp_min_heat_kw``.
    ``max_heat_kw`` (0.37.1) is the compressor's largest continuous heat now (profile, gross): a
    demand above it is cut to it, and while the GM stand at the heat pump's floor (highest stage)
    the correction is not raised – more heat is not possible, a growing correction only wound up
    (owner 2026-12-04: +3.7 K, setpoint 38 °C clamped to 35 °C).

    ``freq_mode`` (0.44.0, compressor frequency limit in use: "cap" or "smallest") with
    ``gm_target``: while the compressor runs, the published frequency cap sets the power, so the
    delivered-heat feedback is off and the setpoint only steers the degree minutes to ``gm_target``
    (:func:`gm_steer`).  ``freq_lagging`` (0.61.2): the compressor stays below the cap – the
    GM are pulled to the target faster (:func:`gm_steer` ``lagging``).  ``push_to`` (0.83.0, comfort
    start): while the compressor stands, the setpoint is at least this value.  ``setpoint`` (0.115.0, calm control
    per heating window): the setpoint in force – it stays while the degree minutes keep near their target.
    """
    last_t = st.get("t")
    dt_h = min(0.5, max(0.0, (now - float(last_t)) / 3600.0)) if last_t else 0.0
    st["t"] = float(now)
    running = is_running(est, delivered_kw)
    supply = supply if supply is not None else (est or {}).get("supply")
    info: Dict[str, Any] = {"running": running, "demand_kw": round(demand_kw, 3),
                            "delivered_kw": None if delivered_kw is None else round(delivered_kw, 3),
                            "sensor": bool(est)}
    if est:
        info.update(gm_now=est.get("gm_now"), gm_start=est.get("gm_start"),
                    minutes_to_start_sensor=est.get("minutes_to_start"))
    if frozen:                                   # grace / outside hours: keep the state, change nothing
        info["phase"] = "frozen"
        return raw, info

    if off or demand_kw <= 0.0:
        st.update(corr=0.0, wait_since=None, deficit_kwh=0.0, last_demand_kw=0.0)
        info["phase"] = "off"
        if supply is None or running:
            # no measured supply, or the compressor still runs: C's deep "no heat" value, so the
            # GM rise quickly above 0 and the compressor stops (a soft value would keep it running)
            info["phase"] = "stopping" if running else "off"
            return raw, info
        # compressor off: just below the water temperature, so the GM rise slowly instead of
        # running up to +100 – the next start does not have to work off a mountain of GM
        out = supply - max(0.0, float(config.HP_OFF_BELOW_SUPPLY_K))
        info["off_outlet"] = round(out, 2)
        return out, info

    if max_heat_kw is not None and max_heat_kw > 0 and demand_kw > max_heat_kw:
        info["demand_capped_from_kw"] = round(demand_kw, 3)
        demand_kw = float(max_heat_kw)
        info["demand_kw"] = round(demand_kw, 3)
    st["last_demand_kw"] = float(demand_kw)
    if running and freq_mode and supply is not None and gm_target is not None \
            and (est or {}).get("gm_now") is not None:
        st.update(wait_since=None, deficit_kwh=0.0, corr=0.0)
        out, push = gm_steer(supply, float(est["gm_now"]), float(gm_target), mode=freq_mode,
                             lagging=freq_lagging)
        if not freq_lagging and heatwindow.keep_setpoint(setpoint, supply, float(est["gm_now"]), float(gm_target), freq_mode):
            out, push = float(setpoint), float(setpoint) - supply
            info["setpoint_kept"] = True
        info.update(phase="running", correction_k=0.0, feedback_p_k=0.0, freq_mode=freq_mode,
                    gm_target=round(float(gm_target)), gm_push_k=round(push, 2),
                    gm_lagging=bool(freq_lagging))
        return out, info
    if running:
        st.update(wait_since=None, deficit_kwh=0.0)
        corr_prev = corr = float(st.get("corr") or 0.0)
        prop = 0.0
        ev = st.get("defrost") or {}
        fend = ev.get("flag_end")
        if ev.get("open") and (fend is None or now - float(fend) < 60.0 * DEFROST_FREEZE_AFTER_MIN):
            # the interval still holds the defrost's negative heat (or the fixed recovery programme);
            # 0.26.2: no longer frozen for the whole balance (up to defrost_recovery_grace_minutes) –
            # the recovery ran in stage 3 at 6.6 kW for a wanted 4.4 kW and nothing corrected it
            info["defrost_balance_open"] = True
        elif delivered_kw is not None:
            k = max(0.0, float(config.HP_HEAT_FEEDBACK_K_PER_KWH))
            corr = min(CORR_MAX_K, max(CORR_MIN_K, corr + k * (demand_kw - delivered_kw) * dt_h))
            if corr > corr_prev and at_gm_floor(est):
                corr = corr_prev                      # highest stage already: no wind-up
                info["at_gm_floor"] = True
            if k > 0:
                # 0.26.1: a proportional part reacts at once to a stage that delivers far too much
                # or too little (owner 2026-12-02: after a defrost the GM stood at −349 = stage 3,
                # 6.5 kW for a wanted 3.8 kW, and the integral alone needed hours)
                prop = min(CORR_MAX_K, max(CORR_MIN_K, FEEDBACK_P_K_PER_KW * (demand_kw - delivered_kw)))
        out = raw + corr + prop
        if supply is not None and at_gm_floor(est) and out > supply + GM_FLOOR_HOLD_K:
            # 0.37.2: at the GM floor the heat pump already runs its highest stage; a setpoint just above
            # the supply keeps it there, more only parks the setpoint at the clamp (owner 2026-12-04:
            # 35 °C for hours with a correction wound up before 0.37.1).  The correction unwinds to it.
            out = supply + GM_FLOOR_HOLD_K
            corr = min(corr, max(0.0, out - raw - prop))
            info["at_gm_floor"] = True
        # 0.20.0: while heat is wanted, never steer the GM up to the stop (owner, 2026-12-02: the
        # smallest stage delivered 2.05 kW for a wanted 1.4 kW, the feedback lowered the setpoint
        # to 24.7 °C at 27.5 °C supply and the compressor stopped – and restarted 50 min later).
        # Keep the setpoint just below the supply (GM rise slowly), at the supply near the stop.
        if supply is not None and demand_kw > 0.0:
            gm = (est or {}).get("gm_now")
            stop = float((est or {}).get("gm_stop") or 0.0)
            near_stop = gm is not None and gm > stop + RUN_NEAR_STOP_GM
            below = RUN_FLOOR_BELOW_K
            if gm is not None and not near_stop:
                # deep GM (a high stage after a defrost or DHW): the GM may rise faster, as long as the
                # stop stays RUN_MIN_TO_STOP_MIN away – the stage comes down instead of in hours
                below = min(RUN_FLOOR_MAX_BELOW_K, max(below, (stop - gm - RUN_STOP_MARGIN_GM) / RUN_MIN_TO_STOP_MIN))
            floor = supply if near_stop else supply - below
            if out < floor:
                out = floor
                # anti-windup: the correction stops here – it is never raised by the floor (0.26.1:
                # raising it to floor − model outlet left +3 K behind when the planned heat rose again)
                corr = min(corr_prev, max(corr, floor - raw - prop))
                info["run_floor"] = "at_supply" if near_stop else "below_supply"
                info["run_floor_below_k"] = 0.0 if near_stop else round(below, 2)
        st["corr"] = corr
        info.update(phase="running", correction_k=round(corr, 3), feedback_p_k=round(prop, 3))
        return out, info

    # compressor off, heat wanted: plan the start
    st["corr"] = 0.0
    if st.get("wait_since") is None:
        st["wait_since"] = float(now)
        st["deficit_kwh"] = 0.0
    if delivered_kw is not None:
        st["deficit_kwh"] = float(st.get("deficit_kwh") or 0.0) + demand_kw * dt_h
    else:
        # 0.56.0: without a heat measurement a running compressor looks like "off" forever –
        # no growing deficit (it would push the setpoint to clamp_max), only the fixed push
        st["deficit_kwh"] = 0.0
        info["heat_unknown"] = True
    waited = (now - float(st["wait_since"])) / 60.0
    p_min = max(0.1, float(min_heat_kw if min_heat_kw is not None else config.HP_MIN_HEAT_KW))
    info["min_heat_kw"] = round(p_min, 2)
    allowed = max(0.0, float(config.HP_START_MAX_DELAY_MIN)) * max(1.0, p_min / max(demand_kw, 1e-3))
    remaining = max(MIN_REMAINING_MIN, allowed - waited)
    plan_due = None
    if plan_heat_kw:
        mins = list(plan_min_kw or [])

        def due(h, q):
            m = float(mins[h]) if h < len(mins) and mins[h] is not None else p_min
            return float(q) >= max(0.1, m) - 1e-6
        hour = next((h for h, q in enumerate(plan_heat_kw) if due(h, q)), None)
        if hour is not None and hour > 0:            # hour 0 ≥ p_min: the normal delay applies
            plan_due = 60.0 * hour
            remaining = max(MIN_REMAINING_MIN, min(remaining, plan_due))
    info.update(phase="waiting_for_start", waited_min=round(waited, 1), allowed_delay_min=round(allowed, 1),
                deficit_kwh=round(st["deficit_kwh"], 3), plan_due_min=plan_due, remaining_min=round(remaining, 1))
    if supply is None:
        return raw, info
    gm = minutes_to_start(est, supply, raw)
    if gm is not None:
        gap = max(0.0, est["gm_now"] - est["gm_start"])
        start_sp = supply + gap / remaining
        info["minutes_to_start_at_c"] = None if math.isinf(gm) else round(gm, 1)
    else:
        start_sp = supply + NO_SENSOR_BASE_K + NO_SENSOR_K_PER_KWH * st["deficit_kwh"]
        if plan_due is not None and remaining <= 60.0:   # plan needs real heat within the hour
            start_sp = max(start_sp, supply + 3.0)
    out = max(raw, start_sp)
    if push_to is not None:
        # 0.83.0 comfort start: the room is about to leave the band – the degree minutes fall as fast
        # as the heat pump allows (setpoint at the maximum) until the compressor runs
        out = max(out, float(push_to))
        info["comfort_start"] = True
    m_out = minutes_to_start(est, supply, out)
    info.update(start_outlet=round(start_sp, 2),
                minutes_to_start=None if m_out is None or math.isinf(m_out) else round(m_out, 1))
    return out, info


# ---------------------------------------------------------------------------
# Defrost as a ± energy balance (0.16.1)
# ---------------------------------------------------------------------------
def defrost_update(st: Dict[str, Any], now: float, defrost_on: bool, energies: Optional[Dict[str, Any]],
                   dt_h: float, day: str) -> Dict[str, Any]:
    """Book the interval that just ended into the defrost event (call every cycle, also while blocked).

    The event opens with the defrost signal and books the signed heat into the floor (positive
    before/after, negative while the heat pump takes heat from the floor) against the heat that
    was wanted when the defrost began: balance = Σ delivered − wanted · t.  It closes once the
    signal is off and the recovery has repaid the defrost (balance ≥ 0), or at the latest
    ``defrost_recovery_grace_minutes`` after the signal.  A remaining deficit is only reported
    (statistics): it is NOT booked into the outlet (0.18.1), because the observer already sees
    the heat taken from the screed and controller C asks for more on its own – booking it again
    counted it twice and raised the supply by up to 2.3 K in a humid night.  A new defrost while
    the event is open continues the same balance.  Returns the event info for the log.
    """
    ev = st.setdefault("defrost", {"open": False})
    stats = st.setdefault("defrost_day", {})
    if stats.get("date") != day:
        stats.clear()
        stats.update(date=day, count=0, taken_kwh=0.0, returned_kwh=0.0, rest_kwh=0.0)
    if defrost_on and not ev.get("open"):
        ev.clear()
        ev.update(open=True, start=float(now), flag_end=None, wanted_kw=float(st.get("last_demand_kw") or 0.0),
                  balance_kwh=0.0, taken_kwh=0.0, returned_kwh=0.0, defrosts=1)
        stats["count"] = int(stats.get("count") or 0) + 1
    elif defrost_on and ev.get("open") and ev.get("flag_end") is not None:
        ev["flag_end"] = None                         # next defrost before the balance closed: continue
        ev["defrosts"] = int(ev.get("defrosts") or 1) + 1
        stats["count"] = int(stats.get("count") or 0) + 1
    if not ev.get("open"):
        return {"open": False}
    if energies and dt_h > 0:
        known = float(energies.get("heat_known_hours") or 0.0)
        scale = dt_h / known if known > 0 else 0.0     # unknown minutes take the known mean
        pos = float(energies.get("heat_pos_kwh") or 0.0) * scale
        neg = float(energies.get("heat_neg_kwh") or 0.0) * scale
        # 0.37.2: the wanted heat follows a lower demand (capped at the compressor maximum), so a balance
        # opened with an unreachable demand can still close
        ev["wanted_kw"] = min(float(ev.get("wanted_kw") or 0.0), float(st.get("last_demand_kw") or 0.0)) \
            if st.get("last_demand_kw") is not None else float(ev.get("wanted_kw") or 0.0)
        ev["balance_kwh"] += pos + neg - float(ev.get("wanted_kw") or 0.0) * dt_h
        ev["taken_kwh"] += -neg
        ev["returned_kwh"] += pos
        stats["taken_kwh"] = float(stats.get("taken_kwh") or 0.0) - neg
        stats["returned_kwh"] = float(stats.get("returned_kwh") or 0.0) + pos
    if not defrost_on and ev.get("flag_end") is None:
        ev["flag_end"] = float(now)
    info = {"open": True, "minutes": round((now - ev["start"]) / 60.0, 1), "defrosts": ev.get("defrosts", 1),
            "wanted_kw": round(ev.get("wanted_kw") or 0.0, 3), "taken_kwh": round(ev["taken_kwh"], 3),
            "returned_kwh": round(ev["returned_kwh"], 3), "balance_kwh": round(ev["balance_kwh"], 3)}
    if ev.get("flag_end") is not None:
        cap_min = max(0.0, float(config.DEFROST_RECOVERY_GRACE_MINUTES))
        over = (now - ev["flag_end"]) / 60.0 >= cap_min
        if ev["balance_kwh"] >= 0.0 or over:
            rest = max(0.0, -ev["balance_kwh"])
            if rest > 0:                              # not repaid in time: statistics only (C replaces it)
                stats["rest_kwh"] = float(stats.get("rest_kwh") or 0.0) + rest
            info.update(open=False, closed="repaid" if rest == 0 else "recovery_time_over", rest_kwh=round(rest, 3))
            ev.clear()
            ev["open"] = False
    return info
