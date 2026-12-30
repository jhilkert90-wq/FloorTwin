"""Room outside the comfort band: could it have been avoided? (lowering log, 0.116.0, observation only.)

A violation is the measured room outside the band for at least ``MIN_S``.  The band is the planner's: below, the
target − the lowering; above, the target + the grid's pre-heating.  With PV surplus the PV's applies, and after it until
the room is back below the grid's: the stored PV heat is wanted.

The question is answered in two steps:

* **Was it possible?**  The house model adds the most heat the heat pump could give (or takes all heat away) from an
  ever earlier time on.  The latest time that still holds the edge is ``react_h`` before the start.  None within
  ``MAX_REACT_H``: ``no``.
* **Was it visible?**  The plan of that latest time either already showed the room outside (``known``), or it was fine
  and the heat given afterwards was not the planned one (``heat``): ``yes``.  Otherwise the plan was wrong for another
  reason and only a better forecast or a larger reserve would have helped: ``forecast``.

``avoid_h`` are the hours that could have been avoided: all of them for ``yes``, otherwise those that the full reaction at
the first cycle outside would have saved.  Avoidable does not mean worth it: the heat may have been dear.

Without a plan at that time or with a gap in the log the verdict is ``open``.  Nothing here reaches the control.
"""

from __future__ import annotations

import math
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Sequence, Tuple

import numpy as np

from . import config
from . import model as tn

TOL_K = 0.02                 # as the comfort figure of the overview (planeval.COMFORT_TOL_K)
MIN_S = 1800.0               # shorter ones do not count
JOIN_S = 7200.0              # a return into the band shorter than this does not end one
PV_KW = 0.05                 # planned PV surplus of the hour from which the PV edge applies
NEAR_S = 3600.0              # the plan of the latest reaction may be this far from it (no plan during hot water)
MAX_REACT_H = 12.0           # looked back at most this long for the latest reaction
START_DELAY_H = 0.75         # from the call of the heat pump to its heat, when it stood still
OFF_KW = 0.3
DEEP_H = 12.0                # the worst point is looked for in the first hours of a long one
CAUSES = ("heat_k", "sun_k", "outdoor_k", "valve_k", "start_k", "target_k", "rest_k")
VERDICTS = ("yes", "forecast", "no", "open")


def edges(row: Dict[str, Any]) -> Tuple[float, float, float]:
    """Lower edge, upper edge for grid heat and for PV heat of a cycle; nan outside heating or without a target."""
    nan = (math.nan,) * 3
    if row.get("climate") not in (None, "heating"):
        return nan
    target, rooms = row.get("target"), row.get("rooms") or {}
    if not isinstance(target, (int, float)):
        return nan
    ref = rooms.get("target_ref") if rooms.get("mode") == "active" else None
    ref = float(ref if isinstance(ref, (int, float)) else target)
    band = (row.get("storage") or {}).get("band") or {}
    if all(isinstance(band.get(k), (int, float)) for k in ("low", "grid_high", "pv_high")):
        off = [float(band[k]) - float(target) for k in ("low", "grid_high", "pv_high")]
    else:                                       # before 0.109.1
        grid = float(config.PRICE_CHEAP_OFFSET_K)
        off = [-float(config.PRICE_EXPENSIVE_OFFSET_K), grid, max(grid, float(config.PV_OFFSET_K))]
    return ref + off[0], ref + off[1], ref + off[2]


def _upper(log: Any, room: np.ndarray) -> np.ndarray:
    """The upper edge of every cycle: the PV edge from a PV surplus on until the room is back below the grid edge."""
    out, pv = np.array(log.grid_high), False
    for k in range(len(out)):
        pv = log.pv_surplus[k] > PV_KW or (pv and not room[k] <= log.grid_high[k])
        if pv:
            out[k] = log.pv_high[k]
    return out


def find(log: Any, side: str, after: float) -> List[Tuple[float, float]]:
    """Start and end of the finished violations of one side that began after ``after``."""
    edge = log.low if side == "below" else log.high
    room = log.smooth
    ok = np.isfinite(room) & np.isfinite(edge)
    t, out = log.t[ok], (edge - room if side == "below" else room - edge)[ok] > TOL_K
    found: List[List[float]] = []
    for k in np.flatnonzero(out):
        end = t[k + 1] if k + 1 < len(t) and t[k + 1] - t[k] <= JOIN_S else t[k]
        if found and t[k] - found[-1][1] <= JOIN_S:
            found[-1][1] = end
        else:
            found.append([t[k], end])
    return [(a, b) for a, b in found if a > after and b - a >= MIN_S and len(t) and b + JOIN_S < t[-1]]


def react(log: Any, p: tn.TwoNodeParams, side: str, start: float, end: float) -> Tuple[Optional[float], float]:
    """What full heat (or none at all) would have done: the hours before ``start`` from which on it would just have
    held the edge (None: never), and the hours outside that it would have saved from ``start`` on."""
    step = tn.STEP_H * 3600.0
    n0 = int(round(MAX_REACT_H / tn.STEP_H))
    e = start - MAX_REACT_H * 3600.0 + np.arange(n0 + max(1, int(math.ceil((end - start) / step))) + 1) * step
    mid = (e[1:] + e[:-1]) / 2.0
    heat = np.diff(np.interp(e, log.t, log.energy)) / tn.STEP_H
    if side == "below":                         # no heat for the rooms while hot water is made
        change = np.where(log.at("dhw", mid) > 0.5, 0.0, np.maximum(0.0, log.at("max_kw", mid) - heat))
    else:
        change = -np.maximum(0.0, heat)
    room = np.array([log.room_at(x) for x in e[1:]])
    low, high = log.at("low", e[1:]), log.at("high", e[1:])
    during, steps = e[1:] >= start, np.arange(len(mid))
    backs = np.arange(n0 + 1)
    dq = np.where(steps >= n0 - backs[:, None], np.nan_to_num(change), 0.0)
    if side == "below" and log.rate(start - 1800.0, start) < OFF_KW:        # the call at the start: heat comes later
        dq[0, steps < n0 + int(round(START_DELAY_H / tn.STEP_H))] = 0.0
    new = room + tn.simulate(p, np.zeros(len(backs)), np.zeros(len(backs)), np.zeros_like(dq), np.zeros_like(dq), power=dq)[0]
    if side == "below":
        out, held, other = room < low - TOL_K, new >= low - TOL_K, (new > high + TOL_K) & (room <= high + TOL_K)
    else:
        out, held, other = room > high + TOL_K, new <= high + TOL_K, (new < low - TOL_K) & (room >= low - TOL_K)
    saved = float((out & held[0] & during).sum() * tn.STEP_H)
    first = np.flatnonzero(held[:, during].all(axis=1))
    # held on this side only by leaving the band on the other one before: not possible
    if len(first) and not other[first[0], ~during].any():
        return float(first[0] * tn.STEP_H), saved
    return None, saved


def _judge(rows: Sequence[Dict[str, Any]], log: Any, p: tn.TwoNodeParams, side: str, start: float,
           end: float) -> Dict[str, Any]:
    from . import lowering
    sign = -1.0 if side == "below" else 1.0
    edge = log.low if side == "below" else log.high
    inside = np.flatnonzero((log.t >= start) & (log.t <= min(end, start + DEEP_H * 3600.0)) & np.isfinite(edge))
    k = max(inside, key=lambda i: sign * (log.smooth[i] - edge[i]))
    deep, limit = float(log.t[k]), float(edge[k])
    out = {"kind": "violation", "side": side, "t": round(start, 0),
           "start": datetime.fromtimestamp(start, tz=timezone.utc).isoformat(), "hours": round((end - start) / 3600.0, 2),
           "edge_c": round(limit, 3), "room_c": round(log.room_at(deep), 3),
           "depth_k": round(sign * (log.room_at(deep) - limit), 3), "verdict": "open", "why": None, "react_h": None, "avoid_h": None,
           "fire": log.any("fire", start - lowering.FIRE_BEFORE_S, deep), "airing": log.any("airing", start, deep)}
    if not log.complete(start - MAX_REACT_H * 3600.0, end) or not np.isfinite(log.max_kw).any():
        return out
    lead, saved = react(log, p, side, start, end)
    out["avoid_h"] = round(min(saved, out["hours"]), 2)
    if lead is None:
        out["verdict"] = "no"
        return out
    call = start - 3600.0 * lead
    if side == "below" and log.rate(call - 1800.0, call) < OFF_KW:
        lead += START_DELAY_H
        call -= START_DELAY_H * 3600.0
    out["react_h"] = round(lead, 2)
    hours = max(1, int(math.ceil((deep - call) / 3600.0)))
    row = min((r for r in rows if r["plan"] is not None and min(len(r["plan"]["heat_kw"]),
                                                               len(r["plan"]["room_end_of_hour"])) >= hours),
              key=lambda r: abs(r["t"] - (deep - 3600.0 * hours)), default=None)
    if row is None or abs(row["t"] - (deep - 3600.0 * hours)) > NEAR_S:
        out["avoid_h"] = None
        return out
    got = lowering.judge(row, hours, log, p, "violation")
    if got is None:
        out["avoid_h"] = None
        return out
    shift = [lowering._num(v) for v in row["plan"].get("target_shift_k") or []]
    shift = [v - shift[0] if np.isfinite(v - shift[0]) else 0.0 for v in shift] + [0.0] * hours
    planned = [lowering._num(v) for v in row["plan"]["room_end_of_hour"][:hours]]
    ends = row["t"] + 3600.0 * np.arange(1, hours + 1)
    # the edge the plan expected: its target, and above the width of the band that applied in that hour
    width = log.at("high", ends) - log.at("low", ends) if side == "above" else np.zeros(hours)
    expected = float(log.at("low", row["t"])) + np.array(shift[:hours]) + width
    beyond = sign * (np.array(planned) - expected)
    # the target moved against the plan: a higher lower edge pulls towards a violation like a colder room
    target = -(limit - float(expected[-1]))
    causes = {**{c: got.get(c) for c in CAUSES if c != "target_k"}, "target_k": target}
    out.update({c: None if v is None else round(v, 3) for c, v in causes.items()})
    out.update(planned_c=got["planned_c"], extra_kwh=got["extra_kwh"], lead_h=hours)
    if np.nanmax(beyond[ends >= start - 1800.0], initial=-1.0) > TOL_K:
        out.update(verdict="yes", why="known", avoid_h=out["hours"])
    elif sign * (got["room_c"] - got["heat_k"] - limit) <= TOL_K:
        out.update(verdict="yes", why="heat_k", avoid_h=out["hours"])
    else:
        out["verdict"] = "forecast"
        out["why"] = "fire" if side == "above" and out["fire"] else max(
            (c for c in CAUSES if causes[c] is not None), key=lambda c: sign * causes[c])
    return out


def collect(rows: List[Dict[str, Any]], log: Any, p: tn.TwoNodeParams, after: float) -> List[Dict[str, Any]]:
    """The finished violations in the cycles that began after ``after``.  Only cycles of the storage plan come in
    (0.126.0: :func:`lowering.read_log` decides per cycle, before the option of today decided for the past, too)."""
    log.smooth = np.array([log.room_at(t) for t in log.t])
    log.high = _upper(log, log.smooth)
    return [_judge(rows, log, p, side, a, b) for side in ("below", "above") for a, b in find(log, side, after)]


def summary(rows: Sequence[Dict[str, Any]]) -> Dict[str, Dict[str, Any]]:
    """Number and hours per side, how many per verdict and the hours that could have been avoided."""
    out = {}
    for side in ("below", "above"):
        r = [x for x in rows if x.get("side") == side]
        out[side] = {"count": len(r), "hours": sum(float(x["hours"]) for x in r),
                     "avoid_h": sum(float(x.get("avoid_h") or 0.0) for x in r),
                     **{v: sum(x.get("verdict") == v for x in r) for v in VERDICTS}}
    return out
