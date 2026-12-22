"""0.98.0: the rule for new features – first the page "Entwicklung", then their permanent place."""

import json
import pathlib

import pytest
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
    assert other <= set(RULE["other"]), "give a released option its group in EXPERT_GROUPS"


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
