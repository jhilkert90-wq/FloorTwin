"""Target offsets: cheap / expensive power and PV surplus."""

from datetime import datetime, timedelta, timezone

import pytest

from floortwin import config, cycle, pricing

from .fake_ha import BASE, FakeHA

NOW = datetime(2026, 12, 1, 9, 0, tzinfo=timezone.utc)


def _set(**kw):
    for k, v in kw.items():
        config.set_option(k, v)


def test_pv_offset_without_prices():
    _set(pv_offset_k=0.5, electricity_price_enabled=False)
    r = pricing.compute([2000.0] * 4, demand_kw=2.0, grid=None)          # PV covers 100 %
    assert r["offset"] == pytest.approx(0.5) and r["source"] == "pv" and r["price_level"] == "cheap"
    r = pricing.compute([600.0] * 4, demand_kw=2.0, grid=None)           # 30 % coverage: start
    assert r["pv_offset"] == pytest.approx(0.0)
    r = pricing.compute([1300.0] * 4, demand_kw=2.0, grid=None)          # 65 %: half
    assert r["pv_offset"] == pytest.approx(0.25)
    _set(pv_offset_k=0.0)
    assert pricing.compute([5000.0] * 4, demand_kw=2.0, grid=None)["offset"] == 0.0


def test_cheap_and_expensive_offsets_are_separate():
    _set(price_cheap_offset_k=0.3, price_expensive_offset_k=0.4, pv_offset_k=0.0, price_lookahead_hours=0)
    cheap_now = [0.20] + [0.30] * 23                     # now is the cheapest hour
    r = pricing.compute([0.0] * 24, 2.0, cheap_now)
    assert r["cheap_offset"] == pytest.approx(0.3 * (0.2958 - 0.20) / (0.2958 - 0.20), rel=1e-3)
    assert r["offset"] == pytest.approx(r["cheap_offset"]) and r["source"] == "cheap"
    expensive_now = [0.40] + [0.30] * 23                 # now is the most expensive hour
    r = pricing.compute([0.0] * 24, 2.0, expensive_now)
    assert r["offset"] == pytest.approx(-0.4) and r["source"] == "expensive"
    flat = [0.30] * 24                                   # no spread: no price offset
    assert pricing.compute([0.0] * 24, 2.0, flat)["offset"] == 0.0


def test_own_pv_is_not_expensive_and_pv_wins_over_price():
    _set(price_cheap_offset_k=0.3, price_expensive_offset_k=0.4, pv_offset_k=0.5, price_lookahead_hours=0)
    expensive_now = [0.40] + [0.30] * 23
    r = pricing.compute([3000.0] * 24, 2.0, expensive_now)   # PV covers everything
    assert r["expensive_offset"] == 0.0                      # effective price = feed-in tariff
    assert r["offset"] == pytest.approx(0.5) and r["source"] == "pv"


def test_offsets_do_not_add_up():
    _set(price_cheap_offset_k=0.3, pv_offset_k=0.5, price_lookahead_hours=0)
    r = pricing.compute([3000.0] * 24, 2.0, [0.10] + [0.30] * 23)
    assert r["offset"] == pytest.approx(max(r["cheap_offset"], r["pv_offset"]))


def test_price_lookahead_up_and_down():
    _set(price_cheap_offset_k=0.3, price_expensive_offset_k=0.4, pv_offset_k=0.0, price_lookahead_hours=3)
    rising = [0.25, 0.35, 0.35, 0.35] + [0.25] * 20
    r = pricing.compute([0.0] * 24, 2.0, rising)
    assert r["lookahead_up_offset"] > 0 and r["offset"] > 0
    falling = [0.35, 0.20, 0.20, 0.20] + [0.30] * 20
    r = pricing.compute([0.0] * 24, 2.0, falling)
    assert r["lookahead_down_offset"] < 0 and r["offset"] < 0


def test_target_offset_with_tibber_prices_and_cooling_sign():
    _set(electricity_price_enabled=True, price_cheap_offset_k=0.3, pv_offset_k=0.0, price_lookahead_hours=0)
    ha = FakeHA(BASE)
    start = NOW.astimezone().replace(hour=0, minute=0)
    ha.call_tibber_get_prices = lambda s, e: [{"start_time": (start + timedelta(hours=h)).isoformat(),
                                               "price": 0.10 if h == NOW.astimezone().hour else 0.30}
                                              for h in range(48)]
    off, info = pricing.target_offset(ha, {}, "heating", power_w=1500, thermal_kw=4, pv_now_w=0, now=NOW)
    assert off == pytest.approx(0.3) and info["prices"] and info["power"]["total_kw"] > 0
    cool, _ = pricing.target_offset(ha, {}, "cooling", power_w=1500, thermal_kw=-2, pv_now_w=0, now=NOW)
    assert cool == pytest.approx(-0.3)


def test_no_prices_reported_and_pv_still_works():
    _set(electricity_price_enabled=True, pv_offset_k=0.5)
    off, info = pricing.target_offset(FakeHA(BASE), {}, "heating", power_w=1000, thermal_kw=3,
                                      pv_now_w=5000, now=NOW)
    assert info["price_status"] == "no_prices" and off > 0


def test_cycle_publishes_expected_power_and_offset_sensors():
    _set(pv_offset_k=0.5)
    ha = FakeHA(dict(BASE, **{"sensor.pv": 4000.0}))
    row = cycle.FloorTwin(ha).run_cycle(NOW.timestamp())
    assert row["target_offset"] > 0
    value, attrs = ha.written["sensor.ml_heating_hp_expected_power"]          # legacy name, active mode
    assert attrs["unique_id"] == "ml_heating_hp_expected_power" and attrs["unit_of_measurement"] == "kW"
    assert {"source", "heat_pump_power_kw", "household_power_offset_kw", "sample_count",
            "window_hours", "fallback_kw"} <= set(attrs)
    assert "sensor.floortwin_hp_expected_power" in ha.written
    assert ha.written["sensor.floortwin_target_offset"][1]["source"] == "pv"
    _set(mode="shadow")
    ha = FakeHA(dict(BASE, **{"sensor.pv": 4000.0}))
    cycle.FloorTwin(ha).run_cycle(NOW.timestamp())
    assert "sensor.ml_heating_hp_expected_power" not in ha.written          # legacy keeps writing it
    assert "sensor.floortwin_hp_expected_power" in ha.written
