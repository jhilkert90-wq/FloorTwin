"""0.103.0: more PV forecast formats, several sensors, the source of the learned corrections."""
import json
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import numpy as np
import pytest

from floortwin import config, development, forecast, health, location, pvforecast, pvprofile, pvshift
from floortwin.web import sensors, setup

BERLIN = ZoneInfo("Europe/Berlin")


@pytest.fixture(autouse=True)
def _env(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DATA_DIR", str(tmp_path), raising=False)
    monkeypatch.setattr(location, "tz", lambda: BERLIN)
    config.set_option("pv_forecast_formats", True)
    config.set_option("pv_forecast_shift_min", "0")
    pvshift.reset()
    pvprofile.reset()
    yield
    pvshift.reset()
    pvprofile.reset()


def _sun(hour, peak):
    return max(0.0, peak * np.sin(np.pi * (hour - 8.0) / 8.0)) if 8.0 <= hour <= 16.0 else 0.0


def _solcast(day, peak=4.0, step_min=30, name="detailedForecast"):
    """A day as Solcast gives it: mean kW per period, local time with offset."""
    t0, rows = datetime(*day, tzinfo=BERLIN).astimezone(timezone.utc), []
    end = (datetime(*day, tzinfo=BERLIN) + timedelta(days=1)).astimezone(timezone.utc)      # wall clock: 23–25 h
    while t0 < end:
        loc = t0.astimezone(BERLIN)
        mid = loc.hour + (loc.minute + step_min / 2.0) / 60.0
        rows.append({"period_start": loc.isoformat(), "pv_estimate": round(_sun(mid, peak), 4),
                     "pv_estimate10": 0.0, "pv_estimate90": 9.0})
        t0 += timedelta(minutes=step_min)
    return {"state": "12.3", "attributes": {"unit_of_measurement": "kWh", name: rows}}


def _kwh(series):
    pts = sorted(series.items())
    return sum((a[1] + b[1]) / 2 * (b[0] - a[0]).total_seconds() for a, b in zip(pts, pts[1:])) / 3.6e6


def _use(*entities):
    config.set_option("pv_forecast_entity", ", ".join(entities))


def test_watts_is_read_exactly_as_before():
    watts = {f"2026-12-22T{h:02d}:00:00+01:00": 100.0 * h for h in range(24)}
    states = {"sensor.fc": {"state": "1", "attributes": {"watts": watts}}}
    _use("sensor.fc")
    new = forecast._pv_series(states)
    config.set_option("pv_forecast_formats", False)
    assert forecast._pv_series(states) == new and list(new.values()) == list(watts.values())


def test_off_only_knows_watts_and_one_sensor():
    config.set_option("pv_forecast_formats", False)
    states = {"sensor.a": _solcast((2026, 12, 22))}
    _use("sensor.a")
    assert forecast._pv_series(states) == {} and pvforecast.count(states["sensor.a"]) == 0
    level, text = sensors.check(sensors.BY_KEY["pv_forecast_entity"], "sensor.a", states["sensor.a"])
    assert level == "warn" and "Entwicklung" in text


@pytest.mark.parametrize("step,name", [(30, "detailedForecast"), (60, "detailedHourly")])
def test_solcast_mean_power_belongs_to_the_middle_of_the_period(step, name):
    p = pvforecast.parse(_solcast((2026, 12, 22), step_min=step, name=name))
    assert p.fmt == pvforecast.SOLCAST and p.step_h == step / 60.0
    top = max(p.series, key=p.series.get)
    assert abs((top - datetime(2026, 12, 22, 12, 0, tzinfo=BERLIN)).total_seconds()) <= step * 60      # noon, not early
    assert max(p.series.values()) == pytest.approx(4000, rel=0.02)                                      # kW → W
    assert _kwh(p.series) == pytest.approx(4.0 * 8 * 2 / np.pi, rel=0.01)


def test_today_and_tomorrow_follow_each_other():
    states = {"sensor.today": _solcast((2026, 12, 22)), "sensor.tomorrow": _solcast((2026, 12, 23), peak=2.0)}
    _use("sensor.today", "sensor.tomorrow")
    s = forecast._pv_series(states)
    one = 8 * 2 / np.pi
    assert _kwh(s) == pytest.approx(6.0 * one, rel=0.01) and max(s.values()) < 4100
    now = datetime(2026, 12, 22, 12, 0, tzinfo=BERLIN).astimezone(timezone.utc)
    w = forecast.pv_hourly_w(states, 30, now)
    assert w[11] == 0.0 and w[23] == pytest.approx(2000, rel=0.02) and w[29] == 0.0


def test_two_roofs_add_up_and_the_same_forecast_counts_once():
    east, west = _solcast((2026, 12, 22), peak=3.0), _solcast((2026, 12, 22), peak=1.0, step_min=60)
    _use("sensor.east", "sensor.west")
    both = {"sensor.east": east, "sensor.west": west}
    assert max(forecast._pv_series(both).values()) == pytest.approx(4000, rel=0.02)
    twice = {"sensor.east": east, "sensor.west": json.loads(json.dumps(east))}
    assert max(forecast._pv_series(twice).values()) == pytest.approx(3000, rel=0.01)


def test_one_sensor_missing_or_unreadable_leaves_the_other():
    _use("sensor.a", "sensor.b", "sensor.c")
    states = {"sensor.a": _solcast((2026, 12, 22)), "sensor.b": {"state": "unavailable", "attributes": {}}}
    assert max(forecast._pv_series(states).values()) == pytest.approx(4000, rel=0.01)
    assert forecast._pv_series({}) == {} and forecast.pv_hourly_w({}, 5) == []


@pytest.mark.parametrize("day,hours", [((2026, 3, 29), 23), ((2026, 10, 25), 25)])
def test_change_to_and_from_summer_time(day, hours):
    p = pvforecast.parse(_solcast(day))
    times = sorted(p.series)
    assert len(times) == hours * 2 and _kwh(p.series) == pytest.approx(4.0 * 8 * 2 / np.pi, rel=0.01)
    top = max(p.series, key=p.series.get).astimezone(BERLIN)
    assert abs(top.hour + top.minute / 60.0 - 12.0) <= 0.5


def test_missing_night_is_dark_and_a_missing_hour_is_bridged():
    st = _solcast((2026, 12, 22))
    rows = [r for r in st["attributes"]["detailedForecast"] if "T09:30" <= r["period_start"][10:16] <= "T14:30"]
    more = _solcast((2026, 12, 23))["attributes"]["detailedForecast"]
    rows += [r for r in more if "T09:30" <= r["period_start"][10:16] <= "T14:30" and "T12:00" not in r["period_start"]]
    states = {"sensor.a": {"state": "1", "attributes": {"detailedForecast": rows}}}
    _use("sensor.a")
    w = forecast.pv_hourly_w(states, 40, datetime(2026, 12, 22, 5, 0, tzinfo=BERLIN).astimezone(timezone.utc))
    assert w[0] == 0.0 and w[6] > 3800                                 # 06:00 dark, 12:00 sun
    assert all(v == 0.0 for v in w[11:26])                             # 17:00 … 07:00
    assert w[30] > 3800                                                # 12:00 the next day, that half hour is missing


@pytest.mark.parametrize("rows,unit,top", [
    ([{"start": "2026-12-22T12:00:00+01:00", "power": 2.0}, {"start": "2026-12-22T13:00:00+01:00", "power": 1.0}], "kW", 2000),
    ([{"datetime": "2026-12-22T12:00:00", "power": 900}, {"datetime": "2026-12-22T13:00:00", "power": 700}], "W", 900),
    ([{"time": 1797937200, "watts": 850}, {"time": 1797940800, "watts": "800"}], "", 850),
    ([{"time": 1797937200000, "kw": 0.85}, {"time": 1797940800000, "kw": None}], "", 850),
])
def test_lists_of_time_and_power(rows, unit, top):
    p = pvforecast.parse({"state": "1", "attributes": {"unit_of_measurement": unit, "anything": rows}})
    assert p.fmt == pvforecast.LIST and max(p.series.values()) == top
    first = min(t for t, v in p.series.items() if v == top).astimezone(BERLIN)
    assert (first.hour, first.minute) == ((12, 30) if "start" in rows[0] else (12, 0))


@pytest.mark.parametrize("attrs", [
    {}, {"forecast": []}, {"forecast": "x"}, {"forecast": [1, 2]}, {"watts": {"x": 1}}, {"watts": []},
    {"unit_of_measurement": "EUR/kWh", "raw_today": [{"start": "2026-12-22T12:00:00+01:00", "value": 0.3}]},
    {"unit_of_measurement": "kWh", "data": [{"start": "2026-12-22T12:00:00+01:00", "value": 3}]},      # energy, not power
    {"detailedForecast": [{"period_start": "soon", "pv_estimate": 1}]},
    {"forecast": [{"datetime": "2026-12-22T12:00:00+01:00", "temperature": 3.0}]},
])
def test_other_sensors_are_not_taken_for_a_forecast(attrs):
    assert pvforecast.parse({"state": "1", "attributes": attrs}) is None
    assert not sensors.fits("pv_forecast", "sensor.x", {"state": "1", "attributes": attrs})


def test_solcast_as_a_native_time_from_the_rest_api_is_text():
    row = {"period_start": "2026-04-06T08:00:00+10:00", "pv_estimate10": 10.0, "pv_estimate": 50.0, "pv_estimate90": 90.0}
    p = pvforecast.parse({"state": "1", "attributes": {"detailedForecast": [row]}})      # example of the integration's README
    assert max(p.series.values()) == 50000.0


# ---------------------------------------------------------------- the corrections belong to the source
def _log(path, t0, days, factor):
    with open(path, "a", encoding="utf-8") as fh:
        for i in range(days * 144):
            t = t0 + i * 600.0
            h = datetime.fromtimestamp(t, tz=BERLIN)
            fc = [_sun(h.hour + h.minute / 60.0 + k, 4000.0) for k in range(1, 7)]
            fh.write(json.dumps({"ts": datetime.fromtimestamp(t, tz=timezone.utc).isoformat(),
                                 "meas": {"pv_kw": factor * _sun(h.hour + h.minute / 60.0, 4.0)},
                                 "C": {"pv_forecast_raw_w": fc, "pv_shift_min": 0}}) + "\n")


def test_other_sensors_start_the_corrections_again(tmp_path):
    log, now = str(tmp_path / "log.jsonl"), datetime(2026, 12, 20, 12, tzinfo=timezone.utc).timestamp()
    _log(log, now - 10 * 86400, 10, 0.5)
    _use("sensor.old")
    assert not pvforecast.note_source(now)                                       # first time: nothing to forget
    pvprofile.maybe_learn(log, now)
    assert min(pvprofile.factors()) < 0.6
    _use("sensor.old")
    assert not pvforecast.note_source(now + 600) and min(pvprofile.factors()) < 0.6
    _use("sensor.new", "sensor.more")
    assert pvforecast.note_source(now + 1200)
    assert pvprofile.factors() == [1.0] * 24 and pvforecast.since() == now + 1200
    pvprofile.maybe_learn(log, now + 1200)                                       # same day, only old rows: learns nothing
    assert pvprofile.factors() == [1.0] * 24
    _use("sensor.more", "sensor.new")                                            # another order is the same source
    assert not pvforecast.note_source(now + 1800)
    _log(log, now + 1800, 8, 0.5)
    pvprofile.maybe_learn(log, now + 8 * 86400 + 1800)
    assert min(pvprofile.factors()) < 0.7                                        # learned from the new source alone


def test_switched_off_a_new_sensor_changes_nothing_learned(tmp_path):
    config.set_option("pv_forecast_formats", False)
    _use("sensor.a")
    pvforecast.note_source(1000.0)
    pvprofile._CACHE.update(factors=[0.5] * 24, day="x")
    _use("sensor.b")
    assert not pvforecast.note_source(2000.0) and pvprofile.factors() == [0.5] * 24 and pvforecast.since() == 0.0


# ---------------------------------------------------------------- setup check, picker, page
def test_setup_check_and_picker_with_several_sensors(monkeypatch):
    states = {"sensor.today": _solcast((2026, 12, 22)), "sensor.tomorrow": _solcast((2026, 12, 23)),
              "sensor.words": {"state": "abc", "attributes": {}}}
    _use("sensor.today", "sensor.tomorrow")
    s = sensors.BY_KEY["pv_forecast_entity"]
    assert setup._sensor_item(s, states, True, False)["level"] == "ok"
    c = setup.candidates("pv_forecast_entity", states)
    assert c["multi"] and c["chosen"] == ["sensor.today", "sensor.tomorrow"] and len(c["entities"]) == 2
    assert [e for e, _r in health.inputs() if e.startswith("sensor.to")] == ["sensor.today", "sensor.tomorrow"]
    _use("sensor.today", "sensor.words")
    it = setup._sensor_item(s, states, True, False)
    assert it["level"] == "warn" and "sensor.today" in it["text"] and "sensor.words" in it["text"]
    saved = {}
    monkeypatch.setattr("floortwin.supervisor.save_options", lambda ch: (saved.update(ch) or True, "ok"))
    monkeypatch.setattr(config, "load", lambda *a: {})
    assert setup.save_sensor({"key": "pv_forecast_entity", "entity": "sensor.a, sensor.b,sensor.a"})["ok"]
    assert saved == {"pv_forecast_entity": "sensor.a, sensor.b"}
    assert not setup.save_sensor({"key": "pv_forecast_entity", "entity": "sensor.a, nonsense"})["ok"]
    assert not setup.save_sensor({"key": "pv_power_entity", "entity": "sensor.a, sensor.b"})["ok"]


def test_the_page_shows_what_is_read(monkeypatch):
    day = datetime.now(BERLIN)
    states = {"sensor.a": _solcast((day.year, day.month, day.day)), "sensor.b": _solcast((day.year, day.month, day.day), peak=1.0)}
    monkeypatch.setattr(setup, "live_states", lambda now=None: states)
    _use("sensor.a", "sensor.b", "sensor.c")
    r = development.pv_results()
    assert [x[0] for x in r["rows"]] == ["sensor.a", "sensor.b", "sensor.c", "zusammen"]
    assert r["rows"][0][1] == "Solcast" and r["rows"][0][2] == "20,4 kWh" and r["rows"][0][3] == "–"
    assert r["rows"][2][1] == "nicht lesbar" and r["rows"][3][2] == "25,5 kWh"
    monkeypatch.setattr(setup, "live_states", lambda now=None: None)
    assert development.pv_results()["rows"] == []                         # only a sentence, no table
