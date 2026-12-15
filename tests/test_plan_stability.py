"""0.30.0: plan stability – plan-change cost, young runs keep running, filtered room."""

from datetime import datetime, timezone

import numpy as np
import pytest

from floortwin import config, cycle, loadforecast as lf, storage
from floortwin import model as tn

from .fake_ha import BASE, FakeHA

P = tn.TwoNodeParams()
H = 24
N = H * 6


@pytest.fixture(autouse=True)
def offsets():
    config.set_option("storage_objective", "weights")    # 0.82.0: these tests pin the legacy weights
    config.set_option("storage_ramp_kw_per_h", 0.0)      # and the plan without the soft start
    config.set_option("storage_deviation_cost_eur_per_kwh", 0.0)   # plan-change mechanics (0.58.0 off)
    for k, v in (("price_cheap_offset_k", 0.1), ("price_expensive_offset_k", 0.1), ("pv_offset_k", 0.5)):
        config.set_option(k, v)


def _plan(prices, room=22.3, ta=0.0, **kw):
    ss = tn.steady_state(P, 22.3, ta, P.q0)
    ta_a, gain = np.full(N, ta), np.full(N, P.q0)
    base = lf.simulate_heat(P, room, ss["slab"], ta_a, gain, 22.3)
    return storage.plan(P, room=room, screed=ss["slab"], ta=ta_a, gain=gain, target=22.3, prices=prices,
                        pv_surplus_kw=[0.0] * H, cop=[4.6] * H, baseline_heat=base, **kw)


def test_shift_plan_takes_the_overlap_of_the_old_hours():
    prev = [1.0, 3.0, 0.0, 2.0]
    assert storage.shift_plan(prev, 0.0, 3) == pytest.approx([1.0, 3.0, 0.0])
    s = storage.shift_plan(prev, 0.5, 5)
    assert s[:3] == pytest.approx([2.0, 1.5, 1.0])
    assert s[3] is None and s[4] is None                  # beyond the old plan: no cost there
    assert storage.plan_change_kwh([2.0, 1.0, 1.0], s, 6) == pytest.approx(0.5)


def test_change_weights_full_near_and_zero_far():
    w = storage.change_weights(24)
    assert w[0] == w[storage.CHANGE_FULL_H - 1] == 1.0
    assert w[storage.CHANGE_ZERO_H] == 0.0 and 0 < w[6] < 1


def test_plan_change_cost_keeps_a_nearly_equal_schedule():
    config.set_option("storage_comfort_reserve_k", 0.0)        # band-edge case without the reserve
    # two equally cheap windows: a tiny price change flips the plan without the cost, not with it
    prices = [0.50] * 2 + [0.30] * 3 + [0.50] * 3 + [0.30] * 3 + [0.50] * 13
    config.set_option("storage_plan_change_eur_per_kwh", 0.0)
    first = _plan(prices)
    tweaked = list(prices)
    for h in (8, 9, 10):
        tweaked[h] = 0.299 if first["heat_kw"][2] > first["heat_kw"][8] else 0.30
    for h in (2, 3, 4):
        tweaked[h] = 0.30 if first["heat_kw"][2] > first["heat_kw"][8] else 0.299
    free = _plan(tweaked, prev_heat=first["heat_kw"])
    config.set_option("storage_plan_change_eur_per_kwh", 0.03)
    held = _plan(tweaked, prev_heat=first["heat_kw"])
    assert free["plan_change_kwh"] > 0.1                  # without the cost the schedule moves ...
    assert held["plan_change_kwh"] < free["plan_change_kwh"] and held["plan_change_kwh"] < 0.05   # ... with it not
    assert held["plan_change_eur_per_kwh"] == pytest.approx(0.03)


def test_a_young_run_keeps_running_but_an_announced_start_may_be_withdrawn():
    config.set_option("storage_comfort_reserve_k", 0.0)        # band-edge case without the reserve
    # expensive now, cheap later: a free plan stops now
    prices = [0.60] * 3 + [0.20] * 6 + [0.40] * 15
    config.set_option("storage_plan_change_eur_per_kwh", 0.0)
    free = _plan(prices, running_now=True)
    assert free["heat_kw"][0] == 0.0
    young = _plan(prices, running_now=True, run_hours_left=1.5)
    assert young["heat_kw"][0] > 0 and young["heat_kw"][1] > 0 and young["run_hours_left"] == 1.5
    not_started = _plan(prices, running_now=False, run_hours_left=1.5)   # ignored while not running
    assert not_started["heat_kw"][0] == 0.0 and not_started["run_hours_left"] == 0.0


def test_run_hours_left_from_the_observed_run_start():
    config.set_option("storage_min_run_hours", 3)
    ft = cycle.FloorTwin(FakeHA(BASE))
    t0 = 1_000_000.0
    assert ft._run_hours_left(t0, True) == 0.0                 # running at start-up: start unknown
    assert ft._run_hours_left(t0 + 600, False) == 0.0
    assert ft._run_hours_left(t0 + 1200, True) == pytest.approx(3.0)
    assert ft._run_hours_left(t0 + 1200 + 3600, True) == pytest.approx(2.0)
    assert ft._run_hours_left(t0 + 1200 + 4 * 3600, True) == 0.0


def test_cycle_plans_from_the_observer_room_and_logs_the_plan_change():
    config.set_option("storage_mode", "shadow")
    ha = FakeHA(BASE)
    t0 = datetime(2026, 12, 1, 9, 0, tzinfo=timezone.utc).timestamp()
    ft = cycle.FloorTwin(ha)
    ft.run_cycle(t0)
    row = ft.run_cycle(t0 + 600)
    row = ft.run_cycle(t0 + 1200)
    inputs = storage.load_inputs()
    assert inputs["room"] == pytest.approx(ft.observer.state["x"][0], abs=1e-6)
    assert inputs["prev_heat"] is not None
    assert row["storage"]["plan_change_kwh"] is not None and "start_withdrawn" in row["storage"]
    assert row["storage"]["plan_change_eur_per_kwh"] == pytest.approx(config.STORAGE_PLAN_CHANGE_EUR_PER_KWH)
