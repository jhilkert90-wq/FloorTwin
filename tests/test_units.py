"""0.79.0: input sensors in kW, °F, K, l/h or m³/h are converted to W, °C and l/min."""

import pytest

from floortwin import config, units
from floortwin.ha import HAClient


@pytest.fixture
def inputs(monkeypatch):
    monkeypatch.setattr(config, "THERMAL_POWER_ENTITY", "sensor.heat")
    monkeypatch.setattr(config, "OUTDOOR_TEMP_ENTITY", "sensor.out")
    monkeypatch.setattr(config, "FLOW_RATE_ENTITY", "sensor.flow")


def _st(state, unit):
    return {"state": state, "attributes": {"unit_of_measurement": unit} if unit else {}}


def test_live_values_are_converted(inputs):
    states = {"sensor.heat": _st("2.5", "kW"), "sensor.out": _st("41", "°F"),
              "sensor.flow": _st("1200", "l/h"), "sensor.ml_power": _st("2.5", "kW")}
    assert HAClient.get_state("sensor.heat", states) == pytest.approx(2500.0)
    assert HAClient.get_state("sensor.out", states) == pytest.approx(5.0)
    assert HAClient.get_state("sensor.flow", states) == pytest.approx(20.0)
    assert HAClient.get_state("sensor.ml_power", states) == pytest.approx(2.5)     # own sensors untouched


def test_own_units_and_missing_units_stay(inputs):
    states = {"sensor.heat": _st("2500", "W"), "sensor.out": _st("5", None),
              "sensor.flow": _st("20", "L/min")}
    assert HAClient.get_state("sensor.heat", states) == 2500.0
    assert HAClient.get_state("sensor.out", states) == 5.0
    assert HAClient.get_state("sensor.flow", states) == 20.0


def test_kelvin_and_cubic_metres():
    assert units.converter("temperature", "K")(293.15) == pytest.approx(20.0)
    assert units.converter("flow", "m³/h")(1.2) == pytest.approx(20.0)
    assert units.converter("power", "W") is None


def test_history_is_converted_with_the_current_unit(inputs):
    raw = [[{"entity_id": "sensor.heat", "state": "1.5", "last_changed": "x"},
            {"state": "unavailable", "last_changed": "y"}, {"state": "2", "last_changed": "z"}],
           [{"entity_id": "sensor.other", "state": "1.5", "last_changed": "x"}]]
    units.convert_history(raw, lambda e: "kW")
    assert float(raw[0][0]["state"]) == pytest.approx(1500.0)
    assert raw[0][1]["state"] == "unavailable"
    assert float(raw[0][2]["state"]) == pytest.approx(2000.0)
    assert raw[1][0]["state"] == "1.5"


def test_wind_loss_follows_the_simulated_room():
    """0.79.0: ``simulate(wind=…)`` takes the wind loss at the simulated room, not a measured one."""
    import numpy as np
    from floortwin import model as tn
    from floortwin.observer import Observer
    p = tn.TwoNodeParams(uw=0.005)
    ta = np.full(48, 0.0)
    calm, _ = tn.simulate(p, 21.0, 24.0, ta, 0.0, power=np.full(48, 1.0))
    windy, _ = tn.simulate(p, 21.0, 24.0, ta, 0.0, power=np.full(48, 1.0), wind=np.full(48, 8.0))
    by_hand_r, by_hand_s = 21.0, 24.0
    for _ in range(48):
        g = float(tn.wind_gain(p, 8.0, by_hand_r, 0.0))
        by_hand_r, by_hand_s = tn.step(p, by_hand_r, by_hand_s, 0.0, g, 1.0)
    assert windy[-1] < calm[-1] and windy[-1] == pytest.approx(by_hand_r)
    f0, _ = Observer._matrices(None, p, tn.STEP_H)
    f8, _ = Observer._matrices(None, p, tn.STEP_H, 8.0)
    assert f8[0, 0] == pytest.approx(f0[0, 0] - tn.STEP_H * 0.005 * 8.0 / p.cr)


def test_heat_carrier_and_spread_options(monkeypatch):
    """0.80.0: glycol holds less heat per litre; the screed spread threshold is an option."""
    from floortwin import balance
    from floortwin import model as tn
    from floortwin.observer import Measurement
    p = tn.TwoNodeParams()
    water = p.m_cp
    monkeypatch.setattr(config, "HEAT_CARRIER", "glycol_35")
    assert p.m_cp == pytest.approx(0.93 * water)
    assert balance.cp_w() == pytest.approx(0.93 * balance.CP_W)
    m = Measurement(room=21.0, outdoor=0.0, outlet=27.6, inlet=27.0, power_kw=1.0, flow_lpm=20.0,
                    pv_kw=0.0, sun=0.0, fireplace=0.0, dhw=False)
    assert not m.heating_floor
    monkeypatch.setattr(config, "FLOOR_MIN_SPREAD_K", 0.5)
    assert m.heating_floor
    monkeypatch.setattr(config, "FLOOR_MIN_SPREAD_K", 0.1)
    assert tn.floor_min_spread_k() == 0.3
