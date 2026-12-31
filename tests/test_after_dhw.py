"""0.132.0: controller C goes on heating right after hot water (``cascade_after_dhw``)."""
import json
import time
from datetime import datetime, timezone

import numpy as np
import pytest

from floortwin import cforecast, config, controller, ctune, cycle, development, hpsim, storage
from floortwin import model as tn
from floortwin.web import data, why

from .fake_ha import BASE, FakeHA
from .test_dhw_gm import _fake_plan, _t

P = tn.TwoNodeParams(kv=0.0)
STATE = {"i": 0.0, "ti": 12.0}
EST = {"gm_now": 100.0, "gm_start": -200.0, "gm_stop": 0.0, "gm_aux": 100.0}


@pytest.fixture(autouse=True)
def _options():
    config.set_option("hp_start_estimate_entity", "sensor.gm")
    config.set_option("hp_freq_limit_enabled", True)
    development._AFTER.clear()
    yield
    development._AFTER.clear()


# ------------------------------------------------------------------ the demand ahead
def test_the_demand_ahead_counts_the_cooling_during_the_charge():
    ta, gain = np.full(60, 4.0), np.full(60, 0.3)
    warm = tn.steady_state(P, 22.3, 4.0, 0.3)["slab"] + 0.2
    st = dict(STATE)
    now, later = (controller.demand_ahead(P, st, 22.5, warm, 22.3, ta, gain, 0.0, start_h=h, window_h=0.0) for h in (0.0, 2.0))
    assert later > now + 0.5 and st == STATE
    assert controller.demand_ahead(P, st, 22.5, warm, 22.3, ta, gain, 0.0, start_h=0.0, window_h=2.0) == pytest.approx(later, abs=0.2)
    sunny = controller.demand_ahead(P, st, 23.2, warm, 22.3, np.full(60, 12.0), np.full(60, 3.0), 0.0, start_h=1.0)
    assert sunny == 0.0


# ------------------------------------------------------------------ the emulator and the forecast
def test_the_emulated_heat_pump_goes_on_or_stops_after_the_charge():
    for wanted, gm in ((True, 100.0), (True, -300.0), (False, -250.0)):
        hp = hpsim.HeatPump(24.0, gm < 0, {"start": -200.0, "stop": 0.0, "aux": 150.0}, gm, q=0.0)
        hp.after_hot_water(90, wanted, 1.5)
        assert hp.running is wanted and hp.starts == 0 and hp.q == (1.5 if wanted else 0.0)
        assert not wanted or -235.0 <= hp.gm <= -205.0
    short = hpsim.HeatPump(24.0, False, {"start": -200.0, "stop": 0.0, "aux": 150.0}, 100.0)
    short.after_hot_water(5, True, 1.5)
    assert not short.running                                              # too short to lead them below the stop


def _forecast(room=22.4, screed=23.3, est=EST, **kw):
    ta = np.concatenate([np.linspace(5.9, 3, 60), np.linspace(3, 1, 84)])
    gain = np.concatenate([np.full(12, .5), np.linspace(.4, .1, 12), np.full(120, .1)])
    blocked = np.zeros(144)
    blocked[:12] = 1.0
    a = dict(room=room, screed=screed, target=22.3, ta=ta, known=gain, true=gain, blocked=blocked, running=False, delivered=0.0,
             supply=23.0, setpoint=18.0, est=est, warm_min=10.0)
    a.update(kw)
    return cforecast.run(P, **a)


@pytest.mark.parametrize("limit", [True, False])
@pytest.mark.parametrize("room,screed", [(22.4, 23.3), (22.5, 23.6), (22.6, 24.0)])
def test_the_gap_after_the_charge_closes(limit, room, screed):
    config.set_option("hp_freq_limit_enabled", limit)
    before = _forecast(room, screed)
    config.set_option("cascade_after_dhw", True)
    after = _forecast(room, screed)
    assert before["heat_kw"][2] < 0.8 and before["starts"] == 1
    assert after["heat_kw"][2] > 1.0 and after["starts"] == 0 and min(after["heat_kw"][2:]) > 1.0
    assert max(after["heat_kw"]) <= max(before["heat_kw"]) + 0.05
    assert abs(after["room_end_of_hour"][-1] - before["room_end_of_hour"][-1]) < 0.1


def test_a_warm_room_still_pauses_after_the_charge():
    config.set_option("cascade_after_dhw", True)
    r = _forecast(23.3, 25.5, est=dict(EST, gm_now=-250.0), running=True)
    assert r["heat_kw"][2:4] == [0.0, 0.0]


def test_without_degree_minutes_nothing_changes():
    old = _forecast(est=None)
    config.set_option("cascade_after_dhw", True)
    assert _forecast(est=None) == old
    config.set_option("hp_start_estimate_entity", "")
    assert not ctune.after_dhw()


def test_the_nightly_replay_has_fewer_starts():
    n = 10 * 144
    dhw = np.zeros(n)
    for d in range(10):
        dhw[d * 144 + 72:d * 144 + 84] = 1.0
    sun = np.tile(np.concatenate([np.zeros(54), np.full(30, 3.0), np.zeros(60)]), 10)
    d = ctune.Replay(ta=np.full(n, 5.0), known=0.2 + sun, true=0.2 + sun, dist=np.zeros(n), slow=np.zeros(n), fire=np.zeros(n), dhw=dhw,
                     sink=np.zeros(n), q_min=np.full(n, 1.8), q_max=np.full(n, 6.5), count=np.ones(n, dtype=bool), target=22.3)
    old = ctune.simulate(d, P, (2.0, 12.0, 2.5))
    config.set_option("cascade_after_dhw", True)
    new = ctune.simulate(d, P, (2.0, 12.0, 2.5))
    assert new["starts"].sum() < old["starts"].sum()
    assert new["heat"].sum() == pytest.approx(old["heat"].sum(), rel=0.02)


# ------------------------------------------------------------------ the control cycle, in every mode
def _house(mode, on, room=22.35, gm=100.0, plan=(2.0,)):
    config.set_option("mode", "active")
    config.set_option("storage_mode", mode)
    config.set_option("cascade_after_dhw", on)
    config.set_option("dhw_plan_enabled", True)
    config.set_option("dhw_load_temp_entity", "sensor.bt6")
    config.set_option("dhw_top_temp_entity", "sensor.bt7")
    ha = FakeHA(dict(BASE, **{"sensor.bt6": 40.0, "sensor.bt7": 46.0, "binary_sensor.dhw": "on", "sensor.supply": 23.0, "sensor.pth": 0.0,
                              "sensor.room": room, "sensor.gm": "0"}))
    ha.attrs["sensor.gm"] = {"status": "waiting", "gm_now": gm, "gm_start": -200, "gm_stop": 0, "supply_actual_c": 23.0}
    ft = cycle.FloorTwin(ha)
    ft.observer.state.update(t=_t(12) - 600, x=[room, 23.3, 0.0], P=[[4e-4, 0, 0], [0, 0.05, 0], [0, 0, 1e-4]])
    ft.ctrl["hp"] = {"last_demand_kw": 0.0}                               # the heating paused before the charge
    return ha, ft


@pytest.mark.parametrize("mode", ["active", "shadow", "off"])
@pytest.mark.parametrize("on", [False, True])
def test_both_modes_during_and_after_the_charge(monkeypatch, caplog, mode, on):
    monkeypatch.setattr(storage, "plan", lambda *a, **k: _fake_plan([2.0]))
    ha, ft = _house(mode, on)
    t0 = _t(12)
    rows = []
    for k in range(6):
        rows.append(ft.run_cycle(t0 + 600 * k))
        bs = rows[-1]["blocking_setpoint"]
        g = ha.attrs["sensor.gm"]
        g["gm_now"] = float(np.clip(g["gm_now"] - (bs["outlet"] - 23.0) * 10.0, -350.0, 100.0))
        if mode == "active":
            assert bs["demand_source"] == "storage_after_dhw" and bs["phase"] == "gm_steer" and "ahead_kw" not in bs
            assert "c_forecast" not in rows[-1]
        else:
            assert bs["last_kw"] == 0.0 and bs["ahead_kw"] > 0.5 and bs["phase"] == ("gm_steer" if on else "off")
            assert len(rows[-1]["c_forecast"]["heat_kw"]) == 24
    assert (g["gm_now"] < -190.0) == (on or mode == "active")
    ha.values["binary_sensor.dhw"] = "off"
    g["status"] = "running" if g["gm_now"] < 0 else "waiting"
    after = ft.run_cycle(t0 + 3600)
    assert after["C"]["source"] == ("storage" if mode == "active" else "C") and not after["C"]["off"]
    assert after["C"]["hp"]["phase"] == ("running" if on or mode == "active" else "waiting_for_start")
    assert not [r for r in caplog.records if r.exc_info]


def test_no_demand_after_the_charge_stops_the_heat_pump_that_ran_before(monkeypatch):
    ha, ft = _house("off", True, room=23.4, gm=-250.0)
    ft.observer.state["x"] = [23.4, 25.5, 0.0]
    ft.ctrl["hp"] = {"last_demand_kw": 2.5}
    row = ft.run_cycle(_t(12))
    assert row["blocking_setpoint"]["phase"] == "off" and row["blocking_setpoint"]["ahead_kw"] == 0.0 and ft.ctrl["after_dhw"] is None


@pytest.mark.parametrize("calm", [False, True])
def test_a_demand_within_the_hour_is_bridged_with_the_smallest_heat(monkeypatch, calm):
    config.set_option("cascade_calm", calm)
    ha, ft = _house("off", True, gm=-215.0)
    ha.values["binary_sensor.dhw"] = "off"
    ha.attrs["sensor.gm"]["status"] = "running"
    real = controller.cascade
    monkeypatch.setattr(controller, "cascade", lambda *a, **k: dict(real(*a, **k), off=True, power_kw=0.0))      # no heat wanted now ...
    soon = [1.2]
    monkeypatch.setattr(controller, "demand_ahead", lambda *a, **k: soon[0])                                     # ... but soon
    ft.ctrl["after_dhw"] = _t(12) - 600.0
    c = ft.run_cycle(_t(12))["C"]
    assert c["after_dhw"] and not c["off"] and c["power_kw"] == pytest.approx(config.HP_MIN_HEAT_KW) and c["hp"]["phase"] == "running"
    soon[0] = 0.0                                                         # the sun came: stop, and no more bridging
    c = ft.run_cycle(_t(12, 10))["C"]
    assert c["off"] and "after_dhw" not in c and ft.ctrl["after_dhw"] is None
    soon[0], ft.ctrl["after_dhw"] = 1.2, _t(12) - 3600.0                   # over an hour ago
    assert ft.run_cycle(_t(12, 20))["C"]["off"]


# ------------------------------------------------------------------ the pages
def test_the_card_lists_the_charges():
    assert "beginnt" in development.after_dhw_results()["text"]
    now = time.time()

    def row(min_ago, **kw):
        return dict({"ts": datetime.fromtimestamp(now - 60 * min_ago, tz=timezone.utc).isoformat()}, **kw)

    def charge(end, last, ahead):
        return [row(end + 10 * k, blocking_setpoint={"phase": "off", "last_kw": last, "ahead_kw": ahead}) for k in (2, 1, 0)]

    def heat(ago, kw):
        return row(ago, C={"source": "C", "hp": {"delivered_kw": kw}})
    rows = charge(2000, 0.0, 2.0) + [heat(1990, 0.0), heat(1980, 0.0), heat(1970, 0.0), heat(1960, 0.0), heat(1950, 0.0), heat(1940, 1.8)]
    rows += charge(1000, 2.0, 2.1) + [heat(990, 0.1), heat(980, 2.0)] + charge(500, 1.0, 0.0) + [heat(490, 0.0), heat(300, 0.0)] + charge(5, 0.0, 1.0)
    import os
    os.makedirs(config.DATA_DIR, exist_ok=True)
    with open(os.path.join(config.DATA_DIR, "floortwin_log.jsonl"), "w", encoding="utf-8") as fh:
        fh.write("\n".join(json.dumps(r) for r in rows) + "\n")
    development._AFTER.clear()
    got = development.after_dhw_results()["rows"]
    assert [r[3] for r in got] == ["–", "blieb aus", "keine", "etwa 40 min"]
    assert got[-1][1:3] == ["0,0 kW", "2,0 kW"]
    config.set_option("hp_start_estimate_entity", "")
    assert development.after_dhw_results()["rows"] == []


def test_the_words_during_the_charge(monkeypatch):
    ha, ft = _house("off", True)
    row = ft.run_cycle(_t(12))
    text = " ".join(i["text"] for i in why.explain(row))
    assert "direkt weiter" in text and "sendet nichts" not in text
    assert data.c_forecast([dict(row, ts=datetime.now(timezone.utc).isoformat())]) is not None
