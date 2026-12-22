"""0.94.0 (review package C+D): the setup checklist, the sensor picker and the one upload area."""

import gzip
import json
import os
from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient

from floortwin import config, cycle, health, influx_import, outputs
from floortwin.web import sensors, server, settings, setup
from floortwin.web import data as webdata

from .fake_ha import BASE, FakeHA

T0 = datetime(2026, 12, 10, 13, 0, tzinfo=timezone.utc)


def _st(state, unit=None, name=""):
    attrs = {"unit_of_measurement": unit} if unit else {}
    if name:
        attrs["friendly_name"] = name
    return {"state": str(state), "attributes": attrs}


GOOD = {
    "sensor.room": _st(22.1, "°C"), "input_number.target": _st(22.3, "°C"), "sensor.outdoor": _st(4.0, "°C"),
    "sensor.supply": _st(30.0, "°C"), "sensor.return": _st(25.0, "°C"), "sensor.pth": _st(3000, "W"),
    "sensor.pv": _st(0, "W"),
}


@pytest.fixture(autouse=True)
def _reset():
    setup.reset_for_tests()
    yield
    setup.reset_for_tests()


def _items(states, monkeypatch, **kw):
    monkeypatch.setattr(setup, "live_states", lambda now=None: states)
    c = setup.checklist(**kw)
    every = c["items"] + [i for g in c["optional"] for i in g["items"]]
    return {i["key"]: i for i in every}, c


def _rows(n, **meas):
    out = []
    for i in range(n, 0, -1):
        m = {"room": 22.0, "outdoor": 4.0, "outlet": 30.0, "inlet": 25.0, "power_kw": 3.0, "dhw": False}
        m.update(meas)
        out.append({"type": "cycle", "ts": (T0 - timedelta(minutes=10 * i)).isoformat(), "mode": "active",
                    "sent": True, "status": 0, "published_outlet": 30.0, "meas": m})
    return out


def _write_log(rows):
    os.makedirs(str(config.DATA_DIR), exist_ok=True)
    with open(webdata.log_path(), "w", encoding="utf-8") as fh:
        for r in rows:
            fh.write(json.dumps(r) + "\n")


# ------------------------------------------------------------------ sensors
def test_good_sensors_are_ok_and_converted(monkeypatch):
    items, c = _items(GOOD, monkeypatch)
    assert c["live"] is True
    for key in ("indoor_temp_entity", "target_indoor_temp_entity", "outdoor_temp_entity", "outlet_temp_entity",
                "inlet_temp_entity", "thermal_power_entity", "pv_power_entity"):
        assert items[key]["level"] == "ok", items[key]
    assert "3,0 kW" in items["thermal_power_entity"]["text"]          # 3000 W read as 3.0 kW
    assert items["indoor_temp_entity"]["pickable"] and items["indoor_temp_entity"]["entity"] == "sensor.room"


def test_missing_unavailable_and_not_configured_sensors_are_bad(monkeypatch):
    states = dict(GOOD)
    states["sensor.outdoor"] = _st("unavailable")
    del states["sensor.supply"]
    config.set_option("indoor_temp_entity", "")
    items, c = _items(states, monkeypatch)
    assert items["outdoor_temp_entity"]["level"] == "bad" and "nicht verfügbar" in items["outdoor_temp_entity"]["text"]
    assert items["outlet_temp_entity"]["level"] == "bad" and "gibt es in Home Assistant nicht" in items["outlet_temp_entity"]["text"]
    assert items["indoor_temp_entity"]["level"] == "bad" and "Nicht eingetragen" in items["indoor_temp_entity"]["text"]
    assert c["counts"]["bad"] >= 3


def test_heat_needs_thermal_power_or_return(monkeypatch):
    config.set_option("thermal_power_entity", "")
    items, _ = _items(GOOD, monkeypatch)
    assert items["thermal_power_entity"]["level"] == "off" and items["inlet_temp_entity"]["level"] == "ok"
    config.set_option("inlet_temp_entity", "")
    items, _ = _items(GOOD, monkeypatch)
    assert items["heat_group"]["level"] == "bad" and items["heat_group"]["pickable"]


def test_units_and_plausibility(monkeypatch):
    states = dict(GOOD)
    states["sensor.room"] = _st(45.0, "°C")                    # not a room
    states["sensor.outdoor"] = _st(41.0, "°F")                 # 5 °C: fine
    states["sensor.supply"] = _st(2.1, "bar")                  # wrong sensor kind
    states["sensor.pv"] = _st(100)                             # no unit
    items, _ = _items(states, monkeypatch)
    assert items["indoor_temp_entity"]["level"] == "warn" and "außerhalb" in items["indoor_temp_entity"]["text"]
    assert items["outdoor_temp_entity"]["level"] == "ok" and "5,0 °C" in items["outdoor_temp_entity"]["text"]
    assert items["outlet_temp_entity"]["level"] == "warn" and "bar" in items["outlet_temp_entity"]["text"]
    assert items["pv_power_entity"]["level"] == "warn" and "keine Einheit" in items["pv_power_entity"]["text"]


def test_weather_entity_is_recommended(monkeypatch):
    items, _ = _items(GOOD, monkeypatch)
    assert items["weather"]["level"] == "warn"                 # the test config has none
    config.set_option("openweathermap_temp_entity", "weather.home")
    items, _ = _items(dict(GOOD, **{"weather.home": _st("cloudy")}), monkeypatch)
    assert items["weather"]["level"] == "ok"


def test_without_home_assistant_the_control_loop_values_are_used(monkeypatch):
    monkeypatch.setattr(setup, "live_states", lambda now=None: None)
    health.save({"values": {"sensor.room": ["22.0", "°C"], "sensor.outdoor": ["unavailable", None]},
                 "failed": {"sensor.supply": "2026-12-10T12:00:00+00:00"}})
    c = setup.checklist()
    items = {i["key"]: i for i in c["items"]}
    assert c["live"] is False
    assert items["indoor_temp_entity"]["level"] == "ok"
    assert items["outdoor_temp_entity"]["level"] == "bad"
    assert items["outlet_temp_entity"]["level"] == "bad"        # confirmed outage
    assert items["target_indoor_temp_entity"]["level"] == "info"   # not checked yet


# ------------------------------------------------------------------ system checks
def test_swapped_supply_and_return():
    assert setup.swap_item(_rows(5)) is None                   # too few heating cycles
    assert setup.swap_item(_rows(20))["level"] == "ok"
    assert setup.swap_item(_rows(20, outlet=24.0, inlet=29.0))["level"] == "bad"
    assert setup.swap_item(_rows(20, outlet=24.0, inlet=29.0, power_kw=-2.0)) is None   # defrost only


def test_output_path_follow_check():
    rows = _rows(12)
    assert setup.output_item(rows[-1], rows)["level"] == "info"            # no hp setpoint configured
    config.set_option("hp_supply_setpoint_entity", "sensor.hp_setpoint")
    try:
        for r in rows:
            r["hp_setpoint"] = 30.4
        assert setup.output_item(rows[-1], rows)["level"] == "ok"
        for r in rows:
            r["hp_setpoint"] = 25.0
        it = setup.output_item(rows[-1], rows)
        assert it["level"] == "warn" and "0 %" in it["text"] and it["docs"]
        assert setup.follow_share(rows[:3])[0] == 3
        config.set_option("mode", "shadow")
        assert setup.output_item(rows[-1], rows)["level"] == "info"
    finally:
        config.set_option("hp_supply_setpoint_entity", "")
        config.set_option("mode", "active")


def test_cycle_age_mode_and_model():
    now = T0.timestamp()
    assert setup.cycle_item(None, now)["level"] == "bad"
    assert setup.cycle_item({"ts": (T0 - timedelta(minutes=5)).isoformat()}, now)["level"] == "ok"
    assert setup.cycle_item({"ts": (T0 - timedelta(hours=2)).isoformat()}, now)["level"] == "bad"
    assert setup.mode_item()["level"] == "ok"
    config.set_option("mode", "shadow")
    assert setup.mode_item()["level"] == "info"
    config.set_option("mode", "active")
    it = setup.model_item()                                         # 0.98.0: no house data yet
    assert it["level"] == "warn" and "Referenzhauses" in it["text"]
    config.set_option("two_node_u", 0.2)
    assert "Startwerte" in setup.model_item()["text"]               # nothing learned yet
    config.set_option("inlet_temp_entity", "")
    it = setup.model_item()
    assert it["level"] == "warn" and "Rücklauftemperatur" in it["text"]    # the fit cannot run
    config.set_option("two_node_params_source", "config")
    assert setup.model_item()["level"] == "info"                   # params from the configuration


def test_flow_of_the_model_is_checked():
    """0.98.0: heat output and spread give the flow; 3 kW at 5 K = 8.6 l/min."""
    assert setup.flow_item([])["level"] == "info"                  # the default, not checked yet
    it = setup.flow_item(_rows(20))
    assert it["level"] == "warn" and "8,6" in it["text"] and "13,2" in it["text"]
    config.set_option("two_node_flow_lpm", 9.0)
    assert setup.flow_item(_rows(20))["level"] == "ok"
    assert setup.flow_item(_rows(20, dhw=True)) is None            # hot water says nothing about the floor
    config.set_option("two_node_flow_lpm", config.DEFAULTS["two_node_flow_lpm"])
    config.set_option("thermal_power_entity", "")
    assert setup.flow_item(_rows(20))["level"] == "warn"           # the heat is computed from a guess
    config.set_option("flow_rate_entity", "sensor.flow")
    assert setup.flow_item(_rows(20)) is None


def test_missing_hot_water_status():
    assert setup.dhw_item(_rows(5)) is None                        # configured
    config.set_option("dhw_status_entity", "")
    assert setup.dhw_item(_rows(5))["level"] == "info"
    it = setup.dhw_item(_rows(5, outlet=52.0))
    assert it["level"] == "warn" and "52,0" in it["text"]


def test_legacy_lock():
    assert setup.legacy_item({"legacy_lock": True})["level"] == "bad"
    assert setup.legacy_item({}) is None and setup.legacy_item(None) is None


def test_summary_and_overview(monkeypatch):
    _write_log(_rows(3))
    s = setup.summary()
    assert set(s) == {"bad", "warn", "titles"}
    client = TestClient(server.create_app())
    extras = client.get("/api/status_extras").json()
    assert "setup" in extras and extras["setup"]["bad"] == s["bad"]


# ------------------------------------------------------------------ sensor picker
def test_candidates_by_unit_likely_first(monkeypatch):
    states = dict(GOOD)
    states["sensor.aussen_temperatur"] = _st(3.0, "°C", "Außentemperatur Garten")
    states["switch.pump"] = _st("on")
    states["sensor.kitchen"] = _st(21.0, "°C", "Küche")
    c = setup.candidates("outdoor_temp_entity", states)
    ents = [e["entity"] for e in c["entities"]]
    assert c["ok"] and ents[0] == "sensor.outdoor"                  # the current one first
    assert ents[1] == "sensor.aussen_temperatur"                    # then the likely ones
    assert "switch.pump" not in ents and "sensor.pth" not in ents   # wrong kind
    p = setup.candidates("thermal_power_entity", states)
    assert {e["entity"] for e in p["entities"]} == {"sensor.pth", "sensor.pv"}
    assert not setup.candidates("mqtt_password", states)["ok"]
    monkeypatch.setattr(setup, "live_states", lambda now=None: None)
    assert not setup.candidates("indoor_temp_entity")["ok"]


# ------------------------------------------------------------------ 0.102.0: the optional sensors
def test_every_entity_option_can_be_picked():
    entity_options = {k for k in config.DEFAULTS if k.endswith("_entity")}
    assert set(setup.PICKABLE) == entity_options - set(sensors.OUTPUTS)
    topics = {k for k, _ in sensors.TOPICS}
    for s in sensors.SENSORS:
        assert s.topic in topics | {sensors.REQ} and (s.help or s.topic == sensors.REQ), s.key
        assert s.kind in sensors.NUMERIC or s.kind in sensors.DOMAINS or s.kind in sensors.NEEDS, s.key


SLOTS = [{"start": "2026-12-10T13:00:00+01:00", "end": "2026-12-10T14:00:00+01:00", "value": 0.31}]
HOUSE = {
    "climate.hp": _st("heat"), "climate.away": _st("dry"), "sensor.mode": _st("Heating"), "sensor.words": _st("abc"),
    "binary_sensor.dhw": _st("on"), "input_boolean.fire": _st("off"), "sensor.flag": _st("off"), "sensor.count": _st("1", "x"),
    "weather.home": _st("cloudy"), "sensor.hz": _st(43, "Hz"), "number.max_hz": _st(120, "Hz"), "number.free": _st(3),
    "sensor.soc": _st(80, "%"), "sensor.wind": _st(18, "km/h"), "sensor.defrost_in": _st(95, "min"),
    "sensor.pv_fc": {"state": "5", "attributes": {"watts": {"2026-12-10T13:00:00+01:00": 800}}},
    "sensor.nordpool": {"state": "0.3", "attributes": {"unit_of_measurement": "EUR/kWh", "raw_today": SLOTS}},
    "event.octopus": {"state": "x", "attributes": {"rates": [{"start": "2026-12-10T13:00:00+01:00", "value_inc_vat": 0.2}]}},
    "sensor.epf": {"state": "0.3", "attributes": {"raw_forecast": SLOTS}},
    "sensor.gm": {"state": "unknown", "attributes": {"gm_now": -100, "gm_start": -300}},
    "sensor.floortwin_outlet": _st(30, "°C"), "sensor.room": _st(22.0, "°C"),
}


@pytest.mark.parametrize("key,want", [
    ("heating_control_entity", {"climate.hp", "climate.away", "sensor.mode", "sensor.flag"}),
    ("openweathermap_temp_entity", {"weather.home"}),
    ("dhw_status_entity", {"binary_sensor.dhw", "input_boolean.fire", "sensor.flag"}),
    ("hp_compressor_frequency_entity", {"sensor.hz", "number.max_hz"}),
    ("hp_freq_limit_control_entity", {"number.max_hz", "number.free"}),
    ("battery_soc_entity", {"sensor.soc"}), ("wind_speed_entity", {"sensor.wind"}),
    ("hp_time_to_defrost_entity", {"sensor.defrost_in"}), ("pv_forecast_entity", {"sensor.pv_fc"}),
    ("price_entity", {"sensor.nordpool", "event.octopus"}), ("price_forecast_entity", {"sensor.nordpool", "sensor.epf"}),
    ("hp_start_estimate_entity", {"sensor.gm"}), ("indoor_temp_entity", {"sensor.room"}),
])
def test_the_picker_offers_what_floortwin_can_read(key, want):
    config.set_option(key, "")
    assert {e["entity"] for e in setup.candidates(key, HOUSE)["entities"]} == want


def test_the_picker_keeps_the_current_one_and_can_show_all():
    config.set_option("battery_soc_entity", "sensor.words")                     # typed by hand, does not fit
    c = setup.candidates("battery_soc_entity", HOUSE)
    assert [e["entity"] for e in c["entities"]] == ["sensor.words", "sensor.soc"] and c["clearable"]
    everything = setup.candidates("battery_soc_entity", HOUSE, everything=True)
    assert len(everything["entities"]) == len(HOUSE) - 1                         # all but FloorTwin's own output
    assert not setup.candidates("outdoor_temp_entity", HOUSE)["clearable"]


def _optional(monkeypatch, states, **options):
    for k, v in options.items():
        config.set_option(k, v)
    items, c = _items(dict(GOOD, **states), monkeypatch)
    return items, c


def test_optional_sensors_by_topic(monkeypatch):
    items, c = _optional(monkeypatch, HOUSE, hp_start_estimate_entity="sensor.gm", wind_speed_entity="sensor.wind",
                         price_entity="sensor.nordpool", heating_control_entity="climate.hp", dhw_status_entity="binary_sensor.dhw",
                         fireplace_status_entity="input_boolean.fire")
    assert "5,0 m/s" in items["wind_speed_entity"]["text"] and items["price_entity"]["level"] == "ok"
    assert items["hp_start_estimate_entity"]["level"] == "ok"                    # state unknown while running is fine
    assert "Heizen" in items["heating_control_entity"]["text"] and "· an" in items["dhw_status_entity"]["text"]
    assert items["battery_soc_entity"]["level"] == "off" and "Akku" in items["battery_soc_entity"]["text"]
    power = next(g for g in c["optional"] if g["key"] == "power")
    assert power["set"] == 2 and power["warn"] == 0


def test_an_optional_sensor_floortwin_cannot_read_is_a_warning(monkeypatch):
    items, c = _optional(monkeypatch, HOUSE, pv_forecast_entity="sensor.words", price_entity="sensor.hz",
                         heating_control_entity="climate.away", openweathermap_temp_entity="sensor.outdoor",
                         hp_time_to_defrost_entity="sensor.gone", dhw_status_entity="sensor.words")
    for key in ("pv_forecast_entity", "price_entity", "heating_control_entity", "weather", "hp_time_to_defrost_entity",
                "dhw_status_entity"):
        assert items[key]["level"] == "warn", items[key]
    assert "watts" in items["pv_forecast_entity"]["text"] and c["counts"]["warn"] >= 6


def test_optional_sensors_without_home_assistant(monkeypatch):
    config.set_option("pv_forecast_entity", "sensor.pv_fc")
    monkeypatch.setattr(setup, "live_states", lambda now=None: None)
    health.save({"values": {"sensor.pv_fc": ["5", None], "sensor.pv": ["100", "W"]}, "failed": {}})
    items = {i["key"]: i for g in setup.checklist()["optional"] for i in g["items"]}
    assert items["pv_forecast_entity"]["level"] == "info"                        # its attributes are not known here
    assert items["pv_power_entity"]["level"] == "ok"


@pytest.fixture
def opts(monkeypatch, tmp_path):
    path = tmp_path / "options.json"
    monkeypatch.setattr(config, "OPTIONS_FILE", str(path))
    monkeypatch.delenv("SUPERVISOR_TOKEN", raising=False)
    base = {"data_dir": str(config.DATA_DIR), "indoor_temp_entity": "sensor.room"}
    path.write_text(json.dumps(base))
    yield path
    config.load(str(tmp_path / "missing.json"))


def test_save_sensor_writes_the_option(opts):
    res = setup.save_sensor({"key": "indoor_temp_entity", "entity": "sensor.living_room"})
    assert res["ok"], res
    assert json.loads(opts.read_text())["indoor_temp_entity"] == "sensor.living_room"
    assert config.INDOOR_TEMP_ENTITY == "sensor.living_room"
    assert not setup.save_sensor({"key": "cascade_kp", "entity": "sensor.x"})["ok"]          # not a sensor option
    assert not setup.save_sensor({"key": "pv_power_entity", "entity": "sensor.x; rm"})["ok"]  # not an entity id
    assert not setup.save_sensor({"key": "outdoor_temp_entity", "entity": ""})["ok"]          # required
    assert setup.save_sensor({"key": "pv_power_entity", "entity": ""})["ok"]                  # optional: cleared
    assert setup.save_sensor({"key": "price_entity", "entity": "sensor.nordpool"})["ok"]      # 0.102.0
    assert setup.save_sensor({"key": "inlet_temp_entity", "entity": "sensor.back"})["ok"]
    assert not setup.save_sensor({"key": "inlet_temp_entity", "entity": ""})["ok"]            # no heat output: it has to stay


def test_picker_endpoints_are_ingress_only():
    client = TestClient(server.create_app())
    assert client.get("/api/setup/entities", params={"key": "indoor_temp_entity"}).status_code == 403
    r = client.post("/api/action/setup_save", json={"key": "indoor_temp_entity", "entity": "sensor.x"})
    assert r.status_code == 403
    assert "setup" in client.get("/api/settings").json()


# ------------------------------------------------------------------ one upload area
def test_fit_grid_upload_goes_to_the_start_data(tmp_path):
    assert influx_import.detect_layout("ts,RT,AT,VLT,RLT,P,PV,sun,fireplace,dhw,heating,ok,valve,wind") == "fit_grid"
    assert influx_import.detect_layout("time,sensor.room,sensor.outdoor") == "wide"
    folder = influx_import.files_dir()
    os.makedirs(folder, exist_ok=True)
    with gzip.open(os.path.join(folder, "two_node_seed.gz"), "wt") as fh:
        fh.write("ts,RT,AT,ok\n2026-12-01T00:00:00+00:00,22.0,3.0,True\n")
    msg = settings.place_upload("import", folder, "two_node_seed.gz")
    assert "Fit-Raster" in msg
    assert not os.path.exists(os.path.join(folder, "two_node_seed.gz"))
    assert [f["name"] for f in settings._seed_files()] == ["two_node_seed.csv.gz"]
    with open(os.path.join(folder, "history.csv"), "w") as fh:
        fh.write("time,sensor.room\n2026-12-01T00:00:00Z,22.0\n")
    assert "Analysieren" in settings.place_upload("import", folder, "history.csv")
    assert os.path.exists(os.path.join(folder, "history.csv"))
    series, layouts = influx_import.read_files([os.path.join(folder, "history.csv")])
    assert layouts == {"history.csv": "wide"} and series


def test_import_reader_skips_a_fit_grid(tmp_path):
    p = tmp_path / "grid.csv"
    p.write_text("ts,RT,ok\n2026-12-01T00:00:00+00:00,22.0,True\n")
    series, layouts = influx_import.read_files([str(p)])
    assert layouts == {"grid.csv": "fit_grid"} and series == {}


# ------------------------------------------------------------------ cycle row
def test_cycle_row_has_the_heat_pump_setpoint_when_configured():
    ha = FakeHA(dict(BASE, **{"sensor.hp_setpoint": 29.0}))
    ft = cycle.FloorTwin(ha)
    row = ft.run_cycle(1_796_000_000.0)
    assert row["status"] == outputs.STATE_OK and "hp_setpoint" not in row
    config.set_option("hp_supply_setpoint_entity", "sensor.hp_setpoint")
    try:
        row = ft.run_cycle(1_796_000_600.0)
        assert row["hp_setpoint"] == 29.0
    finally:
        config.set_option("hp_supply_setpoint_entity", "")
