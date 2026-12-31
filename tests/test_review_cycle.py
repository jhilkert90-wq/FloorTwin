"""0.133.1, second code review: what a user may set and what may happen, in the control loop with each storage mode."""
import json
import logging
import math
import os
from datetime import datetime, timezone

import pytest
from fastapi.testclient import TestClient

from floortwin import config, cycle, forecast, health, outputs, state
from floortwin.web import server

from .test_both_modes import MODES, T0, _house

STATUS, SETPOINT = "sensor.floortwin_status", "sensor.ml_vorlauftemperatur"


class Run:
    """The control loop with its minute loop on the simulated house.  ``step(entity=value)`` runs one cycle with these
    values in Home Assistant; what the house measures itself (room, outdoor, supply …) has to be given every time."""

    def __init__(self, mode, **options):
        self.ha, self.house = _house(mode, set())
        for key, value in options.items():
            config.set_option(key, value)
        self.ha.values["number.cap"] = 120
        self.pushed = []
        self.ha.call_service = lambda domain, name, body: self.pushed.append((f"{domain}.{name}", body["message"]))
        self.now, self.rows = T0, []
        self.ft = cycle.FloorTwin(self.ha)
        self.ft.observer.state.update(t=self.now - 600, x=[self.house.tr, self.house.ts, 0.0], P=[[4e-4, 0, 0], [0, 0.05, 0], [0, 0, 1e-4]])

    def step(self, n=1, **values):
        for _ in range(n):
            running = self.house.power > 0.05
            self.ha.values.update({"sensor.hz": 30.0 if running else 0.0, "sensor.el": 700.0 if running else 20.0, "sensor.gm": "unknown",
                                   "sensor.bt16": -2.0 if running else 0.0, "sensor.cd": 65535})
            self.ha.attrs["sensor.gm"] = {"gm_now": -210.0 if running else 20.0, "gm_start": -200.0, "supply_actual_c": 30.0}
            self.ha.values.update({k.replace("__", "."): v for k, v in values.items()})
            self.rows.append(self.ft.run_cycle(self.now))
            for k in (3, 6, 9):
                self.ft.freq_tick(self.now + 60.0 * k)
            self.now += 600.0
            self.house.advance()
        return self.rows[-1]

    @property
    def cap(self):
        return self.ha.values["number.cap"]

    def status(self):
        return self.ha.written[STATUS][1]


def _when(iso):
    return datetime.fromisoformat(iso).timestamp()


CAP = {"hp_freq_limit_control_entity": "number.cap"}


# ---------------------------------------------------------------- the frequency limit does not stay behind
@pytest.mark.parametrize("mode", MODES)
@pytest.mark.parametrize("event", ["off", "cool", "shadow"])
def test_the_limit_leaves_the_heat_pump_when_floortwin_stops_heating(mode, event):
    r = Run(mode, **CAP)
    r.step(2)
    assert r.cap < 120                                                       # FloorTwin's own limit
    if event == "shadow":
        config.set_option("mode", "shadow")
    r.step(climate__hp=event if event != "shadow" else "heat")
    assert r.cap == 120
    r.ha.values["number.cap"] = 60                                           # set by hand: left alone from now on
    r.step(2)
    assert r.cap == 60
    if event == "shadow":
        config.set_option("mode", "active")
    r.step(climate__hp="heat")
    assert r.cap not in (60, 120) and r.rows[-1]["status"] == outputs.STATE_OK          # and it limits again


@pytest.mark.parametrize("mode", MODES)
def test_the_limit_survives_a_short_outage_and_not_a_long_one(mode):
    r = Run(mode, fallback_room_missing_min=0, **CAP)
    r.step(2)
    cap = r.cap
    r.step(3, sensor__room="unavailable")
    assert r.rows[-1]["status"] == outputs.STATE_MISSING_SENSORS and r.rows[-1]["missing"] == ["sensor.room"]
    assert r.cap == cap < 120                                                # 20 minutes: most outages are over sooner
    r.step(sensor__room="unavailable")
    assert r.cap == 120
    assert r.step()["status"] == outputs.STATE_OK and r.cap < 120


@pytest.mark.parametrize("mode", MODES)
def test_the_legacy_add_on_keeps_its_limit(mode):
    """Back in shadow because the old add-on runs again: FloorTwin writes nothing at all."""
    r = Run(mode, **CAP)
    r.step(2)
    cap, count = r.cap, len(r.ha.numbers)
    config.set_option("mode", "shadow")
    r.ha.values["sensor.ml_heating_state"] = "0"
    r.step(2)
    assert r.cap == cap and len(r.ha.numbers) == count


@pytest.mark.parametrize("mode", MODES)
def test_a_limit_entity_that_is_away_is_released_once_it_is_back(mode):
    r = Run(mode, **CAP)
    r.step(2)
    cap = r.cap
    r.step(2, climate__hp="off", number__cap="unavailable")
    r.step(climate__hp="off", number__cap=cap)
    assert r.cap == 120


# ---------------------------------------------------------------- operating mode, target and outdoor sensor
@pytest.mark.parametrize("mode", MODES)
@pytest.mark.parametrize("word", ["heat_cool", "on", "auto"])
def test_other_words_for_heating(mode, word):
    r = Run(mode)
    assert r.step(2, climate__hp=word)["status"] == outputs.STATE_OK and r.rows[-1]["sent"]


@pytest.mark.parametrize("mode", MODES)
def test_target_and_operating_mode_away_for_long(mode):
    """Before, nothing was sent for as long as it lasted, and the heat pump kept its last setpoint."""
    r = Run(mode)
    r.step(2)
    gone = {"climate__hp": "unavailable", "input_number__target": "unknown"}
    r.step(2, **gone)
    assert [x["status"] for x in r.rows[-2:]] == [outputs.STATE_MISSING_SENSORS] * 2 and "inputs_held" not in r.rows[-1]
    row = r.step(3, **gone)                                                  # half an hour without a value
    assert row["status"] == outputs.STATE_OK and row["sent"] and row["target"] == 22.3
    assert row["inputs_held"]["target"] == {"entity": "input_number.target", "value": "22.3", "age_min": 50}
    assert row["inputs_held"]["mode"]["value"] == "heat"
    why = {i["key"]: i["text"] for i in TestClient(server.create_app()).get("/api/why").json()["items"]}
    assert "input_number.target" in why["Solltemperatur fehlt"] and "climate.hp" in why["Betriebsart fehlt"]
    row = r.step(climate__hp="heat", input_number__target=21.0)
    assert "inputs_held" not in row and row["target"] == 21.0
    config.set_option("fallback_room_missing_min", 0)                        # switched off: as before
    assert r.step(5, **gone)["status"] == outputs.STATE_MISSING_SENSORS


@pytest.mark.parametrize("mode", MODES)
def test_the_outdoor_sensor_is_dead_for_days(mode):
    """No weather service either: with a room temperature the last value goes on counting, without one it does not."""
    r = Run(mode)
    r.step(2)
    r.now += 40 * 3600.0
    row = r.step(sensor__outdoor="unavailable")
    assert row["status"] == outputs.STATE_OK and row["outdoor_held"]["value"] == 0.0 and row["outdoor_held"]["age_min"] > 40 * 60
    row = r.step(sensor__outdoor="unavailable", sensor__room="unavailable")
    assert row["status"] == outputs.STATE_MISSING_SENSORS and row["missing"] == ["sensor.room", "sensor.outdoor"]


@pytest.mark.parametrize("mode", MODES)
@pytest.mark.parametrize("entity,value,used", [("sensor.room", -127, None), ("sensor.room", 85, None), ("sensor.outdoor", 85, 0.0)])
def test_a_value_no_sensor_can_have_counts_as_missing(mode, entity, value, used):
    r = Run(mode, notify_service="notify.phone")
    r.step(2)
    row = r.step(2, **{entity.replace(".", "__"): value})
    if entity == "sensor.room":
        assert row["status"] == outputs.STATE_MISSING_SENSORS and row["missing"] == ["sensor.room"]
    else:
        assert row["status"] == outputs.STATE_OK and row["meas"]["outdoor"] == used
    assert row["meas"].get("room") != value
    assert health.load()["failed"].get(entity) is not None
    assert any("Unmöglicher Messwert" in text and entity in text for _, text in r.pushed)


# ---------------------------------------------------------------- a cycle that ends with an error
@pytest.mark.parametrize("mode", MODES)
def test_a_failing_cycle_says_so_and_hands_over(mode, monkeypatch):
    """Before, the status stayed "OK" while the heat pump kept an old setpoint and an old frequency limit."""
    r = Run(mode, notify_service="notify.phone", **CAP)
    r.step(2)
    good, cap, kept = r.now - 600.0, r.cap, r.ft.state

    def broken(*args, **kwargs):
        raise ValueError("boom")
    with monkeypatch.context() as m:
        m.setattr(cycle, "read_measurement", broken)
        for n in range(1, 5):
            row, status = r.step(), r.status()
            assert row["status"] == outputs.STATE_ERROR and "boom" in row["error"]
            assert status["code"] == outputs.STATE_ERROR and status["failed_cycles"] == n
            assert _when(status["last_updated"]) == pytest.approx(good, abs=1.0)        # the automation sees how old the setpoint is
            assert r.cap == (cap if n < cycle.ERROR_CYCLES else 120)
            assert [e for e, text in r.pushed if "boom" in text] == ([] if n < cycle.ERROR_CYCLES else ["notify.phone"])
        assert r.ft.state is kept                                            # the stored state is not the reason: nothing is lost
        client = TestClient(server.create_app())
        assert client.get("/api/now").json()["status"] == outputs.STATE_ERROR
        assert any("boom" in i["text"] for i in client.get("/api/why").json()["items"])
    row = r.step()
    assert row["status"] == outputs.STATE_OK and row["sent"] and r.cap < 120
    assert "failed_cycles" not in r.status() and _when(r.status()["last_updated"]) > good


@pytest.mark.parametrize("mode", MODES)
@pytest.mark.parametrize("copy", [True, False])
def test_one_broken_value_in_the_state_does_not_stop_the_control_for_good(mode, copy):
    r = Run(mode)
    r.step(2)
    assert os.path.exists(state.path() + state.BACKUP)
    if not copy:
        os.remove(state.path() + state.BACKUP)
    r.ft.state["status_last"] = 5
    row = r.step(3)
    assert [x["status"] for x in r.rows[-3:]] == [outputs.STATE_ERROR] * 2 + [outputs.STATE_OK]
    assert row["state_replaced"] == ("copy" if copy else "empty") and row["sent"]
    with open(state.path() + state.FAILED, encoding="utf-8") as fh:          # kept for the search for the fault
        assert json.load(fh)["version"] == state.VERSION
    assert r.step()["status"] == outputs.STATE_OK and r.ft.observer.ready


@pytest.mark.parametrize("mode", MODES)
@pytest.mark.parametrize("copy", ["good", "broken", "none"])
def test_the_add_on_starts_with_a_broken_state(mode, copy):
    r = Run(mode)
    r.step()
    names = [state.path()] + [state.path() + state.BACKUP] * (copy == "broken")
    for name in names:
        with open(name, "w", encoding="utf-8") as fh:
            json.dump({"version": state.VERSION, "fire": 5, "observer": "x"}, fh)
    if copy == "none":
        os.remove(state.path() + state.BACKUP)
    r.ft = cycle.FloorTwin(r.ha)
    assert r.ft.observer.ready is (copy == "good")                      # what was learned is kept
    assert r.step(2)["status"] == outputs.STATE_OK and os.path.exists(state.path() + state.FAILED)


@pytest.mark.parametrize("mode", MODES)
@pytest.mark.parametrize("x", [[math.nan, 25.0, 0.0], [22.0, 25.0], None, ["a", 1, 2]])
def test_the_observer_starts_again_with_broken_values(mode, x):
    r = Run(mode)
    r.step()
    r.ft.observer.state["x"] = x
    row = r.step()
    assert row["status"] == outputs.STATE_OK and row["state"]["screed"] == pytest.approx(r.house.ts, abs=3.0)


@pytest.mark.parametrize("mode", MODES)
def test_an_error_at_another_sensor_does_not_keep_the_setpoint_back(mode, monkeypatch):
    r = Run(mode)
    r.step()
    monkeypatch.setattr(outputs.Publisher, "own", lambda *a, **k: 1 / 0)
    row = r.step()
    assert row["sent"] and float(r.ha.written[SETPOINT][0]) == row["C"]["outlet"]


@pytest.mark.parametrize("mode", MODES)
def test_no_output_entity_means_nothing_is_sent(mode):
    r = Run(mode, target_outlet_temp_entity="")
    assert r.step(2)["sent"] is False and "" not in r.ha.written


@pytest.mark.parametrize("mode", MODES)
def test_the_log_stays_readable(mode):
    """NaN is no JSON: the browser and every other program refuse the whole line."""
    r = Run(mode)
    row = r.step()
    r.ft._log({**row, "x": math.nan, "y": [1.0, math.inf]})

    def refuse(word):
        raise AssertionError(word)
    with open(r.ft.log_path, encoding="utf-8") as fh:
        rows = [json.loads(line, parse_constant=refuse) for line in fh]
    assert rows[-1]["x"] is None and rows[-1]["y"] == [1.0, None]


# ---------------------------------------------------------------- options no installation can work with
@pytest.mark.parametrize("mode", MODES)
@pytest.mark.parametrize("options", [
    {"two_node_cr": 0}, {"two_node_cs": 0, "two_node_r": 0}, {"two_node_u": -1}, {"max_step_up_k": 0, "max_step_down_k": 0},
    {"cascade_slab_hours": 0}, {"cycle_interval_minutes": 0}, {"outlet_round_digits": -3}, {"clamp_min_abs": 40, "clamp_max_abs": 20},
    {"hp_freq_limit_min_hz": 90, "hp_freq_limit_max_hz": 30}, {"two_node_p_max_kw": 0}, {"two_node_flow_lpm": 0}, {"hp_gm_start": 100}],
    ids=lambda o: "+".join(o))
def test_an_impossible_option_does_not_stop_the_control(mode, options, caplog):
    r = Run(mode, **options)
    row = r.step(2)
    assert row["status"] == outputs.STATE_OK and row["sent"]
    assert config.CLAMP_MIN_ABS < config.CLAMP_MAX_ABS and config.CLAMP_MIN_ABS <= row["C"]["outlet"] <= config.CLAMP_MAX_ABS
    assert [x.getMessage() for x in caplog.records if x.exc_info] == []


# ---------------------------------------------------------------- clock and heat pump
@pytest.mark.parametrize("mode", MODES)
def test_the_clock_ran_ahead_and_is_put_right(mode, caplog):
    """Thirty days ahead after a power cut, then right again: what was noted then must not hold anything up."""
    r = Run(mode, **CAP)
    r.now += 30 * 86400.0
    r.step(3)
    r.ft.state["dhw"]["days"][datetime.fromtimestamp(r.now, tz=timezone.utc).date().isoformat()].update(mandatory_done=True)
    r.now = T0
    row = r.step(4)
    assert row["status"] == outputs.STATE_OK and row["sent"]
    assert float(r.ft.state.get("run_since") or 0.0) <= r.now and float(r.ft.state["freqlimit"].get("run_since") or 0.0) <= r.now
    assert r.ft._run_hours_left(r.now, True) <= config.STORAGE_MIN_RUN_HOURS
    assert all(day < "2026-12-06" for day in r.ft.state["dhw"]["days"])
    assert all(t <= r.now for t, _ in r.ft.observer.state["obs"])
    assert [x.getMessage() for x in caplog.records if x.exc_info or x.levelno >= logging.ERROR] == []


@pytest.mark.parametrize("mode", MODES)
@pytest.mark.parametrize("start", [0.0, 60.0, "unknown"])
def test_a_start_value_of_the_degree_minutes_that_is_none(mode, start, caplog):
    """0 (not read yet) or a cooling value divided by zero in the heat pump model."""
    r = Run(mode)
    r.step()
    r.ha.attrs["sensor.gm"] = {"gm_now": -210.0, "gm_start": start}
    row = r.ft.run_cycle(r.now)
    assert row["status"] == outputs.STATE_OK and [x.getMessage() for x in caplog.records if x.exc_info] == []


@pytest.mark.parametrize("mode", MODES)
def test_the_weather_service_does_not_answer(mode):
    """Every request waits for its time-out, so a cycle asks once and then leaves it alone for some minutes."""
    asked = []
    r = Run(mode, openweathermap_temp_entity="weather.home")
    r.ha.values["weather.home"] = "cloudy"
    r.ha.get_hourly_forecast_points = lambda e, n: asked.append(e) or []
    r.ha.get_hourly_forecast = lambda e, n: []
    r.ha.get_hourly_forecast_humidity = r.ha.get_hourly_forecast_wind = lambda e, n: asked.append(e) or []
    forecast._TRIED.update(t=0.0, ha=None)
    assert r.step(2)["status"] == outputs.STATE_OK
    assert len(asked) == 1
