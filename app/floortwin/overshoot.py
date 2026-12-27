"""How far the room still rises after the heating stopped (lowering log, 0.117.0, observation only).

The screed gives its heat off for hours, so the room goes on rising after the heat pump stopped, often without leaving
the comfort band.  One entry (``kind`` = ``overshoot``) per heating end: ``rise_k`` and ``hours`` from the stop to the
highest room of the pause (at most ``MAX_H`` later), ``planned_k`` the rise the plan expected at the stop, ``extra_k``
the difference, and ``sun_k`` what the sun of that time added, from the house model.
"""

from __future__ import annotations

import math
from datetime import datetime, timezone
from typing import Any, Dict, List, Sequence

import numpy as np

from . import model as tn

OFF_KW = 0.3
MIN_OFF_S = 3600.0           # a shorter pause (defrost) is no heating end
BEFORE_S = 7200.0            # heat before the stop: mean of this time ...
MIN_KW = 1.0                 # ... at least this
MAX_H = 8.0
DHW_SHARE = 0.5              # a pause made mostly of hot water is none
PLAN_S = 1800.0              # the plan at most this far from the stop
SHOW_K = 0.03                # smaller rises are noise: counted, not listed


def collect(rows: Sequence[Dict[str, Any]], log: Any, p: tn.TwoNodeParams, after: float) -> List[Dict[str, Any]]:
    """The finished heating ends in the cycles after ``after``."""
    from . import lowering
    ok = np.isfinite(log.heat_kwh)
    t = log.t[ok]
    if len(t) < 3:
        return []
    # heat of a cycle belongs to the time since the one before
    off = np.concatenate([[False], log.heat_kwh[ok][1:] / np.maximum(np.diff(t) / 3600.0, 1.0 / 60.0) < OFF_KW])
    out, k = [], 1
    while k < len(t):
        if not off[k]:
            k += 1
            continue
        first = k
        while k < len(t) and off[k]:
            k += 1
        stop, end = float(t[first - 1]), min(float(t[k - 1]), float(t[first - 1]) + MAX_H * 3600.0)
        if k == len(t) and end - stop < MAX_H * 3600.0:
            break                               # still running: the next day judges it
        inside = (log.t >= stop) & (log.t <= end)
        if stop <= after + 1.0 or stop - BEFORE_S < t[0] or end - stop < MIN_OFF_S or log.rate(stop - BEFORE_S, stop) < MIN_KW \
                or log.dhw[inside].mean() > DHW_SHARE or not np.isfinite(log.low[inside]).any() \
                or not log.complete(stop - BEFORE_S, end):
            continue
        times = log.t[inside]
        room = np.array([log.room_at(x) for x in times])
        top = int(np.argmax(room))
        peak = float(times[top])
        entry = {"kind": "overshoot", "t": round(stop, 0), "start": datetime.fromtimestamp(stop, tz=timezone.utc).isoformat(),
                 "hours": round((peak - stop) / 3600.0, 2), "pause_h": round((end - stop) / 3600.0, 2),
                 "stop_c": round(float(room[0]), 3), "peak_c": round(float(room[top]), 3),
                 "rise_k": round(float(room[top] - room[0]), 3), "planned_k": None, "extra_k": None,
                 "sun_k": round(_sun_k(log, p, stop, peak), 3),
                 "fire": log.any("fire", stop - lowering.FIRE_BEFORE_S, peak), "airing": log.any("airing", stop, peak)}
        row = min((r for r in rows if r["plan"] is not None and np.isfinite(r["start"])), key=lambda r: abs(r["t"] - stop),
                  default=None)
        if row is not None and abs(row["t"] - stop) <= PLAN_S:
            plan = [lowering._num(v) for v in row["plan"]["room_end_of_hour"][:int(math.ceil((end - stop) / 3600.0))]]
            if np.isfinite(plan).all():
                entry["planned_k"] = round(max(0.0, max(plan) - row["start"]), 3)
                entry["extra_k"] = round(entry["rise_k"] - entry["planned_k"], 3)
        out.append(entry)
    return out


def _sun_k(log: Any, p: tn.TwoNodeParams, a: float, b: float) -> float:
    """What the measured sun between two times added to the room."""
    from . import lowering
    n = int(round((b - a) / 3600.0 / tn.STEP_H))
    if n < 1:
        return 0.0
    mid = a + (np.arange(n) + 0.5) * tn.STEP_H * 3600.0
    zero = np.zeros(n)
    gain = lowering.sun_gain(p, log, mid, np.nan_to_num(log.at("sun", mid))) - lowering.sun_gain(p, log, mid, zero)
    return float(tn.simulate(p, 0.0, 0.0, zero, gain, power=zero)[0][-1])


def summary(rows: Sequence[Dict[str, Any]]) -> Dict[str, Any]:
    """Heating ends without a fire: how many, how many with a rise worth listing, mean and largest rise."""
    r = [x for x in rows if not x.get("fire")]
    rise = [float(x["rise_k"]) for x in r]
    extra = [float(x["extra_k"]) for x in r if x.get("extra_k") is not None]
    return {"count": len(r), "risen": sum(v >= SHOW_K for v in rise), "rise_k": float(np.mean(rise)) if rise else None,
            "max_k": max(rise, default=None), "extra_k": float(np.mean(extra)) if extra else None}
