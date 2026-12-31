"""Lowering log (under trial, ``lowering_log``): what the planned lowering really cost – observation only.

The storage plan lets the room fall in dear hours.  It is renewed every 10 minutes, so an error of the
forecast is heated away before anyone sees it: the room lands as planned, but with more heat than planned.
This module keeps the plan of the moment a lowering starts and compares it with what followed:

* room at the planned low point, measured minus planned (``diff_k``), and the added heat (``extra_kwh``);
* the share of each cause, from the house model: heat, sun, outdoor temperature, return valves (basement)
  and the room at the start.  ``at_plan_heat_k`` is the difference with the heat taken out – the error the
  added heat hides – and ``rest_k`` what none of them explains;
* the same split for one plan every two hours, 6 h ahead (``kind`` = ``check``), whether it lowers or not.
  It tells an error of the pause from one of the time of day.

Since 0.116.0 the raises for cheap grid power or PV are judged like the lowerings (``kind`` = ``raise``, ``source`` =
``grid`` or ``pv``), and every time outside the comfort band is listed with whether it could have been avoided
(``kind`` = ``violation``, see ``violations``).  Since 0.117.0 also how far the room still rises after every heating end
(``kind`` = ``overshoot``, see ``overshoot``).

Once a day the finished ones are appended to ``lowering_log.jsonl``, one line each, because the cycle log
forgets old plans.  **Nothing here reaches a plan, a forecast or a controller.**
"""

from __future__ import annotations

import json
import logging
import os
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Sequence, Tuple

import numpy as np

from . import config, overshoot, solar, violations
from . import model as tn
from .observer import logged_sun_kw

LOGGER = logging.getLogger(__name__)

FILE = "lowering_log.jsonl"
KEEP_DAYS = 400
MIN_FALL_K = 0.08            # the plan lets the room fall by at least this ...
MIN_H, MAX_H = 3, 12         # ... to a low point this many hours ahead
DEAR_H = 4                   # ... with these last hours before it dearer than the plan's mean
RISE_OK_K = 0.02             # ... without rising before
PV_HEAT_KWH = 1.0            # a raise with more planned PV heat than this is one for PV
CHECK_H = 6                  # lead of the regular checks
CHECK_EVERY_S = 7200.0
MAX_GAP_S = 3600.0           # a longer gap in the log: not judged
SMOOTH_S = 900.0             # measured room: mean of this time before and after
FIRE_BEFORE_S = 6 * 3600.0   # a fire up to 6 h before the plan still warms the room
READ_BEFORE_S = FIRE_BEFORE_S + (violations.MAX_REACT_H + 2.0) * 3600.0     # cycles needed before the first new entry
KINDS = ("lowering", "raise", "check", "violation", "overshoot")
MORNING = range(7, 11)       # local hours of the check of the time of day
_STATE: Dict[str, Any] = {}


def _path() -> str:
    from . import fit
    return os.path.join(fit.data_dir(), FILE)


def reset() -> None:
    """Tests: forget what was read."""
    _STATE.clear()


def _num(v: Any) -> float:
    return float(v) if isinstance(v, (int, float)) and not isinstance(v, bool) else np.nan


def records() -> List[Dict[str, Any]]:
    """The stored lines, oldest first (read again when the file changed: the dashboard only reads it)."""
    try:
        stamp = os.stat(_path()).st_mtime_ns
    except OSError:
        stamp = None
    if "records" not in _STATE or _STATE.get("stamp") != stamp:
        out = []
        try:
            with open(_path(), encoding="utf-8", errors="replace") as fh:
                for line in fh:
                    try:
                        r = json.loads(line)
                        r["_t"], r["_end"] = float(r["t"]), float(r["t"]) + 3600.0 * float(r["hours"])
                        out.append(r)
                    except (ValueError, KeyError, TypeError):
                        continue
        except OSError:
            pass
        _STATE.update(records=sorted(out, key=lambda r: r["_t"]), stamp=stamp)
    return _STATE["records"]


def _save(rows: Sequence[Dict[str, Any]]) -> None:
    os.makedirs(os.path.dirname(_path()), exist_ok=True)
    with open(_path() + ".tmp", "w", encoding="utf-8") as fh:
        for r in rows:
            fh.write(json.dumps({k: v for k, v in r.items() if not k.startswith("_")}) + "\n")
    os.replace(_path() + ".tmp", _path())


def read_log(log_path: str, since: float) -> List[Dict[str, Any]]:
    """The few values this module needs of every cycle, sorted by time."""
    out = []
    for path in (log_path + ".1", log_path):
        try:
            fh = open(path, encoding="utf-8", errors="replace")
        except OSError:
            continue
        with fh:
            for line in fh:
                try:
                    r = json.loads(line)
                    t = datetime.fromisoformat(str(r["ts"])).timestamp()
                except (ValueError, KeyError, TypeError):
                    continue
                m = r.get("meas")
                if t < since or not isinstance(m, dict):
                    continue
                if (r.get("C") or {}).get("source") == "C":    # 0.126.0: controller C heated, the plan only ran along:
                    continue                                   # nothing of it to judge (a longer gap ends every entry)
                sun = None if "pv" in (m.get("missing") or []) else logged_sun_kw(m)
                s = r.get("storage") or {}
                plan = {k: s[k] for k in ("room_end_of_hour", "heat_kw", "heat_pv_kw", "pv_kw", "outdoor", "valve_share", "price",
                                         "target_shift_k") if s.get(k)}
                ro = r.get("rooms") or {}
                if plan and "target_shift_k" not in plan and ro.get("mode") == "active":      # before 0.111.3
                    s0, s1, s3 = (_num(ro.get(k)) for k in ("shift_k", "shift_1h_k", "shift_3h_k"))
                    if np.isfinite(s0 + s1 + s3):
                        plan["target_shift_k"] = [s0, s1, (s1 + s3) / 2.0] + [s3] * (MAX_H * 2 - 3)
                low, grid_high, pv_high = violations.edges(r)
                out.append({"t": t, "room": _num(m.get("room")), "outdoor": _num(m.get("outdoor")), "sun": _num(sun),
                            "shade": _num(m.get("sun")), "valve": _num(m.get("valve")),
                            "fire": any(_num(v) > 0.05 for v in (m.get("fireplace"), (r.get("fire") or {}).get("kw"))),
                            "airing": bool((r.get("observer") or {}).get("airing")),
                            "heat_kwh": _num((r.get("energy") or {}).get("heat_kwh")),
                            "low": low, "grid_high": grid_high, "pv_high": pv_high, "dhw": 1.0 if m.get("dhw") else 0.0,
                            "pv_surplus": _num((s.get("pv_surplus_kw") or [None])[0]),
                            "max_kw": _num((s.get("max_heat_kw_h") or [None])[0]),
                            "start": _num((r.get("state") or {}).get("room")),
                            "plan": plan if len(plan.get("heat_kw") or []) >= MIN_H
                            and len(plan.get("room_end_of_hour") or []) >= MIN_H else None})
    out.sort(key=lambda r: r["t"])
    return out


def low_point(row: Dict[str, Any]) -> Optional[int]:
    """Hours until the low point if the plan of this cycle starts a lowering now, else None."""
    if row["plan"] is None or not np.isfinite(row["start"]):
        return None
    room = np.array([_num(v) for v in row["plan"]["room_end_of_hour"][:MAX_H]])
    if not np.isfinite(room).all():
        return None
    k = int(np.argmin(room))
    if k + 1 < MIN_H or row["start"] - room[k] < MIN_FALL_K or room[:k + 1].max() > row["start"] + RISE_OK_K:
        return None
    price = np.array([_num(v) for v in row["plan"].get("price") or []])
    if not np.isfinite(price).any() or not (
            np.nanmean(price[max(0, k + 1 - DEAR_H):k + 1]) > np.nanmean(price) + 1e-6):
        return None                             # falling for another reason, e.g. after a sunny noon
    return k + 1


def high_point(row: Dict[str, Any]) -> Optional[Tuple[int, str]]:
    """Hours until the high point and ``pv`` or ``grid`` if the plan of this cycle starts a raise now, else None."""
    if row["plan"] is None or not np.isfinite(row["start"]):
        return None
    room = np.array([_num(v) for v in row["plan"]["room_end_of_hour"][:MAX_H]])
    if not np.isfinite(room).all():
        return None
    k = int(np.argmax(room))
    if k + 1 < MIN_H or room[k] - row["start"] < MIN_FALL_K or room[:k + 1].min() < row["start"] - RISE_OK_K:
        return None

    def first(key: str) -> np.ndarray:
        return np.array([_num(v) for v in (row["plan"].get(key) or [])[:k + 1]])

    if np.nansum(first("heat_pv_kw")) > PV_HEAT_KWH:
        return k + 1, "pv"
    heat, price = np.nan_to_num(first("heat_kw")), first("price")
    if len(heat) != len(price) or not np.isfinite(price).all() or heat.sum() < 1.0:
        return None                             # rising without heating: sun or a fire
    if (heat * price).sum() / heat.sum() < np.nanmean([_num(v) for v in row["plan"]["price"]]) - 1e-6:
        return k + 1, "grid"
    return None                                 # rising for another reason, e.g. back into the band


class _Log:
    """The cycles as arrays, read between two times."""

    def __init__(self, rows: List[Dict[str, Any]]):
        self.t = np.array([r["t"] for r in rows])
        for k in ("room", "outdoor", "sun", "shade", "valve", "heat_kwh", "fire", "airing", "low", "grid_high", "pv_high", "dhw",
                  "pv_surplus", "max_kw"):
            setattr(self, k, np.array([r[k] for r in rows], dtype=float))
        self.energy = np.cumsum(np.nan_to_num(self.heat_kwh))

    def complete(self, a: float, b: float) -> bool:
        """No gap and no missing heat longer than ``MAX_GAP_S`` from ``a`` to ``b``."""
        for ok in (np.isfinite(self.room), np.isfinite(self.heat_kwh)):
            t = self.t[ok & (self.t >= a) & (self.t <= b)]
            if not len(t) or np.diff(np.concatenate([[a], t, [b]])).max() > MAX_GAP_S:
                return False
        return True

    def at(self, key: str, t: Any) -> np.ndarray:
        v = getattr(self, key)
        ok = np.isfinite(v)
        return np.interp(t, self.t[ok], v[ok]) if ok.any() else np.full(np.shape(t), np.nan)

    def room_at(self, t: float) -> float:
        near = self.room[np.abs(self.t - t) <= SMOOTH_S]
        near = near[np.isfinite(near)]
        return float(near.mean()) if len(near) else float(self.at("room", t))

    def rate(self, a: float, b: float) -> float:
        """Mean heat between two times in kW."""
        return float(np.diff(np.interp([a, b], self.t, self.energy))[0] / (b - a) * 3600.0)

    def any(self, key: str, a: float, b: float) -> bool:
        return bool(getattr(self, key)[(self.t >= a) & (self.t <= b)].any())


def sun_gain(p: tn.TwoNodeParams, log: _Log, mid: np.ndarray, pv: np.ndarray) -> np.ndarray:
    """Heat of the sun for a PV power per step, with the measured sun protection."""
    return np.asarray(tn.gains_kw(p, pv, np.nan_to_num(log.at("shade", mid)), afternoon_share=tn.afternoon(mid),
                                  season=solar.season(mid)))


def judge(row: Dict[str, Any], hours: int, log: _Log, p: tn.TwoNodeParams, kind: str) -> Optional[Dict[str, Any]]:
    """Plan of ``row`` against what followed ``hours`` later, split into the causes."""
    t0, t1 = row["t"], row["t"] + 3600.0 * hours
    plan = row["plan"]
    planned = _num(plan["room_end_of_hour"][hours - 1])
    if not log.complete(t0, t1) or not np.isfinite(planned):
        return None
    n = int(round(hours / tn.STEP_H))
    edges = t0 + np.arange(n + 1) * tn.STEP_H * 3600.0
    mid = (edges[1:] + edges[:-1]) / 2.0
    hour = (np.arange(n) * tn.STEP_H).astype(int)

    def hourly(key: str) -> np.ndarray:
        v = np.array([_num(x) for x in (plan.get(key) or [])[:hours]] + [np.nan] * hours)[:hours]
        return v[hour]

    zero = np.zeros(n)

    def effect(room: float = 0.0, ta: Any = zero, gain: Any = zero, power: Any = zero, valve: Any = None) -> float:
        # the model is linear: the difference of an input gives the difference of the room
        return float(tn.simulate(p, room, 0.0, np.nan_to_num(ta), np.nan_to_num(gain),
                                 power=np.nan_to_num(power), valve=valve)[0][-1])

    heat = np.diff(np.interp(edges, log.t, log.energy)) / tn.STEP_H
    plan_sun = hourly("pv_kw")
    sun = [sun_gain(p, log, mid, v) for v in (np.where(np.isfinite(plan_sun), log.at("sun", mid), 0.0), np.nan_to_num(plan_sun))]
    share = hourly("valve_share")
    causes = {"heat_k": effect(power=heat - hourly("heat_kw")),
              "sun_k": effect(gain=sun[0] - sun[1]),
              "outdoor_k": effect(ta=log.at("outdoor", mid) - hourly("outdoor")),
              "valve_k": effect(valve=np.nan_to_num(log.at("valve", mid) - share)) if np.isfinite(share).all() else None,
              "start_k": effect(room=log.room_at(t0) - row["start"]) if np.isfinite(row["start"]) else 0.0}
    diff = log.room_at(t1) - planned
    out = {"kind": kind, "t": round(t0, 0), "start": datetime.fromtimestamp(t0, tz=timezone.utc).isoformat(),
           "hours": hours, "planned_c": round(planned, 3), "room_c": round(log.room_at(t1), 3), "diff_k": round(diff, 3),
           "heat_kwh": round(float(heat.sum() * tn.STEP_H), 2),
           "extra_kwh": round(float((heat - hourly("heat_kw")).sum() * tn.STEP_H), 2)}
    out.update({k: None if v is None else round(v, 3) for k, v in causes.items()})
    out["at_plan_heat_k"] = round(diff - causes["heat_k"], 3)
    out["rest_k"] = round(diff - sum(v for v in causes.values() if v is not None), 3)
    out["fire"] = log.any("fire", t0 - FIRE_BEFORE_S, t1)
    out["airing"] = log.any("airing", t0, t1)
    return out


def collect(rows: List[Dict[str, Any]], p: tn.TwoNodeParams, after: Dict[str, float]) -> List[Dict[str, Any]]:
    """The finished lowerings, raises, checks and violations in the cycles, ``after``: the last one known of each kind."""
    if not rows:
        return []
    log, end, out = _Log(rows), rows[-1]["t"], []
    checked = after.get("check", 0.0)
    busy = {k: after.get(k, 0.0) for k in ("lowering", "raise")}
    for r in rows:
        if r["plan"] is None:
            continue
        slot = r["t"] // CHECK_EVERY_S
        if slot > checked // CHECK_EVERY_S and r["t"] + 3600.0 * CHECK_H <= end \
                and min(len(r["plan"][k]) for k in ("heat_kw", "room_end_of_hour")) >= CHECK_H:
            checked = r["t"]
            out.append(judge(r, CHECK_H, log, p, "check"))
        for kind in busy:
            if r["t"] < busy[kind]:
                continue
            point = low_point(r) if kind == "lowering" else high_point(r)
            if point is None:
                continue
            h, source = point if isinstance(point, tuple) else (point, None)
            if r["t"] + 3600.0 * h > end or len(r["plan"]["heat_kw"]) < h:
                busy[kind] = np.inf             # still running: the next day judges it
                continue
            busy[kind] = r["t"] + 3600.0 * h
            found = judge(r, h, log, p, kind)
            if found is not None and source:
                found["source"] = source
            out.append(found)
    out += violations.collect(rows, log, p, after.get("violation", 0.0))
    out += overshoot.collect(rows, log, p, after.get("overshoot", 0.0))
    return [r for r in out if r is not None]


def maybe_update(log_path: str, now: float, force: bool = False) -> Optional[int]:
    """Once a day, only while switched on: add the finished ones.  The first run reads the whole cycle log."""
    if not config.LOWERING_LOG:
        return None
    day = int(now // 86400.0)
    if not force and _STATE.get("day") == day:
        return None
    _STATE["day"] = day
    from .observer import active_params
    known = records()
    after = {k: max((r["_t" if k == "check" else "_end"] for r in known if r.get("kind") == k), default=0.0)
             for k in KINDS}
    rows = read_log(log_path, min(after.values()) - READ_BEFORE_S)
    new = collect(rows, active_params()[0], after)
    if new:
        _save([r for r in known if r["_t"] >= now - KEEP_DAYS * 86400.0] + new)
        _STATE.pop("records", None)
    LOGGER.info("Lowering log: %d new entries", len(new))
    return len(new)


def _mean(rows: Sequence[Dict[str, Any]], key: str) -> Optional[Dict[str, float]]:
    """Mean over the days with its standard error: entries of one day are not independent."""
    from . import location
    days: Dict[Any, List[float]] = {}
    for r in rows:
        days.setdefault(datetime.fromtimestamp(r["_end"], location.tz()).date(), []).append(float(r[key]))
    v = [sum(x) / len(x) for x in days.values()]
    if len(v) < 2:
        return None
    return {"mean": float(np.mean(v)), "se": float(np.std(v, ddof=1) / len(v) ** 0.5), "days": len(v)}


def summary() -> Dict[str, Any]:
    """Means without fires (an airing stays in, false ones are frequent), and the unexplained part by the time of day."""
    from . import location
    clean = [r for r in records() if not r.get("fire")]
    keys = ("diff_k", "extra_kwh", "at_plan_heat_k", "rest_k")

    def means(rows: List[Dict[str, Any]]) -> Dict[str, Any]:
        return {"count": len(rows), **{k: _mean(rows, k) for k in keys}}

    checks = [r for r in clean if r.get("kind") == "check"]
    morning = [datetime.fromtimestamp(r["_end"], location.tz()).hour in MORNING for r in checks]
    return {**means([r for r in clean if r.get("kind") == "lowering"]),
            "raise": means([r for r in clean if r.get("kind") == "raise"]),
            "violations": violations.summary([r for r in records() if r.get("kind") == "violation"]),
            "overshoot": overshoot.summary([r for r in records() if r.get("kind") == "overshoot"]),
            "morning": _mean([r for r, m in zip(checks, morning) if m], "rest_k"),
            "other": _mean([r for r, m in zip(checks, morning) if not m], "rest_k")}
