"""Controller C follows the course of the forecast (0.141.0, option ``forecast_course``, under trial).

Controller C works with one average of the next 2 x ``cascade_slab_hours``.  It sees neither when a gain comes nor
when it ends: after a fire it stops, the screed cools down, and the heat is made up for with high power while the room
falls below the target.  Here the demand comes from the whole course of outdoor temperature, sun, fire and the
other gains.  The room's free course (no heat) over ``HOURS`` shows what is missing in every hour; wanted is the evenest
heat that closes the gap::

    min  sum w·(room − target)² + LAM·sum (q − steady)² + MU·sum (change of q)²,   q >= 0

with ``w`` = ``COLD`` where the room stays below the target, else 1.  A demand below the smallest stage becomes that stage
when the next ``MEAN_H`` hours want at least ``KEEP_SHARE`` of it on average, otherwise a pause.

The integral, the limits and everything that comes after the demand (pause, start, hot water, outlet bounds) stay as they
are.  While the screed is raised before hot water the average decides as before.  The storage plan works with the hourly
course anyway; it aims a little higher around a fire (:func:`fire_lift_k`), whose heat is the least certain.  The nightly replays
(:mod:`ctune`) keep to the average: what they tune is that controller."""

from __future__ import annotations

from functools import lru_cache
from typing import Any, Dict, Optional, Tuple

import numpy as np

from . import config, ctune
from . import model as tn
from .observer import rnd

HOURS = 12                 # 8 to 18 h give the same result
LAM = 0.02                 # K² per kW²: evenness against comfort (0.01 to 0.04 alike)
MU = 0.001
COLD = 10.0                # a room too cold counts that much more than one too warm
KEEP_SHARE = 0.25
MEAN_H = 4
FIRE_LIFT_K = 0.05         # the storage plan aims so much higher during a fire and ...
FIRE_AFTER_H = 12.0        # ... this long after it
STEADY_H = 6               # the steady demand is the one of the last hours of the window


def enabled() -> bool:
    return bool(getattr(config, "FORECAST_COURSE", False))


@lru_cache(maxsize=8)
def _response(p: tn.TwoNodeParams) -> Tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Room at the end of each hour per kW heat in each hour; room and screed after one step without anything."""
    n = HOURS * int(round(1.0 / tn.STEP_H))
    per = n // HOURS
    zero = np.zeros(n)
    free = np.asarray(tn.simulate(p, 0.0, 0.0, zero, zero, power=zero)[0], dtype=float)
    out = np.zeros((HOURS, HOURS))
    for h in range(HOURS):
        q = np.zeros(n)
        q[h * per:(h + 1) * per] = 1.0
        out[:, h] = (np.asarray(tn.simulate(p, 0.0, 0.0, zero, zero, power=q)[0], dtype=float) - free)[per - 1::per]
    return out, np.sqrt(LAM) * np.eye(HOURS), np.sqrt(MU) * np.diff(np.eye(HOURS), axis=0)


def _window(values: Any, n: int) -> np.ndarray:
    a = np.atleast_1d(np.asarray(values, dtype=float))[:n]
    return a if len(a) == n else np.concatenate([a, np.full(n - len(a), a[-1])])


def course(p: tn.TwoNodeParams, room: float, screed: float, target: Any, ta: Any, gain: Any, sink: Any = 0.0) -> np.ndarray:
    """The evenest heat [kW] per hour that keeps the room at ``target``; all inputs per 10-min step from now."""
    from scipy.optimize import nnls
    per = int(round(1.0 / tn.STEP_H))
    n = HOURS * per
    ta, gain, sink, target = (_window(v, n) for v in (ta, gain, sink, target))
    free = np.asarray(tn.simulate(p, float(room), float(screed), ta, gain, power=-sink)[0], dtype=float)
    need = (target - free)[per - 1::per]
    last = slice(-STEADY_H * per, None)
    steady = max(0.0, float(tn.steady_state(p, float(target[last].mean()), float(ta[last].mean()), float(gain[last].mean()),
                                            float(sink[last].mean()))["power_kw"]))
    heat, even, calm = _response(p)
    w = np.ones(HOURS)
    q = np.zeros(HOURS)
    for _ in range(2):
        q = nnls(np.vstack([heat * w[:, None], even, calm]),
                 np.concatenate([need * w, np.sqrt(LAM) * steady * np.ones(HOURS), np.zeros(HOURS - 1)]))[0]
        w = np.where(heat @ q < need - 1e-3, np.sqrt(COLD), 1.0)
    return q


def demand(q: np.ndarray, min_kw: float) -> float:
    """The heat wanted now [kW]: never less than the smallest stage, or nothing."""
    now = float(q[0])
    if now >= min_kw:
        return now
    return float(min_kw) if float(np.mean(q[:MEAN_H])) >= KEEP_SHARE * min_kw else 0.0


def apply(p: tn.TwoNodeParams, c: Dict[str, Any], room: float, screed: float, target: Any, ta: Any, gain: Any, sink: Any,
          min_kw: float, max_kw: Optional[float] = None) -> Dict[str, Any]:
    """Replace the demand of :func:`controller.cascade` (``c``, changed in place) by the one of the forecast's course."""
    q = course(p, room, screed, np.asarray(target, dtype=float) + float(c.get("i_part") or 0.0), ta, gain, sink)
    top = min(float(p.p_max), float(max_kw)) if max_kw else float(p.p_max)
    kw = min(demand(q, float(min_kw)), max(top, float(min_kw)))
    off = kw <= 0.0 or p.kw <= 0
    power = 0.0 if off else kw
    now = float(np.atleast_1d(np.asarray(sink, dtype=float))[0])
    c["course"] = {"mean_kw": c["power_kw"], "kw": rnd(power), "heat_kw": [round(float(v), 2) for v in q]}
    c.update(off=off, power_kw=rnd(power), limited=None,
             slab_target=rnd(screed + ctune.gains()[2] * (power - now - (screed - room) / p.r) / p.cs),     # for the pages
             outlet_raw=rnd(screed - float(config.OFF_MARGIN_K) if off else screed + kw / p.kw, 2))
    return c


def fire_lift_k(now: float, seen: Optional[float]) -> float:
    """How much higher the storage plan aims [K]; ``seen``: when the fireplace last gave heat (epoch s)."""
    if not enabled() or seen is None or not 0.0 <= now - float(seen) <= FIRE_AFTER_H * 3600.0:
        return 0.0
    return FIRE_LIFT_K
