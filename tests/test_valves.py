"""0.42.0: return valves (owner's basement heating valve) – grid, fit, observer, forecast, import."""

import json
import os
from dataclasses import replace
from datetime import datetime, timezone

import numpy as np
import pandas as pd
import pytest

from floortwin import config, fit, valves
from floortwin import data as tdd
from floortwin import model as tn
from floortwin.observer import Measurement, Observer

from .test_fit import END


@pytest.fixture
def valve_cfg(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DATA_DIR", str(tmp_path))
    config.set_option("return_valve_entities", "binary_sensor.keller_ug_hkv, binary_sensor.other")
    yield
    config.set_option("return_valve_entities", "")


def test_entities_from_the_comma_list(valve_cfg):
    assert valves.entities() == ["binary_sensor.keller_ug_hkv", "binary_sensor.other"]
    em = fit.entity_map()
    assert em["valve0"] == "binary_sensor.keller_ug_hkv" and em["valve1"] == "binary_sensor.other"


def test_grid_valve_column_is_the_share_of_any_open_valve():
    t0 = pd.Timestamp("2026-12-01T00:00Z")
    ev = {k: [(t0, 21.0)] for k in ("room", "outdoor", "outlet", "inlet")}
    ev["power_w"] = [(t0, 2000.0)]
    ev["valve0"] = [(t0, 0.0), (t0 + pd.Timedelta(minutes=10), 1.0), (t0 + pd.Timedelta(minutes=15), 0.0)]
    ev["valve1"] = [(t0, 0.0), (t0 + pd.Timedelta(minutes=30), 1.0), (t0 + pd.Timedelta(minutes=40), 0.0)]
    g = tdd.grid_from_events(ev, t0, t0 + pd.Timedelta(hours=1))
    v = g["valve"]
    assert v.loc[t0 + pd.Timedelta(minutes=20)] == pytest.approx(0.5)
    assert v.loc[t0 + pd.Timedelta(minutes=40)] == pytest.approx(1.0)
    assert v.loc[t0 + pd.Timedelta(minutes=60)] == pytest.approx(0.0)


def test_old_grids_get_a_closed_valve():
    g = tdd.finalize(pd.DataFrame({"RT": [21.0], "AT": [0.0], "VLT": [28.0], "RLT": [25.0], "P": [2.0],
                                   "PV": [0.0]}, index=[END]))
    assert g["valve"].iloc[0] == 0.0
    merged = fit.upsert(fit.empty_store(), g.drop(columns=["valve"]))
    assert merged["valve"].iloc[0] == 0.0


def _valve_grid(p, days=10.0, seed=4):
    """Synthetic house where a basement valve opens 2 h every 8 h and takes p.kv from the screed."""
    rng = np.random.default_rng(seed)
    n = int(days * 144)
    idx = pd.date_range(END - pd.Timedelta(minutes=10 * (n - 1)), END, freq="10min")
    hours = np.arange(n) / 6.0
    ta = 2.0 + 6.0 * np.sin(2 * np.pi * (hours - 9) / 24)
    valve = ((hours % 8) < 2).astype(float)
    tr, ts = 22.3, tn.steady_state(p, 22.3, ta[0], p.q0)["slab"]
    outlet, rows = 28.0, []
    for k in range(n):
        ss = tn.steady_state(p, 22.3, ta[k], p.q0)["outlet"]
        outlet = 0.9 * outlet + 0.1 * (ss + 1.5 * (22.3 - tr) + rng.normal(0, 0.8))
        power = float(tn.planned_power(p, outlet, ts))
        ts_prev = ts
        tr, ts = tn.step(p, tr, ts, ta[k], p.q0, power - p.kv * valve[k])
        heating = power > 0.05
        ret = ts - p.s0
        rows.append({"RT": tr + rng.normal(0, 0.005), "AT": ta[k], "VLT": ts_prev + power / p.kw if heating else ret,
                     "RLT": ret, "P": power, "PV": 0.0, "sun": 0.0, "fireplace": 0.0, "dhw": 0.0,
                     "heating": float(heating), "ok": True, "valve": valve[k]})
    return pd.DataFrame(rows, index=idx)


def test_kv_is_learned_from_a_known_diverted_heat():
    true = replace(tn.TwoNodeParams(), kv=1.2)
    g = _valve_grid(true)
    end = g.index.max()
    w = tdd.Windows(g, tdd.window_starts(g, g.index.min(), end, every=3))
    start = replace(true, kv=0.0)
    got = tdd.fit(w, start, fixed=("gpv", "bl", "cr", "cs", "r", "eta"))
    assert got.kv == pytest.approx(1.2, abs=0.25)
    assert np.abs(tdd.predict(got, w) - w.obs).mean() < np.abs(tdd.predict(start, w) - w.obs).mean()


def test_kv_stays_fixed_without_valve_time(monkeypatch):
    from .test_fit import TRUE, synthetic_grid
    g = synthetic_grid(TRUE, days=12.0)
    monkeypatch.setattr(fit, "_now", lambda: END.to_pydatetime())
    config.set_option("two_node_fit_validation_days", 2)
    try:
        res = fit.fit_once(g, now=END)
    finally:
        config.set_option("two_node_fit_validation_days", 4)
    assert "kv" in res.get("fixed", []) and res.get("valve_share") == 0.0


def _m(valve, inlet=24.0):
    return Measurement(room=21.0, outdoor=0.0, outlet=28.0, inlet=inlet, power_kw=2.0, flow_lpm=None,
                       pv_kw=0.0, sun=0.0, fireplace=0.0, dhw=False, valve=valve)


def test_observer_keeps_measuring_the_screed_while_a_valve_is_open(tmp_path, monkeypatch):
    """0.53.0, owner 2026-12-08: the cold basement return lowers the water of all rooms – the screed
    measurement goes on, shifted by the learned return effect and with a wider error."""
    import json, os
    monkeypatch.setattr(config, "DATA_DIR", str(tmp_path))
    config.set_option("return_valve_entities", "binary_sensor.keller_ug_hkv")
    try:
        os.makedirs(fit.data_dir(), exist_ok=True)
        with open(os.path.join(fit.data_dir(), valves.PROFILE_FILE), "w") as fh:
            json.dump({"entities": [{"entity": "binary_sensor.keller_ug_hkv", "kv": 0.2, "ret": -0.4,
                                     "status": "ok"}]}, fh)
        o = Observer()
        p = tn.TwoNodeParams()
        o.observe(0.0, _m(0.0), p, 2.0)
        r0 = o.observe(300.0, _m(0.0), p, 2.0)
        assert r0["screed_measured"] is True and r0["valve_return_corr_k"] is None
        r1 = o.observe(600.0, _m(1.0, inlet=23.6), p, 2.0)
        assert r1["screed_measured"] is True and r1["valve_return_corr_k"] == pytest.approx(-0.4)
        # the corrected return (23.6 + 0.4) is the same screed as before: hardly a jump
        a, b = Observer(), Observer()
        for o2, inlet, v in ((a, 24.0, 0.0), (b, 23.6, 1.0)):
            o2.observe(0.0, _m(0.0), p, 2.0)
            o2.observe(300.0, _m(v, inlet=inlet), p, 2.0)
        assert b.x[1] == pytest.approx(a.x[1], abs=0.02)
        # just closed: measured, but with the wider error (the step pulls less)
        assert o.observe(900.0, _m(0.0), p, 2.0)["valve_return_corr_k"] == pytest.approx(0.0)
        assert o.observe(900.0 + valves.HOLD_S + 400.0, _m(0.0), p, 2.0)["valve_return_corr_k"] is None
    finally:
        config.set_option("return_valve_entities", "")


def test_without_a_learned_shift_the_return_is_used_as_it_is():
    o = Observer()
    p = tn.TwoNodeParams()
    o.observe(0.0, _m(0.0), p, 2.0)
    r = o.observe(300.0, _m(1.0, inlet=23.0), p, 2.0)
    assert r["screed_measured"] is True and r["valve_return_corr_k"] == pytest.approx(0.0)


def test_observer_books_the_diverted_heat_on_the_screed():
    p0, p1 = tn.TwoNodeParams(), replace(tn.TwoNodeParams(), kv=2.0)
    res = []
    for p in (p0, p1):
        o = Observer()
        o.observe(0.0, _m(1.0), p, 0.0)
        for k in range(1, 13):
            o.observe(300.0 * k, _m(1.0), p, 0.0)
        res.append(o.x[1])
    assert res[1] < res[0] - 0.05


def test_forecast_takes_the_expected_valve_heat_from_the_screed(valve_cfg):
    # 0.92.3: the room gains stay as they are; the valve share is a separate series that the
    # simulation takes from the screed (as model, observer and fit do)
    from floortwin import forecast

    class HA:
        def get_state(self, *a, **k):
            return None
    prof = {"status": "ok", "hourly_share": [0.5] * 24, "mean_share": 0.5, "days": 14}
    import json, os
    os.makedirs(fit.data_dir(), exist_ok=True)
    with open(os.path.join(fit.data_dir(), valves.PROFILE_FILE), "w") as fh:
        json.dump(prof, fh)
    m = _m(1.0)
    now = datetime(2026, 12, 4, 6, tzinfo=timezone.utc)
    p = replace(tn.TwoNodeParams(), kv=1.0)
    _, gain_kv = forecast.horizon_inputs(p, m, HA(), {}, 6, now=now)
    _, gain0 = forecast.horizon_inputs(tn.TwoNodeParams(), m, HA(), {}, 6, now=now)
    assert np.allclose(gain_kv, gain0)
    v = forecast.valve_steps(p, m, 6, now)
    assert len(v) == len(gain0) and v[0] == pytest.approx(1.0) and v[-1] == pytest.approx(0.5)
    assert forecast.valve_steps(tn.TwoNodeParams(), m, 6, now) is None          # kv = 0
    assert forecast.sink_mean_kw(p, v, 0, 1) == pytest.approx(1.0)
    assert forecast.sink_mean_kw(tn.TwoNodeParams(), v, 0, 1) == 0.0


def test_valve_heat_at_the_screed_cools_the_room_slowly():
    # 0.92.3 (review B1): the same kW taken from the screed instead of the room – the room falls
    # through the screed's time constant, and over a day nearly the same heat is missing
    p = replace(tn.TwoNodeParams(), kv=1.0)
    n = int(round(24 / tn.STEP_H))
    ta, gain = np.zeros(n), np.zeros(n)
    tr0, ts0 = tn.simulate(p, 22.0, 24.0, ta, gain, power=np.full(n, 3.0))
    tr_s, ts_s = tn.simulate(p, 22.0, 24.0, ta, gain, power=np.full(n, 3.0), valve=np.ones(n))
    tr_r, _ = tn.simulate(p, 22.0, 24.0, ta, gain - 1.0, power=np.full(n, 3.0))
    k1 = int(round(1.0 / tn.STEP_H)) - 1
    drop_s, drop_r = tr0[k1] - tr_s[k1], tr0[k1] - tr_r[k1]
    assert 0.0 < drop_s < 0.5 * drop_r                # first hour: much slower through the screed
    assert ts_s[k1] < ts0[k1] - 0.05                  # the screed carries it
    assert tr0[-1] - tr_s[-1] == pytest.approx(tr0[-1] - tr_r[-1], rel=0.25)   # a day later: similar


def test_controller_and_plan_see_the_valve_heat_as_screed_load():
    from floortwin import controller, loadforecast, storage
    p = replace(tn.TwoNodeParams(), kv=1.0)
    ctrl = {}
    c0 = controller.cascade(p, dict(ctrl), 0.0, 22.0, 22.0, 24.0, 0.0, 0.0, bounds=(18.0, 40.0))
    c1 = controller.cascade(p, dict(ctrl), 0.0, 22.0, 22.0, 24.0, 0.0, 0.0, bounds=(18.0, 40.0), sink_ff=1.0)
    assert c1["power_kw"] == pytest.approx(c0["power_kw"] + 1.0, abs=0.05)
    assert c1["valve_sink_kw"] == pytest.approx(1.0) and "valve_sink_kw" not in c0
    n = int(round(24 / tn.STEP_H))
    ta, gain = np.zeros(n), np.zeros(n)
    h0 = loadforecast.simulate_heat(p, 22.0, 24.0, ta, gain, 22.0, 0.0, (18.0, 40.0))
    h1 = loadforecast.simulate_heat(p, 22.0, 24.0, ta, gain, 22.0, 0.0, (18.0, 40.0), valve=np.ones(n))
    assert float(np.mean(h1)) == pytest.approx(float(np.mean(h0)) + 1.0, abs=0.15)


def test_profile_by_hour(valve_cfg):
    idx = pd.date_range("2026-12-01", periods=3 * 144, freq="10min", tz="UTC")
    store = pd.DataFrame({"valve": (idx.hour == 5).astype(float)}, index=idx)
    out = valves.learn_profile(store, now=idx[-1])
    assert out["status"] == "ok" and max(out["hourly_share"]) == pytest.approx(1.0)
    assert valves.load_profile()["mean_share"] == pytest.approx(1 / 24, abs=0.01)


def test_import_target_uses_the_first_valve(valve_cfg):
    from floortwin import influx_import as ii
    assert ii.TARGETS["return_valve_entities"] == "binary"
    assert ii.option_entity("return_valve_entities") == "binary_sensor.keller_ug_hkv"
    assert ii.suggest("binary_sensor.keller_ug_hkv") == "return_valve_entities"


def test_old_auto_params_without_kv_still_load(tmp_path, monkeypatch):
    import json, os
    monkeypatch.setattr(config, "DATA_DIR", str(tmp_path))
    os.makedirs(fit.data_dir(), exist_ok=True)
    params = {k: getattr(tn.TwoNodeParams(), k) for k in tdd.PARAM_KEYS if k != "kv"}
    with open(os.path.join(fit.data_dir(), fit.PARAMS_FILE), "w") as fh:
        json.dump({"params": params}, fh)
    p = fit.load_auto_params()
    assert p is not None and p.kv == 0.0


# ---------------------------------------------------------------------------
# 0.53.0: every switched circuit on its own (return valves, room thermostats)
# ---------------------------------------------------------------------------
def _two_circuit_store(days=30, seed=7):
    """Heating rows: circuit 0 (basement) takes 0.3 kW and lowers the return by 0.4 K, circuit 1
    (a room thermostat) moves only the return (+0.2 K); outdoor and supply vary."""
    rng = np.random.default_rng(seed)
    n = days * 144
    idx = pd.date_range("2026-11-01", periods=n, freq="10min", tz="UTC")
    h = np.arange(n) / 6.0
    at = 2.0 + 5.0 * np.sin(2 * np.pi * h / 24) + rng.normal(0, 0.3, n)
    vl = 30.0 - 0.3 * at + rng.normal(0, 0.3, n)
    v0 = ((h % 7) < 2).astype(float)
    v1 = (((h + 3) % 5) < 1.5).astype(float) * (1 - v0)
    p = 4.0 - 0.15 * at + 0.3 * v0 + rng.normal(0, 0.05, n)
    rl = vl - 3.0 - 0.4 * v0 + 0.2 * v1 + rng.normal(0, 0.05, n)
    return pd.DataFrame({"RT": 22.0, "AT": at, "VLT": vl, "RLT": rl, "P": p, "PV": 0.0, "sun": 0.0,
                         "fireplace": 0.0, "dhw": 0.0, "heating": 1.0, "ok": True,
                         "valve": np.maximum(v0, v1), "valve_0": v0, "valve_1": v1}, index=idx)


def test_each_circuit_gets_its_own_direct_estimate(valve_cfg):
    store = _two_circuit_store()
    e0, e1 = valves.matched_effect(store, 0), valves.matched_effect(store, 1)
    assert e0["status"] == "ok" and e0["kv"] == pytest.approx(0.3, abs=0.05) and e0["ret"] == pytest.approx(-0.4, abs=0.05)
    assert e1["status"] == "ok" and e1["kv"] == pytest.approx(0.0, abs=0.05) and e1["ret"] == pytest.approx(0.2, abs=0.05)
    prof = valves.learn_profile(store, now=store.index[-1])
    ents = {e["entity"]: e for e in prof["entities"]}
    assert not ents["binary_sensor.keller_ug_hkv"]["no_effect"] and prof["kv_total"] == pytest.approx(0.3, abs=0.05)
    assert ents["binary_sensor.other"]["no_effect"] is False                # it moves the return
    # the model's share: only the circuit that takes heat counts
    eff = valves.effective(store, prof)
    assert eff[store.valve_1 > 0.5].max() < 0.2 and eff[store.valve_0 > 0.5].min() > 0.8
    assert valves.effective_now([1.0, 0.0], prof) > 0.8 and valves.effective_now([0.0, 1.0], prof) < 0.2
    assert valves.return_shift([1.0, 1.0], prof=prof) == pytest.approx(-0.2, abs=0.08)


def test_too_little_open_time_learns_nothing(valve_cfg):
    store = _two_circuit_store(days=2)
    e = valves.matched_effect(store, 0)
    assert e["status"] == "too_little" and e["kv"] == 0.0 and e["open_h"] < valves.MIN_OPEN_HOURS
    assert valves.kv_total({"entities": [e]}) is None


def test_derived_valve_rows_do_not_teach(valve_cfg, monkeypatch):
    """Rows of the data import derived from the basement temperature (0.43.1) are left out."""
    from floortwin import influx_import as ii
    store = _two_circuit_store()
    cut = store.index[len(store) // 2]
    full = valves.matched_effect(store, 0)
    monkeypatch.setattr(ii, "load_manifest", lambda: {"targets": {"return_valve_entities": {
        "derived_from": "Kellertemperatur", "real_from": cut.timestamp()}}})
    assert valves.known_from() == cut
    later = valves.matched_effect(store, 0)
    assert later["open_h"] < full["open_h"]


def test_grid_keeps_each_circuit_with_several(valve_cfg):
    t0 = pd.Timestamp("2026-12-01T00:00Z")
    ev = {k: [(t0, 21.0)] for k in ("room", "outdoor", "outlet", "inlet")}
    ev["power_w"] = [(t0, 2000.0)]
    ev["valve0"] = [(t0, 0.0), (t0 + pd.Timedelta(minutes=10), 1.0), (t0 + pd.Timedelta(minutes=15), 0.0)]
    ev["valve1"] = [(t0, 0.0), (t0 + pd.Timedelta(minutes=30), 1.0), (t0 + pd.Timedelta(minutes=40), 0.0)]
    g = tdd.grid_from_events(ev, t0, t0 + pd.Timedelta(hours=1))
    assert g.loc[t0 + pd.Timedelta(minutes=20), "valve_0"] == pytest.approx(0.5)
    assert g.loc[t0 + pd.Timedelta(minutes=40), "valve_1"] == pytest.approx(1.0)
    assert "valve_1" in tdd.grid_columns()
    stored = fit.upsert(fit.empty_store(), g)
    assert "valve_0" in stored and "valve_1" in stored


def test_fit_starts_kv_at_the_direct_estimate(monkeypatch, tmp_path):
    """0.53.0 diagnosis: the room temperature cannot tell kv from q0 (owner's data: 0 … 0.3 kW
    fit equally well), so the fit is anchored at the direct estimate and not left at 0."""
    import json, os
    true = replace(tn.TwoNodeParams(), kv=1.2)
    g = _valve_grid(true, days=12.0)
    monkeypatch.setattr(config, "DATA_DIR", str(tmp_path))
    monkeypatch.setattr(fit, "_now", lambda: END.to_pydatetime())
    config.set_option("return_valve_entities", "binary_sensor.keller_ug_hkv")
    config.set_option("two_node_fit_validation_days", 2)
    try:
        os.makedirs(fit.data_dir(), exist_ok=True)
        with open(os.path.join(fit.data_dir(), valves.PROFILE_FILE), "w") as fh:
            json.dump({"entities": [{"entity": "binary_sensor.keller_ug_hkv", "kv": 1.1, "ret": 0.0,
                                     "status": "ok"}]}, fh)
        res = fit.fit_once(g, now=END)
    finally:
        config.set_option("two_node_fit_validation_days", 4)
        config.set_option("return_valve_entities", "")
    assert res["kv_anchor"] == pytest.approx(1.1)
    assert res["params_raw"]["kv"] == pytest.approx(1.2, abs=0.3)
    assert "kv" not in (res.get("clipped") or {})


def test_dashboard_lines_per_circuit():
    from floortwin import status_texts as app
    prof = {"days": 14, "kv_total": 0.21, "entities": [
        {"entity": "binary_sensor.keller_ug_hkv", "status": "ok", "kv": 0.21, "ret": -0.2, "open_h": 703, "share": 0.29,
         "no_effect": False},
        {"entity": "binary_sensor.thermostat_az", "status": "ok", "kv": 0.0, "ret": 0.02, "open_h": 50, "share": 0.8,
         "no_effect": True},
        {"entity": "binary_sensor.neu", "status": "too_little", "kv": 0.0, "ret": 0.0, "open_h": 4}]}
    lines = app.valve_lines({"valve_open": [1.0, 0.0, 0.0], "valve_ret_k": -0.2}, prof, 0.2,
                            ["binary_sensor.keller_ug_hkv", "binary_sensor.thermostat_az", "binary_sensor.neu"])
    assert "**offen**" in lines[0] and "0,21 kW" in lines[0] and "29 %" in lines[0]
    assert "kein messbarer Einfluss" in lines[1]
    assert "noch nicht gelernt (4 von 20" in lines[2]
    assert "Estrichmessung läuft weiter" in lines[-1] and "+0,20 K" in lines[-1]


def test_measured_kv_is_taken_alone_when_the_rest_is_not(monkeypatch, tmp_path):
    """0.53.0: on the owner's data the whole set was rejected for "no real improvement" – the
    measured kv is then taken alone, as long as the forecast does not get worse."""
    import json, os
    true = replace(tn.TwoNodeParams(), kv=0.3)
    g = _valve_grid(true, days=12.0)
    monkeypatch.setattr(config, "DATA_DIR", str(tmp_path))
    monkeypatch.setattr(fit, "_now", lambda: END.to_pydatetime())
    monkeypatch.setattr(fit, "MIN_GAIN", 10.0)                    # nothing could beat the current set
    config.set_option("return_valve_entities", "binary_sensor.keller_ug_hkv")
    config.set_option("two_node_fit_validation_days", 2)
    try:
        os.makedirs(fit.data_dir(), exist_ok=True)
        cur = {k: getattr(replace(true, kv=0.0), k) for k in tdd.PARAM_KEYS}
        with open(os.path.join(fit.data_dir(), fit.PARAMS_FILE), "w") as fh:
            json.dump({"params": cur}, fh)
        with open(os.path.join(fit.data_dir(), valves.PROFILE_FILE), "w") as fh:
            json.dump({"entities": [{"entity": "binary_sensor.keller_ug_hkv", "kv": 0.3, "ret": 0.0,
                                     "status": "ok"}]}, fh)
        res = fit.fit_once(g, now=END)
    finally:
        config.set_option("two_node_fit_validation_days", 4)
        config.set_option("return_valve_entities", "")
    assert res["status"] == "kv_updated", res.get("reasons")
    assert res["params_new"]["kv"] == pytest.approx(0.3) and res["params_new"]["cr"] == pytest.approx(cur["cr"], rel=1e-3)
    assert fit.load_auto_params().kv == pytest.approx(0.3)
    from floortwin import report
    kind, text = report.fit_headline({"fit": res, "finished_at": END.isoformat()})
    assert kind == "success" and "abgezweigte Leistung" in text and "0.30 kW" in text.replace(",", ".")


def test_a_valve_that_has_not_moved_for_days_stays_so_for_the_plan():
    """0.121.0: open for eight days was expected 57 % open."""
    idx = pd.date_range("2026-12-14", "2026-12-28", freq="10min", tz="UTC")
    g = pd.Series(np.where(idx >= pd.Timestamp("2026-12-20", tz="UTC"), 1.0, 0.0), index=idx)
    held = valves._steady(g)
    assert held == {"value": 1.0, "hours": pytest.approx(192.0)}
    assert valves._steady(pd.Series(1.0, index=idx))["hours"] == pytest.approx(336.0)
    # 0.121.1: a restart of Home Assistant (a minute without a value, 0.9 in the grid) is no movement
    gaps = g.copy()
    gaps.iloc[[-14 * 6, -100 * 6, -1]] = 0.9
    assert valves._steady(gaps) == {"value": 1.0, "hours": pytest.approx(192.0, abs=0.6)}
    gaps.iloc[-20 * 6:-18 * 6] = 0.0                            # two hours shut are one
    assert valves._steady(gaps)["hours"] == pytest.approx(18.0, abs=0.6)

    config.set_option("return_valve_entities", "binary_sensor.keller_ug_hkv")

    def expected(open_now, hours, steady=True):
        os.makedirs(fit.data_dir(), exist_ok=True)
        with open(os.path.join(fit.data_dir(), valves.PROFILE_FILE), "w") as fh:
            json.dump({"hourly_share": [0.57] * 24, "steady": {"value": 1.0, "hours": hours}}, fh)
        valves._CACHE.clear()
        return valves.expected_steps(24, 1.0, open_now, datetime(2026, 12, 28, tzinfo=timezone.utc), steady=steady)
    assert expected(1.0, 192.0).tolist() == [1.0] * 24
    assert expected(1.0, 192.0, steady=False)[5] == pytest.approx(0.57)       # as before
    assert expected(1.0, 20.0)[5] == pytest.approx(0.57)                       # moved yesterday
    assert expected(0.0, 192.0)[5] == pytest.approx(0.57)                      # moved since the last night
    config.set_option("return_valve_entities", "")
