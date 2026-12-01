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
