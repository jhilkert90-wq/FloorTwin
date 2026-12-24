"""Heat the next defrost will take, already earned but not yet paid (``storage_defrost_due``, 0.110.0).

The storage plan knows defrosts only as an average: every planned kWh arrives times the learned net
factor.  The observer's screed, in contrast, follows the measured heat: between two defrosts it is
fuller than that average path, and right after a defrost it is back on it.  Shortly before a defrost
the plan therefore sees a surplus that the defrost is about to take away – on 2026-12-24 it planned a
one-hour pause 16 minutes before a defrost and dropped it 10 minutes into it.

The heat still due grows with the delivered heat, ``due += (1 − factor) · heat``, up to a little more
than one typical cycle loses; the defrost pays it back (heat taken and heat not delivered), its end
clears it.  A standing compressor clears it too: no defrost follows from standstill.
"""

from __future__ import annotations

from typing import Any, Dict, Optional

CAP_CYCLES = 1.5          # never more than this many typical cycle losses ...
CAP_KWH = 2.5             # ... nor this much


def update(st: Dict[str, Any], dt_h: float, delivered_kw: Optional[float], *, defrost: bool, running: bool,
           factor: Optional[float], cycle_loss_kwh: Optional[float] = None) -> float:
    """Book the interval that just ended; returns the heat still due [kWh].  ``st`` is persisted."""
    due = max(0.0, float(st.get("kwh") or 0.0))
    dt_h = min(1.0, max(0.0, float(dt_h)))
    if defrost:
        if not st.get("defrost"):                       # heat pump power before the defrost: what is missing now
            st["before_kw"] = float(st.get("kw") or 0.0)
            st["at_start_kwh"] = round(due, 3)
        elif delivered_kw is not None:
            due = max(0.0, due - max(0.0, float(st.get("before_kw") or 0.0) - float(delivered_kw)) * dt_h)
    elif st.get("defrost") or not running:
        due = 0.0
    elif delivered_kw is not None and delivered_kw > 0 and factor is not None:
        due += max(0.0, 1.0 - float(factor)) * float(delivered_kw) * dt_h
        cap = CAP_KWH if cycle_loss_kwh is None else min(CAP_KWH, CAP_CYCLES * max(0.0, float(cycle_loss_kwh)))
        due = min(due, cap)
    if not defrost and delivered_kw is not None and delivered_kw > 0:
        st["kw"] = round(float(delivered_kw), 3)
    st["defrost"] = bool(defrost)
    st["kwh"] = round(due, 4)
    return due
