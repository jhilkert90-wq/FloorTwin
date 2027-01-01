"""Live values on the pages (0.120.0): Home Assistant's state now over the newest cycle row."""

import json
import time
from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient

from floortwin import config, livefile
from floortwin.web import data, live, server, setup

from tests.test_web import _row, _write_log

ENTITIES = {"INDOOR_TEMP_ENTITY": "sensor.room", "OUTDOOR_TEMP_ENTITY": "sensor.out", "OUTLET_TEMP_ENTITY": "sensor.vl",
            "INLET_TEMP_ENTITY": "sensor.rl", "THERMAL_POWER_ENTITY": "sensor.heat", "PV_POWER_ENTITY": "sensor.pv",
            "HP_COMPRESSOR_FREQUENCY_ENTITY": "sensor.hz", "DHW_STATUS_ENTITY": "binary_sensor.dhw",
            "DEFROST_STATUS_ENTITY": "binary_sensor.defrost", "HP_START_ESTIMATE_ENTITY": "sensor.start",
            "HP_TIME_TO_DEFROST_ENTITY": "sensor.countdown", "DHW_TOP_TEMP_ENTITY": "sensor.top"}


@pytest.fixture
def ha(monkeypatch):
    """The states of now; the newest cycle is five minutes old."""
    for k, v in ENTITIES.items():
        monkeypatch.setattr(config, k, v)
    monkeypatch.setattr(config, "FLOW_RATE_ENTITY", "")
    values = {"sensor.room": "22.4", "sensor.out": "1.5", "sensor.vl": "33.3", "sensor.rl": "28.1", "sensor.heat": "5100",
              "sensor.pv": "900", "sensor.hz": "57", "binary_sensor.dhw": "off", "binary_sensor.defrost": "off",
              "sensor.start": "0", "sensor.countdown": "12", "sensor.top": "51.5"}
    states = {e: {"entity_id": e, "state": v, "attributes": {}} for e, v in values.items()}
    states["sensor.start"]["attributes"] = {"gm_now": -150, "gm_start": -200, "status": "running"}
    monkeypatch.setattr(setup, "live_states", lambda now=None: states)
    t = datetime.now(timezone.utc) - timedelta(minutes=5)
    _write_log([_row(t - timedelta(minutes=10)), _row(t)])
    return states


def test_the_overview_shows_the_values_of_now(ha):
    n = TestClient(server.create_app()).get("/api/now").json()
    assert (n["room"], n["outdoor"], n["outlet"], n["inlet"], n["heat_kw"], n["pv_kw"]) == (22.4, 1.5, 33.3, 28.1, 5.1, 0.9)
    assert (n["hz"], n["gm"], n["dhw_temp"], n["hp_state"]) == (57, -150, 51.5, "running")
    assert n["live_ts"] > n["ts"]
    assert (n["target"], n["screed"], n["savings_eur"]) == (22.3, 24.4, 1.17)        # only a cycle works these out


def test_without_home_assistant_the_cycle_is_shown(ha, monkeypatch):
    monkeypatch.setattr(setup, "live_states", lambda now=None: None)
    n = data.now_view(live.row())
    assert n["live_ts"] is None and n["room"] == 22.1 and n["hz"] == 43


def test_a_sensor_without_a_value_keeps_the_one_of_the_cycle(ha):
    ha["sensor.room"]["state"] = "unavailable"
    ha["sensor.hz"]["state"] = "unknown"
    n = data.now_view(live.row())
    assert n["room"] == 22.1 and n["hz"] == 43 and n["outdoor"] == 1.5


def test_defrost_and_hot_water_follow_the_sensors(ha):
    ha["binary_sensor.defrost"]["state"] = "on"
    n = data.now_view(live.row())
    assert n["hp_state"] == "defrost" and n["blocking"] == ["binary_sensor.defrost"]
    ha["binary_sensor.defrost"]["state"], ha["binary_sensor.dhw"]["state"] = "off", "on"
    assert data.now_view(live.row())["hp_state"] == "dhw"
    ha["binary_sensor.dhw"]["state"] = "off"                    # over, but the newest cycle still ran in the defrost
    r = dict(data.last_cycle(), blocking=["binary_sensor.defrost"], blocking_setpoint={"phase": "hold_defrost"})
    r["freqlimit"] = dict(r["freqlimit"], status="held", reason="defrost")
    n = data.now_view(live.overlay(r))
    assert n["hp_state"] == "running" and not n["blocking"]


def test_degree_minutes_are_live_during_a_lock(ha):
    r = data.last_cycle()
    del r["C"]
    assert data.now_view(live.overlay(r))["gm"] == -150


def test_the_charts_reach_the_present(ha):
    c = TestClient(server.create_app())
    last = c.get("/api/timeline?hours=24").json()["history"][-1]
    assert (last["room"], last["hz"], last["outdoor"]) == (22.4, 57, 1.5)
    assert last["t"] > data.last_cycle()["ts"]
    assert c.get("/api/history?hours=24").json()["points"][-1]["room"] == 22.4
    assert c.get("/api/loop").json()["hp"]["hz"] == 57
    assert "57" in json.dumps(c.get("/api/why").json())


def _minute(now, **cur):
    st = {"window": {"t": now, "cur": {"start": now - 5400.0, "carry": 0.0, "miss": -0.42, "losing": False, **cur}}}
    livefile.write(now, st, {"hz": 40, "status": "limiting", "mode": "cap"}, {"phase": "settled", "trim_kw": 0.2})


def test_limit_and_heating_window_come_from_the_minute_loop(ha):
    now = time.time()
    _minute(now)
    r = data.last_cycle()
    r["freqlimit"]["window"] = {"minutes": 77, "elapsed_min": 80, "miss_kwh": 0.0}
    fl = live.overlay(r)["freqlimit"]
    assert fl["hz"] == 40 and fl["trim_kw"] == 0.2
    assert fl["window"] == {"minutes": 102, "elapsed_min": 90, "miss_kwh": -0.42, "countdown": True}
    assert live.window_state({"window": {"t": now - 300, "log": [1]}})["window"]["cur"]["miss"] == -0.42
    _minute(now - 900)                                          # older than the cycle or the loop stands: the cycle counts
    assert live.overlay(r)["freqlimit"]["hz"] == 49


def test_a_failed_request_is_not_repeated_for_every_card(monkeypatch):
    calls = []

    class Down:
        def get_all_states(self):
            calls.append(1)
            raise OSError("down")

    monkeypatch.setattr(setup, "_ha_client", Down)
    monkeypatch.setattr(setup, "_LIVE", {"at": 0.0, "states": None, "failed": 0.0})
    assert setup.live_states(1000.0) is None and setup.live_states(1010.0) is None and len(calls) == 1
    setup.live_states(1031.0)
    assert len(calls) == 2


def test_rooms_and_sensor_list(ha):
    ha["sensor.kitchen"] = {"state": "22.0", "attributes": {}}
    block = {"reference": 22.1, "weighted_mean": 21.6, "weighted_error_k": -0.4,
             "rooms": {"Kitchen": {"temp": 21.8, "error_k": -0.2, "weight": 1.0}, "Bath": {"temp": 21.4, "error_k": -0.6, "weight": 1.0}}}
    b = live.rooms_now(block, {"Kitchen": "sensor.kitchen", "Bath": "sensor.bath"})
    assert b["reference"] == 22.4 and b["weighted_mean"] == 21.7 and b["weighted_error_k"] == -0.3
    assert b["rooms"]["Kitchen"] == {"temp": 22.0, "error_k": 0.0, "weight": 1.0} and b["rooms"]["Bath"]["temp"] == 21.4
    v = live.sensors({"rows": [{"entity": "sensor.room", "state": "21.0", "unit": None}, {"entity": "sensor.gone", "state": "1"}]})
    assert [r["state"] for r in v["rows"]] == ["22.4", "1"]


def test_the_suns_heat_follows_pv_and_sun_protection(ha, monkeypatch):
    """The arrow from PV to the room: what the control counts, from the PV power and the blinds of now."""
    for k, v in {"TWO_NODE_PARAMS_SOURCE": "config", "TWO_NODE_GPV": 1.2, "TWO_NODE_DPV": 0.0, "TWO_NODE_BL": 0.5,
                 "TWO_NODE_Q0": 0.3, "SUN_PROTECTION_ENTITY": "binary_sensor.blinds"}.items():
        monkeypatch.setattr(config, k, v)
    assert data.now_view(live.row())["sun_heat_kw"] == 1.08                 # 0.9 kW PV, without the base gain q0
    ha["binary_sensor.blinds"] = {"state": "on", "attributes": {}}
    assert data.now_view(live.row())["sun_heat_kw"] == 0.54
    ha["sensor.pv"]["state"] = "0"
    assert data.now_view(live.row())["sun_heat_kw"] == 0.0
    r = data.last_cycle()
    assert data.now_view(r)["sun_heat_kw"] == 0.34                          # without Home Assistant: the cycle's 0.28 kW
    r["meas"]["sun_est_kw"] = 2.0                                           # a house without PV: the estimated sun
    assert data.now_view(r)["sun_heat_kw"] == 2.4
    del r["meas"]["sun_est_kw"], r["meas"]["pv_kw"]
    assert data.now_view(r)["sun_heat_kw"] is None
