"""0.98.0: the rule for new features – first the page "Entwicklung", then their permanent place."""

import json
import pathlib
from dataclasses import replace

import pytest
import yaml
from fastapi.testclient import TestClient

from floortwin import config, development
from floortwin.web import server, settings

RULE = json.loads((pathlib.Path(__file__).parent / "fixtures" / "released_options.json").read_text())
RELEASED = set(RULE["released"])


def test_a_new_option_starts_under_development():
    """A new option belongs into development.FEATURES (switched off) until the owner releases it."""
    trial = development.options()
    assert set(config.DEFAULTS) - RELEASED == trial, "new options start in floortwin/development.py"
    assert not RELEASED - set(config.DEFAULTS), "remove deleted options from released_options.json"
    for f in development.FEATURES:
        assert config.DEFAULTS[f.option] == f.off and f.on != f.off, f"{f.option} must be off by default"
        assert f.option not in config.BASIC and f.name and f.text and f.since and f.place


def test_a_released_option_has_a_real_expert_group():
    other = {k for k in RELEASED if k not in config.BASIC and settings._group_of(k) == settings.OTHER_GROUP}
    assert not other, "give a released option its group in EXPERT_GROUPS"


# ------------------------------------------------------------------ with a sample feature
SAMPLE = development.Feature(option="cascade_kp", name="Einschalten", text="Entwicklung", since="9.9.9",
                             place="Regelung", on=3.0, off=config.DEFAULTS["cascade_kp"])


@pytest.fixture
def opts(monkeypatch, tmp_path):
    path = tmp_path / "options.json"
    monkeypatch.setattr(config, "OPTIONS_FILE", str(path))
    monkeypatch.delenv("SUPERVISOR_TOKEN", raising=False)
    path.write_text(json.dumps({"indoor_temp_entity": "sensor.room"}))
    config.load(str(path))
    monkeypatch.setattr(development, "FEATURES", [SAMPLE])
    yield path
    config.load(str(tmp_path / "missing.json"))


def _expert():
    return {o["key"]: o["value"] for g in settings.expert_view()["groups"] for o in g["options"]}


def test_switch_and_move_to_its_place(opts, monkeypatch):
    assert development.view()["features"][0]["on"] is False
    assert "cascade_kp" not in _expert()                          # only on the development page
    assert development.switch({"option": "cascade_kp", "on": True})["ok"]
    assert config.CASCADE_KP == 3.0 and development.view()["features"][0]["on"] is True
    monkeypatch.setattr(development, "FEATURES", [])               # released: the entry is gone ...
    assert development.view() == {"features": []}
    assert _expert()["cascade_kp"] == 3.0                          # ... the setting stays


def test_switch_off_again_and_reject_the_rest(opts):
    development.switch({"option": "cascade_kp", "on": True})
    assert development.switch({"option": "cascade_kp", "on": False})["ok"]
    assert config.CASCADE_KP == config.DEFAULTS["cascade_kp"]
    for body in (None, {}, {"option": "cascade_ti_hours", "on": True}, {"option": "cascade_kp", "on": "yes"}):
        assert development.switch(body)["ok"] is False


def test_endpoint(opts):
    client = TestClient(server.create_app())
    f = client.get("/api/development?lang=en").json()["features"][0]
    assert f["name"] == "Switch on" and f["on"] is False and f["since"] == "9.9.9"
    assert client.post("/api/action/dev_switch", json={"option": "cascade_kp", "on": True}).status_code == 403


# ------------------------------------------------------------------ numbers that belong to a feature
def test_the_numbers_of_a_feature_match_the_schema():
    schema = yaml.safe_load((pathlib.Path(__file__).parents[1] / "floortwin" / "config.yaml").read_text())["schema"]
    values = [v for f in development.FEATURES for v in f.values]
    assert values
    for v in values:
        assert schema[v.option] == f"float({v.low},{v.high})?" and v.low <= config.DEFAULTS[v.option] <= v.high


def test_a_number_is_edited_on_the_card_of_its_feature(opts, monkeypatch):
    key = "hp_freq_limit_window_budget_kwh"
    monkeypatch.setattr(development, "FEATURES", [replace(SAMPLE, values=(development.Value(key, 0.1, 1.0, "kWh"),))])
    assert key not in _expert()                                    # under trial like its feature
    v = development.view()["features"][0]["values"][0]
    assert v["value"] == 0.5 and v["unit"] == "kWh" and v["help"] and not v["name"].startswith("[")
    assert development.set_value({"option": key, "value": 0.8})["ok"]
    assert config.HP_FREQ_LIMIT_WINDOW_BUDGET_KWH == 0.8 and json.loads(opts.read_text())[key] == 0.8
    for value in (0.05, 1.1, None, "0.4", True, float("nan")):
        assert development.set_value({"option": key, "value": value})["ok"] is False
    for body in (None, {}, {"option": "cascade_kp", "value": 1.0}):
        assert development.set_value(body)["ok"] is False
    assert config.HP_FREQ_LIMIT_WINDOW_BUDGET_KWH == 0.8
    monkeypatch.setattr(development, "FEATURES", [])               # released: in the expert settings, the value stays
    assert _expert()[key] == 0.8


def test_the_newest_features_come_first():
    versions = [tuple(int(x) for x in f["since"].split(".")) for f in development.view()["features"]]
    assert versions == sorted(versions, reverse=True) and len(versions) == len(development.FEATURES)
    same = [f.option for f in development.newest_first() if f.since == "0.139.0"]
    assert same == [f.option for f in development.FEATURES if f.since == "0.139.0"]         # equal versions keep their order
