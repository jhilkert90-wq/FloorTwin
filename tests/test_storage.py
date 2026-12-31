"""Screed as storage: LP planner (phase 1) and shadow integration (phase 2)."""

from datetime import datetime, timedelta, timezone

import numpy as np
import pytest

from floortwin import config, cycle, loadforecast as lf, storage
from floortwin import model as tn

from .fake_ha import BASE, FakeHA

P = tn.TwoNodeParams()
H = 24
N = H * 6


@pytest.fixture(autouse=True)
def offsets():
    config.set_option("storage_objective", "weights")    # 0.82.0: these tests pin the legacy weights
    config.set_option("storage_ramp_kw_per_h", 0.0)      # and the plan without the soft start
    for k, v in (("price_cheap_offset_k", 0.1), ("price_expensive_offset_k", 0.1), ("pv_offset_k", 0.5)):
        config.set_option(k, v)
    config.set_option("storage_deviation_cost_eur_per_kwh", 0.0)   # the LP mechanics; 0.58.0 tests set it


def _plan(prices, surplus=None, ta=0.0, room=22.3, target=22.3, gain=None):
    ss = tn.steady_state(P, target, ta, P.q0)
    ta_a = np.full(N, ta)
    gain_a = np.full(N, P.q0) if gain is None else gain
    base = lf.simulate_heat(P, room, ss["slab"], ta_a, gain_a, target)
    return storage.plan(P, room=room, screed=ss["slab"], ta=ta_a, gain=gain_a, target=target,
                        prices=prices, pv_surplus_kw=surplus or [0.0] * H, cop=[4.6] * H, baseline_heat=base)


def _plan48(prices, **kw):
    h2, n2 = 2 * H, 2 * N
    ss = tn.steady_state(P, 22.3, 0.0, P.q0)
    ta, gain = np.zeros(n2), np.full(n2, P.q0)
    base = lf.simulate_heat(P, 22.3, ss["slab"], ta, gain, 22.3)
    return storage.plan(P, room=22.3, screed=ss["slab"], ta=ta, gain=gain, target=22.3, prices=prices,
                        pv_surplus_kw=[0.0] * h2, cop=[4.6] * h2, baseline_heat=base, **kw)


def test_first_24_hours_of_a_longer_plan():
    """0.77.2: cost and starts of the first 24 h; at 24 h the same as the whole plan."""
    r = _plan([0.30, 0.45] * 12)
    assert r["plan_cost_24h_eur"] == pytest.approx(r["plan_cost_eur"], abs=1e-3)
    assert r["plan_starts_24h"] == r["plan_starts"]
    # 0.106.2: every amount of a 48-h plan covers its first 24 h only
    r2 = _plan48([0.30, 0.45] * H)
    assert r2["hours"] == 2 * H and len(r2["heat_kw"]) == 2 * H
    assert r2["plan_cost_eur"] == r2["plan_cost_24h_eur"]
    for k in ("baseline_cost_eur", "curve_cost_eur", "curve_heat_kwh", "curve_el_kwh"):
        assert r2[k] == pytest.approx(r[k], rel=0.02), k
    assert r2["savings_eur_per_day"] == pytest.approx(r2["savings_eur"], abs=1e-3)
    assert r2["savings_vs_curve_eur"] == pytest.approx(r2["curve_cost_eur"] - r2["plan_cost_eur"], abs=2e-3)


def test_preheating_for_the_second_day_is_no_loss():
    """0.106.2: a dear second day makes the plan store heat on the first one; that heat counts."""
    r = _plan48([0.30] * H + [0.80] * H)
    assert r["stored_diff_kwh"] > 2.0 and r["plan_cost_eur"] > r["baseline_cost_eur"]
    per_kwh = r["baseline_cost_eur"] / sum(r["baseline_heat_kw"][:H])
    assert r["stored_diff_eur"] == pytest.approx(r["stored_diff_kwh"] * per_kwh, abs=0.01)
    assert r["savings_eur"] == pytest.approx(
        r["baseline_cost_eur"] - r["plan_cost_eur"] + r["stored_diff_eur"], abs=2e-3)
    assert r["savings_eur"] > r["baseline_cost_eur"] - r["plan_cost_eur"] + 0.1


def test_stored_heat_value():
    assert storage.stored_value(-6.0, [2.0] * 24, 4.8, [0.4] * 24, [4.0] * 24) == pytest.approx(-0.6)
    assert storage.stored_value(3.0, [0.0] * 24, 0.0, [0.4] * 24, [4.0] * 24) == pytest.approx(0.3)   # no heat
    assert storage.stored_value(3.0, [2.0] * 24, -1.0, [-0.1] * 24, [4.0] * 24) == 0.0                # negative prices


def test_fireplace_saving_covers_24_hours():
    r = {"fire_kw": [1.0] * 48, "cop": [4.0] * 48, "price": [0.4] * 48}
    assert storage.fire_saving(r) == {"fire_heat_kwh": 24.0, "fire_el_kwh": 6.0, "fire_saving_eur": 2.4}


def test_flat_prices_give_the_baseline():
    r = _plan([0.40] * H)
    assert r["status"] == "ok" and r["savings_eur"] == pytest.approx(0.0, abs=1e-3)
    assert np.allclose(r["heat_kw"], r["baseline_heat_kw"], atol=0.05)
    # 0.75.0: in steady state the heating curve (U·(target − outdoor) − q0) is the baseline's heat
    q = max(0.0, P.u * 22.3 - P.q0)
    assert r["curve_heat_kw"][0] == pytest.approx(q, abs=1e-3) and r["curve_heat_kwh"] == pytest.approx(q * H, abs=0.05)
    assert r["curve_cost_eur"] == pytest.approx(r["baseline_cost_eur"], rel=0.05)
    assert r["savings_vs_curve_eur"] == pytest.approx(r["curve_cost_eur"] - r["plan_cost_eur"], abs=1e-3)
    assert all(abs(t - 22.3) < 0.01 for t in r["room_end_of_hour"])


def test_charges_before_expensive_hours_within_the_grid_band():
    prices = [0.30] * 6 + [0.50] * 6 + [0.40] * 12        # cheap → expensive → normal
    r = _plan(prices)
    assert r["status"] == "ok" and r["savings_eur"] > 0
    heat, base = np.array(r["heat_kw"]), np.array(r["baseline_heat_kw"])
    assert heat[:6].sum() > base[:6].sum() + 1.0            # charge in the cheap hours
    assert heat[6:12].sum() < base[6:12].sum() - 1.0        # coast in the expensive ones
    room = np.array(r["room_end_of_hour"])
    assert room.max() <= 22.3 + 0.1 + 0.01 and room.min() >= 22.3 - 0.1 - 0.01


def test_only_pv_may_charge_above_the_grid_band():
    surplus = [0.0] * 3 + [2.0] * 4 + [0.0] * 17
    r = _plan([0.40] * H, surplus)
    room = np.array(r["room_end_of_hour"])
    # PV charges above the grid band (limited by the supply clamp at the end of each hour, 0.15.1)
    assert r["savings_eur"] > 0 and room.max() > 22.3 + 0.1 + 0.005
    assert room.max() <= 22.3 + 0.5 + 0.01
    assert sum(r["heat_pv_kw"][3:7]) > 0 and all(v == 0 for v in r["heat_pv_kw"][:3])
    # the supply stays within clamp_max at the END of every hour as well
    p = tn.TwoNodeParams()
    for ts_end, q in zip(r["screed_end_of_hour"], r["heat_kw"]):
        assert ts_end + q / p.kw <= config.CLAMP_MAX_ABS + 0.05
    # same prices without PV: no reason to leave the grid band
    room0 = np.array(_plan([0.40] * H)["room_end_of_hour"])
    assert room0.max() <= 22.3 + 0.1 + 0.01


def test_savings_never_negative_and_plan_respects_limits():
    rng = np.random.default_rng(3)
    for _ in range(5):
        prices = list(np.round(rng.uniform(0.25, 0.55, H), 3))
        surplus = list(np.clip(rng.normal(0.3, 0.6, H), 0, None))
        r = _plan(prices, surplus, ta=float(rng.uniform(-8, 8)))
        assert r["status"] in ("ok", "band_violated") and r["savings_eur"] >= -1e-6
        assert max(r["screed_end_of_hour"]) <= config.STORAGE_MAX_SCREED_C + 0.01
        assert max(r["supply"]) <= config.CLAMP_MAX_ABS + 0.05
        assert all(0 <= q <= P.p_max + 1e-6 for q in r["heat_kw"])


def test_no_prices_uses_a_flat_price_and_unknown_hours_take_the_mean():
    r = _plan([None] * H)
    assert r["prices_known_hours"] == 0 and set(r["price"]) == {storage.FLAT_PRICE_EUR_KWH}
    r = _plan([0.3, 0.5] + [None] * (H - 2))
    assert r["price"][5] == pytest.approx(0.4)


def test_infeasible_start_is_reported_not_crashing():
    r = _plan([0.40] * H, room=21.0)                        # far below the band at the start
    assert r["status"] == "band_violated" and r["band_violation_kh"] > 0


@pytest.mark.parametrize("shift", [None, 0.2])
def test_the_planning_reserve_is_no_band_violation(shift):
    """0.109.1, owner's nights 23./24.12.2026: the plan started 0.002 K below its planning line (0.05 K above the
    band's edge), never left the band, and the dashboard said "the comfort band is violated"."""
    ss = tn.steady_state(P, 22.3, 0.0, P.q0)
    ta, gain, s = np.zeros(N), np.full(N, P.q0), shift or 0.0

    def plan(room):
        base = lf.simulate_heat(P, room + s, ss["slab"], ta, gain, 22.3 + s)
        return storage.plan(P, room=room + s, screed=ss["slab"], ta=ta, gain=gain, target=22.3, prices=[0.40] * H,
                            pv_surplus_kw=[0.0] * H, cop=[4.6] * H, baseline_heat=base,
                            target_shift=None if shift is None else [s] * N)

    r = plan(22.22)                                         # planning line 22.25, edge 22.20
    assert r["status"] == "ok" and r["band_violation_kh"] == 0.0 and r["below_band_k"] == 0.0
    assert r["reserve_used_kh"] >= storage.VIOLATION_REPORT_KH
    assert "violated" not in storage.summary_line(r) and "planning reserve used" in storage.summary_line(r)
    r = plan(22.12)                                         # really below
    assert r["status"] == "band_violated" and 0.05 < r["below_band_k"] < 0.1
    assert 0 < r["band_violation_kh"] < r["below_band_k"] * H
    assert "K below it" in storage.summary_line(r)
    r = plan(22.3)
    assert r["status"] == "ok" and r["reserve_used_kh"] < storage.VIOLATION_REPORT_KH
    assert "reserve" not in storage.summary_line(r)


def test_the_page_says_how_far_below_the_band():
    from floortwin import i18n
    from floortwin.web import why
    row = {"ts": "2026-12-24T00:07:00+00:00", "C": {"source": "storage"},
           "storage": {"status": "band_violated", "heat_kw": [3.0] * H, "below_band_k": 0.067}}

    def text(lang, **sto):
        token = i18n.set_lang(lang)
        try:
            return why._plan_sentence({**row, "storage": {**row["storage"], **sto}})["text"]
        finally:
            i18n.LANG.reset(token)

    assert "bis zu 0,07 K unter dem Komfortband" in text("de") and "up to 0.07 K below the comfort band" in text("en")
    assert "0,01 K" in text("de", below_band_k=0.003)
    assert "Komfortband wird im Plan verletzt" in text("de", below_band_k=0.0)       # only an upper limit
    assert "Komfortband" not in text("de", status="ok", reserve_used_kh=0.06, below_band_k=0.0)


def test_the_evaluation_counts_only_real_violations(tmp_path):
    """Rows before 0.109.1 also say ``band_violated`` when only the planning reserve was used."""
    import json
    from floortwin import report

    def share(*plans):
        path = tmp_path / "log.jsonl"
        path.write_text("".join(json.dumps(
            {"type": "cycle", "ts": f"2026-12-24T0{i}:00:00+00:00", "status": 2, "target": 22.3, "meas": {"room": 22.3},
             "storage": {"savings_eur_per_day": 0.1, **p}}) + "\n" for i, p in enumerate(plans)), encoding="utf-8")
        return report.summarize_floortwin(*report.load_log(str(path)))["storage"]["violated_share"]

    old, ok = {"status": "band_violated"}, {"status": "ok", "below_band_k": 0.0}
    assert share(old, old) == 0.0
    assert share(old, ok, {"status": "band_violated", "below_band_k": 0.05}) == pytest.approx(0.5)


def test_convex_electricity_segments():
    segs = storage._segments(3.0, 4.0, 0.92, 8.0, 0.025)
    assert segs[0] == (3.0, 0.25)
    margins = [m for _, m in segs]
    assert margins == sorted(margins)                        # convex: marginal cost rises
    assert storage._electricity(3.0, segs) == pytest.approx(0.75)
    assert storage._electricity(5.0, segs) > 5.0 / 4.0


def test_hourly_inputs():
    now = datetime(2026, 12, 1, 10, 0, tzinfo=timezone.utc)
    config.set_option("pv_forecast_entity", "sensor.pv_fc")
    config.set_option("household_power_offset_kw", 1.0)
    states = {"sensor.pv_fc": {"state": "1", "attributes": {"watts": {
        (now + timedelta(hours=h)).isoformat(): 2000.0 for h in range(6)}}}}
    s = storage.hourly_pv_surplus_kw(states, now, 8, pv_now_kw=0.5)
    assert s[0] == 0.0 and s[1] == pytest.approx(1.0) and s[7] == 0.0
    gross = storage.hourly_pv_kw(states, now, 8, pv_now_kw=0.5)
    assert gross[0] == 0.5 and gross[1] == pytest.approx(2.0) and gross[7] == 0.0


def test_shadow_cycle_publishes_plan_and_logs(caplog):
    import logging
    config.set_option("storage_mode", "shadow")
    ha = FakeHA(BASE)
    t0 = datetime(2026, 12, 1, 9, 0, tzinfo=timezone.utc).timestamp()
    with caplog.at_level(logging.INFO, logger="floortwin"):
        ft = cycle.FloorTwin(ha)
        ft.run_cycle(t0)
        row = ft.run_cycle(t0 + 600)
    value, attrs = ha.written["sensor.floortwin_storage_plan"]
    assert attrs["storage_mode"] == "shadow" and len(attrs["heat_kw"]) == 24 and len(attrs["starts"]) == 24
    # may buy a little comfort (baseline dips below the target within the first hour)
    assert attrs["savings_eur"] >= -0.02 and value == attrs["heat_kw"][0]
    assert row["storage"]["status"] in ("ok", "band_violated") and len(row["storage"]["heat_kw"]) == 24
    assert len(row["storage"]["pv_kw"]) == 24              # 0.76.1: gross PV for the charts
    assert row["storage"]["below_band_k"] is not None and row["storage"]["reserve_used_kh"] is not None
    assert row["storage"]["band"]["low"] == pytest.approx(22.2, abs=0.02)      # 0.109.1: the limits in force
    assert "Storage plan (24h" in caplog.text
    # shadow does not change control: same outlet as without the planner
    config.set_option("storage_mode", "off")
    ha2 = FakeHA(BASE)
    ft2 = cycle.FloorTwin(ha2)
    ft2.run_cycle(t0)
    row2 = ft2.run_cycle(t0 + 600)
    assert row2["C"]["outlet"] == row["C"]["outlet"]
    assert "sensor.floortwin_storage_plan" not in ha2.written


def test_report_explains_storage_savings(tmp_path):
    from floortwin import report as rep
    import json, os
    path = os.path.join(config.DATA_DIR, cycle.LOG_FILE)
    os.makedirs(config.DATA_DIR, exist_ok=True)
    with open(path, "w") as fh:
        for k in range(10):
            fh.write(json.dumps({"type": "cycle", "ts": f"2026-12-01T0{k}:00:00+00:00", "mode": "shadow", "status": 0,
                                 "meas": {"room": 22.3}, "target": 22.3,
                                 "storage": {"status": "ok", "savings_eur_per_day": 0.10 + 0.01 * k}}) + "\n")
    res, cyc = rep.load_log(path)
    s = rep.summarize_floortwin(res, cyc)
    assert s["storage"]["plans"] == 10 and s["storage"]["mean_eur_day"] == pytest.approx(0.145)
    assert any("Estrich als Speicher" in line for line in rep.explain_floortwin(s))


def test_plan_also_during_dhw_block():
    config.set_option("storage_mode", "shadow")
    ha = FakeHA(BASE)
    t0 = datetime(2026, 12, 1, 9, 0, tzinfo=timezone.utc).timestamp()
    ft = cycle.FloorTwin(ha)
    ft.run_cycle(t0)
    ha.values.update({"binary_sensor.dhw": "on", "climate.hp": "Warmwasser"})
    ha.written.pop("sensor.floortwin_storage_plan", None)
    row = ft.run_cycle(t0 + 600)
    assert row["status"] == 2 and row["storage"]["status"] in ("ok", "band_violated")
    assert "sensor.floortwin_storage_plan" in ha.written


def test_room_above_band_from_fireplace_is_not_a_violation():
    # room 22.7 °C with a fireplace burning: above the grid band, the heat pump cannot cool
    gain = np.full(N, P.q0)
    gain[:3 * 6] += P.gfp
    r = _plan([0.30] * 6 + [0.45] * 18, room=22.7, gain=gain)
    assert r["status"] == "ok" and r["band_violation_kh"] < storage.VIOLATION_REPORT_KH
    assert r["heat_kw"][0] == 0.0                     # no heat while the room is too warm
    assert r["savings_eur"] >= -0.02


def test_first_plan_after_start_already_has_prices():
    config.set_option("storage_mode", "shadow")
    config.set_option("electricity_price_enabled", True)
    ha = FakeHA(BASE)
    t0 = datetime(2026, 12, 1, 11, 0, tzinfo=timezone.utc)
    start = t0.astimezone().replace(hour=0, minute=0, second=0, microsecond=0)
    ha.call_tibber_get_prices = lambda s, e: [{"start_time": (start + timedelta(minutes=15 * q)).isoformat(),
                                               "price": 0.30 + 0.01 * (q // 4)} for q in range(96)]
    ft = cycle.FloorTwin(ha)
    ft.observer.state.update(t=t0.timestamp() - 600, x=[22.3, 24.5, 0.0],
                             P=[[4e-4, 0, 0], [0, 0.05, 0], [0, 0, 1e-4]])
    row = ft.run_cycle(t0.timestamp())
    assert row["storage"]["prices_known_hours"] > 0


def test_smoothing_removes_zig_zag_from_small_price_differences():
    config.set_option("storage_min_pause_hours", 0)            # the smoothing alone; the pause rule calms the plan as well
    config.set_option("storage_comfort_reserve_k", 0.0)        # band-edge case without the reserve
    # owner's case of 2026-12-01: room above the band, prices differing by ~1 ct per hour
    prices = [0.38, 0.39, 0.37, 0.385, 0.375, 0.39, 0.36, 0.37, 0.365, 0.38, 0.37, 0.39] + [None] * 12
    ta, room = 6.0, 22.73

    def run(smoothing):
        config.set_option("storage_smoothing_eur_per_kw", smoothing)
        ss = tn.steady_state(P, 22.3, ta, P.q0)
        ta_a, gain = np.full(N, ta), np.full(N, P.q0)
        base = lf.simulate_heat(P, room, ss["slab"], ta_a, gain, 22.3)
        return storage.plan(P, room=room, screed=ss["slab"], ta=ta_a, gain=gain, target=22.3, prices=prices,
                            pv_surplus_kw=[0.0] * H, cop=[4.6] * H, baseline_heat=base)

    rough, smooth = run(0.0), run(0.01)
    assert rough["heat_changes_kw"] > 2 * rough["baseline_heat_changes_kw"]       # zig-zag without smoothing
    assert smooth["heat_changes_kw"] <= smooth["baseline_heat_changes_kw"] + 0.1
    assert smooth["status"] == "ok" and abs(smooth["savings_eur"]) < 0.01


def test_smoothing_keeps_real_shifts():
    config.set_option("storage_smoothing_eur_per_kw", 0.01)
    r = _plan([0.30] * 6 + [0.50] * 6 + [0.40] * 12)
    heat, base = np.array(r["heat_kw"]), np.array(r["baseline_heat_kw"])
    assert r["savings_eur"] > 0.2
    assert heat[6:12].sum() < base[6:12].sum() - 1.0


def test_unknown_prices_after_the_published_data():
    from floortwin.price import get_price_optimizer
    opt = get_price_optimizer()
    day = datetime(2026, 12, 1, 0, 0, tzinfo=timezone.utc)
    opt._price_entries = [(day + timedelta(hours=h), 0.30 + 0.01 * h) for h in range(24)]
    assert opt.get_current_price(day + timedelta(hours=23, minutes=30)) == pytest.approx(0.53)
    assert opt.get_current_price(day + timedelta(hours=24, minutes=10)) is None
    prices = storage.hourly_prices(day + timedelta(hours=12, minutes=11), 24)
    assert sum(v is not None for v in prices) == 12 and prices[12] is None
    opt._price_entries = []


def test_plan_reports_the_room_without_storage():
    r = _plan([0.30] * 6 + [0.50] * 6 + [0.40] * 12)
    base = np.array(r["baseline_room_end_of_hour"])
    assert len(base) == H and np.allclose(base, 22.3, atol=0.05)          # C holds the target
    assert np.array(r["room_end_of_hour"])[5] > base[5] + 0.02             # the plan pre-charges


def _active_cycle(monkeypatch=None, plan_result=None):
    config.set_option("storage_mode", "active")
    ha = FakeHA(BASE)
    t0 = datetime(2026, 12, 1, 9, 0, tzinfo=timezone.utc).timestamp()
    ft = cycle.FloorTwin(ha)
    if plan_result is not None:
        monkeypatch.setattr(storage, "plan", lambda *a, **k: plan_result)
    ft.run_cycle(t0)
    return ha, ft, ft.run_cycle(t0 + 600)


def test_active_storage_executes_the_planned_heat():
    ha, ft, row = _active_cycle()
    c, plan = row["C"], row["storage"]
    assert c["source"] == "storage" and row["target_offset"] == 0.0
    q = plan["heat_kw"][0]
    p = tn.TwoNodeParams()
    screed = ft.observer.x[1]
    expected = screed - float(config.OFF_MARGIN_K) if q < cycle.PLAN_OFF_KW else screed + q / p.kw
    assert c["outlet_model"] == pytest.approx(expected, abs=0.3)          # before the heat pump drive
    assert c["power_kw"] == pytest.approx(q) and "outlet_c" in c
    _, attrs = ha.written["sensor.floortwin_wp_load_forecast"]
    assert attrs["heat_source"] == "storage_plan"
    assert "sensor.floortwin_target_offset" not in ha.written              # 0.56.0: removed (always 0)


def _fake_plan(q0):
    heat = [q0] + [2.0] * 23
    return {"status": "ok", "hours": 24, "solve_ms": 1.0, "heat_kw": heat, "heat_grid_kw": heat,
            "heat_pv_kw": [0.0] * 24, "el_grid_kwh": [0.4] * 24, "el_pv_kwh": [0.0] * 24, "price": [0.3] * 24,
            "pv_surplus_kw": [0.0] * 24, "cop": [4.6] * 24, "supply": [26.0] * 24,
            "room_end_of_hour": [22.3] * 24, "screed_end_of_hour": [24.5] * 24, "baseline_heat_kw": [2.0] * 24,
            "baseline_room_end_of_hour": [22.3] * 24, "plan_cost_eur": 1.0, "baseline_cost_eur": 1.0,
            "savings_eur": 0.0, "savings_eur_per_day": 0.0, "band_violation_kh": 0.0, "heat_changes_kw": 0.0,
            "baseline_heat_changes_kw": 0.0, "band": {}, "prices_known_hours": 24}


def test_active_storage_no_heat_sends_below_the_screed(monkeypatch):
    _, ft, row = _active_cycle(monkeypatch, _fake_plan(0.0))
    c = row["C"]
    assert c["source"] == "storage" and c["off"]
    assert c["outlet_raw"] < ft.observer.x[1]


def test_active_storage_falls_back_to_c_with_offsets(monkeypatch):
    _, _, row = _active_cycle(monkeypatch, {"status": "failed", "message": "x"})
    assert row["C"]["source"] == "C" and row["target_offset"] == 0.0 and row["storage_fallback"]


def test_load_forecast_uses_the_plan_heat():
    now = datetime(2026, 12, 1, 9, 0, tzinfo=timezone.utc)
    ss = tn.steady_state(P, 22.3, 0.0, P.q0)
    ta, gain = np.full(48 * 6, 0.0), np.full(48 * 6, P.q0)
    kw = dict(p=P, room=22.3, screed=ss["slab"], ta=ta, gain=gain, target=22.3, integral_kh=0.0,
              climate_mode="heating", outdoor_hourly=[0.0] * 48)
    _, plain = lf.build({}, now, **kw)
    _, planned = lf.build({}, now, heat_plan_kw=[5.0, 0.0, 5.0], **kw)
    assert planned["heat_source"] == "storage_plan"
    assert planned["forecast_heat_th_kwh"][:3] == pytest.approx([5.0, 0.0, 5.0], abs=0.01)
    assert planned["forecast_heat_th_kwh"][10] == pytest.approx(plain["forecast_heat_th_kwh"][10], abs=0.3)


def test_status_shows_whether_the_plan_is_executed(monkeypatch):
    ha, _, row = _active_cycle()
    text, attrs = ha.written["sensor.floortwin_status"]
    assert attrs["storage_plan"] == "executed" and "Speicherplan" in text and "ungültig" not in text
    ha, _, row = _active_cycle(monkeypatch, {"status": "failed", "message": "infeasible"})
    text, attrs = ha.written["sensor.floortwin_status"]
    assert attrs["storage_plan"].startswith("not executed: solver: failed") and "ungültig" in text
    assert row["storage_fallback"].startswith("solver")


def test_charged_screed_costs_cop_later():
    # flat price, no PV: charging the screed has no price advantage, and the higher screed would
    # make the ordinary heat of the following hours cost more – the plan must not charge
    config.set_option("storage_cop_per_k", 0.025)
    r = _plan([0.40] * H)
    assert max(r["screed_end_of_hour"]) <= max(_plan([0.40] * H)["screed_end_of_hour"]) + 1e-9
    assert r["savings_eur"] == pytest.approx(0.0, abs=2e-3)
    # the reported electricity includes the effect of the screed on the COP (charged hours cost more)
    prices = [0.30] * 6 + [0.50] * 6 + [0.40] * 12
    r = _plan(prices)
    el = np.array(r["el_grid_kwh"]) + np.array(r["el_pv_kwh"])
    seg_only = np.array(r["heat_kw"]) / 4.6
    charged = np.array(r["screed_end_of_hour"]) > np.array(_plan([0.40] * H)["screed_end_of_hour"]) + 0.05
    assert charged.any() and np.all(el[charged] >= seg_only[charged] - 1e-6)


@pytest.mark.parametrize("mode,hours,expected", [("active", "", True), ("shadow", "", False),
                                                 ("active", "03:00-04:00", False)])
def test_load_forecast_uses_the_plan_only_when_it_controls(mode, hours, expected):
    config.set_option("storage_mode", "active")
    config.set_option("mode", mode)
    config.set_option("active_hours", hours)
    ha = FakeHA(BASE)
    t0 = datetime(2026, 12, 1, 9, 0, tzinfo=timezone.utc).timestamp()
    ft = cycle.FloorTwin(ha)
    ft.run_cycle(t0)
    row = ft.run_cycle(t0 + 600)
    _, attrs = ha.written["sensor.floortwin_wp_load_forecast"]
    assert row["load_forecast_from_plan"] is expected
    assert (attrs["heat_source"] == "storage_plan") is expected


def test_defrost_with_heat_wanted_keeps_the_setpoint(monkeypatch):
    # the supply falls towards clamp_min while defrosting: do not follow it (owner, 2026-12-02)
    config.set_option("storage_mode", "active")
    config.set_option("defrost_status_entity", "binary_sensor.defrost")
    ha = FakeHA(BASE)
    t0 = datetime(2026, 12, 2, 5, 0, tzinfo=timezone.utc).timestamp()
    ft = cycle.FloorTwin(ha)
    monkeypatch.setattr(storage, "plan", lambda *a, **k: _fake_plan(2.5))
    ft.run_cycle(t0)
    before = ft.state["last_calc"]
    ha.values.update({"binary_sensor.defrost": "on", "sensor.supply": 18.5})
    row = ft.run_cycle(t0 + 600)
    bs = row["blocking_setpoint"]
    assert bs["phase"] == "hold_defrost" and bs["outlet"] == pytest.approx(before)


def test_blocking_without_heat_wanted_sends_off(monkeypatch):
    config.set_option("storage_mode", "active")
    ha = FakeHA(BASE)
    t0 = datetime(2026, 12, 2, 5, 0, tzinfo=timezone.utc).timestamp()
    ft = cycle.FloorTwin(ha)
    ft.run_cycle(t0)
    monkeypatch.setattr(storage, "plan", lambda *a, **k: _fake_plan(0.0))
    ha.values.update({"binary_sensor.dhw": "on", "sensor.supply": 23.0})
    row = ft.run_cycle(t0 + 600)
    bs = row["blocking_setpoint"]
    assert bs["phase"] == "off" and bs["demand_source"] == "storage_after_dhw"
    assert bs["raw"] == pytest.approx(ft.observer.x[1] - config.OFF_MARGIN_K, abs=0.05)
    assert ha.written["sensor.floortwin_outlet"][1]["blocking"] is True
    monkeypatch.setattr(storage, "plan", lambda *a, **k: _fake_plan(2.5))
    row = ft.run_cycle(t0 + 1200)
    assert row["blocking_setpoint"]["phase"] == "gm_neutral" and row["blocking_setpoint"]["raw"] == pytest.approx(23.0)


def test_blocking_reasons_are_listed_once():
    from floortwin import blocking
    config.set_option("disinfection_status_entity", "binary_sensor.dhw")
    ha = FakeHA(dict(BASE, **{"binary_sensor.dhw": "on"}))
    assert blocking.blocking_reasons(ha, ha.get_all_states()) == ["binary_sensor.dhw"]


def test_tibber_is_asked_every_5_min_after_13_while_tomorrow_is_missing(monkeypatch):
    from floortwin import price as pmod
    opt = pmod.PriceOptimizer()
    calls = []
    start = datetime.now(timezone.utc).astimezone().replace(hour=0, minute=0, second=0, microsecond=0)

    class HA:
        def call_tibber_get_prices(self, s, e):
            calls.append(1)
            return [{"start_time": (start + timedelta(hours=h)).isoformat(), "price": 0.3} for h in range(24)]

    fake_now = [datetime.now(timezone.utc).astimezone().replace(hour=14, minute=0)]

    class DT(datetime):
        @classmethod
        def now(cls, tz=None):
            return fake_now[0].astimezone(tz) if tz else fake_now[0]

    monkeypatch.setattr(pmod, "datetime", DT)
    ha = HA()
    for k in range(12):                                  # one hour, 5-min cycles, asked twice per cycle
        fake_now[0] = fake_now[0] + timedelta(minutes=5)
        opt.refresh_prices_if_needed(ha)
        opt.refresh_prices_if_needed(ha)
    assert len(calls) == 12                              # 0.31.0: every 5 min, never twice per cycle


def test_plan_reports_the_screed_without_storage_and_band_overrides():
    r = _plan([0.30] * 6 + [0.50] * 6 + [0.40] * 12)
    assert len(r["baseline_screed_end_of_hour"]) == H
    wide = storage.plan(P, room=22.3, screed=tn.steady_state(P, 22.3, 0.0, P.q0)["slab"], ta=np.zeros(N),
                        gain=np.full(N, P.q0), target=22.3, prices=[0.30] * 6 + [0.50] * 6 + [0.40] * 12,
                        pv_surplus_kw=[0.0] * H, cop=[4.6] * H,
                        baseline_heat=lf.simulate_heat(P, 22.3, tn.steady_state(P, 22.3, 0.0, P.q0)["slab"],
                                                       np.zeros(N), np.full(N, P.q0), 22.3),
                        band={"expensive_k": 0.3, "cheap_k": 0.3})
    assert wide["band"]["low"] == pytest.approx(22.0) and wide["savings_eur"] > r["savings_eur"]


def test_plan_reports_the_expected_supply_with_and_without_storage():
    r = _plan([0.30] * 6 + [0.50] * 6 + [0.40] * 12)
    p = tn.TwoNodeParams()
    for key, heat in (("supply_expected", r["heat_kw"]), ("baseline_supply_expected", r["baseline_heat_kw"])):
        assert len(r[key]) == H
        for s, q, ts in zip(r[key], heat, r["screed_end_of_hour"] if key == "supply_expected"
                             else r["baseline_screed_end_of_hour"]):
            if q < storage.HEAT_ON_KW:
                assert s is None                                   # heat pump off: no supply
            else:
                assert s > ts - 0.5 and s == pytest.approx(ts + q / p.kw, abs=0.6)


def _mild(band, running=True):
    config.set_option("hp_min_heat_kw", 2.0)
    ta = np.full(N, 8.0)
    ss = tn.steady_state(P, 22.3, 8.0, P.q0)
    base = lf.simulate_heat(P, 22.35, ss["slab"], ta, np.full(N, P.q0), 22.3)
    prices = [0.47] * 3 + [0.45] * 4 + [0.43] * 5 + [0.47] * 3 + [0.55] * 4 + [0.47] * 5
    surplus = [0] * 4 + [0.3, 0.8, 1.2, 1.0, 0.5] + [0] * 15
    return storage.plan(P, room=22.35, screed=ss["slab"], ta=ta, gain=np.full(N, P.q0), target=22.3, prices=prices,
                        pv_surplus_kw=surplus, cop=[4.6] * H, baseline_heat=base, band=band, running_now=running)


def test_plan_heats_either_not_at_all_or_with_the_minimum_power():
    r = _mild({"start_cost": 0.0, "min_run_hours": 0})
    assert r["solver"] == "milp"
    assert all(q == 0.0 or q >= 2.0 - 1e-3 for q in r["heat_kw"])           # nothing between 0 and 2 kW


def test_start_cost_and_minimum_run_give_long_runs():
    free = _mild({"start_cost": 0.0, "min_run_hours": 0})
    calm = _mild({"start_cost": 0.15, "min_run_hours": 3})
    assert calm["plan_starts"] <= free["plan_starts"] and calm["plan_longest_run_h"] >= free["plan_longest_run_h"]
    # every run that starts inside the horizon lasts at least 3 hours
    on = [q >= storage.HEAT_ON_KW for q in calm["heat_kw"]]
    for h in range(1, H - 2):
        if on[h] and not on[h - 1]:
            assert all(on[h:h + 3])


def test_continuing_a_running_heat_pump_costs_no_start():
    r = _mild({"start_cost": 0.15, "min_run_hours": 3}, running=True)
    if r["heat_kw"][0] > 0:
        assert r["plan_starts"] == 0 or not all(q > 0 for q in r["heat_kw"])


def test_lp_fallback_when_the_milp_fails(monkeypatch):
    import scipy.optimize as so

    def boom(*a, **k):
        raise RuntimeError("no MILP")

    monkeypatch.setattr(so, "milp", boom)
    r = _mild({"start_cost": 0.15, "min_run_hours": 3})
    assert r["solver"] == "lp_fallback" and r["status"] in ("ok", "band_violated")


def test_profile_heat_limits_per_hour():
    """0.26.0: min/max heat per hour from the compressor profile replace the options."""
    lim = {"min_kw": [2.6] * 12 + [1.8] * 12, "max_kw": [3.0] * 12 + [8.0] * 12}
    config.set_option("hp_min_heat_kw", 2.0)
    ta = np.full(N, 8.0)
    ss = tn.steady_state(P, 22.3, 8.0, P.q0)
    base = lf.simulate_heat(P, 22.35, ss["slab"], ta, np.full(N, P.q0), 22.3)
    prices = [0.30] * 12 + [0.50] * 12
    r = storage.plan(P, room=22.35, screed=ss["slab"], ta=ta, gain=np.full(N, P.q0), target=22.3, prices=prices,
                     pv_surplus_kw=[0.0] * H, cop=[4.6] * H, baseline_heat=base,
                     band={"start_cost": 0.0, "min_run_hours": 0}, heat_limits=lim)
    assert r["heat_limits_source"] == "profile" and r["min_heat_kw_h"][0] == 2.6
    for h, q in enumerate(r["heat_kw"]):
        assert q == 0.0 or q >= lim["min_kw"][h] - 1e-3
        assert q <= max(lim["max_kw"][h], r["baseline_heat_kw"][h]) + 1e-3
    # a what-if minimum still overrides the profile
    r2 = storage.plan(P, room=22.35, screed=ss["slab"], ta=ta, gain=np.full(N, P.q0), target=22.3, prices=prices,
                      pv_surplus_kw=[0.0] * H, cop=[4.6] * H, baseline_heat=base,
                      band={"min_heat_kw": 1.0}, heat_limits=lim)
    assert r2["heat_limits_source"] == "option" and r2["min_heat_kw_h"][0] == 1.0


def test_warmer_hours_with_a_higher_cop_get_the_heat():
    """Flat price, the forecast warms up in the afternoon: the COP from the forecast outdoor
    temperature makes those hours cheaper, so the plan shifts heat there."""
    ss = tn.steady_state(P, 22.3, 2.0, P.q0)
    ta = np.repeat([0.0] * 8 + [8.0] * 8 + [0.0] * 8, storage.STEPS_PER_H)
    cop = [3.6] * 8 + [5.0] * 8 + [3.6] * 8
    base = lf.simulate_heat(P, 22.3, ss["slab"], ta, np.full(N, P.q0), 22.3)
    r = storage.plan(P, room=22.3, screed=ss["slab"], ta=ta, gain=np.full(N, P.q0), target=22.3,
                     prices=[0.35] * H, pv_surplus_kw=[0.0] * H, cop=cop, baseline_heat=base,
                     band={"start_cost": 0.0, "min_run_hours": 0, "smoothing": 0.0})
    warm = slice(8, 16)
    assert sum(r["heat_kw"][warm]) > sum(r["baseline_heat_kw"][warm]) + 1.0
    assert r["plan_cost_eur"] < r["baseline_cost_eur"]
    assert r["outdoor"][9] == 8.0


def test_tiny_price_band_follows_controller_c_without_pv():
    """0.45.1, owner: price offsets ±0.01 K, PV +0.4 K – the night plan must be controller C."""
    for k, v in (("price_cheap_offset_k", 0.01), ("price_expensive_offset_k", 0.01), ("pv_offset_k", 0.4)):
        config.set_option(k, v)
    for room in (22.3, 22.38):                               # also with C's own overshoot to ride on
        r = _plan([0.30] * 4 + [0.55] * 20, room=room)
        assert r["status"] == "ok" and r["track_c_hours"] == H
        assert np.allclose(r["heat_kw"], r["baseline_heat_kw"], atol=0.05)
    # PV still charges, and the stored heat still lowers the grid heat afterwards
    surplus = [0.0] * 3 + [2.0] * 4 + [0.0] * 17
    r = _plan([0.45] * H, surplus)
    heat, base = np.array(r["heat_kw"]), np.array(r["baseline_heat_kw"])
    assert np.allclose(heat[:3], base[:3], atol=0.05) and heat[3:7].sum() > base[3:7].sum() + 10
    assert heat[7:12].sum() < base[7:12].sum() - 2 and r["savings_eur"] > 1.0
    assert r["track_c_hours"] == H - 4
    # a real price band (0.1 K) keeps shifting by price as before
    config.set_option("price_cheap_offset_k", 0.1)
    config.set_option("price_expensive_offset_k", 0.1)
    assert _plan([0.30] * 4 + [0.55] * 20)["track_c_hours"] == 0


def test_intermediate_step_between_planned_hours():
    """0.54.0 (owner 2026-12-09): a jump 4 → 2 kW gets intermediate steps; small changes, starts
    and stops stay direct."""
    from floortwin.storage import step_heat
    assert step_heat(2.0, 4.0, 0.05) == (3.0, True)
    assert step_heat(2.0, 3.0, 0.05) == (2.5, True)
    assert step_heat(2.0, 2.5, 0.05) == (2.0, False)
    assert step_heat(4.0, 2.6, 0.05) == (3.3, True)
    assert step_heat(0.0, 4.0, 0.05) == (0.0, False)          # stop stays a stop
    assert step_heat(4.0, 0.0, 0.05) == (4.0, False)          # start stays a start
    assert step_heat(4.0, None, 0.05) == (4.0, False)


def test_more_smoothing_lowers_the_peak_and_the_jumps():
    """0.54.0: a jumpy price day – smoothing 0.03 (new default) gives a lower peak than 0.003."""
    assert config.DEFAULTS["storage_smoothing_eur_per_kw"] == 0.03
    prices = ([0.33] * 3 + [0.43] * 4 + [0.40] * 5) * 2          # owner's evening peak, cheaper night
    peaks = {}
    for sm in (0.003, 0.03):
        config.set_option("storage_smoothing_eur_per_kw", sm)
        r = _plan(prices, ta=-3.0)
        peaks[sm] = (max(r["heat_kw"][:24]), r["heat_changes_kw"])
    assert peaks[0.03][0] <= peaks[0.003][0] and peaks[0.03][1] < peaks[0.003][1]


def test_graduated_deviation_cost_keeps_the_plan_near_c():
    # 0.58.0 (owner 2026-12-09): with wider bands the plan swung between full power and off
    prices = [0.25] * 6 + [0.55] * 6 + [0.40] * 12
    cop = [2.6] * H                                           # frost: a shift is worth ~11 ct/kWh
    ss = tn.steady_state(P, 22.3, 0.0, P.q0)
    ta_a, gain_a = np.full(N, 0.0), np.full(N, P.q0)
    base = lf.simulate_heat(P, 22.3, ss["slab"], ta_a, gain_a, 22.3)

    def run(dev):
        return storage.plan(P, room=22.3, screed=ss["slab"], ta=ta_a, gain=gain_a, target=22.3, prices=prices,
                            pv_surplus_kw=[0.0] * H, cop=cop, baseline_heat=base,
                            band={"cheap_k": 0.3, "expensive_k": 0.3, "deviation_cost": dev})
    free, grad = run(0.0), run(0.02)
    assert free["status"] == grad["status"] == "ok"
    assert grad["deviation_cost_hours"] == H and free["deviation_cost_hours"] == 0
    assert grad["deviation_from_c_kwh"] < free["deviation_from_c_kwh"]
    q, b = np.array(grad["heat_kw"]), np.array(grad["baseline_heat_kw"])
    qf = np.array(free["heat_kw"])
    assert np.abs(q - b).max() < np.abs(qf - b).max()       # no corner solution any more
    assert 0 < grad["savings_eur"] <= free["savings_eur"]    # still shifts, saves a bit less


def test_graduated_deviation_cost_leaves_pv_hours_free():
    surplus = [0.0] * 10 + [3.0] * 4 + [0.0] * 10
    config.set_option("storage_deviation_cost_eur_per_kwh", 0.02)
    r = _plan([0.40] * H, surplus=surplus)
    assert r["deviation_cost_hours"] == H - 4


def test_heating_curve_pays_for_open_return_valves():
    """0.132.1 (owner, 31 Dec 2026): the basement valve was open all day; plan and baseline contained its heat,
    the curve did not and looked cheaper than both."""
    p = tn.TwoNodeParams(kv=0.42)
    n = np.zeros(N)
    share = np.r_[np.ones(N // 2), np.zeros(N // 2)]
    ss = tn.steady_state(p, 22.3, 0.0, p.q0)
    gain = np.full(N, p.q0)
    out = {}
    for name, v in (("open", share), ("shut", None)):
        base = lf.simulate_heat(p, 22.3, ss["slab"], n, gain, 22.3, valve=v)
        out[name] = storage.plan(p, room=22.3, screed=ss["slab"], ta=n, gain=gain, target=22.3, prices=[0.3] * H,
                                 pv_surplus_kw=[0.0] * H, cop=[4.6] * H, baseline_heat=base, valve=v)
    a, b = out["open"], out["shut"]
    assert a["curve_valve_kwh"] == pytest.approx(0.42 * 12, abs=0.02) and b["curve_valve_kwh"] == 0.0
    assert a["curve_heat_kwh"] - b["curve_heat_kwh"] == pytest.approx(0.42 * 12, abs=0.02)
    assert a["curve_heat_kw"][0] - a["curve_heat_kw"][-1] == pytest.approx(0.42, abs=2e-3)
    assert a["curve_cost_eur"] > b["curve_cost_eur"]
    assert storage.curve_heat(0.2, 0.4, 22.0, 30.0, 0.42) == 0.0          # no heating: the valve takes nothing
