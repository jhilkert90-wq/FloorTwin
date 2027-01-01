"""0.103.0: guided setup – steps, automation text and the switch the server checks."""
import re
import textwrap
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
import yaml
from fastapi.testclient import TestClient

from floortwin import config, i18n, supervisor
from floortwin.web import guide, guide_yaml, server, setup

DOCS = Path(__file__).parents[1] / "floortwin"


def _st(value, unit=None, **attrs):
    if unit:
        attrs["unit_of_measurement"] = unit
    return {"state": str(value), "attributes": attrs}


CURVE = {"supply_at_0": 28.41, "rise_per_k": 0.412, "lowest": 20.0, "highest": 36.0}
GOOD = {"sensor.room": _st(21.6, "°C"), "input_number.soll": _st(22.0, "°C"), "sensor.out": _st(5.0, "°C"),
        "sensor.supply": _st(28.0, "°C"), "sensor.ret": _st(24.0, "°C"), "number.hp": _st(26.0, "°C"),
        "weather.home": _st("cloudy"), "sensor.floortwin_heating_curve": _st(26.4, "°C", **CURVE),
        "sensor.floortwin_status": _st("ok", mode="shadow")}
OPTIONS = dict(setup_guide=True, indoor_temp_entity="sensor.room", target_indoor_temp_entity="input_number.soll",
               outdoor_temp_entity="sensor.out", outlet_temp_entity="sensor.supply", inlet_temp_entity="sensor.ret",
               two_node_u=0.2)


@pytest.fixture
def house(monkeypatch, tmp_path):
    """A set-up installation in shadow; ``states`` and ``rows`` can be changed by the test."""
    monkeypatch.setattr(config, "OPTIONS_FILE", str(tmp_path / "options.json"))
    monkeypatch.delenv("SUPERVISOR_TOKEN", raising=False)
    guide._DAYS.clear()
    setup.reset_live()
    assert supervisor.replace_options(dict(OPTIONS, data_dir=str(tmp_path)))[0]
    config.load()

    now = datetime.now(timezone.utc)

    class House:
        states = {k: dict(v) for k, v in GOOD.items()}
        rows = [{"type": "cycle", "ts": (now - timedelta(minutes=10 * i)).isoformat(),
                 "meas": {"outlet": 28.0, "inlet": 24.0, "power_kw": 3.0}} for i in reversed(range(600))]
    h = House()
    monkeypatch.setattr(setup, "live_states", lambda now=None: h.states)
    monkeypatch.setattr(guide, "recent_cycles", lambda hours: h.rows)
    monkeypatch.setattr(guide, "last_cycle", lambda: h.rows[-1] if h.rows else None)
    yield h
    guide._DAYS.clear()
    setup.reset_live()


def _steps():
    return {s["key"]: s for s in guide.view()["steps"]}


def _set(**options):
    assert supervisor.save_options(options)[0]
    config.load()


# ---------------------------------------------------------------- off by default
def test_off_there_is_no_guide_and_no_switch(house):
    _set(setup_guide=False)
    assert guide.view() is None
    for call in (guide.set_mode({"mode": "active"}), guide.set_mode({"mode": "shadow"}), guide.save_price({"on": True}),
                 guide.save_limits({"min": 20, "max": 35}), setup.save_sensor({"key": "guide_target", "entity": "number.hp"})):
        assert not call["ok"]
    assert config.MODE == "shadow" and not setup.candidates("guide_target", house.states)["ok"]


# ---------------------------------------------------------------- the steps, from zero to active
def test_a_new_installation_step_by_step(house, tmp_path):
    supervisor.replace_options({"setup_guide": True, "data_dir": str(tmp_path)})
    config.load()
    house.rows = []
    v = guide.view()
    assert [s["key"] for s in v["steps"]] == ["sensors", "house", "limits", "heatpump", "extras", "automation", "switch"]
    assert v["done"] == 0 and v["of"] == 6 and not v["steps"][6]["ready"]
    for key in ("indoor_temp_entity", "target_indoor_temp_entity", "outdoor_temp_entity", "outlet_temp_entity", "inlet_temp_entity"):
        assert setup.save_sensor({"key": key, "entity": OPTIONS[key]})["ok"]
        assert not guide.set_mode({"mode": "active"})["ok"]                      # never earlier than everything is there
    assert _steps()["sensors"]["done"] and not _steps()["house"]["done"]
    _set(two_node_u=0.2)                                                         # what the wizard writes
    assert _steps()["house"]["done"]
    assert guide.save_limits({"min": 20, "max": 34})["ok"] and config.CLAMP_MAX_ABS == 34.0 and _steps()["limits"]["done"]
    s = _steps()["automation"]
    assert not s["done"] and s["yaml"] is None and s["item"]["level"] == "bad"
    assert setup.save_sensor({"key": "guide_target", "entity": "number.hp"})["ok"]
    s = _steps()["automation"]
    assert s["done"] and "number.hp" in s["yaml"]["supply"]
    r = guide.set_mode({"mode": "active"})
    assert not r["ok"] and "Regelschleife" in r["message"] and config.MODE == "shadow"
    house.rows = type(house).rows
    assert _steps()["switch"]["ready"] and guide.set_mode({"mode": "active"})["ok"] and config.MODE == "active"
    v = guide.view()
    assert v["done"] == 5 and v["steps"][6]["active"]
    assert guide.set_mode({"mode": "shadow"})["ok"] and config.MODE == "shadow"


def _without(states, key):
    states.pop(key)


@pytest.mark.parametrize("change,word", [
    (lambda h: _without(h.states, "sensor.room"), "Raumtemperatur"),
    (lambda h: h.states.update({"sensor.out": _st("unavailable", "°C")}), "Außentemperatur"),
    (lambda h: h.states.update({"sensor.room": _st(45.0, "°C")}), "Raumtemperatur"),              # not a room
    (lambda h: h.states.update({"sensor.supply": _st(2.1, "bar")}), "Vorlauftemperatur"),
    (lambda h: h.states.update({"input_number.soll": _st("abc")}), "Soll-Raumtemperatur"),
    (lambda h: h.states.update({"sensor.ret": _st("unknown", "°C")}), "Rücklauftemperatur"),
    (lambda h: _set(inlet_temp_entity=""), "Wärmeleistung oder Rücklauf"),
    (lambda h: _set(two_node_u=config.DEFAULTS["two_node_u"]), "Modell"),
    (lambda h: h.rows.clear() or h.rows.append({"ts": "2026-01-01T00:00:00+00:00"}), "Regelschleife"),
    (lambda h: [r["meas"].update(outlet=20.0) for r in h.rows], "vertauscht"),
    (lambda h: h.states.update({"sensor.ml_heating_state": dict(_st("0"), last_updated=datetime.now(timezone.utc).isoformat())}), "ML Heating"),
    (lambda h: _set(target_outlet_temp_entity=""), "Ausgabe"),
    (lambda h: _set(clamp_min_abs=40.0), "Grenzen"),
])
def test_the_server_refuses_to_switch_on(house, change, word):
    house.rows = [dict(r, meas=dict(r["meas"])) for r in house.rows]
    assert all(c["ok"] for c in guide.requirements(house.states))
    change(house)
    r = guide.set_mode({"mode": "active"})
    assert not r["ok"] and word in r["message"] and config.MODE == "shadow", r


def test_without_home_assistant_only_shadow_is_possible(house, monkeypatch):
    monkeypatch.setattr(setup, "live_states", lambda now=None: None)
    assert not guide.set_mode({"mode": "active"})["ok"] and len(guide.view()["steps"]) == 7
    _set(mode="active")
    house.states.clear()
    assert guide.set_mode({"mode": "shadow"})["ok"] and config.MODE == "shadow"
    assert not guide.set_mode({"mode": "off"})["ok"] and not guide.set_mode(None)["ok"]


def test_a_missing_unit_does_not_block(house):
    house.states["sensor.room"] = _st(21.6)
    assert guide.set_mode({"mode": "active"})["ok"]


def test_fahrenheit_is_converted_and_the_automation_warns(house):
    house.states["sensor.out"] = _st(41.0, "°F")
    assert all(c["ok"] for c in guide.requirements(house.states)) and _steps()["automation"]["fahrenheit"]


@pytest.mark.parametrize("body", [{}, {"min": "x", "max": 35}, {"min": 5, "max": 35}, {"min": 20, "max": 70}, {"min": 33, "max": 35}, None])
def test_limits_have_to_be_sensible(house, body):
    assert not guide.save_limits(body)["ok"] and not _steps()["limits"]["done"]


def test_price_switch(house):
    assert guide.save_price({"on": True})["ok"] and config.ELECTRICITY_PRICE_ENABLED
    assert guide.save_price({"on": False})["ok"] and not config.ELECTRICITY_PRICE_ENABLED
    assert not guide.save_price({"on": "yes"})["ok"]


def test_watching_time(house):
    s = _steps()["switch"]
    assert "mindestens 3" in s["info"][0] and len(s["warn"]) == 1                # only the open automation
    guide._DAYS.clear()
    house.rows = house.rows[-144:]
    s = _steps()["switch"]
    assert "Seit 1,0 Tagen" in s["info"][0] and s["ready"] and len(s["warn"]) == 2       # a recommendation, no lock


# ---------------------------------------------------------------- automation
def _doc_blocks(name, n=3):
    text = (DOCS / name).read_text(encoding="utf-8")
    return [textwrap.dedent(b) for b in re.findall(r"^ *```yaml\n(.*?)^ *```$", text, re.S | re.M)][:n]


@pytest.mark.parametrize("lang,name", [("de", "DOCS.de.md"), ("en", "DOCS.md")])
def test_the_text_is_the_one_of_the_documentation(lang, name):
    assert [i18n.t(guide_yaml.SUPPLY, lang), i18n.t(guide_yaml.SILENT, lang), textwrap.dedent(i18n.t(guide_yaml.LIMIT, lang))] == _doc_blocks(name)


@pytest.mark.parametrize("name", ["DOCS.de.md", "DOCS.md"])
def test_the_lines_for_an_own_limit_automation_fit_in(name):
    """0.134.0: one block above the message, the other at the very end; the limit comes back once FloorTwin is there again."""
    _, silent, lift, back = _doc_blocks(name, 4)
    at = "  - action: notify.mobile_app_my_phone"
    whole = yaml.safe_load(silent.replace(at, textwrap.indent(lift, "  ") + at) + textwrap.indent(back, "  "))
    assert [next(iter(a)) if "action" not in a else a["action"] for a in whole["actions"]] == [
        "delay", "condition", "number.set_value", "notify.mobile_app_my_phone", "wait_template", "number.set_value"]
    first, last = whole["actions"][2], whole["actions"][5]
    assert first["target"] == last["target"] and "sensor.floortwin_compressor_max_hz" in last["data"]["value"]


def test_the_automation_has_the_own_entities(house):
    _set(target_outlet_temp_entity="sensor.my_supply", notify_service="notify.my_phone")
    house.states["input_number.hp"] = _st(26.0, "°C")
    assert guide.save_target("input_number.hp")["ok"]
    a = guide.automation(house.states)
    for text in a.values():
        assert not re.search(r"heat_pump_supply_setpoint|outdoor_temperature|ml_vorlauf|mobile_app_my_phone|[^_]number\.", text)
    supply, silent = yaml.safe_load(a["supply"]), yaml.safe_load(a["silent"])
    default = supply["actions"][0]["default"]
    assert default[-1] == {"action": "input_number.set_value", "target": {"entity_id": "input_number.hp"}, "data": {"value": "{{ curve_c }}"}}
    v = default[1]["variables"]
    assert [re.search(r"float\(([^)]*)\)", v[k]).group(1) for k in ("at_0", "rise", "lowest", "highest")] == ["28.41", "0.412", "20", "36"]
    assert "sensor.out'" in v["outdoor"] and supply["triggers"][0]["entity_id"] == "sensor.my_supply"
    assert silent["actions"][-1]["action"] == "notify.my_phone"


@pytest.mark.parametrize("lang", ["de", "en"])
def test_a_silent_add_on_leaves_no_frequency_limit_behind(house, lang):
    """0.133.1: the limit FloorTwin sets itself stays in the heat pump when the add-on stops; the automation lifts it."""
    i18n.set_system_language(lang)
    guide.save_target("number.hp")
    _set(hp_freq_limit_enabled=True, notify_service="mobile_app_x")
    assert [a.get("action") for a in yaml.safe_load(guide.automation(house.states)["silent"])["actions"]][2:] == ["mobile_app_x"]
    _set(hp_freq_limit_control_entity="input_number.max_hz", hp_freq_limit_max_hz=95)
    silent = guide.automation(house.states)["silent"]
    actions = yaml.safe_load(silent)["actions"]
    assert actions[2] == {"action": "input_number.set_value", "target": {"entity_id": "input_number.max_hz"}, "data": {"value": 95}}
    assert actions[3]["action"] == "mobile_app_x" and guide.HERE not in silent       # first the limit: a failed message stops the rest
    _set(hp_freq_limit_enabled=False)
    assert "max_hz" not in guide.automation(house.states)["silent"]


def test_does_the_heat_pump_follow(house):
    guide.save_target("number.hp")
    assert guide.follows(house.states)["ok"]                                     # 26.0 against 26.4 of the curve
    house.states["number.hp"] = _st(31.0, "°C")
    assert not guide.follows(house.states)["ok"]
    house.states["sensor.floortwin_status"] = _st("ok", mode="active")           # controls: FloorTwin's own value counts
    house.states["sensor.ml_vorlauftemperatur"] = _st(31.2, "°C")
    assert guide.follows(house.states)["ok"]
    house.states["number.hp"] = _st("unavailable")
    assert not guide.follows(house.states)["ok"]
    house.states.pop("sensor.ml_vorlauftemperatur")
    house.states["number.hp"] = _st(31.0, "°C")
    assert not guide.follows(house.states)["ok"]


@pytest.mark.parametrize("entity,ok", [("number.hp", True), ("input_number.x", True), ("sensor.x", False), ("", False), ("number.x'}}", False)])
def test_only_a_number_can_be_the_setpoint(house, entity, ok):
    assert setup.save_sensor({"key": "guide_target", "entity": entity})["ok"] is ok
    offered = {e["entity"] for e in setup.candidates("guide_target", house.states)["entities"]}
    assert offered == {"input_number.soll", "number.hp"}


# ---------------------------------------------------------------- web
def test_only_through_home_assistant(house, monkeypatch):
    c = TestClient(server.create_app())
    assert c.post("/api/action/mode_switch", json={"mode": "active"}).status_code == 403 and config.MODE == "shadow"
    monkeypatch.setattr(server, "is_ingress", lambda conn: True)
    r = c.post("/api/action/mode_switch", json={"mode": "active"})
    assert r.status_code == 200 and r.json()["ok"] and config.MODE == "active"
    page = c.get("/api/settings").json()
    assert page["guide"]["steps"][6]["done"] and "error" not in page["setup"]
    _set(setup_guide=False)
    assert c.get("/api/settings").json()["guide"] is None


# ---------------------------------------------------------------- 0.125.0: the heat pump
def _hp(**values):
    return guide.save_heatpump({"values": values, "limit": True})


def test_the_heat_pump_step_saves_what_the_sensor_does_not_tell(house):
    s = _steps()["heatpump"]
    fields = {f["key"]: f for f in s["fields"]}
    assert not s["done"] and fields["hp_gm_start"]["value"] is None and fields["hp_gm_start"]["sensor"] is None
    assert _hp(hp_gm_start=-60, hp_gm_stop=0, hp_min_heat_kw=1.2, two_node_p_max_kw=7.5)["ok"]
    assert (config.HP_GM_START, config.HP_MIN_HEAT_KW, config.HP_FREQ_LIMIT_ENABLED) == (-60, 1.2, True)
    assert _steps()["heatpump"]["done"]
    house.states["sensor.gm"] = _st(5, gm_now=-10, gm_start=-200, gm_stop=0)
    _set(hp_start_estimate_entity="sensor.gm")
    fields = {f["key"]: f for f in _steps()["heatpump"]["fields"]}
    assert fields["hp_gm_start"]["sensor"] == -200 and fields["hp_gm_aux_start_difference"]["sensor"] is None
    assert _hp(hp_gm_start=None)["ok"] and config.HP_GM_START == 0


@pytest.mark.parametrize("values", [{"hp_gm_start": 5}, {"hp_gm_start": -60, "hp_gm_stop": -80}, {"hp_min_heat_kw": 9.0},
                                    {"hp_gm_stop": None}, {"hp_min_heat_kw": True}, {"hp_freq_limit_min_hz": 60, "hp_freq_limit_max_hz": 50}])
def test_impossible_heat_pump_values_are_refused(house, values):
    before = (config.HP_GM_START, config.HP_MIN_HEAT_KW)
    assert not _hp(**values)["ok"] and (config.HP_GM_START, config.HP_MIN_HEAT_KW) == before
    assert not guide.save_heatpump({"values": {}})["ok"] and not _steps()["heatpump"]["done"]
