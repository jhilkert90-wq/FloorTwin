"""0.139.0: cooling planner (coolplan) and cooling controller (cooldrive), on their own and against a simulated heat pump."""
import json
from datetime import datetime, timezone

import numpy as np
import pytest
from fastapi.testclient import TestClient

from floortwin import config, cooldrive, coolplan, cycle, development, outputs
from floortwin import model as tn
from floortwin.web import server

from .cool_house import SUPPLY, T0, CoolHouse
from .test_both_modes import MODES, PAGES

P = tn.TwoNodeParams()
N = coolplan.HORIZON_H * 6
PLAN = "sensor.floortwin_cooling_plan"


def _plant(**kw):
    return coolplan.Plant(**{"kw": 2.2, "spread": 2.2 / P.m_cp, "el_kw": 0.4, **kw})


def _passive(room=23.0, screed=23.0, ta=24.0, gain=1.0):
    return coolplan.passive(P, room, screed, np.full(N, ta), np.full(N, gain))


def _choose(room=23.0, screed=23.0, ta=24.0, gain=1.0, limit=17.0, running=False, bat=None, error_k=0.0, **plant):
    return coolplan.choose(P, *_passive(room, screed, ta, gain), _plant(**plant), limit, 23.0, running, bat, error_k)


def _bat(soc, net, capacity=12.0, reserve=20.0):
    return coolplan.Battery(kwh=capacity * soc / 100.0, capacity=capacity, reserve=capacity * reserve / 100.0, net_kw=np.asarray(net, dtype=float))


def _clean(caplog):
    assert [r.getMessage() for r in caplog.records if r.exc_info or r.levelname == "ERROR"] == []


# ---------------------------------------------------------------------------- the planner
def test_no_cooling_without_need():
    r = _choose(ta=12.0, gain=0.0)
    assert r["action"] == "none" and r["start_in_h"] is None and not r["need"]


def test_the_forecast_with_cooling_is_the_model_itself():
    """Adding the cold to the passive forecast gives the same as simulating the house with it."""
    rooms, screeds = _passive()
    c = coolplan.courses(P, rooms, screeds, np.array([12]), _plant(), 10.0, 0.0, 23.3)
    tr, _ = tn.simulate(P, 23.0, 23.0, np.full(N, 24.0), np.full(N, 1.0), power=-2.2 * c["ran"][:, 0])
    assert c["ran"][:, 0].any() and not c["ran"][:12, 0].any()
    assert np.allclose(c["room"][:, 0], tr, atol=1e-9)


def test_the_latest_good_start_wins():
    slow = _choose(room=23.0, screed=23.0, ta=20.0, gain=1.0)
    assert slow["action"] == "wait" and slow["start_in_h"] >= 2
    assert slow["peak_planned"] < slow["peak_passive"] and slow["over_kh"] <= slow["over_now_kh"] + coolplan.TOL_KH
    assert _choose(room=23.6, screed=23.6, ta=26.0, gain=1.5)["action"] == "start"


def test_a_cold_screed_waits_except_in_a_hot_room():
    cold = _choose(room=23.2, screed=20.5, limit=18.0)
    assert cold["action"] == "wait" and cold["start_in_h"] is None or cold["start_in_h"] > 0
    config.set_option("cooling_start_reserve_k", 5.0)
    assert _choose(room=23.2, screed=23.5, limit=18.0)["action"] == "wait"
    assert _choose(room=24.2, screed=23.5, limit=18.0)["action"] == "start"


def test_a_run_ends_when_the_room_is_cool_enough():
    assert _choose(room=23.1, running=True, ta=26.0)["action"] == "run"
    r = _choose(room=22.5, screed=21.0, ta=18.0, gain=0.3, running=True)
    assert r["action"] == "stop" and r["ends_by"] == "cool_enough"


def test_the_forecast_ends_a_run_not_the_room_of_now():
    """Johannes, 1 Jan 2027: the aim is at most 23 to 23.3 °C in the forecast; the lowest room is only a guard."""
    warm = dict(screed=21.6, ta=12.0, gain=0.5, running=True)
    done = _choose(room=23.2, **warm)                                                       # above the target, but it stays below 23.3
    assert done["action"] == "stop" and done["ends_by"] == "cool_enough" and done["peak_passive"] <= 23.3
    hot = _choose(room=22.75, screed=22.6, ta=27.0, gain=1.5, running=True)                 # below 22.8, heat ahead: goes on
    assert hot["action"] == "run"
    cold = _choose(room=22.4, screed=21.0, ta=27.0, gain=1.5, running=True)
    assert cold["action"] == "stop" and cold["ends_by"] == "lowest_room"


def test_no_cooling_below_the_outdoor_temperature_of_the_heat_pump():
    """Johannes, 1 Jan 2027: a heat pump needs a lowest outdoor temperature to cool, his one 15 °C."""
    ta = np.r_[np.full(4 * 6, 24.0), np.full(10 * 6, 12.0), np.full(N - 14 * 6, 30.0)]      # a cool night, then heat
    gain = np.r_[np.full(14 * 6, 0.6), np.full(N - 14 * 6, 2.0)]
    rooms, screeds = coolplan.passive(P, 23.2, 23.2, ta, gain)
    args = (P, rooms, screeds, _plant(), 17.0, 23.0)
    for now, want in ((24.0, True), (14.9, False), (15.0, True)):
        c = coolplan.courses(P, rooms, screeds, np.arange(0, 144, 6), _plant(), 17.0, 22.5, 23.3, able=np.r_[now, ta[1:]] >= 15.0)
        assert bool(c["ran"][0].any()) is want
        assert not c["ran"][4 * 6:14 * 6].any()                                             # never in the cool night
    config.set_option("cooling_min_outdoor_c", -20.0)
    assert coolplan.choose(*args, ta=ta) == coolplan.choose(*args)
    config.set_option("cooling_min_outdoor_c", 15.0)
    cold = coolplan.choose(*args, ta=np.full(N, 10.0))
    assert cold["action"] == "wait" and cold["cold_outside"] and cold["start_in_h"] is None
    run = coolplan.choose(*args, running=True, ta=np.full(N, 14.0))
    assert run["action"] == "run" and run["ends_by"] == "outdoor"                           # the heat pump ends it, not FloorTwin


@pytest.mark.parametrize("mode", MODES)
def test_the_control_waits_for_the_outdoor_temperature(mode, caplog):
    h = CoolHouse(room=24.0, mean=13.0, swing=0.0, storage_mode=mode).hours(3)
    assert h.starts == 0 and h.rows[-1]["cooling"]["on"] is False
    config.set_option("cooling_min_outdoor_c", 10.0)
    assert h.hours(2).starts == 1
    _clean(caplog)


def test_certainty_moves_the_limit():
    args = dict(room=23.0, screed=22.9, ta=18.0)
    gain = next(g for g in np.arange(0.0, 3.0, 0.02) if _choose(gain=g, **args)["peak_passive"] > 23.15)
    got = {}
    for pct in (50.0, 80.0, 95.0):
        config.set_option("cooling_certainty_pct", pct)
        got[pct] = _choose(gain=gain, error_k=0.3, **args)
    assert [got[k]["need"] for k in got] == [False, True, True]
    assert got[50.0]["spare_k"] == 0.0 and got[80.0]["spare_k"] == pytest.approx(0.25, abs=0.01) and got[95.0]["spare_k"] == pytest.approx(0.49, abs=0.01)


def test_the_error_of_the_forecast_is_learned():
    p, st, room, screed = tn.TwoNodeParams(), {}, 23.0, 22.5
    n = 24 * 6
    ta = np.full(24 * 9, 20.0)
    x, err, kw = np.array([room, screed]), None, 0.0
    for off, want in ((0.0, None), (0.5, None)):                                            # exact, then the sun gives more than thought
        st = {}
        x = np.array([room, screed])
        for i in range(6 * 24 * 12):
            kw = -2.2 if i // 60 % 2 else 0.0
            tr, _ = tn.simulate(p, x[0], x[1], np.full(n, 20.0), np.full(n, 0.8), power=np.zeros(n))
            err = coolplan.learn_error(st, 600.0 * i, p, kw, float(x[0]), float(tr[-1]))
            a, b = tn.simulate(p, x[0], x[1], np.full(1, 20.0), np.full(1, 0.8 + off), power=np.array([kw]))
            x = np.array([float(a[0]), float(b[0])])
        assert len(st["error"]["open"]) <= 25 and st["error"]["n"] > 200
        got = err
        assert got < 0.16 if off == 0.0 else got > 0.25
    assert coolplan.learn_error(st, 6 * 24 * 12 * 600.0 + 7200.0, p, 0.0, 23.0, 23.0) == got and len(st["error"]["open"]) == 1       # a gap
    assert coolplan.learn_error(st, 0.0, p, 0.0, 23.0, 23.0) == got                         # the clock was set back
    coolplan.learn_error(st, 600.0, p, None, 23.0, 23.0)
    assert st["error"]["open"] == []


def test_an_empty_battery_moves_the_start_into_the_sun():
    night_then_sun = np.r_[np.full(8 * 6, -0.6), np.full(8 * 6, 4.0), np.full(N - 16 * 6, -0.6)]
    args = dict(room=23.25, screed=23.25, ta=25.0, gain=1.3)
    assert _choose(**args)["action"] == "start"                                             # without a battery: comfort alone
    empty = _choose(**args, bat=_bat(15, night_then_sun))
    assert empty["action"] == "wait" and 7 <= empty["start_in_h"] <= 9 and empty["earliest_in_h"] == empty["start_in_h"] and empty["soc_start"] < 15
    assert _choose(**args, bat=_bat(90, night_then_sun))["action"] == "start"
    assert _choose(room=23.8, screed=23.8, ta=23.0, gain=1.0, bat=_bat(5, night_then_sun))["action"] == "start"      # too hot: all the same


def test_a_run_stops_at_the_lower_end_of_the_battery():
    r = _choose(room=23.2, ta=23.0, running=True, bat=_bat(20, np.full(N, -0.6)))
    assert r["action"] == "stop" and r["ends_by"] == "battery"
    assert _choose(room=23.2, ta=23.0, running=True, bat=_bat(20, np.full(N, 1.0)))["action"] == "run"


@pytest.mark.parametrize("options", [
    {"cooling_precool_k": 0.0, "cooling_comfort_band_k": 0.0}, {"cooling_start_reserve_k": 0.0}, {"cooling_start_reserve_k": 5.0},
    {"cooling_precool_k": 2.0}, {"cooling_comfort_band_k": 5.0}])
@pytest.mark.parametrize("running", [True, False])
@pytest.mark.parametrize("soc", [None, 0, 100])
def test_extreme_settings_give_an_answer(options, running, soc):
    for k, v in options.items():
        config.set_option(k, v)
    for room in (15.0, 23.0, 30.0):
        r = _choose(room=room, screed=room, ta=35.0, gain=3.0, running=running, bat=None if soc is None else _bat(soc, np.full(N, 0.0), reserve=soc))
        assert r["action"] in ("none", "wait", "start", "run", "stop")
        json.dumps(r, allow_nan=False)


# ---------------------------------------------------------------------------- limit, room, release, learning
def test_supply_limit_is_the_higher_of_heat_pump_and_dew_point():
    config.set_option("cooling_clamp_min_abs", 18.0)
    st = {}
    assert coolplan.supply_limit(st, 0.0, None) == {"limit": 18.0, "dew": None, "by": "heat_pump", "missing": False}
    config.set_option("cooling_dew_point_entity", "sensor.dew")
    assert coolplan.supply_limit(st, 0.0, None)["missing"]
    assert coolplan.supply_limit(st, 0.0, 17.5) == {"limit": 19.5, "dew": 17.5, "by": "dew_point", "missing": False}
    assert coolplan.supply_limit(st, 3600.0, None)["limit"] == 19.5                         # held
    assert coolplan.supply_limit(st, 4 * 3600.0, None)["missing"]
    assert coolplan.supply_limit(st, -5.0, None)["missing"]                                 # the clock was set back
    assert coolplan.supply_limit(st, 5 * 3600.0, -127.0)["missing"]                         # a broken sensor
    assert coolplan.supply_limit(st, 5 * 3600.0, 10.0)["by"] == "heat_pump"


@pytest.mark.parametrize("entity,mode,demand,on,power,want", [
    ("sensor.mode", "off", "cool", False, 0.0, True), ("sensor.mode", "heating", "cool", False, 0.0, True),
    ("sensor.mode", "heating", "cool", False, 2.5, False), ("sensor.mode", "off", "neutral", False, 0.0, False),
    ("sensor.mode", "off", "neutral", True, 0.0, True), ("sensor.mode", "off", None, False, 0.0, False),
    ("climate.hp", "off", "cool", False, 0.0, False), ("select.mode", "heating", "cool", True, 0.0, False), ("", "heating", "cool", False, 0.0, False)])
def test_who_decides_about_cooling(entity, mode, demand, on, power, want):
    config.set_option("heating_control_entity", entity)
    m, hvac, st = M(outlet=30.0 if power else 23.0, inlet=27.0 if power else 23.0, power=power), {"demand": demand, "t": 0.0}, {"drive": {"on": on}}
    assert coolplan.wanted(mode, "x", hvac, st, 600.0, m) is want
    assert coolplan.wanted(mode, None, hvac, st, 600.0, m) is False                         # the sensor is away
    assert coolplan.wanted(mode, "x", hvac, st, 7 * 3600.0, m) is (want and on)             # an old demand


class M:
    def __init__(self, outlet=18.0, inlet=20.6, power=2.4, dhw=False, flow=None):
        self.outlet, self.inlet, self.power_kw, self.dhw, self.flow_lpm = outlet, inlet, power, dhw, flow


def test_cold_is_negative_whatever_the_sensor_says():
    assert coolplan.signed_kw({}, M(), 20.0) == -2.4 and coolplan.signed_kw({}, M(power=-2.4), 20.0) == -2.4
    got = coolplan.signed_kw({}, M(power=0.0, flow=13.0), 20.0)                             # reports only heat
    assert got == pytest.approx(-13.0 * 4.186 / 60.0 * 2.6, rel=0.01) and coolplan.signed_kw({}, M(power=None), None) < -1.0
    assert coolplan.signed_kw({}, M(power=0.0), 0.0) == 0.0                                 # the compressor stands
    assert coolplan.signed_kw({}, M(outlet=45.0, power=6.0, dhw=True), 60.0) == 6.0
    assert coolplan.signed_kw({}, M(outlet=None), 20.0) == 2.4


def test_learns_the_smallest_stage_after_the_start():
    st = {}
    for i in range(3):
        coolplan.learn(st, 600.0 * i, P, M(power=-4.0), 22.0, 0.9, True)
    assert "plant" not in st                                                                # the start does not count
    for i in range(3, 200):
        coolplan.learn(st, 600.0 * i, P, M(power=-2.4), 22.0, 0.4, True)
    pl = coolplan.plant(st, P)
    assert pl.kw == pytest.approx(2.4) and pl.spread == pytest.approx(2.6) and pl.el_kw == pytest.approx(0.4)
    assert pl.offset == pytest.approx(18.0 - (22.0 - 2.4 / P.kw), abs=1e-3)
    coolplan.learn(st, 200 * 600.0, P, M(), 22.0, 0.4, False)
    assert st["run"] is None


# ---------------------------------------------------------------------------- the controller
def _drive(**kw):
    return cooldrive.decide(**{"now": 1e6, "plan": {"action": "start"}, "runs": False, "supply": 22.0, "limit": 17.0, "dhw": False, **kw})


def test_start_run_and_ends():
    st = {}
    assert _drive(st=st)["on"]
    assert _drive(st=st, now=1e6 + 600, plan={"action": "run"}, runs=True, supply=20.0)["on"]
    early = {"action": "stop", "ends_by": "cool_enough"}
    assert _drive(st=st, now=1e6 + 1200, plan=early, runs=True, supply=20.0)["on"]                       # at least an hour
    r = _drive(st=st, now=1e6 + 7200, plan=early, runs=True, supply=20.0)
    assert not r["on"] and r["why"] == "cool_enough" and [e["on"] for e in r["log"]] == [True, False]
    assert not _drive(st=st, now=1e6 + 7800)["on"] and _drive(st=st, now=1e6 + 7200 + 3600)["on"]        # a pause of an hour


@pytest.mark.parametrize("kw,why", [({"supply": 17.0, "runs": True}, "supply_limit"), ({"blocked": "no_plan"}, "no_plan"),
                                    ({"blocked": "no_plan", "dhw": True}, "no_plan")])
def test_a_run_ends_at_once(kw, why):
    st = {}
    _drive(st=st)
    r = _drive(st=st, now=1e6 + 600, **{"plan": {"action": "run"}, **kw})
    assert not r["on"] and r["why"] == why


def test_the_heat_pump_stops_or_does_not_start():
    st = {}
    _drive(st=st)
    _drive(st=st, now=1e6 + 600, plan={"action": "run"}, runs=True, supply=20.0)
    assert _drive(st=st, now=1e6 + 1200, plan={"action": "run"})["why"] == "heat_pump"
    st = {}
    _drive(st=st)
    assert _drive(st=st, now=1e6 + 5400, plan={"action": "run"})["on"]
    assert _drive(st=st, now=1e6 + 6000, plan={"action": "run"})["why"] == "no_start"


def test_hot_water_interrupts_no_run():
    st = {}
    _drive(st=st)
    _drive(st=st, now=1e6 + 600, plan={"action": "run"}, runs=True, supply=20.0)
    for k in range(2, 14):
        assert _drive(st=st, now=1e6 + 600 * k, plan={"action": "run"}, dhw=True, supply=50.0)["on"]
    assert _drive(st=st, now=1e6 + 600 * 15, plan={"action": "run"}, supply=30.0)["on"]


def test_the_clock_set_back_does_not_hang():
    st = {}
    _drive(st=st)
    assert _drive(st=st, now=5e5, plan={"action": "run"})["on"] and st["since"] == 5e5
    st = {"on": False, "since": 2e6}
    assert _drive(st=st)["on"]


@pytest.mark.parametrize("on,runs,gm,phase,low,high", [
    (True, False, 0.0, "start", 17.0, 17.0), (True, False, 95.0, "start", 19.0, 19.0), (True, True, 125.0, "run", 21.0, 21.0),
    (True, True, 40.0, "run", 19.4, 19.6), (True, True, 400.0, "run", 22.4, 22.6), (False, True, 125.0, "stop", 26.9, 27.1),
    (False, True, 2.0, "stop", 22.0, 22.0), (False, False, 10.0, "idle", 21.0, 21.0), (False, False, 90.0, "idle", 26.9, 27.1),
    (False, False, -200.0, "idle", 20.0, 20.0), (True, False, None, "start", 17.0, 17.0), (True, True, None, "run", 21.0, 21.0),
    (False, False, None, "idle", 23.0, 23.0), (False, True, None, "stop", 24.0, 24.0)])
def test_setpoint(on, runs, gm, phase, low, high):
    r = cooldrive.setpoint(on, runs, 21.0, 19.0, gm, 17.0)
    assert r["phase"] == phase and low <= r["setpoint"] <= high


def test_setpoint_stays_above_the_limit_and_says_when_the_supply_is_missing():
    assert cooldrive.setpoint(True, True, 18.0, 17.5, 0.0, 19.43)["setpoint"] >= 19.43
    assert cooldrive.setpoint(False, False, 48.0, None, 50.0, 17.0)["setpoint"] == cooldrive.HIGHEST_C
    assert cooldrive.setpoint(True, True, None, 17.5, 0.0, 17.0)["setpoint"] is None
    assert cooldrive.setpoint(True, True, 22.0, 19.0, 125.0, 17.0, run_s=600.0)["setpoint"] == 19.0       # the supply still falls
    assert cooldrive.setpoint(True, False, 21.0, 19.0, None, 15.0, run_s=600.0)["setpoint"] == 18.0       # degree minutes unknown: gently first
    assert cooldrive.setpoint(True, False, 21.0, 19.0, None, 15.0, run_s=2400.0)["setpoint"] == 15.0


# ---------------------------------------------------------------------------- in the control loop
@pytest.mark.parametrize("mode", MODES)
def test_two_summer_days_the_same_in_every_storage_mode(mode, caplog, tmp_path):
    h = CoolHouse(mean=15.0, swing=6.0, storage_mode=mode).hours(40)
    _clean(caplog)
    assert h.starts == 1                                                                   # one long run, no cycling
    assert min(h.rooms) > 22.4 and max(h.rooms) < 24.3
    assert all(r["status"] == outputs.STATE_COOLING and r["sent"] for r in h.rows)
    assert all(r["cooling"]["setpoint"] >= 17.0 for r in h.rows) and "storage" not in h.rows[-1]
    gm = [r["cooling"]["gm"] for r in h.rows if r["cooling"]["phase"] == "run"][6:]
    assert min(gm) > 60 and max(gm) < 150                                                   # the smallest stage
    learned = h.rows[-1]["cooling_plan"]
    assert learned["cold_kw"] == pytest.approx(2.2, abs=0.05) and learned["el_kw"] == pytest.approx(0.4, abs=0.02)
    assert h.ha.written[outputs.STATE_ENTITY][0] == 0 and "regelt" in h.ha.written[outputs.STATUS_ENTITY][0]
    first = tmp_path.parent / "cooling_setpoints.json"
    got = [r["cooling"]["setpoint"] for r in h.rows]
    if first.exists():
        assert json.loads(first.read_text()) == got                                         # one cooling controller
    first.write_text(json.dumps(got))
    client = TestClient(server.create_app(), raise_server_exceptions=False)
    assert [p for p in PAGES if client.get(f"/api/{p}").status_code != 200] == []
    f = {x["option"]: x for x in client.get("/api/development").json()["features"]}
    assert f["cooling_plan_enabled"]["group"] == f["cooling_control_enabled"]["group"] == f["hvac_demand_enabled"]["group"] == "cooling"
    assert f["cooling_plan_enabled"]["results"]["more"][0]["rows"] and f["cooling_control_enabled"]["results"]["more"][0]["rows"]


def test_the_plan_alone_and_switched_off_send_nothing(caplog):
    h = CoolHouse(cooling_control_enabled=False, cooling_plan_enabled=True).hours(1)
    assert SUPPLY not in h.ha.written and h.ha.written[PLAN][1]["action"] == "start" and h.ha.written[PLAN][1]["start_at"]
    assert h.rows[-1]["status"] == outputs.STATE_COOLING_INACTIVE and h.starts == 0
    assert development.cooling_control_results() is None and development.cooling_plan_results()["rows"]
    config.set_option("cooling_plan_enabled", False)
    row = h.cycle()
    assert "action" not in row["cooling_plan"] and development.cooling_plan_results() is None             # the planner of 0.4.0
    config.set_option("cooling_mode", "off")
    assert "cooling_plan" not in h.cycle()
    _clean(caplog)


@pytest.mark.parametrize("option,states", [("mode", {}), (None, {outputs.STATE_ENTITY: 0})])
def test_shadow_mode_and_the_legacy_add_on_send_nothing(option, states):
    h = CoolHouse()
    if option:
        config.set_option("mode", "shadow")
    h.ha.values.update(states)
    h.hours(1)
    assert SUPPLY not in h.ha.written and not any(r["sent"] for r in h.rows) and h.rows[-1]["cooling"]["setpoint"] is not None


def test_planner_runs_in_every_climate_mode(caplog):
    for climate in ("heat", "off"):
        h = CoolHouse(cooling_control_enabled=False, cooling_plan_enabled=True)
        h.ha.values["climate.hp"] = climate
        h.cycle()
        assert h.ha.written[PLAN][1]["action"] in ("start", "wait")
    _clean(caplog)


def _status(h):
    """A sensor like the owner's: what the heat pump does now."""
    write = h._write
    h._write = lambda cold=0.0: (write(cold), h.ha.values.__setitem__("sensor.mode", "hw" if h.dhw else "cool" if h.hz else "off"))
    return h


@pytest.mark.parametrize("mode", MODES)
def test_floortwin_decides_when_the_sensor_only_shows_what_the_heat_pump_does(mode, caplog):
    h = _status(CoolHouse(mean=20.0, heating_control_entity="sensor.mode", storage_mode=mode)).hours(3)
    assert h.hz and h.starts == 1 and h.rows[1]["cooling_decided"] == "off" and h.rows[-1]["cooling"]["phase"] == "run"
    h.dhw = True
    h.hours(1)
    assert h.rows[-1]["climate"] == "cooling" and h.rows[-1]["cooling"]["phase"] == "hot_water"
    h.dhw = False
    h.hours(1)
    assert h.hz
    _clean(caplog)


def test_cooling_mode_over_during_a_run(caplog):
    h = CoolHouse().hours(2)
    h.ha.values["climate.hp"] = "off"                                                       # an order: the run is ended, then silence
    h.hours(1)
    assert not h.hz and h.rows[-1]["status"] == outputs.STATE_OFF and not h.rows[-1].get("sent")
    assert "drive" not in h.ft.state["cooling"]
    _clean(caplog)


def test_switched_off_during_a_run_it_ends_the_run():
    h = CoolHouse().hours(2)
    assert h.hz
    config.set_option("cooling_control_enabled", False)
    row = h.cycle()
    assert row["cooling"]["phase"] == "stop" and row["sent"] and float(h.ha.written[SUPPLY][0]) > h.supply
    h.hours(1)
    assert not h.hz and not h.rows[-1].get("sent")


def test_hot_water_during_a_run(caplog):
    h = CoolHouse().hours(3)
    before = h.ha.written[SUPPLY][0]
    h.dhw = True
    h._write()
    h.hours(1)
    assert h.ha.written[SUPPLY][0] == before and h.rows[-1]["cooling"]["phase"] == "hot_water" and h.rows[-1]["cooling"]["on"]
    h.dhw = False
    h.hours(3)
    assert h.hz and h.rows[-1]["cooling"]["phase"] == "run" and h.starts == 1
    _clean(caplog)


@pytest.mark.parametrize("drop", [0.4, 1.0])
def test_airing_ends_no_run(drop, caplog):
    """The owner's summer of 2026: 32 mornings with a fall of 0.1 to 1.3 K within an hour, mostly back an hour later."""
    h = CoolHouse(mean=17.0, room=23.1, cooling_min_outdoor_c=-20.0, two_node_airing_drop_k=0.07, two_node_airing_window_min=20).hours(3)
    write, air = h._write, [0.5, 1.0, 1.0, 0.8, 0.5, 0.3, 0.2, 0.1]
    h._write = lambda cold=0.0: (write(cold), h.ha.values.__setitem__("sensor.room", round(h.tr - drop * (air.pop(0) if air else 0.0), 2)))
    h.hours(3)
    assert any(r["cooling_plan"]["airing"] for r in h.rows) and h.starts == 1 and h.hz
    assert all(r["cooling"]["phase"] == "run" for r in h.rows[-18:])
    _clean(caplog)


def test_dew_point_keeps_the_supply_up_and_its_loss_ends_the_cooling(caplog):
    h = CoolHouse(cooling_dew_point_entity="sensor.dew")
    h.ha.values["sensor.dew"] = 16.5
    h.hours(6)
    assert all(r["cooling"]["setpoint"] >= 18.5 for r in h.rows) and h.rows[-1]["cooling_plan"]["limit_by"] == "dew_point"
    h.ha.values["sensor.dew"] = 19.0                                                        # close to a thunderstorm
    h.hours(1)
    assert h.rows[-1]["cooling"]["phase"] in ("idle", "stop") and not h.hz
    h.ha.values["sensor.dew"] = 15.0
    h.hours(3)
    assert h.hz
    h.ha.values["sensor.dew"] = "unavailable"
    h.hours(2)
    assert h.hz
    h.hours(2)
    assert not h.hz and h.rows[-1]["cooling_plan"]["missing"] == "dew_point" and h.rows[-1]["status"] == outputs.STATE_MISSING_SENSORS
    assert "Taupunkt" in development.cooling_plan_results()["text"] and development.cooling_control_results()["rows"]
    _clean(caplog)


@pytest.mark.parametrize("entity,what", [("sensor.room", "room"), ("sensor.dew", "dew_point")])
def test_missing_inputs_end_the_cooling(entity, what, caplog):
    h = CoolHouse(cooling_dew_point_entity="sensor.dew")
    h.ha.values["sensor.dew"] = 14.0
    h.hours(2)
    write = h._write
    h._write = lambda cold=0.0: (write(cold), h.ha.values.__setitem__(entity, "unavailable"))
    h.hours(5)
    assert h.rows[-1]["cooling_plan"]["missing"] == what and not h.hz
    _clean(caplog)


def test_without_the_supply_nothing_is_sent(caplog):
    h = CoolHouse()
    write = h._write
    h._write = lambda cold=0.0: (write(cold), h.ha.values.__setitem__("sensor.supply", "unknown"))
    row = h.cycle()
    assert row["status"] == outputs.STATE_MISSING_SENSORS and not row["sent"] and SUPPLY not in h.ha.written
    _clean(caplog)


@pytest.mark.parametrize("options", [{"cooling_gm_entity": "", "hp_start_estimate_entity": ""}, {"hp_compressor_frequency_entity": ""},
                                     {"power_consumption_entity": ""}, {"openweathermap_temp_entity": "", "pv_forecast_entity": ""},
                                     {"cooling_gm_start": 300.0}, {"outlet_round_digits": 0}])
def test_with_fewer_sensors_or_other_settings(options, caplog):
    h = CoolHouse(mean=18.0, **options)
    if options.get("cooling_gm_start"):
        h.GM_START = 300.0
    h.hours(8)
    _clean(caplog)
    assert h.starts and h.rows[-1]["cooling"]["setpoint"] >= 17.0
    assert not any(r["cooling"]["why"] == "no_start" for r in h.rows)


@pytest.mark.parametrize("sign", [-1.0, 0.0])
def test_a_power_sensor_that_does_not_count_cold_as_negative(sign, caplog):
    """The observer's screed follows the real one; before, the cold warmed it in the model."""
    h = CoolHouse(mean=18.0)
    write = h._write
    h._write = lambda cold=0.0: (write(cold), h.ha.values.__setitem__("sensor.pth", -sign * -1000.0 * cold))
    h.hours(10)
    assert h.rows[-1]["meas"]["power_kw"] == pytest.approx(-2.2, abs=0.2)
    assert h.rows[-1]["state"]["screed"] == pytest.approx(h.ts, abs=0.5)
    _clean(caplog)


def test_outside_the_active_hours_there_is_no_cooling():
    h = CoolHouse()
    hour = datetime.fromtimestamp(T0, tz=timezone.utc).astimezone().hour
    config.set_option("active_hours", f"{(hour + 4) % 24:02d}:00-{(hour + 6) % 24:02d}:00")
    row = h.cycle()
    assert row["cooling"]["blocked"] == "outside_hours" and row["cooling"]["phase"] == "idle"


def test_a_restart_goes_on_with_the_run():
    h = CoolHouse().hours(2)
    h.ft = cycle.FloorTwin(h.ha)
    h.hours(1)
    assert h.starts == 1 and h.hz and h.rows[-1]["cooling"]["phase"] == "run"


def test_heating_after_cooling_starts_without_a_step_from_the_cold_setpoint():
    h = CoolHouse().hours(1)
    assert float(h.ha.written[SUPPLY][0]) < 23.0
    h.ha.values["climate.hp"] = "heat"
    row = h.cycle()
    assert row["climate"] == "heating" and row["published_outlet"] is None and not h.ft.state.get("cooling_was_sent")
    assert "drive" not in h.ft.state["cooling"]
    assert h.cycle()["published_outlet"] is not None


@pytest.mark.parametrize("soc,limit,on,counted", [(90.0, 20.0, True, True), (90.0, 20.0, False, False), ("unavailable", 20.0, True, False)])
def test_battery_from_the_sensors(soc, limit, on, counted, caplog):
    h = CoolHouse(battery_soc_entity="sensor.soc", battery_capacity_kwh=12.0, cooling_battery_min_soc=limit, cooling_battery_enabled=on,
                  household_power_offset_kw=0.5)
    h.ha.values["sensor.soc"] = soc
    plan = h.cycle()["cooling_plan"]
    assert (plan["soc"] == 90) is counted and ("soc_path" in plan) is counted
    assert development.cooling_plan_results()["rows"][-1][0] == "Akku"
    _clean(caplog)


def test_the_yes_no_option_on_the_card(monkeypatch, tmp_path):
    saved = {}
    from floortwin.web import settings
    monkeypatch.setattr(settings, "expert_save", lambda body: saved.update(body["values"]) or {"ok": True})
    assert development.set_value({"option": "cooling_battery_enabled", "value": False})["ok"] and saved == {"cooling_battery_enabled": False}
    assert not development.set_value({"option": "cooling_precool_k", "value": True})["ok"]
    assert not development.set_value({"option": "storage_mode", "value": True})["ok"]
