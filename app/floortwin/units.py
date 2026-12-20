"""Sensor units (0.79.0): every input is converted to FloorTwin's units when it is read.

FloorTwin computes in W (power), °C (temperatures) and l/min (flow).  Home Assistant sensors may
report kW, °F, K, l/h or m³/h; a power sensor in kW was read 1000× too small before.  Only the
configured input entities are converted (FloorTwin's own output sensors keep their values), and an
unknown or missing unit counts as FloorTwin's unit.
"""

from __future__ import annotations

import logging
from typing import Any, Callable, Dict, Optional, Set

from . import config

LOGGER = logging.getLogger(__name__)
KNOWN = {"power": {"w", "kw", "mw"}, "temperature": {"°c", "c", "celsius", "°f", "f", "fahrenheit", "k", "kelvin"},
         "flow": {"l/min", "lpm", "l/h", "m³/h", "m3/h", "l/s"}}
_WARNED: Set[str] = set()

POWER_KEYS = ("thermal_power_entity", "power_consumption_entity", "pv_power_entity", "household_power_entity")
TEMP_KEYS = ("indoor_temp_entity", "outdoor_temp_entity", "outlet_temp_entity", "inlet_temp_entity",
             "target_indoor_temp_entity", "target_indoor_temp_cooling_entity", "fireplace_temp_entity",
             "hp_source_temperature_entity", "hp_evaporator_temperature_entity", "hp_supply_setpoint_entity",
             "dhw_load_temp_entity", "dhw_top_temp_entity")
FLOW_KEYS = ("flow_rate_entity",)

_POWER = {"w": 1.0, "kw": 1000.0, "mw": 1.0e6}
_FLOW = {"l/min": 1.0, "lpm": 1.0, "l/h": 1.0 / 60.0, "m³/h": 1000.0 / 60.0, "m3/h": 1000.0 / 60.0,
         "l/s": 60.0}


def _norm(unit: Any) -> str:
    return str(unit or "").strip().lower().replace(" ", "")


def converter(kind: str, unit: Any) -> Optional[Callable[[float], float]]:
    """Function to FloorTwin's unit for ``kind`` (power / temperature / flow); None = no change."""
    u = _norm(unit)
    if not u:
        return None
    if kind == "power" and u in _POWER and _POWER[u] != 1.0:
        f = _POWER[u]
        return lambda v: v * f
    if kind == "temperature":
        if u in ("°f", "f", "fahrenheit"):
            return lambda v: (v - 32.0) / 1.8
        if u in ("k", "kelvin"):
            return lambda v: v - 273.15
        return None
    if kind == "flow" and u in _FLOW and _FLOW[u] != 1.0:
        f = _FLOW[u]
        return lambda v: v * f
    return None


def kinds() -> Dict[str, str]:
    """{entity_id: kind} of the configured inputs."""
    out: Dict[str, str] = {}
    for keys, kind in ((POWER_KEYS, "power"), (TEMP_KEYS, "temperature"), (FLOW_KEYS, "flow")):
        for k in keys:
            ent = str(getattr(config, k.upper(), "") or "")
            if ent:
                out[ent] = kind
    return out


def convert(entity_id: str, value: float, unit: Any) -> float:
    """``value`` of ``entity_id`` in FloorTwin's unit (unchanged for entities that are no input)."""
    kind = kinds().get(entity_id)
    if not kind:
        return value
    u = _norm(unit)
    if u and u not in KNOWN[kind] and entity_id not in _WARNED:
        _WARNED.add(entity_id)
        LOGGER.warning("%s: unit %r is unknown for a %s sensor; the value is used as it is", entity_id, unit, kind)
    fn = converter(kind, unit)
    return fn(value) if fn else value


def unit_of(state: Optional[Dict[str, Any]]) -> Optional[str]:
    return ((state or {}).get("attributes") or {}).get("unit_of_measurement")


def convert_history(raw: Any, unit_for: Callable[[str], Any]) -> Any:
    """Convert the numeric states of a ``/api/history`` answer in place (lists of state records).

    History is fetched without attributes, so ``unit_for(entity_id)`` gives the entity's current unit.
    """
    if not isinstance(raw, list):
        return raw
    kmap = kinds()
    for series in raw:
        if not isinstance(series, list) or not series:
            continue
        ent = (series[0] or {}).get("entity_id") if isinstance(series[0], dict) else None
        kind = kmap.get(ent or "")
        fn = converter(kind, unit_for(ent)) if kind else None
        if fn is None:
            continue
        for rec in series:
            if not isinstance(rec, dict):
                continue
            try:
                rec["state"] = repr(fn(float(rec.get("state"))))
            except (TypeError, ValueError):
                pass
    return raw
