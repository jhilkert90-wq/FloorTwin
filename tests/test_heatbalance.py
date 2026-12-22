"""0.99.0, under trial: the second parameter set with the heat balance, the disturbance kept."""

import json
import os
from dataclasses import replace

import numpy as np
import pandas as pd
import pytest

from floortwin import config, cycle, development, fit, gains, heatbalance, missingheat
from floortwin import data as tdd
from floortwin import model as tn
from floortwin.observer import Measurement, Observer, active_params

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


def _room_heat(p, x, t):
    return ((x[1] - x[0]) / p.r - p.u * (x[0] - M.outdoor) + x[2]
            + float(tn.gains_kw(p, M.pv_kw, 0.0, 0.0, afternoon_share=tn.afternoon(t))))


def test_transfer_keeps_the_heat_of_the_room():
    o = _observer(WRONG, 0.4)
    before = _room_heat(WRONG, o.x, 1.0e9)
    new = replace(HOUSE, s0=WRONG.s0 + 0.2)
    screed = o.x[1]
    assert o.transfer(WRONG, new, "test")
    assert _room_heat(new, o.x, 1.0e9) == pytest.approx(before)
    assert o.x[1] == pytest.approx(screed + 0.2)                # return + s0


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
        assert "observer_rebased" not in row and row["observer_transfer"] == {"from": 0.9, "to": 0.9}
        assert row["state"]["dist_kw"] > 0.7
    else:
        assert row["observer_rebased"] == "parameter set changed" and "observer_transfer" not in row
        assert abs(row["state"]["dist_kw"]) < 0.2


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
