"""0.39.0: 15-min prices – block means, quarter prices, quarter-hour DHW starts and their cost."""

from datetime import datetime, timedelta, timezone

import pytest

from floortwin import dhw, storage
from floortwin.price import PriceOptimizer

DAY = datetime(2026, 12, 4, 0, 0, tzinfo=timezone.utc)


def _quarters(prices):
    return [{"start_time": (DAY + timedelta(minutes=15 * k)).isoformat(), "price": p} for k, p in enumerate(prices)]


def _opt(prices):
    opt = PriceOptimizer()
    opt._parse_price_entries(_quarters(prices), DAY)
    return opt


def test_hourly_list_unchanged_and_block_mean_from_quarters():
    q = [0.20, 0.24, 0.28, 0.32, 0.40, 0.40, 0.40, 0.40]      # 00:00–02:00
    opt = _opt(q)
    assert [round(p, 3) for _, p in opt.hourly_entries()] == [0.26, 0.40]   # merged as before
    # block 00:30–01:30 covers 0.28, 0.32, 0.40, 0.40 (before: the 01:00 hour mean only)
    assert opt.mean_price(DAY + timedelta(minutes=30), DAY + timedelta(minutes=90)) == pytest.approx(0.35)
    assert opt.quarter_prices(DAY + timedelta(minutes=15), 1) == pytest.approx([0.24, 0.28, 0.32, 0.40])


def test_unknown_beyond_the_data_and_partial_block():
    opt = _opt([0.30] * 8)
    end = DAY + timedelta(hours=2)
    assert opt.mean_price(end - timedelta(minutes=30), end + timedelta(minutes=30)) is None
    assert opt.block_price(end - timedelta(minutes=40), end + timedelta(minutes=20)) == pytest.approx(0.30)
    assert opt.block_price(end - timedelta(minutes=20), end + timedelta(minutes=40)) is None
    assert opt.quarter_prices(end - timedelta(minutes=15), 1)[1:] == [None, None, None]


def test_quarter_prices_fill_beyond_tibber(monkeypatch):
    opt = _opt([0.10, 0.20, 0.30, 0.40])
    monkeypatch.setattr("floortwin.price.get_price_optimizer", lambda: opt)
    q = storage.quarter_prices(DAY, 2, [0.25, 0.50])
    assert q == pytest.approx([0.10, 0.20, 0.30, 0.40, 0.50, 0.50, 0.50, 0.50])


def _cand(start, charge, el_per_h=1.0, pre=0.0, H=4):
    occ = dhw.occupancy(start, pre + charge, H)
    heat = dhw.occupancy(start + pre, charge, H)
    return {"start_h": start, "charge_h": charge, "preheat_h": pre, "duration_h": pre + charge,
            "occ": occ, "heat_occ": heat, "el_kwh": [round(h * el_per_h, 4) for h in heat]}


def test_candidate_cost_follows_the_quarters():
    prices = [0.30, 0.30, 0.30, 0.30]
    q = [0.30] * 16
    q[4] = q[5] = 0.10                                        # cheap 01:00–01:30
    c = _cand(1.0, 0.5)
    assert dhw.candidate_cost(c, prices, [0.0] * 4, 0.08) == pytest.approx(0.15)       # hourly mean
    assert dhw.candidate_cost(c, prices, [0.0] * 4, 0.08, q) == pytest.approx(0.05)    # the two cheap quarters
    late = _cand(1.5, 0.5)                                    # same hour, the dear half
    assert dhw.candidate_cost(late, prices, [0.0] * 4, 0.08, q) == pytest.approx(0.15)
    # preheat: no electricity booked while the compressor warms up (as in the hourly cost)
    cold = _cand(0.75, 0.5, pre=0.25)
    assert dhw.candidate_cost(cold, prices, [0.0] * 4, 0.08, q) == pytest.approx(0.05)
    # flat quarter prices give exactly the hourly cost
    assert dhw.candidate_cost(late, prices, [0.0] * 4, 0.08, [0.30] * 16) == pytest.approx(
        dhw.candidate_cost(late, prices, [0.0] * 4, 0.08))


def test_dhw_starts_on_quarter_hours_only_in_the_next_hours():
    from tests.test_dhw_gm import _t
    st = {}
    now = _t(9, 40)
    dem = dhw.demand(st, now, 40.0, 46.0)
    starts = [c["start_h"] for c in dhw.prepare(st, now, dem, [0.0] * 24, 24, False, 40.0)["candidates"]]
    near = [round(s * 60) for s in starts if s <= dhw.QUARTER_START_H]
    assert near[:4] == [0, 20, 35, 50]                        # 09:40, 10:00, 10:15, 10:30
    assert all(round(s * 60) % 15 == 5 for s in starts[1:] if s <= dhw.QUARTER_START_H)
    assert all(round(s * 60 + 40) % 60 == 0 for s in starts if s > dhw.QUARTER_START_H + 0.01)
