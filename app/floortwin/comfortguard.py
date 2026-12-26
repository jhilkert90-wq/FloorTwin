"""Comfort start (0.83.0): start the heat pump before the room leaves the band.

The storage plan may plan the room right at the lower band edge (target − ``price_expensive_offset_k``).
The NIBE needs time to start, though: its degree minutes must fall to the start value first
(owner's night 15./16.12.: GM +54 → −200 took about an hour), and a model error of 0.05–0.1 K
then takes the room below the band.  This guard looks at the room without any heat (the observer's
model) over the start delay; if it would fall below the edge in that time and the compressor is
off, the comfort start begins:

* the plan's first hour is held on (at least the minimum heat; the normal soft start applies);
* until the compressor runs, the drive pushes the supply setpoint to ``clamp_max_abs`` so the
  degree minutes fall as fast as possible.

It ends once the compressor runs (the plan's minimum run then keeps it going), once the room is
back at the edge + ``RECOVER_K`` without a predicted fall below it, or after ``MAX_WAIT_MIN``.

Start hold (owner's choice, 0.83.0): a start the plan announced is not withdrawn while the room is
below the edge or once the degree minutes have gone at least ``HOLD_GM_SHARE`` of the way to the start.

After-fall (0.113.0, ``comfort_start_after_fall``, under trial): the first heat goes into the screed, so the
room keeps falling for a while after the compressor started, and in a pause it can fall faster than the
model expects.  :func:`expected_low` therefore takes the *measured* room, its fall over the last hour
carried on until the start, and the after-fall learned from the last starts (:func:`observe`).  The rules
above stay; this only adds an earlier start.  Not during a fire or an airing, and only while the room falls.
"""

from __future__ import annotations

import math
from typing import Any, Dict, List, Optional, Sequence

import numpy as np

MIN_BAND_K = 0.1          # edge at least this far below the target (tiny bands would trigger always)
RECOVER_K = 0.1           # ends when the room is this far above the edge again
WAIT_EXTRA_MIN = 10.0     # start delay at the maximum setpoint + one cycle
WAIT_MIN_MIN, WAIT_MAX_MIN = 30.0, 90.0
WAIT_DEFAULT_MIN = 60.0   # without the start-estimate sensor
MAX_WAIT_MIN = 180.0      # the compressor did not start in this time: give up (logged)
HOLD_GM_SHARE = 0.5
HOLD_MAX_MIN = 120.0      # a held start that never comes is released after this
TREND_MIN = 60.0          # the fall of the measured room is taken over this time ...
TREND_POINTS = 4          # ... from at least this many readings that cover half of it
FALL_MIN_K_H, FALL_MAX_K_H = 0.02, 0.15      # slower: the room holds; faster: rather an open window
AFTER_DEFAULT_K, AFTER_MIN_K, AFTER_MAX_K = 0.10, 0.05, 0.20
AFTER_H = 3.0             # the lowest room within this time after a start
AFTER_STARTS, AFTER_KEEP = 8, 40             # learned from this many starts on, from the last ones
AFTER_QUANTILE = 75.0     # enough for three of four starts
GAP_MIN = 30.0            # a longer pause of the cycles: the change of the compressor is not a start seen
EVENT_MIN_S, EVENT_MAX_H, EVENT_KEEP = 600.0, 12.0, 20


def edge(target: float, expensive_k: float) -> float:
    """Lower band edge the guard protects."""
    return float(target) - max(float(expensive_k), MIN_BAND_K)


def start_delay_min(minutes_at_max: Optional[float]) -> float:
    """Minutes until the compressor can run when the setpoint goes to the maximum now."""
    if minutes_at_max is None or not math.isfinite(float(minutes_at_max)):
        return WAIT_DEFAULT_MIN
    return min(WAIT_MAX_MIN, max(WAIT_MIN_MIN, float(minutes_at_max) + WAIT_EXTRA_MIN))


def below_in(room_free: Sequence[float], edge_c: float, step_min: float, horizon_min: float) -> Optional[float]:
    """Minutes until the room without heat first falls below ``edge_c`` within ``horizon_min`` (None: not)."""
    n = int(math.ceil(horizon_min / step_min))
    for k, v in enumerate(list(room_free)[:max(1, n)]):
        if v is not None and float(v) < edge_c:
            return (k + 1) * step_min
    return None


def update(st: Dict[str, Any], now: float, *, enabled: bool, running: bool, blocked: bool,
           room: Optional[float], edge_c: float, room_free: Sequence[float], step_min: float,
           wait_min: float, low: Optional[float] = None, after_k: float = 0.0) -> Dict[str, Any]:
    """Decide the comfort start for this cycle; ``st`` is kept between cycles.

    ``low`` (0.113.0): expected lowest room with the after-fall ``after_k``, None: not used.
    Returns ``active`` (hold the plan's first hour, push the setpoint), ``reason`` and the numbers
    for the texts.  ``st["last"]`` keeps the last finished comfort start."""
    out: Dict[str, Any] = {"active": False, "edge": round(edge_c, 2), "wait_min": round(wait_min, 1)}
    if not enabled or room is None:
        if st.get("since") is not None:
            _end(st, now, "disabled")
        return out
    falls_in = below_in(room_free, edge_c, step_min, wait_min)
    out["falls_in_min"] = falls_in
    if st.get("since") is not None:
        waited = (now - float(st["since"])) / 60.0
        if running:
            _end(st, now, "started")
        elif waited > MAX_WAIT_MIN:
            _end(st, now, "timeout")
        elif room >= edge_c + RECOVER_K + (after_k if st.get("reason") == "after_fall" else 0.0) \
                and falls_in is None and (low is None or low >= edge_c):
            _end(st, now, "recovered")
        else:
            out.update(active=True, reason=st.get("reason"), since=st["since"], waited_min=round(waited, 1))
            return out
        out["ended"] = st["last"]["end"]
        return out
    if running or blocked:
        return out
    if room < edge_c:
        reason = "below"
    elif falls_in is not None:
        reason = "forecast"
    elif low is not None and low < edge_c:
        reason = "after_fall"
    else:
        return out
    st.update(since=float(now), reason=reason, room=round(float(room), 2), edge=round(edge_c, 2),
              falls_in_min=falls_in)
    out.update(active=True, reason=reason, since=float(now), waited_min=0.0, started_now=True)
    return out


def _end(st: Dict[str, Any], now: float, why: str) -> None:
    st["last"] = {"since": st.get("since"), "end_at": float(now), "end": why, "reason": st.get("reason"),
                  "room": st.get("room"), "edge": st.get("edge")}
    for k in ("since", "reason", "room", "edge", "falls_in_min"):
        st.pop(k, None)


def hold_start(prev: Dict[str, Any], now: float, *, running: bool, room: Optional[float], edge_c: float,
               gm_now: Optional[float], gm_start: Optional[float]) -> Optional[str]:
    """Why an announced start must not be withdrawn (None: the plan may move it)."""
    if running or not prev.get("start_announced"):
        return None
    at = prev.get("announced_at")
    if at is not None and (now - float(at)) / 60.0 > HOLD_MAX_MIN:
        return None
    if room is not None and room < edge_c:
        return "below_band"
    gm0 = prev.get("gm_at_announce")
    if gm0 is not None and gm_now is not None and gm_start is not None and float(gm0) > float(gm_start):
        if (float(gm0) - float(gm_now)) >= HOLD_GM_SHARE * (float(gm0) - float(gm_start)):
            return "gm_halfway"
    return None


# ------------------------------------------------------------------ after-fall (0.113.0)
def observe(st: Dict[str, Any], now: float, *, room: Optional[float], running: bool, disturbed: bool) -> None:
    """Keep the measured room of the last hour and learn how far it falls after a start.

    ``disturbed``: fire, airing or hot water – such a start teaches nothing."""
    gap = now - float(st.get("seen") or 0.0) > GAP_MIN * 60.0
    was = None if gap else st.get("ran")
    st.update(seen=float(now), ran=bool(running))
    if room is None:
        return
    room = float(room)
    rooms = [r for r in st.get("rooms") or [] if 0.0 <= now - r[0] <= TREND_MIN * 60.0 + 60.0 and r[0] < now]
    st["rooms"] = rooms + [[float(now), room]]
    if running and was is False and (fall_k_per_h(st) or 0.0) >= FALL_MIN_K_H:      # only out of a fall
        st["start"] = {"at": float(now), "room": room, "low": room}
    start = st.get("start")
    if start is None:
        return
    if disturbed or gap:
        st.pop("start")
    elif now - start["at"] <= AFTER_H * 3600.0:
        start["low"] = min(start["low"], room)
    else:
        st["falls"] = ((st.get("falls") or []) + [round(start["room"] - start["low"], 3)])[-AFTER_KEEP:]
        st.pop("start")


def after_fall_k(st: Dict[str, Any]) -> float:
    """How far the room falls after a start [K], learned from the last starts."""
    falls: List[float] = st.get("falls") or []
    if len(falls) < AFTER_STARTS:
        return AFTER_DEFAULT_K
    return float(np.clip(np.percentile(falls, AFTER_QUANTILE), AFTER_MIN_K, AFTER_MAX_K))


def fall_k_per_h(st: Dict[str, Any]) -> Optional[float]:
    """Fall of the measured room over the last hour [K/h], positive when it gets colder; None: unknown."""
    r = np.array(st.get("rooms") or [], dtype=float).reshape(-1, 2)
    if len(r) < TREND_POINTS or r[-1, 0] - r[0, 0] < TREND_MIN * 30.0:
        return None
    return float(-np.polyfit((r[:, 0] - r[-1, 0]) / 3600.0, r[:, 1], 1)[0])


def expected_low(st: Dict[str, Any], wait_min: float) -> Optional[float]:
    """Lowest room if the heat pump were called now: measured room (mean of the last two readings, its
    steps are 0.01 to 0.1 K), the fall until the start and the after-fall.  None: the room does not fall."""
    fall = fall_k_per_h(st)
    if fall is None or fall < FALL_MIN_K_H:
        return None
    room = float(np.mean([r[1] for r in st["rooms"][-2:]]))
    return room - min(fall, FALL_MAX_K_H) * wait_min / 60.0 - after_fall_k(st)


def note(st: Dict[str, Any], now: float, *, room: Optional[float], running: bool, low: Optional[float], edge_c: float,
         usual: bool) -> None:
    """For the page *Entwicklung*, also while switched off: when the after-fall would have started the heat
    pump, when the rules without it did (``usual``), when the compressor ran and how far the room fell."""
    ev = st.get("event")
    if ev is None:
        if running or low is None or low >= edge_c or room is None:
            return
        ev = st["event"] = {"at": float(now), "room": round(float(room), 2), "low": round(low, 2),
                            "edge": round(edge_c, 2), "min": float(room)}
    if room is not None:
        ev["min"] = min(ev["min"], float(room))
    if usual and not running and "run_at" not in ev:
        ev.setdefault("usual_at", float(now))
    if running:
        ev.setdefault("run_at", float(now))
    if "run_at" in ev and now - ev["run_at"] >= AFTER_H * 3600.0:
        ev["min"] = round(ev["min"], 2)
        if ev["run_at"] - ev["at"] >= EVENT_MIN_S:            # else the compressor was starting anyway
            st["events"] = ((st.get("events") or []) + [ev])[-EVENT_KEEP:]
        st.pop("event")
    elif "run_at" not in ev and now - ev["at"] > EVENT_MAX_H * 3600.0:
        st.pop("event")                          # it warmed up without heat
