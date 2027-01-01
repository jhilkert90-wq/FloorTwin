"""Lead the heat pump while cooling (0.139.0, under trial, ``cooling_control_enabled``).

One controller for cooling, whatever ``storage_mode`` says: :mod:`floortwin.coolplan` says when to cool, this module
turns that into a supply setpoint, as :mod:`floortwin.hpdrive` does for heating.

A heat pump like the NIBE integrates degree minutes (GM) while cooling, too: they change by (supply − setpoint) per
minute, the compressor starts at ``cooling_gm_start`` and stops at 0.  Measured May to October 2026: slope 0.99, start
about 3 minutes after the limit, a higher stage from about 50 GM above it while the supply has room to its limit.  So:

* **start:** setpoint below the supply, the GM reach the start value within one cycle;
* **run:** setpoint at the supply, the GM stay ``RUN_ABOVE_GM`` above the start value: the smallest stage, a long run;
* **stop:** setpoint above the supply until the compressor stands;
* **idle:** the GM rest near ``IDLE_GM``, so that the next start needs no long way.

The setpoint never goes below the supply limit (heat pump, dew point).  Without degree minutes the setpoint alone asks
for cooling or not.
"""

from __future__ import annotations

import math
from typing import Any, Dict, Optional

from . import config
from .observer import num, rnd

RUN_ABOVE_GM = 25.0             # target while running above the start value
START_ABOVE_GM = 15.0           # a start aims this far past the start value
IDLE_GM = 10.0
CYCLE_MIN = 10.0
PUSH_MAX_K = 6.0                # start and stop
RUN_PUSH_K = 1.5                # while running
RUN_MIN = 30.0                  # the GM go to their target in about this many minutes
STOP_MIN_K = 1.0
HIGHEST_C = 30.0                # of a setpoint that asks for no cooling
MIN_RUN_S = 3600.0              # a run goes on at least this long, except at the supply limit
MIN_PAUSE_S = 3600.0
START_TRY_S = 5400.0            # the compressor did not start within this: wait a pause and try again
SWITCHES = 12                   # kept for the page
FRESH_S = 1800.0                # in the first half hour the supply still falls: lead by the one expected


def gm_now(ha: Any, states: Dict[str, Any], est: Optional[Dict[str, Any]]) -> Optional[float]:
    entity = str(config.COOLING_GM_ENTITY or "").strip()
    return num(ha.get_state(entity, states)) if entity else num((est or {}).get("gm_now"))


def _age(st: Dict[str, Any], key: str, now: float) -> float:
    """Seconds since; inf when unknown or the clock was set back."""
    t = num(st.get(key))
    return now - t if t is not None and now >= t else math.inf


def is_on(st: Dict[str, Any]) -> bool:
    return bool(st.get("on"))


def _switch(st: Dict[str, Any], now: float, on: bool, why: Optional[str]) -> None:
    if on != is_on(st):
        st.update(on=on, since=float(now), seen=False, why=why)
        st["log"] = (st.get("log") or [])[1 - SWITCHES:] + [{"t": float(now), "on": on, "why": why}]


def decide(st: Dict[str, Any], now: float, plan: Optional[Dict[str, Any]], runs: bool, supply: Optional[float],
           limit: float, dhw: bool, blocked: Optional[str] = None) -> Dict[str, Any]:
    """Cool now or not.  ``plan`` is made for the state before (``is_on``); ``blocked``: a reason not to cool at all."""
    age = _age(st, "since", now)
    if not math.isfinite(age):                                   # new, or the clock was set back: this state begins now
        st["since"] = float(now)
        age = math.inf if not is_on(st) else 0.0
    if is_on(st):
        if dhw:                                                  # hot water first, the run goes on afterwards
            st.update(since=float(now), seen=False)
        elif runs:
            st["seen"] = True
        if blocked:
            _switch(st, now, False, blocked)
        elif dhw:
            pass
        elif supply is not None and runs and supply <= limit:
            _switch(st, now, False, "supply_limit")
        elif st.get("seen") and not runs:
            _switch(st, now, False, "heat_pump")
        elif not st.get("seen") and age > START_TRY_S:
            _switch(st, now, False, "no_start")
        elif plan and plan.get("action") == "stop" and (age >= MIN_RUN_S or plan.get("ends_by") == "supply_limit" or not runs):
            _switch(st, now, False, plan.get("ends_by"))
    elif plan and plan.get("action") == "start" and not blocked and not dhw and age >= MIN_PAUSE_S:
        _switch(st, now, True, "plan")
    return {"on": is_on(st), "why": st.get("why"), "since": st.get("since"), "log": list(st.get("log") or [])}


def setpoint(on: bool, runs: bool, supply: Optional[float], expected: Optional[float], gm: Optional[float], limit: float,
             run_s: float = math.inf) -> Dict[str, Any]:
    """Supply setpoint [°C].  ``expected``: supply at the smallest stage; ``run_s``: seconds since the start."""
    if supply is None:
        return {"phase": "no_supply", "setpoint": None}
    start = float(config.COOLING_GM_START)
    lowest = supply if expected is None else expected
    if on and runs:
        phase, ref = "run", min(supply, lowest) if run_s < FRESH_S else supply
        raw = ref if gm is None else ref + max(-RUN_PUSH_K, min(RUN_PUSH_K, (gm - start - RUN_ABOVE_GM) / RUN_MIN))
    elif on:
        phase = "start"
        # degree minutes unknown: gently first, then firmly, because they fell far below 0 in a long pause
        raw = (min(supply, lowest) - 1.0 if run_s < FRESH_S else supply - PUSH_MAX_K) if gm is None else supply - max(0.5, min(PUSH_MAX_K, (start + START_ABOVE_GM - gm) / CYCLE_MIN))
    elif runs:
        phase = "stop"
        raw = supply + (3.0 if gm is None else max(STOP_MIN_K, min(PUSH_MAX_K, gm / CYCLE_MIN)))
    else:
        phase = "idle"
        raw = supply + (2.0 if gm is None else max(-1.0, min(PUSH_MAX_K, (gm - IDLE_GM) / CYCLE_MIN)))
    digits = max(0, int(config.OUTLET_ROUND_DIGITS))
    low = math.ceil(round(limit * 10 ** digits, 6)) / 10 ** digits         # never rounded below the limit
    value = max(low, round(min(raw, max(HIGHEST_C, low)), digits))
    return {"phase": phase, "setpoint": value, "raw": rnd(raw, 2), "gm": rnd(gm, 0)}
