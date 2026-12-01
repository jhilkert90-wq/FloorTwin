"""Building heat load from the two-node model (``sensor.floortwin_building_load_kw``).

FloorTwin's counterpart of the legacy ``sensor.ml_heating_building_curve_kw``:

    load [kW] = U · (target − outdoor)        heating
    load [kW] = U · (outdoor − target)        cooling

U is the fitted heat-loss coefficient of the two-node model (room to outside,
kW/K).  Like the legacy sensor, the state ignores all gains (PV, fireplace,
people, base gain).  The attributes add the load with the model's base gain
q0, the net load with the current gains (what the heat pump has to deliver in
steady state now), the balance outdoor temperatures and the curve over the
outdoor temperature (legacy attribute names ``<mode>_outdoor_temps``,
``<mode>_values``, ``<mode>_poly_coeffs`` …).
"""

from __future__ import annotations

from typing import Any, Dict, Optional

import numpy as np

from . import model as tn

ENTITY = "sensor.floortwin_building_load_kw"
HEATING_RANGE = (-20.0, 20.0)
COOLING_RANGE = (10.0, 40.0)


def load_kw(p: tn.TwoNodeParams, target: float, outdoor: float, mode: str = "heating") -> float:
    """Load without gains; positive = demand in the mode."""
    delta = (outdoor - target) if mode == "cooling" else (target - outdoor)
    return float(p.u) * delta


def attributes(p: tn.TwoNodeParams, target: float, outdoor: float, mode: str,
               gain_now_kw: Optional[float] = None, params_source: str = "") -> Dict[str, Any]:
    u = float(p.u)
    sign = -1.0 if mode == "cooling" else 1.0
    low, high = COOLING_RANGE if mode == "cooling" else HEATING_RANGE
    grid = np.arange(low, high + 0.5, 1.0)
    values = [load_kw(p, target, t, mode) for t in grid]
    # linear curve: load = a1 · outdoor + a0 (legacy layout a4..a0)
    a1, a0 = -sign * u, sign * u * target
    attrs: Dict[str, Any] = {
        "climate_mode": mode,
        "target_indoor": round(target, 2),
        "outdoor_temp": round(outdoor, 2),
        "heat_loss_coefficient_kw_per_k": round(u, 4),
        "params_source": params_source,
        # with the model's constant base gain q0 (people, appliances; negative = extra loss)
        "load_with_base_gain_kw": round(load_kw(p, target, outdoor, mode) - sign * float(p.q0), 3),
        "no_gains_zero_load_outdoor_temp": round(target, 2),
        "base_gain_kw": round(float(p.q0), 3),
        "base_gain_zero_load_outdoor_temp": round(target - sign * float(p.q0) / u, 2) if u > 0 else None,
        f"{mode}_target_indoor": round(target, 2),
        f"{mode}_outdoor_temps": [round(float(t), 1) for t in grid],
        f"{mode}_values": [round(v, 2) for v in values],
        f"{mode}_poly_coeffs": [0.0, 0.0, 0.0, round(a1, 6), round(a0, 6)],
        f"{mode}_poly_degree": 1,
        f"{mode}_coef_x1": round(a1, 6),
        f"{mode}_coef_x0": round(a0, 6),
    }
    if gain_now_kw is not None:
        # steady-state heat the floor has to deliver now: losses minus all current gains
        attrs["current_gains_kw"] = round(float(gain_now_kw), 3)
        attrs["net_load_now_kw"] = round(load_kw(p, target, outdoor, mode) - sign * float(gain_now_kw), 3)
    return attrs


def publish(pub: Any, p: tn.TwoNodeParams, target: Optional[float], outdoor: Optional[float], mode: str,
            gain_now_kw: Optional[float] = None, params_source: str = "") -> Optional[float]:
    if target is None or outdoor is None or not p.u or p.u <= 0:
        return None
    mode = "cooling" if mode == "cooling" else "heating"
    value = load_kw(p, target, outdoor, mode)
    pub.own(ENTITY, value, attributes(p, target, outdoor, mode, gain_now_kw, params_source), digits=3)
    return value
