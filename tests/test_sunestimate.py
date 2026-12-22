"""0.106.0, under trial: sun heat without a PV system (``sun_without_pv``)."""
from dataclasses import replace
from datetime import datetime, timezone

import numpy as np
import pandas as pd
import pytest

from floortwin import config, cycle, development, fit, forecast, location, observer, solar, storage, sunestimate, wizard
from floortwin import data as tdd
from floortwin import model as tn
from floortwin.web import sensors

from .fake_ha import BASE, FakeHA
from .test_fit import synthetic_grid

HOUSE = replace(tn.TwoNodeParams(), s0=-0.4, gfp=0.0, dpv=0.0, eta=0.8)
NOON = datetime(2026, 11, 10, 11, 0, tzinfo=timezone.utc)
LX = {"unit_of_measurement": "lx"}


@pytest.fixture(autouse=True)
def place(monkeypatch, tmp_path):
    monkeypatch.setattr(fit, "data_dir", lambda: str(tmp_path / "data"))
    location.reset()
    location.apply({"latitude": 50.0, "longitude": 10.0}, save=False)
    for k, v in (("SUN_WITHOUT_PV", True), ("PV_POWER_ENTITY", ""), ("PV_POWER_ENTITY_ID", ""),
                 ("OPENWEATHERMAP_TEMP_ENTITY", "weather.home"), ("IRRADIANCE_ENTITY", "")):
        monkeypatch.setattr(config, k, v)
    yield
    location.reset()


def _ts(*a):
    return datetime(*a, tzinfo=timezone.utc).timestamp()


def _weather(state="sunny", **attrs):
    return {"weather.home": {"state": state, "attributes": attrs}}


# ------------------------------------------------------------------ the estimate itself
def test_clearness_from_the_weather():
    assert sunestimate.from_weather("cloudy", 0) == 1.0                       # the coverage counts first
    assert sunestimate.from_weather("sunny", 100) == pytest.approx(0.25)
    order = [sunestimate.from_weather(c, None) for c in ("sunny", "partlycloudy", "cloudy", "rainy")]
    assert order == sorted(order, reverse=True) and order[0] == 1.0
    for bad in (None, "", "unavailable", "unknown", "exceptional"):
        assert sunestimate.from_weather(bad, None) is None


def test_sun_on_the_windows_over_the_day_and_the_year():
    noon = [float(sunestimate.sun_kw(_ts(2026, m, 21, 11), 1.0)) for m in (3, 6, 12)]
    assert 2.0 < noon[1] < noon[0] and 2.0 < noon[2] < noon[0]               # high sun misses the windows
    assert float(sunestimate.sun_kw(_ts(2026, 12, 21, 23), 1.0)) == 0.0
    k = np.linspace(0.0, 1.0, 11)
    v = sunestimate.sun_kw(np.full(11, _ts(2026, 11, 10, 11)), k)
    assert v[0] == 0.0 and (np.diff(v) > 0).all()


@pytest.mark.parametrize("lat,month", [(-35.0, 6), (-35.0, 12), (0.0, 3), (69.0, 12), (69.0, 6)])
def test_anywhere_on_earth(lat, month):
    location.apply({"latitude": lat, "longitude": 10.0}, save=False)
    t = np.arange(_ts(2026, month, 21), _ts(2026, month, 22), 600.0)
    v = np.asarray(sunestimate.sun_kw(t, 1.0))
    assert np.isfinite(v).all() and (v >= 0.0).all() and v.max() < 12.0
    assert (v.max() == 0.0) == (lat == 69.0 and month == 12)                 # polar night


# ------------------------------------------------------------------ live
def test_order_of_the_sources(monkeypatch):
    t = NOON.timestamp()
    clear_wm2 = 1000.0 * float(solar.clear_sky(solar.position(t)[0]))
    states = _weather("rainy")
    assert sunestimate.clearness_now(states, t) == (0.22, "weather")
    monkeypatch.setattr(config, "IRRADIANCE_ENTITY", "sensor.lux")
    for unit, value in (("lx", 115.0 * clear_wm2), ("klx", 0.115 * clear_wm2), ("W/m²", clear_wm2)):
        states["sensor.lux"] = {"state": str(value), "attributes": {"unit_of_measurement": unit}}
        k, source = sunestimate.clearness_now(states, t)
        assert source == "sensor" and k == pytest.approx(1.0)
    states["sensor.lux"]["state"] = "unavailable"                             # the weather steps in
    assert sunestimate.clearness_now(states, t) == (0.22, "weather")
    assert sunestimate.clearness_now({}, t) == (None, "none")
    assert sunestimate.now_kw({}, t)["kw"] == pytest.approx(float(sunestimate.sun_kw(t, sunestimate.MEDIUM)))


def test_forecast_fades_from_now_into_the_weather():
    t = NOON.timestamp()
    times = t + 3600.0 * np.arange(0.0, 5.0)
    points = [(t + 3600.0 * h, 0.35) for h in range(-1, 4)]
    v = sunestimate.forecast_kw(times, t, 1.0, points)
    clear, grey = sunestimate.sun_kw(times, 1.0), sunestimate.sun_kw(times, 0.35)
    assert v[0] == pytest.approx(clear[0]) and grey[1] < v[1] < clear[1] and v[3] == pytest.approx(grey[3])
    late = sunestimate.forecast_kw([t + 26 * 3600.0], t, 1.0, points)         # behind the forecast: medium clouds
    assert late[0] == pytest.approx(float(sunestimate.sun_kw(t + 26 * 3600.0, sunestimate.MEDIUM)))
    assert sunestimate.forecast_kw(times, t, None, None) == pytest.approx(sunestimate.sun_kw(times, sunestimate.MEDIUM))


class SkyHA(FakeHA):
    sky = "sunny"

    def get_hourly_forecast_points(self, entity, n):
        return [(NOON.timestamp() + 3600.0 * h, 5.0) for h in range(n)]

    def get_hourly_forecast_sky(self, entity, n):
        return [(NOON.timestamp() + 3600.0 * h, self.sky, None) for h in range(n)]


def _cycle(monkeypatch, tmp_path, on, sky="sunny", states=None):
    monkeypatch.setattr(config, "SUN_WITHOUT_PV", on)
    forecast._WEATHER_CACHE.update(t=0.0, values=[], points=[], humidity=[], sky=[])
    values = {k: v for k, v in dict(BASE, **{"weather.home": sky}, **(states or {})).items() if k != "sensor.pv"}
    ha = SkyHA(values)
    ha.sky = sky
    monkeypatch.setattr(config, "DATA_DIR", str(tmp_path / f"{on}-{sky}"))
    ft = cycle.FloorTwin(ha)
    return ft.run_cycle(NOON.timestamp()), ft


def test_the_control_heats_less_in_the_sun(monkeypatch, tmp_path):
    off, _ = _cycle(monkeypatch, tmp_path, False)
    clear, ft = _cycle(monkeypatch, tmp_path, True)
    grey, _ = _cycle(monkeypatch, tmp_path, True, "rainy")
    assert "sun_est_kw" not in off["meas"] and "sun_estimate" not in off      # switched off: as before
    assert clear["sun_estimate"] == {"clearness": 1.0, "source": "weather"}
    assert clear["C"]["gain_ff"] > grey["C"]["gain_ff"] > off["C"]["gain_ff"]
    assert observer.logged_sun_kw(ft.observer.state["last_input"]) == clear["meas"]["sun_est_kw"] > 3.0


def test_estimated_sun_is_never_electricity(monkeypatch, tmp_path):
    """Prices, PV surplus and statistics read ``pv_kw`` and the PV forecast; both stay empty."""
    row, _ = _cycle(monkeypatch, tmp_path, True)
    assert row["meas"]["pv_kw"] == 0.0 and row["meas"]["sun_est_kw"] > 3.0
    assert row["C"]["pv_now_kw"] == 0.0 and not any(row["C"]["pv_forecast_w"])
    assert storage.hourly_pv_surplus_kw({}, NOON, 24, row["meas"]["pv_kw"]) == [0.0] * 24
    for path in ("storage.py", "stats.py", "pricing.py", "household.py", "pvprofile.py", "pvshift.py"):
        text = (__import__("pathlib").Path(config.__file__).parent / path).read_text()
        assert "sun_est" not in text and "sun_kw" not in text and "sunestimate" not in text, path


def test_with_a_pv_sensor_nothing_changes(monkeypatch):
    monkeypatch.setattr(config, "PV_POWER_ENTITY", "sensor.pv")
    assert not solar.estimated()
    ha = SkyHA(dict(BASE, **{"sensor.pv": 2500.0, "weather.home": "sunny"}))
    row = cycle.FloorTwin(ha).run_cycle(NOON.timestamp())
    assert row["meas"]["pv_kw"] == 2.5 and "sun_est_kw" not in row["meas"]
    g = synthetic_grid(HOUSE, days=2)
    assert sunestimate.apply(g) is g


# ------------------------------------------------------------------ history and learning
class HistHA:
    """A brightness sensor on a wall (twice the usual reading) and a weather entity, both from ``sky``."""

    def __init__(self, sky, fail=False):
        self.sky, self.fail, self.calls = sky, fail, 0

    def unit_of(self, entity):
        return "lx"

    def get_history_bulk(self, ids, start, end, timeout=120):
        self.calls += 1
        if self.fail:
            return None
        s = self.sky[start:end]
        t = np.array([x.timestamp() for x in s.index])
        lux = 2.0 * 115.0 * 1000.0 * solar.clear_sky(solar.position(t)[0]) * s.to_numpy()
        return [[{"entity_id": ids[0], "state": str(v), "last_changed": x.isoformat()} for x, v in zip(s.index, lux)]]

    def get_state_history(self, entity, start, end):
        self.calls += 1
        s = self.sky[start:end].resample("1h").first().dropna()
        cover = 100.0 * ((1.0 - s.clip(0.25, 1.0)) / 0.75) ** (1 / 3.4)
        return [(x.isoformat(), "cloudy", {"cloud_coverage": float(c)}) for x, c in cover.items()]


def _sky(end, days=16):
    idx = pd.date_range(end - pd.Timedelta(days=days), end, freq="10min")
    day = ((idx - idx[0]) // pd.Timedelta(days=1)).astype(int)
    return pd.Series(np.random.default_rng(3).choice([1.0, 1.0, 0.8, 0.5, 0.3], days + 1)[day], idx)


@pytest.mark.parametrize("entity", ["sensor.lux", "weather.home"])
def test_history_gives_the_sky_back(monkeypatch, entity):
    monkeypatch.setattr(config, "IRRADIANCE_ENTITY", entity if entity.startswith("sensor.") else "")
    end = pd.Timestamp("2026-11-20T00:00Z")
    ha = HistHA(_sky(end))
    info = sunestimate.ingest(ha, end.to_pydatetime())
    assert info["status"] == "ok"
    if entity == "sensor.lux":
        assert info["full"] == pytest.approx(230.0, rel=0.1)                  # learned: twice the usual reading
    idx = pd.date_range("2026-11-06T00:10Z", end, freq="10min")
    t = np.array([x.timestamp() for x in idx]) - 300.0
    want = sunestimate.sun_kw(t, ha.sky.reindex(idx).to_numpy())
    got = sunestimate.grid_kw(idx)
    assert np.isfinite(got).all() and np.abs(got - want).mean() < 0.06 * want.max()
    n = ha.calls
    sunestimate.ingest(ha, end.to_pydatetime())                                # the next night only adds
    assert ha.calls == n + 1


def test_another_source_starts_again_and_an_error_keeps_the_old(monkeypatch):
    end = pd.Timestamp("2026-11-20T00:00Z")
    sky = _sky(end)
    sunestimate.ingest(HistHA(sky), end.to_pydatetime())
    idx = pd.date_range("2026-11-10T10:00Z", periods=6, freq="10min")
    assert np.isfinite(sunestimate.clearness(idx)).all()
    monkeypatch.setattr(config, "IRRADIANCE_ENTITY", "sensor.lux")
    assert np.isnan(sunestimate.clearness(idx)).all() and sunestimate.days() is None
    assert sunestimate.ingest(HistHA(sky, fail=True), end.to_pydatetime())["status"] == "error"
    monkeypatch.setattr(config, "IRRADIANCE_ENTITY", "")
    assert np.isfinite(sunestimate.clearness(idx)).all()


def test_unknown_sky_is_not_no_sun():
    end = pd.Timestamp("2026-11-20T00:00Z")
    sky = _sky(end, days=5)
    sunestimate.ingest(HistHA(sky), end.to_pydatetime())
    g = synthetic_grid(HOUSE, days=8)
    g = g.set_axis(pd.date_range(end=end, periods=len(g), freq="10min")).assign(PV=0.0)
    out = sunestimate.apply(g)
    noon = out[out.index.hour == 11]
    known = noon.index >= sky.index[0]
    assert (noon.PV[known] > 0).all() and noon.ok[known].all() and not noon.ok[~known].any()
    assert (g.PV == 0.0).all()                                                 # the measured store stays


def test_the_nightly_fit_learns_the_sun(monkeypatch):
    """Without PV the room's sunny days are unexplained; with the estimate the fit finds the sun heat."""
    monkeypatch.setattr(config, "TWO_NODE_FIT_WINDOW_DAYS", 14)
    monkeypatch.setattr(config, "TWO_NODE_FIT_VALIDATION_DAYS", 2)
    end = pd.Timestamp("2026-11-20T00:00Z")
    ha = HistHA(_sky(end))
    sunestimate.ingest(ha, end.to_pydatetime())
    g = synthetic_grid(HOUSE, days=14)
    idx = pd.date_range(end=end, periods=len(g), freq="10min")
    t = np.array([x.timestamp() for x in idx]) - 300.0
    sun = np.asarray(sunestimate.sun_kw(t, ha.sky.reindex(idx).to_numpy()))
    ts = 24.0
    rt, slab = [21.0], [ts]
    for k in range(1, len(g)):                                                 # the house in that sun
        a, ts = tn.step(HOUSE, rt[-1], ts, g.AT.iloc[k], HOUSE.gpv * sun[k] + HOUSE.q0, g.P.iloc[k])
        rt.append(a)
        slab.append(ts)
    back = np.array(slab) - HOUSE.s0
    g = g.set_axis(idx).assign(RT=rt, PV=0.0, RLT=back, VLT=back + (g.VLT - g.RLT).to_numpy())
    learned = sunestimate.apply(g)
    start = replace(HOUSE, gpv=0.8)
    out = {}
    for name, q in (("none", g), ("estimate", learned)):
        q = tdd.prepare(q, 0.0)
        w = tdd.Windows(q, tdd.window_starts(q, idx[0], idx[-1], every=9))
        p = tdd.fit(w, start, prior=start, prior_weight=0.05, fixed=["uw", "kv", "dpv"])
        out[name] = (p.gpv, float(np.abs(tdd.predict(p, w) - w.obs).mean()))
    assert 0.85 < out["estimate"][0] < 1.15 and out["estimate"][1] < 0.4 * out["none"][1]


def test_a_set_learned_with_another_sun_starts_from_the_assistant(monkeypatch):
    monkeypatch.setattr(config, "TWO_NODE_GPV", 0.63)
    p = {k: getattr(HOUSE, k) for k in tdd.PARAM_KEYS}
    fit._write_json(fit._path(fit.PARAMS_FILE), {"params": p})
    assert fit.load_set(fit.PARAMS_FILE).gpv == 0.63                           # learned per kW of PV
    fit._write_json(fit._path(fit.PARAMS_FILE), {"params": p, "sun_estimated": True})
    assert fit.load_set(fit.PARAMS_FILE).gpv == HOUSE.gpv
    monkeypatch.setattr(config, "PV_POWER_ENTITY", "sensor.pv")                # a PV system was added
    assert fit.load_set(fit.PARAMS_FILE).gpv == 0.63


def test_assistant_without_pv(monkeypatch):
    many = wizard.estimate(wizard.HouseData(glazing="viel (große Südfenster)"))["gpv"]
    few = wizard.estimate(wizard.HouseData(glazing="wenig"))["gpv"]
    assert few < many and many == pytest.approx(wizard.GLAZING["viel (große Südfenster)"] * 1.05, rel=0.01)
    monkeypatch.setattr(config, "PV_SOUTH_KWP", 10.0)
    monkeypatch.setattr(config, "SUN_SEASON", True)
    assert not solar.enabled()                                                 # the yearly course is contained


# ------------------------------------------------------------------ dashboard
def test_the_page_compares_with_the_pv(monkeypatch):
    end = pd.Timestamp("2026-11-20T00:00Z")
    ha = HistHA(_sky(end))
    monkeypatch.setattr(config, "PV_POWER_ENTITY", "sensor.pv")
    monkeypatch.setattr(config, "SUN_WITHOUT_PV", False)                       # also while switched off
    monkeypatch.setattr(config, "PV_SOUTH_KWP", 5.0)
    idx = pd.date_range(end - pd.Timedelta(days=9), end, freq="10min")
    t = np.array([x.timestamp() for x in idx]) - 300.0
    store = synthetic_grid(HOUSE, days=10).iloc[:len(idx)].set_axis(idx)
    clear = 1000.0 * solar.clear_sky(solar.position(t)[0])
    k = ha.sky.reindex(idx).to_numpy()
    store["PV"] = solar.roof_kw(t, clear * k, clear * (k - 0.85 * k ** 1.5), 5.0, 0.0)
    assert sunestimate.nightly(ha, store, end.to_pydatetime())["days"] >= 6
    for x in sunestimate.days()["days"]:
        assert x["pv_expected_kwh"] == pytest.approx(x["pv_kwh"], rel=0.15)
    r = development.estimate_results()
    assert len(r["columns"]) == len(r["rows"][0]) == 4 and "weather.home" in r["text"]
    monkeypatch.setattr(config, "OPENWEATHERMAP_TEMP_ENTITY", "")
    assert development.estimate_results()["rows"] == []


def test_sensor_picker():
    s = sensors.BY_KEY["irradiance_entity"]
    assert sensors.fits(s.kind, "sensor.lux", {"state": "5000", "attributes": LX})
    assert not sensors.fits(s.kind, "sensor.t", {"state": "21", "attributes": {"unit_of_measurement": "°C"}})
    level, text = sensors.check(s, "sensor.lux", {"state": "57500", "attributes": LX})
    assert level == "ok" and "500" in text and "W/m²" in text
