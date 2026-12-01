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
    r = pricing.compute([1000.0] * 4, demand_kw=2.0, grid=None)          # 50 % coverage: start
    assert r["offset"] == pytest.approx(0.0)
    r = pricing.compute([1500.0] * 4, demand_kw=2.0, grid=None)          # 75 %: half
    assert r["offset"] == pytest.approx(0.25) and r["pv_blend"] == pytest.approx(0.5)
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
    _set(electricity_price_enabled=True, price_cheap_offset_k=0.3, pv_offset_k=0.0, price_lookahead_hours=0,
         storage_mode="shadow")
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
    _set(electricity_price_enabled=True, pv_offset_k=0.5, storage_mode="shadow")
    off, info = pricing.target_offset(FakeHA(BASE), {}, "heating", power_w=1000, thermal_kw=3,
                                      pv_now_w=5000, now=NOW)
    assert info["price_status"] == "no_prices" and off > 0


def test_cycle_publishes_expected_power_and_offset_sensors():
    _set(pv_offset_k=0.5)
    ha = FakeHA(dict(BASE, **{"sensor.pv": 4000.0}))
    row = cycle.FloorTwin(ha).run_cycle(NOW.timestamp())
    assert row["target_offset"] == 0.0                                       # offsets are only the storage band
    value, attrs = ha.written["sensor.ml_heating_hp_expected_power"]          # legacy name, active mode
    assert attrs["unique_id"] == "ml_heating_hp_expected_power" and attrs["unit_of_measurement"] == "kW"
    assert {"source", "heat_pump_power_kw", "household_power_offset_kw", "sample_count",
            "window_hours", "fallback_kw"} <= set(attrs)
    assert "sensor.floortwin_hp_expected_power" in ha.written
    value, attrs = ha.written["sensor.floortwin_target_offset"]
    assert value == 0.0 and attrs["source"] == "not_applied" and attrs["applied"] is False
    _set(mode="shadow")
    ha = FakeHA(dict(BASE, **{"sensor.pv": 4000.0}))
    cycle.FloorTwin(ha).run_cycle(NOW.timestamp())
    assert "sensor.ml_heating_hp_expected_power" not in ha.written          # legacy keeps writing it
    assert "sensor.floortwin_hp_expected_power" in ha.written


@pytest.mark.parametrize("now_price,price_offset", [(0.20, 0.1), (0.30, 0.0), (0.40, -0.1)])
def test_pv_blends_with_the_price_state(now_price, price_offset):
    # owner's settings: cheap +0.1, expensive 0.1 (below the target), PV +0.5, blend from 50 %
    _set(price_cheap_offset_k=0.1, price_expensive_offset_k=0.1, pv_offset_k=0.5, pv_offset_start_share=0.5,
         price_lookahead_hours=0, pv_lookahead_hours=0)
    grid = [now_price] + [0.20, 0.40] * 11 + [0.30]          # mean 0.30, min 0.20, max 0.40
    demand = 2.0

    def at(share):
        pv = [share * demand * 1000.0] + [0.0] * 23        # PV only now: the window's effective price stays put
        return pricing.compute(pv, demand, grid)

    for share, weight in ((0.0, 0.0), (0.5, 0.0), (0.75, 0.5), (1.0, 1.0)):
        r = at(share)
        expected_price = r["price_offset"]
        assert r["offset"] == pytest.approx((1 - weight) * expected_price + weight * 0.5, abs=1e-9)
    assert at(0.0)["offset"] == pytest.approx(price_offset, abs=0.01)
    assert at(1.0)["offset"] == pytest.approx(0.5)


@pytest.mark.parametrize("grid", [[0.20] + [0.20, 0.40] * 11 + [0.30], [0.30] + [0.20, 0.40] * 11 + [0.30],
                                  [0.40] + [0.20, 0.40] * 11 + [0.30],
                                  [0.45] + [0.35] * 23])          # now is the most expensive hour
def test_no_jump_when_pv_moves_around_the_threshold(grid):
    _set(price_cheap_offset_k=0.1, price_expensive_offset_k=0.1, pv_offset_k=0.5, pv_offset_start_share=0.5,
         price_lookahead_hours=0, pv_lookahead_hours=0)
    prev = None
    for w in range(0, 4001, 10):
        off = pricing.compute([float(w)] + [0.0] * 23, 2.8, grid)["offset"]
        if prev is not None:
            assert abs(off - prev) < 0.01, (w, prev, off)    # 10 W never moves the target by 0.01 K
        prev = off


def test_no_price_fetch_without_storage():
    _set(electricity_price_enabled=True, storage_mode="off")
    ha = FakeHA(BASE)
    calls = []
    ha.call_tibber_get_prices = lambda s, e: calls.append(1) or []
    _, info = pricing.target_offset(ha, {}, "heating", power_w=1000, thermal_kw=3, pv_now_w=0, now=NOW)
    assert not calls and not info.get("prices")
