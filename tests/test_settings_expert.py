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


def _groups():
    return {g["name"]: [o["key"] for o in g["options"]] for g in settings.expert_view()["groups"]}


def test_disturbance_forecast_stands_with_the_other_disturbance_options(opts):
    groups = _groups()
    keys = groups["Unerklärte Wärme und Lüften"]
    assert {"disturbance_forecast", "two_node_gain_profile", "two_node_disturbance_slow_hours"} <= set(keys)
    assert "Sonstiges" not in groups


def test_options_that_act_together_stand_together(opts):
    """0.113.1 (owner: "settings are far apart"): frequency, run time and power of the compressor in one group."""
    groups = _groups()
    assert {"hp_freq_limit_min_hz", "hp_freq_limit_max_hz", "hp_min_heat_kw", "storage_min_run_hours",
            "storage_start_cost_eur"} <= set(groups["Verdichter"])
    assert groups["Regler C"][:2] == ["cascade_kp", "cascade_ti_hours"]
    assert {"price_cheap_offset_k", "price_expensive_offset_k", "pv_offset_k"} <= set(groups["Räume und Komfort"])


def test_groups_of_an_area_follow_each_other(opts):
    areas = [g["area"] for g in settings.expert_view()["groups"]]
    assert list(dict.fromkeys(areas)) == [a for a, _g in settings.EXPERT_AREAS]
    assert areas == sorted(areas, key=[a for a, _g in settings.EXPERT_AREAS].index)


def test_a_feature_under_trial_names_the_group_it_will_stand_in():
    group = {k: n for n, common, fine in settings.EXPERT_GROUPS for k in common + fine}
    for f in development.FEATURES:
        if f.option in group and "Experteneinstellungen → " in f.place:
            assert f.place.endswith("→ " + group[f.option]), f.option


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
