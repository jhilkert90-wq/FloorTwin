"""0.82.0: the storage plan by goals – cost, then starts, then run hours; soft start and ramp."""

from types import SimpleNamespace

import numpy as np
import pytest

from floortwin import config, cycle, loadforecast as lf, storage
from floortwin import model as tn

P = tn.TwoNodeParams()
H = 24
N = H * 6
P_MIN_START = 1.5 + 0.2        # the plan's minimum heat at −5 °C + the soft-start allowance
PEAKY = [0.45] * 6 + [0.20] * 4 + [0.45] * 6 + [0.20] * 4 + [0.45] * 4


@pytest.fixture(autouse=True)
def band():
    for k, v in (("price_cheap_offset_k", 0.4), ("price_expensive_offset_k", 0.4), ("pv_offset_k", 0.5)):
        config.set_option(k, v)


def _plan(prices, ta=-5.0, **band):
    ss = tn.steady_state(P, 22.3, ta, P.q0)
    ta_a, gain = np.full(N, ta), np.full(N, P.q0)
    base = lf.simulate_heat(P, 22.3, ss["slab"], ta_a, gain, 22.3)
    return storage.plan(P, room=22.3, screed=ss["slab"], ta=ta_a, gain=gain, target=22.3, prices=prices,
                        pv_surplus_kw=[0.0] * H, cop=[4.6] * H, baseline_heat=base, band=band or None)


def _runs(heat):
    on = [q >= 0.05 for q in heat]
    return on, [h for h in range(len(on)) if on[h] and (h == 0 or not on[h - 1])]


def _largest_rise(heat):
    """The largest rise of a running heat pump, or a start above the minimum (+ 0.2 kW)."""
    return max(heat[h] - (heat[h - 1] if heat[h - 1] >= 0.05 else P_MIN_START) for h in range(1, H) if heat[h] >= 0.05)


def test_goals_are_the_default_with_a_soft_start():
    r = _plan(PEAKY, tolerance_pct=0.0)
    assert r["status"] == "ok" and r["objective"] == "goals" and r["ramp_kw_per_h"] == 0.8
    assert r["stages"] == 3 and not r["soft_start_relaxed"]
    heat, pmin = r["heat_kw"], r["min_heat_kw"]
    on, starts = _runs(heat)
    assert starts
    for h in starts:                                   # every run starts at the minimum (+ 0.2 kW)
        assert heat[h] <= pmin + storage.SOFT_START_EXTRA_KW + 0.01
    for h in range(1, H):                              # and rises by at most the ramp per hour
        if on[h] and on[h - 1]:
            assert heat[h] - heat[h - 1] <= 0.8 + 0.01


def test_the_soft_start_keeps_comfort_by_heating_gently():
    steep = _plan(PEAKY, tolerance_pct=0.0, ramp_kw=0.0)
    soft = _plan(PEAKY, tolerance_pct=0.0)
    assert steep["ramp_kw_per_h"] is None and _largest_rise(steep["heat_kw"]) > 0.8 + 0.01
    assert _largest_rise(soft["heat_kw"]) <= 0.8 + 0.01
    assert sum(soft["heat_kw"]) == pytest.approx(sum(steep["heat_kw"]), rel=0.1)   # the same heat, ramped
    assert soft["band_violation_kh"] <= steep["band_violation_kh"] + 0.05
    assert soft["plan_cost_eur"] >= steep["plan_cost_eur"] - 1e-3          # a gentle start costs a little


def test_a_tolerance_buys_fewer_starts_and_longer_runs_at_a_bounded_cost():
    r0, r3 = _plan(PEAKY, tolerance_pct=0.0), _plan(PEAKY, tolerance_pct=3.0)
    assert r3["tolerance_pct"] == 3.0
    assert r3["plan_starts"] <= r0["plan_starts"]
    assert sum(_runs(r3["heat_kw"])[0]) >= sum(_runs(r0["heat_kw"])[0])
    assert r3["plan_cost_eur"] >= r0["plan_cost_eur"] - 1e-3
    assert r3["plan_cost_eur"] <= r3["baseline_cost_eur"] + 1e-3          # never dearer than controller C
    assert (r3["plan_starts"], sum(_runs(r3["heat_kw"])[0])) != (r0["plan_starts"], sum(_runs(r0["heat_kw"])[0]))


def test_flat_prices_follow_controller_c_without_the_ramp():
    r = _plan([0.40] * H, ta=0.0, ramp_kw=0.0)
    assert r["status"] == "ok" and r["savings_eur"] == pytest.approx(0.0, abs=1e-3)


def test_weights_keep_the_legacy_objective():
    config.set_option("storage_objective", "weights")
    r = _plan(PEAKY)
    assert r["objective"] == "weights" and "stages" not in r


def _ft(prev_kw=None, delivered=None):
    ft = cycle.FloorTwin.__new__(cycle.FloorTwin)
    ft.state, ft._now, ft._delivered = {}, 1_000_000.0, delivered
    if prev_kw is not None:
        ft.state["plan_q_applied"] = {"kw": prev_kw, "at": ft._now - 60.0}
    return ft


def test_execution_starts_at_the_minimum_and_ramps():
    plan = {"min_heat_kw_h": [2.1]}
    ft, c = _ft(), {}
    assert ft._soft_start(4.5, None, plan, 0.0, c) == pytest.approx(2.3)
    assert c["soft_start"] == "start" and c["soft_start_from_kw"] == 4.5
    step = 0.8 * float(config.CYCLE_INTERVAL_MINUTES) / 60.0
    c = {}
    assert _ft()._soft_start(4.5, 2.3, plan, 0.0, c) == pytest.approx(2.3 + step)
    assert c["soft_start"] == "ramp"
    assert _ft(delivered=3.0)._soft_start(4.5, None, plan, 0.0, {}) == pytest.approx(3.0 + step)  # restart
    assert _ft()._soft_start(2.0, None, plan, 0.0, {}) == 2.0          # already gentle
    assert _ft()._soft_start(4.5, None, plan, 0.4, {}) == 4.5          # hot-water hour: unchanged
    config.set_option("storage_ramp_kw_per_h", 0.0)
    assert _ft()._soft_start(4.5, None, plan, 0.0, {}) == 4.5          # switched off


def test_execution_applies_the_soft_start_in_the_plan_outlet():
    ft = _ft()
    ft.plan_now = {"heat_kw": [4.5, 4.5], "min_heat_kw_h": [2.1, 2.1], "dhw_occ": [0.0, 0.0],
                   "room_end_of_hour": [21.0, 21.0], "screed_end_of_hour": [25.0, 25.0], "status": "ok"}
    c = {}
    ft._plan_outlet(SimpleNamespace(kw=0.5), 25.0, c)
    assert c["soft_start"] == "start" and ft.state["plan_q_applied"]["kw"] == pytest.approx(2.3, abs=0.01)
