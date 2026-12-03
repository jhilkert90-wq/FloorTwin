"""Hours beyond Tibber's prices: exchange forecast with a learned line, pattern, mean (0.31.0)."""

from datetime import datetime, timedelta, timezone

import pytest

from floortwin import config, cycle, pricefill

from .fake_ha import BASE, FakeHA

T0 = datetime(2026, 12, 3, 9, 0, tzinfo=timezone.utc)
ENTITY = "sensor.energy_price_forecast_eu_de_current_retail_price"


def _q(start, values):
    return [{"start": (start + timedelta(minutes=15 * i)).isoformat(),
             "end": (start + timedelta(minutes=15 * (i + 1))).isoformat(), "value": v}
            for i, v in enumerate(values)]


def _states(today=(), tomorrow=(), fc=()):
    return {ENTITY: {"state": "0.5", "attributes": {"raw_today": list(today), "raw_tomorrow": list(tomorrow),
                                                    "raw_forecast": list(fc)}}}


def test_slots_published_price_wins_and_bad_entries_are_skipped():
    a = T0
    st = _states(today=_q(a, [0.30]), fc=_q(a, [0.90, 0.50]) + [{"start": "x", "value": 1}, {"start": a.isoformat()}])
    slots = pricefill.forecast_slots(st, ENTITY)
    assert [(s[2], s[3]) for s in slots] == [(0.30, True), (0.50, False)]


def test_block_mean_weights_by_time_and_needs_half_coverage():
    slots = pricefill.forecast_slots(_states(fc=_q(T0, [0.2, 0.4, 0.6, 0.8])), ENTITY)
    assert pricefill.block_mean(slots, T0, T0 + timedelta(hours=1)) == pytest.approx(0.5)
    assert pricefill.block_mean(slots, T0 + timedelta(minutes=30), T0 + timedelta(minutes=90)) == pytest.approx(0.7)
    assert pricefill.block_mean(slots, T0 + timedelta(minutes=45), T0 + timedelta(minutes=105)) is None


def _pairs(n, factor=1.0, offset=-0.064):
    return {(T0 + timedelta(hours=h)).isoformat(): [0.5 + 0.05 * (h % 9), factor * (0.5 + 0.05 * (h % 9)) + offset]
            for h in range(n)}


def test_fit_line_offset_and_none():
    line = pricefill.fit(_pairs(11))                            # owner's 2026-12-03: Tibber = est − 6.4 ct
    assert line["method"] == "linear" and line["factor"] == pytest.approx(1.0, abs=1e-3)
    assert line["offset"] == pytest.approx(-0.064, abs=1e-3)
    assert pricefill.fit(_pairs(5))["method"] == "none"          # fewer than 6 hours
    steep = pricefill.fit(_pairs(12, factor=8.0, offset=-3.0))    # factor out of range → offset only
    assert steep["method"] in ("offset", "none") and steep["factor"] == 1.0
    flat = {k: [0.5, 0.45] for k in _pairs(8)}                    # no spread → offset only
    assert pricefill.fit(flat) == pytest.approx({"method": "offset", "factor": 1.0, "offset": -0.05,
                                                 "pairs": 8, "mae": 0.0})


def test_pairs_use_published_prices_only_and_expire():
    today = _q(T0, [0.50] * 4)
    fc = _q(T0 + timedelta(hours=1), [0.70] * 4)
    slots = pricefill.forecast_slots(_states(today=today, fc=fc), ENTITY)
    tibber = [(T0, 0.44), (T0 + timedelta(hours=1), 0.60)]
    old = {(T0 - timedelta(days=8)).isoformat(timespec="minutes"): [0.1, 0.1]}
    pairs = pricefill.update_pairs(old, slots, tibber, T0)
    assert pairs == {T0.isoformat(timespec="minutes"): [0.5, 0.44]}


def test_fill_order_tibber_forecast_pattern_mean():
    slots = pricefill.forecast_slots(_states(fc=_q(T0 + timedelta(hours=1), [0.50] * 4)), ENTITY)
    yesterday = {T0 + timedelta(hours=2, minutes=30) - timedelta(days=1): 0.42}

    def tibber_at(t):
        return yesterday.get(t)

    prices, src = pricefill.fill([0.80, None, None, None], T0, slots=slots,
                                 line={"factor": 1.0, "offset": -0.06}, tibber_at=tibber_at)
    assert prices == [0.80, pytest.approx(0.44), 0.42, None]
    assert src == ["tibber", "forecast", "pattern", "mean"]


def test_cycle_fills_hours_beyond_tibber_with_the_forecast_and_learns_the_line():
    config.set_option("storage_mode", "shadow")
    config.set_option("electricity_price_enabled", True)
    config.set_option("price_forecast_entity", ENTITY)
    t0 = datetime(2026, 12, 3, 10, 0, tzinfo=timezone.utc)
    day = t0.astimezone().replace(hour=0, minute=0, second=0, microsecond=0)
    tib = [0.40 + 0.02 * (q // 4 % 12) for q in range(96)]              # Tibber: today only
    ha = FakeHA(BASE)
    ha.call_tibber_get_prices = lambda s, e: [{"start_time": (day + timedelta(minutes=15 * q)).isoformat(),
                                               "price": tib[q]} for q in range(96)]
    est = [p + 0.064 for p in tib]                                      # integration's retail estimate
    ha.values[ENTITY] = "0.5"
    ha.attrs[ENTITY] = _states(today=_q(day.astimezone(timezone.utc), est),
                               fc=_q((day + timedelta(days=1)).astimezone(timezone.utc), [0.30] * 96))[ENTITY]["attributes"]
    ft = cycle.FloorTwin(ha)
    ft.observer.state.update(t=t0.timestamp() - 600, x=[22.3, 24.5, 0.0],
                             P=[[4e-4, 0, 0], [0, 0.05, 0], [0, 0, 1e-4]])
    row = ft.run_cycle(t0.timestamp())
    st = row["storage"]
    assert st["price_fit"]["method"] in ("linear", "offset")
    assert st["price_fit"]["offset"] == pytest.approx(-0.064, abs=0.005)
    assert "tibber" in st["price_source"] and "forecast" in st["price_source"]
    k = st["price_source"].index("forecast")
    assert st["price"][k] == pytest.approx(0.30 - 0.064, abs=0.01)     # converted to the Tibber level
    assert st["prices_known_hours"] == st["price_source"].count("tibber")
    assert len(ft.state["price_fit_pairs"]) == 24


def test_without_forecast_entity_the_pattern_fills_tomorrow():
    config.set_option("storage_mode", "shadow")
    config.set_option("electricity_price_enabled", True)
    config.set_option("price_forecast_entity", "")
    t0 = datetime(2026, 12, 3, 10, 0, tzinfo=timezone.utc)
    day = t0.astimezone().replace(hour=0, minute=0, second=0, microsecond=0)
    ha = FakeHA(BASE)
    ha.call_tibber_get_prices = lambda s, e: [{"start_time": (day + timedelta(hours=h)).isoformat(),
                                               "price": 0.40 + 0.01 * h} for h in range(24)]
    ft = cycle.FloorTwin(ha)
    ft.observer.state.update(t=t0.timestamp() - 600, x=[22.3, 24.5, 0.0],
                             P=[[4e-4, 0, 0], [0, 0.05, 0], [0, 0, 1e-4]])
    st = ft.run_cycle(t0.timestamp())["storage"]
    assert "forecast" not in st["price_source"] and "pattern" in st["price_source"]
    assert st["price_fit"]["method"] == "none"


def test_tibber_failing_before_13_is_still_asked_only_every_30_min(monkeypatch):
    from floortwin import price as pmod
    opt = pmod.PriceOptimizer()
    calls = []
    now = [datetime.now(timezone.utc).astimezone().replace(hour=9, minute=0, second=0, microsecond=0)]
    day = now[0].replace(hour=0)
    opt._parse_price_entries([{"start_time": (day + timedelta(hours=h)).isoformat(), "price": 0.3}
                              for h in range(24)], now[0])
    opt._cache_time = now[0] - timedelta(hours=2)                     # stale → refresh due

    class HA:
        def call_tibber_get_prices(self, s, e):
            calls.append(1)
            raise ConnectionError("down")

    class DT(datetime):
        @classmethod
        def now(cls, tz=None):
            return now[0].astimezone(tz) if tz else now[0]

    monkeypatch.setattr(pmod, "datetime", DT)
    for _ in range(12):                                               # 09:05 … 10:00
        now[0] += timedelta(minutes=5)
        opt.refresh_prices_if_needed(HA())
    assert len(calls) == 2


def test_dashboard_price_source_text_and_export_table():
    pytest.importorskip("streamlit")
    from floortwin import export
    from floortwin.dashboard.app import price_source_text
    txt = price_source_text(["tibber"] * 14 + ["forecast"] * 10,
                            {"method": "linear", "factor": 0.999, "offset": -0.064, "pairs": 11})
    assert "14 h Tibber" in txt and "10 h Börsenprognose" in txt and "− 6,4 ct" in txt
    assert "Vortag" in price_source_text(["tibber", "pattern"])
    row = {"ts": "2026-12-03T10:00:00+00:00",
           "storage": {"heat_kw": [1.0, 2.0], "price": [0.4, 0.3], "price_source": ["tibber", "forecast"]}}
    assert list(export.plan_table(row)["price_source"]) == ["tibber", "forecast"]
