"""0.110.0: the next defrost in the plan, no short pauses, degree minutes without the step limit."""

import json
from datetime import datetime, timezone

import numpy as np
import pytest

from floortwin import config, cycle, defrostdue, development, hpdrive, loadforecast as lf, storage
from floortwin import model as tn

from .fake_ha import BASE, FakeHA
from .test_storage import _fake_plan

T0 = datetime(2026, 12, 24, 8, 0, tzinfo=timezone.utc).timestamp()
P = tn.TwoNodeParams()
H = 24
N = H * 6


# ------------------------------------------------------------------ heat still due
def _run(st, hours, kw=2.5, **kw_args):
    args = dict(defrost=False, running=True, factor=0.86, cycle_loss_kwh=1.6)
    args.update(kw_args)
    due = 0.0
    for _ in range(int(round(hours * 6))):
        due = defrostdue.update(st, 1 / 6, kw, **args)
    return due


def test_the_due_heat_grows_with_the_delivered_heat_up_to_a_cycle():
    st = {}
    assert _run(st, 3.0) == pytest.approx(0.14 * 2.5 * 3.0, abs=0.01)
    assert _run(st, 20.0) == pytest.approx(1.5 * 1.6)                 # overdue: not without end
    assert _run({}, 3.0, factor=None) == 0.0                          # no frost, or nothing learned
    assert _run({}, 3.0, kw=0.0) == 0.0


def test_the_defrost_pays_it_back_and_its_end_clears_it():
    st = {}
    before = _run(st, 3.0)
    assert defrostdue.update(st, 0.1, 2.0, defrost=True, running=True, factor=0.86) == pytest.approx(before, abs=1e-3)
    left = defrostdue.update(st, 0.1, -5.0, defrost=True, running=True, factor=0.86)
    assert left == pytest.approx(before - 0.75, abs=0.01) and st["at_start_kwh"] == pytest.approx(before, abs=1e-3)
    assert defrostdue.update(st, 0.1, 1.0, defrost=False, running=True, factor=0.86) == 0.0


def test_standstill_clears_it():
    st = {}
    assert _run(st, 3.0) > 1.0
    assert defrostdue.update(st, 1 / 6, 0.0, defrost=False, running=False, factor=None) == 0.0


@pytest.mark.parametrize("on", [False, True])
def test_the_plan_starts_from_the_screed_without_the_due_heat(monkeypatch, on):
    config.set_option("storage_mode", "active")
    config.set_option("storage_defrost_due", on)
    ft = cycle.FloorTwin(FakeHA(BASE))
    seen = {}

    def due(now, last_t, states, m, x, row):
        ft.defrost_due_kwh = 1.3
    monkeypatch.setattr(ft, "_defrost_due", due)
    monkeypatch.setattr(storage, "plan", lambda *a, **k: seen.update(k) or _fake_plan(2.0))
    ft.run_cycle(T0)
    p = tn.TwoNodeParams(**{k: v for k, v in ft.state["params_used"].items() if k in tn.TwoNodeParams.__dataclass_fields__})
    assert seen["screed"] == pytest.approx(ft.observer.x[1] - (1.3 / p.cs if on else 0.0))


def test_a_cycle_books_it_from_the_learned_profile(monkeypatch):
    config.set_option("defrost_status_entity", "binary_sensor.defrost")
    config.set_option("hp_compressor_frequency_entity", "sensor.hz")
    monkeypatch.setattr(cycle.FloorTwin, "_defrost_net", staticmethod(lambda: True))
    monkeypatch.setattr(cycle.dfprofile, "net_factor", lambda *a, **k: 0.8)
    monkeypatch.setattr(cycle.dfprofile, "cycle_loss_kwh", lambda *a, **k: 2.0)
    ha = FakeHA(dict(BASE, **{"sensor.hz": 30.0}))
    ft = cycle.FloorTwin(ha)
    ft.run_cycle(T0)
    row = ft.run_cycle(T0 + 600)
    kw = ft._delivered
    assert kw > 0 and row["defrost_due"] == {"kwh": pytest.approx(0.2 * kw / 6, abs=2e-3), "used": False}
    ha.values["binary_sensor.defrost"] = "on"
    row = ft.run_cycle(T0 + 1200)
    assert row["defrost_due"]["at_start_kwh"] == pytest.approx(0.2 * kw / 6, abs=2e-3)


def test_results_compare_expected_and_taken(tmp_path):
    def row(minute, due=None, taken=None, n=1):
        return {"type": "cycle", "ts": datetime.fromtimestamp(T0 + 60 * minute, timezone.utc).isoformat(),
                **({"defrost_due": {"kwh": 0.0, "at_start_kwh": due}} if due is not None else {}),
                **({"defrost": {"taken_kwh": taken, "defrosts": n}} if taken is not None else {})}
    rows = [row(0), row(10, 1.2, 0.1), row(20, 1.2, 0.9), row(30, None, 1.3), row(40, None, 1.3),
            row(50, 0.4, 1.4, 2), row(60, None, 2.0, 2)]
    path = tmp_path / "log.jsonl"
    path.write_text("\n".join(json.dumps(r) for r in rows) + "\n{broken\n")
    got = development._defrosts(str(path), 0.0)
    assert [(d["expected"], d["taken"]) for d in got] == [(1.2, 1.3)]


# ------------------------------------------------------------------ no short pauses
def _pauses(heat, running=True):
    """(start, length) of the pauses that begin in the plan and end in it."""
    out, prev, start = [], running, None
    for h, q in enumerate(heat):
        on = q >= 0.05
        if prev and not on:
            start = h
        if on and start is not None:
            out.append((start, h - start))
            start = None
        prev = on
    return out


def _plan(prices, running=True, dhw=None, **band):
    ta = 5.0
    ss = tn.steady_state(P, 22.3, ta, P.q0)
    ta_a, gain = np.full(N, ta), np.full(N, P.q0)
    base = lf.simulate_heat(P, 22.3, ss["slab"], ta_a, gain, 22.3)
    return storage.plan(P, room=22.35, screed=ss["slab"] + 0.3, ta=ta_a, gain=gain, target=22.3, prices=prices,
                        pv_surplus_kw=[0.0] * H, cop=[4.6] * H, baseline_heat=base, running_now=running,
                        heat_limits={"min_kw": [2.0] * H, "max_kw": [6.0] * H}, dhw=dhw, band=band)


PEAKS = [0.2] * 4 + [0.8] + [0.2] * 5 + [0.8] + [0.2] * 13


def test_a_pause_lasts_at_least_the_minimum():
    config.set_option("price_cheap_offset_k", 0.4)
    config.set_option("price_expensive_offset_k", 0.4)
    kw = dict(tolerance_pct=0.0, min_run_hours=0)
    short = _pauses(_plan(PEAKS, **kw)["heat_kw"])
    assert any(n < 3 for _, n in short), "the example must have a short pause without the option"
    r = _plan(PEAKS, min_pause_hours=3, **kw)
    assert r["solver"] == "milp" and r["min_pause_hours"] == 3
    assert all(n >= 3 for _, n in _pauses(r["heat_kw"]))


def test_a_pause_from_now_counts_and_a_standing_pump_may_start():
    config.set_option("price_cheap_offset_k", 0.4)
    config.set_option("price_expensive_offset_k", 0.4)
    prices = [0.9] + [0.2] * 23
    kw = dict(tolerance_pct=0.0, min_run_hours=0)
    assert _pauses(_plan(prices, **kw)["heat_kw"])[0] == (0, 1)
    r = _plan(prices, min_pause_hours=3, **kw)["heat_kw"]
    assert r[0] >= 0.05 or max(r[:3]) < 0.05
    stands = _plan(prices, running=False, min_pause_hours=3, **kw)["heat_kw"]
    assert stands[0] < 0.05 <= stands[1]                             # the pause began before: no new wait


def test_hot_water_may_interrupt_a_pause():
    occ = [0.0] * H
    occ[1] = 0.8
    r = _plan([0.3] * H, min_pause_hours=3, dhw={"fixed_occ": occ})
    assert r["status"] in ("ok", "band_violated") and r["solver"] == "milp"


# ------------------------------------------------------------------ degree minutes
def test_the_step_limit_is_free_only_while_the_gm_should_fall():
    est = {"status": "running", "gm_now": -204.0, "gm_start": -200.0}
    out, info = hpdrive.drive(27.0, 2.5, False, supply=29.1, est=est, delivered_kw=2.0, st={}, now=T0,
                              freq_mode="cap", gm_target=-280.0)
    assert hpdrive.gm_pulled_down(info) and out > 29.1
    assert hpdrive.step_limit_free("running", out, 24.1, gm_down=True)
    assert not hpdrive.step_limit_free("running", out, 24.1)
    assert not hpdrive.step_limit_free("running", 24.0, 29.0, gm_down=True)      # down: as before
    _, deep = hpdrive.drive(27.0, 2.5, False, supply=29.1, est=dict(est, gm_now=-299.0), delivered_kw=2.0, st={},
                            now=T0, freq_mode="cap", gm_target=-280.0)
    assert not hpdrive.gm_pulled_down(deep)


@pytest.mark.parametrize("on", [False, True])
def test_the_cycle_raises_the_setpoint_at_once(monkeypatch, on):
    config.set_option("storage_mode", "active")
    config.set_option("hp_gm_no_step_limit", on)
    ft = cycle.FloorTwin(FakeHA(dict(BASE, **{"sensor.supply": 28.0})))
    monkeypatch.setattr(storage, "plan", lambda *a, **k: _fake_plan(2.5))
    monkeypatch.setattr(hpdrive, "drive", lambda raw, *a, **k: (33.0, {
        "phase": "running", "freq_mode": "cap", "gm_push_k": 5.0, "demand_kw": 2.5, "delivered_kw": 2.0}))
    ft.state["last_sent"] = 24.0
    row = ft.run_cycle(T0)
    assert row["C"]["outlet"] == pytest.approx(33.0 if on else 24.0 + config.MAX_STEP_UP_K)
    assert ("gm_direct" in row["C"]["steps"]) is on


@pytest.mark.parametrize("on", [False, True])
def test_heat_wanted_again_during_a_defrost(monkeypatch, on):
    """Owner's log 24 Dec 09:47-10:06: off before the defrost, heat wanted during it."""
    config.set_option("storage_mode", "active")
    config.set_option("defrost_status_entity", "binary_sensor.defrost")
    config.set_option("hp_gm_no_step_limit", on)
    ha = FakeHA(BASE)
    ft = cycle.FloorTwin(ha)
    monkeypatch.setattr(storage, "plan", lambda *a, **k: _fake_plan(0.0))
    ft.run_cycle(T0)
    ha.values["binary_sensor.defrost"] = "on"
    row = ft.run_cycle(T0 + 600)
    off = row["blocking_setpoint"]["outlet"]
    assert row["blocking_setpoint"]["phase"] == "off"
    monkeypatch.setattr(storage, "plan", lambda *a, **k: dict(_fake_plan(2.0), supply_expected=[27.4] + [27.0] * 23))
    bs = ft.run_cycle(T0 + 1200)["blocking_setpoint"]
    if on:
        assert bs["phase"] == "defrost_resume" and bs["outlet"] >= 27.0 > off
    else:
        assert bs["phase"] == "hold_defrost" and bs["outlet"] == pytest.approx(off)
