"""0.141.0: snow on the PV modules (``pv_snow``): little electricity, but the sun's heat in the house stays."""
import json
import logging
from datetime import datetime

import numpy as np
import pandas as pd
import pytest

from floortwin import config, cycle, data, development, forecast, snowpv, solar, sunestimate
from floortwin import model as tn

from .fake_ha import FakeHA, House
from .test_fit import synthetic_grid

NOON = datetime(2027, 1, 20, 12, 0).astimezone()
T = NOON.timestamp()
PV = "sensor.pv"


@pytest.fixture(autouse=True)
def _fresh():
    def clear():
        snowpv.NOW.clear()
        snowpv._SCALE.clear()
        forecast._WEATHER_CACHE.update(t=0.0, values=[], points=[], humidity=[], sky=[], cond=[])
    clear()
    config.set_option("openweathermap_temp_entity", "weather.home")
    config.set_option("pv_forecast_entity", "sensor.pvfc")
    config.set_option("pv_snow", True)
    yield
    clear()


def _states(sky="snowy", outdoor=-1.0, pv=50.0, possible=3000.0, **attrs):
    return {"weather.home": {"state": sky, "attributes": dict({"temperature": outdoor}, **attrs)},
            "sensor.pvfc": {"state": "on", "attributes": _watts(possible)}, PV: {"state": str(pv), "attributes": {}}}


def _watts(w):
    start = NOON.replace(hour=0, minute=0)
    return {"watts": {(start + pd.Timedelta(minutes=15 * k)).isoformat(): float(w) for k in range(3 * 96)}}


def _step(st, t, sky="snowy", outdoor=-1.0, pv=0.05, possible=3000.0, ta=None, hours=(), **attrs):
    return snowpv.update(st, _states(sky, outdoor, pv * 1000, possible, **attrs), t, pv, outdoor, [outdoor] * 24 if ta is None else ta, list(hours))


def test_snow_covers_the_modules_and_the_sun_stays():
    st = {}
    r = _step(st, T)
    assert r["covered"] and r["source"] == "forecast" and r["possible_kw"] == pytest.approx(3.0) and r["sun_kw"] == pytest.approx(3.0)
    assert all(r["hours"]) and snowpv.factor(T) == pytest.approx(r["share"], abs=0.01) and r["share"] < 0.1                       # cold: it stays all day
    r = _step(st, T + 600, sky="sunny")
    assert r["covered"]                                                                   # the snowfall is over, the snow is not


@pytest.mark.parametrize("sky,outdoor", [("cloudy", -3.0), ("rainy", 0.5), ("snowy", 3.0)])
def test_no_snow_or_too_warm_changes_nothing(sky, outdoor):
    r = _step({}, T, sky=sky, outdoor=outdoor)
    assert not r["covered"] and r["sun_kw"] is None and snowpv.factor(T) == 1.0


def test_it_thaws_by_warmth():
    st = {}
    _step(st, T)
    t, n = T, 0
    while st["covered"] and n < 200:
        t, n = t + 600, n + 1
        _step(st, t, sky="cloudy", outdoor=4.0, pv=0.02, possible=100.0)                  # too dark to tell from the power
    assert 1.0 < n / 6.0 <= 3.5 and st["until"] == t


def test_free_modules_end_it_and_covered_ones_keep_it():
    st = {}
    _step(st, T)
    _step(st, T + 600, sky="sunny", pv=2.5)
    assert st["covered"]                                                                  # one reading may be a mistake
    r = _step(st, T + 1200, sky="sunny", pv=2.5)
    assert not r["covered"] and snowpv.factor(T + 1200) == 1.0
    st = {}
    _step(st, T)
    st["melt"] = 50.0
    assert _step(st, T + 600, sky="sunny", outdoor=3.0, pv=0.05)["covered"]               # bright and still no power
    st["snow_at"] = T - 11 * 86400.0
    assert not _step(st, T + 1200, sky="sunny", outdoor=3.0, pv=0.05)["covered"]          # after ten days it is not the snow


def test_snow_in_the_forecast_lowers_the_hours_after_it():
    cond = [(T + 3600.0 * h, "snowy" if h in (5, 6) else "cloudy") for h in range(24)]
    r = _step({}, T, sky="cloudy", ta=[-1.0] * 24, hours=cond)
    assert not r["covered"] and r["hours"] == [0] * 5 + [1] * 19 and snowpv.any_ahead()
    assert snowpv.factor(T + 4 * 3600) == 1.0 and snowpv.factor(T + 8 * 3600) == snowpv.COVERED_SHARE
    warm = [-1.0] * 7 + [6.0] * 17
    hours = _step({}, T, sky="cloudy", ta=warm, hours=cond)["hours"]
    assert hours[5] and not hours[12]                                                     # thawed again


def test_the_share_is_measured():
    st = {}
    for k in range(20):
        _step(st, T + 600 * k, pv=0.6)
    assert snowpv.factor(T) == pytest.approx(0.2, abs=0.01)


def test_the_radiation_of_the_weather_entity_comes_first(monkeypatch):
    clear = 1000.0 * float(solar.clear_sky(solar.position(T)[0]))
    monkeypatch.setattr(snowpv, "scale", lambda now: 2.0)
    r = _step({}, T, shortwave_radiation=clear)
    assert r["source"] == "radiation" and r["possible_kw"] == pytest.approx(2.0 * float(sunestimate.sun_kw(T, 1.0)), rel=0.05)
    monkeypatch.setattr(snowpv, "scale", lambda now: None)                                # not yet known: the forecast
    assert _step({}, T, shortwave_radiation=clear)["source"] == "forecast"
    assert snowpv.possible_kw({}, T) == (None, "none")


def test_only_with_pv_and_switched_on():
    _step({}, T)
    assert snowpv.factor(T) < 1.0
    config.set_option("pv_snow", False)
    assert snowpv.factor(T) == 1.0 and not snowpv.any_ahead()
    config.set_option("pv_snow", True)
    config.set_option("pv_power_entity", "")
    assert not snowpv.enabled()


def test_electricity_and_sun_forecast_go_apart():
    ha = {k: v for k, v in _states().items()}
    _step({}, T)
    now = NOON
    power, sun = (np.array(forecast.pv_hourly_w(ha, 6, now, sun=s), dtype=float) for s in (False, True))
    assert sun == pytest.approx(np.full(6, 3000.0)) and power == pytest.approx(sun * snowpv.NOW["share"])


def test_nothing_is_learned_from_these_hours(tmp_path):
    g = synthetic_grid(tn.TwoNodeParams(), days=2)
    assert not snowpv.mask(g.index).any()
    a = g.index[60].timestamp()
    for k in range(12):
        snowpv.remember(a + 600 * k, True)
    snowpv.remember(a + 9000, False)
    m = snowpv.mask(g.index)
    assert m[60:72].all() and not m[:58].any() and not m[75:].any()
    assert np.asarray(data.pv_outage(g))[60:72].all()
    assert len(snowpv.periods(now=a + 7200)) == 1
    config.set_option("pv_snow", False)                          # switched off: as before
    assert not snowpv.mask(g.index).any()


class SnowHA(FakeHA):
    def get_hourly_forecast_points(self, entity, n):
        return [(T + 3600.0 * h, -2.0) for h in range(n)]

    def get_hourly_forecast_sky(self, entity, n):
        return [(T + 3600.0 * h, "snowy" if h < 3 else "sunny", None) for h in range(n)]


@pytest.mark.parametrize("mode", ["active", "shadow", "off"])
def test_every_mode_in_the_snow(tmp_path, caplog, mode):
    """Less PV electricity for the plan, the same sun for the house as without snow."""
    config.set_option("storage_mode", mode)
    rows = {}
    for name, on, pv in (("free", False, 3000.0), ("blind", False, 30.0), ("snow", True, 30.0)):
        config.set_option("pv_snow", on)
        snowpv.NOW.clear()
        forecast._WEATHER_CACHE.update(t=0.0, values=[], points=[], humidity=[], sky=[], cond=[])
        config.set_option("data_dir", str(tmp_path / name))
        ha = SnowHA()
        house = House(ha, room=22.3, outdoor=-2.0)
        ha.values.update({PV: pv, "weather.home": "snowy", "sensor.pvfc": "on"})
        ha.attrs["sensor.pvfc"] = _watts(3000.0)
        ha.attrs["weather.home"] = {"temperature": -2.0}
        ft = cycle.FloorTwin(ha)
        ft.observer.state.update(t=T - 600, x=[house.tr, house.ts, 0.0], P=[[4e-4, 0, 0], [0, 0.05, 0], [0, 0, 1e-4]])
        rows[name] = ft.run_cycle(T)
    assert not [r for r in caplog.records if r.exc_info or r.levelno >= logging.ERROR]
    snow, free, blind = rows["snow"], rows["free"], rows["blind"]
    assert snow["snow_pv"]["covered"] and "snow_pv" not in blind
    assert snow["meas"]["sun_est_kw"] == pytest.approx(3.0) and snow["meas"]["pv_kw"] == 0.03
    assert snow["C"]["source"] == ("storage" if mode == "active" else "C")
    assert snow["C"]["gain_ff"] == pytest.approx(free["C"]["gain_ff"], abs=0.02)
    assert snow["C"]["gain_ff"] > blind["C"]["gain_ff"] - 0.02
    assert max(snow["C"]["pv_forecast_w"][1:]) < 0.2 * max(free["C"]["pv_forecast_w"][1:])
    card = development.snow_results()
    assert card is None or card["rows"] is not None


def test_the_card(monkeypatch):
    from floortwin.web import data as web_data
    monkeypatch.setattr(web_data, "last_cycle", lambda: {"snow_pv": {"covered": False, "hours": [0, 0, 1, 1], "possible_kw": 2.0, "source": "radiation", "share": 0.1}})
    card = development.snow_results()
    assert "In 2 Stunden" in card["text"] and card["rows"][1][1] == "2"
    snowpv.remember(T, True)
    assert development.snow_results()["more"][0]["rows"]
    monkeypatch.setattr(web_data, "last_cycle", lambda: {})
    assert "beginnt" in development.snow_results()["text"]
    config.set_option("pv_snow", False)
    assert development.snow_results() is None
    config.set_option("pv_power_entity", "")
    assert "pv_power_entity" in development.snow_results()["text"]
    json.dumps(card)
