"""0.133.1, second code review: settings, time of day, Home Assistant, files, import, balancing, prices and the pages."""
import io
import math
import os
import subprocess
import threading
import zipfile
from datetime import date, datetime, timedelta, timezone

import numpy as np
import pandas as pd
import pytest
from fastapi.testclient import TestClient

from floortwin import (__main__ as main, balance, balance_csv, balance_job, config, cycle, dhw, fit, forecast, freqlimit, ha as hamod,
                       health, heatwindow, household, hpdelay, hpdrive, import_job, influx_import as ii, price, pvshift, report, state,
                       stats, supervisor, units, valves)
from floortwin.web import circuits, data as webdata, server, settings, setup

from .fake_ha import FakeHA
from .test_balance_job import VALUES, HistHA, _setup

NOW = datetime(2026, 12, 3, 8, 0, tzinfo=timezone.utc)


# ---------------------------------------------------------------- settings
@pytest.mark.parametrize("key,value,used", [
    ("two_node_cr", 0, config.DEFAULTS["two_node_cr"]), ("two_node_cr", 1e9, 500.0), ("two_node_u", "nan", config.DEFAULTS["two_node_u"]),
    ("max_step_up_k", "inf", config.DEFAULTS["max_step_up_k"]), ("cycle_interval_minutes", 0, 10), ("cycle_interval_minutes", 1e400, 10),
    ("outlet_round_digits", 1, 1)])
def test_numbers_an_installation_cannot_have(key, value, used):
    config.set_option(key, value)
    assert getattr(config, key.upper()) == used


def test_every_limit_holds_the_default():
    for key, (lo, hi) in config.LIMITS.items():
        assert lo <= config.DEFAULTS[key] <= hi, key


def test_limits_the_wrong_way_round_are_swapped_and_reported_once(caplog):
    config.apply({**config._GIVEN, "clamp_min_abs": 40, "clamp_max_abs": 20})
    config.apply(dict(config._GIVEN))
    assert (config.CLAMP_MIN_ABS, config.CLAMP_MAX_ABS) == (20, 40) and "clamp_min_abs" in config.SWAPPED
    assert sum("swapped" in r.getMessage() for r in caplog.records) == 1
    config.set_option("clamp_max_abs", 45)                                   # the stored values count, not the swapped ones
    assert (config.CLAMP_MIN_ABS, config.CLAMP_MAX_ABS) == (40, 45) and not config.SWAPPED


def test_the_page_refuses_what_the_control_cannot_use(monkeypatch, tmp_path):
    monkeypatch.setattr(config, "OPTIONS_FILE", str(tmp_path / "options.json"))
    assert supervisor.replace_options({"data_dir": str(tmp_path), "hp_freq_limit_min_hz": 25, "hp_freq_limit_max_hz": 90})[0]
    config.load()
    for changes, word in (({"hp_freq_limit_min_hz": "95"}, "hp_freq_limit_max_hz"), ({"two_node_cr": "0"}, "500"), ({"two_node_cr": "nan"}, "keine Zahl"),
                          ({"max_step_up_k": "1e999"}, "keine Zahl")):
        res = settings.expert_save({"values": changes})
        assert not res["ok"] and word in res["message"], (changes, res)
    assert settings.expert_save({"values": {"hp_freq_limit_min_hz": "95", "hp_freq_limit_max_hz": "110", "two_node_cr": "7,5"}})["ok"]
    assert (config.HP_FREQ_LIMIT_MIN_HZ, config.HP_FREQ_LIMIT_MAX_HZ, config.TWO_NODE_CR) == (95, 110, 7.5)


@pytest.mark.parametrize("typed", [" sensor.room", "sensor.room \n", "\u200bsensor.room", "sensor.room\u00a0", "Sensor.Room", "\ufeffsensor.room\t"])
def test_an_entity_copied_with_a_space_is_found(typed, monkeypatch):
    """0.133.2: the sensor counted as missing, and the space cannot be seen in the options."""
    config.set_option("indoor_temp_entity", typed)
    assert config.INDOOR_TEMP_ENTITY == config.OPTIONS["indoor_temp_entity"] == config.INDOOR_TEMP_ENTITY_ID == "sensor.room"
    saved = {}
    monkeypatch.setattr(supervisor, "save_options", lambda c: (saved.update(c), (True, "ok"))[1])
    monkeypatch.setattr(config, "load", lambda path="": {})
    assert settings.expert_save({"values": {"hp_supply_setpoint_entity": typed}})["ok"] and saved == {"hp_supply_setpoint_entity": "sensor.room"}


def test_other_texts_keep_their_letters_and_a_password_every_character():
    for key, value in {"mqtt_username": " Anna ", "mqtt_password": " Se cret ", "return_valve_entities": " Binary_sensor.a, binary_sensor.B ;binary_sensor.c ",
                       "notify_service": "notify.Mobile_App_Phone ", "dhw_go_format": "On/Off"}.items():
        config.set_option(key, value)
    assert (config.MQTT_USERNAME, config.MQTT_PASSWORD, config.NOTIFY_SERVICE) == ("Anna", " Se cret ", "notify.mobile_app_phone")
    assert config.DHW_GO_FORMAT == "On/Off" and valves.entities() == ["binary_sensor.a", "binary_sensor.b", "binary_sensor.c"]


# ---------------------------------------------------------------- time of day
@pytest.mark.parametrize("text,time", [("03:15", (3, 15)), ("24:00", (0, 0)), ("25:00", (4, 5)), ("7", (4, 5)), ("", (4, 5)), ("12:60", (4, 5)),
                                       (None, (4, 5)), (" 6:05 ", (6, 5))])
def test_time_of_day(text, time):
    assert config.time_of_day(text, (4, 5)) == time


@pytest.mark.parametrize("text", ["24:00", "25:00", "x"])
def test_the_nightly_learning_runs_with_an_odd_time(text):
    """"25:00" was never reached, so nothing was learned any more, and the page Modell & Fit failed."""
    config.set_option("two_node_fit_time", text)
    local = NOW.astimezone()
    assert fit._due(local.replace(hour=5), {"date": (local - timedelta(days=1)).date().isoformat()})
    assert report.next_run(text, None, local) > local
    assert TestClient(server.create_app()).get("/api/fit").status_code == 200


def test_the_nights_output_does_not_grow_for_good(tmp_path):
    path = tmp_path / "fit_run.log"
    path.write_text("".join(f"line {k}\n" for k in range(5000)))
    fit._trim_log(str(path), limit=100_000)
    assert len(path.read_text().splitlines()) == 5000                         # small enough: untouched
    fit._trim_log(str(path), limit=10_000, keep=1000)
    lines = path.read_text().splitlines()
    assert lines[-1] == "line 4999" and lines[0].startswith("line ") and len(lines) < 100
    fit._trim_log(str(tmp_path / "none"))


def test_a_nightly_run_that_hangs_is_ended(monkeypatch, caplog):
    """0.133.2: it kept every later night and every import away until the add-on was restarted."""
    started = []
    real = subprocess.Popen

    def popen(*a, **k):
        started.append(1)
        return real(["sleep", "60"])
    monkeypatch.setattr(fit.subprocess, "Popen", popen)
    monkeypatch.setattr(fit, "_PROC", None)
    config.set_option("two_node_fit_enabled", True)
    night = NOW.astimezone().replace(hour=5)
    assert fit.maybe_start(night) == "started" and fit.running()
    first = fit._PROC
    try:
        assert fit.maybe_start(night + timedelta(days=1)) is None and first.poll() is None           # at work: left alone
        monkeypatch.setattr(fit, "_SPAWNED", fit._SPAWNED - 3600.0 * fit.MAX_RUN_H)
        assert fit.maybe_start(night + timedelta(days=1)) == "started" and len(started) == 2
        assert first.poll() is not None and fit.running() and fit._PROC is not first
        assert any("ended, the next one can start" in m for m in caplog.messages)
    finally:
        for proc in (first, fit._PROC):
            proc.kill()
            proc.wait()


# ---------------------------------------------------------------- hot water over midnight
def _dhw(start="22:00", end="06:00"):
    for key, value in dict(dhw_plan_enabled=True, dhw_window_start=start, dhw_window_end=end).items():
        config.set_option(key, value)


def _at(hour, day=3):
    return datetime(2026, 12, day, hour, 30).timestamp()


def test_a_hot_water_window_over_midnight():
    """After midnight FloorTwin looked at the next evening's window: the cheap hours before six were never used."""
    _dhw()
    assert dhw.service_day(datetime(2026, 12, 3, 2, 30).astimezone()) == date(2026, 12, 2)
    assert dhw.service_day(datetime(2026, 12, 3, 7, 0).astimezone()) == date(2026, 12, 3)
    st = {}
    evening, night = dhw.demand(st, _at(23, 2), 38.0, None), dhw.demand(st, _at(2), 38.0, None)
    assert evening["kind"] == night["kind"] == "mandatory" and evening["day"] == night["day"] == "2026-12-02"
    dhw.track(st, _at(2), True, 38.0, 0.0)                                   # charged at half past two: the evening's charge
    dhw.track(st, _at(3), False, 46.0, 0.0)
    assert st["days"]["2026-12-02"]["mandatory_done"] and dhw.demand(st, _at(4), 46.0, None)["kind"] is None
    assert dhw.demand(st, _at(22), 38.0, None)["kind"] == "mandatory"        # and the next evening its own


def test_midnight_as_the_end_of_the_window():
    _dhw("06:00", "24:00")
    ws, we = dhw.window(date(2026, 12, 3), NOW.astimezone().tzinfo)
    assert (we - ws).total_seconds() == 18 * 3600


def test_days_booked_while_the_clock_was_ahead():
    """More than ten of them pushed today out of the store, and every charge was forgotten at once."""
    _dhw("06:00", "18:00")
    st = {"days": {f"2027-01-{d:02d}": {"charges": 1, "mandatory_done": True, "extra_done": True} for d in range(1, 15)}}
    assert dhw.demand(st, _at(9), 38.0, None)["kind"] == "mandatory"
    dhw.day_state(st, "2026-12-03")["mandatory_done"] = True
    assert dhw.demand(st, _at(10), 38.0, None)["kind"] is None and set(st["days"]) == {"2026-12-03"}


# ---------------------------------------------------------------- Home Assistant
class _Resp:
    def __init__(self, data, code=200):
        self._d, self.status_code = data, code

    def raise_for_status(self):
        if self.status_code >= 400:
            raise hamod.requests.HTTPError("bad")

    def json(self):
        return self._d


def test_the_push_message_arrives(monkeypatch):
    """A notify service answers nothing; Home Assistant refuses a call that asks for an answer (400)."""
    calls = []

    def post(url, headers=None, json=None, timeout=None, params=None):
        calls.append((url, json, params))
        return _Resp({}, 400 if params else 200)
    monkeypatch.setattr(hamod.requests, "post", post)
    config.set_option("notify_service", "notify.phone")
    health.notify(hamod.HAClient("http://ha", "t"), "hello")
    assert calls == [("http://ha/api/services/notify/phone", {"title": "FloorTwin", "message": "hello"}, None)]


def test_a_home_in_fahrenheit(monkeypatch):
    config.set_option("indoor_temp_entity", "sensor.room")
    states = {"weather.home": {"state": "sunny", "attributes": {"temperature_unit": "°F"}}, "sensor.ret": {"state": "77", "attributes": {"unit_of_measurement": "°F"}}}
    monkeypatch.setattr(hamod.HAClient, "get_entity", lambda self, e: states.get(e))
    monkeypatch.setattr(hamod.HAClient, "_service", lambda self, *a, **k: {
        "weather.home": {"forecast": [{"datetime": NOW.isoformat(), "temperature": 32}, {"datetime": NOW.isoformat(), "temperature": 50}]}})
    c = hamod.HAClient("http://ha", "t")
    assert c.get_hourly_forecast("weather.home", 2) == pytest.approx([0.0, 10.0])
    assert [v for _, v in c.get_hourly_forecast_points("weather.home", 2)] == pytest.approx([0.0, 10.0])
    assert c.get_state("sensor.ret", {"sensor.ret": states["sensor.ret"]}) == pytest.approx(25.0)      # a circuit sensor: no option knows it
    history = units.convert_history([[{"entity_id": "sensor.ret", "state": "77"}, {"state": "unavailable"}, {"state": "95"}]], c.unit_of)
    assert [r["state"] for r in history[0]][1] == "unavailable" and float(history[0][2]["state"]) == pytest.approx(35.0)


def test_impossible_values_are_not_learned_from_the_history():
    config.set_option("indoor_temp_entity", "sensor.room")
    out = units.convert_history([[{"entity_id": "sensor.room", "state": "21.5"}, {"state": "-127"}, {"state": "85.0"}]], lambda e: "°C")
    assert [r["state"] for r in out[0]] == ["21.5", "unavailable", "unavailable"]


def test_a_stale_forecast_says_nothing_about_now():
    config.set_option("openweathermap_temp_entity", "weather.home")
    old = NOW.timestamp() - 80 * 3600.0
    forecast._WEATHER_CACHE.update(t=0.0, values=[], points=[(old + 3600 * k, 12.0) for k in range(48)], entity="weather.home")
    ha = FakeHA()
    ha.get_hourly_forecast_points = lambda e, n: []
    forecast._TRIED.update(t=0.0, ha=None)
    assert forecast.outdoor_hourly(ha, 3, -5.0, NOW) == [-5.0] * 4            # not the 12 °C of three days ago
    assert forecast.outdoor_now(ha, NOW) is None


# ---------------------------------------------------------------- files
def test_a_state_file_cut_off_by_a_power_failure():
    state.save({"learned": 1})
    state.save({"learned": 2})
    assert not os.path.exists(state.path() + ".tmp")
    with open(state.path(), "w", encoding="utf-8") as fh:
        fh.write('{"learned": 2, "obs')
    assert state.load()["learned"] == 1                                      # the copy, renewed every few hours
    with open(state.path() + state.BACKUP, "w", encoding="utf-8") as fh:
        fh.write("")
    assert state.load() == {"version": state.VERSION}


def test_one_value_that_is_no_number_does_not_stop_a_page(monkeypatch):
    monkeypatch.setattr(webdata, "last_cycle", lambda: None)
    app = server.create_app()

    @app.get("/x")
    def x():
        return server.JSONResponse({"a": math.inf, "b": [math.nan, 1.5], "c": np.float64(2.0)})
    app.router.routes.insert(0, app.router.routes.pop())
    assert TestClient(app).get("/x").json() == {"a": None, "b": [None, 1.5], "c": 2.0}


# ---------------------------------------------------------------- main loop
class _Loop:
    """A clock that ``sleep`` moves on, and a FloorTwin that only counts."""

    def __init__(self):
        self.t, self.cycles, self.back = 1000.0, [], None

    def clock(self):
        return self.t

    def sleep(self, s):
        self.t += s
        if self.back and self.t > self.back[0]:
            self.t, self.back = self.t - self.back[1], None

    def run_cycle(self, now=None):
        self.cycles.append(self.t)
        return {"status": 0}

    def blocking_changed(self):
        return False


def test_the_clock_is_set_back_between_two_cycles():
    """Before, FloorTwin stood still until the clock had caught up."""
    loop = _Loop()
    loop.back = (1300.0, 86400.0)
    main.run_forever(loop, 600.0, max_cycles=3, clock=loop.clock, sleep=loop.sleep)
    assert loop.cycles[1] - (loop.cycles[0] - 86400.0) < 700.0 and loop.cycles[2] - loop.cycles[1] == pytest.approx(600.0, abs=20.0)


def test_another_interval_counts_without_a_restart():
    loop = _Loop()
    config.set_option("cycle_interval_minutes", 10)
    run = loop.run_cycle

    def cycle_and_change(now):
        if len(loop.cycles) == 1:
            config.set_option("cycle_interval_minutes", 5)
        return run()
    loop.run_cycle = cycle_and_change
    main.run_forever(loop, main.interval_s, max_cycles=3, clock=loop.clock, sleep=loop.sleep)
    assert np.diff(loop.cycles) == pytest.approx([600.0, 300.0], abs=20.0)


def test_an_error_between_two_cycles_does_not_end_the_add_on():
    loop = _Loop()
    loop.blocking_changed = lambda: 1 / 0
    assert main.run_forever(loop, 600.0, max_cycles=2, clock=loop.clock, sleep=loop.sleep) == 2


# ---------------------------------------------------------------- smaller parts of the control
@pytest.mark.parametrize("start,known", [(-200.0, True), (0.0, False), (60.0, False), ("x", False)])
def test_start_of_the_degree_minutes(start, known):
    config.set_option("hp_gm_start", 0)
    assert (hpdrive.gm_limits({"gm_start": start})["start"] is not None) == known


@pytest.mark.parametrize("text,value", [("45", 45.0), ("-7,5", -7.5), ("nan", None), ("inf", None), ("5000", None), ("auto", None), ("x", None)])
def test_fixed_shift_of_the_pv_forecast(text, value):
    config.set_option("pv_forecast_shift_min", text)
    assert pvshift.fixed_min() == value


def test_a_spike_of_the_house_meter_is_not_learned():
    st = {}
    household.update(st, NOW, 0.5)
    household.update(st, NOW, 6000.0)
    assert max(st[household.STATE_KEY]["kw"]) == 0.5


def test_a_pause_decided_while_the_clock_was_ahead():
    config.set_option("storage_min_pause_hours", 3)
    assert hpdelay.pause_left_h({"pause_since": 1000.0 + 30 * 86400.0}, 1000.0) == 3.0
    assert hpdelay.pause_left_h({"pause_since": 1000.0}, 1000.0 + 3600.0) == 2.0


def _window(st, start, minutes, phase="heat"):
    for k in range(minutes):
        heatwindow.minute(st, start + 60.0 * k, phase=phase, freq=40.0, power_kw=3.0, net_kw=3.0, base_kw=3.0, temp=0.0, hz=40.0)
    return start + 60.0 * minutes


@pytest.mark.parametrize("gap_min,length,full", [(3, 83.0, True), (120, 80.0, False), (-3000, 80.0, False), (-3, 77.0, True)])
def test_a_defrost_nobody_saw(gap_min, length, full):
    """The add-on was off for two hours in a heating window: it is not known as a window of three hours.  A clock put
    right by a few minutes changes nothing."""
    st = {}
    t = _window(st, 1.0e9, 30)
    heatwindow.minute(st, t, phase="defrost", freq=40.0, power_kw=-2.0, net_kw=3.0, temp=0.0)
    t = _window(st, _window(st, t + 60.0, 40) + 60.0 * gap_min, 40)
    heatwindow.minute(st, t, phase="defrost", freq=40.0, power_kw=-2.0, net_kw=3.0, temp=0.0)
    _window(st, t + 60.0, 5)
    first, second = heatwindow.windows(st)
    assert first["ended_by"] == second["ended_by"] == "defrost" and second["full"] == full
    assert second["minutes"] == pytest.approx(length, abs=3.0) and second["start"] < second["end"]


def test_the_limit_learns_again_after_the_clock_was_ahead():
    st = {"run_since": 9.0e9, "last_defrost": 9.0e9}
    freqlimit.learn(st, 1.0e9, freq=40.0, delivered_kw=3.0, temp=2.0, blocked=False)
    assert st["run_since"] == 1.0e9
    freqlimit.learn(st, 1.0e9 + 3600.0, freq=40.0, delivered_kw=3.0, temp=2.0, blocked=False)
    assert st["learn"].get("blocked") not in ("start", "after_defrost")


# ---------------------------------------------------------------- prices
def _prices(step_min, prices):
    opt = price.PriceOptimizer()
    opt._parse_price_entries([{"start_time": (NOW + timedelta(minutes=step_min * k)).isoformat(), "price": p} for k, p in enumerate(prices)], NOW)
    return opt


def test_half_hour_prices_count_with_their_mean():
    """Octopus Energy: the hour took its first half hour, the statistics its last one."""
    opt = _prices(30, [0.10, 0.30, 0.20, 0.20])
    assert [round(p, 3) for _, p in opt.hourly_entries()] == [0.2, 0.2]
    assert opt.get_hourly_grid_prices(2, NOW) == pytest.approx([0.2, 0.2])
    assert opt.mean_price(NOW, NOW + timedelta(minutes=30)) == pytest.approx(0.10)
    plan = {"hours": {}}
    stats.record_prices(plan, opt.hourly_entries())
    assert [h["p"] for h in plan["hours"].values()] == pytest.approx([0.2, 0.2])


def test_a_gap_at_the_start_of_the_quarter_prices():
    opt = price.PriceOptimizer()
    at = [0, 60, 75, 90, 105]
    opt._parse_price_entries([{"start_time": (NOW + timedelta(minutes=m)).isoformat(), "price": p} for m, p in zip(at, [0.5, 0.1, 0.2, 0.3, 0.4])], NOW)
    assert [round(p, 3) for _, p in opt.hourly_entries()] == [0.5, 0.25]


def test_a_price_that_is_no_number_is_left_out():
    assert [p for _, p in _prices(60, [0.2, float("nan"), 0.3, float("inf")]).hourly_entries()] == [0.2, 0.3]


def test_hours_of_a_clock_that_ran_ahead_leave_the_statistics():
    hours = {stats.hour_key(NOW + timedelta(days=d)): {"p": 0.1} for d in (-1, 0, 1, 30)}
    stats._prune(hours, NOW)
    assert len(hours) == 3
    assert stats.load_plan()["hours"] == {}
    with open(os.path.join(config.DATA_DIR, stats.PLAN_FILE), "w", encoding="utf-8") as fh:
        fh.write('{"hours": 5}')
    assert stats.load_plan()["hours"] == {}


# ---------------------------------------------------------------- history import
def _csv(name, lines, encoding="utf-8", sep=","):
    os.makedirs(ii.import_dir(), exist_ok=True)
    path = os.path.join(ii.import_dir(), name)
    with open(path, "wb") as fh:
        fh.write("\n".join(sep.join(row) for row in lines).encode(encoding))
    return path


def _rows(day="2026-11-01", value="21,5"):
    return [["Zeit", "Wohnzimmer °C"]] + [[f"{day}T{h:02d}:00:00Z", value] for h in range(24)]


@pytest.mark.parametrize("encoding,sep", [("utf-8", ";"), ("utf-8-sig", ";"), ("utf-16", ";"), ("utf-16", "\t"), ("utf-8-sig", "\t")])
def test_files_as_excel_and_powershell_save_them(encoding, sep):
    series, layouts = ii.read_files([_csv("a.csv", _rows(), encoding, sep)])
    (sid, s), = series.items()
    assert "Wohnzimmer" in sid and len(s["t"]) == 24 and s["v"] == pytest.approx(21.5)


def test_one_broken_file_does_not_stop_the_others():
    good = _csv("good.csv", _rows(value="21.5"))
    broken = os.path.join(ii.import_dir(), "broken.zip")
    with open(broken, "wb") as fh:
        fh.write(b"PK\x03\x04 cut off")
    gz = os.path.join(ii.import_dir(), "cut.csv.gz")
    with open(gz, "wb") as fh:
        fh.write(b"\x1f\x8b\x08\x00abc")
    series, layouts = ii.read_files([broken, gz, good])
    assert len(series) == 1 and layouts["broken.zip"] == layouts["cut.csv.gz"] == ii.UNREADABLE
    assert "broken.zip" in settings.unreadable(layouts) and settings.unreadable({"a": "wide"}) == ""


def test_times_outside_any_measurement():
    """A single line of 1970 made the import build decades of minutes; one in the future hid Home Assistant until then."""
    rows = _rows(value="21.5") + [["1970-01-01T00:00:00Z", "5"], ["2099-01-01T00:00:00Z", "5"]]
    (s,), _ = [list(x.values()) if isinstance(x, dict) else x for x in ii.read_files([_csv("a.csv", rows)])]
    assert len(s["t"]) == 24 and s["v"].max() == 21.5


def test_two_columns_of_the_same_name_and_fahrenheit():
    rows = [["time", "temp", "temp", ""]] + [[f"2026-11-01T{h:02d}:00:00Z", "20", "30", "1"] for h in range(24)]
    series, _ = ii.read_files([_csv("a.csv", rows)])
    assert sorted(float(s["v"].mean()) for s in series.values()) == [20.0, 30.0]
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("x.csv", "name,tags,time,value\n" + "".join(f"°F,entity_id=room,{1762000000 + 60 * k}000000000,68\n" for k in range(50)))
    path = os.path.join(ii.import_dir(), "f.zip")
    with open(path, "wb") as fh:
        fh.write(buf.getvalue())
    series, _ = ii.read_files([path])
    assert all(s["v"] == pytest.approx(20.0) and s["unit"] == "°C" for s in series.values()) and series


def _cut_off(**more):
    os.makedirs(ii.import_dir(), exist_ok=True)
    ii._write_json(os.path.join(ii.import_dir(), import_job.STATUS), {"state": "running", "action": "remove", "steps": [{"step": "build", "ok": True}], **more})


def test_a_restart_in_the_middle_of_the_import(monkeypatch):
    """The page said "running" for good and the rest was never learned."""
    monkeypatch.setattr(import_job, "_THREAD", None)
    monkeypatch.setattr(fit, "running", lambda: False)
    ran = []
    monkeypatch.setattr(import_job, "run", lambda *a: ran.append(a[1:]))
    _cut_off()
    assert import_job.maybe_start("ha")
    import_job._THREAD.join(5)
    assert ran == [("remove", True)]
    monkeypatch.setattr(import_job, "_THREAD", None)                         # cut off again: the computer cannot do it
    _cut_off(again=True)
    assert not import_job.maybe_start("ha")
    status = import_job.load_status()
    assert status["state"] == "error" and status["steps"][-1]["reason"] == import_job.CUT_OFF and len(status["steps"]) == 2
    assert settings.import_view()["status"]["steps"][-1]["step"] == "Neustart"


def test_the_second_try_is_noted(monkeypatch):
    monkeypatch.setattr(ii, "build", lambda: {"status": "error", "reason": "x"})
    assert import_job.run(FakeHA(), "apply", True)["again"] is True and import_job.load_status()["again"] is True
    assert "again" not in import_job.run(FakeHA(), "apply")


# ---------------------------------------------------------------- hydraulic balancing
@pytest.fixture
def circuits_setup(monkeypatch):
    monkeypatch.setattr(balance_job, "_THREAD", None)
    for key, entity in (("dhw_status_entity", "binary_sensor.dhw"), ("fireplace_status_entity", "binary_sensor.fire"),
                        ("outdoor_temp_entity", "sensor.outdoor"), ("thermal_power_entity", "sensor.pth"), ("target_indoor_temp_entity", "input_number.target")):
        config.set_option(key, entity)
    data = balance_job.load()
    balance_job.save_setup(data, _setup(), datetime(2026, 11, 25, tzinfo=timezone.utc))
    balance_job.save(data)


def test_a_reading_entered_during_the_evaluation_is_kept(circuits_setup, monkeypatch):
    """The evaluation wrote back what it had read a minute before; the owner's reading was gone without a word."""
    refresh = balance_job.refresh_recommendation

    def meanwhile(data, now):
        body = {"rows": [{"Kreis": "ca", "abgelesen": 0.8}, {"Kreis": "cb", "abgelesen": 0.6}]}
        monkeypatch.setattr(balance_job, "refresh_recommendation", refresh)
        res = circuits.new_reading(body)
        assert res["ok"], res
        return refresh(data, now)
    monkeypatch.setattr(balance_job, "refresh_recommendation", meanwhile)
    assert balance_job.run(HistHA(VALUES), NOW)["status"] == "edited"
    assert len(balance_job.load()["revisions"]) == 2 and os.path.exists(balance_job.flag_path())
    res = balance_job.maybe_run(HistHA(VALUES), NOW.astimezone())            # right afterwards with the new reading
    assert res["status"] == "ok" and len(balance_job.load()["revisions"]) == 2 and balance_job.load()["nights"]


def test_the_evaluation_does_not_hold_the_control_up(circuits_setup, monkeypatch):
    go, done = threading.Event(), threading.Event()
    monkeypatch.setattr(balance_job, "maybe_run", lambda *a: (go.wait(5), done.set()))
    local = NOW.astimezone()
    assert balance_job.maybe_start(HistHA(VALUES), local)
    assert not done.is_set() and not balance_job.maybe_start(HistHA(VALUES), local)       # one at a time
    go.set()
    balance_job._THREAD.join(5)
    assert done.is_set()


def test_a_failing_recommendation_does_not_start_every_cycle(circuits_setup, monkeypatch):
    monkeypatch.setattr(balance_job, "refresh_recommendation", lambda *a: 1 / 0)
    local = NOW.astimezone()
    res = balance_job.maybe_run(HistHA(VALUES), local)
    assert res["status"] == "ok" and not res["recommendation"] and balance_job.load()["nights"]
    assert not balance_job.due(local + timedelta(minutes=10))


@pytest.mark.parametrize("start,end,first,hours", [("22:00", "06:00", "2026-12-02 22:00", 8), ("00:00", "06:00", "2026-12-03 00:00", 6),
                                                    ("23:30", "05:00", "2026-12-02 23:30", 5.5)])
def test_a_night_over_midnight(start, end, first, hours):
    s = balance.Setup(night_start=start, night_end=end)
    a, b = s.night(pd.Timestamp("2026-12-03").tz_localize("Europe/Berlin"))
    assert a.strftime("%Y-%m-%d %H:%M") == first and (b - a).total_seconds() == hours * 3600


def test_nights_over_midnight_are_evaluated(circuits_setup):
    data = balance_job.load()
    s = balance_job.setup_of(data)
    s.night_start, s.night_end = "22:00", "06:00"
    balance_job.save_setup(data, s, datetime(2026, 11, 25, tzinfo=timezone.utc))
    assert balance_job.evaluate_nights(HistHA(VALUES), data, NOW, 22.0) and any(n.get("valid") for n in data["nights"].values())


@pytest.mark.parametrize("change,word", [
    (lambda s: setattr(s.circuits[1], "name", "ca"), "Heizkreise"), (lambda s: s.distributors.append(balance.Distributor("D", "sensor.x")), "Verteiler"),
    (lambda s: [setattr(r, "role", "ignore") for r in s.rooms], "regeln"), (lambda s: setattr(s, "night_end", "25:00"), "Nachtfenster"),
    (lambda s: setattr(s, "night_end", s.night_start), "Nachtfenster")])
def test_circuits_nobody_can_evaluate(change, word):
    s = _setup()
    assert s.validate() == []
    change(s)
    assert any(word in m for m in s.validate())


def test_numbers_and_times_of_the_circuit_table(circuits_setup):
    assert balance_csv._num("inf", 1.0) == 1.0 and balance_csv._num("nan", 1.0) == 1.0 and balance_csv._num("0,7") == 0.7
    assert [balance_csv._time(v, "00:00") for v in ("22", "6:5", "24:00", "25:00", "x")] == ["22:00", "06:05", "00:00", "00:00", "00:00"]
    res = circuits.new_reading({"rows": [{"Kreis": "ca", "abgelesen": 80}, {"Kreis": "cb", "abgelesen": 0.6}]})
    assert not res["ok"] and "30" in res["message"]


# ---------------------------------------------------------------- the setup check
def test_the_setup_check_names_the_error():
    row = {"type": "cycle", "ts": NOW.isoformat(), "status": 7, "error": "ValueError: boom", "sent": False}
    item = setup.cycle_item(row, NOW.timestamp() + 60.0)
    assert item["level"] == "bad" and "boom" in item["text"]
    config.set_option("target_outlet_temp_entity", "")
    assert setup.output_item(row, [row])["level"] == "bad"


def test_the_time_of_the_last_good_cycle_counts_not_the_failed_one(monkeypatch):
    ha = FakeHA()
    monkeypatch.setattr(cycle, "read_measurement", lambda *a, **k: 1 / 0)
    ft = cycle.FloorTwin(ha)
    ft.state["last_good"] = NOW.timestamp() - 3600.0
    ft.run_cycle(NOW.timestamp())
    status = ha.written["sensor.floortwin_status"][1]
    assert datetime.fromisoformat(status["last_updated"]) == NOW - timedelta(hours=1)
