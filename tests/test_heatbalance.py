"""0.99.0, under trial: the second parameter set with the heat balance, the disturbance kept."""

import copy
import json
import os
from dataclasses import replace

import numpy as np
import pandas as pd
import pytest

from floortwin import config, cycle, development, fireplace, fit, gains, heatbalance, missingheat
from floortwin import data as tdd
from floortwin import model as tn
from floortwin.observer import Measurement, Observer, active_params, disturbance_series

from .fake_ha import BASE, FakeHA
from .test_fit import END, store_cfg, synthetic_grid  # noqa: F401 - fixture

HOUSE = replace(tn.TwoNodeParams(), s0=-0.4, gfp=0.0, eta=0.8, u=0.11, r=0.9)
WRONG = replace(HOUSE, eta=1.0, u=0.135)             # too much heat from the supply, too much loss


@pytest.fixture(autouse=True)
def folder(monkeypatch, tmp_path):
    monkeypatch.setattr(fit, "data_dir", lambda: str(tmp_path / "data"))
    missingheat.reset()
    development._RESETS.clear()
    yield
    missingheat.reset()
    development._RESETS.clear()


def _write(name, p, **more):
    fit._write_json(fit._path(name), {"params": {k: getattr(p, k) for k in tdd.PARAM_KEYS}, **more})


@pytest.fixture(scope="module")
def grid():
    return synthetic_grid(HOUSE, days=14)


# ------------------------------------------------------------------ the fit
def test_second_set_finds_the_heat_and_leaves_the_ordinary_one_alone(store_cfg, grid):  # noqa: F811
    _write(fit.PARAMS_FILE, WRONG)
    before = open(fit._path(fit.PARAMS_FILE)).read()
    r = heatbalance.fit_once(grid)
    assert r["status"] == "accepted" and r["first"], r["reasons"]
    p = fit.load_set(fit.BALANCE_FILE)
    assert abs(p.u - HOUSE.u) < 0.4 * abs(WRONG.u - HOUSE.u)
    assert r["new"]["mae_24h"] < 0.5 * r["current"]["mae_24h"] and r["new"]["heat_kw"] < r["current"]["heat_kw"]
    assert open(fit._path(fit.PARAMS_FILE)).read() == before
    # the next night: its own set is the start, limited like the ordinary fit
    r2 = heatbalance.fit_once(grid)
    assert not r2["first"]
    c = heatbalance.comparison()
    assert c["nights"] == 1 and c["balance"]["mae_24h"] < c["ordinary"]["mae_24h"]


def test_not_enough_days_gives_no_set(store_cfg, grid):  # noqa: F811
    r = heatbalance.fit_once(grid.iloc[-4 * 144:])
    assert r["status"] == "rejected" and r["reasons"]
    assert fit.load_set(fit.BALANCE_FILE) is None and heatbalance.comparison() is None


def test_holes_and_missing_heat_do_not_stop_the_fit(grid):
    g = grid.assign(dip=False).copy()
    g.iloc[300:303, g.columns.get_loc("P")] = np.nan
    g.iloc[700:760, g.columns.get_loc("P")] = np.nan          # ten hours: windows over it are left out
    d = heatbalance.DayWindows(g, g.index[0], g.index[-1], 6)
    all_ = heatbalance.DayWindows(grid, g.index[0], g.index[-1], 6)
    assert 0 < len(d) < len(all_)
    assert np.isfinite(d.errors(HOUSE)).all()
    assert np.abs(all_.errors(HOUSE)).max() < 0.1             # the true house: the balance closes
    assert all_.errors(WRONG)[:, -1].mean() > 0.2             # too much loss: the real room is warmer


# ------------------------------------------------------------------ which set is in charge
def test_the_option_selects_the_set_and_back(monkeypatch):
    config.set_option("two_node_params_source", "auto")
    _write(fit.PARAMS_FILE, WRONG, dist_start_kw=0.1)
    assert config.DEFAULTS["two_node_fit_heat_balance"] is False
    config.set_option("two_node_fit_heat_balance", True)
    assert not fit.balance_active() and active_params()[0].u == WRONG.u        # no second set yet
    _write(fit.BALANCE_FILE, HOUSE, dist_start_kw=-0.2)
    assert fit.balance_active() and active_params()[0].u == HOUSE.u and fit.auto_dist_start() == -0.2
    assert fit.load_set(fit.PARAMS_FILE).u == WRONG.u
    config.set_option("two_node_fit_heat_balance", False)
    assert active_params()[0].u == WRONG.u and fit.auto_dist_start() == 0.1
    config.set_option("two_node_fit_heat_balance", True)
    fit._write_json(fit._path(fit.BALANCE_FILE), {"params": {"u": "x"}})
    assert not fit.balance_active() and active_params()[0].u == WRONG.u        # broken file: ordinary set


def test_what_is_learned_for_a_set_stays_with_it():
    """The daily pattern, the fire's heat and the missing heat belong to the set they were learned with."""
    from floortwin import fireplace
    config.set_option("two_node_params_source", "auto")
    config.set_option("fireplace_temp_entity", "sensor.fire")
    _write(fit.PARAMS_FILE, WRONG)
    _write(fit.BALANCE_FILE, HOUSE)
    for second, value in ((False, 0.3), (True, -0.1)):
        os.makedirs(fit.data_dir(), exist_ok=True)
        with open(gains._path(second), "w") as fh:
            json.dump({"active": True, "coef": [value] + [0.0] * (2 * gains.N_HARMONICS - 1)}, fh)
    st = {"k": 2.1, "k_balance": 1.8}
    missingheat._CACHE.update(kw=0.25, day="2026-12-20", balance=False)
    assert gains._coef()[0] == 0.3 and fireplace.params(HOUSE, st).gfp == 2.1 and missingheat.current_kw() == 0.25
    config.set_option("two_node_fit_heat_balance", True)
    assert gains._coef()[0] == -0.1 and fireplace.params(HOUSE, st).gfp == 1.8
    assert missingheat.current_kw() is None                    # learned again for the new set
    assert fireplace.params(HOUSE, st, balance=False).gfp == 2.1 and fireplace.params(HOUSE, {"k": 2.1}).gfp == 2.1


def test_missing_heat_learns_only_from_rows_of_the_set_in_charge(tmp_path):
    config.set_option("two_node_params_source", "auto")
    config.set_option("two_node_fit_heat_balance", True)
    _write(fit.BALANCE_FILE, HOUSE)
    log = tmp_path / "log.jsonl"
    t0 = END.timestamp()
    with open(log, "w") as fh:
        for i in range(6 * 24 * 6):
            t = pd.Timestamp(t0 - (6 * 24 * 6 - i) * 600, unit="s", tz="UTC")
            new = i >= 3 * 144
            row = {"ts": t.isoformat(), "meas": {"room": 22.0, "outdoor": 0.0}, "energy": {"heat_kwh": 0.3},
                   "state": {"room": 22.0, "screed": 24.0, "dist_kw": 0.0, "dist_slow_kw": 0.0},
                   "observer": {"corr_screed_kw": 0.05 if new else 0.4, "corr_room_kw": 0.0, "corr_h": 1 / 6}}
            if new:
                row["params_set"] = "balance"
            fh.write(json.dumps(row) + "\n")
    assert missingheat.maybe_learn(str(log), t0)["kw"] == pytest.approx(0.05)
    config.set_option("two_node_fit_heat_balance", False)       # back: learned again the same day
    assert missingheat.maybe_learn(str(log), t0)["kw"] == pytest.approx(0.4)


# ------------------------------------------------------------------ the unexplained heat at a change
M = Measurement(room=22.0, outdoor=0.0, outlet=30.0, inlet=25.0, power_kw=2.0, flow_lpm=15.0, pv_kw=0.5, sun=0.0,
                fireplace=0.0, dhw=False)


def _observer(p, dist):
    o = Observer()
    o.observe(1.0e9, M, p)
    o.state["x"][2] = dist
    o.state["dist_slow"] = 0.5 * dist
    return o


def _lasting(p, x):
    return (x[1] - x[0]) / p.r - p.u * (x[0] - M.outdoor) + p.q0 + x[2]


def test_transfer_keeps_the_lasting_heat_of_the_room():
    o = _observer(WRONG, 0.4)
    before = _lasting(WRONG, o.x)
    new = replace(HOUSE, s0=WRONG.s0 + 0.2, q0=WRONG.q0 + 0.1, gpv=WRONG.gpv * 1.5)
    screed = o.x[1]
    assert o.transfer(WRONG, new, "test")
    assert _lasting(new, o.x) == pytest.approx(before)
    assert o.x[1] == pytest.approx(screed + 0.2)                # return + s0


def test_new_fire_or_sun_heat_never_becomes_a_lasting_loss():
    """0.108.1, owner's 23 Dec: 2.02 -> 2.68 kW learned while the fire burned moved the lasting part from
    +0.09 to -0.48 kW and the plan by 13 kWh."""
    o = _observer(WRONG, 0.28)
    o.state["last_input"].update(fireplace=0.87, pv_kw=5.0)
    o.transfer(WRONG, replace(WRONG, gfp=WRONG.gfp + 0.66, gpv=WRONG.gpv * 1.2), "test")
    assert o.x[2] == pytest.approx(0.28) and o.slow_dist == pytest.approx(0.14)


# 0.108.1: the change may come at any moment, whatever changes
STEP = 600.0
FIRE = replace(HOUSE, gfp=2.0, kv=0.1)


def _house(days, pattern=None):
    """Days of a house: heating with pauses, sun, fires, hot water, airing, a return valve; ``pattern``: heat
    that comes every day at the same hours (coefficients of ``gains``)."""
    rng = np.random.default_rng(3)
    true = replace(FIRE, u=FIRE.u * 1.04, q0=0.1)
    out, room, screed = [], 22.3, 24.5
    for i in range(days * 144):
        h = (i % 144) / 6.0
        day = i // 144 % 5
        fire = 0.8 if day in (1, 3, 4) and 17 <= h < 21 else 0.0
        pv = 4.0 * max(0.0, np.sin((h - 8) / 8 * np.pi)) if 8 <= h < 16 and day != 2 else 0.0
        dhw, heating = 3 <= h < 4, not 10 <= h < 15
        ta = 3.0 + 3.0 * np.sin((h - 9) / 12 * np.pi) - day
        kw = 0.0 if dhw or not heating else 3.2
        t = 1.7e9 + i * STEP
        airing = -0.6 if day == 2 and 7 <= h < 7.6 else 0.0
        inlet, valve = screed - true.s0, 1.0 if 5 <= h < 9 else 0.0
        out.append((t, Measurement(room=round(room + airing + rng.normal(0, 0.01), 2), outdoor=ta, outlet=inlet + kw * 1.2,
                                   inlet=inlet, power_kw=kw, flow_lpm=15.0, pv_kw=pv, sun=0.0, fireplace=fire, dhw=dhw,
                                   valve=valve, valve_ret_k=0.0), kw))
        gain = float(tn.gains_kw(true, pv, 0.0, fire, afternoon_share=tn.afternoon(t)))
        gain += gains.value_at(pattern, t + STEP / 2)
        room, screed = tn.step(true, room, screed, ta, gain, kw - true.kv * valve, 1 / 6)
    return out


@pytest.fixture(scope="module")
def house():
    return _house(5)


def _all_along(house, p, profile=None):
    """The observer with one set from the start: (states, log rows)."""
    o, states, rows = Observer(), [], []
    o.profile = profile
    for k, (t, m, _) in enumerate(house):
        info = o.observe(t, m, p, house[k - 1][2] if k else None)
        rows.append({"_t": t, "meas": m.as_log(), "observer": info,
                     "state": {"room": o.x[0], "screed": o.x[1], "dist_kw": o.x[2], "dist_slow_kw": o.slow_dist,
                               "sd_dist": o.dist_sd()}})
        states.append(copy.deepcopy(o.state))
    return states, rows


def _kwh(state):
    return float(np.sum(disturbance_series(state["x"][2], state["dist_slow"], 144))) / 6.0


@pytest.fixture(scope="module")
def reference(house):
    return _all_along(house, FIRE)[0]


# day 5: standstill in the sun, heating at night, fire, hot water; day 3: airing
MOMENTS = {"sun": 4 * 144 + 72, "heating": 4 * 144 + 12, "fire": 4 * 144 + 6 * 19, "hot water": 4 * 144 + 21,
           "airing": 2 * 144 + 6 * 7 + 3, "after": 5 * 144 - 1}
CHANGES = {"nothing": {}, "fire": {"gfp": 1.3}, "sun": {"gpv": FIRE.gpv * 1.25}, "loss": {"u": FIRE.u * 0.93},
           "screed to room": {"r": FIRE.r * 1.1}, "offset": {"s0": FIRE.s0 + 0.3}, "base load": {"q0": FIRE.q0 + 0.2},
           "return valve": {"kv": 0.3}, "capacity": {"cr": FIRE.cr * 1.1},
           "all": {"gfp": 1.5, "u": 0.125, "r": 1.0, "s0": 0.0, "gpv": FIRE.gpv * 0.9}}


@pytest.mark.parametrize("change", CHANGES)
def test_after_any_change_the_value_is_that_of_the_new_set(house, reference, change):
    old = replace(FIRE, **CHANGES[change])
    states, rows = _all_along(house, old)
    for name, i in MOMENTS.items():
        o = Observer(copy.deepcopy(states[i]))
        since = rows[i]["_t"] - 72 * 3600.0
        hours = o.replay([r for r in rows[:i + 1] if r["_t"] >= since], old, FIRE, "test")
        assert hours and hours > 50, name
        # close to the new set's own value, and much closer than the number kept as it was
        error, kept = (abs(_kwh(s) - _kwh(reference[i])) for s in (o.state, states[i]))
        assert error < 2.5 and error < 0.6 * kept + 0.5, (change, name, error, kept)
        assert o.x[1] == pytest.approx(reference[i]["x"][1], abs=0.05), (change, name)
        assert o.x[0] == states[i]["x"][0] and o.state["obs"] == states[i]["obs"] and o.in_dip == (name == "airing")


def test_replay_needs_enough_log(house):
    states, rows = _all_along(house[:100], FIRE)
    new = replace(FIRE, gfp=1.0)

    def run(rs):
        o = Observer(copy.deepcopy(states[-1]))
        done = o.replay(rs, FIRE, new, "test")
        assert done or o.state == states[-1]                    # nothing half done
        return done
    assert run(rows) == pytest.approx(16.5)
    assert run([]) is None and run(rows[-60:]) is None          # below 12 h
    assert run(rows[:-6]) is None                               # the last hour is missing
    assert run(rows[:20] + rows[60:]) == pytest.approx(16.5)    # a gap of hours in between
    assert run([dict(r, state=None) for r in rows]) is None
    assert Observer().replay(rows, FIRE, new, "test") is None


def test_replay_forgets_the_value_it_starts_from():
    """0.109.0: the owner's log of three days ended at +0.26 kW, because the first row said +0.6 kW."""
    states, rows = _all_along(_house(15), FIRE)
    new = replace(FIRE, u=FIRE.u * 0.95)
    right = _all_along(_house(15), new)[0][-1]["x"][2]

    def left(rs, off):
        first = dict(rs[0], state=dict(rs[0]["state"], dist_kw=rs[0]["state"]["dist_kw"] + off,
                                       dist_slow_kw=rs[0]["state"]["dist_slow_kw"] + off))
        o = Observer(copy.deepcopy(states[-1]))
        assert o.replay([first] + rs[1:], FIRE, new, "test")
        return o.x[2] - right
    two_weeks, three_days = rows[-2016:], rows[-432:]
    assert max(abs(left(two_weeks, off)) for off in (-0.4, 0.0, 0.4)) < 0.05
    assert left(three_days, 0.4) - left(three_days, -0.4) > 0.2                 # why it reads two weeks


def test_replay_takes_the_valve_of_the_set_in_charge(house, reference):
    """The log holds the heat without the return valve's share: of the set of that time, not of the first one."""
    first, second = replace(FIRE, kv=0.6), replace(FIRE, kv=0.0)
    o, rows = Observer(), []
    for k, (t, m, _) in enumerate(house):
        if k == 300:
            o.transfer(first, second, "test")
        info = o.observe(t, m, first if k < 300 else second, house[k - 1][2] if k else None)
        rows.append({"_t": t, "meas": m.as_log(), "observer": info,
                     "state": {"room": o.x[0], "screed": o.x[1], "dist_kw": o.x[2], "dist_slow_kw": o.slow_dist,
                               "sd_dist": o.dist_sd()}})
    sets = [(house[0][0], first), (house[300][0], second)]
    known, unknown = Observer(copy.deepcopy(o.state)), Observer(copy.deepcopy(o.state))
    assert known.replay(rows, second, FIRE, "test", sets) and unknown.replay(rows, first, FIRE, "test")
    error, wrong = (abs(_kwh(s.state) - _kwh(reference[-1])) for s in (known, unknown))
    assert error < 0.3 and error < 0.5 * wrong


def test_replay_reads_the_fire_with_the_new_t0(house, monkeypatch):
    """The heat and the temperature t0 are learned together; the log holds the share of the old one."""
    monkeypatch.setattr(fireplace, "configured", lambda: True)
    monkeypatch.setattr(fireplace, "t0_of", lambda *a: 40.0)
    states, rows = _all_along(house[:100], FIRE)
    rows = [dict(r, meas=dict(r["meas"], fire_temp=56.0, fireplace=0.9)) for r in rows]
    o = Observer(copy.deepcopy(states[-1]))
    assert o.replay(rows, FIRE, FIRE, "test")
    assert o.state["last_input"]["fireplace"] == pytest.approx(fireplace.share(56.0, 40.0), abs=1e-3)


def test_a_tiny_change_of_the_fire_heat_changes_nothing():
    o = _observer(WRONG, 0.577)
    o.transfer(WRONG, replace(WRONG, gfp=WRONG.gfp + 0.001), "test")
    assert o.x[2] == pytest.approx(0.577) and o.slow_dist == pytest.approx(0.2885)
    assert not Observer().transfer(WRONG, HOUSE, "not ready")


@pytest.mark.parametrize("keep", [False, True])
def test_cycle_resets_or_carries_over(keep):
    config.set_option("two_node_params_source", "config")
    config.set_option("two_node_disturbance_keep", keep)
    ft = cycle.FloorTwin(FakeHA(dict(BASE, **{"sensor.room": 22.3, "input_number.target": 22.3})))
    t0 = END.timestamp()
    ft.run_cycle(t0)
    assert "params_set" not in ft.run_cycle(t0 + 600)
    ft.observer.state["x"][2] = 0.9
    ft.observer.state["P"][2] = [0.0, 0.0, 1e-6]
    config.set_option("two_node_gfp", float(config.TWO_NODE_GFP) + 0.001)
    row = ft.run_cycle(t0 + 1200)
    if keep:
        assert "observer_rebased" not in row and row["observer_transfer"] == {"from": 0.9, "to": 0.9, "hours": None}
        assert row["state"]["dist_kw"] > 0.7
    else:
        assert row["observer_rebased"] == "parameter set changed" and "observer_transfer" not in row
        assert abs(row["state"]["dist_kw"]) < 0.2


@pytest.mark.parametrize("log", [True, False])
def test_a_new_fire_heat_during_a_fire_keeps_the_plan(log, monkeypatch, tmp_path):
    """The whole cycle: the options change while the fire burns, with and without a cycle log."""
    monkeypatch.setattr(config, "DATA_DIR", str(tmp_path / "w"))
    config.set_option("two_node_params_source", "config")
    config.set_option("two_node_disturbance_keep", True)
    config.set_option("two_node_gfp", 1.0)
    ha = FakeHA(dict(BASE, **{"sensor.room": 22.3, "input_number.target": 22.3}))
    ft = cycle.FloorTwin(ha)
    t0 = END.timestamp()
    for k in range(76):
        if k == 70:
            ha.values["binary_sensor.fire"] = "on"
        ft.run_cycle(t0 + 600 * k)
    if not log:
        os.remove(ft.log_path)
    slow = ft.observer.slow_dist
    config.set_option("two_node_gfp", 1.8)
    row = ft.run_cycle(t0 + 600 * 76)
    assert ft.observer.state["last_input"]["fireplace"] > 0.5
    assert (row["observer_transfer"]["hours"] or 0) == pytest.approx(12.5 if log else 0, abs=0.1)
    assert abs(ft.observer.slow_dist - slow) < 0.1                 # before: -0.8 kW
    assert row["state"]["sd_dist"] > 0


def test_the_wrong_value_is_repaired_once_after_the_update(monkeypatch, tmp_path):
    monkeypatch.setattr(config, "DATA_DIR", str(tmp_path / "w"))
    config.set_option("two_node_params_source", "config")
    config.set_option("two_node_disturbance_keep", True)
    ft = cycle.FloorTwin(FakeHA(dict(BASE, **{"sensor.room": 22.3, "input_number.target": 22.3})))
    t0 = END.timestamp()
    for k in range(76):
        ft.run_cycle(t0 + 600 * k)
    good = ft.observer.slow_dist

    def spoil():
        ft.observer.state["x"][2] -= 0.6
        ft.observer.state["dist_slow"] -= 0.6
    spoil()
    row = ft.run_cycle(t0 + 600 * 76)
    assert "observer_transfer" not in row and ft.observer.slow_dist < good - 0.4         # only after an update
    ft.observer.state["dist_slow"] = good
    ft.observer.state["x"][2] = good
    del ft.state["dist_replay_01090"]
    spoil()
    row = ft.run_cycle(t0 + 600 * 77)
    assert row["observer_transfer"]["hours"] > 12 and abs(ft.observer.slow_dist - good) < 0.1
    config.set_option("two_node_disturbance_keep", False)                                # off: nothing is touched
    del ft.state["dist_replay_01090"]
    assert "observer_transfer" not in ft.run_cycle(t0 + 600 * 78) and ft.state["dist_replay_01090"]


# ------------------------------------------------------------------ the page
def test_the_page_shows_both_with_results(monkeypatch):
    view = {f["option"]: f for f in development.view()["features"]}
    both = [view["two_node_disturbance_keep"], view["two_node_fit_heat_balance"]]
    assert all(not f["on"] and f["results"] is None and f["live"] and f["measured"] for f in both)
    night = {"u": 0.12, "mae_4h": 0.1, "mae_24h": 0.3, "heat_kw": 0.7, "curve": {"-10": 30.2, "0": 27.8, "10": 25.3}}
    fit._write_json(fit._path(fit.BALANCE_FILE), {"nights": [
        {"day": f"2026-12-{d}", "ordinary": night, "balance": dict(night, mae_24h=m)} for d, m in ((20, 0.1), (21, None))]})
    res = development.balance_results()
    assert res["rows"][2][1:] == ["0,300 K", "0,100 K"] and len(res["rows"]) == 7

    def broken():
        raise ValueError("x")
    monkeypatch.setattr(development, "FEATURES", [replace(development.FEATURES[0], results=broken)])
    assert development.view()["features"][0]["results"] is None


def test_changes_are_counted_from_the_log(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DATA_DIR", str(tmp_path))
    now = pd.Timestamp.now(tz="UTC")
    rows = [{"ts": (now - pd.Timedelta(days=20)).isoformat(), "state": {"dist_kw": 0.1}, "observer_rebased": "x"},
            {"ts": (now - pd.Timedelta(hours=5)).isoformat(), "state": {"dist_kw": 0.6}},
            {"ts": (now - pd.Timedelta(hours=4)).isoformat(), "state": {"dist_kw": 0.0}, "observer_rebased": "x"},
            {"ts": (now - pd.Timedelta(hours=3)).isoformat(), "state": {"dist_kw": 0.2},
             "observer_transfer": {"from": 0.2, "to": 0.25}}]
    (tmp_path / "floortwin_log.jsonl").write_text("\n".join(json.dumps(r) for r in rows) + "\n")
    res = development.keep_results()
    assert [r[1:] for r in res["rows"]] == [["1", "0,60 kW", "0,60 kW"], ["1", "0,05 kW", "0,05 kW"]]
