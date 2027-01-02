"""0.95.0 (review package E): the sun protection's daily course in the forecasts (P1), the household
profile and the home battery in the PV surplus (P2)."""

from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import numpy as np
import pandas as pd
import pytest

from floortwin import config, cycle, forecast, household, location, outputs, storage, sunprofile
from floortwin import model as tn

from .fake_ha import BASE, FakeHA

UTC = timezone.utc


@pytest.fixture(autouse=True)
def _reset():
    yield
    for key, value in (("sun_protection_entity", ""), ("household_power_entity", ""), ("battery_soc_entity", ""),
                       ("battery_capacity_kwh", 0.0), ("battery_charge_max_kw", 0.0),
                       ("household_power_offset_kw", 0.7), ("power_consumption_entity", "")):
        config.set_option(key, value)
    sunprofile._CACHE.clear()


def _store(days=28, closed_hours=range(11, 15), tz="UTC"):
    idx = pd.date_range(datetime(2026, 4, 1, tzinfo=UTC), periods=int(days * 24 / tn.STEP_H), freq="10min")
    h = idx.hour
    pv = np.where((h >= 7) & (h < 18), 3000.0, 0.0)
    sun = np.isin(h, list(closed_hours)).astype(float)
    sun[h < 5] = 1.0                                   # shutters closed at night: no sun, must not count
    return pd.DataFrame({"sun": sun, "PV": pv}, index=idx)


# ------------------------------------------------------------------ P1
def test_hourly_share_is_weighted_by_pv():
    store = _store()
    share = sunprofile.hourly_share(store, store.index.max(), tz="UTC")
    assert share[12] == 1.0 and share[9] == 0.0
    assert share[2] is None                             # no sun at night: nothing learned


def test_expected_steps_hold_now_then_profile():
    config.set_option("sun_protection_entity", "binary_sensor.blinds")
    share = [None] * 24
    share[12] = 0.8
    now = datetime(2026, 4, 20, 11, 0, tzinfo=UTC)
    steps = sunprofile.expected_steps(18, tn.STEP_H, 0.0, now, share=share)
    h_local = [(now + timedelta(hours=(k + 0.5) * tn.STEP_H)).astimezone(location.tz()).hour for k in range(18)]
    for k, h in enumerate(h_local):
        t_h = (k + 0.5) * tn.STEP_H
        want = 0.0 if t_h < sunprofile.HOLD_H or share[h] is None else share[h]
        assert steps[k] == pytest.approx(want)
    config.set_option("sun_protection_entity", "")
    assert (sunprofile.expected_steps(18, tn.STEP_H, 1.0, now, share=share) == 1.0).all()   # no sensor: the state of now


def test_learn_profile_feeds_the_forecast(tmp_path):
    config.set_option("sun_protection_entity", "binary_sensor.blinds")
    store = _store()
    res = sunprofile.learn_profile(store, store.index.max())
    assert res["status"] == "ok" and sunprofile.load_profile()["hourly_share"] == res["hourly_share"]
    config.set_option("sun_protection_entity", "")
    assert sunprofile.learn_profile(store)["status"] == "skipped"


def test_forecast_uses_the_learned_course_for_tomorrow(monkeypatch):
    """Open in the evening, closed at noon: the PV room heat at noon tomorrow is the closed one."""
    config.set_option("sun_protection_entity", "binary_sensor.blinds")
    p = tn.TwoNodeParams(bl=0.5)
    share = [0.0] * 24
    monkeypatch.setattr(sunprofile, "load_profile", lambda: {"hourly_share": [1.0] * 24})
    now = datetime(2026, 4, 20, 18, 0, tzinfo=UTC)

    class M:
        outdoor, pv_kw, sun, fireplace, room, valve, wind = 10.0, 0.0, 0.0, 0.0, 22.0, 0.0, None
    monkeypatch.setattr(forecast, "pv_hourly_w", lambda states, h, now=None, **k: [4000.0] * h)
    monkeypatch.setattr(forecast, "outdoor_hourly", lambda ha, h, outdoor, now=None: [10.0] * (h + 1))
    monkeypatch.setattr(forecast, "fire_steps", lambda m, states, n, now=None: np.zeros(n))
    _, gain_new = forecast.horizon_inputs(p, M, None, {}, 24, now=now)
    monkeypatch.setattr(sunprofile, "load_profile", lambda: {"hourly_share": share})
    _, gain_old = forecast.horizon_inputs(p, M, None, {}, 24, now=now)
    k_noon = int(round(18 / tn.STEP_H))                  # 18 h later
    assert gain_new[0] == pytest.approx(gain_old[0])      # the first hour keeps the state of now
    assert gain_new[k_noon] < gain_old[k_noon] - 0.5      # 4 kW PV · gpv · bl less


# ------------------------------------------------------------------ P2
def test_household_profile_learns_per_hour_and_falls_back():
    config.set_option("household_power_entity", "sensor.house")
    state = {}
    t0 = datetime(2026, 12, 1, 0, 0, tzinfo=UTC)
    for i in range(5 * 24 * 6):                            # five days
        t = t0 + timedelta(minutes=10 * i)
        household.update(state, t, 2.0 if t.astimezone(location.tz()).hour == 19 else 0.3)
    now = datetime(2026, 12, 6, 0, 0, tzinfo=UTC)
    hours = household.hourly_kw(state, now, 24)
    by_hour = {(now + timedelta(hours=k)).astimezone(location.tz()).hour: v for k, v in enumerate(hours)}
    assert by_hour[19] == pytest.approx(2.0, abs=0.01) and by_hour[3] == pytest.approx(0.3, abs=0.01)
    assert household.hourly_kw({}, now, 3) == [0.7, 0.7, 0.7]             # nothing learned: the offset
    config.set_option("household_power_entity", "")
    assert household.hourly_kw(state, now, 2) == [0.7, 0.7]               # switched off: the offset


def test_hours_of_day_follow_daylight_saving(monkeypatch):
    """Across the spring change (Europe/Berlin, 29.03.2026 02:00 → 03:00) the local hour moves with
    the clock: a fixed UTC offset would put the learned noon one hour off after the change."""
    monkeypatch.setattr(location, "tz", lambda: ZoneInfo("Europe/Berlin"))
    config.set_option("sun_protection_entity", "binary_sensor.blinds")
    config.set_option("household_power_entity", "sensor.house")
    share = [0.0] * 24
    share[12] = 1.0
    now = datetime(2026, 3, 28, 20, 0, tzinfo=UTC)          # 21:00 CET, the change comes overnight
    steps = sunprofile.expected_steps(int(24 / tn.STEP_H), tn.STEP_H, 0.0, now, share=share)
    closed = [(now + timedelta(hours=(k + 0.5) * tn.STEP_H)) for k, v in enumerate(steps) if v == 1.0]
    assert closed and all(t.astimezone(ZoneInfo("Europe/Berlin")).hour == 12 for t in closed)
    assert closed[0] == datetime(2026, 3, 29, 10, 5, tzinfo=UTC)   # 12:05 CEST = 10:05 UTC
    state = {"household_profile": {"kw": [float(h) for h in range(24)], "n": [household.MIN_SAMPLES] * 24}}
    kw = household.hourly_kw(state, now, 16)
    assert kw[4:6] == [1.0, 3.0] and kw[14] == 12.0                # 02:00 is skipped; 10 UTC = 12 CEST
    household.update(state, datetime(2026, 3, 29, 10, 30, tzinfo=UTC), 9.0)
    assert state["household_profile"]["n"][12] == household.MIN_SAMPLES + 1


def test_battery_fills_first():
    config.set_option("battery_capacity_kwh", 10.0)
    config.set_option("battery_soc_entity", "sensor.soc")
    config.set_option("battery_charge_max_kw", 3.0)
    room = household.battery_room_kwh({"sensor.soc": {"state": "60"}})
    assert room == pytest.approx(4.0)
    assert household.after_battery([0.0, 2.0, 5.0, 5.0, 5.0], room) == pytest.approx([0.0, 0.0, 3.0, 5.0, 5.0])
    assert household.battery_room_kwh({"sensor.soc": {"state": "unavailable"}}) is None
    config.set_option("battery_capacity_kwh", 0.0)
    assert household.battery_room_kwh({"sensor.soc": {"state": "60"}}) is None


def test_pv_surplus_with_profile_and_battery(monkeypatch):
    monkeypatch.setattr(storage, "hourly_pv_kw", lambda states, now, hours, pv: [4.0] * hours)
    now = datetime(2026, 12, 6, 10, 0, tzinfo=UTC)
    assert storage.hourly_pv_surplus_kw({}, now, 3, 0.0) == pytest.approx([3.3, 3.3, 3.3])   # as before
    config.set_option("battery_capacity_kwh", 5.0)
    config.set_option("battery_soc_entity", "sensor.soc")
    out = storage.hourly_pv_surplus_kw({"sensor.soc": {"state": "50"}}, now, 3, 0.0)
    assert out == pytest.approx([0.8, 3.3, 3.3])


def test_cycle_learns_the_household_without_the_heat_pump():
    config.set_option("household_power_entity", "sensor.house")
    config.set_option("power_consumption_entity", "sensor.hp_el")
    ha = FakeHA(dict(BASE, **{"sensor.house": 1500.0, "sensor.hp_el": 900.0}))
    ft = cycle.FloorTwin(ha)
    row = ft.run_cycle(1_796_000_000.0)
    assert row["status"] == outputs.STATE_OK
    assert row["meas"]["house_kw"] == pytest.approx(0.6)
    prof = ft.state["household_profile"]
    assert sum(prof["n"]) == 1 and max(prof["kw"]) == pytest.approx(0.6)


def test_learned_profiles_on_the_dashboard():
    from floortwin import state as state_store
    from floortwin.web import status
    config.set_option("sun_protection_entity", "binary_sensor.blinds")
    config.set_option("household_power_entity", "sensor.house")
    sunprofile.learn_profile(_store(), _store().index.max())
    st = {}
    t0 = datetime(2026, 12, 1, tzinfo=UTC)
    for i in range(4 * 24 * 6):
        household.update(st, t0 + timedelta(minutes=10 * i), 0.4)
    state_store.save(st)
    P = status.status_extras({})["profiles"]
    assert len(P["sun_pct"]) == 24 and max(v for v in P["sun_pct"] if v is not None) > 0
    assert P["house_kw"] == [0.4] * 24 and P["house_fixed_kw"] == 0.7
