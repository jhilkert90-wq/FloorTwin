"""0.81.0: expert options – shown grouped on the dashboard, saved typed, cleaned up to defaults."""

import json

import pytest

from floortwin import config, development
from floortwin.web import settings


@pytest.fixture
def opts(monkeypatch, tmp_path):
    path = tmp_path / "options.json"
    monkeypatch.setattr(config, "OPTIONS_FILE", str(path))
    monkeypatch.delenv("SUPERVISOR_TOKEN", raising=False)
    base = dict(config.DEFAULTS)                     # a pre-0.81.0 install: every option saved
    base["cascade_kp"] = 1.7
    base["indoor_temp_entity"] = "sensor.room"
    path.write_text(json.dumps(base))
    config.load(str(path))
    yield path
    config.load(str(tmp_path / "missing.json"))


def test_view_groups_every_expert_option_with_name_and_default(opts):
    v = settings.expert_view()
    keys = [o["key"] for g in v["groups"] for o in g["options"]]
    from floortwin import development                                  # under trial: page "Entwicklung"
    assert set(keys) == set(config.DEFAULTS) - set(config.BASIC) - development.options() and v["count"] == len(keys)
    kp = next(o for g in v["groups"] for o in g["options"] if o["key"] == "cascade_kp")
    assert kp["changed"] and kp["value"] == 1.7 and kp["default"] == config.DEFAULTS["cascade_kp"]
    assert kp["name"] != "cascade_kp"                                  # name from the translations
    assert v["saved_defaults"] == len(keys) - 1


def test_save_is_typed_and_ignores_basic_or_unknown_keys(opts):
    res = settings.expert_save({"values": {"cascade_kp": "2,5", "dhw_plan_enabled": True, "x": 1,
                                           "storage_min_run_hours": "3", "hp_freq_limit_enabled": True}})
    assert res["ok"] and res["saved"] == ["cascade_kp", "hp_freq_limit_enabled", "storage_min_run_hours"]
    saved = json.loads(opts.read_text())
    assert saved["cascade_kp"] == 2.5 and saved["hp_freq_limit_enabled"] is True
    assert config.CASCADE_KP == 2.5
    assert not settings.expert_save({"values": {"cascade_kp": "abc"}})["ok"]
    assert not settings.expert_save({"values": {}})["ok"]


def test_cleanup_drops_only_saved_defaults(opts):
    res = settings.expert_cleanup()
    saved = json.loads(opts.read_text())
    assert res["ok"] and res["removed"] == len(config.DEFAULTS) - len(config.BASIC) - 1
    assert saved["cascade_kp"] == 1.7 and saved["indoor_temp_entity"] == "sensor.room"
    assert set(saved) == set(config.BASIC) | {"cascade_kp"}
    assert config.CASCADE_KP == 1.7 and config.TWO_NODE_CR == config.DEFAULTS["two_node_cr"]
    assert settings.expert_cleanup()["removed"] == 0


def test_disturbance_forecast_stands_with_the_other_disturbance_options(opts):
    groups = {g["name"]: [o["key"] for o in g["options"]] for g in settings.expert_view()["groups"]}
    keys = groups["Modell und Fit"]
    assert keys.index("disturbance_forecast") == keys.index("two_node_disturbance_slow_hours") + 1
    assert "Sonstiges" not in groups


def test_every_expert_option_stands_in_exactly_one_group():
    """0.102.0: a new option gets its group in EXPERT_GROUPS; there is no "Sonstiges" any more."""
    listed = [k for _n, common, fine in settings.EXPERT_GROUPS for k in common + fine]
    assert len(listed) == len(set(listed)), "an option stands in two groups"
    expert = set(config.DEFAULTS) - set(config.BASIC)                # one under trial gets its group at the release
    assert expert - development.options() <= set(listed) <= expert
    assert all(common for _n, common, _f in settings.EXPERT_GROUPS)


def test_the_often_used_options_come_first(opts):
    for g in settings.expert_view()["groups"]:
        fine = [o["fine"] for o in g["options"]]
        assert fine == sorted(fine) and not fine[0], g["name"]
        assert not any(o["name"].startswith("[") for o in g["options"])            # the group says it already
