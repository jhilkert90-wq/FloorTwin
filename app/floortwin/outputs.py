"""Sensors written by FloorTwin.

**Shared contract** (``SHARED``): entity ids, units and meaning are the same
as in the legacy add-on, so automations and dashboards keep working when the
add-on is switched.  These are written only in ``mode: active``.

**FloorTwin sensors** (``OWN``, ``sensor.floortwin_*``): written in both
modes.  In shadow mode they are the only output, so FloorTwin can run next to
the legacy add-on.
"""

from __future__ import annotations

import logging
from datetime import datetime, timezone
from typing import Any, Dict, Optional

from . import config
from .i18n import N_, t

LOGGER = logging.getLogger(__name__)
PRODUCER = "floortwin"
LOAD_FORECAST_ENTITY = "sensor.floortwin_wp_load_forecast"   # EOS Connect, every mode
STORAGE_PLAN_ENTITY = "sensor.floortwin_storage_plan"
STATE_ENTITY = "sensor.ml_heating_state"
STATUS_ENTITY = "sensor.floortwin_status"

# FloorTwin status codes (sensor.floortwin_status).  The shared
# sensor.ml_heating_state only gets the legacy codes (LEGACY_CODE).
STATE_OK = 0
STATE_BLOCKING = 2
STATE_NETWORK = 3
STATE_MISSING_SENSORS = 4
STATE_GRACE = 5
STATE_OFF = 6
STATE_ERROR = 7
STATE_FALLBACK = 8
STATE_COOLING_INACTIVE = 9
STATE_COOLING = 10              # 0.139.0: FloorTwin leads the cooling
# Mapping to the legacy meaning of sensor.ml_heating_state:
# 0 OK, 1 reduced confidence, 2 blocking, 3 network, 4 missing sensors,
# 6 off, 7 error.
LEGACY_CODE = {STATE_OK: 0, STATE_BLOCKING: 2, STATE_NETWORK: 3, STATE_MISSING_SENSORS: 4,
               STATE_GRACE: 2, STATE_OFF: 6, STATE_ERROR: 7, STATE_FALLBACK: 1,
               STATE_COOLING_INACTIVE: 6, STATE_COOLING: 0}
STATE_TEXT = {
    STATE_OK: N_("OK – Regler C aktiv"),
    STATE_BLOCKING: N_("Sperre (Warmwasser/Enteisen) – nichts gesendet"),
    STATE_NETWORK: N_("Netzwerkfehler"),
    STATE_MISSING_SENSORS: N_("Fühler fehlen – nichts gesendet"),
    STATE_GRACE: N_("Nach Sperre – letzter Vorlauf gehalten"),
    STATE_OFF: N_("Heizung aus"),
    STATE_ERROR: N_("Fehler"),
    STATE_FALLBACK: N_("Heizkurve des Modells (Beobachter nicht bereit oder außerhalb der aktiven Zeiten)"),
    STATE_COOLING_INACTIVE: N_("Kühlen: FloorTwin regelt noch nicht (nur Planer-Log)"),
    STATE_COOLING: N_("Kühlen: FloorTwin regelt"),
}

_TEMP = {"unit_of_measurement": "°C", "device_class": "temperature", "state_class": "measurement"}


def shared_meta() -> Dict[str, Dict[str, Any]]:
    """Metadata of the shared sensors (identical to the legacy add-on)."""
    return {
        config.TARGET_OUTLET_TEMP_ENTITY: {"unique_id": "ml_heating_target_outlet_temp",
                                           "friendly_name": "ML Target Outlet Temp",
                                           "icon": "mdi:thermometer-water", **_TEMP},
        STATE_ENTITY: {"unique_id": "ml_heating_state", "friendly_name": "ML Heating State",
                       "unit_of_measurement": "state", "icon": "mdi:information-outline",
                       "state_class": "measurement"},
        "sensor.ml_heating_two_node_slab_temp": {"unique_id": "ml_heating_two_node_slab_temp",
                                                 "friendly_name": "ML Heating Two-Node Screed Temperature",
                                                 "icon": "mdi:floor-plan", **_TEMP},
        "sensor.ml_heating_two_node_predicted_indoor": {
            "unique_id": "ml_heating_two_node_predicted_indoor",
            "friendly_name": "ML Heating Two-Node Predicted Indoor 4h",
            "icon": "mdi:home-thermometer-outline", **_TEMP},
        "sensor.ml_heating_two_node_outlet_cascade": {
            "unique_id": "ml_heating_two_node_outlet_cascade",
            "friendly_name": "ML Heating Two-Node Outlet (C Cascade)",
            "icon": "mdi:thermometer-water", **_TEMP},
        "sensor.ml_heating_two_node_mae": {"unique_id": "ml_heating_two_node_mae",
                                           "friendly_name": "ML Heating Two-Node MAE 4h",
                                           "unit_of_measurement": "°C", "icon": "mdi:chart-line",
                                           "state_class": "measurement"},
        "sensor.ml_heating_two_node_fit": {"unique_id": "ml_heating_two_node_fit",
                                           "friendly_name": "ML Heating Two-Node Nightly Fit (validation MAE 4h)",
                                           "unit_of_measurement": "°C", "icon": "mdi:tune-variant",
                                           "state_class": "measurement"},
        "sensor.ml_heating_cost_offset": {"unique_id": "ml_heating_cost_offset",
                                          "friendly_name": "ML Heating Cost Target Offset",
                                          "unit_of_measurement": "°C", "icon": "mdi:thermometer-plus",
                                          "state_class": "measurement"},
        "sensor.ml_heating_price_level": {"unique_id": "ml_heating_price_level",
                                          "friendly_name": "ML Heating Price Level",
                                          "icon": "mdi:currency-eur", "state_class": "measurement"},
        "sensor.ml_heating_price_effective": {"unique_id": "ml_heating_price_effective",
                                              "friendly_name": "ML Heating Effective Price",
                                              "unit_of_measurement": "EUR/kWh", "icon": "mdi:cash-clock",
                                              "state_class": "measurement"},
        "sensor.ml_heating_hp_expected_power": {"unique_id": "ml_heating_hp_expected_power",
                                                "friendly_name": "ML Heating Expected HP + Household Power",
                                                "unit_of_measurement": "kW", "device_class": "power",
                                                "icon": "mdi:heat-pump", "state_class": "measurement"},
        "sensor.ml_heating_price_window_hours": {"unique_id": "ml_heating_price_window_hours",
                                                 "friendly_name": "ML Heating Price Window",
                                                 "unit_of_measurement": "h", "icon": "mdi:calendar-clock",
                                                 "state_class": "measurement"},
    }


OWN: Dict[str, Dict[str, Any]] = {
    "sensor.floortwin_outlet": {"unique_id": "floortwin_outlet", "icon": "mdi:thermometer-water",
                                "friendly_name": N_("FloorTwin Vorlauf (gesendet bzw. im Shadow berechnet)"),
                                **_TEMP},
    "sensor.floortwin_controller": {"unique_id": "floortwin_controller", "icon": "mdi:floor-plan",
                                    "friendly_name": N_("FloorTwin Regler (Estrich-Soll)"), **_TEMP},
    "sensor.floortwin_status": {"unique_id": "floortwin_status", "icon": "mdi:information-outline",
                                "friendly_name": "FloorTwin Status"},
    "sensor.floortwin_wp_load_forecast": {"unique_id": "floortwin_wp_load_forecast",
                                          "friendly_name": "FloorTwin WP Load Forecast",
                                          "unit_of_measurement": "kWh", "device_class": "energy",
                                          "icon": "mdi:chart-timeline-variant"},   # energy: no "measurement"
    "sensor.floortwin_hp_expected_power": {"unique_id": "floortwin_hp_expected_power",
                                           "friendly_name": "FloorTwin Expected HP + Household Power",
                                           "unit_of_measurement": "kW", "device_class": "power",
                                           "icon": "mdi:heat-pump", "state_class": "measurement"},
    "sensor.floortwin_storage_plan": {"unique_id": "floortwin_storage_plan",
                                      "friendly_name": N_("FloorTwin Speicherplan (Wärme diese Stunde)"),
                                      "unit_of_measurement": "kW", "device_class": "power",
                                      "icon": "mdi:battery-heart-variant", "state_class": "measurement"},
    "sensor.floortwin_building_load_kw": {"unique_id": "floortwin_building_load_kw",
                                          "friendly_name": N_("FloorTwin Gebäudeheizlast (Soll-RT, ohne Gewinne)"),
                                          "unit_of_measurement": "kW", "device_class": "power",
                                          "icon": "mdi:home-thermometer", "state_class": "measurement"},
    "sensor.floortwin_heating_curve": {"unique_id": "floortwin_heating_curve", "icon": "mdi:chart-line",   # 0.100.0
                                       "friendly_name": N_("FloorTwin Gelernte Heizkurve (Vorlauf)"), **_TEMP},
    "sensor.floortwin_compressor_max_hz": {"unique_id": "floortwin_compressor_max_hz", "icon": "mdi:sine-wave",
                                           "friendly_name": N_("FloorTwin Verdichter-Maximalfrequenz"),
                                           "unit_of_measurement": "Hz", "device_class": "frequency",
                                           "state_class": "measurement"},
    "sensor.floortwin_cooling_plan": {"unique_id": "floortwin_cooling_plan", "icon": "mdi:snowflake",
                                      "friendly_name": N_("FloorTwin Kühlen: Stunden bis zum Start"),
                                      "unit_of_measurement": "h", "device_class": "duration",
                                      "state_class": "measurement"},
    "sensor.floortwin_dhw_go": {"unique_id": "floortwin_dhw_go", "icon": "mdi:water-boiler",
                                "friendly_name": N_("FloorTwin Warmwasser-Freigabe")},
    "sensor.floortwin_room_weighted": {"unique_id": "floortwin_room_weighted", "icon": "mdi:home-group",
                                       "friendly_name": N_("FloorTwin Gewichtetes Raummittel"), **_TEMP},   # 0.84.0
    "sensor.floortwin_notification": {"unique_id": "floortwin_notification", "icon": "mdi:bell-alert",   # 0.89.0
                                      "friendly_name": N_("FloorTwin Sensor-Ausfälle")},
    "sensor.floortwin_backup": {"unique_id": "floortwin_backup", "icon": "mdi:archive-clock", "device_class": "timestamp",   # 0.137.0
                                "friendly_name": N_("FloorTwin Letzte Sicherung")},
    "sensor.floortwin_heating_limit": {"unique_id": "floortwin_heating_limit", "icon": "mdi:home-thermometer-outline", **_TEMP,   # 0.138.0
                                       "friendly_name": N_("FloorTwin Heizgrenze")},
    "sensor.floortwin_cooling_start": {"unique_id": "floortwin_cooling_start", "icon": "mdi:snowflake-thermometer", **_TEMP,
                                       "friendly_name": N_("FloorTwin Kühlstart")},
    "sensor.floortwin_hvac_demand": {"unique_id": "floortwin_hvac_demand", "icon": "mdi:hvac",
                                     "friendly_name": N_("FloorTwin Heizen, Kühlen oder nichts")},
}
FREQ_LIMIT_DEFAULT = "sensor.floortwin_compressor_max_hz"
DHW_GO_DEFAULT = "sensor.floortwin_dhw_go"


def own_meta(entity: str) -> Dict[str, Any]:
    """Metadata of an own sensor (0.56.0): also for the configurable ids (``hp_freq_limit_entity``,
    ``dhw_go_entity``), so a renamed entity keeps its name, icon, unit and device class."""
    if entity in OWN:
        return _named(dict(OWN[entity]))
    for option, default in ((config.HP_FREQ_LIMIT_ENTITY, FREQ_LIMIT_DEFAULT), (config.DHW_GO_ENTITY, DHW_GO_DEFAULT)):
        if entity and entity == str(option):
            return _named(dict(OWN[default], unique_id=entity.split(".", 1)[-1]))
    return {}


def _named(meta: Dict[str, Any]) -> Dict[str, Any]:
    """0.78.0: the friendly name in Home Assistant's language."""
    if meta.get("friendly_name"):
        meta["friendly_name"] = t(meta["friendly_name"])
    return meta


def _now_iso(at: Optional[float] = None) -> str:
    return (datetime.now(timezone.utc) if at is None else datetime.fromtimestamp(at, tz=timezone.utc)).isoformat(timespec="seconds")


class Publisher:
    def __init__(self, ha: Any, active: bool):
        self.ha = ha
        self.active = active

    def shared(self, entity: str, value: Any, attrs: Optional[Dict[str, Any]] = None,
               digits: Optional[int] = 2, at: Optional[float] = None) -> None:
        if not self.active or not entity:                    # no output entity set: nothing to write
            return
        meta = dict(shared_meta().get(entity, {}))
        meta.update(attrs or {})
        meta.update(producer=PRODUCER, last_updated=_now_iso(at))
        self.ha.set_state(entity, value, meta, round_digits=digits)

    def own(self, entity: str, value: Any, attrs: Optional[Dict[str, Any]] = None,
            digits: Optional[int] = 2, at: Optional[float] = None) -> None:
        if not entity:
            return
        meta = own_meta(entity)
        meta.update(attrs or {})
        meta.update(mode=config.MODE, last_updated=_now_iso(at))
        if entity.startswith("sensor."):            # 0.88.0: MQTT discovery – a real entity with a unique ID
            from . import mqtt
            link = mqtt.get()
            if link is not None and link.publish_sensor(self.ha, entity, value, meta, digits):
                return
        self.ha.set_state(entity, value, meta, round_digits=digits)

    def status(self, code: int, attrs: Optional[Dict[str, Any]] = None, at: Optional[float] = None) -> None:
        """``at`` (0.133.1): time of the last good cycle for a failed one – ``last_updated`` tells the automation how old
        the setpoint is."""
        text = t(STATE_TEXT.get(code, str(code)))         # 0.78.0: Home Assistant's language
        source = (attrs or {}).get("controller")
        if code == STATE_OK and source == "storage":
            text = t("OK – Speicherplan aktiv") if self.active else t("Shadow – Speicherplan rechnet mit (nichts gesendet)")
        elif code == STATE_OK and not self.active:
            text = t("Shadow – Regler C rechnet mit (nichts gesendet)")
        elif code == STATE_COOLING and not self.active:
            text = t("Kühlen: Regler rechnet mit (nichts gesendet)")
        if code == STATE_OK and str((attrs or {}).get("storage_plan", "")).startswith("not executed"):
            text += t(" – Speicherplan ungültig, Regler C ohne Offsets")
        extra = dict(attrs or {})
        extra.setdefault("state_description", text)
        self.shared(STATE_ENTITY, LEGACY_CODE.get(code, 7), {**extra, "floortwin_code": code}, digits=None, at=at)
        self.own(STATUS_ENTITY, text, {"code": code, **extra}, digits=None, at=at)


def legacy_active(states: Dict[str, Any], now: Optional[datetime] = None) -> bool:
    """True when the legacy add-on updated ``sensor.ml_heating_state`` recently."""
    st = states.get(STATE_ENTITY) if states else None
    if not st:
        return False
    if (st.get("attributes") or {}).get("producer") == PRODUCER:
        return False
    ts = st.get("last_updated") or st.get("last_changed")
    try:
        when = datetime.fromisoformat(str(ts).replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return False
    now = now or datetime.now(timezone.utc)
    return (now - when).total_seconds() < float(config.LEGACY_LOCK_MINUTES) * 60.0
