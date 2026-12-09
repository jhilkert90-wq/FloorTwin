"""0.56.0: a fresh install with only the building data and a few entities, no NIBE features."""

import pytest
import yaml

from floortwin import config, cycle, hpdrive, outputs

from .fake_ha import FakeHA

T0 = 1_796_000_000.0
MINIMAL = {"input_number.target": 21.5, "sensor.room": 21.0, "sensor.outdoor": 2.0, "sensor.supply": 27.0}


def _fresh(tmp_path, mode):
    """Only the add-on defaults plus room / target / outdoor / supply (no heat, no return, no NIBE)."""
    config.apply({"mode": mode, "data_dir": str(tmp_path / "fresh"), "two_node_fit_enabled": False,
                  "legacy_import": False, "target_indoor_temp_entity": "input_number.target",
                  "indoor_temp_entity": "sensor.room", "outdoor_temp_entity": "sensor.outdoor",
                  "outlet_temp_entity": "sensor.supply", "openweathermap_temp_entity": ""})


@pytest.mark.parametrize("mode", ["shadow", "active"])
def test_runs_with_minimal_entities(tmp_path, mode):
    _fresh(tmp_path, mode)
    ha = FakeHA(MINIMAL)
    ft = cycle.FloorTwin(ha)
    sent = []
    for i in range(8):
        row = ft.run_cycle(T0 + 600 * i)
        assert row["status"] in (outputs.STATE_OK, outputs.STATE_FALLBACK), row
        out = ha.written["sensor.floortwin_outlet"][0]
        assert out is not None and config.CLAMP_MIN_ABS <= out <= config.CLAMP_MAX_ABS
        sent.append(out)
    if mode == "active":
        assert "sensor.ml_vorlauftemperatur" in ha.written
    else:
        assert "sensor.ml_vorlauftemperatur" not in ha.written
    # no heat measurement: the drive must not run away to clamp_max (0.56.0)
    assert max(sent) < config.CLAMP_MAX_ABS
    for e in ha.written:      # nothing NIBE-specific is written
        assert e.startswith("sensor.floortwin_") or e.startswith("sensor.ml_"), e
    assert not getattr(ha, "numbers", [])


def test_empty_heating_control_means_heating(tmp_path):
    _fresh(tmp_path, "shadow")
    assert config.HEATING_CONTROL_ENTITY == ""
    row = cycle.FloorTwin(FakeHA(MINIMAL)).run_cycle(T0)
    assert row["status"] != outputs.STATE_OFF


def test_missing_outdoor_is_reported(tmp_path):
    _fresh(tmp_path, "active")
    ha = FakeHA({k: v for k, v in MINIMAL.items() if k != "sensor.outdoor"})
    row = cycle.FloorTwin(ha).run_cycle(T0)
    assert row["status"] == outputs.STATE_MISSING_SENSORS
    assert "sensor.ml_vorlauftemperatur" not in ha.written


def test_missing_outdoor_uses_the_forecast(tmp_path):
    _fresh(tmp_path, "shadow")
    config.set_option("openweathermap_temp_entity", "weather.home")
    ha = FakeHA({k: v for k, v in MINIMAL.items() if k != "sensor.outdoor"})
    ha.forecast = [3.0] * 48
    row = cycle.FloorTwin(ha).run_cycle(T0)
    assert row["outdoor_from_forecast"] and row["status"] != outputs.STATE_MISSING_SENSORS


def test_drive_without_heat_keeps_a_fixed_push():
    st = {}
    out = None
    for i in range(30):                        # five hours "waiting", compressor never seen running
        out, info = hpdrive.drive(25.0, 3.0, False, supply=25.0, est=None, delivered_kw=None, st=st,
                                  now=T0 + 600 * i)
    assert info["heat_unknown"] and st["deficit_kwh"] == 0.0
    assert out <= 25.0 + hpdrive.NO_SENSOR_BASE_K + 1e-9


def test_owner_defaults_are_empty():
    opts = yaml.safe_load(open("floortwin/config.yaml"))["options"]
    assert opts["storage_mode"] == "off"
    for k in ("indoor_temp_entity", "outdoor_temp_entity", "heating_control_entity", "outlet_temp_entity",
              "inlet_temp_entity", "thermal_power_entity", "target_indoor_temp_entity"):
        assert opts[k] == "" and config.DEFAULTS[k] == "", k
    assert opts["target_outlet_temp_entity"] == "sensor.ml_vorlauftemperatur"


def test_yaml_boolean_off_and_empty_data_dir():
    config.apply({"storage_mode": False, "cooling_mode": False, "data_dir": ""})
    assert config.STORAGE_MODE == "off" and config.COOLING_MODE == "off"
    assert config.DATA_DIR == config.DEFAULTS["data_dir"]
    config.apply({"storage_mode": "shadow"})
    assert config.STORAGE_MODE == "shadow"


def _actual(ha, mode="shadow"):
    config.set_option("mode", mode)
    return cycle.FloorTwin(ha).run_cycle(T0)["A"]


def test_shadow_compares_with_the_running_heating(tmp_path):
    # 0.57.0: shadow does not depend on the legacy add-on
    _fresh(tmp_path, "shadow")
    vals = dict(MINIMAL, **{"sensor.return": 24.0, "sensor.ml_vorlauftemperatur": 31.0})
    config.set_option("inlet_temp_entity", "sensor.return")
    a = _actual(FakeHA(vals))                    # stale legacy outlet, legacy not running
    assert a == {"outlet": 27.0, "source": "measured_supply"}
    config.set_option("hp_supply_setpoint_entity", "sensor.hp_calc_supply")
    a = _actual(FakeHA(dict(vals, **{"sensor.hp_calc_supply": 28.5})))
    assert a == {"outlet": 28.5, "source": "hp_setpoint"}
    config.set_option("hp_supply_setpoint_entity", "")
    a = _actual(FakeHA(dict(vals, **{"sensor.ml_heating_state": 0})))   # legacy really runs
    assert a == {"outlet": 31.0, "source": "legacy"}


def test_shadow_without_heating_has_no_actual_outlet(tmp_path):
    _fresh(tmp_path, "shadow")
    config.set_option("inlet_temp_entity", "sensor.return")
    a = _actual(FakeHA(dict(MINIMAL, **{"sensor.return": 26.8})))   # loop not heating
    assert a == {"outlet": None, "source": None}
