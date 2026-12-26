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


# ------------------------------------------------------------------ after-fall (0.113.0)
def _fall(st, per_h, start=22.35, minutes=60, t0=T0, **kw):
    """Cycles of a standing heat pump with the room falling by ``per_h``; returns the last time."""
    kw = {"running": False, "disturbed": False, **kw}
    for k in range(minutes // 10 + 1):
        cg.observe(st, t0 + 600 * k, room=start - per_h * k / 6.0, **kw)
    return t0 + 600 * (minutes // 10)


def test_expected_low_is_room_minus_fall_minus_after_fall():
    st = {}
    _fall(st, 0.06)
    assert cg.fall_k_per_h(st) == pytest.approx(0.06, abs=1e-6)
    # last two readings 22.30 and 22.29 (mean 22.295), 40 min at 0.06 K/h, 0.10 K not learned yet
    assert cg.expected_low(st, 40.0) == pytest.approx(22.295 - 0.04 - 0.10, abs=1e-6)
    assert cg.expected_low({}, 40.0) is None
    for per_h in (0.0, -0.1):                                   # steady or getting warmer
        st = {}
        _fall(st, per_h)
        assert cg.expected_low(st, 40.0) is None
    st = {}
    _fall(st, 1.0)                                              # rather an open window: limited
    assert cg.expected_low(st, 60.0) > np.mean([r[1] for r in st["rooms"][-2:]]) - cg.FALL_MAX_K_H - 0.101


def test_old_readings_do_not_count():
    st = {}
    now = _fall(st, 0.1)
    cg.observe(st, now + 7200, room=22.2, running=False, disturbed=False)
    assert len(st["rooms"]) == 1 and cg.fall_k_per_h(st) is None


def _start(st, t0, after, **kw):
    now = _fall(st, 0.06, t0=t0)
    room = st["rooms"][-1][1]
    for k in range(1, 21):
        cg.observe(st, now + 600 * k, room=room - after * min(1.0, k / 6.0), running=True, disturbed=False, **kw)
    return now + 600 * 21


def test_the_after_fall_is_learned_from_falling_starts():
    st, t = {}, T0
    for k in range(cg.AFTER_STARTS):
        assert cg.after_fall_k(st) == cg.AFTER_DEFAULT_K
        t = _start(st, t, 0.15)
    assert len(st["falls"]) == cg.AFTER_STARTS and cg.after_fall_k(st) == pytest.approx(0.15 * 5 / 6, abs=0.002)      # the first cycle already fell
    st["falls"] = [0.5] * 10
    assert cg.after_fall_k(st) == cg.AFTER_MAX_K
    st["falls"] = [0.0] * 10
    assert cg.after_fall_k(st) == cg.AFTER_MIN_K


def test_a_steady_room_a_disturbance_or_a_gap_teaches_nothing():
    st = {}
    now = _fall(st, 0.0)
    cg.observe(st, now + 600, room=22.35, running=True, disturbed=False)
    assert "start" not in st
    for bad in ({"disturbed": True}, {"gap": True}):
        st = {}
        now = _fall(st, 0.06)
        cg.observe(st, now + 600, room=22.28, running=True, disturbed=False)
        assert "start" in st
        cg.observe(st, now + (6000 if "gap" in bad else 1200), room=22.2, running=True, disturbed="disturbed" in bad)
        assert "start" not in st and not st.get("falls")


def test_the_after_fall_triggers_only_when_given_and_does_not_flap():
    kw = dict(enabled=True, blocked=False, edge_c=22.2, room_free=[22.3] * 9, step_min=STEP, wait_min=40.0)
    assert not cg.update({}, T0, running=False, room=22.3, **kw)["active"]
    st = {}
    out = cg.update(st, T0, running=False, room=22.31, low=22.19, after_k=0.1, **kw)
    assert out["active"] and out["reason"] == "after_fall"
    # 22.31 is above edge + RECOVER_K: without the after-fall in the recovery it would end at once
    assert cg.update(st, T0 + 600, running=False, room=22.31, low=None, after_k=0.1, **kw)["active"]
    assert cg.update(st, T0 + 1200, running=False, room=22.41, low=None, after_k=0.1, **kw)["ended"] == "recovered"
    for off in (dict(running=True), dict(running=False, blocked=True), dict(running=False, enabled=False)):
        assert not cg.update({}, T0, room=22.3, low=22.1, after_k=0.1, **{**kw, **off})["active"]


def test_the_page_lists_early_triggers():
    from floortwin import development, state
    st = {}
    a = dict(edge_c=22.2)
    cg.note(st, T0, room=22.3, running=False, low=22.18, usual=False, **a)
    cg.note(st, T0 + 1800, room=22.25, running=False, low=22.1, usual=True, **a)
    cg.note(st, T0 + 3600, room=22.2, running=True, low=None, usual=False, **a)
    cg.note(st, T0 + 7200, room=22.12, running=True, low=None, usual=False, **a)
    cg.note(st, T0 + 3600 + 3 * 3600, room=22.3, running=True, low=None, usual=False, **a)
    assert "event" not in st and st["events"][0]["min"] == 22.12
    state.save({"comfort_start": st})
    res = development.guard_results()
    assert len(res["rows"]) == 1 and len(res["rows"][0]) == len(res["columns"])
    assert res["rows"][0][4:6] == ["30 min später", "60 min später"]
    st = {}                                                      # the compressor was starting anyway
    cg.note(st, T0, room=22.3, running=False, low=22.18, usual=False, **a)
    for k in (300, 300 + 3 * 3600):
        cg.note(st, T0 + k, room=22.3, running=True, low=None, usual=False, **a)
    assert "event" not in st and not st.get("events")


@pytest.mark.parametrize("on", [False, True])
def test_cycle_uses_the_after_fall_only_when_switched_on(monkeypatch, on):
    config.set_option("storage_mode", "active")
    config.set_option("comfort_start_after_fall", on)
    ha = FakeHA(dict(BASE, **{"sensor.room": 22.24, "input_number.target": 22.3, "sensor.supply": 24.0,
                              "sensor.pth": 0.0}))
    ft = cycle.FloorTwin(ha)
    ft.observer.state.update(t=T0 - 600, x=[22.24, 24.5, 0.0], P=[[4e-4, 0, 0], [0, 0.05, 0], [0, 0, 1e-4]])
    st = ft.state.setdefault("comfort_start", {})
    _fall(st, 0.08, start=22.32, t0=T0 - 3600 - 600)
    monkeypatch.setattr(cg, "below_in", lambda *a, **k: None)     # the rules without the after-fall see nothing
    row = ft.run_cycle(T0)
    cs = row["comfort_start"]
    assert cs["after_fall"]["low"] < cs["edge"] < 22.2
    assert bool(cs["active"]) is on and (row["storage"].get("start_hold") == "comfort_start") is on
    if on:
        assert cs["reason"] == "after_fall"
