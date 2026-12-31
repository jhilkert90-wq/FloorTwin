"""Texts (German source, see :mod:`floortwin.i18n`) of the history import on the Einstellungen page of the web dashboard (0.67.0)."""

from __future__ import annotations

from datetime import datetime
from typing import Any, Dict, List

from . import influx_import as ii
from .i18n import N_, num, t

# German names of the targets (the add-on image has no translations folder)
LABELS: Dict[str, str] = {
    "indoor_temp_entity": N_("Raumtemperatur"),
    "outdoor_temp_entity": N_("Außentemperatur"),
    "outlet_temp_entity": N_("Vorlauftemperatur"),
    "inlet_temp_entity": N_("Rücklauftemperatur"),
    "flow_rate_entity": N_("Durchfluss"),
    "thermal_power_entity": N_("Wärmeleistung"),
    "power_consumption_entity": N_("Stromaufnahme Wärmepumpe"),
    "pv_power_entity": N_("PV-Leistung"),
    "hp_compressor_frequency_entity": N_("Verdichterfrequenz"),
    "hp_source_temperature_entity": N_("Quellentemperatur (BT28)"),
    "hp_evaporator_temperature_entity": N_("Verdampfer (BT16)"),
    "hp_time_to_defrost_entity": N_("Zeit bis Abtauung"),
    "defrost_status_entity": N_("Abtauung an/aus"),
    "dhw_status_entity": N_("Warmwasser an/aus"),
    "dhw_load_temp_entity": N_("Warmwasser-Ladetemperatur"),
    "dhw_top_temp_entity": N_("Warmwasser oben"),
    "disinfection_status_entity": N_("Desinfektion an/aus"),
    "fireplace_status_entity": N_("Kamin an/aus"),
    "fireplace_temp_entity": N_("Kamintemperatur"),
    "sun_protection_entity": N_("Sonnenschutz"),
    "wind_speed_entity": N_("Windgeschwindigkeit"),
    "return_valve_entities": N_("Rücklauf-Ventil"),
    "openweathermap_temp_entity#humidity": N_("Wetter-Luftfeuchte"),
    "helper:dhw_heat": N_("Hilfsspalte: WW-Wärmeleistung"),
    "helper:heating_heat": N_("Hilfsspalte: Heiz-Wärmeleistung"),
    "helper:cooling_heat": N_("Hilfsspalte: Kühlleistung"),
    "helper:basement_temp": N_("Hilfsspalte: Kellertemperatur (→ Rücklauf-Ventil)"),
}
NONE = N_("— nicht übernehmen —")
DERIVE = {"defrost": N_("Abtauung aus negativer Wärmeleistung bzw. BT16 ableiten"),
          "fireplace": N_("Kamin an/aus aus der Kamintemperatur ableiten"),
          "dhw": N_("Warmwasser an/aus aus der WW-Wärmeleistung ableiten"),
          "thermal": N_("Wärmeleistung aus den Hilfsspalten (Heizen + WW) bilden"),
          "valve": N_("Rücklauf-Ventil aus der Kellertemperatur ableiten (kalt oder schneller Abfall = offen)")}
STEP_DE = {"build": N_("Aufbereiten"), "remove": N_("Entfernen"), "fit": N_("Fit (Neuaufbau angefordert)"),
           "hpprofile": N_("Verdichterprofil"), "dfprofile": N_("Abtauprofil"), "copmap": N_("COP-Kennfeld"),
           "dhw_calib": N_("Warmwasser-Kalibrierung"), "fireplace": N_("Kamin"),
           "stats": N_("Statistik"), "ha": N_("Abgleich mit Home Assistant"), "restart": N_("Neustart")}


def check_texts(check: Dict[str, Dict[str, Any]]) -> List[str]:
    """A sentence per sensor whose import does not fit Home Assistant in the common time (0.106.1)."""
    out = []
    for target, c in sorted((check or {}).items()):
        if not c.get("differs"):
            continue
        name = t(LABELS.get(target, target))
        if c.get("kind") == "power":
            share = num(abs(100.0 * c["rel"]), 0)
            text = (t("{name}: Der Import liegt {share} % unter deinem Sensor.", name=name, share=share) if c["rel"] < 0
                    else t("{name}: Der Import liegt {share} % über deinem Sensor.", name=name, share=share))
            if target == "pv_power_entity" and c["rel"] < 0:
                text += " " + t("Fehlt im Import ein Teil der Anlage, etwa ein zweiter Wechselrichter?")
        else:
            text = t("{name}: Der Import liegt im Mittel {ti} °C, dein Sensor {th} °C.", name=name,
                     ti=num(c["import"], 2), th=num(c["ha"], 2))
            if target == "indoor_temp_entity":
                text += " " + t("Mittelt dein Sensor andere Räume?")
        out.append(text)
    return out


def option_label(target: str) -> str:
    """'Raumtemperatur – sensor.rt_mittelwert' for a target."""
    name = t(LABELS.get(target, target))
    if target.startswith("helper:"):
        return name
    ent = ii.option_entity(target)
    if "#" in target:
        ent = f"{ent} ({target.split('#')[1]})" if ent else ""
    return f"{name} – {ent}" if ent else t("{name} – (nicht konfiguriert)", name=name)


def _dt(ts: Any) -> str:
    try:
        from .i18n import current
        return datetime.fromtimestamp(float(ts)).strftime("%d.%m.%Y" if current() == "de" else "%Y-%m-%d")
    except (TypeError, ValueError):
        return ""
