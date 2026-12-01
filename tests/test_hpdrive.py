"""Heat pump drive via degree minutes (0.16.0) – the owner's 2026-12-01 afternoon."""

import math
from datetime import datetime, timezone

import pytest

from floortwin import config, cycle, hpdrive

from .fake_ha import BASE, FakeHA

T0 = datetime(2026, 12, 1, 12, 10, tzinfo=timezone.utc).timestamp()


def _est(gm_now, status="waiting", gm_start=-200.0, supply=24.2):
    return {"status": status, "gm_now": gm_now, "gm_start": gm_start, "gm_stop": 0.0, "supply": supply,
            "minutes_to_start": None}


def test_owner_case_start_within_the_allowed_delay():
    # 12:10: GM +100 (capped after the fireplace), water 24.2 °C, C wants 1.8 kW with outlet 25.3 °C
    assert hpdrive.minutes_to_start(_est(100.0), 24.2, 25.3) == pytest.approx(300 / 1.1)   # ≈ 4.5 h as seen
    st = {}
    out, info = hpdrive.drive(25.3, 1.8, False, supply=24.2, est=_est(100.0), delivered_kw=0.0, st=st, now=T0)
    assert info["phase"] == "waiting_for_start" and info["allowed_delay_min"] == pytest.approx(45.0)
    assert out == pytest.approx(24.2 + 300 / 45.0, abs=0.01) and info["minutes_to_start"] == pytest.approx(45.0, abs=0.5)
    # 30 minutes later, GM at −100: 15 minutes left → steeper push
    out, info = hpdrive.drive(25.3, 1.8, False, supply=24.2, est=_est(-100.0), delivered_kw=0.0, st=st,
                              now=T0 + 1800)
    assert info["waited_min"] == pytest.approx(30.0) and out == pytest.approx(24.2 + 100 / 15.0, abs=0.01)


def test_small_demand_waits_longer():
    out, info = hpdrive.drive(24.9, 0.75, False, supply=24.2, est=_est(100.0), delivered_kw=0.0, st={}, now=T0)
    assert info["allowed_delay_min"] == pytest.approx(90.0) and out == pytest.approx(24.2 + 300 / 90.0, abs=0.01)


def test_off_soft_when_stopped_deep_when_running():
    out, info = hpdrive.drive(21.5, 0.0, True, supply=25.0, est=_est(50.0), delivered_kw=0.0, st={}, now=T0)
    assert info["phase"] == "off" and out == pytest.approx(25.0 - config.HP_OFF_BELOW_SUPPLY_K)
    out, info = hpdrive.drive(21.5, 0.0, True, supply=29.0, est=_est(-250.0, "running"), delivered_kw=6.0,
                              st={}, now=T0)
    assert info["phase"] == "stopping" and out == 21.5


def test_running_shortfall_raises_the_outlet_and_surplus_lowers_it():
    st = {}
    for k in range(7):                                   # 1 h, wanted 3 kW, delivered 1 kW
        out, info = hpdrive.drive(27.0, 3.0, False, supply=27.0, est=_est(-210.0, "running"), delivered_kw=1.0,
                                  st=st, now=T0 + 600 * k)
    assert info["phase"] == "running" and info["correction_k"] == pytest.approx(2.0, abs=0.01) and out == pytest.approx(29.0, abs=0.01)
    for k in range(7, 13):                               # then 1 h with 2 kW too much
        out, info = hpdrive.drive(27.0, 3.0, False, supply=29.0, est=_est(-300.0, "running"), delivered_kw=5.0,
                                  st=st, now=T0 + 600 * k)
    assert info["correction_k"] == pytest.approx(0.0, abs=0.01)


def test_without_sensor_the_push_grows_with_the_heat_not_delivered():
    st = {}
    outs = [hpdrive.drive(25.0, 2.0, False, supply=24.0, est=None, delivered_kw=0.0, st=st, now=T0 + 600 * k)[0]
            for k in range(4)]
    assert outs[0] == pytest.approx(25.0) and outs[-1] > outs[1] > 25.0
    assert not hpdrive.is_running(None, 0.1) and hpdrive.is_running(None, 2.0)


def test_cycle_uses_the_sensor_and_skips_the_step_limit_for_the_start():
    config.set_option("hp_start_estimate_entity", "sensor.wp_start")
    values = dict(BASE)
    values["sensor.wp_start"] = "273"
    ha = FakeHA(values)
    ha.attributes = getattr(ha, "attributes", {})
    states_attr = {"status": "waiting", "gm_now": 100, "gm_start": -200, "gm_stop": 0,
                   "supply_actual_c": float(BASE["sensor.supply"]), "required_supply_c": 25.3}
    orig = ha.get_all_states

    def states():
        s = orig()
        s["sensor.wp_start"] = {"state": "273", "attributes": states_attr}
        return s

    ha.get_all_states = states
    ft = cycle.FloorTwin(ha)
    ft.run_cycle(T0)
    row = ft.run_cycle(T0 + 600)
    hp = row["C"]["hp"]
    assert hp["sensor"] and hp["gm_now"] == 100 and hp["phase"] == "waiting_for_start"
    assert row["C"]["outlet"] > row["C"]["outlet_model"] + 1.0                 # pushed above the model outlet
    assert "start_push" in row["C"]["steps"] and row["C"]["outlet"] <= config.CLAMP_MAX_ABS
