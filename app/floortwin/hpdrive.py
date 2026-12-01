"""Drive the NIBE through its degree minutes (GM) so that the wanted heat really arrives.

The NIBE does not deliver heat in proportion to "outlet − screed".  It integrates
degree minutes, GM += (supply − required supply) per minute, capped at +100:

* compressor off until GM ≤ ``gm_start`` (e.g. −200);
* then standard frequency, a medium step and finally maximum power the deeper
  the GM go – the depth of the GM sets the power;
* off again at GM > 0.

Controller C (or the storage plan) decides the wanted heat ``demand_kw`` and an
outlet from the planning model (screed + heat / kw).  This module adapts that
outlet to the heat pump (0.16.0):

* **no heat wanted:** while the compressor still runs, C's deep "no heat" outlet
  (screed − ``off_margin_k``) lets the GM rise quickly above 0 so it stops; once
  it stands, the outlet goes just below the *measured* supply
  (``hp_off_below_supply_k``), so the GM rise slowly instead of by several GM
  per minute – the next start does not have to work off a mountain of GM;
* **heat wanted, compressor off:** the start is planned.  The allowed delay is
  ``hp_start_max_delay_min`` (longer for demands below ``hp_min_heat_kw``: these
  wait and then run a block at minimum power).  With the start-estimate sensor
  the outlet is set so the GM reach ``gm_start`` in time:
  supply + (GM now − GM start) / remaining minutes.  Without the sensor the
  outlet rises with the heat not delivered since the demand started;
* **compressor running:** the heat actually delivered (interval mean) is
  compared with the wanted heat; the shortfall is integrated into an outlet
  correction (``hp_heat_feedback_k_per_kwh``), so a shortfall raises the
  required supply (deeper GM, higher stage) and a surplus lowers it.  The heat
  pump is not steered towards GM 0 – it gets as much as the house needs.
"""

from __future__ import annotations

import math
from typing import Any, Dict, Optional

from . import config

RUNNING_KW = 0.3            # measured heat above this = compressor running (without the sensor)
MIN_REMAINING_MIN = 10.0    # never plan a start sooner than this (one cycle)
CORR_MIN_K, CORR_MAX_K = -4.0, 6.0
NO_SENSOR_BASE_K = 1.0      # without the sensor: start push above the supply ...
NO_SENSOR_K_PER_KWH = 1.0   # ... plus this per kWh of heat not delivered


def _num(v: Any) -> Optional[float]:
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    return f if math.isfinite(f) else None


def read_start_estimate(ha: Any, states: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """State and attributes of ``hp_start_estimate_entity`` (e.g. sensor.wp_minuten_bis_start_heizen)."""
    entity = str(config.HP_START_ESTIMATE_ENTITY or "")
    st = states.get(entity) if entity and states else None
    if not st:
        return None
    a = st.get("attributes") or {}
    out = {
        "minutes_to_start": _num(st.get("state")),
        "status": str(a.get("status") or "").lower() or None,
        "gm_now": _num(a.get("gm_now")),
        "gm_start": _num(a.get("gm_start")),
        "gm_stop": _num(a.get("gm_stop")),
        "supply": _num(a.get("supply_actual_c")),
        "required_supply": _num(a.get("required_supply_c")),
        "expected_runtime_min": _num(a.get("expected_runtime_min")),
    }
    return out if any(v is not None for v in out.values()) else None


def is_running(est: Optional[Dict[str, Any]], delivered_kw: Optional[float]) -> bool:
    if est and est.get("status") in ("running", "heating", "on"):
        return True
    if est and est.get("status") in ("waiting", "off", "idle", "stopped"):
        return False
    return delivered_kw is not None and delivered_kw >= RUNNING_KW


def minutes_to_start(est: Optional[Dict[str, Any]], supply: Optional[float], setpoint: float) -> Optional[float]:
    """Minutes until the GM reach ``gm_start`` at ``setpoint`` (None = unknown, inf = never)."""
    if not est or est.get("gm_now") is None or est.get("gm_start") is None or supply is None:
        return None
    gap = est["gm_now"] - est["gm_start"]
    if gap <= 0:
        return 0.0
    rate = setpoint - supply                    # GM fall by this per minute
    return gap / rate if rate > 1e-6 else math.inf


def drive(raw: float, demand_kw: float, off: bool, *, supply: Optional[float],
          est: Optional[Dict[str, Any]], delivered_kw: Optional[float], st: Dict[str, Any],
          now: float, frozen: bool = False) -> tuple:
    """(adapted outlet, info).  ``st`` is persisted (correction, waiting time)."""
    last_t = st.get("t")
    dt_h = min(0.5, max(0.0, (now - float(last_t)) / 3600.0)) if last_t else 0.0
    st["t"] = float(now)
    running = is_running(est, delivered_kw)
    supply = supply if supply is not None else (est or {}).get("supply")
    info: Dict[str, Any] = {"running": running, "demand_kw": round(demand_kw, 3),
                            "delivered_kw": None if delivered_kw is None else round(delivered_kw, 3),
                            "sensor": bool(est)}
    if est:
        info.update(gm_now=est.get("gm_now"), gm_start=est.get("gm_start"),
                    minutes_to_start_sensor=est.get("minutes_to_start"))
    if frozen:                                   # grace / outside hours: keep the state, change nothing
        info["phase"] = "frozen"
        return raw, info

    if off or demand_kw <= 0.0:
        st.update(corr=0.0, wait_since=None, deficit_kwh=0.0)
        info["phase"] = "off"
        if supply is None or running:
            # no measured supply, or the compressor still runs: C's deep "no heat" value, so the
            # GM rise quickly above 0 and the compressor stops (a soft value would keep it running)
            info["phase"] = "stopping" if running else "off"
            return raw, info
        # compressor off: just below the water temperature, so the GM rise slowly instead of
        # running up to +100 – the next start does not have to work off a mountain of GM
        out = supply - max(0.0, float(config.HP_OFF_BELOW_SUPPLY_K))
        info["off_outlet"] = round(out, 2)
        return out, info

    if running:
        st.update(wait_since=None, deficit_kwh=0.0)
        corr = float(st.get("corr") or 0.0)
        if delivered_kw is not None:
            k = max(0.0, float(config.HP_HEAT_FEEDBACK_K_PER_KWH))
            corr = min(CORR_MAX_K, max(CORR_MIN_K, corr + k * (demand_kw - delivered_kw) * dt_h))
        st["corr"] = corr
        info.update(phase="running", correction_k=round(corr, 3))
        return raw + corr, info

    # compressor off, heat wanted: plan the start
    st["corr"] = 0.0
    if st.get("wait_since") is None:
        st["wait_since"] = float(now)
        st["deficit_kwh"] = 0.0
    st["deficit_kwh"] = float(st.get("deficit_kwh") or 0.0) + demand_kw * dt_h
    waited = (now - float(st["wait_since"])) / 60.0
    p_min = max(0.1, float(config.HP_MIN_HEAT_KW))
    allowed = max(0.0, float(config.HP_START_MAX_DELAY_MIN)) * max(1.0, p_min / max(demand_kw, 1e-3))
    remaining = max(MIN_REMAINING_MIN, allowed - waited)
    info.update(phase="waiting_for_start", waited_min=round(waited, 1), allowed_delay_min=round(allowed, 1),
                deficit_kwh=round(st["deficit_kwh"], 3))
    if supply is None:
        return raw, info
    gm = minutes_to_start(est, supply, raw)
    if gm is not None:
        gap = max(0.0, est["gm_now"] - est["gm_start"])
        start_sp = supply + gap / remaining
        info["minutes_to_start_at_c"] = None if math.isinf(gm) else round(gm, 1)
    else:
        start_sp = supply + NO_SENSOR_BASE_K + NO_SENSOR_K_PER_KWH * st["deficit_kwh"]
    out = max(raw, start_sp)
    m_out = minutes_to_start(est, supply, out)
    info.update(start_outlet=round(start_sp, 2),
                minutes_to_start=None if m_out is None or math.isinf(m_out) else round(m_out, 1))
    return out, info
