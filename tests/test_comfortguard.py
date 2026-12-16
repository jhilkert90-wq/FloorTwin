"""0.83.0: comfort start before the room leaves the band, and no withdrawal of a start under way.

Owner's night 15./16.12.: the plan planned the room right at the edge (22.1 °C), the NIBE needed
about an hour from GM +54 to the start (−200), the start was withdrawn at GM −105 and the room
fell to 22.0 °C."""

from datetime import datetime, timezone

import numpy as np
import pytest

from floortwin import comfortguard as cg
from floortwin import config, cycle, hpdrive, loadforecast as lf, storage
from floortwin import model as tn
from floortwin.web import why

from .fake_ha import BASE, FakeHA

T0 = datetime(2026, 12, 16, 6, 0, tzinfo=timezone.utc).timestamp()
STEP = 10.0


def _falling(start, per_step, n=9):
    return [start - per_step * (k + 1) for k in range(n)]


def test_edge_and_start_delay():
    assert cg.edge(22.3, 0.2) == pytest.approx(22.1)
    assert cg.edge(22.3, 0.0) == pytest.approx(22.2)                 # tiny band: at least 0.1 K
    assert cg.start_delay_min(None) == cg.WAIT_DEFAULT_MIN
    assert cg.start_delay_min(5.0) == cg.WAIT_MIN_MIN
    assert cg.start_delay_min(45.0) == pytest.approx(55.0)
    assert cg.start_delay_min(float("inf")) == cg.WAIT_DEFAULT_MIN
    assert cg.start_delay_min(300.0) == cg.WAIT_MAX_MIN


def test_trigger_on_the_forecast_within_the_start_delay_only():
    # 07:02 of the owner's night: room 22.10, falling ~0.01 K per 10 min, edge 22.1
    st = {}
    out = cg.update(st, T0, enabled=True, running=False, blocked=False, room=22.11, edge_c=22.1,
                    room_free=_falling(22.112, 0.005), step_min=STEP, wait_min=40.0)
    assert out["active"] and out["reason"] == "forecast" and out["falls_in_min"] == pytest.approx(30.0)
    assert st["since"] == T0
    # 05:13: room 22.19 – no fall below the edge within the start delay
    st2 = {}
    out = cg.update(st2, T0, enabled=True, running=False, blocked=False, room=22.19, edge_c=22.1,
                    room_free=_falling(22.19, 0.005), step_min=STEP, wait_min=40.0)
    assert not out["active"] and out["falls_in_min"] is None and "since" not in st2


def test_below_the_edge_triggers_but_not_while_running_blocked_or_disabled():
    flat = [22.0] * 9
    for kw in (dict(running=True), dict(blocked=True), dict(enabled=False)):
        args = dict(enabled=True, running=False, blocked=False)
        args.update(kw)
        out = cg.update({}, T0, room=22.0, edge_c=22.1, room_free=flat, step_min=STEP, wait_min=40.0, **args)
        assert not out["active"]
    out = cg.update({}, T0, enabled=True, running=False, blocked=False, room=22.0, edge_c=22.1,
                    room_free=flat, step_min=STEP, wait_min=40.0)
    assert out["active"] and out["reason"] == "below"


def test_ends_on_start_recovery_or_timeout():
    flat_low, flat_ok = [22.0] * 9, [22.3] * 9
    kw = dict(enabled=True, blocked=False, edge_c=22.1, step_min=STEP, wait_min=40.0)
    st = {}
    cg.update(st, T0, running=False, room=22.0, room_free=flat_low, **kw)
    out = cg.update(st, T0 + 600, running=False, room=22.05, room_free=flat_low, **kw)
    assert out["active"] and out["waited_min"] == pytest.approx(10.0)
    out = cg.update(st, T0 + 1200, running=True, room=22.05, room_free=flat_low, **kw)
    assert not out["active"] and out["ended"] == "started" and st["last"]["reason"] == "below"
    st = {}
    cg.update(st, T0, running=False, room=22.0, room_free=flat_low, **kw)
    out = cg.update(st, T0 + 600, running=False, room=22.25, room_free=flat_ok, **kw)
    assert out["ended"] == "recovered"
    st = {}
    cg.update(st, T0, running=False, room=22.0, room_free=flat_low, **kw)
    out = cg.update(st, T0 + 60 * (cg.MAX_WAIT_MIN + 10), running=False, room=22.0, room_free=flat_low, **kw)
    assert out["ended"] == "timeout"


def test_an_announced_start_is_held_halfway_or_below_the_band():
    prev = {"start_announced": True, "announced_at": T0, "gm_at_announce": 54.0}
    kw = dict(running=False, edge_c=22.1, gm_start=-200.0)
    # 08:02 of the owner's night: GM −105 of the way +54 → −200 (more than half)
    assert cg.hold_start(prev, T0 + 1800, room=22.12, gm_now=-105.0, **kw) == "gm_halfway"
    assert cg.hold_start(prev, T0 + 1800, room=22.02, gm_now=40.0, **kw) == "below_band"
    assert cg.hold_start(prev, T0 + 600, room=22.15, gm_now=40.0, **kw) is None        # early: may move
    assert cg.hold_start(prev, T0 + 60 * (cg.HOLD_MAX_MIN + 10), room=22.0, gm_now=-150.0, **kw) is None
    assert cg.hold_start(dict(prev, start_announced=False), T0, room=22.0, gm_now=-150.0, **kw) is None
    assert cg.hold_start(prev, T0, room=22.0, gm_now=-150.0, running=True, edge_c=22.1, gm_start=-200.0) is None


def test_the_plan_holds_its_first_hour_on():
    config.set_option("storage_comfort_reserve_k", 0.0)
    for k, v in (("storage_objective", "weights"), ("storage_ramp_kw_per_h", 0.0),
                 ("storage_deviation_cost_eur_per_kwh", 0.0), ("storage_plan_change_eur_per_kwh", 0.0),
                 ("price_cheap_offset_k", 0.1), ("price_expensive_offset_k", 0.1), ("pv_offset_k", 0.5)):
        config.set_option(k, v)                       # as test_plan_stability: the free plan waits
    P = tn.TwoNodeParams()
    H, N = 24, 24 * 6
    ss = tn.steady_state(P, 22.3, 0.0, P.q0)
    ta, gain = np.full(N, 0.0), np.full(N, P.q0)
    base = lf.simulate_heat(P, 22.3, ss["slab"], ta, gain, 22.3)
    prices = [0.60] * 3 + [0.20] * 6 + [0.40] * 15
    args = dict(room=22.3, screed=ss["slab"], ta=ta, gain=gain, target=22.3, prices=prices,
                pv_surplus_kw=[0.0] * H, cop=[4.6] * H, baseline_heat=base, running_now=False)
    free = storage.plan(P, **args)
    held = storage.plan(P, start_hold=True, **args)
    assert free["heat_kw"][0] < cycle.PLAN_OFF_KW and not free["start_hold"]
    assert held["heat_kw"][0] >= held["min_heat_kw_h"][0] - 1e-6 and held["start_hold"]


def test_the_drive_pushes_to_the_maximum_until_the_start():
    est = {"status": "waiting", "gm_now": 54.0, "gm_start": -200.0, "gm_stop": 0.0, "supply": 24.0,
           "minutes_to_start": None}
    out, info = hpdrive.drive(24.5, 2.0, False, supply=24.0, est=est, delivered_kw=0.0, st={}, now=T0)
    assert out < 30.0 and "comfort_start" not in info
    out, info = hpdrive.drive(24.5, 2.0, False, supply=24.0, est=est, delivered_kw=0.0, st={}, now=T0, push_to=35.0)
    assert out == pytest.approx(35.0) and info["comfort_start"]
    assert info["minutes_to_start"] == pytest.approx(254.0 / 11.0, abs=0.5)


def _cold_cycle(mode):
    config.set_option("storage_mode", mode)
    config.set_option("hp_start_estimate_entity", "sensor.wp_start")
    ha = FakeHA(dict(BASE, **{"sensor.room": 21.95, "input_number.target": 22.3, "sensor.supply": 24.0}))
    orig = ha.get_all_states

    def states():
        s = orig()
        s["sensor.wp_start"] = {"state": "120", "attributes": {"status": "waiting", "gm_now": 54, "gm_start": -200,
                                                               "supply_actual_c": 24.0}}
        return s
    ha.get_all_states = states
    ft = cycle.FloorTwin(ha)
    ft.observer.state.update(t=T0 - 600, x=[21.95, 23.0, 0.0], P=[[4e-4, 0, 0], [0, 0.05, 0], [0, 0, 1e-4]])
    ft.run_cycle(T0)
    return ft, ft.run_cycle(T0 + 600)


def test_cycle_comfort_start_holds_the_plan_and_pushes_the_setpoint():
    ft, row = _cold_cycle("active")
    cs = row["comfort_start"]
    assert cs["active"] and cs["edge"] == pytest.approx(22.1)
    assert row["storage"]["start_hold"] == "comfort_start" and row["storage"]["heat_kw"][0] >= cycle.PLAN_OFF_KW
    hp = row["C"]["hp"]
    assert hp["phase"] == "waiting_for_start" and hp["comfort_start"]
    assert row["C"]["outlet"] == pytest.approx(config.CLAMP_MAX_ABS) and "comfort_start" in row["C"]["steps"]
    item = why._hp_sentence(row)
    assert "Notstart" in item["text"] and "22,10" in item["text"]


def test_cycle_in_shadow_only_reports_it():
    ft, row = _cold_cycle("shadow")
    assert not row["comfort_start"]["active"] and row["comfort_start"]["would_start"]
    assert "start_hold" not in row["storage"]
