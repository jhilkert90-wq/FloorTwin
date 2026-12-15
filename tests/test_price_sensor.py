"""0.81.0: prices from any HA price sensor (Nordpool, EPEX Spot, Octopus, generic lists)."""

from datetime import datetime, timedelta, timezone

import pytest

from floortwin import config, price
from floortwin.price import PriceOptimizer, parse_price_sensor

DAY = datetime(2026, 12, 4, 0, 0, tzinfo=timezone.utc)


def _iso(h, m=0):
    return (DAY + timedelta(hours=h, minutes=m)).isoformat()


def test_nordpool_raw_today_tomorrow_in_ct():
    st = {"state": "25.1", "attributes": {
        "unit_of_measurement": "ct/kWh",
        "raw_today": [{"start": _iso(0), "end": _iso(1), "value": 25.0}],
        "raw_tomorrow": [{"start": _iso(24), "end": _iso(25), "value": 30.0}]}}
    out = parse_price_sensor(st)
    assert [e["price"] for e in out] == pytest.approx([0.25, 0.30])
    assert datetime.fromisoformat(out[0]["start_time"]) == DAY


def test_epex_spot_data_and_mwh_unit():
    st = {"attributes": {"unit_of_measurement": "EUR/MWh",
                         "data": [{"start_time": _iso(1), "end_time": _iso(2), "price_per_kwh": 120.0}]}}
    assert parse_price_sensor(st)[0]["price"] == pytest.approx(0.12)


def test_octopus_rates_and_generic_prices():
    oct_ = {"attributes": {"unit_of_measurement": "GBP/kWh",
                           "rates": [{"start": _iso(0), "end": _iso(0, 30), "value_inc_vat": 0.21}]}}
    assert parse_price_sensor(oct_)[0]["price"] == pytest.approx(0.21)
    gen = {"attributes": {"prices": [{"from": _iso(2), "total": 0.3}, {"bad": 1}, "x"]}}
    assert [e["price"] for e in parse_price_sensor(gen)] == [0.3]


def test_naive_times_get_the_home_zone_and_empty_states():
    st = {"attributes": {"forecast": [{"start_time": "2026-12-04T05:00:00", "price": 0.2}]}}
    assert datetime.fromisoformat(parse_price_sensor(st)[0]["start_time"]).tzinfo is not None
    assert parse_price_sensor(None) == []
    assert parse_price_sensor({"attributes": {}}) == []


def test_quarter_prices_from_a_sensor_merge_to_hours():
    st = {"attributes": {"data": [{"start_time": _iso(0, 15 * k), "price_per_kwh": p}
                                  for k, p in enumerate([0.2, 0.24, 0.28, 0.32])]}}
    opt = PriceOptimizer()
    opt._parse_price_entries(parse_price_sensor(st), DAY)
    assert [round(p, 3) for _, p in opt.hourly_entries()] == [0.26]


class _HA:
    def __init__(self, state):
        self.state, self.tibber = state, 0

    def get_entity(self, entity_id):
        return self.state

    def call_tibber_get_prices(self, start, end):
        self.tibber += 1
        return []


def test_refresh_uses_the_sensor_only_when_set(monkeypatch):
    now = datetime.now(timezone.utc).replace(minute=0, second=0, microsecond=0)
    st = {"attributes": {"prices": [{"start": (now + timedelta(hours=h)).isoformat(), "price": 0.3}
                                    for h in range(3)]}}
    monkeypatch.setattr(config, "PRICE_ENTITY", "sensor.nordpool", raising=False)
    ha = _HA(st)
    opt = PriceOptimizer()
    opt.refresh_prices_if_needed(ha)
    assert ha.tibber == 0 and opt.hourly_entries()
    assert price.price_source() == "sensor.nordpool"
    monkeypatch.setattr(config, "PRICE_ENTITY", "", raising=False)
    ha2 = _HA(st)
    PriceOptimizer().refresh_prices_if_needed(ha2)
    assert ha2.tibber == 1 and price.price_source() == "tibber"
