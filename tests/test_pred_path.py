"""0.59.0: the live prediction follows the planned heat after its first hour."""

from datetime import datetime, timezone

import numpy as np
import pytest

from floortwin import config, cycle

from .fake_ha import BASE, FakeHA

T0 = datetime(2026, 12, 1, 9, 0, tzinfo=timezone.utc).timestamp()


def _ft(plan):
    ft = cycle.FloorTwin(FakeHA(BASE))
    ft.plan_now = plan
    return ft


def test_no_plan_no_path():
    assert _ft(None)._heat_path(48, "C") is None
    assert _ft({"heat_kw": [1.0]})._heat_path(48, "C") is None


def test_controller_c_follows_the_baseline_heat_per_hour():
    path = _ft({"baseline_heat_kw": [1.0, 2.0, 3.0], "heat_kw": [5.0, 5.0, 5.0]})._heat_path(24, "C")
    assert path.shape == (24,)
    assert np.all(path[:6] == 1.0) and np.all(path[6:12] == 2.0) and np.all(path[12:18] == 3.0)
    assert np.all(path[18:] == 3.0)                                  # held beyond the plan


def test_an_executed_plan_counts_with_the_follow_share():
    path = _ft({"baseline_heat_kw": [2.0, 2.0], "heat_kw": [4.0, 0.0]})._heat_path(12, "storage")
    share = cycle.PLAN_FOLLOW_SHARE
    assert path[0] == pytest.approx(2.0 + share * 2.0) and path[6] == pytest.approx(2.0 - share * 2.0)


def test_cycle_prediction_uses_the_path_only_while_floortwin_sends():
    config.set_option("storage_mode", "shadow")                     # plan computed, C executes
    config.set_option("mode", "active")
    ft = cycle.FloorTwin(FakeHA(BASE))
    ft.run_cycle(T0)
    ft.run_cycle(T0 + 600)
    row = ft.run_cycle(T0 + 1200)
    assert row["sent"] and row["pred_path"] == "C" and row["pred"]
    config.set_option("mode", "shadow")
    row = ft.run_cycle(T0 + 1800)
    assert not row["sent"] and row["pred_path"] is None and row["pred"]   # constant outlet
