"""German texts of the history import pages (0.67.0, moved out of the Streamlit page).

Shared by the old page (``dashboard/import_page.py``) and the web dashboard.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any, Dict

from . import influx_import as ii

# German names of the targets (the add-on image has no translations folder)
LABELS: Dict[str, str] = {
    "indoor_temp_entity": "Raumtemperatur",
    "outdoor_temp_entity": "Außentemperatur",
    "outlet_temp_entity": "Vorlauftemperatur",
    "inlet_temp_entity": "Rücklauftemperatur",
    "flow_rate_entity": "Durchfluss",
    "thermal_power_entity": "Wärmeleistung",
    "power_consumption_entity": "Stromaufnahme Wärmepumpe",
    "pv_power_entity": "PV-Leistung",
    "hp_compressor_frequency_entity": "Verdichterfrequenz",
    "hp_source_temperature_entity": "Quellentemperatur (BT28)",
    "hp_evaporator_temperature_entity": "Verdampfer (BT16)",
    "hp_time_to_defrost_entity": "Zeit bis Abtauung",
    "defrost_status_entity": "Abtauung an/aus",
    "dhw_status_entity": "Warmwasser an/aus",
    "dhw_load_temp_entity": "Warmwasser-Ladetemperatur",
    "dhw_top_temp_entity": "Warmwasser oben",
    "disinfection_status_entity": "Desinfektion an/aus",
    "fireplace_status_entity": "Kamin an/aus",
    "fireplace_temp_entity": "Kamintemperatur",
    "sun_protection_entity": "Sonnenschutz",
    "return_valve_entities": "Rücklauf-Ventil",
    "openweathermap_temp_entity#humidity": "Wetter-Luftfeuchte",
    "helper:dhw_heat": "Hilfsspalte: WW-Wärmeleistung",
    "helper:heating_heat": "Hilfsspalte: Heiz-Wärmeleistung",
    "helper:cooling_heat": "Hilfsspalte: Kühlleistung",
    "helper:basement_temp": "Hilfsspalte: Kellertemperatur (→ Rücklauf-Ventil)",
}
NONE = "— nicht übernehmen —"
DERIVE = {"defrost": "Abtauung aus negativer Wärmeleistung bzw. BT16 ableiten",
          "fireplace": "Kamin an/aus aus der Kamintemperatur ableiten",
          "dhw": "Warmwasser an/aus aus der WW-Wärmeleistung ableiten",
          "thermal": "Wärmeleistung aus den Hilfsspalten (Heizen + WW) bilden",
          "valve": "Rücklauf-Ventil aus der Kellertemperatur ableiten (kalt oder schneller Abfall = offen)"}
STEP_DE = {"build": "Aufbereiten", "remove": "Entfernen", "fit": "Fit (Neuaufbau angefordert)",
           "hpprofile": "Verdichterprofil", "dfprofile": "Abtauprofil", "copmap": "COP-Kennfeld",
           "dhw_calib": "Warmwasser-Kalibrierung", "fireplace": "Kamin"}


def option_label(target: str) -> str:
    """'Raumtemperatur – sensor.rt_mittelwert' for a target."""
    name = LABELS.get(target, target)
    if target.startswith("helper:"):
        return name
    ent = ii.option_entity(target)
    if "#" in target:
        ent = f"{ent} ({target.split('#')[1]})" if ent else ""
    return f"{name} – {ent}" if ent else f"{name} – (nicht konfiguriert)"


def _dt(ts: Any) -> str:
    try:
        return datetime.fromtimestamp(float(ts)).strftime("%d.%m.%Y")
    except (TypeError, ValueError):
        return ""
