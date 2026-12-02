"""Blocking processes (DHW, defrost, disinfection, boost heater) and grace.

During blocking FloorTwin shows the heat pump what it wants (0.19.1, see
``FloorTwin._blocking_setpoint``): no heat wanted → screed − off_margin (the
degree minutes rise above 0); heat wanted → GM-neutral (DHW: the actual supply;
defrost: the setpoint from before).  The ``grace_minutes`` after a block are only
reported (status 5); the heat pump drive decides the outlet.  The observer
keeps running all the time (DHW minutes count as no heat into the floor).
"""

from __future__ import annotations

from typing import Any, Dict, List, Tuple

from . import config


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
