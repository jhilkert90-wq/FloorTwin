"""Sensor units (0.79.0): every input is converted to FloorTwin's units when it is read.

FloorTwin computes in W (power), °C (temperatures) and l/min (flow).  Home Assistant sensors may
report kW, °F, K, l/h or m³/h; a power sensor in kW was read 1000× too small before.  Only the
configured input entities are converted (FloorTwin's own output sensors keep their values), and an
unknown or missing unit counts as FloorTwin's unit.
"""

from __future__ import annotations

import logging
from typing import Any, Callable, Dict, Optional, Set, Tuple

from . import config

LOGGER = logging.getLogger(__name__)
KNOWN = {"power": {"w", "kw", "mw"}, "temperature": {"°c", "c", "celsius", "°f", "f", "fahrenheit", "k", "kelvin"},
         "flow": {"l/min", "lpm", "l/h", "m³/h", "m3/h", "l/s"}}
_WARNED: Set[str] = set()

POWER_KEYS = ("thermal_power_entity", "power_consumption_entity", "pv_power_entity", "household_power_entity")
TEMP_KEYS = ("indoor_temp_entity", "outdoor_temp_entity", "outlet_temp_entity", "inlet_temp_entity",
             "target_indoor_temp_entity", "target_indoor_temp_cooling_entity", "fireplace_temp_entity",
             "hp_source_temperature_entity", "hp_evaporator_temperature_entity", "hp_supply_setpoint_entity",
             "dhw_load_temp_entity", "dhw_top_temp_entity", "fireplace_water_temp_entity")
FLOW_KEYS = ("flow_rate_entity",)

# Values no sensor of this kind can really have: a DS18B20 without contact reports −127 or 85, a value in °F without its
# unit reads as 70 °C in the living room.  Such a value counts as "no value" (missing sensor), never as a measurement.
# Wide on purpose: a cold empty house must be heated, and a thermostat turned "off" may report 4.5 °C or 0 as its target.
RANGES = {"indoor_temp_entity": (-20.0, 50.0), "target_indoor_temp_entity": (0.0, 45.0), "target_indoor_temp_cooling_entity": (0.0, 45.0),
          "outdoor_temp_entity": (-60.0, 65.0), "hp_source_temperature_entity": (-60.0, 65.0), "hp_evaporator_temperature_entity": (-70.0, 90.0),
          "outlet_temp_entity": (-30.0, 110.0), "inlet_temp_entity": (-30.0, 110.0), "hp_supply_setpoint_entity": (-30.0, 110.0),
          "dhw_load_temp_entity": (-20.0, 110.0), "dhw_top_temp_entity": (-20.0, 110.0), "fireplace_temp_entity": (-60.0, 1200.0),
          "fireplace_water_temp_entity": (-20.0, 110.0),
          **{k: (-1.0e6, 1.0e6) for k in POWER_KEYS}, "flow_rate_entity": (-1.0e4, 1.0e4)}
NUMBER_DOMAINS = ("sensor", "number", "input_number")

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


def limits() -> Dict[str, Tuple[float, float]]:
    """{entity_id: (lowest, highest) possible value}; an entity with two roles keeps the narrower range."""
    out: Dict[str, Tuple[float, float]] = {}
    for key, (lo, hi) in RANGES.items():
        ent = str(getattr(config, key.upper(), "") or "")
        if ent:
            a, b = out.get(ent, (lo, hi))
            out[ent] = (max(a, lo), min(b, hi))
    return out


def possible(entity_id: str, value: Any, unit: Any) -> bool:
    """False for a number of a configured input that cannot be a measurement (:data:`RANGES`)."""
    rng = limits().get(entity_id)
    if rng is None:
        return True
    try:
        v = convert(entity_id, float(value), unit)
    except (TypeError, ValueError):
        return True                                   # no number: judged elsewhere
    return rng[0] <= v <= rng[1]


def _kind(entity_id: str, unit: Any, known: Dict[str, str]) -> Optional[str]:
    """Kind of an entity.  Room, return and supply sensors of the circuit setup are no options, so they are not listed:
    their °F is converted all the same (K is not: without a role it is more likely a difference)."""
    return known.get(entity_id) or ("temperature" if _norm(unit) == "°f" else None)


def convert(entity_id: str, value: float, unit: Any) -> float:
    """``value`` of ``entity_id`` in FloorTwin's unit (unchanged for entities that are no input)."""
    kind = _kind(entity_id, unit, kinds())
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
    kmap, rngs = kinds(), limits()
    for series in raw:
        if not isinstance(series, list) or not series:
            continue
        ent = (series[0] or {}).get("entity_id") if isinstance(series[0], dict) else None
        if not ent or (ent not in kmap and str(ent).split(".", 1)[0] not in NUMBER_DOMAINS):
            continue                                  # a valve, a person: nothing to convert, no request for its unit
        unit = unit_for(ent)
        kind, rng = _kind(ent, unit, kmap), rngs.get(ent)
        fn = converter(kind, unit) if kind else None
        if fn is None and rng is None:
            continue
        for rec in series:
            if not isinstance(rec, dict):
                continue
            try:
                v = float(rec.get("state"))
            except (TypeError, ValueError):
                continue
            v = fn(v) if fn else v
            if rng is not None and not rng[0] <= v <= rng[1]:
                rec["state"] = "unavailable"          # nothing is learned from it
            elif fn is not None:
                rec["state"] = repr(v)
    return raw
