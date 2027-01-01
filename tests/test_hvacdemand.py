"""0.138.0: heating limit, cooling start and demand for any heat pump, in every storage and climate mode."""
import shutil

import pytest

from floortwin import config, cycle, development, forecast, hvacdemand, outputs
from floortwin import model as tn

from .fake_ha import FakeHA, House
from .test_both_modes import MODES, T0, _check, _run

P = tn.TwoNodeParams()
OPT = "hvac_demand_enabled"
SENSORS = (hvacdemand.LIMIT_ENTITY, hvacdemand.COOL_ENTITY, hvacdemand.DEMAND_ENTITY)


def _day(st, now, ta, gain, hours=24):
    for h in range(hours):
        hvacdemand.remember(st, now - (hours - 1 - h) * 3600.0, ta, gain)


# ---------------------------------------------------------------------------- the limits
def test_limits_are_the_balance_temperature_of_the_house():
    config.set_option("cooling_comfort_band_k", 0.3)
    heat, cool = hvacdemand.limits(P, 22.3, 24.0, 1.0)
    assert heat == pytest.approx(22.3 - 1.0 / P.u) and cool == pytest.approx(24.3 - 1.0 / P.u)
    # steady state: no heating power is needed right at the limit
    assert tn.steady_state(P, 22.3, heat, 1.0)["power_kw"] == pytest.approx(0.0, abs=1e-6)


def test_sun_lowers_both_and_the_gap_stays():
    dull, sunny = hvacdemand.limits(P, 22.3, None, 0.5), hvacdemand.limits(P, 22.3, None, 1.5)
    assert sunny[0] < dull[0] and sunny[1] < dull[1]
    assert dull[1] - dull[0] == pytest.approx(hvacdemand.GAP_K)


@pytest.mark.parametrize("gain,want", [(-2.0, 22.3), (50.0, hvacdemand.LOWEST_C)])
def test_limits_stay_sensible(gain, want):
    heat, cool = hvacdemand.limits(P, 22.3, None, gain)
    assert heat == want and cool >= heat + hvacdemand.GAP_K


# ---------------------------------------------------------------------------- the demand
def test_demand_has_hysteresis_a_shortest_time_and_neutral_in_between():
    st, h = {}, 3600.0
    assert hvacdemand.decide(st, 0, 10.0, 14.0, 16.0) == "heat"
    assert hvacdemand.decide(st, 1 * h, 15.0, 14.0, 16.0) == "heat"            # not before 6 h
    assert hvacdemand.decide(st, 7 * h, 14.2, 14.0, 16.0) == "heat"            # inside the hysteresis
    assert hvacdemand.decide(st, 8 * h, 20.0, 14.0, 16.0) == "neutral"         # never straight to cooling
    assert hvacdemand.decide(st, 9 * h, 20.0, 14.0, 16.0) == "neutral"
    assert hvacdemand.decide(st, 14 * h, 20.0, 14.0, 16.0) == "cool"
    assert hvacdemand.decide(st, 21 * h, 15.8, 14.0, 16.0) == "cool"
    assert hvacdemand.decide(st, 22 * h, 5.0, 14.0, 16.0) == "neutral"
    assert [c["to"] for c in st["changes"]] == ["heat", "neutral", "cool", "neutral"]


def test_the_clock_set_back_starts_anew():
    st = {}
    hvacdemand.decide(st, 1e9, 10.0, 14.0, 16.0)
    assert hvacdemand.decide(st, 1e9 - 5e5, 20.0, 14.0, 16.0) == "cool"


# ---------------------------------------------------------------------------- past and forecast
def _update(st, monkeypatch, now=T0, ahead=(None, None), **kw):
    monkeypatch.setattr(hvacdemand, "next_means", lambda *a: ahead)
    m = cycle.read_measurement(FakeHA({"sensor.outdoor": kw.pop("outdoor", 10.0)}), None, now)
    args = dict(target=22.3, target_cool=None, gain_kw=0.5, unexplained_kw=0.0)
    args.update(kw)
    return hvacdemand.update(st, now, P, m, None, {}, **args)


def test_past_and_forecast_count_half_each(monkeypatch):
    st = {}
    _day(st, T0, 10.0, 0.4)
    r = _update(st, monkeypatch, ahead=(20.0, 1.0), gain_kw=0.4)
    assert r["outdoor_mean"] == pytest.approx(15.0) and r["gains_kw"] == pytest.approx(0.7, abs=1e-3)


@pytest.mark.parametrize("past,ahead,want", [(True, (None, None), 10.0), (False, (20.0, 1.0), 20.0)])
def test_one_of_them_is_enough(monkeypatch, past, ahead, want):
    st = {}
    if past:
        _day(st, T0, 10.0, 0.5)
    assert _update(st, monkeypatch, ahead=ahead)["outdoor_mean"] == pytest.approx(want, abs=0.01)


@pytest.mark.parametrize("ahead,missing", [((None, 1.0), "outdoor"), ((10.0, None), "sun")])
def test_without_data_it_says_so_and_holds_the_last_answer_for_a_while(monkeypatch, ahead, missing):
    st = {}
    assert _update(st, monkeypatch, ahead=ahead) == {"demand": None, "missing": missing}
    good = _update(st, monkeypatch, now=T0 + 600, ahead=(10.0, 0.5))
    held = _update(st, monkeypatch, now=T0 + 1200, ahead=ahead)
    assert held["held"] and held["demand"] == good["demand"]
    assert _update(st, monkeypatch, now=T0 + 8 * 3600, ahead=ahead)["demand"] is None
    assert _update({}, monkeypatch, ahead=(10.0, 0.5), target=None)["missing"] == "target"


def test_unexplained_heat_is_smoothed_over_days_and_airing_is_left_out(monkeypatch):
    st = {}
    hvacdemand.smooth(st, 0.0, 0.2, start=0.2)
    for h in range(1, 97):
        hvacdemand.smooth(st, h * 3600.0, 1.2)
    assert st["unexplained_kw"] == pytest.approx(1.2 - 1.0 / 2.718, abs=0.01)
    before = st["unexplained_kw"]
    hvacdemand.smooth(st, 98 * 3600.0, None)
    assert st["unexplained_kw"] == before


def test_a_hole_of_days_forgets_the_old_demand(monkeypatch):
    st = {}
    _update(st, monkeypatch, ahead=(5.0, 0.0))
    _day(st, T0, 5.0, 0.0)
    r = _update(st, monkeypatch, now=T0 + 5 * 86400, ahead=(25.0, 1.0), outdoor=25.0)
    assert r["demand"] == "cool" and r["outdoor_last_24h"] is None


# ---------------------------------------------------------------------------- in the control loop, every mode
@pytest.fixture
def known(monkeypatch):
    """The simulated house has no forecast services: what the loop then assumes counts as the forecast."""
    monkeypatch.setattr(forecast, "weather_known", lambda *a, **k: True)
    monkeypatch.setattr(forecast, "pv_known", lambda *a, **k: True)


@pytest.mark.parametrize("mode", MODES)
def test_three_sensors_in_every_storage_mode(mode, caplog, known):
    ha, rows = _run(mode, {OPT})
    _check(mode, ha, rows, caplog)
    r = rows[-1]["hvac_demand"]
    assert r["demand"] == "heat" and ha.written[hvacdemand.DEMAND_ENTITY][0] == "heat"
    assert ha.written[hvacdemand.LIMIT_ENTITY][0] == r["heating_limit"] < ha.written[hvacdemand.COOL_ENTITY][0]
    assert ha.written[hvacdemand.DEMAND_ENTITY][1]["since"].startswith("2026-12-03")
    shown = development.hvac_results()
    assert "heat" in shown["text"] and len(shown["rows"]) == 4 and shown["more"][0]["rows"]


@pytest.mark.parametrize("mode", MODES)
def test_switched_off_nothing_is_published_and_the_control_is_the_same(mode, caplog, known):
    ha_off, off = _run(mode, set())
    shutil.rmtree(config.DATA_DIR)                                 # the second house starts from nothing as well
    ha_on, on = _run(mode, {OPT})
    assert not [s for s in SENSORS if s in ha_off.written]
    assert [r["C"] for r in on] == [r["C"] for r in off]
    assert development.hvac_results()["rows"]                      # the page shows it also while off


def _summer(climate, **states):
    config.set_option("cooling_mode", "shadow")
    config.set_option(OPT, True)
    ha = FakeHA()
    house = House(ha, room=23.5, outdoor=26.0)
    ha.values.update({"climate.hp": climate, "sensor.outdoor": 26.0}, **states)
    ha.forecast = [25.0] * 50
    return ha, house


@pytest.mark.parametrize("mode", MODES)
@pytest.mark.parametrize("climate", ["cool", "off", "heat"])
def test_summer_in_every_climate_mode(mode, climate, caplog, known):
    config.set_option("storage_mode", mode)
    ha, _ = _summer(climate)
    ft = cycle.FloorTwin(ha)
    for i in range(3):
        ft.run_cycle(T0 + 600 * i)
    assert ha.written[hvacdemand.DEMAND_ENTITY][0] == "cool"
    assert [r for r in caplog.records if r.exc_info] == []


def test_switching_off_says_unknown_once(known):
    ha, _ = _summer("heat")
    ft = cycle.FloorTwin(ha)
    ft.run_cycle(T0)
    config.set_option(OPT, False)
    ft.run_cycle(T0 + 600)
    assert all(ha.written[s][0] is None for s in SENSORS)
    for s in SENSORS:
        del ha.written[s]
    ft.run_cycle(T0 + 1200)
    assert not [s for s in SENSORS if s in ha.written]


# ---------------------------------------------------------------------------- the heat pump's own settings
LIMIT = "number.stop_heating"


def _write(st, ha, value, now, sending=True, allowed=True):
    return hvacdemand.write(ha, st, ha.get_all_states(), {"heating_limit": value}, now, sending, allowed).get("heating_limit_control_entity", {})


@pytest.fixture
def pump():
    config.set_option(OPT, True)
    config.set_option("heating_limit_control_entity", LIMIT)
    ha = FakeHA({LIMIT: 15.0})
    ha.attrs[LIMIT] = {"min": 5, "max": 25, "step": 0.5, "unit_of_measurement": "°C"}
    ha.numbers = []
    return ha


def test_writes_in_half_degrees_at_most_once_an_hour(pump):
    st = {}
    assert _write(st, pump, 14.1, 0)["written"] == 14
    assert _write(st, pump, 14.28, 7200)["skipped"] == "unchanged"                 # no flicker between two steps
    assert _write(st, pump, 13.0, 1800)["skipped"] == "waiting"
    assert _write(st, pump, 13.0, 9000)["written"] == 13
    assert _write(st, pump, 2.0, 20000)["written"] == 5                            # the entity's own limit
    assert pump.numbers == [(LIMIT, 14), (LIMIT, 13), (LIMIT, 5)]


@pytest.mark.parametrize("end", ["off", "shadow", "other"])
def test_the_value_from_before_comes_back_once(pump, end):
    st = {}
    _write(st, pump, 13.0, 0)
    if end == "off":
        config.set_option(OPT, False)
    if end == "other":
        config.set_option("heating_limit_control_entity", "")
    _write(st, pump, 13.0, 600, sending=end != "shadow")
    assert pump.values[LIMIT] == 15.0
    pump.values[LIMIT] = 18.0                                                     # by hand: it stays
    _write(st, pump, 13.0, 1200, sending=end != "shadow")
    assert pump.values[LIMIT] == 18.0


def test_a_value_set_by_hand_stays_when_switched_off(pump):
    st = {}
    _write(st, pump, 13.0, 0)
    pump.values[LIMIT] = 17.0
    config.set_option(OPT, False)
    _write(st, pump, 13.0, 600)
    assert pump.values[LIMIT] == 17.0 and not st["written"]


def test_never_in_shadow_or_while_the_legacy_addon_is_active(pump):
    assert "skipped" in _write({}, pump, 13.0, 0, sending=False)
    st = {}
    _write(st, pump, 13.0, 0)
    pump.numbers = []
    _write(st, pump, 11.0, 9000, sending=False, allowed=False)
    assert pump.numbers == []
    pump.values[LIMIT] = "unavailable"
    assert _write({}, pump, 13.0, 0)["skipped"] == "unavailable"


def test_fahrenheit(pump):
    """The value is read in °C (units.convert) and written in the entity's own unit."""
    states = {LIMIT: {"state": "15.0", "attributes": {"unit_of_measurement": "°F", "min": 41, "max": 77, "step": 1}}}
    hvacdemand.write(pump, {}, states, {"heating_limit": 10.0}, 0, True)
    assert pump.numbers == [(LIMIT, 50)]


@pytest.mark.parametrize("mode", MODES)
def test_control_loop_writes_the_limit_when_active(mode, pump, caplog, known):
    config.set_option("storage_mode", mode)
    House(pump)
    ft = cycle.FloorTwin(pump)
    for i in range(3):
        row = ft.run_cycle(T0 + 600 * i)
    if outputs.Publisher(pump, config.MODE == "active").active:
        assert pump.numbers and pump.numbers[0][0] == LIMIT
    else:
        assert pump.numbers == [] and "skipped" in row["hvac_written"]["heating_limit_control_entity"]
    assert [r for r in caplog.records if r.exc_info] == []


@pytest.mark.parametrize("mode", MODES)
def test_a_day_without_any_forecast_counts_what_was_measured(mode):
    config.set_option("storage_mode", mode)
    config.set_option(OPT, True)
    ha = FakeHA()
    House(ha, outdoor=5.0)
    ft = cycle.FloorTwin(ha)
    assert ft.run_cycle(T0)["hvac_demand"]["demand"] is None
    for h in range(1, 21):
        row = ft.run_cycle(T0 + 3600 * h)
    assert row["hvac_demand"]["demand"] == "heat" and row["hvac_demand"]["outdoor_next_24h"] is None


def test_forecast_reach(monkeypatch):
    from datetime import datetime, timedelta, timezone
    now = datetime.now(timezone.utc)
    monkeypatch.setitem(forecast._WEATHER_CACHE, "points", [(now.timestamp() + 3600 * h, 5.0) for h in range(10)])
    assert not forecast.weather_known(now)
    monkeypatch.setitem(forecast._WEATHER_CACHE, "points", [(now.timestamp() + 3600 * h, 5.0) for h in range(40)])
    assert forecast.weather_known(now)
    monkeypatch.setattr(forecast, "_pv_series", lambda *a, **k: {now + timedelta(hours=3): 100.0})
    assert not forecast.pv_known({}, now)
