"""0.108.2: sensors that fail, sensors that are exchanged, parameters that change in mid-operation.

The class of errors: something momentary, or a missing reading, ends up in a value that lasts.  A house
runs undisturbed and with every disturbance at several moments; the unexplained heat of both must agree.
Below, one test per case found in the review."""

import copy
import json
import os
import shutil
import time
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import numpy as np
import pandas as pd
import pytest

from floortwin import config, cycle, dhw, fireplace, fit, forecast, heatbalance, household, loadforecast, missingheat
from floortwin import data as tdd
from floortwin import model as tn
from floortwin import price, pricefill, pvshift, rooms, solar
from floortwin.observer import Observer, disturbance_series, params_from_config, read_measurement

from .fake_ha import BASE, FakeHA
from .test_fit import synthetic_grid
from .test_heatbalance import FIRE, MOMENTS, STEP, _all_along, _kwh, house, reference  # noqa: F401 - fixtures

UTC = timezone.utc
T0 = datetime(2026, 3, 10, 0, 0, tzinfo=UTC).timestamp()


@pytest.fixture(autouse=True)
def folder(monkeypatch, tmp_path):
    monkeypatch.setattr(fit, "data_dir", lambda: str(tmp_path / "data"))
    forecast.FIRE_RUN.clear()
    forecast._WEATHER_CACHE.update(t=0.0, values=[], points=[], humidity=[], entity=None)
    missingheat.reset()
    yield
    forecast.FIRE_RUN.clear()
    missingheat.reset()


# ================================================================== the observer: outage x moment x length
def _gone(m, what):
    return {"pv": lambda: replace(m, pv_kw=0.0, missing=["pv"]),
            "heat": lambda: replace(m, power_kw=None, outlet=None, inlet=None, missing=["heat"]),
            "room": lambda: replace(m, room=None)}[what]()


def _with_outage(house, what, a, b, state=None, first=0):  # noqa: F811
    """The house's cycles ``first`` ... with ``what`` missing in [a, b); the state after every cycle."""
    o, out = Observer(copy.deepcopy(state)), {}
    for k in range(first, len(house)):
        t, m, _ = house[k]
        lost = a <= k < b
        kw = house[k - 1][2] if k and not (what == "heat" and a < k <= b) else None
        o.observe(t, _gone(m, what) if lost else m, FIRE, kw)
        out[k] = copy.deepcopy(o.state)
    return out


@pytest.mark.parametrize("hours", [1, 6])
@pytest.mark.parametrize("what, limit", [("pv", 0.6), ("heat", 0.9), ("room", 0.9)])
def test_an_outage_leaves_the_unexplained_heat_alone(house, reference, what, limit, hours):  # noqa: F811
    for name, i in MOMENTS.items():
        a = min(i, len(house) - 6 * hours - 8)
        if what == "pv" and house[a][1].pv_kw == 0.0:
            continue                                            # dark: nothing is missing
        b = a + 6 * hours
        got = _with_outage(house, what, a, b, reference[a - 1], a)
        for k in (b - 1, b, b + 6):
            assert abs(_kwh(got[k]) - _kwh(reference[k])) < limit, (name, hours, k - b)


def test_without_the_marking_the_same_outages_go_wrong(house, reference, monkeypatch):  # noqa: F811
    """The check above can fail: 6 h of sun or heat nobody measured are kWh of unexplained heat."""
    i = MOMENTS["sun"] + 12                                                  # 08:00 to 16:00
    real = _gone
    monkeypatch.setitem(globals(), "_gone", lambda m, what: replace(real(m, what), missing=None))
    pv = _with_outage(house, "pv", i - 36, i + 12, reference[i - 37], i - 36)[i + 12]
    assert abs(_kwh(pv) - _kwh(reference[i + 12])) > 1.5
    j = MOMENTS["heating"] - 30                                              # 21:00 to 05:00
    heat = _with_outage(house, "heat", j, j + 48, reference[j - 1], j)[j + 48]
    assert abs(_kwh(heat) - _kwh(reference[j + 48])) > 0.7


def test_the_replay_treats_an_outage_the_same_way(house, reference):  # noqa: F811
    """A new set after an outage: the log says what was missing."""
    a, end = MOMENTS["sun"] - 12, MOMENTS["fire"]
    old = replace(FIRE, u=FIRE.u * 0.95)
    o, rows = Observer(), []
    for k, (t, m, _) in enumerate(house[:end + 1]):
        m = _gone(m, "pv") if a <= k < a + 24 else m
        info = o.observe(t, m, old, house[k - 1][2] if k else None)
        rows.append({"_t": t, "meas": json.loads(json.dumps(m.as_log(), default=float)), "observer": info,
                     "state": {"room": o.x[0], "screed": o.x[1], "dist_kw": o.x[2], "dist_slow_kw": o.slow_dist,
                               "sd_dist": o.dist_sd()}})
    assert rows[a]["meas"]["missing"] == ["pv"] and rows[a + 1]["observer"]["input_missing"] == ["pv"]
    assert o.replay(rows[-432:], old, FIRE, "test") > 70
    assert abs(_kwh(o.state) - _kwh(reference[end])) < 1.0


# ------------------------------------------------------------------ 3: another room or return sensor
def _exchange(house, off, i, then=None):  # noqa: F811
    """The house with another room sensor (``off(k)`` K more) from cycle ``i`` on: with and without new_sensor,
    and the observer that had this sensor all along; the unexplained heat of 24 h after 6 and 12 h."""
    moved = [(t, replace(m, room=round(m.room + off(k), 2)), kw) for k, (t, m, kw) in enumerate(house)]
    lasting = [(t, replace(m, room=round(m.room + off(10 ** 6), 2)), kw) for t, m, kw in house]
    right, start = _all_along(lasting, FIRE)[0], _all_along(house[:i], FIRE)[0][-1]
    out = []
    for new in (True, False):
        o = Observer(copy.deepcopy(start))
        assert not new or o.new_sensor(moved[i][1], FIRE, "room")
        for k in range(i, i + 72):
            o.observe(moved[k][0], moved[k][1], FIRE, moved[k - 1][2])
            if k - i in (35, 71):
                out.append(abs(_kwh(o.state) - _kwh(right[k])))
    return out


@pytest.mark.parametrize("off", [0.5, -0.5])
def test_another_room_sensor_is_learned_within_hours(house, off):  # noqa: F811
    for i in (MOMENTS["after"] - 100, MOMENTS["airing"], MOMENTS["airing"] + 100):
        h6, h12, before6, before12 = _exchange(house, lambda k: off, i)
        assert h6 < 5.5 and h12 < 3.5 and h12 < 0.5 * before12 and h6 < before6, i


def test_a_sensor_that_only_got_another_name_changes_nothing(house):  # noqa: F811
    for i in (MOMENTS["heating"] - 30, MOMENTS["airing"], MOMENTS["airing"] - 1):
        h6, h12, *_ = _exchange(house, lambda k: 0.0, i)
        assert h6 < 1.5 and h12 < 2.5, i                         # an early try had learned an airing: 17 kWh


def test_a_sensor_that_is_warm_for_an_hour_leaves_nothing_behind(house):  # noqa: F811
    i = MOMENTS["heating"] - 60
    h6, h12, *_ = _exchange(house, lambda k: 0.2 + 0.8 * np.exp(-max(0, k - i) / 9.0), i)
    assert h6 < 6.0 and h12 < 5.0                                # an early try: 30 kWh


def test_a_new_sensor_needs_a_value(house):  # noqa: F811
    o = Observer(copy.deepcopy(_all_along(house[:50], FIRE)[0][-1]))
    m, was = house[50][1], copy.deepcopy(o.state)
    assert not o.new_sensor(replace(m, room=None), FIRE, "room") and o.state == was
    assert not o.new_sensor(replace(m, inlet=None), FIRE, "return") and o.state == was
    assert not Observer().new_sensor(m, FIRE, "room")
    warm = replace(m, inlet=m.inlet + 1.0, outlet=m.inlet + 5.0, dhw=False)
    assert o.new_sensor(warm, FIRE, "return") and o.x[1] == pytest.approx(m.inlet + 1.0 + FIRE.s0)
    assert o.x[0] == was["x"][0]
    # the model's floor gives off as much heat into the room as before
    assert o.x[2] - was["x"][2] == pytest.approx(-(o.x[1] - was["x"][1]) / FIRE.r)


# ================================================================== the whole cycle in a closed loop
class Plant:
    """The house behind FloorTwin's setpoint: sun by day, a fire in the evening, hot water at night."""

    def __init__(self, ha):
        self.ha = ha
        p = params_from_config()
        self.p = replace(p, u=p.u * 1.08, q0=p.q0 - 0.1)
        self.tr, self.ts, self.k = 22.3, tn.steady_state(p, 22.3, 2.0, p.q0)["slab"], 0
        self.gone, self.off = set(), {}
        ha.values.update(BASE)
        self.write(2.0)

    @property
    def now(self):
        return T0 + self.k * STEP

    def write(self, power):
        h = (self.k % 144) / 6.0
        self.pv = 4.0 * float(np.sin((h - 8) / 8 * np.pi)) if 8 <= h < 16 else 0.0
        self.fire, self.dhw = 17 <= h < 21, 3 <= h < 4
        self.ta = 3.0 + 3.0 * float(np.sin((h - 9) / 12 * np.pi))
        self.power = 0.0 if self.dhw else power
        ret = self.ts - self.p.s0
        vals = {"sensor.room": round(self.tr, 2), "sensor.return": round(ret, 2), "sensor.outdoor": round(self.ta, 1),
                "sensor.supply": round(ret + self.power / self.p.m_cp, 2), "sensor.pv": round(self.pv * 1000.0),
                "sensor.pth": 3000.0 if self.dhw else round(self.power * 1000.0),
                "binary_sensor.fire": "on" if self.fire else "off", "binary_sensor.dhw": "on" if self.dhw else "off"}
        for e, v in vals.items():
            self.ha.values[e] = "unavailable" if e in self.gone else round(v + self.off.get(e, 0.0), 2) \
                if e in self.off else v

    def advance(self):
        v = self.ha.written.get("sensor.ml_vorlauftemperatur")
        power = min(6.0, max(0.0, float(tn.planned_power(self.p, float(v[0]) if v else 28.0, self.ts))))
        gain = float(tn.gains_kw(self.p, self.pv, 0.0, float(self.fire), afternoon_share=tn.afternoon(self.now)))
        self.tr, self.ts = tn.step(self.p, self.tr, self.ts, self.ta, gain, 0.0 if self.dhw else self.power, 1 / 6)
        self.k += 1
        self.write(power)


def _options(folder):
    config.set_option("data_dir", str(folder))
    config.set_option("two_node_params_source", "config")
    config.set_option("two_node_disturbance_keep", True)
    config.set_option("two_node_gfp", 1.5)


MOMENT = {"heating": 36, "sun": 60, "fire": 109}                 # cycle of the day (06:00, 10:00, 18:10)
_WARM = {}


@pytest.fixture
def loop(tmp_path, tmp_path_factory):
    """``run(moment, cycles, change)``: FloorTwin and the house from the same warm state (kept on disk, so
    every run is a restart too).  ``change(plant, k)`` is called before each cycle."""
    def start(k, folder):
        _options(folder)
        forecast.FIRE_RUN.clear()
        plant = Plant(FakeHA())
        if k:
            saved, fields_, values, written = _WARM[k]
            shutil.copytree(saved, folder)
            plant.__dict__.update(fields_)
            plant.ha.values.update(values)
            plant.ha.written.update(copy.deepcopy(written))
        return cycle.FloorTwin(plant.ha), plant

    if not _WARM:
        ft, plant = start(0, tmp_path / "warm")
        keep = tmp_path_factory.mktemp("warm")
        ft.observer.state["dist_slow"] = -0.28          # what this house shows after days
        for k in range(max(MOMENT.values()) + 1):
            if k in MOMENT.values():
                shutil.copytree(tmp_path / "warm", keep / str(k))
                _WARM[k] = (keep / str(k), {a: copy.copy(v) for a, v in plant.__dict__.items() if a != "ha"},
                            dict(plant.ha.values), copy.deepcopy(plant.ha.written))
            ft.run_cycle(plant.now)
            plant.advance()
    count = iter(range(1000))

    def run(moment, cycles, change=None):
        ft, plant = start(MOMENT[moment], tmp_path / f"run{next(count)}")
        rows = []
        for k in range(cycles):
            if change:
                change(plant, k)
                plant.write(plant.power)
            rows.append(ft.run_cycle(plant.now))
            plant.advance()
        return ft, rows
    return run


_TWIN = {}


def _twin(loop, moment, cycles):
    if (moment, cycles) not in _TWIN:
        ft, rows = loop(moment, cycles)
        _TWIN[moment, cycles] = (_kwh(ft.observer.state), rows)
    return _TWIN[moment, cycles]


HP = {"sensor.pth", "sensor.supply", "sensor.return"}
EVERYTHING = HP | {"sensor.pv", "sensor.room", "sensor.outdoor", "binary_sensor.fire", "binary_sensor.dhw", "climate.hp"}


@pytest.mark.parametrize("moment", list(MOMENT))
@pytest.mark.parametrize("gone, cycles", [({"sensor.pv"}, 18), (HP, 18), ({"sensor.room"}, 18), ({"sensor.outdoor"}, 18),
                                          ({"binary_sensor.fire"}, 3), (EVERYTHING, 2)],
                         ids=["pv", "heat pump", "room", "outdoor", "fire status", "restart of Home Assistant"])
def test_closed_loop_outages(loop, moment, gone, cycles):
    """FloorTwin controls the house, the sensors fail and come back: the unexplained heat stays."""
    kwh, _ = _twin(loop, moment, 24)

    def change(plant, k):
        plant.gone = set(gone) if k < cycles else set()
    ft, rows = loop(moment, 24, change)
    assert abs(_kwh(ft.observer.state) - kwh) < 1.0, (_kwh(ft.observer.state), kwh)
    assert rows[-1]["status"] == 0 and "status_held" not in rows[-1]
    missing = [r["meas"].get("missing") for r in rows]
    assert missing[cycles:] == [None] * (24 - cycles)


@pytest.mark.parametrize("moment", list(MOMENT))
@pytest.mark.parametrize("option, factor", [("two_node_u", 0.93), ("two_node_kv", 3.0), ("two_node_uw", 2.0),
                                            ("two_node_gfp", 0.6)])
def test_closed_loop_new_parameters_and_back(loop, moment, option, factor):
    """A parameter changes in mid-operation and is put back: nothing of it stays."""
    kwh, _ = _twin(loop, moment, 12)
    seen = []

    def change(plant, k):
        value = float(config.DEFAULTS[option]) if option != "two_node_gfp" else 1.5
        if k in (0, 1):
            seen.append(value)
            config.set_option(option, (value or 0.02) * factor if k == 0 else value)
    ft, rows = loop(moment, 12, change)
    assert "observer_transfer" in rows[0] and "observer_transfer" in rows[1] and "observer_rebased" not in rows[0]
    assert abs(_kwh(ft.observer.state) - kwh) < 1.0, (_kwh(ft.observer.state), kwh)


# ------------------------------------------------------------------ 3: exchange in the cycle
@pytest.mark.parametrize("which, entity", [("room", "indoor_temp_entity"), ("return", "inlet_temp_entity")])
def test_the_cycle_notices_another_sensor(loop, which, entity):
    old = config.OPTIONS[entity]

    def change(plant, k):
        plant.off["sensor.new"] = 0.0
        if k >= 3:
            config.set_option(entity, "sensor.new")
        plant.ha.values["sensor.new"] = "unavailable" if k == 3 else round(float(plant.ha.values[old]) + 0.5, 2)
    ft, rows = loop("heating", 8, change)
    config.set_option(entity, old)
    assert ["new_sensor" in r for r in rows] == [False] * 4 + [True] + [False] * 3     # once, when it has a value
    assert rows[4]["new_sensor"] == [which] and not rows[4]["observer"]["airing"]
    key = {"room": "room", "return": "screed"}[which]
    assert rows[4]["state"][key] - rows[2]["state"][key] == pytest.approx(0.5, abs=0.15)
    p = params_from_config()
    heat = 0.5 * (1.0 / p.r + p.u) if which == "room" else -0.5 / p.r
    assert rows[4]["state"]["dist_kw"] - rows[2]["state"]["dist_kw"] == pytest.approx(heat, abs=0.15)
    assert abs(rows[4]["state"]["dist_slow_kw"] - rows[2]["state"]["dist_slow_kw"]) < 0.05
    assert ft.state["sensor_since"] == pytest.approx(T0 + (MOMENT["heating"] + 4) * STEP)
    # a new set uses only the hours of this sensor: too few here, so no replay over the old one's
    config.set_option("two_node_u", float(config.TWO_NODE_U) * 1.05)
    assert ft._replay_observer(ft._params_used(), params_from_config(), "test") is None


def test_the_update_itself_changes_nothing(loop):
    """A state of 0.108.1 has none of the new notes: they are written, nothing is started again."""
    ft, _ = loop("fire", 1)
    for key in ("sensor_entities", "fire_t0", "params_log", "status_last"):
        ft.state.pop(key, None)
    row = ft.run_cycle(T0 + (MOMENT["fire"] + 1) * STEP)
    assert not {"new_sensor", "observer_transfer", "observer_rebased", "status_held"} & set(row)
    assert ft.state["sensor_entities"] == {"room": "sensor.room", "return": "sensor.return"} and ft.state["params_log"]


# ------------------------------------------------------------------ 1: the outdoor sensor
class Weather(FakeHA):
    """A morning: 1.2 K warmer every hour."""

    def get_hourly_forecast_points(self, entity, n):
        return [(T0 + 3600.0 * h, _air(T0 + 3600.0 * h)) for h in range(48)]


def _air(t):
    return -4.0 + 1.2 * (t - T0) / 3600.0


@pytest.mark.parametrize("sensor", [0.0, -1.5])
def test_a_missing_outdoor_sensor_is_the_forecast_for_now(sensor, tmp_path):
    config.set_option("openweathermap_temp_entity", "weather.home")
    ft = cycle.FloorTwin(Weather(BASE))
    for k in range(48):
        t = T0 + k * STEP
        missing = k >= 18
        ft.ha.values["sensor.outdoor"] = "unavailable" if missing else round(_air(t) + sensor, 1)
        row = ft.run_cycle(t)
        assert bool(row.get("outdoor_from_forecast")) == missing
        # a colder place of the sensor is known from the hours before; its share of the moment fades
        assert abs(row["meas"]["outdoor"] - _air(t) - sensor) < (0.11 if sensor == 0.0 else 1.6)
        assert missing <= ("outdoor_bias" not in row)
    assert forecast.bias_state()["t"] == T0 + 17 * STEP                  # nothing learned from the forecast itself
    ft.ha.values["sensor.outdoor"] = round(_air(T0 + 48 * STEP) + sensor, 1)
    assert "outdoor_bias" in ft.run_cycle(T0 + 48 * STEP)


# ------------------------------------------------------------------ 2: a lower t0 while the stove is warm
def _sum_kwh(run, now, temp, st):
    return float(fireplace.forecast_share(run, now, temp, 144, st).sum()) / 6.0 * 2.7


@pytest.mark.parametrize("ramp", [False, True])
def test_a_lower_t0_with_a_warm_stove_is_no_new_fire(ramp):
    config.set_option("fire_forecast_ramp", ramp)
    old, new = {"t0": 48.0}, {"t0": 40.0}
    run, t = {}, 1.8e9
    temps = [30.0] * 6 + [60.0, 70.0, 68.0, 62.0, 56.0, 52.0, 47.5] + [47.0 - 0.2 * i for i in range(16)]
    for temp in temps:
        fireplace.track(run, t, temp, old)
        t += 600.0
    start = run["start"]
    info = fireplace.track(run, t, 43.5, new)                      # the night: t0 is learned again
    assert info["burning"] and run["start"] == start
    assert _sum_kwh(run, t, 43.5, new) < 0.6                       # before: a whole fire, 7 kWh and more
    for i in range(12):                                             # it cools down, nothing starts
        t += 600.0
        fireplace.track(run, t, 43.0 - 0.3 * i, new)
        assert run["start"] == start
    # lit again: a real fire
    t += 600.0
    fireplace.track(run, t, 55.0, new)
    assert run["start"] == t and "low" not in run
    assert _sum_kwh(run, t, 55.0, new) > 2.0


def test_the_tail_of_a_warm_stove_lit_again_is_a_fire():
    """Never below the new t0 again before the next fire: the rise makes it one."""
    run, new = {"start": 1.8e9 - 4 * 3600, "last_on": 1.8e9 - 2 * 3600, "peak": 1.0, "temp": 46.0, "seen": 1.8e9 - 600},\
        {"t0": 40.0}
    fireplace.track(run, 1.8e9, 45.5, new)
    assert run["start"] == 1.8e9 - 4 * 3600 and run["low"] > 0
    fireplace.track(run, 1.8e9 + 600, 47.0, new)
    assert run["start"] == 1.8e9 - 4 * 3600
    fireplace.track(run, 1.8e9 + 1200, 60.0, new)
    assert run["start"] == 1.8e9 + 1200


# ------------------------------------------------------------------ 6: the hot-water status
def test_an_outage_in_mid_charge_is_one_charge(monkeypatch):
    config.set_option("dhw_plan_enabled", True)
    seen = []
    real = dhw.track
    monkeypatch.setattr(dhw, "track", lambda *a, **k: seen.append(real(*a, **k)) or seen[-1])
    ft, clock = cycle.FloorTwin(FakeHA(BASE)), {"t": T0}
    monkeypatch.setattr(cycle, "time", SimpleNamespace(**dict(vars(time), time=lambda: clock["t"])))
    for k in range(12):
        clock["t"] = T0 + k * STEP + 60.0
        ft.ha.values["binary_sensor.dhw"] = "off" if k < 2 or k > 8 else "unavailable" if k in (4, 5) else "on"
        row = ft.run_cycle(T0 + k * STEP)
        assert row["meas"]["dhw"] == (2 <= k <= 8)
        assert row.get("status_held") == (["binary_sensor.dhw"] if k in (4, 5) else None)
        assert ft.blocking_changed() is False                                       # and the 15-s poll sees the same
    assert [s for s in seen if s] == ["start", "end"]


def test_a_status_is_held_for_half_an_hour_only():
    ft = cycle.FloorTwin(FakeHA(BASE))
    ft.ha.values["binary_sensor.fire"] = "on"
    ft.run_cycle(T0)
    ft.ha.values["binary_sensor.fire"] = "unavailable"
    fire = [ft.run_cycle(T0 + k * STEP)["meas"]["fireplace"] for k in range(1, 6)]
    assert fire == [1.0, 1.0, 1.0, 0.0, 0.0]


def test_an_unknown_end_of_a_charge_teaches_nothing():
    st = {}
    dhw.track(st, T0, True, 40.0, 5.0)
    assert dhw.track(st, T0 + 3600, False, 47.0, 5.0, known=False) == "end"
    known = {}
    dhw.track(known, T0, True, 40.0, 5.0)
    assert dhw.track(known, T0 + 3600, False, 47.0, 5.0) == "end"
    assert not st.get("charges") and len(known["charges"]) == 1                     # counted, not learned
    day = datetime.fromtimestamp(T0, tz=UTC).date().isoformat()
    assert dhw.day_state(st, day)["charges"] == dhw.day_state(known, day)["charges"] == 1


def test_the_interval_energy_knows_the_status_before_the_outage():
    t = pd.Timestamp(T0, unit="s", tz="UTC")
    m10 = pd.Timedelta("10min")
    ev = {"power_w": [(t - m10, 6000.0)], "dhw": [(t - m10, 1.0), (t + m10, None), (t + 3 * m10, 1.0)], "el_w": []}
    got = loadforecast.energies_from_events(ev, T0, T0 + 2400)
    assert got["heat_kwh"] == 0.0                                                # before: 2 kWh into the floor
    ev["dhw"] = [(t - m10, None)]
    assert loadforecast.energies_from_events(ev, T0, T0 + 600, True)["heat_kwh"] == 0.0
    assert loadforecast.energies_from_events(ev, T0, T0 + 600)["heat_kwh"] == pytest.approx(1.0)


# ------------------------------------------------------------------ 7, 13, 14: parameters
def test_t0_of_the_fire_is_a_parameter_too(loop, monkeypatch):
    monkeypatch.setattr(fireplace, "configured", lambda: True)
    t0 = {"v": 48.0}
    monkeypatch.setattr(fireplace, "t0_of", lambda *a: t0["v"])
    ft, rows = loop("fire", 3, lambda plant, k: t0.update(v=44.0 if k else 48.0))
    assert ["observer_transfer" in r for r in rows] == [False, True, False]


def test_without_keeping_only_the_old_signature_counts():
    config.set_option("two_node_params_source", "config")
    config.set_option("two_node_disturbance_keep", False)
    ft = cycle.FloorTwin(FakeHA(BASE))
    for k in range(3):
        ft.run_cycle(T0 + k * STEP)
    ft.observer.state["x"][2] = 0.6
    config.set_option("two_node_kv", 0.3)
    row = ft.run_cycle(T0 + 3 * STEP)
    assert not {"observer_transfer", "observer_rebased"} & set(row) and row["state"]["dist_kw"] > 0.4


def test_the_sun_course_is_recognised_with_another_flow(monkeypatch):
    config.set_option("two_node_params_source", "config")
    config.set_option("two_node_disturbance_keep", False)
    ha = FakeHA(dict(BASE, **{"sensor.flow": 14.0}))
    config.set_option("flow_rate_entity", "sensor.flow")
    ft = cycle.FloorTwin(ha)
    ft.run_cycle(T0)
    ft.run_cycle(T0 + STEP)
    ft.observer.state["x"][2] = 0.6
    real = cycle.active_params

    def course(flow):
        p, source = real(flow)
        return replace(p, sun_ref=0.7), source
    monkeypatch.setattr(cycle, "active_params", course)
    ha.values["sensor.flow"] = 15.5
    row = ft.run_cycle(T0 + 2 * STEP)
    assert "observer_transfer" in row and "observer_rebased" not in row and row["state"]["dist_kw"] > 0.4


def test_the_lasting_part_is_followed_while_switched_off(house):  # noqa: F811
    states = _all_along(house[:300], FIRE)[0]
    config.set_option("two_node_disturbance_slow_hours", 0.0)
    off = _all_along(house[:300], FIRE)[0]
    assert off[-1]["dist_slow"] == pytest.approx(states[-1]["dist_slow"])         # not a value of days ago
    assert np.allclose(disturbance_series(0.5, 0.4, 144)[-1], 0.0, atol=1e-3)      # and not used


def test_the_state_of_the_observer_survives_a_restart(house):  # noqa: F811
    """12: without the time of the fire the room's fall after it was airing."""
    k = MOMENTS["fire"]
    state = json.loads(json.dumps(_all_along(house[:k], FIRE)[0][-1]))
    assert state["fire_t"] and Observer(state).state["fire_t"] == state["fire_t"]
    assert set(Observer(state).state) == set(state)


# ------------------------------------------------------------------ 8: what the nightly fit reads
def _events(day="2026-03-10", **over):
    t = pd.Timestamp(day, tz="UTC")
    ev = {"room": [(t, 22.0)], "outdoor": [(t, 3.0)], "outlet": [(t, 30.0)], "inlet": [(t, 26.0)],
          "power_w": [(t, 3000.0)], "dhw": [(t, 0.0)],
          "pv_w": [(t + pd.Timedelta(minutes=10 * k), max(0.0, 4000.0 * np.sin((k / 6 - 7) / 10 * np.pi)))
                   for k in range(144)]}
    for key, changes in over.items():
        ev[key] = sorted([e for e in ev[key] if not any(a <= e[0] - t < b for a, b, _ in changes)]
                         + [(t + a, v) for a, _, v in changes], key=lambda e: e[0])
    return ev, t


def test_hours_without_the_pv_sensor_are_not_learned():
    h = pd.Timedelta(hours=1)
    ev, t = _events(pv_w=[(10 * h, 13 * h, None), (20 * h, 24 * h, None)])
    g = tdd.grid_from_events(ev, t, t + 24 * h)
    lost = (g.index > t + 10 * h) & (g.index <= t + 13 * h)
    assert g.PV[lost].isna().all() and not g.ok[lost].any()
    assert g.ok[~lost].all() and (g.PV[g.index > t + 20 * h] == 0.0).all()         # asleep at night: 0 as before


def test_the_day_windows_of_the_heat_balance_leave_them_out_too():
    g = synthetic_grid(FIRE, days=6).assign(dip=False)
    whole = heatbalance.DayWindows(g, g.index[0], g.index[-1], 6)
    lost = g.copy()
    lost.iloc[350:380, lost.columns.get_loc("PV")] = np.nan          # five hours
    some = heatbalance.DayWindows(lost, g.index[0], g.index[-1], 6)
    assert 0 < len(some) < len(whole) and np.isfinite(some.pv).all()


def test_an_unknown_hot_water_status_is_no_floor_heating():
    m = pd.Timedelta(minutes=1)
    ev, t = _events(dhw=[(300 * m, 360 * m, 1.0)])
    ev["dhw"] = [(t, 0.0), (t + 300 * m, 1.0), (t + 320 * m, None), (t + 340 * m, 1.0), (t + 360 * m, 0.0),
                 (t + 600 * m, None), (t + 720 * m, 0.0)]
    g = tdd.grid_from_events(ev, t, t + 1440 * m)
    charge = (g.index > t + 300 * m) & (g.index <= t + 360 * m)
    assert (g.P[charge] == 0.0).all() and g.ok[charge].all()                       # 20 min: the charge goes on
    long = (g.index > t + 630 * m) & (g.index <= t + 720 * m)
    assert g.P[long].isna().all() and not g.ok[long].any()                         # hours: nobody knows
    assert g.ok[~long].all() and (g.P[~long & ~charge] == 3.0).all()
    ev["dhw"] = ev["dhw"][1:]                                                       # a sensor younger than the history
    assert tdd.grid_from_events(ev, t, t + 1440 * m).ok[: 24].all()


def test_the_pv_forecast_is_not_corrected_by_an_outage(tmp_path):
    log = tmp_path / "log.jsonl"
    with open(log, "w") as fh:
        for k in range(12):
            meas = {"pv_kw": 0.0, "missing": ["pv"]} if 4 <= k < 8 else {"pv_kw": 2.0}
            fh.write(json.dumps({"ts": datetime.fromtimestamp(T0 + k * 600, tz=UTC).isoformat(), "meas": meas}) + "\n")
    _, times, values = pvshift._rows(str(log), T0 - 1)
    assert len(times) == 8 and (values == 2000.0).all()


def test_a_missing_pv_sensor_is_read_only_by_daylight():
    ha = FakeHA(dict(BASE, **{"sensor.pv": "unavailable"}))
    noon, night = T0 + 12 * 3600, T0 + 2 * 3600
    assert solar.position(noon)[0] > 0.1 > solar.position(night)[0]
    assert read_measurement(ha, ha.get_all_states(), noon).missing == ["pv"]
    assert read_measurement(ha, ha.get_all_states(), night).missing is None
    config.set_option("pv_power_entity", "")
    assert read_measurement(ha, ha.get_all_states(), noon).missing is None
    m = replace(read_measurement(ha, ha.get_all_states(), noon), missing=["pv"])
    config.set_option("pv_forecast_entity", "")
    assert forecast.sun_steps(m, {}, 12, 2).max() == 0.0


# ------------------------------------------------------------------ 9: the options file
def test_a_broken_options_file_does_not_stop_a_running_control(tmp_path):
    path = tmp_path / "options.json"
    path.write_text(json.dumps({"mode": "active", "indoor_temp_entity": "sensor.room"}))
    config.load(str(path))
    os.utime(path, (1000, 1000))
    assert config.reload_if_changed(str(path))
    path.write_text('{"mode": "act')                                                # caught half-written
    os.utime(path, (2000, 2000))
    assert not config.reload_if_changed(str(path))
    assert config.INDOOR_TEMP_ENTITY == "sensor.room" and config.MODE == "active"   # before: '' and shadow
    path.write_text(json.dumps({"mode": "active", "indoor_temp_entity": "sensor.other"}))
    os.utime(path, (2000, 2000))                                                    # the same second
    assert config.reload_if_changed(str(path)) and config.INDOOR_TEMP_ENTITY == "sensor.other"
    path.write_text(json.dumps({"mode": "shadow", "indoor_temp_entity": "sensor.room"}))
    os.utime(path, (500, 500))                                                      # an older file put back
    assert config.reload_if_changed(str(path)) and config.MODE == "shadow"
    assert not config.reload_if_changed(str(path))
    config.load(str(tmp_path / "missing.json"))                                     # first start: the defaults
    assert config.INDOOR_TEMP_ENTITY == config.DEFAULTS["indoor_temp_entity"]


# ------------------------------------------------------------------ 10, 11, 15: another source starts again
def test_another_sensor_of_a_room_drops_only_its_history():
    def room(name, entity):
        return SimpleNamespace(name=name, entity=entity)
    grid = pd.DataFrame({"WZ": [21.0, 21.1], "Bad": [23.0, 23.1]})
    assert list(rooms.forget_changed(grid, [room("WZ", "a"), room("Bad", "b")])) == ["WZ", "Bad"]    # only noted
    assert list(rooms.forget_changed(grid, [room("WZ", "a"), room("Bad", "b")])) == ["WZ", "Bad"]
    assert list(rooms.forget_changed(grid, [room("WZ", "a"), room("Bad", "c")])) == ["WZ"]
    assert list(rooms.forget_changed(grid, [room("WZ", "a"), room("Bad", "c")])) == ["WZ", "Bad"]    # its own now


def test_another_fireplace_sensor_is_read_afresh(monkeypatch):
    config.set_option("fireplace_temp_entity", "sensor.stove")
    monkeypatch.setattr(fit, "history_days", lambda now=None, area="house": 14)

    class HA(FakeHA):
        level = 60.0

        def get_history_bulk(self, ents, start, end=None, timeout=120):
            at = pd.date_range(pd.Timestamp(start).ceil("h"), pd.Timestamp(end), freq="1h")
            return [[{"entity_id": ents[0], "state": str(self.level), "last_changed": t.isoformat()} for t in at]]
    ha, now = HA(), datetime(2026, 3, 10, 12, 0, tzinfo=UTC)
    fireplace.fetch(ha, now)
    st = fireplace.load()
    assert st["entity"] == "sensor.stove" and fireplace.load_temps().max() == 60.0
    fireplace.save(dict(st, fires=[{"start": "x"}], t0=44.0))
    ha.level = 30.0
    fireplace.fetch(ha, now + timedelta(hours=1))
    assert fireplace.load()["fires"] and fireplace.load_temps().max() == 60.0     # the same sensor
    config.set_option("fireplace_temp_entity", "sensor.stove2")
    fireplace.fetch(ha, now + timedelta(hours=2))
    assert fireplace.load()["fires"] == [] and fireplace.load_temps().max() == 30.0


def test_the_household_does_not_learn_the_heat_pump():
    config.set_option("household_power_entity", "sensor.house")
    config.set_option("power_consumption_entity", "sensor.hp")
    ft = cycle.FloorTwin(FakeHA(dict(BASE, **{"sensor.house": 1400.0, "sensor.hp": 1000.0})))
    ft.run_cycle(T0)
    ft.ha.values["sensor.hp"] = "unavailable"
    for k in range(1, 7):
        assert ft.run_cycle(T0 + k * STEP)["meas"]["house_kw"] is None
    prof = ft.state[household.STATE_KEY]
    h = household._local_hour(datetime.fromtimestamp(T0, tz=UTC))
    assert prof["kw"][h] == pytest.approx(0.4) and sum(prof["n"]) == 1              # before: up to 0.54 kW
    config.set_option("household_power_entity", "sensor.house2")
    ft.ha.values.update({"sensor.house2": 900.0, "sensor.hp": 100.0})
    ft.run_cycle(T0 + 7 * STEP)
    assert sum(ft.state[household.STATE_KEY]["n"]) == 1
    config.set_option("power_consumption_entity", "")
    assert household.without_heat_pump(900.0, None) == pytest.approx(0.9)            # no such sensor at all


def test_another_price_source_starts_again():
    opt = price.PriceOptimizer()
    now = datetime.now(UTC).replace(minute=0, second=0, microsecond=0)
    opt.refresh_prices_if_needed(FakeHA())
    opt._price_entries = [(now + timedelta(hours=h), 0.3) for h in range(24)]
    opt.refresh_prices_if_needed(FakeHA())
    assert opt._price_entries
    config.set_option("price_entity", "sensor.price")
    opt.refresh_prices_if_needed(FakeHA())
    assert not opt._price_entries

    config.set_option("price_forecast_entity", "sensor.fc")
    store = {"price_fit_pairs": {(now - timedelta(hours=h)).isoformat(timespec="minutes"): [0.1, 0.3] for h in range(30)}}

    def plan():
        q = [{"start": (now + timedelta(hours=h)).isoformat(), "end": (now + timedelta(hours=h + 1)).isoformat(),
              "value": 0.1} for h in range(30)]
        pricefill.plan_prices(now, 24, {config.PRICE_FORECAST_ENTITY: {"state": "0.1", "attributes": {"raw_forecast": q}}},
                              store)
        return len(store["price_fit_pairs"])
    assert plan() == 30 and store["price_fit_source"] == ["sensor.price", "sensor.fc"]        # only noted
    config.set_option("price_forecast_entity", "sensor.fc2")
    assert plan() == 0


def test_another_outdoor_sensor_or_weather_service_starts_again():
    config.set_option("openweathermap_temp_entity", "weather.home")
    ha = Weather(BASE)
    now = datetime.fromtimestamp(T0 + 6 * 3600, tz=UTC)
    forecast.outdoor_hourly(ha, 3, 2.0, now)
    forecast.update_bias(_air(now.timestamp()) - 2.0, now)
    assert forecast.bias_state()["now_k"] == pytest.approx(-2.0)
    config.set_option("outdoor_temp_entity", "sensor.outdoor2")
    assert forecast.bias_k(0.0) == 0.0
    config.set_option("openweathermap_temp_entity", "weather.other")

    class Other(FakeHA):
        def get_hourly_forecast_points(self, entity, n):
            return [(T0 + 3600.0 * h, 20.0) for h in range(48)]
    assert forecast.outdoor_hourly(Other(), 2, None, now)[1] == pytest.approx(20.0)  # not the old service's for 30 min


def test_the_replay_leaves_out_another_source_of_the_sun(house):  # noqa: F811
    states, rows = _all_along(house[:400], FIRE)
    rows = [dict(r, meas=dict(r["meas"], sun_est_kw=1.0) if k < 250 else r["meas"]) for k, r in enumerate(rows)]
    o = Observer(copy.deepcopy(states[-1]))
    assert o.replay(rows, FIRE, replace(FIRE, gfp=1.0), "test") == pytest.approx(149 / 6.0, abs=0.1)
    rows = [dict(r, meas=dict(r["meas"], sun_est_kw=1.0) if k < 380 else r["meas"]) for k, r in enumerate(rows)]
    o = Observer(copy.deepcopy(states[-1]))
    assert o.replay(rows, FIRE, replace(FIRE, gfp=1.0), "test") is None and o.state == states[-1]


def test_presence_that_is_not_known_is_a_usual_day(tmp_path):
    """0.114.0: zone.home unavailable (restart of Home Assistant) must not look like an empty house."""
    from floortwin import fit, presence
    config.set_option("presence_entities", "zone.home")
    presence._CACHE.clear()
    ft = cycle.FloorTwin(FakeHA(dict(BASE, **{"zone.home": "0"})))
    row = ft.run_cycle(T0)
    assert row["meas"]["away"] == 1.0 and "presence_kw" not in row["meas"]            # nothing learned yet
    fit._write_json(presence._file(presence.FILE), {"entities": ["zone.home"], "used": True, "kw": 0.8,
                                                    "usual": [0.25] * 24, "persist": [1.0] + [0.0] * 24})
    seen = []
    for k, state in enumerate(("0", "2", "unavailable"), 1):
        ft.ha.values["zone.home"] = state
        m = ft.run_cycle(T0 + k * STEP)["meas"]
        seen.append((m.get("away"), m.get("presence_kw")))
    assert seen == [(1.0, pytest.approx(-0.6)), (0.0, pytest.approx(0.2)), (None, 0.0)]
