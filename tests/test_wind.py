"""Wind heat loss (0.76.0): units, model term, fit, forecast, observer, store rebuild."""

import json
import os
from dataclasses import replace
from datetime import datetime, timezone

import numpy as np
import pandas as pd
import pytest

from floortwin import config, fit, forecast, wind
from floortwin import data as tdd
from floortwin import model as tn
from floortwin.observer import Measurement, Observer, read_measurement

from .test_fit import END, TRUE, store_cfg, synthetic_grid  # noqa: F401
from .test_fit_sensor_change import _run, entities  # noqa: F401

UW = 0.0045


def windy_grid(p, days=12.0, seed=4):
    """Like ``synthetic_grid`` with a gusty wind (0–7 m/s) taking ``p.uw · wind · (room − outdoor)``."""
    rng = np.random.default_rng(seed)
    n = int(days * 144)
    idx = pd.date_range(END - pd.Timedelta(minutes=10 * (n - 1)), END, freq="10min")
    hours = np.arange(n) / 6.0
    ta = 2.0 + 6.0 * np.sin(2 * np.pi * (hours - 9) / 24) + np.cumsum(rng.normal(0, 0.05, n))
    w = np.clip(3.0 + 2.5 * np.sin(2 * np.pi * hours / 37.0) + rng.normal(0, 0.5, n), 0.0, 8.0)
    tr, ts, outlet, rows = 22.3, tn.steady_state(p, 22.3, ta[0], p.q0)["slab"], 28.0, []
    for k in range(n):
        g = float(p.q0 + tn.wind_gain(p, w[k], tr, ta[k]))
        ss = tn.steady_state(p, 22.3, ta[k], g)["outlet"]
        outlet = 0.9 * outlet + 0.1 * (ss + 1.5 * (22.3 - tr) + rng.normal(0, 0.8))
        power = float(tn.planned_power(p, outlet, ts))
        ts_prev = ts
        tr, ts = tn.step(p, tr, ts, ta[k], float(tn.gains_kw(p, 0.0)) + float(tn.wind_gain(p, w[k], tr, ta[k])), power)
        ret = ts - p.s0
        rows.append({"RT": tr + rng.normal(0, 0.01), "AT": ta[k], "VLT": ts_prev + power / p.kw if power > 0.05 else ret,
                     "RLT": ret, "P": power, "PV": 0.0, "sun": 0.0, "fireplace": 0.0, "dhw": 0.0,
                     "heating": float(power > 0.05), "ok": True, "wind": w[k]})
    return pd.DataFrame(rows, index=idx)


def test_units_and_the_measured_value():
    assert wind.factor("km/h") == pytest.approx(1 / 3.6) and wind.factor("m/s") == 1.0
    assert wind.factor(None) == 1.0 and wind.factor("kn") == pytest.approx(0.514444)
    config.set_option("wind_speed_entity", "sensor.wind")

    class HA:
        get_state = staticmethod(lambda e, s, is_binary=False: float(s[e]["state"]) if e in s else None)

    states = {"sensor.wind": {"state": "18", "attributes": {"unit_of_measurement": "km/h"}}}
    assert wind.now_ms(HA(), states) == pytest.approx(5.0)
    assert read_measurement(HA(), states).wind == pytest.approx(5.0)
    config.set_option("wind_speed_entity", "")
    assert wind.now_ms(HA(), states) is None and read_measurement(HA(), states).wind is None


def test_model_term_cools_with_wind_only():
    p = replace(TRUE, uw=UW)
    assert float(tn.wind_gain(p, 4.0, 22.0, 2.0)) == pytest.approx(-UW * 4 * 20)
    assert float(tn.wind_gain(p, np.nan, 22.0, 2.0)) == 0.0 and float(tn.wind_gain(TRUE, 4.0, 22.0, 2.0)) == 0.0
    g = windy_grid(p, days=4)
    w = tdd.Windows(g, tdd.window_starts(g, g.index[100], g.index[-60]))
    assert (tdd.predict(p, w) < tdd.predict(replace(p, uw=0.0), w)).all()   # more loss → colder


def test_fit_learns_uw_and_fixes_it_without_wind_data():
    p = replace(TRUE, uw=UW)
    g = windy_grid(p)
    train = tdd.Windows(g, tdd.window_starts(g, g.index.min(), g.index.max()))
    fixed = set(tdd.FIT_NAMES) - {"uw", "q0"}
    est = tdd.fit(train, replace(p, uw=0.0), fixed=fixed)
    assert est.uw == pytest.approx(UW, rel=0.25)
    config.set_option("wind_speed_entity", "sensor.wind")
    fx, info = fit.fixed_params(g, train, False)
    assert "uw" not in fx and info["wind_share"] == 1.0
    fx, _ = fit.fixed_params(g.assign(wind=np.nan), train, False)           # no wind values: kept
    assert "uw" in fx
    config.set_option("wind_speed_entity", "")
    assert "uw" in fit.fixed_params(g, train, False)[0]                     # no sensor: kept


def test_forecast_blends_measured_into_the_forecast(monkeypatch):
    now = datetime(2026, 12, 13, 12, 0, tzinfo=timezone.utc)
    t0 = now.timestamp()
    monkeypatch.setitem(forecast._WEATHER_CACHE, "wind", [(t0 + h * 3600.0, 6.0) for h in range(-1, 30)])
    w = forecast.wind_steps(36, 2.0, now)
    assert w[0] == pytest.approx(2.0) and w[9] == pytest.approx(4.0) and w[-1] == pytest.approx(6.0)
    monkeypatch.setitem(forecast._WEATHER_CACHE, "wind", [])
    assert forecast.wind_steps(6, None, now) is None
    assert forecast.wind_steps(6, 3.0, now) == pytest.approx(np.full(6, 3.0))


def test_horizon_gain_and_observer_include_the_wind(monkeypatch):
    p = replace(TRUE, uw=UW)
    now = datetime(2026, 12, 13, 12, 0, tzinfo=timezone.utc)
    monkeypatch.setattr(forecast, "outdoor_hourly", lambda ha, n, v, now=None: [2.0] * (n + 1))
    monkeypatch.setattr(forecast, "pv_hourly_w", lambda states, n, now=None, **k: [0.0] * n)
    monkeypatch.setitem(forecast._WEATHER_CACHE, "wind", [])
    config.set_option("two_node_gain_profile", False)
    m = Measurement(room=22.0, outdoor=2.0, outlet=None, inlet=None, power_kw=0.0, flow_lpm=None, pv_kw=0.0,
                    sun=0.0, fireplace=0.0, dhw=False, wind=5.0)
    _, g_w = forecast.horizon_inputs(p, m, None, {}, 3, now=now)
    _, g_0 = forecast.horizon_inputs(p, replace(m, wind=None), None, {}, 3, now=now)
    assert g_w == pytest.approx(g_0 - UW * 5.0 * 20.0)
    # observer: the wind loss is no longer "unexplained heat"
    def dist(params, wnd):
        o = Observer()
        for k in range(36):
            o.observe(1e9 + 600 * k, replace(m, wind=wnd), params, 0.0)
        return o.x[2]
    assert dist(p, 5.0) > dist(p, None) + 0.05                          # slow by design (sigma 0.001)


def test_new_wind_sensor_rebuilds_without_a_fresh_fit(store_cfg, entities, monkeypatch):  # noqa: F811
    fit.save_store(synthetic_grid(TRUE, days=3.0))
    config.set_option("wind_speed_entity", "sensor.wind")
    seen, summary = _run(monkeypatch, None)
    assert summary["sensor_change"] == {"wind": [None, "sensor.wind"]}
    assert seen["rows_in"] == 0 and seen["fresh"] is False                   # rebuilt, ordinary fit
    config.set_option("wind_speed_entity", "")


def test_ingest_stores_wind_in_m_s(store_cfg, entities):  # noqa: F811
    config.set_option("wind_speed_entity", "sensor.wind")
    t0 = END - pd.Timedelta(hours=6)

    class HA:
        def get_entity(self, e):
            return {"attributes": {"unit_of_measurement": "km/h"}}

        def get_history_bulk(self, ids, start, end=None, timeout=120):
            vals = {"sensor.room_old": 22.0, "sensor.out": 3.0, "sensor.vl": 28.0, "sensor.rl": 25.0,
                    "sensor.p": 2000.0, "sensor.wind": 18.0}
            return [[{"entity_id": e, "state": str(vals[e]), "last_changed": t0.isoformat()}] for e in ids if e in vals]

    store, info = fit.ingest(HA(), fit.empty_store(), now=END.to_pydatetime())
    assert info["status"] == "ok"
    assert store["wind"].dropna().iloc[-1] == pytest.approx(5.0)
    config.set_option("wind_speed_entity", "")
