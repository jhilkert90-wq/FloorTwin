"""Building heat load sensor (counterpart of sensor.ml_heating_building_curve_kw)."""

from datetime import datetime, timezone

import pytest

from floortwin import building, cycle, model as tn

from .fake_ha import BASE, FakeHA

P = tn.TwoNodeParams()


def test_load_is_u_times_delta_t():
    assert building.load_kw(P, 22.3, 2.3) == pytest.approx(P.u * 20.0)
    assert building.load_kw(P, 22.3, 30.3, "cooling") == pytest.approx(P.u * 8.0)
    assert building.load_kw(P, 22.3, 25.0) < 0                     # outside the heating range: negative


def test_curve_attributes_match_the_state():
    a = building.attributes(P, 22.3, 2.0, "heating", gain_now_kw=0.5)
    i = a["heating_outdoor_temps"].index(2.0)
    assert a["heating_values"][i] == pytest.approx(building.load_kw(P, 22.3, 2.0), abs=0.01)
    a1, a0 = a["heating_coef_x1"], a["heating_coef_x0"]
    assert a1 * 2.0 + a0 == pytest.approx(building.load_kw(P, 22.3, 2.0), abs=1e-4)
    assert a["net_load_now_kw"] == pytest.approx(building.load_kw(P, 22.3, 2.0) - 0.5, abs=1e-3)
    assert a["load_with_base_gain_kw"] == pytest.approx(building.load_kw(P, 22.3, 2.0) - P.q0, abs=1e-3)


@pytest.mark.parametrize("mode", ["active", "shadow"])
def test_cycle_publishes_the_building_load(mode):
    from floortwin import config
    config.set_option("mode", mode)
    ha = FakeHA(BASE)
    row = cycle.FloorTwin(ha).run_cycle(datetime(2026, 12, 1, 9, 0, tzinfo=timezone.utc).timestamp())
    value, attrs = ha.written[building.ENTITY]
    target, outdoor = float(BASE["input_number.target"]), float(BASE["sensor.outdoor"])
    assert value == pytest.approx(P.u * (target - outdoor), abs=1e-3) and row["building_load_kw"] == pytest.approx(value, abs=1e-3)
    assert attrs["unique_id"] == "floortwin_building_load_kw" and attrs["unit_of_measurement"] == "kW"
    assert "net_load_now_kw" in attrs and attrs["climate_mode"] == "heating"


# ------------------------------------------------------------------ 0.100.0: curve for the fallback
def test_the_curve_line_is_the_models_steady_state():
    c = building.curve(P, 22.3)
    for ta in (-15.0, 0.0, 12.0):
        want = tn.steady_state(P, 22.3, ta, P.q0)["outlet"]
        assert c["supply_at_0"] - c["rise_per_k"] * ta == pytest.approx(want, abs=0.02)
    assert c["rise_per_k"] > 0


def test_cycle_publishes_the_curve_also_without_a_room_temperature():
    from floortwin import config
    ha = FakeHA({k: v for k, v in BASE.items() if k != "sensor.room"})
    cycle.FloorTwin(ha).run_cycle(datetime(2026, 12, 1, 9, 0, tzinfo=timezone.utc).timestamp())
    value, a = ha.written[building.CURVE_ENTITY]
    line = a["supply_at_0"] - a["rise_per_k"] * float(BASE["sensor.outdoor"])
    assert value == pytest.approx(min(max(line, config.CLAMP_MIN_ABS), config.CLAMP_MAX_ABS))
    assert a["target_indoor"] == float(BASE["input_number.target"]) and a["unit_of_measurement"] == "°C"


def test_the_curve_sensor_outlives_the_add_on():
    from floortwin import mqtt, outputs
    assert "availability_topic" not in mqtt.discovery_config(building.CURVE_ENTITY, outputs.own_meta(building.CURVE_ENTITY))
    other = "sensor.floortwin_status"
    assert "availability_topic" in mqtt.discovery_config(other, outputs.own_meta(other))


def test_the_documented_automations_use_what_is_published():
    import re
    import textwrap
    from pathlib import Path

    import yaml
    text = (Path(__file__).parents[1] / "floortwin" / "DOCS.md").read_text(encoding="utf-8")
    found = re.findall(r" +```yaml\n(.*?)```", text, re.S)
    blocks = [yaml.safe_load(textwrap.dedent(b)) for b in found if "alias: FloorTwin" in b]
    assert [b["alias"] for b in blocks] == ["FloorTwin supply setpoint to the heat pump", "FloorTwin is silent"]
    used = set(re.findall(r"state_attr\('sensor.floortwin_heating_curve', '(\w+)'\)", text))
    assert used == set(building.curve(P, 22.3)) and "fallback_c:" not in text
