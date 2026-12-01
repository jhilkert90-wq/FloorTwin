"""Heat pump load forecast for EOS Connect (sensor format, physics, learning)."""

import json
from datetime import datetime, timedelta, timezone

import numpy as np
import pytest

from floortwin import config, cycle, loadforecast as lf
from floortwin import model as tn

from .fake_ha import BASE, FakeHA

P = tn.TwoNodeParams()
NOW = datetime(2026, 12, 1, 10, 20, tzinfo=timezone.utc)


def _build(state=None, ta=0.0, mode="heating", target=22.3, room=22.3):
    state = state if state is not None else {}
    n = 48 * 6
    ss = tn.steady_state(P, target, ta, P.q0)
    return lf.build(state, NOW, p=P, room=room, screed=ss["slab"], ta=np.full(n, ta),
                    gain=np.full(n, P.q0), target=target, integral_kh=0.0, climate_mode=mode,
                    outdoor_hourly=[ta] * 49)


def test_forecast_format_matches_legacy_sensor():
    value, attrs = _build()
    fc = attrs["forecast"]
    assert len(fc) == config.HEAT_FORECAST_HORIZON_HOURS == 48
    assert set(fc[0]) == {"start", "value"} and value == fc[0]["value"]
    starts = [datetime.fromisoformat(r["start"]) for r in fc]
    assert starts[0] == datetime(2026, 12, 1, 11, 0, tzinfo=lf.BERLIN)   # current hour, local time
    assert all(b - a == timedelta(hours=1) for a, b in zip(starts, starts[1:]))
    assert all(isinstance(r["value"], float) and r["value"] >= 0 for r in fc)
    assert attrs["includes"] == ["heating", "dhw", "standby"]


def test_heat_matches_steady_state_and_rises_with_cold():
    _, mild = _build(ta=5.0)
    _, cold = _build(ta=-10.0)
    need = P.u * (22.3 - 5.0) - P.q0                      # kW steady heat demand
    assert np.mean(mild["forecast_heat_th_kwh"][2:]) == pytest.approx(need, rel=0.1)
    assert sum(cold["forecast_heat_el_kwh"]) > sum(mild["forecast_heat_el_kwh"]) * 1.5
    # first slot only holds the rest of the current hour (40 of 60 minutes)
    assert mild["forecast_heat_th_kwh"][0] == pytest.approx(need * 40 / 60, rel=0.15)


def test_warm_room_needs_less_heat_first():
    _, warm = _build(room=23.0)
    _, normal = _build(room=22.3)
    assert sum(warm["forecast_heat_th_kwh"][:6]) < sum(normal["forecast_heat_th_kwh"][:6])


def test_cooling_and_off_have_no_heat_but_standby():
    _, attrs = _build(mode="cooling")
    assert sum(attrs["forecast_heat_th_kwh"]) == 0.0
    assert attrs["forecast_standby_el_kwh"][1] == pytest.approx(config.STANDBY_DEFAULT_KW)


def test_cop_is_learned_energy_weighted():
    state = {}
    t = NOW
    for outdoor, cop in ((-5.0, 2.8), (0.0, 3.3), (5.0, 3.8), (10.0, 4.3)):
        for _ in range(6):
            lf.add_cop_observation(state, outdoor_c=outdoor, heat_kwh=cop * 1.0, electric_kwh=1.0,
                                   elapsed_hours=1.0, timestamp=t)
    curve = lf.cop_curve(state, t)
    assert curve["calibrated"] and curve["slope"] == pytest.approx(0.1, abs=0.01)
    assert lf.cop_at(curve, 0.0) == pytest.approx(3.3, abs=0.05)
    assert not lf.cop_curve({}, t)["calibrated"]                  # start curve without data
    assert lf.cop_at(lf.cop_curve({}, t), 0.0) == config.COP_START_INTERCEPT


def test_energies_split_heating_dhw_and_standby():
    t0 = 1_796_000_000.0
    ev = {"power_w": [(t0, 3000.0), (t0 + 1200, 0.0)],
          "el_w": [(t0, 900.0), (t0 + 1200, 2500.0), (t0 + 1800, 40.0)],
          "dhw": [(t0, 0.0), (t0 + 1200, 1.0), (t0 + 1800, 0.0)]}
    e = lf.energies_from_events(ev, t0, t0 + 3600)
    assert e["heat_kwh"] == pytest.approx(1.0)                 # 20 min at 3 kW
    assert e["el_heat_kwh"] == pytest.approx(0.3)              # 20 min at 0.9 kW
    assert e["el_dhw_kwh"] == pytest.approx(2.5 / 6)           # 10 min DHW at 2.5 kW
    assert e["el_idle_kwh"] == pytest.approx(0.04 * 0.5)       # 30 min standby
    assert e["heat_hours"] == pytest.approx(1 / 3) and e["heat_mean_kw"] == pytest.approx(1.0)
    assert lf.energies_from_events({"power_w": []}, t0, t0 + 600) is None


def test_learning_profiles_and_current_hour():
    state = {}
    t0 = datetime(2026, 12, 1, 6, 0, tzinfo=timezone.utc).timestamp()
    for k in range(6 * 24 * 8):                                # 8 days of 10-min intervals
        a, b = t0 + k * 600, t0 + (k + 1) * 600
        hour = datetime.fromtimestamp(a, tz=timezone.utc).astimezone(lf.BERLIN).hour
        dhw = 2.4 / 6 if hour == 18 else 0.0                   # 2.4 kWh DHW every evening at 18 h
        e = {"heat_kwh": 0.5, "el_heat_kwh": 0.15, "heat_hours": 1 / 6, "el_dhw_kwh": dhw,
             "el_idle_kwh": 0.06 / 6, "el_kwh": 0.15 + dhw + 0.01, "hours": 1 / 6, "el_known_hours": 1 / 6}
        lf.learn(state, a, b, e, 0.0, "heating")
    starts = lf.hour_starts(datetime.fromtimestamp(t0 + 8 * 86400 + 3600, tz=timezone.utc), 48)
    dhw, standby, prof = lf.dhw_standby_profiles(state, starts)
    assert prof["dhw_learned_days"] >= 6 and prof["dhw_daily_kwh"] == pytest.approx(2.4, rel=0.01)
    assert standby[0] == pytest.approx(0.06, rel=0.01)
    assert max(dhw) == pytest.approx(2.4, rel=0.01) and starts[int(np.argmax(dhw))].hour == 18
    assert lf.cop_curve(state)["calibrated"] is False           # one temperature bin only
    assert len(state["hours"]) <= lf.ACCURACY_KEEP + 2


def test_measured_part_of_current_hour_is_included():
    state = {"hours": {lf._hour_key(NOW): {"el": 0.7, "cov_h": 0.33}}}
    value, attrs = _build(state)
    assert attrs["current_hour_measured_kwh"] == 0.7
    assert value == pytest.approx(0.7 + attrs["forecast_heat_el_kwh"][0] + attrs["forecast_dhw_el_kwh"][0]
                                  + attrs["forecast_standby_el_kwh"][0], abs=1e-3)


def test_accuracy_compares_finished_hours():
    key = lf._hour_key(datetime.now(timezone.utc) - timedelta(hours=3))
    state = {"predictions": {key: 1.0}, "hours": {key: {"el": 1.3, "cov_h": 1.0}}}
    acc = lf.accuracy(state)
    assert acc == {"hours": 1, "mae_kwh": 0.3, "bias_kwh": 0.3}


def test_legacy_import(tmp_path):
    config.set_option("legacy_import", True)
    legacy = {"cop_bins": {"0": {"heat_kwh": 30.0, "electric_kwh": 10.0, "temp_energy_kwh": 0.0, "hours": 10.0,
                                 "updated_at": NOW.isoformat()}},
              "daily_energy": {"2026-11-30": {"dhw": [0.1] * 24, "standby": [0.05] * 24,
                                              "dhw_coverage_h": 24.0, "standby_coverage_h": 24.0}}}
    (tmp_path / lf.LEGACY_STATE_FILE).write_text(json.dumps(legacy))
    state = {}
    assert lf.import_legacy(state, str(tmp_path))
    assert state["cop_bins"]["0"]["electric_kwh"] == pytest.approx(5.0)       # half weight
    assert "2026-11-30" in state["daily_energy"]
    assert not lf.import_legacy(state, str(tmp_path))                        # only once


def test_cycle_publishes_forecast_shared_only_when_active():
    ha = FakeHA(BASE)
    cycle.FloorTwin(ha).run_cycle(NOW.timestamp())
    value, attrs = ha.written["sensor.ml_heating_wp_load_forecast"]
    assert attrs["unique_id"] == "ml_heating_wp_load_forecast" and len(attrs["forecast"]) == 48
    assert attrs["unit_of_measurement"] == "kWh" and value == attrs["forecast"][0]["value"]
    assert "sensor.floortwin_wp_load_forecast" in ha.written

    config.set_option("mode", "shadow")
    ha = FakeHA(BASE)
    cycle.FloorTwin(ha).run_cycle(NOW.timestamp())
    assert "sensor.ml_heating_wp_load_forecast" not in ha.written      # legacy keeps writing it
    assert len(ha.written["sensor.floortwin_wp_load_forecast"][1]["forecast"]) == 48


def test_forecast_can_be_disabled():
    config.set_option("heat_forecast_enabled", False)
    ha = FakeHA(BASE)
    cycle.FloorTwin(ha).run_cycle(NOW.timestamp())
    assert "sensor.floortwin_wp_load_forecast" not in ha.written
