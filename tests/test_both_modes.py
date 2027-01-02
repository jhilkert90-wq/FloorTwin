"""Standing rule of the owner (2026-12-30): everything new has to work with the storage plan and with controller C.

Every feature of the page "Entwicklung" runs here in the control loop with each storage mode, alone and all together,
and every page is opened afterwards.  A new feature is in it by itself, because the list comes from ``FEATURES``.
"""
import logging
from datetime import datetime

import pytest
from fastapi.testclient import TestClient

from floortwin import config, cycle, development, heatwindow, hpprofile
from floortwin.web import server

from .fake_ha import FakeHA, House
from .test_freqlimit import _profile

MODES = ("active", "shadow", "off")
PAGES = ("health", "meta", "now", "why", "status_extras", "timeline", "history", "freqlimit", "hp", "defrost", "dhw", "circuits",
         "rooms", "sensors", "fit", "evaluation", "settings", "development", "storage", "storage/savings", "stats", "storage/copmap",
         "storage/planeval", "storage/replay", "jobs", "loop")
SENSORS = {"hp_compressor_frequency_entity": "sensor.hz", "hp_start_estimate_entity": "sensor.gm",
           "hp_evaporator_temperature_entity": "sensor.bt16", "hp_time_to_defrost_entity": "sensor.cd",
           "power_consumption_entity": "sensor.el", "wind_speed_entity": "sensor.wind", "return_valve_entities": "binary_sensor.valve",
           "dhw_load_temp_entity": "sensor.bt6", "dhw_top_temp_entity": "sensor.bt7"}
OPTIONS = dict(SENSORS, hp_freq_limit_enabled=True, dhw_plan_enabled=True, electricity_price_enabled=True, fixed_price_eur_kwh=0.3)
T0 = datetime(2026, 12, 3, 10, 0).astimezone().timestamp()


def _house(mode, features):
    for key, value in {**OPTIONS, "storage_mode": mode}.items():
        config.set_option(key, value)
    for f in development.FEATURES:
        config.set_option(f.option, f.on if f.option in features else f.off)
    hpprofile.save(_profile())                            # without it the frequency limit has nothing to work with
    ha = FakeHA({"sensor.wind": 3.0, "zone.home": "2", "binary_sensor.valve": "on", "sensor.bt6": 46.0, "sensor.bt7": 49.0})
    ha.attrs["zone.home"] = {"persons": ["person.a", "person.b"]}
    return ha, House(ha, room=22.2)


def _run(mode, features, cycles=3):
    """The control loop with its minute loop on a simulated house; the heat pump runs at 30 Hz."""
    ha, house = _house(mode, features)
    ft = cycle.FloorTwin(ha)
    rows, now = [], T0
    ft.observer.state.update(t=now - 600, x=[house.tr, house.ts, 0.0], P=[[4e-4, 0, 0], [0, 0.05, 0], [0, 0, 1e-4]])
    for _ in range(cycles):
        running = house.power > 0.05
        ha.values.update({"sensor.hz": 30.0 if running else 0.0, "sensor.el": 700.0 if running else 20.0, "sensor.gm": "unknown",
                          "sensor.bt16": -2.0 if running else 0.0, "sensor.cd": 65535})
        ha.attrs["sensor.gm"] = {"gm_now": -210.0 if running else 20.0, "gm_start": -200.0, "supply_actual_c": ha.values["sensor.supply"]}
        rows.append(ft.run_cycle(now))
        for k in range(1, 10):
            ft.freq_tick(now + 60.0 * k)
        now += 600.0
        house.advance()
    return ha, rows


def _check(mode, ha, rows, caplog):
    bad = [r.getMessage() for r in caplog.records if r.exc_info or r.levelno >= logging.ERROR]
    assert bad == []
    for row in rows:
        assert row["C"]["source"] == ("storage" if mode == "active" else "C"), row.get("storage")
        assert config.CLAMP_MIN_ABS <= row["C"]["outlet"] <= config.CLAMP_MAX_ABS
        assert ("c_forecast" in row) == (mode != "active")
        assert bool(row.get("storage")) == (mode != "off")
    assert float(ha.written["sensor.ml_vorlauftemperatur"][0]) == rows[-1]["C"]["outlet"]
    client = TestClient(server.create_app(), raise_server_exceptions=False)
    broken = [p for p in PAGES if client.get(f"/api/{p}").status_code != 200]
    assert broken == []
    tl = client.get("/api/timeline").json()
    assert tl["controls"] == ("storage" if mode == "active" else "C") and len(tl["plan"]) >= 20


@pytest.mark.parametrize("mode", MODES)
@pytest.mark.parametrize("feature", [f.option for f in development.FEATURES])
def test_each_feature_alone(mode, feature, caplog):
    ha, rows = _run(mode, {feature}, cycles=2)
    _check(mode, ha, rows, caplog)


@pytest.mark.parametrize("mode", MODES)
@pytest.mark.parametrize("option,value", [("storage_defrost_due", False), ("storage_min_pause_hours", 0), ("hp_gm_no_step_limit", False),
                                          ("two_node_disturbance_keep", False), ("import_areas", False)])
def test_released_features_switched_off_again(mode, option, value, caplog):
    """Released in 0.127.0 and 0.142.0: on by default, so every other test here runs with them; this one takes them away."""
    assert config.DEFAULTS[option] != value
    config.set_option(option, value)
    ha, rows = _run(mode, set(), cycles=2)
    assert rows[-1]["defrost_due"]["used"] == (option != "storage_defrost_due") if "defrost_due" in rows[-1] else True
    if mode != "off":
        assert rows[-1]["storage"]["min_pause_hours"] == (0 if option == "storage_min_pause_hours" else 3)
    _check(mode, ha, rows, caplog)


@pytest.mark.parametrize("mode", MODES)
@pytest.mark.parametrize("on", [True, False])
def test_all_features_together_and_none(mode, on, caplog):
    ha, rows = _run(mode, {f.option for f in development.FEATURES} if on else set(), cycles=6)
    _check(mode, ha, rows, caplog)
    limits = [r.get("freqlimit") or {} for r in rows]
    assert any(x.get("status") == "limiting" for x in limits)              # the features really had something to do
    assert any("window" in x for x in limits) == on


@pytest.mark.parametrize("mode", MODES)
@pytest.mark.parametrize("budget", [0.1, 1.0])
def test_allowed_deviation_of_the_calm_control(mode, budget, caplog):
    config.set_option("hp_freq_limit_window_budget_kwh", budget)
    ha, rows = _run(mode, {"hp_freq_limit_window"}, cycles=6)
    _check(mode, ha, rows, caplog)
    windows = [r["freqlimit"]["window"] for r in rows if (r.get("freqlimit") or {}).get("window")]
    assert windows and all(w["budget_kwh"] == budget for w in windows)
    assert all(w["hold"] == (abs(w["end_miss_kwh"]) <= budget + 0.005) for w in windows if w["end_miss_kwh"] is not None)
    card = next(f for f in development.view()["features"] if f["option"] == "hp_freq_limit_window")
    assert card["values"][0]["value"] == budget


@pytest.mark.parametrize("mode", MODES)
def test_all_missing_heat_is_asked_for(mode, caplog):
    """0.143.0: after an early defrost 3 kWh are missing; all of them count, before only 1 kWh.  The limits stay."""
    wanted = {}
    for on in (False, True):
        ha, house = _house(mode, {"hp_freq_limit_window"} | ({"hp_freq_limit_window_carry_all"} if on else set()))
        ft, now, rows = cycle.FloorTwin(ha), T0, []
        ft.observer.state.update(t=now - 600, x=[house.tr, house.ts, 0.0], P=[[4e-4, 0, 0], [0, 0.05, 0], [0, 0, 1e-4]])
        ha.values.update({"sensor.hz": 30.0, "sensor.el": 700.0, "sensor.gm": "unknown", "sensor.bt16": -2.0, "sensor.cd": 65535})
        ha.attrs["sensor.gm"] = {"gm_now": -210.0, "gm_start": -200.0, "supply_actual_c": ha.values["sensor.supply"]}
        for i in range(3):
            if i == 2:
                ft.state["freqlimit"]["window"]["cur"].update(miss=3.0, carry=0.0, losing=True)
            rows.append(ft.run_cycle(now))
            for k in range(1, 10):
                ft.freq_tick(now + 60.0 * k)
            now += 600.0
        _check(mode, ha, rows, caplog)
        w = rows[-1]["freqlimit"]["window"]
        assert w["need_kw"] <= w["net_kw"] + heatwindow.RAISE_MAX_KW + 0.01
        wanted[on] = w["miss_kwh"]
    assert wanted[False] == pytest.approx(heatwindow.CARRY_MAX_KWH) and wanted[True] == pytest.approx(3.0, abs=0.1)


@pytest.mark.parametrize("mode", MODES)
def test_short_windows_teach_the_next_one(mode, caplog):
    """0.144.0: after short windows the next one is expected shorter, with the plan and with controller C."""
    minutes = {}
    for on in (False, True):
        ha, house = _house(mode, {"hp_freq_limit_window"} | ({"hp_freq_limit_window_adapt"} if on else set()))
        ft, now, rows = cycle.FloorTwin(ha), T0, []
        ft.observer.state.update(t=now - 600, x=[house.tr, house.ts, 0.0], P=[[4e-4, 0, 0], [0, 0.05, 0], [0, 0, 1e-4]])
        ft.state.setdefault("freqlimit", {})["window"] = {"log": [
            {"start": T0 - 3600.0 * h - 2400.0, "end": T0 - 3600.0 * h, "ended_by": "defrost", "minutes": 40.0, "learned_min": 80, "full": True,
             "temp": 0.0, "rh": 92, "hz": 30.0, "miss_kwh": 0.5, "carry_kwh": 0.0, "changes": 0, "used": True} for h in (4.0, 3.0, 2.0, 1.0)]}
        ha.values.update({"sensor.hz": 30.0, "sensor.el": 700.0, "sensor.gm": "unknown", "sensor.bt16": -2.0, "sensor.cd": 65535})
        ha.attrs["sensor.gm"] = {"gm_now": -210.0, "gm_start": -200.0, "supply_actual_c": ha.values["sensor.supply"]}
        for _ in range(2):
            rows.append(ft.run_cycle(now))
            for k in range(1, 10):
                ft.freq_tick(now + 60.0 * k)
            now += 600.0
        _check(mode, ha, rows, caplog)
        minutes[on] = ft.state["freqlimit"]["window"]["held"]["minutes"]
    assert minutes[True] < minutes[False]


@pytest.mark.parametrize("on", [True, False])
def test_switching_between_the_modes_while_running(on, caplog):
    """Plan, controller C, plan, off: the next cycle belongs to the new one, without an error or a jump out of the limits."""
    ha, house = _house("active", {f.option for f in development.FEATURES} if on else set())
    ft, now = cycle.FloorTwin(ha), T0
    ft.observer.state.update(t=now - 600, x=[house.tr, house.ts, 0.0], P=[[4e-4, 0, 0], [0, 0.05, 0], [0, 0, 1e-4]])
    for mode in ("active", "shadow", "active", "off"):
        config.set_option("storage_mode", mode)
        rows = []
        for _ in range(2):
            rows.append(ft.run_cycle(now))
            now += 600.0
            house.advance()
        _check(mode, ha, rows, caplog)


@pytest.mark.parametrize("mode", MODES)
def test_heating_curve_counts_the_open_valve(mode, caplog):
    """0.132.1: the open return valve is in the curve's cost of the plan and, without a plan, in the statistics' hours."""
    from floortwin import stats
    config.set_option("two_node_kv", 0.4)
    ha, rows = _run(mode, set())
    _check(mode, ha, rows, caplog)
    sto = rows[-1].get("storage") or {}
    if mode != "off":
        assert sto["curve_valve_kwh"] > 0.0
    assert any(h.get("vo") == 1.0 for h in stats.load_plan()["hours"].values())


@pytest.mark.parametrize("mode", MODES)
def test_the_suns_heat_counts_and_is_shown(mode, caplog):
    """The arrow from PV to the room: with every controller the same sun is shown, and the control wants less heat for it."""
    from floortwin.web import data
    demand = {}
    for pv in (0.0, 2000.0):
        ha, house = _house(mode, set())
        ha.values["sensor.pv"] = pv
        ft = cycle.FloorTwin(ha)
        ft.observer.state.update(t=T0 - 600, x=[house.tr, house.ts, 0.0], P=[[4e-4, 0, 0], [0, 0.05, 0], [0, 0, 1e-4]])
        row = ft.run_cycle(T0)
        _check(mode, ha, [row], caplog)
        shown = data.now_view(row)["sun_heat_kw"]
        assert shown == 0.0 if pv == 0.0 else shown > 1.0
        demand[pv] = row["C"]["slab_steady"] if mode != "active" else row["storage"]["heat_kw"]
    if mode == "active":
        assert sum(demand[2000.0]) < sum(demand[0.0])
    else:
        assert demand[2000.0] < demand[0.0]
