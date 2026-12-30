"""Plan vs reality and the multi-day replay (0.23.0)."""

from datetime import datetime, timedelta, timezone

import pytest

from floortwin import config, model as tn, planeval

T0 = datetime(2026, 12, 2, 0, 0, tzinfo=timezone.utc)


def _row(k, room, power, plan=None, status=0, price=0.4, el=None):
    t = T0 + timedelta(minutes=10 * k)
    r = {"type": "cycle", "ts": t.isoformat(), "_t": t.timestamp(), "status": status, "target": 22.3,
         "meas": {"room": room, "outdoor": 2.0, "pv_kw": 0.0, "sun": 0.0, "fireplace": 0.0, "power_kw": power},
         "observer": {"power_kw": power}, "state": {"screed": 24.5, "dist_kw": 0.0}}
    if plan:
        r["storage"] = plan
    if el is not None:
        r["energy"] = {"heat_kwh": power / 6, "el_heat_kwh": el, "el_kwh": el, "heat_hours": 1 / 6, "hours": 1 / 6}
    return r


def _plan(room_pred, heat0, price=0.4, starts=1):
    return {"room_end_of_hour": room_pred, "heat_kw": [heat0] * 24, "price": [price] * 24,
            "pv_surplus_kw": [0.0] * 24, "plan_starts": starts, "plan_cost_eur": 3.0}


def test_runs_and_starts_from_the_delivered_heat():
    powers = [0, 0, 2.1, 2.1, 2.2, 0, 0, 2.0, 2.0]
    rows = [_row(k, 22.3, p) for k, p in enumerate(powers)]
    rows.insert(4, dict(_row(4, 22.3, -5.0), status=2))           # a defrost does not end the run
    for i, r in enumerate(rows):
        r["_t"] = (T0 + timedelta(minutes=10 * i)).timestamp()
    runs = planeval.runs_from_rows(rows)
    assert len(runs) == 2 and runs[0]["end"] - runs[0]["start"] == pytest.approx(40 * 60)


def test_evaluate_room_error_heat_and_days():
    rows = []
    for k in range(60):                                              # 10 h, room measured 22.30
        rows.append(_row(k, 22.30, 2.0, plan=_plan([22.35] * 24, 2.5) if k % 6 == 0 else None, el=0.08))
    ev = planeval.evaluate(rows)
    assert ev["room"]["1h"]["bias"] == pytest.approx(0.05, abs=1e-3)       # plan 0.05 K too warm
    assert ev["heat"]["bias_kw"] == pytest.approx(0.5, abs=1e-3)           # planned 2.5, delivered 2.0
    day = ev["days"]["2026-12-02"]
    assert day["planned_starts"] == 1 and day["planned_cost_eur"] == 3.0
    assert ev["in_band_share"] == 1.0


def test_days_use_the_plans_first_24_hours():
    """0.77.2: a 48-h plan's whole cost would double "geplant" against one measured day."""
    rows = []
    for k in range(60):
        plan = None
        if k % 6 == 0:
            plan = dict(_plan([22.35] * 24, 2.5), plan_cost_eur=6.0, plan_cost_24h_eur=3.1,
                        plan_starts=3, plan_starts_24h=2)
        rows.append(_row(k, 22.30, 2.0, plan=plan, el=0.08))
    day = planeval.evaluate(rows)["days"]["2026-12-02"]
    assert day["planned_starts"] == 2 and day["planned_cost_eur"] == 3.1


def test_replay_storage_vs_without(monkeypatch):
    for k, v in (("price_cheap_offset_k", 0.1), ("price_expensive_offset_k", 0.1), ("pv_offset_k", 0.4),
                 ("storage_smoothing_eur_per_kw", 0.002)):      # the replay itself, not the smoothing (0.54.0)
        config.set_option(k, v)
    rows = []
    for k in range(6 * 12):                                          # 12 h, cheap then expensive
        price = 0.30 if k < 36 else 0.50
        rows.append(_row(k, 22.3, 2.5, plan={"price": [price], "pv_surplus_kw": [0.0]}))
    res = planeval.replay(rows, tn.TwoNodeParams(), horizon_h=12)
    assert res["hours"] == 11
    assert res["storage"]["cost_eur"] <= res["without_storage"]["cost_eur"] + 0.05
    assert {"starts", "mean_run_h", "in_band_share"} <= set(res["storage"])


def test_replay_needs_prices():
    rows = [_row(k, 22.3, 2.5) for k in range(60)]
    assert planeval.replay(rows, tn.TwoNodeParams()) is None


def test_replay_prices_both_runs_on_the_measured_curve(monkeypatch):
    """0.82.0: the replay used a flat COP of 4.6; now the hour's net-COP curve, as the plan."""
    from floortwin import storage
    curve = [[2.0, 0.25], [3.5, 0.3], [5.0, 0.5]]
    assert storage.hour_electricity(2.0, curve, 4.6) == pytest.approx(0.5)
    assert storage.hour_electricity(4.0, curve, 4.6) == pytest.approx(0.5 + 1.5 * 0.3 + 0.5 * 0.5)
    assert storage.hour_electricity(6.0, curve, 4.6) == pytest.approx(0.5 + 0.45 + 1.5 * 0.5 + 1.0 * 0.5)
    assert storage.hour_electricity(4.6, None, 4.6) == pytest.approx(1.0)
    lim = {"min_kw": [1.5] * 12, "max_kw": [5.0] * 12, "el_curve": [curve] * 12}
    monkeypatch.setattr(planeval, "_limits", lambda temps: {k: v[:len(temps)] for k, v in lim.items()})
    monkeypatch.setattr(config, "STORAGE_COP_FROM_DEFROST_PROFILE", True)
    rows = [_row(k, 22.3, 2.5, plan={"price": [0.30], "pv_surplus_kw": [0.0]}) for k in range(6 * 12)]
    res = planeval.replay(rows, tn.TwoNodeParams(), horizon_h=12, runs=("without_storage",))
    assert "storage" not in res and "saving_eur" not in res
    cov = res["coverage"]                             # 0.82.1: what the period covered
    assert cov["days"] == pytest.approx(res["hours"] / 24.0, abs=0.05) and cov["pv_surplus_kwh"] == 0.0
    assert cov["outdoor_min"] <= cov["outdoor_mean"] <= cov["outdoor_max"]
    b = res["without_storage"]
    assert b["cost_eur"] > 0 and {"starts_per_day", "first_hour_max_kw"} <= set(b)


def test_replay_reports_comfort_and_the_band_variants_behave():
    """0.92.0: room − target per hour; without lowering the plan keeps the room at the target,
    without pre-heating it stays at or below it."""
    for k, v in (("price_cheap_offset_k", 0.3), ("price_expensive_offset_k", 0.3), ("pv_offset_k", 0.5)):
        config.set_option(k, v)
    assert planeval.comfort([]) == {}
    c = planeval.comfort([0.0, -0.2, 0.15, -0.05])                   # no band: the target itself
    assert c["hours_below"] == 2 and c["hours_above"] == 1 and c["below_share"] == 0.5
    assert c["room_min_dev_k"] == -0.2 and c["room_mean_dev_k"] == pytest.approx(-0.025)
    c = planeval.comfort([0.0, -0.2, -0.33, 0.15, 0.31], lower_k=0.3, upper_k=0.3)
    assert c["hours_below"] == 1 and c["hours_above"] == 0                # 0.92.2: the lowering used is allowed
    assert c["band_lower_k"] == 0.3
    rows = []
    for k in range(6 * 18):                                          # cheap, dear, cheap
        price = 0.50 if 36 <= k < 84 else 0.20
        rows.append(_row(k, 22.3, 2.5, plan={"price": [price], "pv_surplus_kw": [0.0]}))
    p = tn.TwoNodeParams()
    pre = planeval.replay(rows, p, horizon_h=12, runs=("storage",), band={"expensive_k": 0.0})["storage"]
    low = planeval.replay(rows, p, horizon_h=12, runs=("storage",), band={"cheap_k": 0.0})["storage"]
    assert pre["room_min_dev_k"] > -0.12 and pre["band_lower_k"] == 0.0 and pre["band_upper_k"] == 0.5
    assert low["room_max_dev_k"] < 0.12 and low["band_lower_k"] == 0.3 and low["band_upper_k"] == 0.5
    assert low["hours_below"] == 0 and low["room_min_dev_k"] > -0.32         # within its own lowering
    assert pre["hours_below"] > 0                                          # no lowering allowed: below target counts
    assert low["room_mean_dev_k"] < pre["room_mean_dev_k"]


def test_band_comfort_counts_time_outside_the_band():
    # 0.93.0: the overview's figure – time weighted, fireplace and cooling left out
    t0 = 1_796_000_000.0
    devs = [0.0] * 6 + [-0.3] * 3 + [0.6] * 2 + [0.1]
    rows = [{"_t": t0 + 600 * i, "target": 22.0, "climate": "heating", "meas": {"room": 22.0 + d}}
            for i, d in enumerate(devs)]
    rows.append({"_t": t0 + 600 * 12, "target": 22.0, "climate": "heating", "meas": {"room": 23.5, "fireplace": True}})
    rows.append({"_t": t0 + 600 * 13, "target": 22.0, "climate": "cooling", "meas": {"room": 26.0}})
    r = planeval.band_comfort(rows, 0.2, 0.5)
    assert r["hours"] == pytest.approx(2.0) and r["hours_below"] == pytest.approx(0.5)
    assert r["hours_above"] == pytest.approx(round(2 / 6, 1)) and r["share"] == pytest.approx(7 / 12, abs=1e-3)
    assert r["min_dev_k"] == -0.3 and r["band_lower_k"] == 0.2 and r["band_upper_k"] == 0.5
    gap = rows[:2] + [dict(rows[2], _t=t0 + 10 * 3600)]        # a log gap counts at most 20 min
    assert planeval.band_comfort(gap, 0.2, 0.5)["hours"] == pytest.approx(0.8)    # 10 + 20 + 20 min
    assert planeval.band_comfort([], 0.2, 0.5)["share"] is None


def test_only_executed_plans_are_judged_while_there_are_any():
    """0.126.0: what the plan forecast says nothing about hours controller C heated."""
    def row(k, source):
        return {"_t": 600.0 * k, "target": 22.0, "meas": {"room": 22.0}, "C": {"source": source},
                "storage": {"room_end_of_hour": [22.0 if source == "storage" else 25.0] * 6, "heat_kw": [2.0] * 6}}
    mixed = [row(k, "storage" if k < 100 else "C") for k in range(200)]
    r = planeval.evaluate(mixed)
    assert 0 < r["plans"] < 100 and r["room"]["1h"]["mae"] == 0.0
    assert planeval.evaluate([row(k, "C") for k in range(60)])["plans"] == 60      # never executed: a rough look at all
