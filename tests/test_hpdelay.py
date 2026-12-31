"""0.131.0: start delay, warm-up and run-on (``hp_delay_in_plan``), calmer controller C (``cascade_calm``)."""

import numpy as np
import pytest

from floortwin import cforecast, config, controller, cycle, development, heatwindow, hpdelay, hpsim, storage
from floortwin import model as tn

from .fake_ha import BASE, FakeHA

P = tn.TwoNodeParams()
T0 = 1_796_000_000.0


def _est(gm, start=-200.0):
    return {"gm_now": gm, "gm_start": start, "gm_stop": 0.0}


# -- learning -------------------------------------------------------------------------------
def test_warm_up_is_the_time_from_the_start_value_to_the_first_frequency():
    st = {}
    for k in range(3):
        t = T0 + k * 86400
        for m in range(40):
            hpdelay.observe(st, t + 60 * m, 0.0 if m < 32 else 30.0, _est(-100.0 - 5.0 * m))     # −200 at minute 20
    assert [r["min"] for r in st["warm"]] == [12.0, 12.0, 12.0]
    assert hpdelay.warm_up_min(st) == 12.0 and hpdelay.warm_up_min({}) == hpdelay.WARM_UP_MIN


def test_run_on_is_learned_and_corrects_the_computed_one():
    st = {}
    est = _est(-290.0)
    raw = hpdelay.raw_run_on_min(est, 27.5, 21.0)
    assert raw == pytest.approx(44.6, abs=0.1)
    for k in range(3):
        t = T0 + k * 86400
        hpdelay.observe(st, t - 60, 30.0, est)
        hpdelay.decided(st, t, "stopping", raw)
        for m in range(60):
            hpdelay.observe(st, t + 60 * m, 30.0 if m < 49 else 0.0, _est(-290.0 + 6 * m))
        hpdelay.decided(st, t + 3600, "running", None)
    assert [r["min"] for r in st["runon"]] == [49.0] * 3 and st["pause_since"] is None
    assert hpdelay.run_on_h(st, est, 27.5, 21.0) == pytest.approx(49 / 60, abs=0.01)
    assert hpdelay.run_on_h({}, None, None, 21.0) == pytest.approx(0.75)


def test_hot_water_a_defrost_or_a_restart_teach_nothing():
    for kw in ({"blocked": True}, {"gap": 7200}):
        st = {}
        hpdelay.observe(st, T0, 30.0, _est(-290.0))
        hpdelay.decided(st, T0, "stopping", 40.0)
        gap = kw.pop("gap", 60)
        hpdelay.observe(st, T0 + gap, 30.0, _est(-200.0), **kw)
        hpdelay.observe(st, T0 + gap + 60, 0.0, _est(5.0))
        assert not st.get("runon")


def test_start_delay_shrinks_while_the_start_is_under_way():
    full = hpdelay.start_h({}, T0, _est(50.0), 26.0, 27.0)
    later = hpdelay.start_h({}, T0, _est(-100.0), 26.0, 27.0, waited_min=30.0)
    crossed = hpdelay.start_h({"cross_at": T0 - 300}, T0, _est(-210.0), 26.0, 27.0)
    assert full == pytest.approx((45 + 10) / 60, abs=0.01) and full > later > crossed == pytest.approx(5 / 60, abs=0.01)
    none = hpdelay.for_plan({}, T0, running=True, est=_est(-290.0), supply=27.5, screed=24.0, setpoint=27.0, waited_min=0.0, dhw=True)
    assert none == {"start_delay_h": 0.0, "runon_h": 0.0, "runon_later_h": 0.75, "pause_left_h": 0.0}


# -- the storage plan ---------------------------------------------------------------------------
def _plan(**kw):
    H = 24
    n = H * storage.STEPS_PER_H
    a = dict(room=22.0, screed=24.0, ta=np.full(n, 2.0), gain=np.full(n, 0.2), target=22.0, prices=[0.30] * H,
             pv_surplus_kw=[0.0] * H, cop=[3.5] * H, baseline_heat=np.full(n, 2.5), running_now=False)
    a.update(kw)
    return storage.plan(P, **a)


def test_the_plan_without_delays_is_unchanged():
    a, b = _plan(running_now=True), _plan(running_now=True, start_delay_h=0.9, runon_h=0.0, pause_left_h=0.0)
    assert a["heat_kw"] == b["heat_kw"] and "start_now" not in a and "runon_kwh" not in a


def test_a_start_gives_no_heat_before_the_delay_is_over():
    kw = dict(room=21.4, screed=22.8, start_hold=True)
    now, late = _plan(**kw), _plan(**kw, start_delay_h=0.9)
    top = max(late["max_heat_kw_h"])
    assert late["status"] in ("ok", "band_violated") and late["start_now"] and late["start_delay_occ0"] == 0.9
    assert late["heat_kw"][0] <= 0.1 * top + 1e-6 < now["heat_kw"][0]
    assert late["heat_kw"][1] >= late["min_heat_kw_h"][1] - 1e-6 and late["soft_start_relaxed"] is False
    assert late["room_end_of_hour"][0] <= now["room_end_of_hour"][0]
    assert not late.get("dhw_occ")                                       # it is no hot water
    long = _plan(**kw, start_delay_h=1.0)
    assert long["heat_kw"][0] == 0.0 and long["start_now"]


def test_a_stop_brings_the_run_on():
    kw = dict(room=22.9, screed=26.5, running_now=True, gain=np.full(24 * storage.STEPS_PER_H, 1.5), baseline_heat=np.zeros(24 * storage.STEPS_PER_H))
    plain, tail = _plan(**kw), _plan(**kw, runon_h=0.75)
    assert plain["heat_kw"][0] == tail["heat_kw"][0] == 0.0
    assert tail["runon_kwh"] == pytest.approx(0.75 * tail["min_heat_kw_h"][0], abs=0.01)
    assert tail["screed_end_of_hour"][0] > plain["screed_end_of_hour"][0]
    assert tail["el_grid_kwh"][0] == pytest.approx(tail["runon_kwh"] / tail["cop"][0], rel=0.1)
    on = _plan(room=21.5, screed=23.0, running_now=True, runon_h=0.75)
    assert on["heat_kw"][0] > 0 and on["runon_kwh"] == 0.0
    later = _plan(**dict(kw, room=22.3, screed=25.0, gain=np.full(24 * storage.STEPS_PER_H, 0.9), baseline_heat=np.full(24 * storage.STEPS_PER_H, 0.4)), runon_h=0.75, runon_later_h=0.75)
    q = [1.0] + later["heat_kw"]
    for h in range(24):                                                  # every pause begins with the run-on, not only one now
        begins = q[h] >= cycle.PLAN_OFF_KW > q[h + 1]
        assert later["runon_kw"][h] == pytest.approx(0.75 * later["min_heat_kw_h"][h] if begins else 0.0, abs=0.02)


def test_the_run_on_ends_the_heating_earlier():
    """The heat that is still needed is less than the run-on brings: stop now, not in an hour."""
    n = 24 * storage.STEPS_PER_H
    stops = []
    for tail in (0.0, 0.9):
        for screed in np.arange(25.0, 27.6, 0.1):
            r = _plan(room=22.0, screed=float(screed), running_now=True, gain=np.full(n, 0.9), baseline_heat=np.full(n, 0.6), runon_h=tail, runon_later_h=tail)
            if r["heat_kw"][0] < cycle.PLAN_OFF_KW:
                break
        stops.append(float(screed))
    assert stops[1] <= stops[0]


def test_a_decided_pause_stays_unless_the_room_gets_too_cold():
    n = 24 * storage.STEPS_PER_H
    kw = dict(room=22.1, screed=24.6, running_now=True, gain=np.full(n, 0.3), prices=[0.28] * 2 + [0.30] * 22)
    free, kept = _plan(**kw), _plan(**kw, pause_left_h=2.5)
    assert free["heat_kw"][0] > 0
    assert kept["heat_kw"][:3] == [0.0] * 3 and not kept["pause_ended_early"]
    cold = _plan(room=21.3, screed=22.0, running_now=True, band={"expensive_k": 0.3}, pause_left_h=2.5)
    assert cold["heat_kw"][0] > 0 and cold["pause_ended_early"]


def test_a_charge_may_still_start_in_the_first_hour():
    occ = [0.9] + [0.0] * 23
    cand = [{"start_h": 0.0, "duration_h": 0.9, "charge_h": 0.9, "occ": occ, "heat_occ": occ, "el_kwh": [1.8] + [0.0] * 23, "heat_kwh": 5.0, "variant": "cold"}]
    r = _plan(dhw={"candidates": cand}, start_delay_h=0.8)
    assert r["status"] in ("ok", "band_violated") and r["dhw_index"] == 0


# -- emulator, forecast, heating window ------------------------------------------------------------
def test_the_emulator_warms_up_before_it_heats():
    def first(warm):
        hp = hpsim.HeatPump(25.0, running=False, gm={"start": -200.0, "stop": 0.0, "aux": 100.0}, now=-190.0, warm_min=warm)
        return next(m for m in range(60) if hp.minutes(1, 35.0, 24.7, 0.9, 2.0, 6.0, 3.0) > 0)
    assert first(10.0) == first(0.0) + 10


def test_the_smallest_heat_of_the_forecast_follows_the_own_windows():
    st = {}
    assert heatwindow.net_kw(st, T0, 12.0, 30.0, 2.2, 1.9) == 2.2                     # no defrosts there
    few = heatwindow.net_kw(st, T0, 4.0, 30.0, 2.2, 1.9)
    st["window"] = {"log": [{"start": T0 - 9000, "end": T0 - 60 * k, "ended_by": "pause", "minutes": 200.0, "full": False, "temp": 4.0,
                             "rh": None, "hz": 30.0, "miss_kwh": 0.0, "carry_kwh": 0.0} for k in range(1, 13)]}
    own = heatwindow.net_kw(st, T0, 4.0, 30.0, 2.2, 1.9)
    assert 1.9 <= few < own <= 2.2
    usual = np.full(4, 1.9)
    assert cforecast.min_heat(np.full(4, 4.0), usual, st, T0) is usual                 # no compressor profile


def test_the_run_on_is_shown_beside_the_window_account():
    st = {}
    kw = dict(freq=30.0, power_kw=2.1, temp=4.0, phase="settled")
    for m in range(60):
        heatwindow.minute(st, T0 + 60 * m, net_kw=2.0, **kw)
    miss = st["window"]["cur"]["miss"]
    for m in range(60, 105):
        heatwindow.minute(st, T0 + 60 * m, net_kw=0.0, **kw)
    heatwindow.minute(st, T0 + 60 * 105, net_kw=0.0, **dict(kw, freq=0.0, power_kw=0.0, phase="off"))
    w = heatwindow.windows(st)[-1]
    assert w["runon_kwh"] == pytest.approx(45 * 2.1 / 60, abs=0.05) and w["runon_min"] == 45
    assert w["miss_kwh"] == round(miss, 2)
    st = {}
    for m in range(60):                                                                 # the stop is taken back
        heatwindow.minute(st, T0 + 60 * m, net_kw=0.0 if 20 < m < 30 else 2.0, **kw)
    assert "runon" not in st["window"]["cur"]


# -- controller C ------------------------------------------------------------------------------------
def test_a_pause_of_controller_c_lasts_unless_the_room_is_cold_or_hot_water_is_due():
    def run(room, boost=0.0, hours=1.0):
        st = {}
        controller.calm_pause(P, {"off": True, "power_kw": 0.0}, st, T0, 22.2, 22.0, 24.0)
        return controller.calm_pause(P, {"off": False, "power_kw": 1.0, "outlet_raw": 26.0}, st, T0 + 3600 * hours, room, 22.0, 24.0, boost), st
    assert run(22.1)[0]["off"] is False                                                # switched off: as before
    config.set_option("cascade_calm", True)
    c, st = run(22.1)
    assert c["off"] and c["power_kw"] == 0.0 and c["power_wanted_kw"] == 1.0 and st["pause_since"] == T0 and c["outlet_raw"] < 24.0
    for kw in ({"room": 21.9}, {"room": 22.1, "boost": 0.3}, {"room": 22.1, "hours": 3.0}):
        c, st = run(**kw)
        assert not c["off"] and st["pause_since"] is None


def _run(mode, on, hours=3.0):
    config.set_option("mode", "active")
    config.set_option("storage_mode", mode)
    config.set_option("hp_compressor_frequency_entity", "sensor.hz")
    for o in ("hp_delay_in_plan", "cascade_calm"):
        config.set_option(o, on)
    ha = FakeHA(dict(BASE, **{"sensor.hz": 0.0}))
    ft = cycle.FloorTwin(ha)
    ft.observer.state.update(t=T0 - 600, x=[22.3, 24.5, 0.0], P=[[4e-4, 0, 0], [0, 0.05, 0], [0, 0, 1e-4]])
    return ha, ft, [ft.run_cycle(T0 + 600 * k) for k in range(int(hours * 6))]


@pytest.mark.parametrize("mode", ["active", "shadow", "off"])
def test_both_modes(mode):
    """Off: the plan and controller C as before, the delays only in the log.  On: counted by whoever heats."""
    _, _, off = _run(mode, False, 0.5)
    _, ft, on = _run(mode, True, 0.5)
    source = "storage" if mode == "active" else "C"
    assert off[-1]["C"]["source"] == on[-1]["C"]["source"] == source
    if mode != "off":
        assert off[-1]["hp_delay"]["used"] is False and on[-1]["hp_delay"]["used"] is True
        assert off[-1]["hp_delay"]["start_delay_h"] + off[-1]["hp_delay"]["runon_h"] > 0
        assert "start_delay_h" not in off[-1]["storage"] and "runon_kw" not in off[-1]["storage"]
    if source == "C":
        assert {"raw_kw", "calm_kw"} <= set(off[-1]["C"]["calm"])
        assert off[-1]["C"]["power_kw"] == pytest.approx(off[-1]["C"]["calm"]["raw_kw"], abs=0.01)
        assert on[-1]["C"].get("pause_held_min") or on[-1]["C"]["power_kw"] == pytest.approx(on[-1]["C"]["calm"]["calm_kw"], abs=0.01)
        assert on[-1]["c_forecast"]["heat_kw"]
    else:
        assert "calm" not in off[-1]["C"] and ft.ctrl["pause_since"] is None


def test_the_cards_show_results_while_switched_off(monkeypatch):
    from floortwin import state
    st = {"hp_delay": {"warm": [{"at": T0, "min": 12.0}], "runon": [{"at": T0, "min": 45.0, "calc": 41.0}]}}
    config.set_option("hp_compressor_frequency_entity", "sensor.hz")
    monkeypatch.setattr(state, "load", lambda *a, **k: st)
    r = development.delay_results()
    assert r["rows"][0][1:] == ["45 min", "41 min"]
    monkeypatch.setitem(development._CALM, "at", 9e12)
    monkeypatch.setitem(development._CALM, "rows", [(T0 + 600 * k, 1.0 + 0.5 * (k % 2), 1.0 + 0.1 * (k % 2), k == 3) for k in range(12)])
    r = development.calm_results()
    assert r["rows"][0][1:] != r["rows"][0][:0] and len(r["rows"]) == 2 and "0" in r["rows"][0][1]
