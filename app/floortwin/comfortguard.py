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
"""

from __future__ import annotations

import math
from typing import Any, Dict, Optional, Sequence

MIN_BAND_K = 0.1          # edge at least this far below the target (tiny bands would trigger always)
RECOVER_K = 0.1           # ends when the room is this far above the edge again
WAIT_EXTRA_MIN = 10.0     # start delay at the maximum setpoint + one cycle
WAIT_MIN_MIN, WAIT_MAX_MIN = 30.0, 90.0
WAIT_DEFAULT_MIN = 60.0   # without the start-estimate sensor
MAX_WAIT_MIN = 180.0      # the compressor did not start in this time: give up (logged)
HOLD_GM_SHARE = 0.5
HOLD_MAX_MIN = 120.0      # a held start that never comes is released after this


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
           wait_min: float) -> Dict[str, Any]:
    """Decide the comfort start for this cycle; ``st`` is kept between cycles.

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
        elif room >= edge_c + RECOVER_K and falls_in is None:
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
