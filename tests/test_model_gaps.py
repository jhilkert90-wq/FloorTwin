"""0.43.0: airing dips, room dropouts, daily gain profile, afternoon PV gain, kv by open hours."""

import json
import math
import time
from dataclasses import replace
from datetime import datetime, timezone

import numpy as np
import pandas as pd
import pytest

from floortwin import config, fit, forecast, gains
from floortwin import data as tdd
from floortwin import model as tn
from floortwin.observer import Measurement, Observer, disturbance_series

from .test_fit import END, TRUE


# ---------------------------------------------------------------------------
# Room dropouts and airing in the grid
# ---------------------------------------------------------------------------
def test_short_room_jump_is_interpolated_a_real_step_stays():
    rt = np.array([22.0, 22.0, 22.2, 22.2, 22.01, 22.0, 22.0, 22.3, 22.3, 22.3, 22.3, 22.3])
    out = tdd.repair_rt_dropouts(rt)
    assert np.all(np.abs(out[:7] - 22.0) < 0.02)           # dropout gone
    assert np.all(out[7:] == pytest.approx(22.3))           # lasting step kept


def test_airing_dip_is_flagged_until_the_room_is_back():
    rt = np.full(60, 22.0)
    rt[20:24] = [21.8, 21.6, 21.6, 21.7]
    rt[24:30] = np.linspace(21.8, 21.97, 6)
    m = tdd.dip_mask(rt, 0.25, steps=6)                    # one-hour window (before 0.46.0)
    assert not m[:21].any() and m[21:29].any() and not m[30:].any()
    assert not tdd.dip_mask(rt, 0.25, steps=1).any()      # 0.2 K per 10 min: not with a 10-min window
    assert not tdd.dip_mask(rt, 0.0).any()


def test_dip_lasts_at_most_three_hours():
    rt = np.concatenate([np.full(10, 22.0), np.full(50, 21.5)])
    m = tdd.dip_mask(rt, 0.25)
    assert m.sum() == tdd.DIP_MAX_STEPS


def test_windows_with_airing_are_left_out_of_the_fit():
    from .test_fit import synthetic_grid
    g = synthetic_grid(TRUE, days=4.0)
    rt = g["RT"].to_numpy().copy()
    k = len(g) // 2
    rt[k:k + 4] -= 0.4
    g2 = g.assign(RT=rt)
    every = tdd.window_starts(tdd.prepare(g, 0.25), g.index.min(), g.index.max(), every=1)
    fewer = tdd.window_starts(tdd.prepare(g2, 0.25), g.index.min(), g.index.max(), every=1)
    assert len(fewer) < len(every)
    assert not any(i - tdd.DIP_LOOKBACK <= k + 1 <= i + tdd.HORIZON for i in fewer)


# ---------------------------------------------------------------------------
# Observer
# ---------------------------------------------------------------------------
def _m(room, pv=0.0):
    return Measurement(room=room, outdoor=0.0, outlet=28.0, inlet=25.0, power_kw=2.5, flow_lpm=None,
                       pv_kw=pv, sun=0.0, fireplace=0.0, dhw=False)


def test_observer_ignores_an_airing_dip_and_keeps_the_disturbance():
    config.set_option("two_node_airing_drop_k", 0.25)
    o, p = Observer(), TRUE
    t = 0.0
    for _ in range(12):
        o.observe(t, _m(22.0), p, 2.5)
        t += 600.0
    dist0 = o.x[2]
    res = o.observe(t, _m(21.65), p, 2.5)
    assert res["airing"] is True and res["room_measured"] is False
    for room in (21.6, 21.7, 21.8):
        t += 600.0
        res = o.observe(t, _m(room), p, 2.5)
        assert res["airing"] is True
        assert o.x[2] == pytest.approx(dist0, abs=1e-9)
    assert o.x[0] > 21.9                                     # the state follows the model, not the dip
    t += 600.0
    res = o.observe(t, _m(21.98), p, 2.5)
    assert res["airing"] is False and res["room_measured"] is True and o.x[0] == pytest.approx(21.98, abs=0.01)


def test_observer_takes_the_measured_room_after_an_hour_of_dip():
    """0.76.2: a dip that does not come back is real heat loss – after 1 h the observer uses the
    measured room again (owner's log: 7 of 10 dips ran 3 h with a room up to 0.26 K too warm)."""
    config.set_option("two_node_airing_drop_k", 0.25)
    o, p = Observer(), TRUE
    t = 0.0
    for _ in range(12):
        o.observe(t, _m(22.0), p, 2.5)
        t += 600.0
    dist0 = o.x[2]
    assert o.observe(t, _m(21.7), p, 2.5)["airing"] is True
    for k in range(1, tdd.OBSERVER_DIP_MAX_STEPS):
        t += 600.0
        assert o.observe(t, _m(21.7), p, 2.5)["airing"] is True
    assert o.x[0] > 21.8
    t += 600.0
    res = o.observe(t, _m(21.7), p, 2.5)
    assert res["airing"] is False and res["room_measured"] is True
    assert o.x[0] == pytest.approx(21.7, abs=0.01)
    assert o.x[2] == pytest.approx(dist0, abs=0.05)          # the loss is not learned as a disturbance
    assert tdd.DIP_MAX_STEPS == 18                            # the fit's filter keeps its 3 h


def test_airing_needs_the_fall_within_the_window():
    """0.46.0: export 2026-12-07 – 22.66 → 22.58 °C over 40 min after a sunny afternoon is cooling."""
    config.set_option("two_node_airing_drop_k", 0.15)
    try:
        o, p = Observer(), TRUE
        t = 0.0
        for room in (22.0,) * 8 + (21.95, 21.90, 21.86, 21.84):        # 0.16 K in 40 min: no airing
            res = o.observe(t, _m(room), p, 2.5)
            t += 600.0
        assert res["airing"] is False
        res = o.observe(t, _m(21.66), p, 2.5)                          # 0.18 K in 10 min: airing
        assert res["airing"] is True
        config.set_option("two_node_airing_window_min", 60)          # the old one-hour window
        o2 = Observer()
        t = 0.0
        for room in (22.0,) * 8 + (21.95, 21.90, 21.86, 21.84):
            res = o2.observe(t, _m(room), p, 2.5)
            t += 600.0
        assert res["airing"] is True
        rt = np.array([22.0] * 8 + [21.95, 21.90, 21.86, 21.84] + [21.84] * 3)
        assert not tdd.dip_mask(rt, 0.15, steps=1).any() and tdd.dip_mask(rt, 0.15, steps=6).any()
        assert tdd.window_steps(10) == 1 and tdd.window_steps(25) == 2 and tdd.window_steps(90) == 6
    finally:
        config.set_option("two_node_airing_drop_k", 0.25)
        config.set_option("two_node_airing_window_min", 10)


def test_observer_skips_a_single_room_jump_once():
    config.set_option("two_node_airing_drop_k", 0.0)
    try:
        o, p = Observer(), TRUE
        o.observe(0.0, _m(22.0), p, 2.5)
        o.observe(600.0, _m(22.0), p, 2.5)
        assert o.observe(1200.0, _m(22.2), p, 2.5)["room_measured"] is False
        assert o.observe(1800.0, _m(22.2), p, 2.5)["room_measured"] is True      # confirmed: used
    finally:
        config.set_option("two_node_airing_drop_k", 0.25)


# ---------------------------------------------------------------------------
# Afternoon PV gain
# ---------------------------------------------------------------------------
def test_afternoon_switches_at_solar_noon():
    day = pd.Timestamp("2026-06-01", tz="UTC").timestamp()
    assert tn.afternoon(day + 9 * 3600) == 0.0 and tn.afternoon(day + 14 * 3600) == 1.0
    p = replace(TRUE, gpv=1.0, dpv=0.5)
    assert float(tn.gains_kw(p, 2.0, afternoon_share=1.0)) == pytest.approx(3.0 + p.q0)
    assert float(tn.gains_kw(p, 2.0)) == pytest.approx(2.0 + p.q0)


def _sun_grid(p, days=10.0, seed=3):
    rng = np.random.default_rng(seed)
    n = int(days * 144)
    idx = pd.date_range(END - pd.Timedelta(minutes=10 * (n - 1)), END, freq="10min")
    hours = (np.array([t.timestamp() for t in idx]) / 3600.0) % 24.0
    ta = 4.0 + 5.0 * np.sin(2 * np.pi * (hours - 9) / 24)
    pv = np.clip(np.sin(np.pi * (hours - 6) / 12), 0, None) * 3.0 * (0.6 + 0.4 * rng.random(n))
    pm = tn.afternoon([t.timestamp() for t in idx])
    tr, ts = 22.3, tn.steady_state(p, 22.3, ta[0], p.q0)["slab"]
    outlet, rows = 28.0, []
    for k in range(n):
        gain = float(tn.gains_kw(p, pv[k], afternoon_share=pm[k]))
        ss = tn.steady_state(p, 22.3, ta[k], gain)["outlet"]
        outlet = 0.9 * outlet + 0.1 * (ss + 1.5 * (22.3 - tr) + rng.normal(0, 0.8))
        power = float(tn.planned_power(p, outlet, ts))
        ts_prev = ts
        tr, ts = tn.step(p, tr, ts, ta[k], gain, power)
        heating = power > 0.05
        ret = ts - p.s0
        rows.append({"RT": tr + rng.normal(0, 0.005), "AT": ta[k], "VLT": ts_prev + power / p.kw if heating else ret,
                     "RLT": ret, "P": power, "PV": pv[k] * 1000.0, "sun": 0.0, "fireplace": 0.0, "dhw": 0.0,
                     "heating": float(heating), "ok": True, "valve": 0.0})
    return pd.DataFrame(rows, index=idx)


def test_afternoon_pv_gain_is_learned():
    true = replace(TRUE, gpv=0.6, dpv=0.8)
    g = _sun_grid(true)
    w = tdd.Windows(g, tdd.window_starts(g, g.index.min(), g.index.max(), every=3))
    start = replace(true, gpv=1.0, dpv=0.0)
    got = tdd.fit(w, start, fixed=("bl", "cr", "cs", "r", "eta", "kv", "u", "q0"))
    assert got.gpv == pytest.approx(0.6, abs=0.2)
    assert got.gpv + got.dpv == pytest.approx(1.4, abs=0.2)


def test_dpv_stays_fixed_without_sun_and_kv_is_fitted_after_enough_open_hours():
    from .test_fit import synthetic_grid
    g = synthetic_grid(TRUE, days=6.0).assign(PV=0.0)
    w = tdd.Windows(g, tdd.window_starts(g, g.index.min(), g.index.max(), every=3))
    fixed, info = fit.fixed_params(g, w, False)
    assert "dpv" in fixed and "kv" in fixed and info["valve_hours"] == 0.0
    valve = np.zeros(len(g))
    valve[-25 * 6:] = 1.0                       # 25 h open: a share of 17 % here, but 0.5 % of a year would do too
    fixed, info = fit.fixed_params(g.assign(valve=valve), w, False)
    assert "kv" not in fixed and info["valve_hours"] == pytest.approx(25.0)


def test_old_parameter_sets_without_dpv_load(tmp_path, monkeypatch):
    import json
    monkeypatch.setattr(config, "DATA_DIR", str(tmp_path))
    params = {k: getattr(tn.TwoNodeParams(), k) for k in tdd.PARAM_KEYS if k not in ("kv", "dpv")}
    import os
    os.makedirs(fit.data_dir(), exist_ok=True)
    with open(os.path.join(fit.data_dir(), fit.PARAMS_FILE), "w") as fh:
        json.dump({"params": params}, fh)
    p = fit.load_auto_params()
    assert p is not None and p.dpv == 0.0 and p.kv == 0.0


# ---------------------------------------------------------------------------
# Daily gain profile
# ---------------------------------------------------------------------------
@pytest.fixture
def data_dir(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DATA_DIR", str(tmp_path))
    yield tmp_path


def _profile_grid(p, days=12.0, seed=5):
    """House with an extra 0.6 kW from 05 to 09 UTC every day (people, showers)."""
    rng = np.random.default_rng(seed)
    n = int(days * 144)
    idx = pd.date_range(END - pd.Timedelta(minutes=10 * (n - 1)), END, freq="10min")
    hours = (np.array([t.timestamp() for t in idx]) / 3600.0) % 24.0
    extra = np.where((hours >= 5) & (hours < 9), 0.6, 0.0)
    ta = 3.0 + 4.0 * np.sin(2 * np.pi * (hours - 9) / 24)
    tr, ts = 22.3, tn.steady_state(p, 22.3, ta[0], p.q0)["slab"]
    outlet, rows = 28.0, []
    for k in range(n):
        ss = tn.steady_state(p, 22.3, ta[k], p.q0)["outlet"]
        outlet = 0.9 * outlet + 0.1 * (ss + 1.5 * (22.3 - tr) + rng.normal(0, 0.8))
        power = float(tn.planned_power(p, outlet, ts))
        ts_prev = ts
        tr, ts = tn.step(p, tr, ts, ta[k], p.q0 + extra[k], power)
        heating = power > 0.05
        ret = ts - p.s0
        rows.append({"RT": tr + rng.normal(0, 0.003), "AT": ta[k], "VLT": ts_prev + power / p.kw if heating else ret,
                     "RLT": ret, "P": power, "PV": 0.0, "sun": 0.0, "fireplace": 0.0, "dhw": 0.0,
                     "heating": float(heating), "ok": True, "valve": 0.0})
    return pd.DataFrame(rows, index=idx)


def test_gain_curve_is_learned_used_and_peaks_in_the_morning(data_dir):
    config.set_option("two_node_fit_validation_days", 2)
    try:
        g = _profile_grid(TRUE)
        res = gains.learn_profile(g, TRUE, now=g.index.max())
    finally:
        config.set_option("two_node_fit_validation_days", 4)
    assert res["status"] == "ok" and res["active"] is True
    assert res["val_mae_4h"] < res["val_mae_4h_without"]
    prof = np.array(res["hourly_kw"])
    assert abs(prof.mean()) < 0.01                              # no level, only the shape
    assert int(np.argmax(prof)) in range(5, 10)
    assert prof[5:9].mean() - prof[12:24].mean() == pytest.approx(0.6, abs=0.25)
    assert gains.value_now(datetime(2026, 12, 1, 7, tzinfo=timezone.utc)) > 0.2


def test_gain_curve_without_a_pattern_is_not_used(data_dir):
    config.set_option("two_node_fit_validation_days", 2)
    try:
        from .test_fit import synthetic_grid
        g = synthetic_grid(TRUE, days=12.0)
        res = gains.learn_profile(g, TRUE, now=g.index.max())
    finally:
        config.set_option("two_node_fit_validation_days", 4)
    if res["status"] != "skipped":
        assert res["range_kw"] < 0.3 or res["active"] is False
    if not res.get("active"):
        assert gains.value_now() == 0.0


def test_forecast_adds_the_curve_and_takes_its_current_value_out(data_dir, monkeypatch):
    coef = [0.0] * (2 * gains.N_HARMONICS)
    coef[0] = 0.5                                               # 0.5 kW · cos(2π h / 24): peak at 0 h UTC
    monkeypatch.setattr(gains, "load_profile", lambda: {"coef": coef, "active": True})
    now = datetime(2026, 12, 1, 0, 0, tzinfo=timezone.utc)
    assert gains.value_now(now) == pytest.approx(0.5)
    steps = gains.expected_steps(72, now=now)
    assert steps[0] == pytest.approx(0.5, abs=0.01) and steps[-1] == pytest.approx(-0.5, abs=0.01)
    # the current 0.5 kW is in the estimate already: the fading part does not count it twice
    d = disturbance_series(0.5, 0.0, 6, profile_now=0.5)
    assert np.allclose(d, 0.0)
    config.set_option("two_node_gain_profile", False)
    try:
        assert gains.value_now(now) == 0.0 and not gains.expected_steps(6, now=now).any()
    finally:
        config.set_option("two_node_gain_profile", True)


PATTERN = [-0.3, 0.2, 0.0, -0.6, 0.1, 0.0]                    # kW, like the owner's of 24 Dec 2026: 1.3 kW range


def _pattern(monkeypatch, on):
    config.set_option("two_node_profile_observer", on)
    monkeypatch.setattr(gains, "load_profile", lambda: {"coef": PATTERN, "active": True})


@pytest.mark.parametrize("on", [False, True])
def test_the_expected_heat_does_not_depend_on_the_hour(data_dir, monkeypatch, on):
    """0.109.0: a house with a daily pattern the model knows, two weeks.  Without the option the plan's
    unexplained heat runs through the day with the pattern's mirror image."""
    from .test_heatbalance import FIRE, _all_along, _house
    _pattern(monkeypatch, on)
    states, rows = _all_along(_house(14, np.array(PATTERN)), FIRE, gains.observer_coef())
    kwh = [float(np.sum(forecast.disturbance_steps(144, s["x"][2], s["dist_slow"],
                                                   datetime.fromtimestamp(r["_t"], timezone.utc)))) / 6.0
           for s, r in zip(states[-144:], rows[-144:])]
    assert (max(kwh) - min(kwh) < 1.0) if on else (max(kwh) - min(kwh) > 3.0)
    late = [s["x"][2] for s in states[-144:]]
    assert max(late) - min(late) < 0.1


def test_the_option_reaches_cycle_log_and_evaluations(data_dir, monkeypatch, tmp_path):
    from floortwin import cycle, missingheat, planeval
    from .fake_ha import BASE, FakeHA
    monkeypatch.setattr(config, "DATA_DIR", str(tmp_path / "w"))
    t0, got, net = datetime(2026, 12, 1, 3, tzinfo=timezone.utc).timestamp(), {}, {}
    for on in (False, True):
        _pattern(monkeypatch, on)
        ft = cycle.FloorTwin(FakeHA(dict(BASE, **{"sensor.room": 22.3, "input_number.target": 22.3})))
        row = [ft.run_cycle(t0 + 600 * k) for k in range(6)][-1]
        got[on] = row
        net[on] = ft.ha.written["sensor.floortwin_building_load_kw"][1]["current_gains_kw"] - row["state"]["dist_kw"]
        assert (ft.observer.profile is None) != on and "profile" not in ft.observer.state
    assert "profile_kw" not in got[False]["state"]                              # off: the log as before
    now = got[True]["state"]["profile_kw"]
    assert now == pytest.approx(gains.value_at(np.array(PATTERN), t0 + 3000), abs=1e-3) and abs(now) > 0.3
    assert net[True] - net[False] == pytest.approx(now, abs=2e-3)                # the building load's gains of now
    # the replay of a period and the missing heat know that dist_kw does not contain it
    ts = [datetime.fromtimestamp(t0 + 600 * k, timezone.utc).isoformat() for k in range(48)]
    base = {"type": "cycle", "meas": {"room": 22.0, "outdoor": 3.0}, "target": 22.0, "energy": {"heat_kwh": 0.5},
            "storage": {"price": [0.3], "pv_surplus_kw": [0.0]}, "missing_heat_kw": 0.0}
    rows = {n: [dict(base, ts=t, _t=t0 + 600 * k, state=dict({"room": 22.0, "screed": 24.0, "dist_kw": 0.1,
                                                              "dist_slow_kw": 0.1}, **more))
                for k, t in enumerate(ts)] for n, more in (("old", {}), ("new", {"profile_kw": 0.4}))}
    p = tn.TwoNodeParams()
    gain = {n: planeval.hourly_inputs(r, p)["gain"][0] for n, r in rows.items()}
    assert gain["new"] - gain["old"] == pytest.approx(0.4)
    seen = []
    monkeypatch.setattr("floortwin.observer.disturbance_series",
                        lambda d, s, n, profile_now=0.0: seen.append(profile_now) or np.zeros(n))
    for n, r in rows.items():
        path = tmp_path / f"{n}.jsonl"
        path.write_text("".join(json.dumps(x) + "\n" for x in r))
        seen.clear()
        missingheat.evaluate(missingheat.read_rows(str(path), 0.0), p)
        assert seen and (not any(seen)) == (n == "new")


def test_the_card_compares_the_last_day_of_each_way(monkeypatch, tmp_path):
    from floortwin import development
    monkeypatch.setattr(config, "DATA_DIR", str(tmp_path))
    development._EXPECTED.clear()
    assert development.profile_results() is None
    now, log = time.time(), []
    for k in range(96):                                                          # two days before, two days after
        new = k >= 48
        kwh = round(1.0 + (0.2 if new else 5.0) * math.sin(k / 24 * 2 * math.pi), 2)
        log.append({"type": "cycle", "ts": datetime.fromtimestamp(now - (96 - k) * 3600, timezone.utc).isoformat(),
                    "state": dict({"dist_kw": 0.1}, **({"profile_kw": 0.3} if new else {})),
                    "storage": {"unexplained_kwh": kwh}})
    (tmp_path / "floortwin_log.jsonl").write_text("".join(json.dumps(r) + "\n" for r in log) + "broken\n")
    development._EXPECTED.clear()
    rows = development.profile_results()["rows"]
    assert [r[3] for r in rows] == ["10,0 kWh", "0,4 kWh"] and rows[0][1] == "\u22124,0 kWh"
    development._EXPECTED.clear()


def test_no_airing_within_two_hours_after_a_fire():
    """0.80.0: owner's logs – 3 of 16 airing starts came right after a fire; the room falls fast
    as the fire's heat leaves, that is no airing."""
    from dataclasses import replace as dc_replace
    config.set_option("two_node_airing_drop_k", 0.25)
    o, p = Observer(), TRUE
    t = 0.0
    for _ in range(6):
        o.observe(t, dc_replace(_m(22.5), fireplace=1.0), p, 0.0)
        t += 600.0
    for _ in range(6):                                                # fire out, room steady
        o.observe(t, _m(22.5), p, 0.0)
        t += 600.0
    assert o.observe(t, _m(22.2), p, 0.0)["airing"] is False          # 1 h after the fire
    t += 3 * 3600.0                                                    # long after it
    for _ in range(6):
        o.observe(t, _m(22.2), p, 0.0)
        t += 600.0
    assert o.observe(t, _m(21.9), p, 0.0)["airing"] is True
    rt = np.array([22.5] * 20 + [22.2] * 10)
    fire = np.array([1.0] * 12 + [0.0] * 18)
    assert tdd.dip_mask(rt, 0.25, steps=1).any()
    assert not tdd.dip_mask(rt, 0.25, steps=1, fire=fire).any()
