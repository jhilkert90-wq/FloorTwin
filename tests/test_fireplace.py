"""Fireplace heat and course from its temperature (0.35.0)."""

from dataclasses import replace
from datetime import datetime, timedelta, timezone

import numpy as np
import pandas as pd
import pytest

from floortwin import config, fireplace, fit, forecast
from floortwin import model as tn
from floortwin.observer import active_params, read_measurement

from .fake_ha import BASE, FakeHA

END = pd.Timestamp("2026-12-01 00:00", tz="UTC")
K_TRUE = 6.0
T0_TRUE = 44.0


@pytest.fixture(autouse=True)
def fire_options():
    config.set_option("fireplace_temp_entity", "sensor.bt53")
    config.set_option("two_node_fit_window_days", 60)


def _flue(days, start_hour=17):
    """Flue temperature every 10 min: a fire every day at ``start_hour`` UTC (rise, plateau, decay)."""
    n = int(days * 144)
    idx = pd.date_range(END - pd.Timedelta(minutes=10 * (n - 1)), END, freq="10min")
    hours = np.arange(n) / 6.0 + idx[0].hour + idx[0].minute / 60.0
    age = (hours - start_hour) % 24
    temp = 23.0 + np.where(age < 0.5, 76.0 * age, np.where(age < 2.5, 38.0, 38.0 * np.exp(-(age - 2.5) / 1.5)))
    return pd.Series(temp, index=idx)


def _house_with_fire(temps, p):
    """10-min grid of a house that follows ``p`` and gets K_TRUE·share(T, T0_TRUE) from the fire."""
    rng = np.random.default_rng(3)
    n = len(temps)
    ta = 3.0 + 4.0 * np.sin(np.arange(n) / 6.0 * 2 * np.pi / 24)
    fire_kw = K_TRUE * fireplace.share(temps.to_numpy(), T0_TRUE)
    tr, ts, outlet = 22.3, tn.steady_state(p, 22.3, ta[0], p.q0)["slab"], 28.0
    rows = []
    for k in range(n):
        gain = float(tn.gains_kw(p)) + fire_kw[k]
        ss = tn.steady_state(p, 22.3, ta[k], gain)["outlet"]
        outlet = 0.9 * outlet + 0.1 * (ss + 1.5 * (22.3 - tr))
        power = float(tn.planned_power(p, outlet, ts))
        ts_prev = ts
        tr, ts = tn.step(p, tr, ts, ta[k], gain, power)
        heating = power > 0.05
        ret = ts - p.s0
        rows.append({"RT": tr + rng.normal(0, 0.005), "AT": ta[k], "VLT": ts_prev + power / p.kw if heating else ret,
                     "RLT": ret, "P": power, "PV": 0.0, "sun": 0.0, "fireplace": float(temps.iloc[k] >= 55),
                     "dhw": 0.0, "heating": float(heating), "ok": True})
    return pd.DataFrame(rows, index=temps.index)


def test_share_and_learned_heat_replace_gfp():
    assert fireplace.share(48.0, 48.0) == 0.0 and fireplace.share(60.0, 48.0) == pytest.approx(1.0)
    assert fireplace.share(200.0, 48.0) == fireplace.SHARE_MAX and fireplace.share(float("nan")) == 0.0
    p = tn.TwoNodeParams()
    assert fireplace.params(p).gfp == p.gfp                                   # nothing learned yet
    fireplace.save({"k": 5.7, "t0": 48.0})
    assert fireplace.params(p).gfp == 5.7 and active_params()[0].gfp == 5.7
    config.set_option("fireplace_temp_entity", "")
    assert fireplace.params(p).gfp == p.gfp


def test_measurement_uses_the_temperature_and_falls_back_to_on_off():
    config.set_option("fireplace_status_entity", "binary_sensor.fire")
    ha = FakeHA(dict(BASE, **{"sensor.bt53": 54.0, "binary_sensor.fire": "off"}))
    m = read_measurement(ha, ha.get_all_states())
    assert m.fire_temp == 54.0 and m.fireplace == pytest.approx((54 - 48) / 12)
    ha.values["sensor.bt53"] = "unavailable"
    ha.values["binary_sensor.fire"] = "on"
    m = read_measurement(ha, ha.get_all_states())
    assert m.fire_temp is None and m.fireplace == 1.0                         # backup: on/off


def test_track_and_forecast_follow_the_typical_course():
    run = {}
    t = END.timestamp()
    assert fireplace.track(run, t, 30.0)["burning"] is False and not run
    info = fireplace.track(run, t, 60.0)
    assert info["burning"] and info["age_h"] == 0.0 and run["start"] == t
    fireplace.track(run, t + 1800, 40.0)                                      # a short dip: same fire
    assert fireplace.track(run, t + 2400, 58.0)["age_h"] == pytest.approx(0.67, abs=0.01)
    fc = fireplace.forecast_share(run, t + 2400, 58.0, 72)
    assert fc[0] > 0.5 and fc[-1] < 0.01 and np.all(np.diff(fc[12:]) <= 1e-9)  # decays after the plateau
    hot = fireplace.forecast_share(run, t + 2400, 70.0, 72)
    assert hot.sum() > fc.sum()                                               # hotter now → more heat to come
    assert not fireplace.forecast_share(run, t + 2400, 40.0, 72).any()        # out: nothing
    fireplace.save({"k": 5.0, "t0": 48.0})
    s = fireplace.summary(run, t + 2400, 58.0)
    assert s["kw"] == pytest.approx(5.0 * 10 / 12, abs=0.01) and s["remaining_kwh"] > 3 and s["remaining_h"] > 2


def test_horizon_gains_carry_the_fire_forecast():
    fireplace.save({"k": 5.0, "t0": 48.0})
    p = fireplace.params(tn.TwoNodeParams())
    now = END.to_pydatetime()
    forecast.FIRE_RUN.clear()
    forecast.FIRE_RUN.update(start=now.timestamp() - 3600, last_on=now.timestamp())
    ha = FakeHA(dict(BASE, **{"sensor.bt53": 60.0}))
    states = ha.get_all_states()
    m = read_measurement(ha, states)
    _, gain = forecast.horizon_inputs(p, m, ha, states, 12, now=now)
    base = float(tn.gains_kw(p, 0.0, m.sun, 0.0))
    fire = np.asarray(gain) - base
    assert fire[0] == pytest.approx(5.0, abs=0.3) and fire[6] > 2.0 and fire[-1] < 0.3
    ha.values["sensor.bt53"] = 30.0
    m = read_measurement(ha, ha.get_all_states())
    _, gain = forecast.horizon_inputs(p, m, ha, ha.get_all_states(), 12, now=now)
    assert np.allclose(np.asarray(gain), base, atol=0.3)


def test_fires_are_found_and_learned_with_course_energy_and_start_hours():
    temps = _flue(5)
    fireplace.save_temps(temps)
    found = fireplace.fires(temps, 48.0)
    assert len(found) == 5 and all(f["hours"] == pytest.approx(found[0]["hours"]) for f in found[1:-1])
    r = fireplace.learn(pd.DataFrame(), tn.TwoNodeParams(), now=END)          # no grid: course only
    st = fireplace.load()
    assert r["fires_learned"] >= 3 and st["curve"][6] == pytest.approx(fireplace.share(61.0, 48.0), abs=0.05)
    assert st["energy_median_kwh"] > 5 and st["start_hours"][datetime(2026, 11, 30, 17, 10, tzinfo=timezone.utc)
                                                              .astimezone().hour] >= 3
    assert "Uhr" in fireplace.due_start_hours_text(st)


def test_nightly_learning_finds_heat_and_threshold():
    p = replace(tn.TwoNodeParams(), s0=-0.4)
    temps = _flue(10)
    fireplace.save_temps(temps)
    g = _house_with_fire(temps, p)
    r = fireplace.learn(g, p, now=END)
    assert r["status"] == "ok" and r["windows"] >= fireplace.MIN_FIRE_WINDOWS
    assert r["t0"] == T0_TRUE and r["k"] == pytest.approx(K_TRUE, rel=0.1)


def test_fit_uses_the_temperature_share_and_keeps_gfp():
    from floortwin import fit
    temps = _flue(3)
    fireplace.save_temps(temps)
    fireplace.save({"k": 5.5, "t0": 48.0})
    g = pd.DataFrame({"fireplace": [0.0] * len(temps)}, index=temps.index)
    out = fireplace.apply(g)
    assert out["fireplace"].max() == pytest.approx(fireplace.share(temps.max(), 48.0))
    gaps = fireplace.apply(pd.DataFrame({"fireplace": [1.0] * 3}, index=temps.index[:3] - pd.Timedelta(days=30)))
    assert list(gaps["fireplace"]) == [1.0] * 3                                 # no temperature: on/off kept
    assert fit.entity_map()                                                     # module imports cleanly


def test_fetch_builds_the_ten_minute_history():
    class HA:
        def get_history_bulk(self, ids, start, end, timeout=0):
            return [[{"entity_id": "sensor.bt53", "state": "23.0", "last_changed": start.isoformat()},
                     {"entity_id": "sensor.bt53", "state": "60.0",
                      "last_changed": (pd.Timestamp(start) + pd.Timedelta(hours=3)).isoformat()}]]

    info = fireplace.fetch(HA(), now=END.to_pydatetime())
    temps = fireplace.load_temps()
    assert info["status"] == "ok" and len(temps) > 1000 and temps.max() == 60.0 and temps.min() == 23.0


def test_fire_text():
    from floortwin.status_texts import fire_text
    learned = {"k": 5.7, "t0": 48.0, "fires_learned": 16, "energy_median_kwh": 15.3, "hours_median": 4.2,
               "peak_median_kw": 7.1, "start_hours": [0] * 17 + [5, 6, 3] + [0] * 4}
    txt = " ".join(fire_text({"burning": True, "age_h": 1.2, "temp": 58.0, "kw": 4.8, "remaining_kwh": 9.5,
                              "remaining_h": 3.5}, learned))
    assert "brennt seit 1,2 h" in txt and "9,5 kWh" in txt and "ab 48 °C" in txt and "16 Feuer" in txt
    assert "17–18 Uhr" in txt
    assert "Standardverlauf" in " ".join(fire_text({"temp": 23.0}, {}))


def test_cycle_follows_the_fire_and_keeps_it_across_restarts():
    from floortwin import cycle
    fireplace.save({"k": 5.0, "t0": 48.0})
    ha = FakeHA(dict(BASE, **{"sensor.bt53": 62.0}))
    t0 = END.timestamp()
    ft = cycle.FloorTwin(ha)
    ft.observer.state.update(t=t0 - 600, x=[22.3, 24.5, 0.0], P=[[4e-4, 0, 0], [0, 0.05, 0], [0, 0, 1e-4]])
    row = ft.run_cycle(t0)
    assert row["fire"]["burning"] and row["fire"]["kw"] == pytest.approx(5.0 * 14 / 12, abs=0.01)
    assert row["meas"]["fire_temp"] == 62.0 and row["meas"]["fireplace"] == pytest.approx(14 / 12, abs=1e-3)
    row = ft.run_cycle(t0 + 600)
    assert row["fire"]["age_h"] == pytest.approx(0.17, abs=0.01)
    ft2 = cycle.FloorTwin(ha)                                                   # restart
    assert forecast.FIRE_RUN["start"] == t0
    assert ft2.run_cycle(t0 + 1200)["fire"]["age_h"] == pytest.approx(0.33, abs=0.01)


def test_plan_row_carries_fireplace_and_hot_water_heat():
    from floortwin import cycle
    config.set_option("storage_mode", "shadow")
    fireplace.save({"k": 5.0, "t0": 48.0})
    ha = FakeHA(dict(BASE, **{"sensor.bt53": 62.0}))
    t0 = END.timestamp()
    ft = cycle.FloorTwin(ha)
    ft.observer.state.update(t=t0 - 600, x=[22.3, 24.5, 0.0], P=[[4e-4, 0, 0], [0, 0.05, 0], [0, 0, 1e-4]])
    st = ft.run_cycle(t0)["storage"]
    assert st["fire_kw"][0] > 3.0 and st["fire_kw"][1] > 1.0 and st["fire_kw"][-1] == 0.0



# ------------------------------------------------------------------ 0.74.1: sensor unavailable
def test_held_temp_keeps_cold_and_lets_a_fire_burn_down():
    fireplace.save({"k": 5.0, "t0": 48.0})
    t = END.timestamp()
    assert fireplace.held_temp(None, {}, t) is None
    cold = fireplace.held_temp({"temp": 24.0, "at": t - 3600}, {}, t)
    assert cold == {"held": True, "since": t - 3600, "last_temp": 24.0, "temp": 24.0}
    assert fireplace.held_temp({"temp": 24.0, "at": t - 25 * 3600}, {}, t) is None    # too old
    run = {}
    fireplace.track(run, t, 62.0)
    last = {"temp": 62.0, "at": t + 1800}
    fireplace.track(run, t + 1800, 62.0)
    at0 = fireplace.held_temp(last, run, t + 1800)["temp"]
    h1 = fireplace.held_temp(last, run, t + 1800 + 3600)["temp"]
    h3 = fireplace.held_temp(last, run, t + 1800 + 3 * 3600)["temp"]
    late = fireplace.held_temp(last, run, t + 1800 + 12 * 3600)["temp"]
    assert at0 == 62.0 and 48.0 < h3 < h1 and late < 48.0                     # burns down, then out


def test_cycle_carries_on_from_the_last_temperature():
    from floortwin import cycle
    config.set_option("storage_mode", "shadow")
    fireplace.save({"k": 5.0, "t0": 48.0})
    ha = FakeHA(dict(BASE, **{"sensor.bt53": 62.0}))
    t0 = END.timestamp()
    ft = cycle.FloorTwin(ha)
    ft.observer.state.update(t=t0 - 600, x=[22.3, 24.5, 0.0], P=[[4e-4, 0, 0], [0, 0.05, 0], [0, 0, 1e-4]])
    ft.run_cycle(t0)
    assert ft.state["fire_temp_last"] == {"temp": 62.0, "at": t0}
    ha.values["sensor.bt53"] = "unavailable"
    row = ft.run_cycle(t0 + 600)
    held = row["fire_temp_held"]
    assert held["last_temp"] == 62.0 and 48.0 < held["temp"] <= 70.0
    assert row["meas"]["fireplace"] > 0.5 and row["fire"]["burning"] and row["fire"]["held"]
    assert row["storage"]["fire_kw"][0] > 1.0
    from floortwin.web import data, why
    v = data.fire_view(row)
    assert v["held"] and v["last_temp"] == 62
    assert "Sensor nicht verfügbar" in {i["key"]: i["text"] for i in why.explain(row)}["Kamin"]
    ha.values["sensor.bt53"] = 30.0                                               # back
    row = ft.run_cycle(t0 + 1200)
    assert "fire_temp_held" not in row and ft.state["fire_temp_last"] == {"temp": 30.0, "at": t0 + 1200}


def test_cold_hold_gives_way_to_the_status_entity():
    from floortwin import cycle
    config.set_option("fireplace_status_entity", "binary_sensor.fire")
    ha = FakeHA(dict(BASE, **{"sensor.bt53": 25.0, "binary_sensor.fire": "off"}))
    t0 = END.timestamp()
    ft = cycle.FloorTwin(ha)
    ft.run_cycle(t0)
    ha.values.update({"sensor.bt53": "unavailable", "binary_sensor.fire": "on"})
    row = ft.run_cycle(t0 + 600)
    assert "fire_temp_held" not in row and row["meas"]["fireplace"] == 1.0
    ha.values["binary_sensor.fire"] = "off"
    row = ft.run_cycle(t0 + 1200)
    assert row["fire_temp_held"]["temp"] == 25.0 and row["meas"]["fireplace"] == 0.0


# -- 0.107.0: calm start of the forecast ----------------------------------------------------------
CURVE = [0.27, 0.56, 0.72, 0.87, 0.96, 0.95, 0.96, 0.96, 0.9, 0.8, 0.6, 0.4, 0.2, 0.1, 0.05, 0.0]
LEARNED = {"k": 2.0, "t0": 36.0, "curve": CURVE, "fires_learned": 5}


def test_a_young_fire_follows_the_mean_course():
    t = 1_800_000_000.0
    run = {"start": t, "last_on": t}
    plain, ramp = (fireplace.forecast_share(run, t, 56.0, 72, LEARNED, r) for r in (False, True))
    mean = sum(CURVE[1:])
    assert ramp.sum() == pytest.approx(mean) and plain.sum() > 1.9 * mean        # 0.83 measured, 0.27 usual
    half = [fireplace.forecast_share(run, t + 1800, 48.0, 72, LEARNED, r).sum() for r in (False, True)]
    assert half[0] < half[1] < sum(CURVE[4:])                                      # half way to the measurement
    hour = [fireplace.forecast_share(run, t + 3600, 48.0, 72, LEARNED, r) for r in (False, True)]
    assert np.allclose(*hour)
    assert not fireplace.forecast_share(run, t, 30.0, 72, LEARNED, True).any()    # no fire: nothing
    flat = dict(LEARNED, curve=[0.0] + CURVE[1:])                                  # the mean starts at zero
    assert fireplace.forecast_share(run, t, 40.0, 72, flat, True).sum() == pytest.approx(mean)


def test_the_option_switches_the_calm_start():
    t = 1_800_000_000.0
    run = {"start": t, "last_on": t}
    fireplace.save(LEARNED)
    off = fireplace.summary(run, t, 56.0)
    assert off["remaining_kwh"] == off["remaining_plain_kwh"] > off["remaining_ramp_kwh"]
    config.set_option("fire_forecast_ramp", True)
    on = fireplace.summary(run, t, 56.0)
    assert on["remaining_kwh"] == on["remaining_ramp_kwh"] and on["remaining_plain_kwh"] == off["remaining_kwh"]
    assert "remaining_plain_kwh" not in fireplace.summary(dict(run, last_on=t + 7000), t + 7200, 56.0)     # only in the first hour


def test_the_page_compares_both_forecasts(monkeypatch):
    import json
    import os

    from floortwin import development
    monkeypatch.setattr(development, "_FIRES", {})
    config.set_option("fireplace_temp_entity", "sensor.bt53")
    assert development.fire_results()["rows"] == []
    start = datetime.now(timezone.utc) - timedelta(hours=6)
    lines = []
    for i in range(13):                                                            # two hours with 2 kW
        fire = {"burning": True, "age_h": round(i / 6, 2), "kw": 2.0}
        if i < 6:
            fire.update(remaining_plain_kwh=15.0, remaining_ramp_kwh=5.0)
        lines.append(json.dumps({"ts": (start + timedelta(minutes=10 * i)).isoformat(), "fire": fire}))
    os.makedirs(config.DATA_DIR, exist_ok=True)
    with open(os.path.join(config.DATA_DIR, "floortwin_log.jsonl"), "w", encoding="utf-8") as fh:
        fh.write("\n".join(lines) + "\n")
    development._FIRES.clear()
    res = development.fire_results()
    assert len(res["rows"]) == 1 and [x.split()[0].replace(",", ".") for x in res["rows"][0][1:]] == ["15.0", "5.0", "4.0"]


def test_rooms_learn_from_the_strength_of_the_fire(monkeypatch):
    from floortwin import rooms
    idx = pd.date_range("2026-12-01", periods=3, freq="10min", tz="UTC")
    store = pd.DataFrame({"fireplace": [0.0, 1.0, 1.0], "RT": 22.0, "AT": 0.0}, index=idx)
    config.set_option("fireplace_temp_entity", "")
    assert fit._with_fire_share(store) is store                                    # on/off as before
    config.set_option("fireplace_temp_entity", "sensor.bt53")
    fireplace.save({"k": 2.0, "t0": 40.0})
    fireplace.save_temps(pd.Series([50.0, 70.0], index=idx[:2]))
    fire = rooms.features(fit._with_fire_share(store))["fire"]
    assert list(fire) == [0.5, 1.5, 1.0] and list(store["fireplace"]) == [0.0, 1.0, 1.0]
    assert rooms.FIRE_MAX == fireplace.SHARE_MAX
