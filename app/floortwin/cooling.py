"""Cooling planner – prepared, in 0.4.0 it only computes and logs.

Underfloor cooling can only cool the screed, at a limited rate: the
compressor runs at its minimum power and stops as soon as the supply falls
below the shutdown limit (``cooling_clamp_min_abs`` + margin).  With the
minimum power the supply sits about P_min / (eta * m_cp) below the screed, so
cooling is only possible while the screed is warm enough.

Planner (every cooling cycle):
1. passive forecast (heat pump off) over the horizon -> peak room temperature;
2. if the peak exceeds target + comfort band, simulate "on from hour s for
   d hours at minimum power" (stopping automatically when the screed is too
   cold) and pick the latest start that keeps the peak inside the band, else
   the plan with the lowest peak;
3. the result is logged and shown in ``sensor.floortwin_cooling_plan``.

Execution (later release): on -> outlet = max(limit + margin, screed - dT_min),
off -> return temperature (the NIBE stays off), with minimum run / pause.
"""

from __future__ import annotations

from typing import Any, Dict, Optional

import numpy as np

from . import config
from . import model as tn
from .observer import rnd


def min_power_kw() -> float:
    return max(0.1, float(config.COOLING_MIN_POWER_KW))


def supply_limit() -> float:
    return float(config.COOLING_CLAMP_MIN_ABS) + float(config.COOLING_SHUTDOWN_MARGIN_K)


def outlet_on(p: tn.TwoNodeParams, screed: float) -> float:
    """Supply at minimum compressor power (planning model)."""
    return screed - min_power_kw() / p.kw if p.kw > 0 else screed


def feasible(p: tn.TwoNodeParams, screed: float) -> bool:
    return outlet_on(p, screed) >= supply_limit()


def _simulate(p, tr0, ts0, ta, gain, on: np.ndarray):
    tr, ts = float(tr0), float(ts0)
    rooms, ran = np.empty(len(ta)), np.zeros(len(ta), dtype=bool)
    for k in range(len(ta)):
        run = bool(on[k]) and feasible(p, ts)
        power = -min_power_kw() if run else 0.0
        tr, ts = tn.step(p, tr, ts, ta[k], gain[k], power)
        rooms[k], ran[k] = tr, run
    return rooms, ran


def plan(p: tn.TwoNodeParams, room: float, screed: float, target: float,
         ta: np.ndarray, gain: np.ndarray) -> Dict[str, Any]:
    n = len(ta)
    band = float(config.COOLING_COMFORT_BAND_K)
    passive, _ = _simulate(p, room, screed, ta, gain, np.zeros(n, dtype=bool))
    out: Dict[str, Any] = {
        "peak_passive": rnd(passive.max()), "peak_passive_h": rnd((int(passive.argmax()) + 1) * tn.STEP_H, 2),
        "limit": rnd(supply_limit(), 2), "outlet_on": rnd(outlet_on(p, screed), 2),
        "feasible_now": feasible(p, screed), "target": rnd(target, 2), "need": False,
        "start_in_h": None, "run_h": None, "peak_planned": rnd(passive.max()),
    }
    if passive.max() <= target + band:
        return out
    out["need"] = True
    per_h = int(round(1.0 / tn.STEP_H))
    best: Optional[tuple] = None
    for start_h in range(0, n // per_h):
        for run_h in range(1, n // per_h - start_h + 1):
            on = np.zeros(n, dtype=bool)
            on[start_h * per_h:(start_h + run_h) * per_h] = True
            rooms, ran = _simulate(p, room, screed, ta, gain, on)
            peak = float(rooms.max())
            ok = peak <= target + band
            # prefer: inside band, latest start, shortest run; else lowest peak
            key = (0 if ok else 1, -start_h if ok else peak, run_h)
            if best is None or key < best[0]:
                best = (key, start_h, run_h, peak, float(ran.sum()) * tn.STEP_H)
            if ok:
                break
    if best is not None:
        _, start_h, run_h, peak, ran_h = best
        out.update(start_in_h=start_h, run_h=run_h, peak_planned=rnd(peak), run_effective_h=rnd(ran_h, 2),
                   inside_band=best[0][0] == 0)
    return out
