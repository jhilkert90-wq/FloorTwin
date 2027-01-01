"""0.102.0: every Home Assistant entity FloorTwin can read – for the setup check and the picker.

One entry per ``*_entity`` option that is an *input*.  FloorTwin's outputs
(``target_outlet_temp_entity``, ``hp_freq_limit_entity``, ``dhw_go_entity``) are not picked by
anyone and stand in :data:`OUTPUTS`; ``tests/test_setup.py`` checks that no option is missing.

``fits`` decides which entities the picker offers (domain, unit or the attributes the reading
module needs), ``check`` what the setup page says about the chosen one.
"""

from __future__ import annotations

from typing import Any, Dict, List, NamedTuple, Optional, Tuple

from .. import config, pvforecast, sunestimate, units, wind
from ..i18n import N_, num, t

REQ, HP, HOT, POWER, WEATHER, FIRE, COOL = "base", "hp", "dhw", "power", "weather", "fire", "cool"
# the collapsed sections of the optional sensors, in this order
TOPICS: List[Tuple[str, str]] = [
    (HP, N_("Wärmepumpe")), (HOT, N_("Warmwasser")), (POWER, N_("Strom, PV und Akku")),
    (WEATHER, N_("Wind und Sonnenschutz")), (FIRE, N_("Kamin")), (COOL, N_("Kühlung")),
]


class Sensor(NamedTuple):
    key: str
    label: str
    kind: str
    rng: Tuple[float, float]             # plausible range in FloorTwin's unit
    hints: Tuple[str, ...]               # parts of an id or name that make an entity likely
    topic: str = REQ
    help: str = ""                       # what it is good for, one sentence


_ON = (0.0, 1.0)
SENSORS: List[Sensor] = [
    Sensor("indoor_temp_entity", N_("Raumtemperatur"), "temperature", (10.0, 30.0), ("raum", "room", "indoor", "innen", "wohn")),
    Sensor("target_indoor_temp_entity", N_("Soll-Raumtemperatur"), "temperature", (10.0, 30.0), ("soll", "target", "ziel", "setpoint")),
    Sensor("outdoor_temp_entity", N_("Außentemperatur"), "temperature", (-40.0, 45.0), ("aussen", "außen", "outdoor", "outside", "bt1")),
    Sensor("outlet_temp_entity", N_("Vorlauftemperatur"), "temperature", (5.0, 70.0), ("vorlauf", "supply", "flow_temp", "bt25", "bt2")),
    Sensor("inlet_temp_entity", N_("Rücklauftemperatur"), "temperature", (5.0, 70.0), ("rucklauf", "rücklauf", "return", "bt3")),
    Sensor("thermal_power_entity", N_("Wärmeleistung"), "power", (-20.0, 50.0), ("waerme", "wärme", "thermal", "heat", "leistung")),
    Sensor("openweathermap_temp_entity", N_("Wetterprognose"), "weather", _ON, ("home", "forecast", "wetter")),
    # --- heat pump
    Sensor("heating_control_entity", N_("Betriebsart der Heizung"), "mode", _ON, ("heiz", "heat", "climate", "waermepumpe", "wärmepumpe", "wp_"), HP,
           N_("Sagt FloorTwin, ob geheizt oder gekühlt wird oder die Heizung aus ist. Leer = es wird immer geheizt.")),
    Sensor("power_consumption_entity", N_("Stromaufnahme der Wärmepumpe"), "power", (0.0, 30.0), ("strom", "electric", "consumption", "verbrauch"), HP,
           N_("Damit lernt FloorTwin die Effizienz (COP); nötig für Speicherplan und Ersparnis.")),
    Sensor("defrost_status_entity", N_("Abtauung läuft"), "on_off", _ON, ("abtau", "defrost", "enteis"), HP,
           N_("An, solange die Wärmepumpe abtaut. FloorTwin regelt dann nicht nach und wertet die Zeit nicht aus.")),
    Sensor("hp_supply_setpoint_entity", N_("Vorlauf-Sollwert der Wärmepumpe"), "temperature", (5.0, 70.0), ("soll", "setpoint", "berechnet", "calculated", "vorlauf"), HP,
           N_("Damit prüft FloorTwin, ob die Wärmepumpe seinem Vorlauf folgt.")),
    Sensor("flow_rate_entity", N_("Durchfluss"), "flow", (0.0, 200.0), ("durchfluss", "flow", "bf1"), HP,
           N_("Durchfluss im Fußbodenkreis. Nur eintragen, wenn er wirklich dort gemessen wird.")),
    Sensor("hp_compressor_frequency_entity", N_("Verdichterfrequenz"), "frequency", (0.0, 150.0), ("verdichter", "compressor", "cpr", "freq"), HP,
           N_("Für das Leistungsprofil und die Begrenzung der Verdichterfrequenz.")),
    Sensor("hp_start_estimate_entity", N_("Minuten bis zum Start (Gradminuten)"), "start_estimate", _ON, ("start", "gradminuten", "minuten"), HP,
           N_("Sensor mit den Attributen gm_now und gm_start (NIBE), auch gm_stop und gm_aux_start_difference, wenn es sie gibt. FloorTwin plant damit den Verdichterstart.")),
    Sensor("hp_evaporator_temperature_entity", N_("Verdampfertemperatur"), "temperature", (-50.0, 40.0), ("verdampfer", "evaporator", "bt16"), HP,
           N_("Hilft, Abtauungen vorherzusagen.")),
    Sensor("hp_time_to_defrost_entity", N_("Zeit bis zur Abtauung"), "minutes", (0.0, 100000.0), ("abtau", "defrost"), HP,
           N_("Minuten bis zur nächsten Abtauung, wenn die Wärmepumpe sie meldet.")),
    Sensor("hp_source_temperature_entity", N_("Quellentemperatur (Sole)"), "temperature", (-20.0, 30.0), ("sole", "brine", "quelle", "source", "bt10"), HP,
           N_("Nur für Sole- und Wasser-Wärmepumpen. Leer = Außentemperatur.")),
    Sensor("hp_freq_limit_control_entity", N_("Einstellung der höchsten Verdichterfrequenz"), "number", (0.0, 150.0), ("freq", "hz", "verdichter", "compressor"), HP,
           N_("Diese Einstellung der Wärmepumpe schreibt FloorTwin selbst, wenn die Frequenzbegrenzung an ist.")),
    Sensor("hp_freq_limit_switch_entity", N_("Schalter für die Frequenzbegrenzung"), "on_off", _ON, ("freq", "hz", "limit", "begrenz"), HP,
           N_("Schaltet die Frequenzbegrenzung im laufenden Betrieb. Leer = die Option entscheidet.")),
    Sensor("heating_limit_control_entity", N_("Einstellung der Heizgrenze"), "setpoint", (-10.0, 40.0), ("heizgrenze", "heating_limit", "stop_heating", "heizstopp", "heizen"), HP,
           N_("Die Außentemperatur, über der die Wärmepumpe nicht mehr heizt (NIBE: „Heizstopp“). FloorTwin schreibt seine Heizgrenze hinein, wenn die Funktion „Heizgrenze und Kühlstart“ an ist. Leer = nur der Sensor.")),
    Sensor("cooling_start_control_entity", N_("Einstellung des Kühlstarts"), "setpoint", (-10.0, 45.0), ("kuhlstart", "kühlstart", "start_cooling", "cooling_start", "kuehlen", "kühlen"), HP,
           N_("Die Außentemperatur, ab der die Wärmepumpe kühlt (NIBE: „Kühlstart“). FloorTwin schreibt seinen Kühlstart hinein, wenn die Funktion „Heizgrenze und Kühlstart“ an ist. Leer = nur der Sensor.")),
    # --- hot water
    Sensor("dhw_status_entity", N_("Warmwasser wird bereitet"), "on_off", _ON, ("warmwasser", "ww", "dhw", "hot_water", "brauchwasser"), HOT,
           N_("An, solange Warmwasser bereitet wird. Ohne ihn zählt die Ladung als Heizwärme.")),
    Sensor("dhw_load_temp_entity", N_("Speichertemperatur (Ladefühler)"), "temperature", (5.0, 95.0), ("warmwasser", "ww", "dhw", "hot_water", "bt6"), HOT,
           N_("Für die geplante Warmwasserladung.")),
    Sensor("dhw_top_temp_entity", N_("Speichertemperatur oben"), "temperature", (5.0, 95.0), ("warmwasser", "ww", "dhw", "hot_water", "bt7"), HOT,
           N_("Zeigt, wie viel Warmwasser noch da ist.")),
    Sensor("disinfection_status_entity", N_("Legionellenschutz läuft"), "on_off", _ON, ("legionel", "desinf", "disinf"), HOT,
           N_("An während der Desinfektion des Speichers. FloorTwin pausiert dann.")),
    Sensor("dhw_boost_heater_entity", N_("Heizstab für Warmwasser läuft"), "on_off", _ON, ("heizstab", "zusatz", "boost", "aux"), HOT,
           N_("An, solange der Heizstab arbeitet. FloorTwin pausiert dann.")),
    # --- electricity
    Sensor("pv_power_entity", N_("PV-Leistung"), "power", (0.0, 100.0), ("pv", "solar", "photovolt"), POWER,
           N_("Daraus lernt FloorTwin, wie stark die Sonne das Haus wärmt.")),
    Sensor("pv_forecast_entity", N_("PV-Prognose"), "pv_forecast", _ON, ("forecast", "prognose", "solar", "pv"), POWER,
           N_("Sensor mit der PV-Prognose im Attribut „watts“. Damit plant FloorTwin die Sonne im Voraus.")),
    Sensor("price_entity", N_("Strompreis"), "price", _ON, ("strompreis", "price", "nordpool", "epex", "octopus"), POWER,
           N_("Sensor mit den Stundenpreisen in den Attributen (Nordpool, EPEX Spot, Octopus Energy …). Leer = Tibber.")),
    Sensor("price_forecast_entity", N_("Börsenpreis-Prognose"), "price_forecast", _ON, ("forecast", "price", "prognose"), POWER,
           N_("Füllt die Stunden, für die es noch keine Preise gibt (Integration Energy Price Forecast EU).")),
    Sensor("household_power_entity", N_("Stromverbrauch des Hauses"), "power", (0.0, 100.0), ("haus", "house", "home", "verbrauch", "load"), POWER,
           N_("Gesamtverbrauch einschließlich Wärmepumpe. Der Plan rechnet damit, wie viel PV übrig bleibt.")),
    Sensor("battery_soc_entity", N_("Ladestand des Akkus"), "percent", (0.0, 100.0), ("soc", "akku", "battery", "batterie", "ladestand"), POWER,
           N_("Der Akku lädt vor der Heizung. Wirkt zusammen mit der Option battery_capacity_kwh.")),
    # --- weather
    Sensor("wind_speed_entity", N_("Windgeschwindigkeit"), "wind", (0.0, 60.0), ("wind",), WEATHER,
           N_("Wind kühlt das Haus schneller aus; FloorTwin lernt, wie stark.")),
    Sensor("irradiance_entity", N_("Helligkeit oder Globalstrahlung"), "irradiance", (0.0, 2600.0), ("helligkeit", "bright", "lux", "illumin", "strahlung", "irradiance", "solar_radiation"), WEATHER,
           N_("Nur ohne PV-Sensor: Daraus schätzt FloorTwin die Sonne genauer als aus dem Wetter. Wirkt mit der Funktion „Sonnenwärme ohne PV“ auf der Seite „Entwicklung“ (Ansicht Experte).")),
    Sensor("sun_protection_entity", N_("Sonnenschutz geschlossen"), "on_off", _ON, ("jalousie", "rollladen", "rolladen", "sonnenschutz", "blind", "shade"), WEATHER,
           N_("An, solange Jalousien oder Rollläden unten sind. Dann kommt weniger Sonnenwärme ins Haus.")),
    # --- fireplace
    Sensor("fireplace_temp_entity", N_("Kamintemperatur"), "temperature", (-10.0, 600.0), ("kamin", "ofen", "fire", "stove", "bt53"), FIRE,
           N_("Damit lernt FloorTwin, wie viel Wärme der Kamin gibt und wie lange er nachwirkt.")),
    Sensor("fireplace_water_temp_entity", N_("Speichertemperatur für die Wassertasche"), "temperature", (5.0, 95.0), ("speicher", "puffer", "tank", "bt6", "solar"), FIRE,
           N_("Nur für Kamine mit Wassertasche: der Fühler im Warmwasserspeicher, der steigt, wenn der Kamin ihn heizt. Leer = Ladefühler (bei NIBE BT6).")),
    Sensor("fireplace_status_entity", N_("Kamin brennt"), "on_off", _ON, ("kamin", "ofen", "fire", "stove"), FIRE,
           N_("An, solange der Kamin brennt. Mit Kamintemperatur nur die Reserve.")),
    # --- cooling
    Sensor("target_indoor_temp_cooling_entity", N_("Soll-Raumtemperatur beim Kühlen"), "temperature", (10.0, 30.0), ("soll", "target", "ziel", "kuehl", "kühl", "cool"), COOL,
           N_("Leer = derselbe Sollwert wie beim Heizen.")),
    Sensor("cooling_dew_point_entity", N_("Taupunkt der gekühlten Räume"), "temperature", (-20.0, 35.0), ("taupunkt", "dew"), COOL,
           N_("Der höchste Taupunkt aller Räume, die gekühlt werden. Beim Kühlen bleibt der Vorlauf darüber.")),
    Sensor("cooling_gm_entity", N_("Gradminuten beim Kühlen"), "degree_minutes", (-5000.0, 5000.0), ("gradminuten", "degree_minutes", "gm"), COOL,
           N_("Aktuelle Gradminuten der Wärmepumpe. Leer = gm_now aus dem Sensor „Minuten bis zum Start“.")),
]
BY_KEY: Dict[str, Sensor] = {s.key: s for s in SENSORS}
OUTPUTS = ("target_outlet_temp_entity", "hp_freq_limit_entity", "dhw_go_entity")

_NUMBERS = ("sensor", "input_number", "number")
DOMAINS: Dict[str, Tuple[str, ...]] = {
    "on_off": ("binary_sensor", "input_boolean", "switch", "sensor"),
    "mode": ("climate", "sensor", "select", "input_select"),
    "weather": ("weather",), "number": ("number", "input_number"), "setpoint": ("number", "input_number"),
    "price": ("sensor", "event"),
}
_UNITS = {"percent": ("%",), "frequency": ("hz",), "minutes": ("min", "h", "s"), "wind": tuple(wind.TO_MS),
          "irradiance": ("lx", "lux", "klx", "w/m²", "w/m2")}
LABEL = {"temperature": "°C", "power": "kW", "flow": "l/min", "percent": "%", "frequency": "Hz", "number": "Hz", "degree_minutes": "GM",
         "minutes": "min", "wind": "m/s", "irradiance": "W/m²"}
ON_OFF = ("on", "off", "true", "false", "1", "0", "open", "closed", "heat", "idle")
MODES = ("heat", "auto", "heating", "cool", "cooling", "off")
NUMERIC = ("temperature", "power", "flow", "percent", "frequency", "number", "minutes", "wind", "irradiance", "degree_minutes")


def _attrs(st: Any) -> Dict[str, Any]:
    return (st.get("attributes") or {}) if isinstance(st, dict) else {}


def _unit(st: Any) -> Any:
    return _attrs(st).get("unit_of_measurement")


def unit_ok(kind: str, unit: Any) -> bool:
    u = units._norm(unit)
    if kind in units.KNOWN:
        return u in units.KNOWN[kind]
    return u in _UNITS[kind] if kind in _UNITS else True


def to_floortwin(kind: str, value: float, unit: Any) -> float:
    """``value`` in the unit of :data:`LABEL` (the power converter gives W)."""
    if kind == "wind":
        return value * wind.factor(unit)
    if kind == "irradiance":
        return value / sunestimate.usual_full(unit)
    fn = units.converter(kind, unit)
    v = fn(value) if fn else value
    if kind == "power" and units._norm(unit) in units.KNOWN["power"]:
        v = v / 1000.0
    return v


def content(kind: str, entity: str, st: Any) -> Optional[int]:
    """Number of entries the reading module finds in the attributes; None for other kinds."""
    if kind == "price":
        from ..price import parse_price_sensor
        try:
            return len(parse_price_sensor(st) or [])
        except Exception:                                # noqa: BLE001 - any foreign sensor may come here
            return 0
    if kind == "price_forecast":
        from .. import pricefill
        try:
            return len(pricefill.forecast_slots({entity: st}, entity))
        except Exception:                                # noqa: BLE001
            return 0
    if kind == "pv_forecast":
        return pvforecast.count(st)
    if kind == "start_estimate":
        return sum(1 for k in ("gm_now", "gm_start") if _attrs(st).get(k) is not None)
    return None


def fits(kind: str, entity: str, st: Any) -> bool:
    """Does the picker offer this entity?"""
    if not isinstance(st, dict) or entity.split(".", 1)[0] not in DOMAINS.get(kind, _NUMBERS):
        return False
    n = content(kind, entity, st)
    if n is not None:
        return n > 0
    if kind == "on_off" and entity.startswith("sensor."):
        return str(st.get("state", "")).lower() in ON_OFF and not _unit(st)
    if kind == "mode" and not entity.startswith("climate."):
        return str(st.get("state", "")).lower() in MODES
    if kind == "setpoint":                               # 0.103.0: the heat pump's supply setpoint
        return not _unit(st) or unit_ok("temperature", _unit(st))
    if kind == "number":
        return units._norm(_unit(st)) in ("hz", "")
    return unit_ok(kind, _unit(st))


NEEDS = {
    "pv_forecast": N_("{e} hat kein Attribut „watts“ mit der Prognose – FloorTwin kann sie nicht lesen."),
    "pv_forecast_trial": N_("{e} liefert die Prognose in einem anderen Format. Dafür gibt es auf der Seite „Entwicklung“ (Ansicht Experte) die Funktion „Weitere PV-Prognosen“."),
    "pv_forecast_formats": N_("{e} enthält keine PV-Prognose, die FloorTwin lesen kann (Attribut „watts“, Solcast „detailedForecast“ oder eine Liste mit Zeit und Leistung)."),
    "price": N_("{e} hat keine Stundenpreise in den Attributen – FloorTwin kann sie nicht lesen."),
    "price_forecast": N_("{e} hat keine Preisprognose in den Attributen – FloorTwin kann sie nicht lesen."),
    "start_estimate": N_("{e} hat keine Attribute gm_now und gm_start – FloorTwin kann den Start nicht planen."),
}


def _need(kind: str, st: Any) -> str:
    """Which sentence explains an entity that cannot be read."""
    if kind != "pv_forecast":
        return kind
    if pvforecast.enabled():
        return "pv_forecast_formats"
    return "pv_forecast_trial" if pvforecast.parse(st) else kind


def check(s: Sensor, entity: str, st: Dict[str, Any]) -> Tuple[str, str]:
    """``(level, sentence)`` for an entity that exists and is available."""
    raw, unit = str(st.get("state", "")).strip(), _unit(st)
    n = content(s.kind, entity, st)
    if n is not None:
        return ("ok", f"{entity}") if n else ("warn", t(NEEDS[_need(s.kind, st)], e=entity))
    if s.kind == "weather":
        return ("ok", entity) if entity.startswith("weather.") else (
            "warn", t("{e} ist keine Wetter-Entität (weather.…) – ohne sie gibt es keine Prognose.", e=entity))
    if s.kind == "on_off":
        on = t("an") if raw.lower() in ("on", "true", "1", "heat", "open") else t("aus")
        return ("ok", f"{entity} · {on}") if raw.lower() in ON_OFF else (
            "warn", t("{e} meldet „{s}“ statt an/aus – FloorTwin liest das als aus.", e=entity, s=raw[:20]))
    if s.kind == "mode":
        mode = {"heating": t("Heizen"), "cooling": t("Kühlen")}.get(config.climate_mode(raw))
        if mode:
            return "ok", f"{entity} · {mode}"
        return ("ok", f"{entity} · {t('aus')}") if raw.lower() == "off" else (
            "warn", t("{e} meldet „{s}“ – FloorTwin kennt heat, auto, heat_cool, on, cool und off und liest das als aus.", e=entity, s=raw[:20]))
    try:
        value = float(raw)
    except ValueError:
        return "warn", t("{e} liefert keine Zahl („{s}“).", e=entity, s=raw[:20])
    if not unit and s.kind not in ("number", "degree_minutes"):
        hint = {"power": "W"}.get(s.kind, LABEL.get(s.kind, ""))
        return "warn", t("{e} hat keine Einheit – FloorTwin liest den Wert als {u}.", e=entity, u=hint)
    if not unit_ok(s.kind, unit):
        return "warn", t("Einheit „{u}“ ist unbekannt – der Wert wird unverändert genutzt.", u=unit)
    v, label = to_floortwin(s.kind, value, unit), LABEL.get(s.kind, "")
    if s.kind == "minutes" and units._norm(unit) != "min":
        return "warn", t("{e} zählt in „{u}“ – FloorTwin erwartet Minuten.", e=entity, u=unit)
    if not s.rng[0] <= v <= s.rng[1]:
        return "warn", t("{v} liegt außerhalb von {lo} … {hi} – richtiger Sensor?",
                         v=f"{num(v, 1)} {label}", lo=num(s.rng[0], 0), hi=num(s.rng[1], 0))
    return "ok", f"{entity} · {num(v, 1)} {label}"
