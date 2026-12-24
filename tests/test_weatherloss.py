"""0.111.0, under trial: delay of the walls and wind loss, chosen and checked by FloorTwin itself."""

from dataclasses import replace

import numpy as np
import pandas as pd
import pytest

from floortwin import config, cycle, development, fit, forecast, heatbalance, missingheat, weatherloss
from floortwin import data as tdd
from floortwin import model as tn
from floortwin.observer import Measurement, Observer

from .fake_ha import BASE, FakeHA

HOUSE = replace(tn.TwoNodeParams(), s0=-0.4, gfp=0.0, eta=0.9, u=0.12, r=0.9)
LEARNED = replace(HOUSE, u=0.125, r=1.0, eta=0.95)          # what the ordinary fit made of it
SLOW = replace(HOUSE, lag_h=8.0, uw=0.003)
END = pd.Timestamp("2026-12-20 02:00", tz="UTC")


@pytest.fixture(autouse=True)
def folder(monkeypatch, tmp_path):
    monkeypatch.setattr(fit, "data_dir", lambda: str(tmp_path / "data"))
    monkeypatch.setattr(config, "WIND_SPEED_ENTITY", "sensor.wind")
    missingheat.reset()
    yield
    missingheat.reset()


def _write(name, p, **more):
    fit._write_json(fit._path(name), {"params": p.as_dict(), **more})


def _weather(rng, n, hours, sd):
    """A first-order random course, as weather is: it stays for ``hours``."""
    a = np.exp(-tn.STEP_H / hours)
    y, out = rng.normal(0, sd), []
    for e in rng.normal(0, sd * np.sqrt(1 - a * a), n):
        y = a * y + e
        out.append(y)
    return np.array(out)


def house(p, days=30, seed=1):
    """10-min grid of a house that follows ``p``, with fronts, wind, clouds and heat nobody knows."""
    rng = np.random.default_rng(seed)
    n = days * 144
    idx = pd.date_range(end=END, periods=n, freq="10min")
    h = np.arange(n) / 6.0
    ta = 3.0 + _weather(rng, n, 60.0, 4.0) + 1.5 * np.sin(2 * np.pi * (h - 9) / 24)
    wind = np.clip(3.0 + _weather(rng, n, 14.0, 2.2), 0.0, None)
    pv = np.clip(np.sin(2 * np.pi * (h % 24 - 8) / 16), 0, None) * 2500.0 * np.clip(0.5 + _weather(rng, n, 18.0, 0.3), 0.05, 1)
    known = tn.gains_kw(p, pv / 1000.0) + _weather(rng, n, 6.0, 0.12) + tn.lag_gain(p, tn.lagged(ta, p.lag_h), ta)
    tr, ts, outlet, rows = 22.3, tn.steady_state(p, 22.3, ta[0], p.q0)["slab"], 28.0, []
    for k in range(n):
        want = tn.steady_state(p, 22.3, ta[k], 0.0)["outlet"] + 1.5 * (22.3 - tr) + rng.normal(0, 0.8)
        outlet = 0.9 * outlet + 0.1 * want
        power, before = float(tn.planned_power(p, outlet, ts)), ts
        tr, ts = tn.step(p, tr, ts, ta[k], float(known[k] + tn.wind_gain(p, wind[k], tr, ta[k])), power)
        on, ret = power > 0.05, ts - p.s0
        rows.append({"RT": round(tr + rng.normal(0, 0.006), 2), "AT": ta[k], "VLT": before + power / p.kw if on else ret,
                     "RLT": ret, "P": power, "PV": pv[k], "sun": 0.0, "fireplace": 0.0, "dhw": 0.0,
                     "heating": float(on), "ok": True, "wind": wind[k]})
    return pd.DataFrame(rows, index=idx)


# ------------------------------------------------------------------ the model
def test_lagged_follows_with_its_time_constant():
    y = tn.lagged(np.r_[0.0, np.full(60, 10.0)], 10.0)
    assert y[0] == 0.0 and y[60] == pytest.approx(10.0 * (1 - np.exp(-1.0)))
    assert np.array_equal(tn.lagged([1.0, 5.0], 0.0), [1.0, 5.0])
    held = tn.lagged([np.nan, 4.0, np.nan, 4.0], 5.0)
    assert np.isnan(held[0]) and np.array_equal(held[1:], [4.0, 4.0, 4.0])
    # one long step is the same as many short ones
    assert tn.lagged([8.0], 6.0, start=2.0, dt_h=3.0)[0] == pytest.approx(tn.lagged(np.full(18, 8.0), 6.0, start=2.0)[-1])


def test_lag_gain_is_the_loss_to_the_lagged_temperature():
    p = replace(HOUSE, lag_h=6.0)
    a = tn.step(p, 22.0, 26.0, -5.0, float(tn.lag_gain(p, 3.0, -5.0)), 2.0)
    b = tn.step(p, 22.0, 26.0, 3.0, 0.0, 2.0)
    assert a == pytest.approx(b)


def test_without_a_delay_nothing_is_written_or_added():
    assert "lag_h" not in HOUSE.as_dict() and SLOW.as_dict()["lag_h"] == 8.0
    g = house(HOUSE, days=6).assign(dip=False)
    w = tdd.Windows(g, tdd.window_starts(g, g.index[0], g.index[-1], every=12))
    assert w.lag_gain(HOUSE) == 0.0
    assert np.abs(w.lag_gain(SLOW)).max() > 0.02
    d = heatbalance.DayWindows(g, g.index[0], g.index[-1], 24)
    assert not np.allclose(d.errors(HOUSE), d.errors(replace(HOUSE, lag_h=8.0)))


# ------------------------------------------------------------------ the choice
def test_a_slow_windy_house_is_recognised():
    _write(fit.PARAMS_FILE, LEARNED)
    g = house(SLOW)
    r = weatherloss.nightly(g, now=END)
    assert r["used"], r
    assert 4.0 <= r["choice"]["lag_h"] <= 16.0 and r["choice"]["wind"]
    assert r["choice"]["mae_24h"] < 0.8 * r["without"]["mae_24h"]
    p = fit.load_set(fit.WEATHER_FILE)
    assert p.lag_h == r["choice"]["lag_h"] and p.uw == pytest.approx(SLOW.uw, abs=0.0015)
    assert fit.load_set(fit.PARAMS_FILE).lag_h == 0.0         # the ordinary set stays as it is
    # the next night only follows with the parameters, the choice stands for a week
    r2 = weatherloss.nightly(g, now=END + pd.Timedelta(days=1))
    assert r2["used"] and r2["chosen_at"] == r["chosen_at"] and r2["at"] != r["at"]
    # switched off nothing changes, switched on this set is in charge
    assert fit.set_name() == "ordinary" and fit.load_auto_params().lag_h == 0.0
    config.set_option("two_node_weather_loss", True)
    assert fit.set_name() == "weather" and fit.load_auto_params().lag_h == p.lag_h
    config.set_option("two_node_params_source", "config")
    assert fit.set_name() == "ordinary"


def test_a_house_without_delay_and_wind_keeps_its_set():
    _write(fit.PARAMS_FILE, LEARNED)
    r = weatherloss.nightly(house(HOUSE), now=END)
    assert r["status"] == "ok" and not r["used"] and r["why"] != "ok"
    config.set_option("two_node_weather_loss", True)
    assert fit.set_name() == "ordinary" and fit.load_auto_params().lag_h == 0.0
    res = development.weather_results()
    assert res["rows"] and "nichts" in res["text"]


def test_too_few_days_decide_nothing():
    assert development.weather_results() is None
    r = weatherloss.nightly(house(HOUSE, days=10), now=END)
    assert r["status"] == "few_data" and not r["used"]
    assert development.weather_results()["rows"] == []


def test_the_set_belongs_to_the_one_it_was_built_on():
    config.set_option("two_node_weather_loss", True)
    _write(fit.PARAMS_FILE, LEARNED)
    _write(fit.BALANCE_FILE, LEARNED)
    _write(fit.WEATHER_FILE, SLOW, used=True, balance=False)
    assert fit.set_name() == "weather" and missingheat._set() == 2.0
    config.set_option("two_node_fit_heat_balance", True)     # learned for the other set: waits for the next night
    assert fit.set_name() == "balance" and missingheat._set() == 1.0
    _write(fit.WEATHER_FILE, SLOW, used=True, balance=True)
    assert fit.set_name() == "balance_weather"
    _write(fit.WEATHER_FILE, SLOW, used=False, balance=True)
    assert fit.set_name() == "balance"


def _scores(**mae):
    """Fake errors: ``lag_wind`` → 24-h error of 60 windows over 30 days."""
    t = np.arange(60) * 43200.0
    return {k: {"e24": np.full(60, v), "mae_24h": v, "t": t} for k, v in mae.items()}


def test_gain_needs_more_than_scatter():
    s = _scores(a=0.2, b=0.15)
    gain, se = weatherloss._gain(s["a"], s["b"])
    assert gain == pytest.approx(0.05) and se == pytest.approx(0.0, abs=1e-12)
    s["b"]["e24"] = np.r_[np.full(30, 0.0), np.full(30, 0.3)]
    gain, se = weatherloss._gain(s["a"], s["b"])
    assert gain < weatherloss.GAIN_Z * se


# ------------------------------------------------------------------ at runtime
def test_observer_moves_and_keeps_the_delayed_temperature():
    o = Observer()
    m = Measurement(room=22.0, outdoor=10.0, outlet=30.0, inlet=26.0, power_kw=2.0, flow_lpm=15.0, pv_kw=0.0, sun=0.0, fireplace=0.0, dhw=False)
    o.observe(0.0, m, SLOW, 2.0)
    assert o.outdoor_lag == 10.0
    m = replace(m, outdoor=0.0)
    for k in range(1, 49):
        o.observe(k * 600.0, m, SLOW, 2.0)
    # the reading of the interval's start holds during it: 10 °C for one step, then 0 °C for 47
    assert o.outdoor_lag == pytest.approx(10.0 * np.exp(-47.0 / 48.0), abs=1e-6)
    o.observe(49 * 600.0, m, HOUSE, 2.0)
    assert o.outdoor_lag is None


def test_forecast_lets_the_walls_follow():
    ha = FakeHA(dict(BASE))
    m = Measurement(room=22.0, outdoor=0.0, outlet=30.0, inlet=26.0, power_kw=2.0, flow_lpm=15.0, pv_kw=0.0, sun=0.0, fireplace=0.0, dhw=False, outdoor_lag=8.0)
    now = END.to_pydatetime()
    ta, plain = forecast.horizon_inputs(replace(SLOW, lag_h=0.0), m, ha, ha.get_all_states(), 12, now=now)
    _, gain = forecast.horizon_inputs(SLOW, m, ha, ha.get_all_states(), 12, now=now)
    diff = np.asarray(gain) - np.asarray(plain)
    assert np.allclose(diff, SLOW.u * (tn.lagged(ta, 8.0, 8.0) - ta))
    assert diff[0] > 0.9 * SLOW.u * 7.5 and 0.0 < diff[-1] < 0.35 * diff[0]     # warm walls, fading


def test_cycle_uses_the_set_and_logs_it(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DATA_DIR", str(tmp_path / "w"))
    monkeypatch.setattr(config, "WIND_SPEED_ENTITY", "")
    config.set_option("two_node_params_source", "auto")
    _write(fit.PARAMS_FILE, HOUSE)
    _write(fit.WEATHER_FILE, SLOW, used=True, balance=False)
    ha = FakeHA(dict(BASE))
    ft = cycle.FloorTwin(ha)
    t0 = END.timestamp()
    ft.run_cycle(t0)
    row = ft.run_cycle(t0 + 600)
    assert "params_set" not in row and "outdoor_lag" not in row["meas"]
    config.set_option("two_node_weather_loss", True)
    row = ft.run_cycle(t0 + 1200)
    assert row["params_set"] == "weather" and row["meas"]["outdoor_lag"] == pytest.approx(0.0)
    ha.values["sensor.outdoor"] = 10.0
    ft.run_cycle(t0 + 1800)
    row = ft.run_cycle(t0 + 2400)
    seen = row["meas"]["outdoor"]                             # the cycle may correct the sensor
    assert 0.0 < row["meas"]["outdoor_lag"] < 0.1 * seen
    ft2 = cycle.FloorTwin(ha)                                 # a restart keeps it
    assert ft2.observer.outdoor_lag == pytest.approx(ft.observer.outdoor_lag)
    config.set_option("two_node_weather_loss", False)
    row = ft.run_cycle(t0 + 3000)
    assert "params_set" not in row and "outdoor_lag" not in row["meas"]


def test_cycle_starts_the_walls_from_the_log(tmp_path, monkeypatch):
    c = cycle.FloorTwin.__new__(cycle.FloorTwin)
    c.observer, c.log_path = Observer(), str(tmp_path / "log.jsonl")
    m = Measurement(room=22.0, outdoor=0.0, outlet=30.0, inlet=26.0, power_kw=2.0, flow_lpm=15.0, pv_kw=0.0, sun=0.0, fireplace=0.0, dhw=False)
    c._start_walls(HOUSE, m, 1e6)
    assert c.observer.outdoor_lag is None
    c._start_walls(SLOW, m, 1e6)                              # no log: settled
    assert c.observer.outdoor_lag == 0.0
    from floortwin import planeval
    rows = [{"_t": 1e6 - 3600.0 * k, "meas": {"outdoor": 10.0}} for k in range(40, 0, -1)]
    monkeypatch.setattr(planeval, "read_rows", lambda *a, **k: rows)
    c._start_walls(SLOW, m, 1e6)
    assert c.observer.outdoor_lag == 0.0                      # known for this delay: kept
    c._start_walls(replace(SLOW, lag_h=4.0), m, 1e6)
    assert c.observer.outdoor_lag == pytest.approx(10.0)
