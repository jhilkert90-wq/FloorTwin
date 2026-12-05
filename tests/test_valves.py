"""0.42.0: return valves (owner's basement heating valve) – grid, fit, observer, forecast, import."""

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


def test_observer_ignores_the_return_while_a_valve_is_open_and_shortly_after():
    o = Observer()
    p = tn.TwoNodeParams()
    o.observe(0.0, _m(0.0), p, 2.0)
    assert o.observe(300.0, _m(0.0), p, 2.0)["screed_measured"] is True
    assert o.observe(600.0, _m(1.0, inlet=21.0), p, 2.0)["screed_measured"] is False
    assert o.observe(900.0, _m(0.0), p, 2.0)["screed_measured"] is False          # just closed
    assert o.observe(900.0 + valves.HOLD_S + 400.0, _m(0.0), p, 2.0)["screed_measured"] is True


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


def test_forecast_adds_the_expected_valve_loss(valve_cfg):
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
    d = gain0 - gain_kv
    assert d[0] == pytest.approx(1.0) and d[-1] == pytest.approx(0.5)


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
