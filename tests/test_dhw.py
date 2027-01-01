"""Hot water in the plan (0.33.0): demand, learning, candidates, go output, storage plan, cycle."""

from datetime import datetime, timedelta, timezone

import numpy as np
import pytest

from floortwin import config, cycle, dhw, storage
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
    """Epoch of 2026-12-<day> h:m local time."""
    return datetime(2026, 12, day, h, m).astimezone().timestamp()


def test_demand_mandatory_warm_extra_and_tomorrow():
    st = {}
    d = dhw.demand(st, _t(9), 36.0, 50.0)
    assert d["kind"] == "mandatory" and d["heat_kwh"] == pytest.approx(400 * 1.163 * 9 / 1000, abs=0.01)
    assert dhw.demand({}, _t(9), 44.8, 50.0)["kind"] is None                   # tank warm: nothing due
    st["days"] = {"2026-12-03": {"charges": 1, "mandatory_done": True, "extra_done": False}}
    assert dhw.demand(st, _t(15), 38.0, 44.0)["kind"] is None                   # top still warm
    assert dhw.demand(st, _t(15), 38.0, 41.0)["kind"] == "extra"
    late = dhw.demand(st, _t(19), 38.0, 41.0)                                  # after the window
    assert late["kind"] == "mandatory" and late["day"] == "2026-12-04"


def test_track_counts_charges_and_learns_rate_cop_volume():
    st = {}

    class HA:
        def __init__(self, heat_w, el_w):
            self.heat_w, self.el_w = heat_w, el_w

        def get_history_bulk(self, ids, start, end, timeout=0):
            s = start.isoformat()
            return [[{"entity_id": "sensor.pth", "state": str(self.heat_w), "last_changed": s}],
                    [{"entity_id": "sensor.pel", "state": str(self.el_w), "last_changed": s}]]

    config.set_option("power_consumption_entity", "sensor.pel")
    for k, (ta, rise) in enumerate(((0.0, 10.0), (1.0, 9.0), (-1.0, 11.0))):
        t0 = _t(9, day=10 + k)
        assert dhw.track(st, t0, True, 35.0, ta) == "start"
        assert dhw.track(st, t0 + 3600, False, 35.0 + rise, ta, ha=HA(4000.0, 1600.0)) == "end"
    assert dhw.rate_at(st, 0.0) == pytest.approx(4.0, abs=0.01)
    assert dhw.cop_at(st, 0.0) == pytest.approx(2.5, abs=0.01)
    assert dhw.volume_l(st) == pytest.approx(4000 / (1.163 * 10), rel=0.02)          # 344 l from the data
    assert st["days"]["2026-12-10"] == {"charges": 1, "mandatory_done": True, "extra_done": False}
    t0 = _t(9, day=20)
    dhw.track(st, t0, True, 40.0, 0.0)
    dhw.track(st, t0 + 120, False, 40.5, 0.0)                                     # 2 min: no charge
    assert dhw.day_state(st, "2026-12-20")["charges"] == 0


def test_candidates_inside_the_window_and_forced_when_time_is_short():
    st = {}
    dem = dhw.demand(st, _t(5, 30), 36.0, 50.0)
    prep = dhw.prepare(st, _t(5, 30), dem, [0.0] * 24, 24, False, 36.0)
    starts = [c["start_h"] for c in prep["candidates"]]
    assert starts[0] == pytest.approx(0.5) and starts[-1] + prep["candidates"][-1]["duration_h"] <= 12.5 + 1e-6
    c0 = prep["candidates"][0]
    assert c0["duration_h"] == pytest.approx(dem["heat_kwh"] / dhw.DEFAULT_RATE_KW, abs=0.01)
    assert sum(c0["occ"]) == pytest.approx(c0["duration_h"], abs=1e-3)
    assert sum(c0["el_kwh"]) == pytest.approx(dem["heat_kwh"] / dhw.cop_at(st, 0.0), abs=0.01)
    dem = dhw.demand(st, _t(17, 30), 36.0, 50.0)                                   # 30 min left
    prep = dhw.prepare(st, _t(17, 30), dem, [0.0] * 24, 24, False, 36.0)
    assert [c["start_h"] for c in prep["candidates"]] == [0.0]                     # go now


def test_go_holds_45_min_then_no_demand_but_extra_still_possible():
    st = {}
    dem = dhw.demand(st, _t(10), 36.0, 45.0)
    assert dhw.go_step(st, _t(10), False, True, dem, True) == "go"
    assert dhw.go_step(st, _t(10, 20), False, False, dem, True) is None           # a new plan cannot take it back
    assert st["go"]
    assert dhw.go_step(st, _t(10, 46), False, False, dem, True, 36.0, 45.0) == "no_demand"      # top still warm
    ds = st["days"]["2026-12-03"]
    assert ds["mandatory_done"] and not ds["extra_done"]
    assert dhw.demand(st, _t(11), 36.0, 41.0)["kind"] == "extra"                 # extra charge still allowed


def _vain(st, t0, load=31.0, top=33.0):
    """A go at ``t0`` the heat pump does not answer (0.131.0)."""
    dem = dhw.demand(st, t0, load, top)
    assert dhw.go_step(st, t0, False, True, dem, True, load, top) == "go"
    return dhw.go_step(st, t0 + 46 * 60, False, False, {}, True, load, top)


def _starts(st, now, load=31.0, top=33.0):
    dem = dhw.demand(st, now, load, top)
    return [c["start_h"] for c in dhw.prepare(st, now, dem, [0.0] * 24, 24, False, load)["candidates"]]


@pytest.mark.parametrize("done,manual,kind", [(False, None, "mandatory"), (True, "pending", "manual"), (True, None, "extra")])
def test_a_go_in_vain_with_a_cold_tank_is_planned_again(done, manual, kind):
    st = {"days": {"2026-12-03": {"charges": int(done), "mandatory_done": done, "extra_done": False, "manual": manual}}}
    assert _vain(st, _t(8)) == "retry"
    now = _t(8, 46)
    assert dhw.demand(st, now, 31.0, 33.0)["kind"] == kind and not st.get("go")
    assert min(_starts(st, now)) == pytest.approx(2.0, abs=0.01)                 # not at once
    assert min(_starts(st, now + 5400)) == pytest.approx(0.5, abs=0.01)
    assert _vain(st, _t(11)) == "retry" and st["retry"]["n"] == 2 and st["retry"]["since"] == _t(8)


def test_no_second_charge_when_one_ran_by_hand_meanwhile():
    st = {}
    assert _vain(st, _t(8)) == "retry"
    dhw.track(st, _t(9), True, 31.0, 0.0)
    dhw.track(st, _t(9, 50), False, 44.5, 0.0)
    assert not st["retry"] and dhw.demand(st, _t(9, 50), 44.5, 50.0)["kind"] is None


def test_the_retry_comes_sooner_before_the_window_ends_and_ends_with_it():
    st = {}
    assert _vain(st, _t(14, 44)) == "retry"                                        # until 15:30, window until 18:00
    first = min(_starts(st, _t(15, 30)))
    assert dhw.RETRY_MIN_H <= first < dhw.RETRY_H
    st = {}
    assert _vain(st, _t(17)) == "retry"
    assert _starts(st, _t(17, 46)) == []                                            # no time left today ...
    dem = dhw.demand(st, _t(18, 10), 31.0, 33.0)
    assert dem["day"] == "2026-12-04" and _starts(st, _t(18, 10))                   # ... tomorrow as usual


def test_go_stays_on_until_the_charge_ends():
    st = {}
    dem = dhw.demand(st, _t(10), 36.0, 50.0)
    dhw.go_step(st, _t(10), False, True, dem, True)
    assert dhw.go_step(st, _t(10, 10), True, False, dem, True) is None
    assert dhw.go_step(st, _t(11, 30), True, False, dem, True) is None            # past 45 min, still charging
    assert st["go"]
    assert dhw.go_step(st, _t(11, 40), False, False, dem, True) == "done"
    assert dhw.go_step(st, _t(12), False, True, dem, False) is None and not st.get("go")   # not allowed: no go


def test_go_value_formats():
    for fmt, on, off in (("on_off", "on", "off"), ("true_false", "true", "false"), ("1_0", "1", "0")):
        config.set_option("dhw_go_format", fmt)
        assert (dhw.go_value(True), dhw.go_value(False)) == (on, off)


P = tn.TwoNodeParams()


def _plan(prices, dhw_in, outdoor=0.0, **kw):
    H = len(prices)
    n = H * 6
    ss = tn.steady_state(P, 22.3, outdoor, P.q0)
    ta, gain = np.full(n, outdoor), np.full(n, P.q0)
    base = lf.simulate_heat(P, 22.3, ss["slab"], ta, gain, 22.3)
    return storage.plan(P, room=22.3, screed=ss["slab"], ta=ta, gain=gain, target=22.3, prices=prices,
                        pv_surplus_kw=[0.0] * H, cop=[3.5] * H, baseline_heat=base, dhw=dhw_in, **kw)


def _cands(H, starts, dur=1.0):
    return {"fixed_occ": [0.0] * H, "candidates": [
        {"start_h": s, "duration_h": dur, "occ": dhw.occupancy(s, dur, H),
         "el_kwh": [o * 1.6 for o in dhw.occupancy(s, dur, H)], "heat_kwh": 5.0} for s in starts]}


def test_storage_plan_chooses_the_start_with_the_lowest_total_cost():
    H = 24
    prices = [0.40] * H
    prices[5] = 0.20
    r = _plan(prices, _cands(H, [2, 3, 4, 5, 6, 7]))
    s = r["dhw_start_h"]
    assert r["status"] in ("ok", "band_violated") and s in (2, 3, 4, 5, 6, 7)
    assert r["heat_kw"][s] <= 0.05 and r["dhw_occ"][s] == pytest.approx(1.0)   # the floor gets none of that hour
    total = r["plan_cost_eur"] + r["dhw_cost_eur"]
    alone = [(lambda q: q["plan_cost_eur"] + q["dhw_cost_eur"])(_plan(prices, _cands(H, [k]))) for k in (2, 3, 4, 5, 6, 7)]
    assert total <= min(alone) + 0.02                     # the floor and the charge are planned together


def test_heat_lost_to_a_charge_is_no_saving():
    """0.106.2: the floor gets no heat during the charge and the plan may end colder; at a flat price
    that heat is only owed, not saved."""
    r = _plan([0.40] * 24, _cands(24, [20], dur=2.0))
    assert r["stored_diff_kwh"] < -1.0 and r["stored_diff_eur"] < -0.05
    assert r["baseline_cost_eur"] - r["plan_cost_eur"] > 0.05            # what the saving showed before
    assert abs(r["savings_eur"]) < 0.4 * (r["baseline_cost_eur"] - r["plan_cost_eur"])


def test_storage_plan_always_plans_the_charge_even_when_expensive():
    H = 24
    prices = [0.20] * H
    for h in range(8, 12):
        prices[h] = 2.0                                                            # only expensive hours allowed
    r = _plan(prices, _cands(H, [8, 9, 10]))
    assert r["dhw_start_h"] in (8, 9, 10) and sum(r["dhw_el_kwh"]) == pytest.approx(1.6, abs=1e-3)


# -- 0.96.2: hours shared with hot water are priced at the power they need ----------------------
CURVE = [[1.5, 0.30], [3.0, 0.34], [4.5, 0.70]]                       # steep above 3 kW, as in frost


def _limits(H):
    return {"min_kw": [1.0] * H, "max_kw": [4.5] * H, "el_curve": [CURVE] * H}


def _full_price(heat, occ, price):
    """Cost of the heat at the power it needs in the time hot water leaves."""
    out = 0.0
    for q, o, pr in zip(heat, occ, price):
        left, rest, prev = 1.0 - o, q, 0.0
        for upto, m in CURVE:
            take = min(rest, (upto - prev) * left)
            out += pr * m * take
            rest, prev = rest - take, upto
        assert rest <= 2e-3
    return out


@pytest.mark.parametrize("chosen", [False, True])
def test_shared_hour_is_not_filled_with_expensive_power(chosen):
    H, s = 24, 5
    prices = [0.32] * H
    prices[s] = 0.30                                                  # a little cheaper: worth filling only
    occ = [0.0] * H                                                   # when its high power is not priced
    occ[s] = 0.6
    if chosen:
        d = {"fixed_occ": [0.0] * H, "candidates": [
            {"start_h": s, "duration_h": 0.6, "occ": occ, "el_kwh": [o * 1.6 for o in occ], "heat_kwh": 3.0}]}
    else:
        d = {"fixed_occ": occ, "candidates": []}
    r = _plan(prices, d, outdoor=3.0, heat_limits=_limits(H), running_now=True)    # needs 2.6 kW
    assert r["dhw_occ"][s] == pytest.approx(0.6) and r["cop_source"] == "defrost_profile"
    assert r["heat_kw"][s] <= 3.0 * 0.4 + 0.01                        # not above 3 kW in the 24 min left
    assert r["status"] == "ok"


def test_shared_hour_cost_is_reported_at_the_real_power():
    segs = storage._curve_segments(CURVE, 4.5)
    for q, o in ((1.8, 0.6), (0.5, 0.6), (2.0, 0.3), (0.0, 1.0)):
        assert storage._shared_electricity(q, segs, o) == pytest.approx(_full_price([q], [o], [1.0]), abs=1e-9)
    assert storage._shared_electricity(1.8, segs, 0.6) > storage._electricity(1.8, segs) + 0.1
    assert storage._shared_electricity(2.0, segs, 0.0) == pytest.approx(storage._electricity(2.0, segs))
    assert storage._shared_electricity(0.1, segs, 1.0) == pytest.approx(0.07)      # no time left: last slope


def test_plan_without_hot_water_is_unchanged_by_the_shared_hours():
    H = 24
    prices = [0.25 if h % 6 < 2 else 0.35 for h in range(H)]
    a = _plan(prices, None, outdoor=-5.0, heat_limits=_limits(H), running_now=True)
    b = _plan(prices, {"fixed_occ": [0.0] * H, "candidates": []}, outdoor=-5.0, heat_limits=_limits(H), running_now=True)
    assert a["heat_kw"] == b["heat_kw"] and a["plan_cost_eur"] == b["plan_cost_eur"]


def test_running_charge_is_fixed_in_the_plan():
    H = 24
    r = _plan([0.30] * H, {"fixed_occ": dhw.occupancy(0.0, 0.5, H), "fixed_el_kwh": [0.8] + [0.0] * 23,
                           "candidates": []})
    assert r["dhw_start_h"] is None and r["dhw_occ"][0] == pytest.approx(0.5)
    assert r["heat_kw"][0] <= max(r["max_heat_kw_h"][0] * 0.5, 0.0) + 1e-6


def test_load_forecast_uses_the_planned_charge():
    st = {}
    now = datetime(2026, 12, 3, 9, 30, tzinfo=timezone.utc)
    _, attrs = lf.build(st, now, p=None, room=None, screed=None, ta=None, gain=None, target=None,
                        integral_kh=0.0, climate_mode="heating", outdoor_hourly=[0.0] * 48,
                        dhw_el_kwh=[0.0, 0.0, 1.6] + [0.0] * 21)
    dhw_el = attrs["forecast_dhw_el_kwh"]
    assert attrs["dhw_source"] == "plan"
    assert dhw_el[2] == pytest.approx(0.8) and dhw_el[3] == pytest.approx(0.8) and sum(dhw_el) == pytest.approx(1.6)


def _ft(t0, values=None):
    ha = FakeHA(dict(BASE, **{"sensor.bt6": 36.0, "sensor.bt7": 44.0}, **(values or {})))
    ft = cycle.FloorTwin(ha)
    ft.observer.state.update(t=t0 - 600, x=[22.3, 24.5, 0.0], P=[[4e-4, 0, 0], [0, 0.05, 0], [0, 0, 1e-4]])
    return ha, ft


def test_cycle_go_in_the_window_shadow_off_and_manual_charge_detected():
    config.set_option("dhw_go_format", "1_0")
    config.set_option("dhw_window_start", "00:00")
    config.set_option("dhw_window_end", "01:00")                                 # tight window: start now
    t0 = _t(0, 10)
    ha, ft = _ft(t0)
    row = ft.run_cycle(t0)
    go = ha.written["sensor.floortwin_dhw_go"]
    assert go[0] == "1" and go[1]["status"] == "go" and row["dhw"]["event"] == "go"
    assert go[1]["total_wh"] > 0 and go[1]["deadline_hours"] >= 1
    # the heat pump switches to hot water: detected between cycles, go stays on
    ha.values["binary_sensor.dhw"] = "on"
    assert ft.blocking_changed()
    row = ft.run_cycle(t0 + 120)
    assert ha.written["sensor.floortwin_dhw_go"][0] == "1" and row["dhw"]["status"] == "running"
    assert row["dhw"]["el_kwh"] > 0
    ha.values["binary_sensor.dhw"] = "off"
    ha.values["sensor.bt6"] = 45.0
    row = ft.run_cycle(t0 + 3600)
    assert ha.written["sensor.floortwin_dhw_go"][0] == "0"
    assert ft.state["dhw"]["days"]["2026-12-03"]["charges"] == 1
    # shadow: never on, but shows what it would do
    config.set_option("mode", "shadow")
    config.set_option("dhw_window_start", "02:00")
    config.set_option("dhw_window_end", "03:00")
    ha2, ft2 = _ft(_t(2, 5, day=4))
    ft2.run_cycle(_t(2, 5, day=4))
    go = ha2.written["sensor.floortwin_dhw_go"]
    assert go[0] == "0" and go[1]["would_go"] is True and not ft2.state["dhw"].get("go")


def test_manual_charge_outside_the_plan_is_counted_and_forecast():
    config.set_option("storage_mode", "active")
    t0 = _t(9)
    ha, ft = _ft(t0, {"binary_sensor.dhw": "on"})
    row = ft.run_cycle(t0)
    assert row["dhw"]["status"] == "running" and ft.state["dhw"]["run"]["planned"] is False
    assert ft.plan_now["dhw_occ"][0] > 0                                   # the plan leaves the floor out
    lf_attrs = ha.written["sensor.floortwin_wp_load_forecast"][1]           # EOS Connect sees it at once
    assert lf_attrs["dhw_source"] == "plan" and lf_attrs["forecast_dhw_el_kwh"][0] > 0
    ha.values["binary_sensor.dhw"] = "off"
    ft.run_cycle(t0 + 1800)
    assert ft.state["dhw"]["days"]["2026-12-03"]["mandatory_done"]


def test_controller_c_precharges_the_screed_before_the_charge():
    config.set_option("storage_mode", "off")
    t0 = _t(4)                                                                    # window 06:00: start in 2 h
    ha, ft = _ft(t0)
    ft.ctrl["power_kw_last"] = 3.0
    row = ft.run_cycle(t0)
    assert row["dhw"]["status"] == "planned" and row["dhw"]["source"] == "cheapest"
    assert row["C"]["dhw_precharge_k"] > 0
    assert row["C"]["dhw_precharge_k"] <= dhw.PRECHARGE_MAX_K


def test_a_start_less_than_30_min_ahead_is_locked_and_an_arrived_start_is_kept():
    """0.55.2, owner 2026-12-09: the hourly plan found a start split over two hours 5–7 ct cheaper
    than "now" in every cycle – the charge moved from 06:45 to 15:23, the end of the window."""
    st = {}
    now = _t(9, 0)
    dem = dhw.demand(st, now, 36.0, 50.0)
    free = dhw.prepare(st, now, dem, [0.0] * 24, 24, False, 36.0)
    assert len({c["start_h"] for c in free["candidates"]}) > 3 and not free.get("locked")
    st["choice"] = {"start": now + 15 * 60.0, "at": now}                    # 15 min ahead
    prep = dhw.prepare(st, now, dem, [0.0] * 24, 24, False, 36.0)
    assert prep.get("locked") and all(c.get("kept") for c in prep["candidates"])
    assert {round(c["start_h"], 3) for c in prep["candidates"]} == {0.25}
    st["choice"] = {"start": now + 3 * 3600.0, "at": now}                   # far ahead: free
    assert not dhw.prepare(st, now, dem, [0.0] * 24, 24, False, 36.0).get("locked")
    st["choice"] = {"start": now - 8 * 60.0, "at": now - 600.0}             # arrived (confirm before)
    prep = dhw.prepare(st, now, dem, [0.0] * 24, 24, False, 36.0)
    assert prep.get("locked") and [c["start_h"] for c in prep["candidates"]] == [0.0]


# -- 0.61.0: manual extra charge from the dashboard ------------------------------------------
def _done_today():
    return {"days": {"2026-12-03": {"charges": 1, "mandatory_done": True, "extra_done": False}}}


def test_manual_request_inside_the_window_plans_one_more_charge():
    st = _done_today()
    assert dhw.demand(st, _t(13), 38.0, 48.0)["kind"] is None                  # nothing due today
    dhw.request_manual()
    assert dhw.manual_requested()
    assert dhw.take_manual_request(st, _t(13)) == "requested" and not dhw.manual_requested()
    d = dhw.demand(st, _t(13), 38.0, 48.0)                                     # top warm, still planned
    assert d["kind"] == "manual" and d["reason"] == "manual_requested" and d["manual"] == "pending"
    assert d["day"] == "2026-12-03"
    prep = dhw.prepare(st, _t(13), d, [0.0] * 24, 24, False, 38.0)
    assert prep["candidates"] and all(c["start_h"] <= 5.0 for c in prep["candidates"])   # before 18:00
    # a full tank: nothing to plan, the request stays
    assert dhw.demand(st, _t(13), 44.9, 48.0)["kind"] is None and st["days"]["2026-12-03"]["manual"] == "pending"


def test_manual_request_outside_the_window_is_ignored_and_expires_after_it():
    st = _done_today()
    dhw.request_manual()
    assert dhw.take_manual_request(st, _t(19)) == "outside_window"
    assert "manual" not in st["days"]["2026-12-03"]
    dhw.request_manual()
    dhw.take_manual_request(st, _t(17))
    d = dhw.demand(st, _t(18, 30), 38.0, 48.0)                                 # window over before a start
    assert d["kind"] != "manual" and st["days"]["2026-12-03"]["manual"] == "expired"


def test_manual_request_waits_for_the_mandatory_charge_and_can_be_cancelled():
    st = {}
    dhw.request_manual()
    dhw.take_manual_request(st, _t(9))
    assert dhw.demand(st, _t(9), 36.0, 44.0)["kind"] == "mandatory"            # the mandatory one first
    dhw.request_manual(cancel=True)
    assert dhw.take_manual_request(st, _t(9, 10)) == "cancelled"
    assert st["days"]["2026-12-03"]["manual"] == "cancelled"


def test_manual_charge_is_done_by_a_charge_and_no_demand_by_a_go_without_start():
    st = _done_today()
    st["days"]["2026-12-03"]["manual"] = "pending"
    dhw.track(st, _t(14), True, 38.0, 0.0)
    dhw.track(st, _t(14, 40), False, 45.0, 0.0)
    assert st["days"]["2026-12-03"]["manual"] == "done" and st["days"]["2026-12-03"]["charges"] == 2
    st = _done_today()
    st["days"]["2026-12-03"]["manual"] = "pending"
    d = dhw.demand(st, _t(14), 38.0, 48.0)
    assert dhw.go_step(st, _t(14), False, True, d, True) == "go"
    assert dhw.go_step(st, _t(14) + 3600 * 2, False, False, {}, True, 38.0, 48.0) == "no_demand"
    assert st["days"]["2026-12-03"]["manual"] == "no_demand"
    assert dhw.demand(st, _t(16, 30), 38.0, 48.0)["kind"] is None


def test_manual_button_state():
    app = type("M", (), {"dhw_manual_state": staticmethod(dhw.manual_state)})
    now = datetime.fromtimestamp(_t(13), tz=timezone.utc)
    win = {"window_start": datetime.fromtimestamp(_t(6)).astimezone().isoformat(),
           "window_end": datetime.fromtimestamp(_t(18)).astimezone().isoformat()}
    assert app.dhw_manual_state(dict(win, mandatory_done=True, kind=None, status="no_demand"), now)["can"]
    assert not app.dhw_manual_state(dict(win, mandatory_done=False, kind=None), now)["can"]
    assert not app.dhw_manual_state(dict(win, mandatory_done=True, kind="extra", status="planned"), now)["can"]
    assert app.dhw_manual_state(dict(win, manual="pending"), now)["pending"]
    late = datetime.fromtimestamp(_t(19), tz=timezone.utc)
    assert "Warmwasserfenster" in app.dhw_manual_state(dict(win, mandatory_done=True), late)["why"]


@pytest.mark.parametrize("mode", ["active", "shadow", "off"])
def test_cycle_plans_a_missed_charge_again(mode):
    """0.131.0, both modes: the heat pump ignores the go (alarm), the tank is cold."""
    from floortwin.web import hotwater
    config.set_option("dhw_window_start", "00:00")
    config.set_option("dhw_window_end", "12:00")
    config.set_option("storage_mode", mode)
    config.set_option("mode", "active")
    t0 = _t(8)
    ha, ft = _ft(t0)
    ha.values.update({"sensor.bt6": 31.0, "sensor.bt7": 33.0})
    ft.state.setdefault("dhw", {})["go"] = {"since": t0 - 40 * 60, "kind": "mandatory", "day": "2026-12-03", "seen_on": False}
    assert ft.run_cycle(t0)["dhw"]["status"] == "go"
    row = ft.run_cycle(t0 + 600)
    d = row["dhw"]
    assert d["event"] == "retry" and d["retry"]["n"] == 1 and d["kind"] == "mandatory" and not d["mandatory_done"]
    assert d["status"] == "planned" and datetime.fromisoformat(d["planned_start"]).timestamp() >= t0 + 600 + 2 * 3600 - 60
    assert any("weitere Ladung" in n for n in hotwater.notes(d))
    k = 1
    while row["dhw"].get("event") != "go" and k < 25:
        k += 1
        row = ft.run_cycle(t0 + 600 * k)
    assert row["dhw"]["event"] == "go" and k >= 13                                # 2 h later, inside the window


def test_cycle_takes_the_dashboard_request():
    config.set_option("dhw_window_start", "00:00")
    config.set_option("dhw_window_end", "23:00")
    t0 = _t(12)
    ha, ft = _ft(t0)
    ha.values["sensor.bt7"] = 49.0                                             # top warm: no extra charge
    ft.state.setdefault("dhw", {}).update(_done_today())
    row = ft.run_cycle(t0)
    assert row["dhw"]["kind"] is None and row["dhw"]["mandatory_done"]
    dhw.request_manual()
    row = ft.run_cycle(t0 + 600)
    assert row["dhw"]["kind"] == "manual" and row["dhw"]["manual"] == "pending"
    assert row["dhw"]["manual_event"] == "requested" and row["dhw"]["planned_start"]


# ------------------------------------------------------------------ 0.73.1: heat rate before a planned charge
def _plan_outlet_rate(occ, cap=6.0, heat=1.956):
    from types import SimpleNamespace
    from floortwin import cycle
    config.set_option("storage_ramp_kw_per_h", 0.0)      # the rate mechanics, without the soft start
    ft = cycle.FloorTwin.__new__(cycle.FloorTwin)
    ft.state, ft._now = {}, 1_000_000.0
    ft.plan_now = {"heat_kw": [heat, 2.0], "dhw_occ": [occ, 0.0], "max_heat_kw_h": [cap, cap],
                   "room_end_of_hour": [21.0, 21.0], "screed_end_of_hour": [25.0, 25.0], "status": "ok"}
    c = {}
    ft._plan_outlet(SimpleNamespace(kw=0.5), 25.0, c)
    return c


def test_plan_drives_the_rate_before_a_planned_charge():
    c = _plan_outlet_rate(0.571, cap=4.56)
    assert c["plan_mean_kw"] == pytest.approx(1.956) and c["dhw_occ0"] == 0.571
    assert c["plan_rate_kw"] == pytest.approx(4.56, abs=0.01) and c["plan_net_kw"] == c["plan_rate_kw"]
    assert _plan_outlet_rate(0.571, cap=3.0)["plan_rate_kw"] == 3.0          # capped at the hour's maximum
    for occ in (0.05, 0.0, None):                                             # short or no charge: the mean
        c = _plan_outlet_rate(occ)
        assert "plan_rate_kw" not in c and c["plan_net_kw"] == pytest.approx(1.956)
    assert "plan_rate_kw" not in _plan_outlet_rate(0.5, heat=0.0)            # no heat planned


# ------------------------------------------------------------------ 0.140.1: price and PV decide, not the calm plan
@pytest.mark.parametrize("prices,surplus,hours", [
    ([0.30] * 24, [0.0] * 9 + [1.0] * 4 + [0.0] * 11, range(9, 14)),                              # PV at 9 to 13
    ([0.30] * 24, [0.0] * 9 + [1.6] * 4 + [0.0] * 11, range(9, 14)),
    ([0.24] * 6 + [0.30] * 5 + [0.20] * 2 + [0.34] * 11, [0.0] * 24, range(10, 13)),              # cheapest at 11 and 12
])
def test_the_calm_plan_leaves_the_hot_water_at_its_cheapest_start(prices, surplus, hours):
    """Fewer starts and longer runs within the cost tolerance are for the heating: the solver was free to put the hot
    water at any start, here at 2, the window's first (as in the owner's log of 31 December)."""
    config.set_option("storage_objective", "goals")
    n = 24 * 6
    ss = tn.steady_state(P, 22.3, 0.0, P.q0)
    ta, gain = np.full(n, 0.0), np.full(n, P.q0)
    base = lf.simulate_heat(P, 22.3, ss["slab"], ta, gain, 22.3)
    starts = []
    for tol in (0.0, 8.0):
        config.set_option("storage_cost_tolerance_pct", tol)
        r = storage.plan(P, room=22.3, screed=ss["slab"], ta=ta, gain=gain, target=22.3, prices=prices, pv_surplus_kw=surplus,
                         cop=[3.5] * 24, baseline_heat=base, dhw=_cands(24, list(range(2, 14))), running_now=True)
        starts.append(r["dhw_start_h"])
    assert starts[0] == starts[1] and starts[1] in hours
