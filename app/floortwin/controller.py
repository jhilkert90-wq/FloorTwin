"""Controller C (screed cascade), safety chain and emergency heating curve.

Room error -> screed target -> outlet:

* feed-forward: steady-state screed temperature that holds the target at the
  outdoor temperature / PV / fireplace / disturbance averaged over the next
  2 x ``cascade_slab_hours``;
* screed target = steady state + Kp * (error + integral / Ti);
* heat needed to move the screed there in ``cascade_slab_hours`` plus the heat
  flowing on into the room; outlet = screed + heat / (eta * m_cp).

When no heat is needed the outlet is set ``off_margin_k`` below the screed
(below the current supply): the NIBE then reduces its degree minutes and stops
the compressor on its own; the deeper, the faster.

Anti-windup: the integral is frozen while the outlet is limited in the
direction of the error, during fireplace operation, blocking and grace.
"""

from __future__ import annotations

from typing import Any, Dict, Optional

import numpy as np

from . import config, ctune
from . import model as tn
from .observer import rnd


PAUSE_ROOM_K = 0.05         # a pause ends early when the room is this far below the target


def cascade(p: tn.TwoNodeParams, state: Dict[str, Any], now: float, room: float, target: float,
            screed: float, ta_ff: float, gain_ff: float, *, freeze: bool = False,
            bounds: tuple = (18.0, 35.0), slab_boost: float = 0.0, sink_ff: float = 0.0,
            values: Optional[tuple] = None) -> Dict[str, Any]:
    """One step of controller C.  ``state`` holds ``i`` [K·h] and ``t``.

    ``slab_boost`` [K] raises the screed target (0.33.0: before a planned hot water charge).
    ``sink_ff`` [kW] (0.92.3): mean heat the return valves take from the floor loop over the
    feed-forward window; the loop has to deliver it on top of what the screed needs.
    ``values`` (0.124.0): gain, integral time and screed time to work with instead of those in force."""
    lo, hi = float(bounds[0]), float(bounds[1])
    kp, ti, slab_h = values or ctune.gains()
    err = float(target) - float(room)
    sink = max(0.0, float(sink_ff or 0.0))
    ss = tn.steady_state(p, float(target), float(ta_ff), float(gain_ff), sink)

    last_t = state.get("t")
    dt_h = min(0.5, max(0.0, (now - float(last_t)) / 3600.0)) if last_t else 0.0
    integ_old = float(state.get("i") or 0.0)
    if ti > 0 and state.get("ti") and float(state["ti"]) != ti:
        integ_old *= ti / float(state["ti"])      # 0.124.0: another integral time keeps the integral part
    limit = 2.0 * ti / kp if ti > 0 and kp > 0 else 0.0

    def evaluate(integ: float) -> Dict[str, Any]:
        i_part = integ / ti if ti > 0 else 0.0
        slab_target = ss["slab"] + kp * (err + i_part) + float(slab_boost)
        power = p.cs * (slab_target - screed) / slab_h + (screed - room) / p.r + sink
        power_c = float(np.clip(power, 0.0, p.p_max))
        off = power_c <= 0.0
        if off:
            raw = screed - float(config.OFF_MARGIN_K)
        else:
            raw = screed + power_c / p.kw if p.kw > 0 else hi
        return {"slab_target": slab_target, "power": power_c, "off": off, "raw": raw, "i_part": i_part,
                "p_max_hit": power > p.p_max}

    # Integral zone: only small, lasting errors are integrated. Large ones (after the fireplace,
    # sun, airing) are transients for the P part; integrating them winds up the integral (the heat
    # pump cannot cool) and keeps the screed target too low for many hours afterwards.
    zone = max(0.0, float(config.CASCADE_I_ZONE_K))
    outside_zone = zone > 0 and abs(err) > zone
    frozen = bool(freeze or ti <= 0 or kp <= 0 or outside_zone)
    integ = integ_old
    if not frozen:
        integ = float(np.clip(integ_old + err * dt_h, -limit, limit))
    res = evaluate(integ)
    saturated_up = res["raw"] > hi or res["p_max_hit"]
    saturated_down = res["off"] or res["raw"] < lo
    if not frozen and ((saturated_up and err > 0) or (saturated_down and err < 0)):
        integ, frozen = integ_old, True       # conditional integration
        res = evaluate(integ)
    if ti <= 0 or kp <= 0:
        integ = 0.0
    state.update(i=integ, t=float(now), ti=ti)
    return {
        "outlet_raw": rnd(res["raw"], 2), "off": res["off"], "power_kw": rnd(res["power"]),
        "slab_target": rnd(res["slab_target"]), "slab_steady": rnd(ss["slab"]),
        "outlet_steady": rnd(ss["outlet"], 2), "error": rnd(err), "integral_kh": rnd(integ, 4),
        "i_part": rnd(res["i_part"]), "frozen": frozen, "i_outside_zone": outside_zone,
        "limited": ("p_max" if res["p_max_hit"] and res["raw"] <= hi else "max") if saturated_up else ("min" if saturated_down and not res["off"] else None),
        "ta_ff": rnd(ta_ff, 2), "gain_ff": rnd(gain_ff), **({"valve_sink_kw": rnd(sink, 3)} if sink else {}),
    }


AFTER_DHW_H = 1.0           # heat wanted up to this long after a charge: the heat pump goes on without a stop


def demand_ahead(p: tn.TwoNodeParams, state: Dict[str, Any], room: float, screed: float, target: Any, ta: Any, gain: Any,
                 sink: Any, *, start_h: float, window_h: float = AFTER_DHW_H, values: Optional[tuple] = None, course: Optional[bool] = None) -> float:
    """Controller C's largest demand [kW] between ``start_h`` and ``window_h`` later when no heat comes until then
    (0.132.0, ``cascade_after_dhw``).

    The hot water charge ends at ``start_h``.  A stop and a new start take about an hour (degree minutes, warm-up), so
    a demand that comes back within the window is worth going on for.  ``ta``, ``gain`` and ``sink`` [kW] per step from
    now; ``state`` is only read."""
    from . import foresight
    gains = values or ctune.gains()
    ta = np.asarray(ta, dtype=float)
    n = len(ta)
    gain, sink, target = (np.broadcast_to(np.asarray(v, dtype=float), n) for v in (gain, sink, target))
    first = max(0, int(round(start_h / tn.STEP_H)))
    last = min(n - 1, first + int(round(window_h / tn.STEP_H)))
    ahead = max(1, int(round(2.0 * gains[2] / tn.STEP_H)))
    best = 0.0
    for k in range(last + 1):
        if k >= min(first, last) and (k - first) % 3 == 0:                      # every half hour is enough
            j = min(n, k + ahead)
            c = cascade(p, dict(state), 0.0, room, float(target[k]), screed, float(ta[k:j].mean()), float(gain[k:j].mean()),
                        freeze=True, sink_ff=float(sink[k:j].mean()), values=gains)
            if foresight.enabled() if course is None else course:                            # 0.141.0
                foresight.apply(p, c, room, screed, target[k:], ta[k:], gain[k:], sink[k:], float(config.HP_MIN_HEAT_KW))
            best = max(best, float(c["power_kw"] or 0.0))
        room, screed = (float(v) for v in tn.step(p, room, screed, ta[k], gain[k], -sink[k]))
    return best


def go_on(p: tn.TwoNodeParams, c: Dict[str, Any], screed: float, min_kw: float) -> None:
    """Right after hot water controller C wants no heat yet, but soon: the smallest heat until then (0.132.0).

    ``c``: the result of :func:`cascade`, changed in place."""
    c.update(off=False, power_kw=rnd(min_kw), outlet_raw=rnd(screed + min_kw / p.kw if p.kw > 0 else screed, 2), after_dhw=True)


def calm_pause(p: tn.TwoNodeParams, c: Dict[str, Any], state: Dict[str, Any], now: float, room: float, target: float,
               screed: float, slab_boost: float = 0.0, needed: bool = False) -> Dict[str, Any]:
    """A pause of controller C lasts ``storage_min_pause_hours`` (0.131.0, ``cascade_calm``, under trial).

    ``c``: the result of :func:`cascade`, changed in place.  ``state["pause_since"]``: when the pause began.  It ends
    early when the room is more than ``PAUSE_ROOM_K`` below the target or the screed is raised for hot water, and when heat is ``needed`` soon (0.145.0, ``aftergains.soon``)."""
    if c["off"]:
        state["pause_since"] = state["pause_since"] if state.get("pause_since") is not None else float(now)
        return c
    since, hours = state.get("pause_since"), float(config.STORAGE_MIN_PAUSE_HOURS)
    if config.CASCADE_CALM and since is not None and 0.0 <= now - float(since) < 3600.0 * hours - 60.0 \
            and room >= target - PAUSE_ROOM_K and slab_boost <= 0:
        if needed:
            state["pause_since"] = None
            c["pause_cut"] = True
            return c
        c.update(off=True, power_wanted_kw=c["power_kw"], power_kw=0.0, outlet_raw=rnd(screed - float(config.OFF_MARGIN_K), 2),
                 pause_held_min=round(60.0 * hours - (now - float(since)) / 60.0))
        return c
    state["pause_since"] = None
    return c


START_KEEP_MIN = 30.0       # a begun start is given up only after this long without demand


def keep_start(p: tn.TwoNodeParams, c: Dict[str, Any], state: Dict[str, Any], now: float, running: bool, screed: float,
               min_kw: float) -> Dict[str, Any]:
    """A start of controller C once begun goes on (``cascade_calm``, under trial).

    The degree minutes need up to an hour to reach the start.  A demand that is 0 for a moment sent them back up, and
    the start began all over (31 Dec 2026: twice in one morning).  Until the compressor runs the smallest heat is
    kept, unless there was no demand for ``START_KEEP_MIN``.  ``c``: the result of :func:`cascade`, changed in place;
    to be called before :func:`calm_pause`.  ``state["start_wanted"]``: when the start was last wanted."""
    last = state.get("start_wanted")
    if running or not config.CASCADE_CALM:
        state["start_wanted"] = None
    elif c["off"] and last is not None:
        if 0.0 <= now - float(last) < 60.0 * START_KEEP_MIN - 60.0:
            c.update(off=False, power_kw=rnd(min_kw), outlet_raw=rnd(screed + min_kw / p.kw if p.kw > 0 else screed, 2), start_kept=True)
        else:
            state["start_wanted"] = None
    return c


def start_wanted(c: Dict[str, Any], state: Dict[str, Any], now: float, running: bool) -> None:
    """Remember a start under way, after :func:`calm_pause` has had its say."""
    if config.CASCADE_CALM and not running and not c["off"] and not c.get("start_kept") and not c.get("after_dhw"):      # after hot water it runs already
        state["start_wanted"] = float(now)


def emergency_curve(p: tn.TwoNodeParams, target: float, outdoor: Optional[float],
                    gain: float = None) -> float:
    """Heating curve of the model (steady state) – used without observer."""
    ta = outdoor if outdoor is not None else 0.0
    ss = tn.steady_state(p, float(target), float(ta), p.q0 if gain is None else float(gain))
    return float(ss["outlet"]) if ss["power_kw"] > 0 else float(ss["slab"]) - float(config.OFF_MARGIN_K)


def finalize(raw: float, last_sent: Optional[float], bounds: tuple) -> Dict[str, Any]:
    """Clamp -> step limit -> dead band -> rounding."""
    lo, hi = float(bounds[0]), float(bounds[1])
    value = float(np.clip(raw, lo, hi))
    steps = []
    if value != raw:
        steps.append("clamp")
    if last_sent is not None:
        up, down = float(config.MAX_STEP_UP_K), float(config.MAX_STEP_DOWN_K)
        limited = float(np.clip(value, last_sent - down, last_sent + up))
        if abs(limited - value) > 1e-9:
            steps.append("step")
        value = limited
        if abs(value - last_sent) < float(config.DEADBAND_K):
            value = last_sent
            steps.append("deadband")
    # The step limit and the dead band work relative to the previous value and
    # may lead back outside the bounds (e.g. after lowering clamp_max_abs):
    # the bounds always win.
    bounded = float(np.clip(value, lo, hi))
    if bounded != value and "clamp" not in steps:
        steps.append("clamp")
    digits = int(config.OUTLET_ROUND_DIGITS)
    value = float(np.clip(round(bounded, digits), lo, hi))
    return {"outlet": value, "steps": steps}
