"""0.37.0: degree minutes steered during hot water, compressor preheat, stable start."""

from collections import defaultdict
from datetime import datetime

import numpy as np
import pytest

from floortwin import config, cycle, dhw, dhw_calib, fireplace, storage
from floortwin import loadforecast as lf
from floortwin import model as tn

from .fake_ha import BASE, FakeHA


@pytest.fixture(autouse=True)
def dhw_options():
    config.set_option("dhw_plan_enabled", True)
    config.set_option("dhw_load_temp_entity", "sensor.bt6")
    config.set_option("dhw_top_temp_entity", "sensor.bt7")
    config.set_option("dhw_window_start", "06:00")
    config.set_option("dhw_window_end", "18:00")


def _t(h, m=0, day=3):
    return datetime(2026, 12, day, h, m).astimezone().timestamp()


def _fake_plan(heat):
    heat = list(heat) + [heat[-1]] * (24 - len(heat))
    base = {"status": "ok", "hours": 24, "solve_ms": 1.0, "heat_kw": heat, "heat_grid_kw": heat,
            "heat_pv_kw": [0.0] * 24, "el_grid_kwh": [0.4] * 24, "el_pv_kwh": [0.0] * 24, "price": [0.3] * 24,
            "pv_surplus_kw": [0.0] * 24, "cop": [4.6] * 24, "supply": [26.0] * 24,
            "room_end_of_hour": [22.3] * 24, "screed_end_of_hour": [24.5] * 24, "baseline_heat_kw": [2.0] * 24,
            "baseline_room_end_of_hour": [22.3] * 24, "baseline_screed_end_of_hour": [24.5] * 24,
            "supply_expected": [26.0] * 24, "baseline_supply_expected": [26.0] * 24,
            "min_heat_kw_h": [1.5] * 24, "max_heat_kw_h": [6.0] * 24, "outdoor": [0.0] * 24,
            "plan_cost_eur": 1.0, "baseline_cost_eur": 1.0, "savings_eur": 0.0, "savings_eur_per_day": 0.0,
            "band_violation_kh": 0.0, "heat_changes_kw": 0.0, "baseline_heat_changes_kw": 0.0, "band": {},
            "prices_known_hours": 24}
    return defaultdict(lambda: None, base)


def _gm_ha(t0, gm):
    config.set_option("hp_start_estimate_entity", "sensor.wp_start")
    config.set_option("storage_mode", "active")
    ha = FakeHA(dict(BASE, **{"sensor.bt6": 40.0, "sensor.bt7": 46.0, "binary_sensor.dhw": "on",
                              "sensor.supply": 23.0}))
    orig = ha.get_all_states

    def states():
        s = orig()
        s["sensor.wp_start"] = {"state": "0", "attributes": {"status": "waiting", "gm_now": gm[0], "gm_start": -200,
                                                             "supply_actual_c": 23.0}}
        return s
    ha.get_all_states = states
    ft = cycle.FloorTwin(ha)
    ft.observer.state.update(t=t0 - 600, x=[22.3, 24.5, 0.0], P=[[4e-4, 0, 0], [0, 0.05, 0], [0, 0, 1e-4]])
    return ha, ft


def test_gm_target_is_just_below_gm_start_and_above_the_floor():
    assert cycle.FloorTwin.gm_target(-200) == {"target": -220.0, "floor": -350.0}
    config.set_option("hp_gm_aux_start_difference", 60)
    assert cycle.FloorTwin.gm_target(-200)["target"] == -210.0        # floor −260 + 50


def test_gm_is_steered_during_hot_water_and_the_heat_pump_goes_on_heating(monkeypatch):
    """NIBE-like: the GM integrate (setpoint − supply) per minute, capped at +100 and the floor."""
    gm = [100.0]
    t0 = _t(10)
    ha, ft = _gm_ha(t0, gm)
    monkeypatch.setattr(storage, "plan", lambda *a, **k: _fake_plan([0.3, 2.0]))
    trace = []
    for k in range(6):
        row = ft.run_cycle(t0 + 600 * k)
        bs = row["blocking_setpoint"]
        assert bs["phase"] == "gm_steer" and bs["demand_source"] == "storage_after_dhw"
        trace.append(gm[0])
        gm[0] = float(np.clip(gm[0] - (bs["outlet"] - 23.0) * 10.0, -350.0, 100.0))
    assert trace[0] == 100.0 and row["blocking_setpoint"]["target"] == -220.0
    assert -260.0 <= gm[0] <= -190.0                         # negative near gm_start at the end of the charge
    assert ha.written["sensor.floortwin_outlet"][1]["gm_target"] == -220.0


def test_no_heat_after_hot_water_lets_the_gm_rise(monkeypatch):
    gm = [-150.0]
    t0 = _t(10)
    ha, ft = _gm_ha(t0, gm)
    monkeypatch.setattr(storage, "plan", lambda *a, **k: _fake_plan([0.0, 0.0, 0.0, 2.0]))
    row = ft.run_cycle(t0)
    assert row["blocking_setpoint"]["phase"] == "off"


def test_without_gm_sensor_the_supply_is_held(monkeypatch):
    gm = [100.0]
    t0 = _t(10)
    ha, ft = _gm_ha(t0, gm)
    config.set_option("hp_start_estimate_entity", "")
    monkeypatch.setattr(storage, "plan", lambda *a, **k: _fake_plan([2.0]))
    row = ft.run_cycle(t0)
    assert row["blocking_setpoint"]["phase"] == "gm_neutral" and row["blocking_setpoint"]["raw"] == pytest.approx(23.0)


# -- compressor preheat -------------------------------------------------------------------
def test_track_learns_the_preheat_and_the_rate_without_it():
    config.set_option("hp_compressor_frequency_entity", "sensor.cpr_hz")
    st = {}
    for d in range(3):
        t = _t(10, day=10 + d)
        dhw.track(st, t - 3600, False, 40.0, 0.0, freq=40.0)              # ran before, stopped
        dhw.track(st, t - 1800, False, 40.0, 0.0, freq=0.0)
        assert dhw.track(st, t, True, 40.0, 0.0, freq=0.0) == "start"
        assert st["run"]["cold"] is True and st["run"]["off_h"] == pytest.approx(1.0, abs=0.01)
        dhw.track(st, t + 600, True, 40.0, 0.0, freq=0.0)
        dhw.track(st, t + 2100, True, 40.5, 0.0, freq=30.0)                # compressor on after 35 min
        st["charges"] = st.get("charges") or []
        dhw.track(st, t + 2100 + 3600, False, 52.0, 0.0, freq=30.0)
        st["charges"][-1]["heat_kwh"] = 6.0
    c = st["charges"][-1]
    assert c["cold"] is True and c["preheat_h"] == pytest.approx(35 / 60, abs=0.01)
    assert dhw.preheat_at(st, 0.0) == pytest.approx(35 / 60, abs=0.01)
    assert dhw.rate_at(st, 0.0) == pytest.approx(6.0, abs=0.05)             # 6 kWh in the 1 h of charging
    assert dhw.learned(st, 0.0)["preheat_min"] == 35
    config.set_option("hp_compressor_frequency_entity", "")
    assert dhw.preheat_at(st, 0.0) == 0.0


def test_calibration_finds_the_preheat_from_the_frequency_history():
    a = _t(10)
    cpr = [(a - 7200, 40.0), (a - 3600, 0.0), (a + 1800, 35.0), (a + 5400, 0.0)]
    assert dhw_calib.preheat(cpr, a, a + 5400) == {"cold": True, "preheat_h": 0.5, "off_h": 1.0}
    assert dhw_calib.preheat([(a - 60, 40.0)], a, a + 3600) == {"cold": False, "preheat_h": 0.0}
    res = dhw_calib.evaluate({"dhw": [(a, 1.0), (a + 5400, 0.0)], "cpr": cpr}, a - 86400, a + 86400)
    assert res["charges"][0]["preheat_h"] == 0.5


def test_candidates_on_clock_hours_with_warm_and_cold_variants_and_kept_start():
    config.set_option("hp_compressor_frequency_entity", "sensor.cpr_hz")
    st = {"choice": {"start": _t(12)}}
    now = _t(9, 40)
    dem = dhw.demand(st, now, 40.0, 46.0)
    prep = dhw.prepare(st, now, dem, [0.0] * 24, 24, False, 40.0)
    cold = [c for c in prep["candidates"] if c["variant"] == "cold"]
    warm = [c for c in prep["candidates"] if c["variant"] == "warm"]
    assert len(cold) == len(warm)
    # 0.39.0: quarter hours in the next 4 h (09:40, 10:00, 10:15, 10:30, …), full hours beyond
    assert [round(c["start_h"], 3) for c in cold[:4]] == [0.0, round(20 / 60, 3), round(35 / 60, 3), round(50 / 60, 3)]
    beyond = [round(c["start_h"] * 60) for c in cold if c["start_h"] > dhw.QUARTER_START_H + 0.01]
    assert beyond and all((m + 40) % 60 == 0 for m in beyond)                       # 14:00, 15:00, …
    c = cold[0]
    assert c["preheat_h"] == pytest.approx(dhw.preheat_prior(0.0)) == pytest.approx(0.75)
    assert c["duration_h"] == pytest.approx(c["charge_h"] + 0.75)
    assert sum(c["heat_occ"]) == pytest.approx(c["charge_h"], abs=2e-3)
    assert sum(c["occ"]) == pytest.approx(c["charge_h"] + 0.75, abs=2e-3) and sum(warm[0]["occ"]) < sum(c["occ"])
    kept = [c for c in prep["candidates"] if c.get("kept")]
    assert len(kept) == 2 and all(abs(c["start_h"] - 140 / 60) < 1e-3 for c in kept)       # 12:00 both variants


def test_running_charge_still_preheating_lasts_longer():
    config.set_option("hp_compressor_frequency_entity", "sensor.cpr_hz")
    st = {}
    now = _t(9, 40)
    dhw.track(st, now, True, 36.0, 0.0, freq=0.0)
    dem = dhw.demand(st, now + 600, 36.0, 44.0)
    prep = dhw.prepare(st, now + 600, dem, [0.0] * 24, 24, True, 36.0)
    charge = dhw.heat_needed(st, 36.0) / dhw.rate_at(st, 0.0)
    assert prep["preheating"] and prep["remaining_h"] == pytest.approx(charge + 35 / 60, abs=0.01)   # 45 − 10 min
    assert prep["fixed_heat_occ"][0] < prep["fixed_occ"][0]
    dhw.track(st, now + 1200, True, 36.0, 0.0, freq=30.0)
    prep = dhw.prepare(st, now + 1200, dem, [0.0] * 24, 24, True, 36.0)
    assert not prep["preheating"] and prep["remaining_h"] == pytest.approx(charge, abs=0.01)


P = tn.TwoNodeParams()


def _plan(prices, dhw_in, running=False, **kw):
    H = len(prices)
    n = H * 6
    ss = tn.steady_state(P, 22.3, 0.0, P.q0)
    ta, gain = np.full(n, 0.0), np.full(n, P.q0)
    base = lf.simulate_heat(P, 22.3, ss["slab"], ta, gain, 22.3)
    return storage.plan(P, room=22.3, screed=ss["slab"], ta=ta, gain=gain, target=22.3, prices=prices,
                        pv_surplus_kw=[0.0] * H, cop=[3.5] * H, baseline_heat=base, dhw=dhw_in,
                        running_now=running, **kw)


def _variants(H, s, dur=1.0, pre=0.5, kept=False):
    occ = dhw.occupancy(s, dur, H)
    occ_c, heat_c = dhw.occupancy(s, pre + dur, H), dhw.occupancy(s + pre, dur, H)
    extra = {"kept": True} if kept else {}
    return [dict(start_h=s, variant="warm", duration_h=dur, charge_h=dur, occ=occ, heat_occ=occ,
                 el_kwh=[o * 1.6 for o in occ], heat_kwh=5.0, preheat_h=0.0, **extra),
            dict(start_h=s, variant="cold", duration_h=pre + dur, charge_h=dur, occ=occ_c, heat_occ=heat_c,
                 el_kwh=[o * 1.6 for o in heat_c], heat_kwh=5.0, preheat_h=pre, **extra)]


def test_plan_charge_from_standstill_preheats_and_from_a_run_does_not():
    H = 24
    r = _plan([0.30] * H, {"fixed_occ": [0.0] * H, "candidates": _variants(H, 0)}, running=False)
    assert r["dhw_from_standstill"] and r["dhw_preheat_h"] == 0.5
    assert r["dhw_occ"][0] == pytest.approx(1.0) and r["dhw_occ"][1] == pytest.approx(0.5)
    assert r["dhw_heat_kw"][0] == pytest.approx(2.5) and r["dhw_heat_kw"][1] == pytest.approx(2.5)
    r = _plan([0.30] * H, {"fixed_occ": [0.0] * H, "candidates": _variants(H, 0)}, running=True)
    assert not r["dhw_from_standstill"] and r["dhw_preheat_h"] == 0.0 and r["dhw_occ"][1] == 0.0


def test_plan_keeps_the_start_chosen_before_unless_clearly_cheaper():
    H = 24
    prices = [0.30] * H
    prices[3] = 0.29                                     # 1 ct cheaper for 1.6 kWh: not worth a change
    free = [dict(c, variant=None) for c in [_variants(H, 3)[0], _variants(H, 5)[0]]]
    assert _plan(prices, {"fixed_occ": [0.0] * H, "candidates": free}, running=True)["dhw_start_h"] == 3
    cands = [dict(c, variant=None) for c in [_variants(H, 3)[0], _variants(H, 5, kept=True)[0]]]
    r = _plan(prices, {"fixed_occ": [0.0] * H, "candidates": cands}, running=True)
    assert r["dhw_start_h"] == 5
    prices[5] = 0.40                                     # the kept start 16 ct dearer: moves
    r = _plan(prices, {"fixed_occ": [0.0] * H, "candidates": cands}, running=True)
    assert r["dhw_start_h"] == 3


def test_planning_reserve_lifts_the_lower_band():
    H = 24
    r = _plan([0.30] * H, None)
    assert r["band"]["reserve_k"] == 0.05 and r["band"]["low_planned"] == pytest.approx(r["band"]["low"] + 0.05)
    r = _plan([0.30] * H, None, band={"expensive_k": 0.02})
    assert r["band"]["reserve_k"] == 0.02                # never more than the expensive offset


# -- go confirmation ----------------------------------------------------------------
def _ft(t0):
    ha = FakeHA(dict(BASE, **{"sensor.bt6": 36.0, "sensor.bt7": 44.0}))
    ft = cycle.FloorTwin(ha)
    ft.observer.state.update(t=t0 - 600, x=[22.3, 24.5, 0.0], P=[[4e-4, 0, 0], [0, 0.05, 0], [0, 0, 1e-4]])
    return ha, ft


def test_go_needs_a_second_cycle_with_start_now(monkeypatch):
    config.set_option("storage_mode", "off")
    t0 = _t(6, 5)
    ha, ft = _ft(t0)
    monkeypatch.setattr(dhw, "cheapest", lambda prep, *a, **k: 0)          # always "now"
    row = ft.run_cycle(t0)
    assert row["dhw_hold"] == "confirm" and not ft.state["dhw"].get("go")
    assert row["dhw"]["hold"] == "confirm" and row["dhw_candidates"]
    row = ft.run_cycle(t0 + 600)
    assert row["dhw"]["event"] == "go" and ft.state["dhw"]["go"]


def test_an_arrived_start_goes_although_the_room_is_below_the_band(monkeypatch):
    """0.96.1: the charge does not wait for the room – offline (22.12.2026) starts 1–6 h later changed
    the violation by 0.01 K·h; the plan weighs the band until the start is locked."""
    config.set_option("storage_mode", "active")
    t0 = _t(9, 40)
    ha, ft = _ft(t0)
    seen = []

    def fake(p, dhw=None, **kw):
        seen.append([c["start_h"] for c in dhw["candidates"]])
        return dict(_fake_plan([0.0, 2.0]), status="band_violated", band_violation_kh=0.3, dhw_index=0)
    monkeypatch.setattr(storage, "plan", fake)
    ft.state["dhw"] = {"choice": {"start": t0, "at": t0 - 600}}
    row = ft.run_cycle(t0)
    assert row["dhw"]["source"] == "storage_plan" and row["dhw"]["event"] == "go"
    assert seen and all(set(c) == {0.0} for c in seen)                    # locked: no later start
    assert row["dhw"]["hold"] is None


def test_fireplace_grid_reaches_56():
    assert max(fireplace.T0_GRID) == 56.0


def test_fallback_starts_without_preheat_while_the_compressor_runs():
    """0.39.1: a charge during a heating run starts at once – also when the plan does not choose."""
    config.set_option("hp_compressor_frequency_entity", "sensor.cpr_hz")
    st = {}
    now = _t(9, 40)
    dem = dhw.demand(st, now, 40.0, 46.0)
    flat = [0.30] * 24
    run = dhw.prepare(st, now, dem, [0.0] * 24, 24, False, 40.0, running=True)
    c = run["candidates"][dhw.cheapest(run, flat, [0.0] * 24)]
    assert c["start_h"] == 0.0 and c["variant"] == "warm" and c["preheat_h"] == 0.0
    assert c["duration_h"] == pytest.approx(c["charge_h"])
    top = dhw.ranked(run, flat, [0.0] * 24, now)
    assert top and all(r["eur"] > 0 for r in top)
    off = dhw.prepare(st, now, dem, [0.0] * 24, 24, False, 40.0, running=False)
    c = off["candidates"][dhw.cheapest(off, flat, [0.0] * 24)]
    assert c["variant"] == "cold" and c["preheat_h"] > 0
    assert not any(x.get("warm_now") for x in off["candidates"])


def test_a_later_charge_after_heating_is_no_cold_start():
    """0.141.0: with controller C every later start paid a cold start although the heat pump would be running; "now" nearly always won."""
    config.set_option("hp_compressor_frequency_entity", "sensor.cpr_hz")
    st = {}
    now = _t(9, 40)
    run = dhw.prepare(st, now, dhw.demand(st, now, 40.0, 46.0), [0.0] * 24, 24, False, 40.0, running=True)
    assert max(c["start_h"] for c in run["candidates"]) > 3.0
    prices = [0.30, 0.30, 0.30] + [0.27] * 21                              # a little cheaper from the fourth hour on
    surplus = [0.0] * 24

    def pick(**kw):
        return run["candidates"][dhw.cheapest(run, prices, surplus, **kw)]

    assert pick()["start_h"] == 0.0 == pick(runs=[False] * 24)["start_h"]     # not known or standing: as before
    later = pick(runs=[True] * 24)
    assert later["start_h"] >= 2.5 and later["variant"] == "warm"
    assert pick(runs=[True, False])["start_h"] == 0.0                        # a short list
    flat = run["candidates"][dhw.cheapest(run, [0.30] * 24, surplus, runs=[True] * 24)]
    assert flat["start_h"] == 0.0                                            # the same everywhere: no reason to wait


def test_the_forecast_of_controller_c_tells_when_it_heats():
    ft = cycle.FloorTwin(FakeHA())
    now = _t(9, 40)
    assert ft._c_runs(now) is None
    ft.state["c_runs"] = {"t": now - 600.0, "on": [1, 0, 1]}
    assert ft._c_runs(now) == [True, False, True] and ft._c_runs(now + 3000.0) == [False, True]
    assert ft._c_runs(now + 2 * 3600.0) is None
