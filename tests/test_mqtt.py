"""0.88.0: own sensors via MQTT discovery (unique ID in Home Assistant), REST as fallback."""

import json
import os

import pytest

from floortwin import config, mqtt, outputs

from .fake_ha import BASE, FakeHA


class FakeClient:
    """Enough of paho's client: connect_async/loop_start call on_connect at once."""

    def __init__(self, refuse=False):
        self.refuse = refuse
        self.published = []
        self.will = None
        self.auth = None

    def username_pw_set(self, user, pw=None):
        self.auth = (user, pw)

    def tls_set(self):
        pass

    def will_set(self, topic, payload, qos=0, retain=False):
        self.will = (topic, payload, retain)

    def connect_async(self, host, port, keepalive=60):
        self.addr = (host, port)

    def loop_start(self):
        if not self.refuse:
            self.on_connect(self, None, {}, 0)

    def loop_stop(self):
        pass

    def disconnect(self):
        pass

    def publish(self, topic, payload, qos=0, retain=False):
        self.published.append((topic, payload, retain))
        return type("Info", (), {"rc": 0})()

    def topics(self, part):
        return [(t, p) for t, p, _ in self.published if part in t]


class HA(FakeHA):
    def __init__(self, states=None, version="2026.12.1"):
        super().__init__(dict(BASE))
        self.entities = dict(states or {})
        self.deleted = []
        self.version = version

    def get_entity(self, entity_id):
        return self.entities.get(entity_id)

    def delete_state(self, entity_id):
        self.deleted.append(entity_id)
        self.entities.pop(entity_id, None)
        return True

    def get_config(self):
        return {"version": self.version, "language": "de"}


@pytest.fixture
def broker(monkeypatch):
    clients = []

    def factory():
        clients.append(FakeClient())
        return clients[-1]
    monkeypatch.setattr(mqtt, "CLIENT_FACTORY", factory)
    config.set_option("mqtt_host", "192.168.1.20")
    config.set_option("mqtt_username", "ft")
    config.set_option("mqtt_password", "pw")
    return clients


def test_no_broker_keeps_rest():
    ha = HA()
    outputs.Publisher(ha, False).own("sensor.floortwin_dhw_go", "on", {"x": 1}, digits=None)
    assert ha.written["sensor.floortwin_dhw_go"][0] == "on"
    assert ha.written["sensor.floortwin_dhw_go"][1]["unique_id"] == "floortwin_dhw_go"
    assert mqtt.status()["via"] == "rest"


def test_own_sensor_goes_to_mqtt_with_discovery(broker):
    ha = HA()
    pub = outputs.Publisher(ha, False)
    pub.own("sensor.floortwin_dhw_go", "on", {"reason": "pv"}, digits=None)
    assert "sensor.floortwin_dhw_go" not in ha.written                   # not over REST
    c = broker[0]
    assert c.auth == ("ft", "pw") and c.addr == ("192.168.1.20", 1883)
    assert c.will == ("floortwin/status", "offline", True)
    (topic, payload), = c.topics("/config")
    assert topic == "homeassistant/sensor/floortwin/floortwin_dhw_go/config"
    cfg = json.loads(payload)
    assert cfg["unique_id"] == "floortwin_dhw_go" and cfg["default_entity_id"] == "sensor.floortwin_dhw_go"
    assert "object_id" not in cfg and cfg["availability_topic"] == "floortwin/status"
    assert cfg["device"]["identifiers"] == ["floortwin"] and cfg["icon"] == "mdi:water-boiler"
    assert cfg["name"] == "Warmwasser-Freigabe"                          # device name "FloorTwin" in front
    assert c.topics("floortwin_dhw_go/state") == [("floortwin/floortwin_dhw_go/state", "on")]
    attrs = json.loads(c.topics("floortwin_dhw_go/attributes")[0][1])
    assert attrs["reason"] == "pv" and "unique_id" not in attrs and "icon" not in attrs
    assert ("floortwin/status", "online", True) in c.published
    pub.own("sensor.floortwin_dhw_go", "off", {}, digits=None)            # config sent only once
    assert len(c.topics("/config")) == 1 and c.topics("floortwin_dhw_go/state")[-1][1] == "off"
    assert mqtt.status()["via"] == "mqtt" and mqtt.status()["entities"] == 1


def test_units_numbers_and_unknown(broker):
    pub = outputs.Publisher(HA(), False)
    pub.own("sensor.floortwin_room_weighted", 22.345, {}, digits=2)
    pub.own("sensor.floortwin_compressor_max_hz", None, {})
    c = broker[0]
    cfg = json.loads(c.topics("floortwin_room_weighted/config")[0][1])
    assert cfg["unit_of_measurement"] == "°C" and cfg["device_class"] == "temperature"
    assert cfg["state_class"] == "measurement"
    assert c.topics("floortwin_room_weighted/state")[0][1] == "22.34" or \
        c.topics("floortwin_room_weighted/state")[0][1] == "22.35"
    assert c.topics("floortwin_compressor_max_hz/state")[0][1] == "None"   # MQTT: unknown


def test_old_home_assistant_gets_object_id(broker):
    outputs.Publisher(HA(version="2025.4.0"), False).own("sensor.floortwin_status", "OK", {})
    cfg = json.loads(broker[0].topics("/config")[0][1])
    assert cfg["object_id"] == "floortwin_status" and "default_entity_id" not in cfg


def test_rest_state_is_removed_once_before_discovery(broker):
    rest = {"state": "on", "attributes": {"unique_id": "floortwin_dhw_go"}}
    ha = HA({"sensor.floortwin_dhw_go": rest, "sensor.floortwin_status": {"state": "OK", "attributes": {}}})
    pub = outputs.Publisher(ha, False)
    pub.own("sensor.floortwin_dhw_go", "on", {}, digits=None)
    pub.own("sensor.floortwin_status", "OK", {})                         # registry entity: untouched
    pub.own("sensor.floortwin_dhw_go", "off", {}, digits=None)
    assert ha.deleted == ["sensor.floortwin_dhw_go"]


def test_shared_and_non_sensor_ids_stay_on_rest(broker):
    ha = HA()
    pub = outputs.Publisher(ha, True)
    pub.shared("sensor.ml_heating_state", 0)
    config.set_option("hp_freq_limit_entity", "input_number.max_hz")
    pub.own("input_number.max_hz", 30, {})
    assert "sensor.ml_heating_state" in ha.written and "input_number.max_hz" in ha.written
    assert not (broker and broker[0].topics("/config"))


def test_not_connected_falls_back_to_rest(monkeypatch):
    monkeypatch.setattr(mqtt, "CLIENT_FACTORY", lambda: FakeClient(refuse=True))
    monkeypatch.setattr(mqtt, "CONNECT_WAIT_S", 0.01)
    config.set_option("mqtt_host", "10.0.0.9")
    ha = HA()
    outputs.Publisher(ha, False).own("sensor.floortwin_status", "OK", {})
    assert ha.written["sensor.floortwin_status"][0] == "OK"
    assert mqtt.get() is None                                            # retried only after 10 min


def test_switching_off_removes_the_entities(broker):
    pub = outputs.Publisher(HA(), False)
    pub.own("sensor.floortwin_status", "OK", {})
    pub.own("sensor.floortwin_dhw_go", "on", {}, digits=None)
    assert sorted(json.load(open(os.path.join(config.DATA_DIR, mqtt.ENTITIES_FILE)))["config_topics"]) == [
        "homeassistant/sensor/floortwin/floortwin_dhw_go/config",
        "homeassistant/sensor/floortwin/floortwin_status/config"]
    config.set_option("mqtt_discovery", False)
    ha = HA()
    outputs.Publisher(ha, False).own("sensor.floortwin_status", "OK", {})
    assert ha.written["sensor.floortwin_status"][0] == "OK"
    empties = [t for t, p, r in broker[0].published if t.endswith("/config") and p == "" and r]
    assert len(empties) == 2 and mqtt._load_sent() == []


def test_leftovers_removed_after_restart_with_discovery_off(broker):
    outputs.Publisher(HA(), False).own("sensor.floortwin_status", "OK", {})
    mqtt.reset()                                                         # restart
    config.set_option("mqtt_discovery", False)
    outputs.Publisher(HA(), False).own("sensor.floortwin_status", "OK", {})
    assert ("homeassistant/sensor/floortwin/floortwin_status/config", "", True) in broker[-1].published
    assert mqtt._load_sent() == []


def test_password_never_shown_or_exported(broker):
    from floortwin.web import settings
    v = settings.expert_view()
    opts = {o["key"]: o for g in v["groups"] for o in g["options"]}
    assert opts["mqtt_password"]["value"] == "" and opts["mqtt_password"]["kind"] == "password"
    assert opts["mqtt_password"]["changed"] and opts["mqtt_host"]["value"] == "192.168.1.20"
    assert "pw" not in json.dumps(v["mqtt"])
    import io
    import zipfile
    from floortwin import export
    zf = zipfile.ZipFile(io.BytesIO(export.build_zip(days=1)))
    assert json.loads(zf.read("options.json"))["mqtt_password"] == "***"


# --------------------------------------------------------------- 0.92.1: status for the dashboard process
def _as_dashboard():
    """The dashboard runs in its own process: no link and get() never called there."""
    mqtt._LINK = None
    mqtt._OWNER = False


def test_status_file_reports_mqtt_to_the_dashboard(broker):
    pub = outputs.Publisher(HA(), False)
    pub.own("sensor.floortwin_status", "OK", {})
    pub.own("sensor.floortwin_status", "OK", {})                         # entity count changed → rewritten
    data = json.load(open(os.path.join(config.DATA_DIR, mqtt.STATUS_FILE)))
    assert data["via"] == "mqtt" and data["host"] == "192.168.1.20" and data["port"] == 1883
    assert "pw" not in json.dumps(data) and "password" not in data
    _as_dashboard()
    st = mqtt.status()
    assert st["via"] == "mqtt" and st["entities"] == 1 and st["age_s"] >= 0 and "at" not in st


def test_status_without_report_or_old_report_is_unknown(broker, monkeypatch):
    assert mqtt.status()["via"] == "unknown"                             # dashboard, nothing written
    outputs.Publisher(HA(), False).own("sensor.floortwin_status", "OK", {})
    _as_dashboard()
    later = mqtt.time.time() + mqtt._stale_s() + 60
    monkeypatch.setattr(mqtt.time, "time", lambda: later)
    assert mqtt.status()["via"] == "unknown"


def test_status_file_reports_rest_and_disconnect(broker):
    outputs.Publisher(HA(), False).own("sensor.floortwin_status", "OK", {})
    link = mqtt._LINK
    link._on_disconnect(link.client, None)                               # broker went away
    data = json.load(open(os.path.join(config.DATA_DIR, mqtt.STATUS_FILE)))
    assert data["via"] == "rest"
    mqtt.reset()
    config.set_option("mqtt_host", "")
    outputs.Publisher(HA(), False).own("sensor.floortwin_status", "OK", {})  # no broker at all
    _as_dashboard()
    assert mqtt.status()["via"] == "rest"


def test_status_file_written_only_on_change_or_after_interval(broker, monkeypatch):
    pub = outputs.Publisher(HA(), False)
    pub.own("sensor.floortwin_status", "OK", {})
    pub.own("sensor.floortwin_status", "OK", {})
    at = mqtt._REPORTED["at"]
    pub.own("sensor.floortwin_status", "OK", {})
    assert mqtt._REPORTED["at"] == at
    later = at + mqtt.STATUS_EVERY_S + 1
    monkeypatch.setattr(mqtt.time, "time", lambda: later)
    pub.own("sensor.floortwin_status", "OK", {})
    assert mqtt._REPORTED["at"] == later


def test_wrap_cells_beat_the_nowrap_table_rule():
    """0.92.1: ``td.wrap`` alone lost to ``table.t td{white-space:nowrap}`` (option names off screen)."""
    css = open(os.path.join(os.path.dirname(__file__), "..", "app", "floortwin", "web", "static", "app.css"),
               encoding="utf-8").read()
    rule = css.split("table.t td.wrap{", 1)[1].split("}", 1)[0]
    assert "white-space:normal" in rule and "max-width:none" in rule and "margin:0" in rule
