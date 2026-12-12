"""Wind speed (0.76.0): unit handling, the measured value now and the forecast.

Wind adds a heat loss ``uw · wind · (room − outdoor)`` (:func:`floortwin.model.wind_gain`).  The
measured speed comes from ``wind_speed_entity``; the forecast from the weather entity's hourly
forecast (``wind_speed`` in its ``wind_speed_unit``).  Everything inside FloorTwin is in m/s.
"""

from __future__ import annotations

from typing import Any, Dict, Optional

from . import config

TO_MS = {"m/s": 1.0, "km/h": 1.0 / 3.6, "kmh": 1.0 / 3.6, "mph": 0.44704, "kn": 0.514444, "kt": 0.514444,
         "knots": 0.514444, "ft/s": 0.3048}


def entity() -> str:
    return str(getattr(config, "WIND_SPEED_ENTITY", "") or "").strip()


def configured() -> bool:
    return bool(entity())


def factor(unit: Any) -> float:
    """m/s per unit; unknown or missing units count as m/s."""
    return TO_MS.get(str(unit or "m/s").strip().lower(), 1.0)


def unit_of(state: Optional[Dict[str, Any]], attr: str = "unit_of_measurement") -> Optional[str]:
    return ((state or {}).get("attributes") or {}).get(attr)


def now_ms(ha: Any, states: Optional[Dict[str, Any]]) -> Optional[float]:
    """Measured wind speed now [m/s], None without a sensor or value."""
    ent = entity()
    if not ent or not states:
        return None
    v = ha.get_state(ent, states)
    if not isinstance(v, (int, float)):
        return None
    return max(0.0, float(v) * factor(unit_of(states.get(ent))))


def history_factor(ha: Any) -> float:
    """m/s per unit of the wind sensor's history (its current unit)."""
    ent = entity()
    if not ent or not hasattr(ha, "get_entity"):
        return 1.0
    try:
        return factor(unit_of(ha.get_entity(ent)))
    except Exception:                                   # noqa: BLE001
        return 1.0
