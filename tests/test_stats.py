"""Energy and cost statistics (0.75.0)."""

import json
import os
from datetime import datetime, timezone

import pandas as pd
import pytest

from floortwin import config, stats, storage
from floortwin import state as state_store

IDS = {"power_w": "sensor.pth", "el_w": "sensor.el", "outdoor": "sensor.outdoor", "dhw": "binary_sensor.dhw"}
T0 = pd.Timestamp("2026-12-10 00:00", tz="UTC")


class HistoryHA:
    def __init__(self, ev):
        self.ev, self.calls = ev, 0

    def get_history_bulk(self, entity_ids, start, end=None, timeout=120):
        self.calls += 1
        s, e = pd.Timestamp(start), pd.Timestamp(end)
        return [[{"entity_id": eid, "state": str(v), "last_changed": t.isoformat()}
                 for t, v in self.ev[key] if s <= t <= e] for key, eid in IDS.items() if eid in entity_ids]


@pytest.fixture(autouse=True)
def stat_options():
    config.set_option("power_consumption_entity", "sensor.el")


def _history(hours=6):
    """Heating 2 kW / 0.5 kW el; hour 2: 30 min hot water 6 kW / 2 kW el; hour 3: a 10-min defrost
    −3 kW / 0.3 kW el; hour 5: the last 30 min off, 40 W standby; outdoor 0 °C."""
    ev = {"power_w": [], "el_w": [], "outdoor": [(T0 - pd.Timedelta(hours=1), 0.0)], "dhw": [(T0 - pd.Timedelta(hours=1), "off")]}
    for h in range(hours):
        t = T0 + pd.Timedelta(hours=h)
        ev["power_w"].append((t, 2000.0))
        ev["el_w"].append((t, 500.0))
        if h == 2:
            ev["dhw"] += [(t, "on"), (t + pd.Timedelta(minutes=30), "off")]
            ev["power_w"] += [(t, 6000.0), (t + pd.Timedelta(minutes=30), 2000.0)]
            ev["el_w"] += [(t, 2000.0), (t + pd.Timedelta(minutes=30), 500.0)]
        if h == 3:
            ev["power_w"] += [(t + pd.Timedelta(minutes=20), -3000.0), (t + pd.Timedelta(minutes=30), 2000.0)]
            ev["el_w"] += [(t + pd.Timedelta(minutes=20), 300.0), (t + pd.Timedelta(minutes=30), 500.0)]
        if h == 5:
            ev["power_w"].append((t + pd.Timedelta(minutes=30), 0.0))
            ev["el_w"].append((t + pd.Timedelta(minutes=30), 40.0))
    for k in ev:
        ev[k].sort(key=lambda x: x[0])
    return ev


def test_measured_hours_split_heating_hot_water_and_defrost():
    ha = HistoryHA(_history())
    info = stats.update(ha, now=(T0 + pd.Timedelta(hours=6)).to_pydatetime(), since=T0.to_pydatetime())
    assert info["status"] == "ok"
    h = stats.load()["hours"]
    k = lambda i: stats.hour_key(T0 + pd.Timedelta(hours=i))      # noqa: E731
    assert h[k(0)] == {"hh": 2.0, "hw": 0.0, "eh": 0.5, "ew": 0.0, "es": 0.0, "hc": 0.0,
                       "ec": 0.0, "sur": 0.0, "ta": 0.0}
    assert h[k(5)]["eh"] == pytest.approx(0.25) and h[k(5)]["es"] == pytest.approx(0.02)   # standby apart
    assert h[k(2)]["hw"] == pytest.approx(3.0) and h[k(2)]["ew"] == pytest.approx(1.0)
    assert h[k(2)]["hh"] == pytest.approx(1.0) and h[k(2)]["eh"] == pytest.approx(0.25)
    assert h[k(3)]["hh"] == pytest.approx(2.0 * 50 / 60 - 0.5, abs=1e-3)       # the defrost counts against
    assert h[k(3)]["eh"] == pytest.approx(0.5 * 50 / 60 + 0.05, abs=1e-3)
    calls = ha.calls                                                            # incremental: nothing new
    stats.update(ha, now=(T0 + pd.Timedelta(hours=6)).to_pydatetime())
    assert ha.calls == calls


def test_prices_controller_c_and_log_backfill(tmp_path):
    plan = {"hours": {}}
    assert stats.record_prices(plan, [(T0.to_pydatetime(), 0.30), (T0 + pd.Timedelta(hours=1), None)]) == 1
    row = {"ts": (T0 + pd.Timedelta(minutes=5)).isoformat(), "target": 22.0,
           "storage": {"heat_kw": [1.0], "baseline_heat_kw": [2.5], "cop": [4.0], "price": [0.28]}}
    assert stats.record_row(plan, row)
    h = plan["hours"][stats.hour_key(T0)]
    assert h == {"p": 0.30, "c": 2.5, "cop": 4.0, "pr": 0.28, "tg": 22.0}           # cache price kept
    assert not stats.record_row(plan, dict(row, ts=(T0 + pd.Timedelta(minutes=15)).isoformat()))   # first row counts
    log = tmp_path / "log.jsonl"
    log.write_text("\n".join(json.dumps(r) for r in (
        {"ts": (T0 + pd.Timedelta(hours=1, minutes=2)).isoformat(), "target": 22.0,
         "storage": {"heat_kw": [1.0], "baseline_heat_kw": [2.0], "cop": [4.0], "price": [0.20]}},
        {"ts": "x", "meas": {}})) + "\n")
    assert stats.backfill_from_log(str(log)) == 1
    p = stats.load_plan()
    assert p["hours"][stats.hour_key(T0 + pd.Timedelta(hours=1))]["p"] == 0.20 and p["log_backfilled"]
    assert stats.backfill_from_log(str(log)) == 0                                 # once


def test_summary_costs_curve_and_performance_factor(monkeypatch):
    from floortwin import loadforecast
    stats.update(HistoryHA(_history()), now=(T0 + pd.Timedelta(hours=6)).to_pydatetime(), since=T0.to_pydatetime())
    plan = {"hours": {}}
    for i in range(6):
        t = T0 + pd.Timedelta(hours=i)
        plan["hours"][stats.hour_key(t)] = {"p": 0.30, "c": 9.9, "cr": 2.4, "cop": 4.0, "tg": 22.0}
    stats._write(stats.PLAN_FILE, plan)
    monkeypatch.setattr(loadforecast, "cop_curve", lambda st, now=None: {"intercept": 4.0, "slope": 0.0})
    from floortwin import observer
    p, _ = observer.active_params()
    s = stats.summary("day", now=(T0 + pd.Timedelta(hours=6)).to_pydatetime())
    assert s["configured"] and len(s["rows"]) >= 1
    tot = {k: sum((r[k] or 0) for r in s["rows"]) for k in ("heat_heating_kwh", "el_heating_kwh", "heat_dhw_kwh",
                                                             "el_dhw_kwh", "cost_heating_eur", "cost_dhw_eur",
                                                             "curve_cost_eur", "c_cost_eur")}
    assert tot["heat_dhw_kwh"] == pytest.approx(3.0, abs=0.1) and tot["el_dhw_kwh"] == pytest.approx(1.0, abs=0.1)
    q = storage.curve_heat(p.u, p.q0, 22.0, 0.0)
    hours = stats.load()["hours"]
    k = sum(r["hh"] / 4.0 for r in hours.values() if r["hh"] > 0.1) / sum(r["eh"] for r in hours.values() if r["hh"] > 0.1)
    assert k < 1.0                                                   # defrost: measured below the line
    assert tot["curve_cost_eur"] == pytest.approx(6 * q / (4.0 * k) * 0.30, abs=0.02)
    assert tot["c_cost_eur"] == pytest.approx(6 * 2.4 / (4.0 * k) * 0.30, abs=0.02)   # the replay, not "c"
    assert sum(r["standby_kwh"] for r in s["rows"]) == pytest.approx(0.02, abs=0.01)
    assert sum(r["c_heat_kwh"] for r in s["rows"]) == pytest.approx(6 * 2.4, abs=0.1)
    assert tot["cost_heating_eur"] == pytest.approx(tot["el_heating_kwh"] * 0.30, abs=0.05)
    assert tot["cost_dhw_eur"] == pytest.approx(tot["el_dhw_kwh"] * 0.30, abs=0.05)
    r = s["rows"][0]
    for k in ("heat_kwh", "el_kwh", "az", "cost_eur", "avg_price_ct"):           # heating and DHW never summed
        assert k not in r
    assert r["az_heating"] == pytest.approx(r["heat_heating_kwh"] / r["el_heating_kwh"], abs=0.05)
    assert r["price_heating_ct"] == pytest.approx(30.0, abs=0.5)
    dhw_row = next(x for x in s["rows"] if x["el_dhw_kwh"] > 0)
    assert dhw_row["az_dhw"] == pytest.approx(dhw_row["heat_dhw_kwh"] / dhw_row["el_dhw_kwh"], abs=0.05)
    assert r["savings_vs_curve_eur"] == pytest.approx(r["curve_cost_eur"] - r["cost_heating_eur"], abs=0.01)
    assert r["curve_actual_eur"] == pytest.approx(r["cost_heating_eur"], abs=0.01)     # same hours
    assert r["c_actual_eur"] == pytest.approx(r["cost_heating_eur"], abs=0.01) and r["c_days"] == 1
    stats._write(stats.PLAN_FILE, {"hours": {}})                                 # no prices: energy only
    r = stats.summary("month")["rows"][0]
    assert r["cost_heating_eur"] is None and r["cost_dhw_eur"] is None and r["curve_cost_eur"] is None
    assert r["az_heating"] is not None and r["price_heating_ct"] is None and r["price_share"] == 0


def test_curve_cost_of_the_plan():
    res = {"outdoor": [0.0, 10.0, 30.0], "cop": [4.0, 5.0, 5.0], "price": [0.30, 0.20, 0.20], "heat_kw": [1, 1, 1],
           "plan_cost_eur": 0.5}
    out = storage.curve_cost(res, u=0.2, q0=0.4, target=22.0)
    assert out["curve_heat_kw"] == [4.0, 2.0, 0.0]                                 # never below 0
    assert out["curve_heat_kwh"] == 6.0 and out["curve_el_kwh"] == pytest.approx(1.4)
    assert out["curve_cost_eur"] == pytest.approx(0.38) and out["savings_vs_curve_eur"] == pytest.approx(-0.12)
    none = storage.curve_cost(dict(res, price=[0.3, None, 0.2]), 0.2, 0.4, 22.0)
    assert "curve_cost_eur" not in none and none["curve_el_kwh"] == pytest.approx(1.4)


def test_maybe_update_and_relearn_flag(monkeypatch):
    calls = []
    monkeypatch.setattr(stats, "update", lambda ha, reset=False: calls.append(reset))
    monkeypatch.setattr(stats, "_LAST", None)
    monkeypatch.setattr(stats, "_THREAD", None)
    assert stats.maybe_update(object(), now=1000.0)
    stats._THREAD.join(5)
    assert not stats.maybe_update(object(), now=1500.0)                          # hourly
    stats.request_relearn()
    assert stats.maybe_update(object(), now=1600.0)
    stats._THREAD.join(5)
    assert calls == [False, True] and not os.path.exists(os.path.join(stats._dir(), stats.RELEARN_FLAG))


def test_day_factor_brings_the_model_onto_the_measured_day():
    """0.90.0: measured electricity ÷ the model's electricity of the measured heat, per day."""
    model = stats.ElModel({"intercept": 4.5, "slope": 0.0})
    assert model.source == "cop_line"                                # no defrost profile in the tests
    key = stats.hour_key(T0 + pd.Timedelta(hours=12))
    assert stats.day_factors({key: {"hh": 0.9, "eh": 0.3, "ta": 1.0}}, model) == {}   # under 0.5 kWh
    hours = {stats.hour_key(T0 + pd.Timedelta(hours=10 + i)): {"hh": 3.0, "eh": 1.0, "ta": 1.0} for i in range(3)}
    (k,) = stats.day_factors(hours, model).values()
    assert k == pytest.approx(4.5 / 3.0)                             # COP 3 measured, 4.5 on the line → el × 1.5
    assert model.el(3.0, 1.0) * k == pytest.approx(1.0)
    assert model.el(None, 1.0) is None and model.el(0.0, 1.0) == 0.0


def test_el_model_uses_the_defrost_profile_in_frost(monkeypatch):
    """Frost: the net COP per power from the defrost profile (static defrosts in it, more power costs
    more), fading into the COP line below FROST_MAX_C; above it the line."""
    from floortwin import dfprofile, hpprofile
    monkeypatch.setattr(hpprofile, "fit", lambda st=None: {"calibrated": True})
    monkeypatch.setattr(hpprofile, "load", lambda: {})
    monkeypatch.setattr(dfprofile, "load", lambda: {})
    monkeypatch.setattr(dfprofile, "calibrated", lambda st=None: True)
    monkeypatch.setattr(hpprofile, "heat_limits", lambda temps, st=None: {"f_min_hz": [25.0], "f_high_hz": 80.0})
    monkeypatch.setattr(dfprofile, "el_curve", lambda t, rh, lo, hi, st=None, res=None: [[2.0, 0.4], [6.0, 0.6]])
    model = stats.ElModel({"intercept": 4.0, "slope": 0.0})
    assert model.source == "defrost_profile"
    assert model.el(2.0, -5.0) == pytest.approx(0.8)                 # 2 kWh at COP 2.5
    assert model.el(4.0, -5.0) == pytest.approx(0.8 + 1.2)           # the upper kW cost more
    assert model.el(4.0, 10.0) == pytest.approx(1.0)                 # above frost: the line
    mid = model.el(4.0, dfprofile.FROST_MAX_C - 0.5)
    assert 1.0 < mid < 2.0                                           # fading


def _replay_log(p, ta=2.0, target=22.3, room=22.3, screed=None, storage_shift=False, fire_h=None, gap_h=None):
    """10-min log rows of one day made with the model: controller C (or C shifted into the night as
    a storage would) heats; ``fire_h``: 3 kW from that hour for 6 h that nobody forecast."""
    from floortwin import loadforecast, config as cfg
    from floortwin import model as tn
    start, end = stats._day_bounds("2026-12-11")
    n = int((end - start).total_seconds() / 600) + 6
    gain = [p.q0 + (3.0 if fire_h is not None and fire_h * 6 <= k < (fire_h + 6) * 6 else 0.0) for k in range(n)]
    ta_a = [ta] * n
    screed = screed if screed is not None else room + 2.0
    c = loadforecast.simulate_heat(p, room, screed, ta_a, gain, target, 0.0, (float(cfg.CLAMP_MIN_ABS), float(cfg.CLAMP_MAX_ABS)))
    heat = list(c)
    if storage_shift:                                                # night charge, day pause: same energy
        day = sum(heat[36:96])
        heat = [h * (1.0 + day / max(1e-6, sum(heat[:36]))) if k < 36 else 0.0 if k < 96 else h
                for k, h in enumerate(heat)]
    rows, tr, ts = [], room, screed
    for k in range(n):
        t = start + pd.Timedelta(minutes=10 * k)
        if gap_h is None or not (gap_h * 6 <= k < (gap_h + 6) * 6):
            rows.append({"ts": t.isoformat(), "target": target, "state": {"room": tr, "screed": ts},
                         "meas": {"outdoor": ta}, "energy": {"heat_kwh": heat[k - 1] / 6.0 if k else 0.0}})
        tr, ts = tn.step(p, tr, ts, ta, gain[k], heat[k])
    return rows, sum(heat[:n - 6]) / 6.0, sum(c[:n - 6]) / 6.0


def test_replay_gives_controller_c_from_the_real_day():
    from floortwin import observer
    p, _ = observer.active_params()
    start, end = stats._day_bounds("2026-12-11")
    pts = lambda rows: sorted(x for x in map(stats._row_point, rows) if x)          # noqa: E731
    rows, actual, c = _replay_log(p)                                 # C itself heated: the replay is C
    res = stats.replay_day(pts(rows), p, start, end)
    assert res["c_kwh"] == pytest.approx(actual, rel=0.03) and len(res["hours"]) in (23, 24, 25)
    assert sum(res["hours"].values()) == pytest.approx(res["c_kwh"], abs=0.05)
    # a storage charges at night and pauses in the day, and an unforecast fire burns: C from the real
    # state with the real gains plus the stored-heat difference ≈ what was really needed
    rows, actual, _ = _replay_log(p, storage_shift=True, fire_h=10)
    res = stats.replay_day(pts(rows), p, start, end)
    assert res["c_kwh"] == pytest.approx(actual, rel=0.08)
    rows, _, _ = _replay_log(p, gap_h=3)                             # 6 h missing: no replay
    assert stats.replay_day(pts(rows), p, start, end) is None


def test_replay_pending_stores_the_hours(tmp_path):
    from floortwin import observer
    p, _ = observer.active_params()
    rows, actual, _ = _replay_log(p)
    log = tmp_path / "log.jsonl"
    log.write_text("\n".join(json.dumps(r) for r in rows) + "\n")
    now = stats._day_bounds("2026-12-12")[0].timestamp() + 7200
    assert stats.replay_pending(str(log), now) == 1
    plan = stats.load_plan()
    assert plan["replay_days"]["2026-12-11"]["status"] == "ok"
    assert sum(h.get("cr", 0.0) for h in plan["hours"].values()) == pytest.approx(actual, rel=0.03)
    assert stats.replay_pending(str(log), now) == 0                  # done once


def test_replay_takes_the_measured_heat_when_the_log_misses_it():
    """0.90.0 (2.12.2026): the log rows had no energy field until 21:00 – the replay saw 8 of 46 kWh,
    took −44 kWh as stored and gave C 9 kWh.  The measured hourly heat closes that gap."""
    from floortwin import observer
    p, _ = observer.active_params()
    start, end = stats._day_bounds("2026-12-11")
    rows, actual, _ = _replay_log(p)
    measured = {}
    for r in rows:                                                   # the true heat per hour …
        key = stats.hour_key(pd.Timestamp(r["ts"]) - pd.Timedelta(minutes=10))
        measured[key] = measured.get(key, 0.0) + r["energy"]["heat_kwh"]
    for r in rows[: len(rows) * 3 // 4]:                             # … but the log lost most of it
        r.pop("energy")
    pts = sorted(x for x in map(stats._row_point, rows) if x)
    broken = stats.replay_day(pts, p, start, end)
    assert broken["implausible"]                                     # the stored heat would dominate
    res = stats.replay_day(pts, p, start, end, measured)
    assert not res.get("implausible") and res["version"] == stats.REPLAY_VERSION
    assert res["c_kwh"] == pytest.approx(actual, rel=0.05) and res["actual_kwh"] == pytest.approx(actual, rel=0.05)


def test_heating_curve_is_blind_to_sun_and_fire(monkeypatch):
    """0.90.0 (owner): the curve sets the supply by the outdoor temperature only – a fire or the sun
    does not lower its heat; C takes them into account."""
    from floortwin import loadforecast, observer
    monkeypatch.setattr(loadforecast, "cop_curve", lambda st, now=None: {"intercept": 4.0, "slope": 0.0})
    p, _ = observer.active_params()
    key = stats.hour_key(T0)
    st = stats.empty()
    st["hours"][key] = {"hh": 1.0, "hw": 0.0, "eh": 0.25, "ew": 0.0, "es": 0.0, "sur": 0.0, "ta": 0.0}
    stats._write(stats.STORE_FILE, st)
    stats._write(stats.PLAN_FILE, {"hours": {key: {"p": 0.30, "tg": 22.0, "cr": 1.0}}})
    r = stats.summary("day", now=(T0 + pd.Timedelta(hours=2)).to_pydatetime())["rows"][0]
    q = storage.curve_heat(p.u, p.q0, 22.0, 0.0)
    assert r["curve_heat_kwh"] == pytest.approx(q, abs=0.05) and q > 1.0
    assert r["curve_cost_eur"] == pytest.approx(q / 4.0 * 0.30, abs=0.01)
    assert r["savings_vs_curve_eur"] == pytest.approx((q - 1.0) / 4.0 * 0.30, abs=0.01)


def test_replay_pending_redoes_old_days_and_drops_wrong_ones(tmp_path):
    from floortwin import observer
    p, _ = observer.active_params()
    rows, _, _ = _replay_log(p)
    log = tmp_path / "log.jsonl"
    log.write_text("\n".join(json.dumps(r) for r in rows) + "\n")
    now = stats._day_bounds("2026-12-12")[0].timestamp() + 7200
    st = stats.empty()
    for d in ("2026-11-01", "2026-11-02"):                           # 48 kWh measured each
        for i in range(24):
            st["hours"][stats.hour_key(stats._day_bounds(d)[0] + pd.Timedelta(hours=i))] = {
                "hh": 2.0, "hw": 0.0, "eh": 0.5, "ew": 0.0, "es": 0.0, "ta": 0.0}
    stats._write(stats.STORE_FILE, st)
    k1 = stats.hour_key(stats._day_bounds("2026-11-01")[0] + pd.Timedelta(hours=3))
    stats._write(stats.PLAN_FILE, {"hours": {k1: {"cr": 0.4, "cv": 0.5}},
                                   "replay_days": {"2026-12-11": {"status": "ok", "c_kwh": 1.0},
                                                   "2026-11-01": {"status": "ok", "c_kwh": 9.0, "actual_kwh": 8.0},
                                                   "2026-11-02": {"status": "ok", "c_kwh": 47.0, "actual_kwh": 47.5}}})
    assert stats.replay_pending(str(log), now) == 1                  # an old-version replay: again
    plan = stats.load_plan()
    days = plan["replay_days"]
    assert days["2026-12-11"]["version"] == stats.REPLAY_VERSION
    assert days["2026-11-01"]["status"] == "implausible"            # outside the log, 8 of 48 kWh: dropped
    assert "cr" not in plan["hours"][k1] and "cv" not in plan["hours"][k1]
    assert days["2026-11-02"]["status"] == "ok" and days["2026-11-02"]["version"] == stats.REPLAY_VERSION
    assert stats.replay_pending(str(log), now) == 0


def test_fixed_price_fills_hours_and_average_price_counts_priced_hours(monkeypatch):
    from floortwin import loadforecast
    monkeypatch.setattr(loadforecast, "cop_curve", lambda st, now=None: {"intercept": 4.0, "slope": 0.0})
    st = stats.empty()
    k0, k1 = stats.hour_key(T0), stats.hour_key(T0 + pd.Timedelta(hours=1))
    for k in (k0, k1):
        st["hours"][k] = {"hh": 4.0, "hw": 0.0, "eh": 1.0, "ew": 0.0, "es": 0.0, "sur": 0.0, "ta": 0.0}
    stats._write(stats.STORE_FILE, st)
    stats._write(stats.PLAN_FILE, {"hours": {k0: {"p": 0.40, "tg": 22.0}}})
    now = (T0 + pd.Timedelta(hours=3)).to_pydatetime()
    r = stats.summary("day", now=now)["rows"][0]
    assert r["cost_heating_eur"] is None and r["price_share"] == 0.5          # half the hours priced
    monkeypatch.setattr(stats.config, "FIXED_PRICE_EUR_KWH", 0.25)
    r = stats.summary("day", now=now)["rows"][0]
    assert r["fixed_price_hours"] == 1 and r["cost_heating_eur"] == pytest.approx(0.65)
    assert r["price_heating_ct"] == pytest.approx(32.5)
    assert storage.flat_price() == 0.25
    monkeypatch.setattr(stats.config, "FIXED_PRICE_EUR_KWH", 0.0)
    assert storage.flat_price() == storage.FLAT_PRICE_EUR_KWH


def test_cooling_is_kept_apart():
    """Minutes the heating control reports cooling, or a warm hour with negative heat, are cooling."""
    idx = pd.date_range(T0, periods=60, freq="min")
    df = pd.DataFrame({"power_w": -3000.0, "el_w": 800.0, "outdoor": 25.0, "cool": 1.0}, index=idx)
    rec = stats.hour_records(df)[stats.hour_key(T0)]
    assert rec["hh"] == 0.0 and rec["eh"] == 0.0
    assert rec["hc"] == pytest.approx(-3.0) and rec["ec"] == pytest.approx(0.8)
    df["cool"] = 0.0                                                 # no signal: by outdoor temperature
    rec = stats.hour_records(df)[stats.hour_key(T0)]
    assert rec["hh"] == 0.0 and rec["hc"] == pytest.approx(-3.0)
    df["outdoor"] = -2.0                                             # frost: a defrost, heating
    rec = stats.hour_records(df)[stats.hour_key(T0)]
    assert rec["hh"] == pytest.approx(-3.0) and rec["hc"] == 0.0
    old = {"hh": -2.0, "hw": 0.0, "eh": 0.3, "ew": 0.0, "es": 0.0, "ta": 21.0}  # stored before 0.90.0
    assert stats.cooling_fallback(old)["hc"] == -2.0
    ev = [[{"entity_id": "sensor.mode", "state": "cool", "last_changed": T0.isoformat()},
           {"entity_id": "sensor.mode", "state": "unavailable",
            "last_changed": (T0 + pd.Timedelta(hours=1)).isoformat()}]]
    assert [v for _, v in stats._mode_events(ev, "sensor.mode")] == [1.0, None]


def test_pv_surplus_is_priced_at_the_feed_in_tariff(monkeypatch):
    """0.79.0: electricity the PV surplus covers costs the feed-in tariff, as in the plan."""
    assert stats.hour_price(0.30, 0.08, 0.0, 1.0) == 0.30
    assert stats.hour_price(0.30, 0.08, 2.0, 1.0) == pytest.approx(0.08)
    assert stats.hour_price(0.30, 0.08, 0.5, 1.0) == pytest.approx(0.19)
    monkeypatch.setattr(stats.config, "FEED_IN_TARIFF_EUR_KWH", 0.08)
    key = stats.hour_key(T0)
    st = stats.empty()
    st["hours"][key] = {"hh": 4.0, "hw": 0.0, "eh": 1.0, "ew": 0.0, "es": 0.0, "sur": 0.5, "ta": 0.0}
    stats._write(stats.STORE_FILE, st)
    stats._write(stats.PLAN_FILE, {"hours": {key: {"p": 0.30, "tg": 22.0}}})
    r = stats.summary("day", now=(T0 + pd.Timedelta(hours=2)).to_pydatetime())["rows"][0]
    assert r["cost_heating_eur"] == pytest.approx(0.19, abs=0.005) and r["pv_el_kwh"] == pytest.approx(0.5)


def test_hour_records_keep_the_pv_surplus(monkeypatch):
    monkeypatch.setattr(stats.config, "HOUSEHOLD_POWER_OFFSET_KW", 0.5)
    idx = pd.date_range(T0, periods=60, freq="min")
    df = pd.DataFrame({"power_w": 4000.0, "el_w": 1000.0, "outdoor": 0.0, "pv_w": 2000.0}, index=idx)
    rec = stats.hour_records(df)[stats.hour_key(T0)]
    assert rec["sur"] == pytest.approx(1.5)


@pytest.mark.parametrize("mode", ["active", "shadow", "off"])
def test_heating_curve_contains_open_return_valves(monkeypatch, mode):
    """0.132.1: the measured hour's share counts, the cycle's until the night, with every storage mode."""
    from floortwin import loadforecast, observer, valves
    config.set_option("storage_mode", mode)
    config.set_option("return_valve_entities", "binary_sensor.valve")
    config.set_option("two_node_kv", 0.4)
    monkeypatch.setattr(loadforecast, "cop_curve", lambda st, now=None: {"intercept": 4.0, "slope": 0.0})
    p, _ = observer.active_params()
    assert p.kv == pytest.approx(0.4)
    keys = [stats.hour_key(T0 + pd.Timedelta(hours=i)) for i in range(3)]
    st = stats.empty()
    st["hours"] = {k: {"hh": 1.0, "hw": 0.0, "eh": 0.25, "ew": 0.0, "es": 0.0, "sur": 0.0, "ta": 0.0} for k in keys}
    stats._write(stats.STORE_FILE, st)
    plan = {"hours": {k: {"p": 0.30, "tg": 22.0} for k in keys}}
    assert stats.record_valve(plan, {"ts": T0.isoformat(), "meas": {"valve": 1.0}})
    assert not stats.record_valve(plan, {"ts": T0.isoformat(), "meas": {"valve": 0.0}})      # the first cycle counts
    assert not stats.record_valve(plan, {"ts": T0.isoformat(), "meas": {}})
    stats._write(stats.PLAN_FILE, plan)
    now = (T0 + pd.Timedelta(hours=4)).to_pydatetime()
    q = storage.curve_heat(p.u, p.q0, 22.0, 0.0)
    assert stats.summary("day", now=now)["rows"][0]["curve_heat_kwh"] == pytest.approx(3 * q + 0.4, abs=0.06)
    grid = pd.DataFrame({"valve": [0.5] * 6 + [1.0] * 6 + [0.0] * 6}, index=pd.date_range(T0, periods=18, freq="10min"))
    assert valves.save_hours(grid) == 3 and valves.load_hours()[keys[0]] == 0.5
    r = stats.summary("day", now=now)["rows"][0]
    assert r["curve_heat_kwh"] == pytest.approx(3 * q + 0.4 * 1.5, abs=0.06)
    valves.save_hours(grid.iloc[6:])                                       # hours outside the grid stay
    assert valves.load_hours()[keys[0]] == 0.5
    config.set_option("return_valve_entities", "")
    assert stats.summary("day", now=now)["rows"][0]["curve_heat_kwh"] == pytest.approx(3 * q, abs=0.06)
