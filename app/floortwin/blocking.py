"""Blocking processes (DHW, defrost, disinfection, boost heater) and grace.

During blocking nothing is sent.  After it ends, the last sent outlet is held
for ``grace_minutes`` while the supply returns from the DHW temperature; the
observer keeps running all the time (DHW minutes count as no heat into the
floor).
"""

from __future__ import annotations

from typing import Any, Dict, List, Tuple

from . import config


def blocking_reasons(ha: Any, states: Dict[str, Any]) -> List[str]:
    return [e for e in config.blocking_entities() if ha.get_state(e, states, is_binary=True)]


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
