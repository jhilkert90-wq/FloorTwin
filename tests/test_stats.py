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
    −3 kW / 0.3 kW el; outdoor 0 °C."""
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
    for k in ev:
        ev[k].sort(key=lambda x: x[0])
    return ev


def test_measured_hours_split_heating_hot_water_and_defrost():
    ha = HistoryHA(_history())
    info = stats.update(ha, now=(T0 + pd.Timedelta(hours=6)).to_pydatetime(), since=T0.to_pydatetime())
    assert info["status"] == "ok"
    h = stats.load()["hours"]
    k = lambda i: stats.hour_key(T0 + pd.Timedelta(hours=i))      # noqa: E731
    assert h[k(0)] == {"hh": 2.0, "hw": 0.0, "eh": 0.5, "ew": 0.0, "ta": 0.0}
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
        plan["hours"][stats.hour_key(t)] = {"p": 0.30, "c": 2.4, "cop": 4.0, "tg": 22.0}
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
    assert tot["curve_cost_eur"] == pytest.approx(6 * q / 4.0 * 0.30, abs=0.02)
    assert tot["c_cost_eur"] == pytest.approx(6 * 2.4 / 4.0 * 0.30, abs=0.02)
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
