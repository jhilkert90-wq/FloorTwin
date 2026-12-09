"""Expected power and price information; the offsets are only the storage band (0.13.0)."""

from datetime import datetime, timedelta, timezone

import pytest

from floortwin import config, cycle, pricing

from .fake_ha import BASE, FakeHA

NOW = datetime(2026, 12, 1, 9, 0, tzinfo=timezone.utc)


def _set(**kw):
    for k, v in kw.items():
        config.set_option(k, v)


def _tibber(ha, cheap_hour_price=0.10):
    start = NOW.astimezone().replace(hour=0, minute=0)
    ha.call_tibber_get_prices = lambda s, e: [{"start_time": (start + timedelta(hours=h)).isoformat(),
                                               "price": cheap_hour_price if h == NOW.astimezone().hour else 0.30}
                                              for h in range(48)]


def test_price_summary_levels_and_effective_price():
    _set(feed_in_tariff_eur_kwh=0.08)
    s = pricing.price_summary([0.20] + [0.30] * 23, pv_share_now=0.0)
    assert s["price_level"] == "cheap" and s["p_eff_now"] == pytest.approx(0.20)
    s = pricing.price_summary([0.40] + [0.30] * 23, pv_share_now=0.5)
    assert s["price_level"] == "expensive" and s["p_eff_now"] == pytest.approx(0.5 * 0.40 + 0.5 * 0.08)
    assert pricing.price_summary([0.30] * 24, 0.0)["price_level"] == "normal"


def test_prices_with_storage_shadow():
    _set(electricity_price_enabled=True, storage_mode="shadow")
    ha = FakeHA(BASE)
    _tibber(ha)
    info = pricing.current_info(ha, "heating", power_w=1500, thermal_kw=4, pv_now_w=0, now=NOW)
    assert info["prices"] and info["p_grid_now"] == pytest.approx(0.10) and info["price_level"] == "cheap"
    assert info["power"]["total_kw"] > 0 and "offset" not in info


@pytest.mark.parametrize("storage_mode,enabled", [("off", True), ("shadow", False), ("active", False)])
def test_no_price_fetch_without_storage_or_switch(storage_mode, enabled):
    _set(electricity_price_enabled=enabled, storage_mode=storage_mode)
    ha = FakeHA(BASE)
    calls = []
    ha.call_tibber_get_prices = lambda s, e: calls.append(1) or []
    info = pricing.current_info(ha, "heating", power_w=1000, thermal_kw=3, pv_now_w=0, now=NOW)
    assert not calls and not info["prices"] and info["power"]["total_kw"] > 0


def test_no_prices_reported():
    _set(electricity_price_enabled=True, storage_mode="shadow")
    info = pricing.current_info(FakeHA(BASE), "heating", power_w=1000, thermal_kw=3, pv_now_w=5000, now=NOW)
    assert info["price_status"] == "no_prices" and not info["prices"]


def test_removed_options_are_gone():
    for key in ("pv_offset_start_share", "price_lookahead_hours", "pv_lookahead_hours", "price_min_spread_eur_kwh"):
        assert key not in config.DEFAULTS
    config.apply({"price_lookahead_hours": 3, "pv_lookahead_hours": 3})    # old saved options do not break


def test_cycle_publishes_expected_power_and_offset_sensors():
    _set(pv_offset_k=0.5)
    ha = FakeHA(dict(BASE, **{"sensor.pv": 4000.0}))
    row = cycle.FloorTwin(ha).run_cycle(NOW.timestamp())
    assert row["target_offset"] == 0.0 and row["target_eff"] == pytest.approx(22.3)
    value, attrs = ha.written["sensor.ml_heating_hp_expected_power"]          # legacy name, active mode
    assert attrs["unique_id"] == "ml_heating_hp_expected_power" and attrs["unit_of_measurement"] == "kW"
    assert {"source", "heat_pump_power_kw", "household_power_offset_kw", "sample_count",
            "window_hours", "fallback_kw"} <= set(attrs)
    assert "sensor.floortwin_hp_expected_power" in ha.written
    value, attrs = ha.written["sensor.ml_heating_cost_offset"]              # legacy contract, active mode
    assert value == 0.0 and attrs["source"] == "not_applied" and attrs["applied"] is False
    assert attrs["band_pv_high_k"] == 0.5
    _set(mode="shadow")
    ha = FakeHA(dict(BASE, **{"sensor.pv": 4000.0}))
    cycle.FloorTwin(ha).run_cycle(NOW.timestamp())
    assert "sensor.ml_heating_hp_expected_power" not in ha.written          # legacy keeps writing it
    assert "sensor.floortwin_hp_expected_power" in ha.written


def test_cycle_publishes_price_sensors_with_storage():
    _set(electricity_price_enabled=True, storage_mode="shadow")
    ha = FakeHA(BASE)
    _tibber(ha)
    row = cycle.FloorTwin(ha).run_cycle(NOW.timestamp())
    assert row["target_offset"] == 0.0
    value, attrs = ha.written["sensor.ml_heating_price_level"]
    assert value == pytest.approx(0.10) and attrs["price_level"] == "cheap" and attrs["target_offset"] == 0.0
    assert "sensor.ml_heating_price_effective" in ha.written
