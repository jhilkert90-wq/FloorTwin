"""0.91.0: fair controller-C replay (forecast), saving split, loss-free bound, uncertainty reserve."""

import json
from datetime import datetime, timedelta, timezone

import numpy as np
import pandas as pd
import pytest

from floortwin import config, forecast, loadforecast as lf, stats, storage
from floortwin import model as tn

from .test_stats import _replay_log

P = tn.TwoNodeParams()
T0 = pd.Timestamp("2026-12-10 00:00", tz="UTC")


def test_simulate_heat_with_a_too_warm_forecast_heats_less_first_and_catches_up():
    n = 12 * 6
    ss = tn.steady_state(P, 22.0, -2.0, P.q0)
    ta, gain = np.full(n, -2.0), np.full(n, P.q0)
    base = lf.simulate_heat(P, 22.0, ss["slab"], ta, gain, 22.0)
    same = lf.simulate_heat(P, 22.0, ss["slab"], ta, gain, 22.0, ff_offset=np.zeros(n))
    assert np.allclose(base, same)
    warm = lf.simulate_heat(P, 22.0, ss["slab"], ta, gain, 22.0, ff_offset=np.full(n, 2.0))
    assert warm[:12].sum() < base[:12].sum() - 0.5            # C believes it is 2 K warmer
    assert warm[-12:].mean() > warm[:12].mean()               # the room falls; the PI part pulls back


def test_forecast_offsets_hold_per_hour_and_count_the_steps():
    keys = [stats.hour_key(T0 + pd.Timedelta(minutes=10 * k)) for k in range(36)]
    ta = np.zeros(36)
    off, n = stats.forecast_offsets(keys, ta, {keys[0]: 1.5, keys[12]: -9.0})
    assert n == 12 and off[:6].tolist() == [1.5] * 6 and off[6:12].tolist() == [0.0] * 6
    assert off[12] == -stats.REPLAY_MAX_FF_ERR_K               # clipped
    assert stats.forecast_offsets(keys, ta, {})[1] == 0


def test_replay_day_reports_the_forecast_share():
    from floortwin import observer
    p, _ = observer.active_params()
    start, end = stats._day_bounds("2026-12-11")
    rows, _, _ = _replay_log(p)
    pts = sorted(x for x in map(stats._row_point, rows) if x)
    fc = {}
    for x in pts:                                              # a forecast 1 K too warm all day
        fc.setdefault(stats.hour_key(pd.Timestamp(x[0], unit="s", tz="UTC")), x[3] + 1.0)
    plain = stats.replay_day(pts, p, start, end)
    res = stats.replay_day(pts, p, start, end, None, fc)
    assert plain["ff_share"] == 0.0 and res["version"] == stats.REPLAY_VERSION == 3
    assert res["ff_share"] > 0.9 and res["ff_err_k"] == pytest.approx(1.0, abs=0.3)
    assert res["c_kwh"] != plain["c_kwh"]


def test_record_row_keeps_forecast_saving_and_most_heat():
    plan = {"hours": {}}
    row = {"ts": T0.isoformat(), "target": 22.0,
           "storage": {"heat_kw": [3.0], "baseline_heat_kw": [2.5], "outdoor": [-1.0, -2.0, -3.0] + [-4.0] * 20,
                       "savings_eur_per_day": 1.234, "max_heat_kw_h": [4.2, 4.1]}}
    assert stats.record_row(plan, row)
    h = plan["hours"][stats.hour_key(T0)]
    w = stats.ff_hours()
    vals = ([-1.0, -2.0, -3.0] + [-4.0] * 20)[:w]
    assert h["fo"] == pytest.approx(sum(vals) / len(vals), abs=0.01) and h["sv"] == 1.234 and h["mx"] == 4.2


def test_split_day_adds_up_and_needs_a_price_difference():
    t, q = stats.split_day(c_el=10.0, c_cost=3.0, a_el=11.0, a_cost=2.6)
    assert t + q == pytest.approx(3.0 - 2.6)
    assert t > 0 and q < 0                                     # cheaper hours, but more electricity
    t, q = stats.split_day(c_el=10.0, c_cost=3.0, a_el=11.0, a_cost=3.3)   # same price per kWh
    assert t == pytest.approx(0.0) and q == pytest.approx(-0.3)


def test_shift_bound_moves_dear_heat_into_cheap_headroom():
    hours = [(0.20, 2.0, 4.0), (0.20, 2.0, 4.0), (0.60, 3.0, 4.0), (0.40, 2.0, 4.0)]
    # 4 kWh of headroom at 0.20: 3 kWh from 0.60 and 1 kWh from 0.40, COP 4
    assert stats.shift_bound(hours, 4.0) == pytest.approx((3 * 0.4 + 1 * 0.2) / 4.0)
    assert stats.shift_bound([(0.3, 2.0, 4.0)] * 4, 4.0) == 0.0
    assert stats.shift_bound([(0.2, 2.0, None), (0.6, 3.0, None)], 4.0) == 0.0     # headroom unknown


def test_summary_splits_the_saving_against_c(monkeypatch):
    monkeypatch.setattr(lf, "cop_curve", lambda st, now=None: {"intercept": 4.0, "slope": 0.0})
    st, plan = stats.empty(), {"hours": {}}
    for i, (price, hh, cr) in enumerate([(0.20, 4.25, 2.0), (0.20, 4.25, 2.0), (0.60, 0.5, 2.5), (0.60, 0.5, 2.5)]):
        key = stats.hour_key(T0 + pd.Timedelta(hours=i))
        st["hours"][key] = {"hh": hh, "hw": 0.0, "eh": hh / 3.6, "ew": 0.0, "es": 0.0, "sur": 0.0, "ta": 0.0}
        plan["hours"][key] = {"p": price, "tg": 22.0, "cr": cr, "mx": 4.2, "sv": 0.9}
    stats._write(stats.STORE_FILE, st)
    stats._write(stats.PLAN_FILE, plan)
    r = stats.summary("day", now=(T0 + pd.Timedelta(hours=5)).to_pydatetime())["rows"][0]
    assert r["save_timing_eur"] + r["save_qty_eur"] == pytest.approx(r["savings_vs_c_eur"], abs=0.02)
    assert r["save_timing_eur"] > 0 and r["save_qty_eur"] < 0
    assert r["save_bound_eur"] >= r["save_timing_eur"] - 0.01
    assert r["save_planned_eur"] == pytest.approx(0.9)


def test_dear_hours_in_counts_from_the_start_of_the_stretch():
    assert storage.dear_hours_in([0.2, 0.6, 0.6, 0.6, 0.2, 0.2, 0.6]).tolist() == [0, 1, 2, 3, 0, 0, 1]
    assert storage.dear_hours_in([0.3] * 4).tolist() == [0, 0, 0, 0]


def _reserve_plan(k, sigma):
    config.set_option("storage_objective", "weights")
    config.set_option("storage_ramp_kw_per_h", 0.0)
    config.set_option("storage_deviation_cost_eur_per_kwh", 0.0)
    config.set_option("price_expensive_offset_k", 0.3)
    config.set_option("price_cheap_offset_k", 0.3)
    config.set_option("storage_reserve_k_per_k", k)
    H = 24
    n = H * 6
    ss = tn.steady_state(P, 22.0, 0.0, P.q0)
    ta, gain = np.full(n, 0.0), np.full(n, P.q0)
    base = lf.simulate_heat(P, 22.0, ss["slab"], ta, gain, 22.0)
    prices = [0.20] * 6 + [0.60] * 12 + [0.20] * 6
    return storage.plan(P, room=22.0, screed=ss["slab"], ta=ta, gain=gain, target=22.0, prices=prices,
                        pv_surplus_kw=[0.0] * H, cop=[4.0] * H, baseline_heat=base, ta_sigma_k=sigma)


def test_uncertainty_reserve_charges_more_before_a_long_dear_stretch():
    off = _reserve_plan(0.0, 1.0)
    assert off["band"]["reserve_max_k"] == pytest.approx(off["band"]["reserve_k"])
    on = _reserve_plan(0.02, 1.0)
    assert on["band"]["reserve_max_k"] == pytest.approx(min(0.05 + 0.02 * 12, 0.3), abs=1e-3)
    assert on["band"]["forecast_sigma_k"] == 1.0
    # the room leaves the dear stretch higher: the screed is fuller when the stretch begins
    assert on["room_end_of_hour"][17] > off["room_end_of_hour"][17] + 0.05
    assert sum(on["heat_kw"][:18]) > sum(off["heat_kw"][:18]) + 1.0
    assert max(on["screed_end_of_hour"]) <= config.STORAGE_MAX_SCREED_C + 0.01
    none = _reserve_plan(0.02, 0.0)                                     # no spread known: as before
    assert none["band"]["reserve_max_k"] == pytest.approx(off["band"]["reserve_k"])


def test_forecast_sigma_grows_with_a_changing_error():
    now = datetime(2026, 12, 3, 5, 0, tzinfo=timezone.utc)
    assert forecast.sigma_k() == 0.0
    forecast._WEATHER_CACHE.update(points=[(now.timestamp() + 3600 * k, 0.0) for k in range(-2, 80)])
    for k in range(6 * 24):                                   # the error swings ±1.5 K every few hours
        forecast.update_bias(1.5 if (k // 18) % 2 else -1.5, now + timedelta(minutes=10 * k))
    assert 0.5 < forecast.sigma_k() < 2.0
    forecast._BIAS.clear()                                    # persisted
    assert forecast.sigma_k() > 0.5
