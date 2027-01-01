"""0.134.0 (under trial, ``room_sensor_standstill``): a room sensor that keeps an old value, in the control with each storage
mode, in the messages, in the learning and on the pages."""
import json
from datetime import datetime, timezone

import numpy as np
import pandas as pd
import pytest
from fastapi.testclient import TestClient

from floortwin import balance, balance_job, config, development, health, outputs, rooms, standstill, state
from floortwin.ha import HAClient
from floortwin.web import live, server, setup, why

from .test_both_modes import MODES, PAGES, T0
from .test_review_cycle import Run

ROOM, SETPOINT = "sensor.room", "sensor.ml_vorlauftemperatur"
H = 3600.0
TRIAL = {"room_sensor_standstill": True}


def _iso(t):
    return datetime.fromtimestamp(t, tz=timezone.utc).isoformat()


@pytest.fixture(autouse=True)
def _options():
    before = {k: getattr(config, k.upper()) for k in ("room_sensor_standstill", "room_sensor_standstill_hours", "fallback_room_missing_min", "room_control_mode")}
    yield
    for k, v in before.items():
        config.set_option(k, v)


class Still(Run):
    """The simulated house with Home Assistant's times: ``last_changed`` and ``last_updated`` of every entity in the time of
    the simulation.  ``stop()`` keeps the value a sensor shows now, ``go()`` lets it work again."""

    def __init__(self, mode, **options):
        super().__init__(mode, **options)
        self.seen, self.fixed, self.reported = {}, {}, {}
        states = self.ha.get_all_states

        def timed():
            self.ha.values.update(self.fixed)
            out = states()
            for e, s in out.items():
                if self.seen.get(e, (None,))[0] != s["state"]:
                    self.seen[e] = (s["state"], self.now)
                s["last_changed"] = s["last_updated"] = _iso(self.seen[e][1])
            return out
        self.ha.get_all_states = timed
        self.ha.last_reported = lambda e: self.reported.get(e)
        self.ft.state["room_still"] = {"at": self.now - 600, "first": {e: self.now - 9 * H for e in standstill.watched()}}      # watched for a while

    def stop(self, entity=ROOM, value=None, hours=0.0):
        """``hours``: as if it had been so for that long already."""
        self.fixed[entity] = self.ha.values[entity] if value is None else value
        self.seen[entity] = (str(self.fixed[entity]), self.now - hours * H)

    def go(self, entity=ROOM):
        self.fixed.pop(entity)

    def told(self, entity=ROOM):
        """The push messages about this sensor."""
        return [text for _, text in self.pushed if entity in text]

    @property
    def flags(self):
        return self.ft.state["room_still"]["flags"]


def _stands(mode, hours=6.0, **options):
    """A run in which the room sensor has just been given up."""
    r = Still(mode, **{**TRIAL, **options})
    r.step(2)
    r.stop(hours=hours)
    r.step()
    return r


# ---------------------------------------------------------------- the control
@pytest.mark.parametrize("mode", MODES)
def test_the_heating_curve_takes_over_and_gives_back(mode, caplog):
    r = Still(mode, **TRIAL)
    r.step(2)
    r.stop(hours=5.9)
    source = "storage" if mode == "active" else "C"
    row = r.step()
    assert "standstill" not in row and row["C"]["source"] == source and row["meas"]["room"] is not None
    row = r.step()                                                 # six hours: at once, no second wait of 30 minutes
    assert row["standstill"] == {ROOM: {"since": _iso(r.now - 600 - 6 * H - 240)[:19] + "+00:00", "does": "curve", "hours": 6.1}}
    assert row["C"]["source"] == "room_missing" and row["status"] == outputs.STATE_FALLBACK
    assert row["meas"]["room"] is None and row["room_fallback"]["still"] and row["room_fallback"]["missing_min"] == 364
    assert r.ha.written[SETPOINT][0] == row["C"]["outlet"] and row["sent"]
    assert config.CLAMP_MIN_ABS <= row["C"]["outlet"] <= config.CLAMP_MAX_ABS
    assert not row.get("storage") and r.ft.plan_missing == "indoor temperature missing"
    r.go()
    r.house.tr += 0.3
    r.house._write()
    row = r.step()
    assert "standstill" not in row and row["C"]["source"] == source and row["status"] == outputs.STATE_OK
    assert r.flags == {} and len(r.ft.state["room_still"]["log"]) == 1 and "room_missing_since" not in r.ft.state
    assert sum("without a change" in m for m in caplog.messages) == 1


@pytest.mark.parametrize("mode", MODES)
def test_switched_off_it_is_only_written_down(mode, tmp_path):
    on = _stands(mode, room_sensor_standstill=False)
    folder = config.DATA_DIR
    config.set_option("data_dir", str(tmp_path / "plain"))
    plain = Run(mode)                                              # without Home Assistant's times: a new value every time
    plain.step(2)
    row, same = on.rows[-1], plain.step(sensor__room=on.fixed[ROOM])
    config.set_option("data_dir", folder)
    assert row["standstill"][ROOM]["does"] is None and on.flags[ROOM]["used"] is False
    for k in ("C", "meas", "state", "observer", "status", "pred", "storage", "rooms", "target", "target_eff"):
        a, b = (json.dumps({n: v for n, v in x[k].items() if n != "solve_ms"} if isinstance(x.get(k), dict) else x.get(k), default=str) for x in (row, same))
        assert a == b, k
    assert ROOM not in row["health"]["failed"] and not [e for e in health.load()["events"] if e["entity"] == ROOM]
    assert why.explain(row) and not [i for i in why.explain(row) if "steht still" in i["key"]]
    config.set_option("room_sensor_standstill", True)              # switched on now: no new wait
    assert on.step()["C"]["source"] == "room_missing" and on.flags[ROOM]["used"] is True


@pytest.mark.parametrize("mode", MODES)
def test_switched_off_while_it_stands_still(mode):
    r = _stands(mode, notify_service="notify.phone")
    config.set_option("room_sensor_standstill", False)
    row = r.step()
    assert row["C"]["source"] == ("storage" if mode == "active" else "C") and row["meas"]["room"] is not None
    assert ROOM not in row["health"]["failed"] and len(r.told()) == 1       # and nobody is told that the sensor works again


@pytest.mark.parametrize("mode", MODES)
def test_without_the_curve_as_a_stand_in_it_is_reported_only(mode):
    """``fallback_room_missing_min`` 0 = never the curve; then an old value is better than no control at all."""
    r = _stands(mode, fallback_room_missing_min=0, notify_service="notify.phone")
    row = r.rows[-1]
    assert row["standstill"][ROOM]["does"] == "value" and row["C"]["source"] == ("storage" if mode == "active" else "C")
    assert [i for i in why.explain(row) if i["key"] == "Raumfühler steht still" and "fallback_room_missing_min" in i["text"]]
    assert len(r.told()) == 1 and "rechnet mit dem alten Wert weiter" in r.told()[0]


@pytest.mark.parametrize("mode", MODES)
def test_a_long_wait_for_a_missing_sensor_does_not_count_again(mode):
    r = _stands(mode, fallback_room_missing_min=1440)
    assert r.rows[-1]["C"]["source"] == "room_missing"


@pytest.mark.parametrize("mode", MODES)
def test_hot_water_heating_off_and_cooling_go_on_as_they_are(mode):
    r = _stands(mode)
    assert r.step(climate__hp="off")["status"] == outputs.STATE_OFF
    assert r.step(climate__hp="cool")["status"] == outputs.STATE_COOLING_INACTIVE
    row = r.step(climate__hp="heat")
    assert row["C"]["source"] == "room_missing" and ROOM in row["standstill"]
    assert r.step(binary_sensor__dhw="on")["status"] == outputs.STATE_BLOCKING
    assert r.step(binary_sensor__dhw="off")["C"]["source"] == "room_missing"


@pytest.mark.parametrize("mode", MODES)
def test_hot_water_and_the_load_forecast_do_not_need_the_room(mode):
    row = _stands(mode).step(sensor__bt6=38.0, sensor__bt7=41.0)   # a cold tank; a battery may stay empty for days
    assert row["C"]["source"] == "room_missing" and row["dhw"]["status"] == "planned" and row["dhw"]["planned_start"]
    assert row["load_forecast"]["next24h"] > 5.0 and row["freqlimit"]["hz"] == config.HP_FREQ_LIMIT_MAX_HZ       # no limit chosen for the old room


@pytest.mark.parametrize("mode", MODES)
def test_restart_and_outage_do_not_make_an_old_value_new(mode):
    r = _stands(mode)
    since = r.flags[ROOM]["since"]
    r.seen[ROOM] = (r.seen[ROOM][0], r.now)                        # Home Assistant restarted: a new "last changed"
    assert r.step()["C"]["source"] == "room_missing"
    old = r.fixed[ROOM]
    r.fixed[ROOM] = "unavailable"
    assert r.step()["C"]["source"] == "room_missing"
    r.fixed[ROOM] = old
    assert r.step()["C"]["source"] == "room_missing" and r.flags[ROOM]["since"] == since
    r.ft._save()                                                   # and the add-on
    from floortwin import cycle
    r.ft = cycle.FloorTwin(r.ha)
    assert r.step()["C"]["source"] == "room_missing" and r.flags[ROOM]["since"] == since
    r.fixed[ROOM] = float(old) + 0.1
    assert r.step()["status"] == outputs.STATE_OK


# ---------------------------------------------------------------- single rooms
def _with_rooms(mode, **options):
    data = balance_job.load()
    balance_job.save_setup(data, balance.Setup(
        rooms=[balance.Room("WZ", "sensor.wz", "regulate"), balance.Room("Bad", "sensor.bad", "regulate")],
        circuits=[balance.Circuit(name="c1", room="WZ")], distributors=[balance.Distributor(name="d1")]))
    balance_job.save(data)
    r = Still(mode, **{"room_control_mode": "active", **TRIAL, **options})
    r.ha.values.update({"sensor.wz": 22.5, "sensor.bad": 21.5})
    return r


@pytest.mark.parametrize("mode", MODES)
def test_a_single_room_leaves_the_mean_and_the_control_goes_on(mode):
    r = _with_rooms(mode)
    r.step(2)
    assert set(r.rows[-1]["rooms"]["rooms"]) == {"WZ", "Bad"} and r.rows[-1]["rooms"]["weight_sum"] == 2.0
    r.stop("sensor.bad", hours=6.0)
    row = r.step()
    assert row["standstill"]["sensor.bad"]["does"] == "room" and list(row["rooms"]["rooms"]) == ["WZ"]
    assert row["rooms"]["weight_sum"] == 1.0 and row["rooms"]["weighted_mean"] == 22.5
    assert row["C"]["source"] == ("storage" if mode == "active" else "C") and row["status"] == outputs.STATE_OK
    r.stop("sensor.wz", hours=6.0)                                 # no room left: the plain target for the reference
    row = r.step()
    assert row["rooms"]["status"] == "no_weights" and row["target_eff"] == row["target"]
    r.fixed["sensor.bad"] = 21.4
    assert list(r.step()["rooms"]["rooms"]) == ["Bad"]


@pytest.mark.parametrize("mode", MODES)
def test_one_sensor_for_the_reference_and_a_room(mode):
    data = balance_job.load()
    balance_job.save_setup(data, balance.Setup(rooms=[balance.Room("WZ", ROOM, "regulate")], circuits=[balance.Circuit(name="c1", room="WZ")],
                                               distributors=[balance.Distributor(name="d1")]))
    balance_job.save(data)
    assert standstill.watched() == {ROOM: ""}
    r = _stands(mode, notify_service="notify.phone")
    assert r.rows[-1]["C"]["source"] == "room_missing" and len(r.told()) == 1


# ---------------------------------------------------------------- the messages
@pytest.mark.parametrize("mode", MODES)
def test_one_message_for_the_standstill_and_one_for_the_end(mode):
    r = _stands(mode, notify_service="notify.phone")
    assert r.told() == [f"Seit 6 h kein neuer Wert (Batterie leer?), FloorTwin heizt ohne ihn nach der Heizkurve: Raumtemperatur ({ROOM})"]
    note, attrs = r.ha.written[health.NOTIFY_ENTITY]
    assert note == 2 and ROOM in [f["entity"] for f in attrs["failed"]] and attrs["message"] == r.told()[0]
    r.step(3)
    r.fixed[ROOM] = "unavailable"                                   # still the same story
    r.step(2)
    assert len(r.told()) == 1
    r.fixed[ROOM] = 22.9
    r.step(2)
    assert len(r.told()) == 2 and "Wieder da nach 420 min" in r.told()[1]


def test_the_room_has_its_own_words():
    ev = {"kind": "failed", "state": health.STILL, "role": "Raum Bad", "entity": "sensor.bad", "at": _iso(T0), "since": _iso(T0 - 9 * H), "does": "room"}
    assert health._message([ev]) == "Seit 9 h kein neuer Wert (Batterie leer?), der Raum zählt nicht mehr mit: Raum Bad (sensor.bad)"


# ---------------------------------------------------------------- how long is too long
def _series(*points, start=T0):
    """[(hours after the start, state)] as Home Assistant's history."""
    return [{"state": str(v), "last_changed": _iso(start + h * H)} for h, v in points]


def test_the_longest_standstill_of_the_history():
    s = _series((0, 22.0), (1, 22.1), (5, 22.0), (6, 22.1), (30, 22.1))
    assert standstill.longest_h(s, T0) == pytest.approx(4.0)        # the last one is still going on
    s = _series((0, 22.0), (1, 22.1), (2, "unavailable"), (3, 22.1), (8, "unknown"), (9, 22.2), (9.5, 22.1))
    assert standstill.longest_h(s, T0) == pytest.approx(8.0)        # an outage is no new value
    s = _series((0, 22.0), (1, 22.1), (2, 22.0), (40, 23.2), (41, 23.1))
    assert standstill.longest_h(s, T0) == pytest.approx(1.0)        # an empty battery ends with a jump
    s = _series((0, 22.0), (30, 22.5), (70, 22.0), (90, 22.5))
    assert standstill.longest_h(s, T0) == pytest.approx(40.0)       # steps of 0.5 K are usual for this sensor
    for s in ([], _series((0, 22.0)), _series((0, 22.0), (9, 22.0)), _series((0, "unavailable")), [{"state": "22"}, None, {"last_changed": "x", "state": 1}]):
        assert standstill.longest_h(s, T0) is None


def test_the_limit_follows_the_sensor():
    config.set_option("room_sensor_standstill_hours", 6.0)
    assert [standstill.limit_h(h) for h in (None, {}, {"still_h": None}, {"still_h": 2.0}, {"still_h": 20.0})] == [6.0, 6.0, 6.0, 6.0, 40.0]
    config.set_option("room_sensor_standstill_hours", 48.0)
    assert standstill.limit_h({"still_h": 20.0}) == 48.0


def _hist(entity=ROOM, **per):
    health.save({**health.load(), "history": {"at": _iso(T0), "days": 7, "per": {entity: per}}})


def _look(st, hours, value=22.3, first=20.0, reported=None, **times):
    """One look at the room sensor ``hours`` after its last change."""
    ha = type("HA", (), {"get_state": staticmethod(HAClient.get_state), "last_reported": staticmethod(lambda e: reported)})()
    st.setdefault("room_still", {"at": T0 - 600, "first": {ROOM: T0 - first * H}})
    data = {"state": str(value), "attributes": {}, "last_changed": _iso(T0 - hours * H), "last_updated": _iso(T0 - hours * H),
            **{k: _iso(T0 - v * H) for k, v in times.items()}}
    return list(standstill.update(st, ha, {ROOM: data}, T0))


def test_when_a_sensor_stands_still():
    assert _look({}, 5.9) == [] and _look({}, 6.1) == [ROOM]
    assert _look({}, 9.0, first=1.0) == []                          # a new sensor: first its history
    _hist(still_h=4.0)
    assert _look({}, 7.9) == [] and _look({}, 8.1) == [ROOM]        # this one often needs four hours
    _hist(still_h=1.0)
    for alive in ({"last_updated": 1.0}, {"reported": T0 - H}):    # it still reports the same value: four times as long
        assert _look({}, 23.9, **alive) == [] and _look({}, 24.1, **alive) == [ROOM]
    assert _look({}, 7.0, reported=T0 - 6.5 * H) == [ROOM] and _look({}, 7.0, reported=T0 + H) == [ROOM]
    for no_number in ("unavailable", "warm", "nan"):
        assert _look({}, 9.0, no_number) == []
    assert _look({}, 9.0, last_changed=-1.0) == []                  # the clock was set back


@pytest.mark.parametrize("at", [T0 - 8 * H, T0 + H, None])
def test_after_a_gap_every_sensor_gets_two_hours(at):
    """A power failure of 8 hours on a computer without a clock battery: the clock jumps after the start, and every value looks 8 hours old."""
    st = {"room_still": {"at": at, "first": {ROOM: T0 - 99 * H}}}
    assert _look(st, 8.0) == [] and st["room_still"]["first"] == {ROOM: T0}
    st["room_still"]["first"][ROOM] -= 2.1 * H
    assert _look(st, 8.0) == [ROOM]                                 # it really stands still
    st["room_still"]["at"] = T0 - 30 * H
    assert _look(st, 8.0) == [ROOM]                                 # found once: no gap ends it
    st["room_still"]["flags"][ROOM]["since"] = T0 + 5 * H           # nor the clock set back
    assert _look(st, 8.0) == [ROOM]


def test_raising_the_hours_ends_a_false_alarm():
    st = {}
    assert _look(st, 7.0) == [ROOM]
    config.set_option("room_sensor_standstill_hours", 12.0)
    assert _look(st, 7.0) == [] and st["room_still"]["flags"] == {} and st["room_still"]["log"] == []


def test_another_sensor_and_a_broken_state():
    st = {}
    assert _look(st, 7.0) == [ROOM]
    config.set_option("indoor_temp_entity", "sensor.other")
    try:
        assert _look(st, 7.0) == [] and st["room_still"]["flags"] == {} and list(st["room_still"]["first"]) == ["sensor.other"]
    finally:
        config.set_option("indoor_temp_entity", ROOM)
    nan = float("nan")
    for broken in (None, 3, [], {"first": 1, "flags": 2, "log": 3}, {"first": {ROOM: "x"}, "flags": {ROOM: None}, "log": [None, {}]},
                   {"first": {ROOM: nan}, "flags": {ROOM: {"value": nan, "since": 1}}, "log": [{"entity": ROOM, "since": nan, "until": 1}]}):
        st = {"room_still": broken}
        assert _look(st, 7.0) == [] and st["room_still"]["log"] == [] and st["room_still"]["first"] == {ROOM: T0}


def test_home_assistant_is_asked_with_a_template(monkeypatch):
    asked = []

    class Answer:
        text = f"{T0}"

        @staticmethod
        def raise_for_status():
            pass
    monkeypatch.setattr("floortwin.ha.requests.post", lambda url, **kw: asked.append((url, kw["json"])) or Answer)
    client = HAClient("http://ha", "token")
    assert client.last_reported(ROOM) == T0
    assert asked == [("http://ha/api/template", {"template": '{{ states["sensor.room"].last_reported.timestamp() }}'})]
    Answer.text = ""
    assert client.last_reported(ROOM) is None                       # before 2024.4, or gone


def test_the_history_job_finds_the_longest_standstill():
    now = T0
    raw = [[dict(rec, entity_id=ROOM) for rec in _series((0, 22.0), (1, 22.1), (9, 22.0), start=now - 20 * H)],
           [dict(rec, entity_id="sensor.outdoor") for rec in _series((0, 3.0), (1, 3.1), (9, 3.0), start=now - 20 * H)]]
    ha = type("HA", (), {"get_history_bulk": lambda self, *a, **k: raw})()
    per = health.history_stats(ha, now)["per"]
    assert per[ROOM]["still_h"] == pytest.approx(8.0) and "still_h" not in per["sensor.outdoor"]


# ---------------------------------------------------------------- the learning
def _store(entity=ROOM, since=10.0, until=20.0):
    st = state.fresh()
    st["room_still"] = {"log": [{"entity": entity, "since": T0 + since * H, "until": T0 + until * H}] if until is not None else [],
                        "flags": {} if until is not None else {entity: {"value": 22.0, "since": T0 + since * H}}}
    state.save(st)
    idx = pd.date_range(pd.Timestamp(T0, unit="s", tz="UTC"), periods=180, freq="10min", name="ts")
    return pd.DataFrame({"RT": np.linspace(22.0, 22.5, 180), "AT": 1.0, "ok": True}, index=idx)


@pytest.mark.parametrize("until,rows", [(20.0, 60), (None, 119)])
def test_nothing_is_learned_from_these_hours(until, rows):
    g = _store(until=until)
    assert standstill.without(g) is g                                # switched off: as before
    config.set_option("room_sensor_standstill", True)
    out = standstill.without(g)
    gone = out["RT"].isna()
    assert int(gone.sum()) == rows and not out["ok"][gone].any() and out["ok"][~gone].all()
    assert out.index[gone][0] == g.index[61] and g["RT"].notna().all()       # the stored grid stays
    assert standstill.without(_store("sensor.other"))["RT"].notna().all()


def test_the_rooms_and_the_nights_leave_them_out(monkeypatch):
    config.set_option("room_sensor_standstill", True)
    g = _store("sensor.bad")
    grid = pd.DataFrame({"WZ": 22.0, "Bad": 21.0}, index=g.index)
    out = standstill.without_rooms(grid, {"WZ": "sensor.wz", "Bad": "sensor.bad"})
    assert int(out["Bad"].isna().sum()) == 60 and out["WZ"].notna().all() and grid["Bad"].notna().all()
    local = grid.rename(columns={"Bad": "sensor.bad"}).tz_convert("Europe/Berlin")
    assert int(standstill.without_rooms(local, {"sensor.bad": "sensor.bad"}, 0.0)["sensor.bad"].isna().sum()) == 59
    seen = {}
    monkeypatch.setattr(rooms, "setup_rooms", lambda: [balance.Room("Bad", "sensor.bad", "regulate")])
    monkeypatch.setattr(rooms, "ingest", lambda *a: (grid, {"status": "ok"}))
    monkeypatch.setattr(rooms, "save_grid", lambda d, now=None: seen.update(saved=d))
    monkeypatch.setattr(rooms, "fit_all", lambda house, d, r, now=None: seen.update(fitted=d) or {"rooms": {}})
    config.set_option("room_control_mode", "shadow")
    rooms.nightly(None, g)
    assert seen["saved"]["Bad"].notna().all() and int(seen["fitted"]["Bad"].isna().sum()) == 60


# ---------------------------------------------------------------- the pages
@pytest.mark.parametrize("mode", MODES)
def test_the_pages_say_so(mode, monkeypatch):
    r = _with_rooms(mode)
    r.step(2)
    now = [r.now - 300.0]
    monkeypatch.setattr(setup, "live_states", lambda *a: r.ha.get_all_states())
    monkeypatch.setattr(live.time, "time", lambda: now[0])
    client = TestClient(server.create_app(), raise_server_exceptions=False)
    tl = client.get("/api/timeline").json()
    assert len(tl["plan"]) >= 20 and tl["controls"] == ("storage" if mode == "active" else "C") and tl["no_plan"] is None
    r.stop(hours=8.0)
    r.stop("sensor.bad", hours=6.0)
    r.step()
    now[0] = r.now - 300.0
    tl = client.get("/api/timeline").json()                          # neither the last plan nor controller C's last forecast
    assert tl["plan"] == [] and tl["controls"] is None and "gelernte Heizkurve" in tl["no_plan"]
    assert [p for p in PAGES if client.get(f"/api/{p}").status_code != 200] == []
    keys = [(i["key"], i["text"]) for i in client.get("/api/why").json()["items"] if "steht still" in i["key"]]
    assert len(keys) == 2 and "seit 8 h" in keys[0][1] and "Heizkurve" in keys[0][1] and keys[1][1].startswith("Bad (sensor.bad)") and "zählt nicht mit" in keys[1][1]
    assert not [i for i in client.get("/api/why").json()["items"] if i["key"] in ("Raumfühler fehlt", "Speicherplan nicht ausgeführt")]
    assert client.get("/api/now").json()["room"] is None             # not the old value, although Home Assistant shows it
    sensors = {s["entity"]: s for s in client.get("/api/sensors").json()["rows"]}
    assert sensors[ROOM]["still"] and sensors[ROOM]["failed_since"] and sensors["sensor.bad"]["still"] and not sensors["sensor.wz"]["still"]
    page = {x["name"]: x for x in client.get("/api/rooms").json()["rooms"]}
    assert page["Bad"]["still"] and not page["WZ"]["still"] and client.get("/api/rooms").json()["reference_still"]
    card = next(f for f in client.get("/api/development").json()["features"] if f["option"] == "room_sensor_standstill")
    table = {x[0]: x[1:] for x in card["results"]["rows"]}
    assert table["Raumtemperatur"] == ["8,1 h ⚠", "–", "6,0 h"] and table["Bad"][0] == "6,1 h ⚠" and table["WZ"][0].endswith("min")
    assert len(card["results"]["more"][0]["rows"]) == 2 and card["values"][0]["value"] == 6.0
    english = client.get("/api/development?lang=en").json()["features"]
    assert "stands still" in json.dumps(english)


def test_the_card_without_a_room_sensor(monkeypatch):
    monkeypatch.setattr(standstill, "watched", lambda: {})
    assert development.standstill_results()["rows"] == []
