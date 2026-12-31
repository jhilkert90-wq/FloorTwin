"""Blocking processes (DHW, defrost, disinfection, boost heater) and grace.

During blocking FloorTwin shows the heat pump what it wants (0.19.1, see
``FloorTwin._blocking_setpoint``): no heat wanted → screed − off_margin (the
degree minutes rise above 0); heat wanted → GM-neutral (DHW: the actual supply;
defrost: the setpoint from before).  The ``grace_minutes`` after a block are only
reported (status 5); the heat pump drive decides the outlet.  The observer
keeps running all the time (DHW minutes count as no heat into the floor).

A status that hangs on "on" (0.133.2) blocks for ``MAX_ON_H`` at most, see :func:`hanging`.
"""

from __future__ import annotations

from typing import Any, Dict, List, Tuple

from . import config

# 0.133.2: no hot-water charge or disinfection takes longer than this, and no defrost either.
MAX_ON_H, MAX_DEFROST_H = 6.0, 2.0
SEEN_GAP_S = 5400.0            # a longer time without a cycle: the status may have been off in between


def max_on_h(entity: str) -> float:
    """An entity that also stands for hot water (one status for everything) may be on for as long as a charge."""
    only_defrost = entity == config.DEFROST_STATUS_ENTITY and config.blocking_entities().count(entity) == 1
    return MAX_DEFROST_H if only_defrost else MAX_ON_H


def hanging(state: Dict[str, Any], now: float, on: Dict[str, Any]) -> Dict[str, float]:
    """0.133.2: {entity: hours on} of the status entities that are on for longer than any charge or defrost takes.

    ``on``: entity → on / off now (None: no value).  Such a status hangs: a helper nobody switched back because Home
    Assistant restarted in the middle, or the wrong entity.  While it counted, FloorTwin sent the measured supply as
    the setpoint, so nobody controlled the heat; in a simulation the room was 2 K too warm after a day."""
    before = state.get("status_on")
    before = before if isinstance(before, dict) else {}
    keep: Dict[str, Any] = {}
    out: Dict[str, float] = {}
    for e, v in on.items():
        if not v:
            continue
        try:
            since, seen = (float(x) for x in before[e])
        except (KeyError, TypeError, ValueError):
            since = seen = now
        if not (since <= seen and 0.0 <= now - seen <= SEEN_GAP_S):      # also after the clock was set back
            since = now
        keep[e] = [since, now]
        if now - since >= max_on_h(e) * 3600.0:
            out[e] = (now - since) / 3600.0
    state["status_on"] = keep
    return out


def blocking_reasons(ha: Any, states: Dict[str, Any]) -> List[str]:
    seen: List[str] = []
    for e in config.blocking_entities():          # the same entity may be configured more than once
        if e not in seen and ha.get_state(e, states, is_binary=True):
            seen.append(e)
    return seen


def update(state: Dict[str, Any], now: float, reasons: List[str]) -> Tuple[bool, bool]:
    """Track blocking in ``state``; returns (blocking, grace)."""
    if reasons:
        state.update(blocking=True, blocking_reasons=reasons, blocking_end=None)
        return True, False
    if state.get("blocking"):
        state.update(blocking=False, blocking_end=float(now))
    end = state.get("blocking_end")
    grace = end is not None and now - float(end) < float(config.GRACE_MINUTES) * 60.0
    if end is not None and not grace:
        state["blocking_end"] = None
    return False, bool(grace)
