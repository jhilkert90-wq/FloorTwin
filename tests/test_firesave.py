"""0.136.0 (under trial): what the fireplace saves, heating and hot water (``firesave``)."""

import numpy as np
import pandas as pd
import pytest
from fastapi.testclient import TestClient

from floortwin import config, cycle, development, fireplace, firesave, stats
from floortwin.web import server

from .test_both_modes import MODES, T0 as CYCLE_T0, _check, _house

T0 = pd.Timestamp("2026-12-10 00:00", tz="UTC")
IDS = {"temp": "sensor.bt53", "tank": "sensor.bt6", "dhw": "binary_sensor.dhw", "room": "sensor.room", "on": "binary_sensor.fire"}


@pytest.fixture(autouse=True)
def options():
    for k, v in {"fireplace_temp_entity": "sensor.bt53", "dhw_load_temp_entity": "sensor.bt6", "fixed_price_eur_kwh": 0.3,
                 "power_consumption_entity": "sensor.el", "fireplace_savings": True, "fireplace_water_jacket": True}.items():
        config.set_option(k, v)
    fireplace.save({"k": 6.0, "t0": 40.0, "fires_learned": 5, "entity": "sensor.bt53"})


def _day(rise=6.0, hours=48, fire=True, charge=None, over=0.0):
    """Minutes of two days: a fire from 18:00 to 22:00 at 60 °C (6 kW); the tank rises from 19:00 to 21:00."""
    idx = pd.date_range(T0, periods=hours * 60, freq="1min")
    h = (idx - T0).total_seconds().to_numpy() / 3600.0
    df = pd.DataFrame({"temp": np.where((h >= 18) & (h < 22) & fire, 60.0, 22.0), "room": np.where((h >= 20) & (h < 30), 22.0 + over, 22.0),
                       "tank": 35.0 + np.clip((h - 19) / 2.0, 0, 1) * rise - np.clip(h - 21, 0, None) * 0.05, "dhw": 0.0}, index=idx)
    if charge:
        df.loc[(h >= charge[0]) & (h < charge[1]), "dhw"] = 1.0
    return df


class HA:
    def __init__(self, df):
        self.df, self.calls = df.resample("10min").last(), 0

    def get_history_bulk(self, ids, start, end=None, timeout=120):
        self.calls += 1
        d = self.df[(self.df.index >= start) & (self.df.index <= end)]
        return [[{"entity_id": IDS[k], "state": ("on" if v else "off") if k in ("dhw", "on") else str(v), "last_changed": t.isoformat()} for t, v in d[k].items()]
                for k in d if IDS[k] in ids and len(d)]


def _stats(hours=48, ta=0.0, ew=0.0):
    rec = {"hh": 3.0, "hw": 0.0, "eh": 0.75, "ew": ew, "es": 0.0, "hc": 0.0, "ec": 0.0, "sur": 0.0, "ta": ta}
    keys = [stats.hour_key(T0 + pd.Timedelta(hours=i)) for i in range(hours)]
    stats._write(stats.STORE_FILE, {"version": stats.VERSION, "last_ts": None, "hours": {k: dict(rec) for k in keys}})
    stats._write(stats.PLAN_FILE, {"hours": {k: {"tg": 22.0} for k in keys}})


def _run(df, **kw):
    config.set_option("two_node_fit_window_days", 3)
    _stats(**kw)
    now = (T0 + pd.Timedelta(hours=48)).to_pydatetime()
    assert firesave.update(HA(df), now=now, reset=True)["status"] == "ok"
    return stats.summary("month", now=now)


def test_a_fire_saves_heating_and_hot_water_with_a_sum_in_euros():
    out = _run(_day())
    r = out["rows"][0]
    assert r["fire_given_kwh"] == pytest.approx(24.0, abs=0.5)                       # 4 h at 6 kW
    assert r["fire_heat_kwh"] == r["fire_given_kwh"]                                 # room at the target, cold outside
    assert r["fire_dhw_kwh"] == pytest.approx(6.0 * 400 * 1.163 / 1000, abs=0.15)
    assert r["fire_heat_eur"] == pytest.approx(0.3 * r["fire_el_kwh"], abs=0.02)
    assert r["fire_dhw_eur"] == pytest.approx(0.3 * r["fire_dhw_el_kwh"], abs=0.02)
    assert r["fire_eur"] == pytest.approx(r["fire_heat_eur"] + r["fire_dhw_eur"], abs=0.011) and r["fire_eur"] > 1.0
    assert 2.5 < r["fire_heat_kwh"] / r["fire_el_kwh"] < 6.0


def test_day_month_and_year_add_up():
    _run(_day())
    now = (T0 + pd.Timedelta(hours=48)).to_pydatetime()
    got = {p: sum(r["fire_eur"] for r in stats.summary(p, now=now)["rows"]) for p in stats.PERIODS}
    assert got["day"] == pytest.approx(got["month"], abs=0.03) and got["month"] == got["year"]


def test_heat_above_the_target_and_beyond_the_need_is_not_saved():
    full = _run(_day())["rows"][0]
    hot = _run(_day(over=2.0))["rows"][0]
    assert hot["fire_given_kwh"] == full["fire_given_kwh"] and hot["fire_heat_kwh"] < full["fire_heat_kwh"] - 1.0
    mild = _run(_day(), ta=19.0)["rows"][0]                                           # the house hardly needs heat
    assert mild["fire_heat_kwh"] < 0.7 * full["fire_heat_kwh"]
    warm = _run(_day(), ta=25.0)["rows"][0]
    assert warm["fire_heat_kwh"] == 0.0 and warm["fire_heat_eur"] == 0.0


def test_without_the_water_jacket_only_heating_counts():
    config.set_option("fireplace_water_jacket", False)
    out = _run(_day())
    r = out["rows"][0]
    assert out["fire"] == {"water": False} and r["fire_dhw_eur"] is None and r["fire_eur"] == r["fire_heat_eur"] > 0
    config.set_option("fireplace_savings", False)                                     # switched off: as before ...
    out = stats.summary("month")
    assert out["fire"] is None and not [k for k in out["rows"][0] if k.startswith("fire")]
    assert len(out["fires"]) == 1                                                     # ... but the card has results


@pytest.mark.parametrize("df", [_day(fire=False), _day(rise=0.8), _day(charge=(18.5, 21.5))])
def test_a_rise_without_a_hot_jacket_a_small_one_or_a_charge_does_not_count(df):
    assert _run(df)["rows"][0]["fire_dhw_kwh"] == 0.0


def test_a_charge_during_the_fire_takes_over():
    """Before the charge the fire counts, from its start on nothing (the two cannot be told apart)."""
    got = _run(_day(charge=(20.0, 21.5)))["rows"][0]["fire_dhw_kwh"]
    assert got == pytest.approx(3.0 * 400 * 1.163 / 1000, abs=0.25)


def test_rises_with_taps_and_slow_mixing():
    free = np.ones(13, dtype=bool)
    tank = np.array([30, 31, 32, 33, 31, 32, 33, 34, 34, 34, 33.9, 33.9, 33.9])
    assert firesave.rises(tank, free).sum() == pytest.approx(6.0)                     # 3 K, hot water tapped, 3 K
    slow = 30.0 + np.arange(40) * 0.5 / 6.0                                           # 0.5 K/h as in a cold tank without a fire
    assert firesave.rises(slow, np.ones(40, dtype=bool)).sum() == 0.0
    assert firesave.rises(np.full(5, np.nan), np.ones(5, dtype=bool)).sum() == 0.0


def test_only_the_on_off_sensor():
    config.set_option("fireplace_temp_entity", "")
    config.set_option("fireplace_status_entity", "binary_sensor.fire")
    df = _day()
    df["on"] = (df.pop("temp") > 40).astype(float)
    r = _run(df)["rows"][0]
    assert r["fire_given_kwh"] > 5.0 and r["fire_dhw_kwh"] == pytest.approx(2.8, abs=0.15)


def test_own_tank_sensor_counts_with_the_tanks_volume():
    config.set_option("fireplace_water_temp_entity", "sensor.solar_coil")
    config.set_option("dhw_volume_l", 300.0)
    assert firesave.entities()["tank"] == "sensor.solar_coil"
    assert firesave.volume_l({"charges": [{"heat_kwh": 9.0, "load_start": 30.0, "load_end": 40.0}] * 20}) == 300.0
    config.set_option("fireplace_water_temp_entity", "")
    assert firesave.volume_l({"charges": [{"heat_kwh": 9.0, "load_start": 30.0, "load_end": 40.0}] * 20}) > 700.0


def test_hourly_reading_gives_the_same_as_reading_once_and_keeps_what_the_history_lost():
    config.set_option("two_node_fit_window_days", 3)
    ha = HA(_day())
    firesave.update(ha, now=(T0 + pd.Timedelta(hours=48)).to_pydatetime())
    once = firesave.load()["hours"]
    firesave.update(ha, now=(T0 + pd.Timedelta(hours=6)).to_pydatetime(), reset=True)
    for i in range(7, 49):
        firesave.update(ha, now=(T0 + pd.Timedelta(hours=i)).to_pydatetime())
    hours = firesave.load()["hours"]
    assert {k: v for k, v in hours.items() if firesave._fire(v)} == {k: v for k, v in once.items() if firesave._fire(v)}
    ha.df = ha.df[ha.df.index >= T0 + pd.Timedelta(hours=40)]                         # the recorder dropped the fire
    firesave.update(ha, now=(T0 + pd.Timedelta(hours=48)).to_pydatetime(), reset=True)
    assert sum(v.get("w", 0.0) for v in firesave.load()["hours"].values()) == pytest.approx(6.0, abs=0.3)
    firesave.forget_import((T0 + pd.Timedelta(hours=49)).timestamp())
    assert firesave.load()["hours"] == {} and firesave.load()["last_ts"] is None


def test_hot_water_costs_what_it_cost_around_the_fire():
    _stats(ew=0.5)
    plan = stats.load_plan()
    for i, k in enumerate(sorted(plan["hours"])):
        plan["hours"][k]["p"] = 0.1 if i % 24 == 3 else 0.5
    hours = stats.load()
    for i, k in enumerate(sorted(hours["hours"])):
        hours["hours"][k]["ew"] = 2.0 if i % 24 == 3 else 0.0                         # charged at 3:00 for 10 ct
    stats._write(stats.STORE_FILE, hours)
    stats._write(stats.PLAN_FILE, plan)
    now = (T0 + pd.Timedelta(hours=48)).to_pydatetime()
    firesave.update(HA(_day()), now=now)
    r = stats.summary("month", now=now)["rows"][0]
    assert r["fire_dhw_eur"] == pytest.approx(0.1 * r["fire_dhw_el_kwh"], abs=0.01)
    assert r["fire_heat_eur"] > 0.4 * r["fire_el_kwh"]


def test_no_price_no_money():
    config.set_option("fixed_price_eur_kwh", 0.0)
    r = _run(_day())["rows"][0]
    assert r["fire_heat_kwh"] > 0 and r["fire_heat_eur"] is None and r["fire_eur"] is None


def test_two_fires_do_not_share_the_need():
    hours = {stats.hour_key(T0 + pd.Timedelta(hours=h)): {"on": 1.0, "rt": 22.0} for h in (8, 9, 18, 19)}
    known = {stats.hour_key(T0 + pd.Timedelta(hours=h)): {"ta": 10.0, "tg": 22.0, "need": 0.5, "day": 1.0, "price": 0.3, "sur": 0.0, "used": 0.0} for h in range(60)}
    got = firesave.savings(hours, known, 20.0, 0.2, lambda q, ta: q / 4.0, {}, 0.08)
    assert sum(r["q"] for r in got.values()) == pytest.approx(0.5 * (10 + 26))         # both limited by the need of their own hours
    sunny = {k: dict(v, sur=5.0) for k, v in known.items()}
    got = firesave.savings(hours, sunny, 20.0, 0.2, lambda q, ta: q / 4.0, {}, 0.08)
    assert sum(r["c"] for r in got.values()) == pytest.approx(0.08 * sum(r["e"] for r in got.values()))    # PV surplus: the feed-in tariff


@pytest.mark.parametrize("lang,money", [("de", ","), ("en", ".")])
def test_cards_and_statistics_page(lang, money):
    development._SAVED.clear()
    config.set_option("two_node_fit_window_days", 3)
    _run(_day())
    c = TestClient(server.create_app())
    feats = {f["option"]: f for f in c.get(f"/api/development?lang={lang}").json()["features"]}
    for o in ("fireplace_savings", "fireplace_water_jacket"):
        assert len(feats[o]["results"]["rows"]) == 1 and money in feats[o]["results"]["rows"][0][-1]
    assert c.get(f"/api/stats?period=year&lang={lang}").json()["rows"][0]["fire_eur"] > 0


@pytest.mark.parametrize("mode", MODES)
@pytest.mark.parametrize("on", [True, False])
def test_savings_and_tank_cooling_with_each_controller(mode, on, caplog):
    """Storage plan and controller C: the hour's fire is in the statistics, and a fire warming the tank does not count as its cooling."""
    development._SAVED.clear()
    ha, house = _house(mode, {"fireplace_savings", "fireplace_water_jacket"} if on else set())
    ft = cycle.FloorTwin(ha)
    ft.observer.state.update(t=CYCLE_T0 - 600, x=[house.tr, house.ts, 0.0], P=[[4e-4, 0, 0], [0, 0.05, 0], [0, 0, 1e-4]])
    rows, drop = [], []
    for i in range(4):
        ha.values.update({"sensor.bt53": 65.0, "sensor.bt6": 40.0 + i})
        rows.append(ft.run_cycle(CYCLE_T0 + 600.0 * i))
        drop.append((ft.state["dhw"].get("drop") or {}).get("load"))
        house.advance()
    _check(mode, ha, rows, caplog)
    assert (drop[-1] is None) == on                                                   # off: learned as before (the rise counts)
    out = _run(_day())
    assert (out["fire"] is not None) == on
