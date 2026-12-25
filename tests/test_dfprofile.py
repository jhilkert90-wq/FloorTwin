"""Defrost profile: net heat and net COP of whole defrost cycles (0.28.0)."""

import pandas as pd
import pytest

from floortwin import config, dfprofile as dp, forecast, hpprofile as hp

T0 = pd.Timestamp("2026-12-01T00:00:00Z")
DFR_MIN, DFR_KW = 12, -1.0


def true_heat(f, t):
    return 0.2 + 0.085 * f + 0.004 * f * t


def calibrate_compressor():
    """Compressor profile from long steady runs (no defrost) at two temperatures."""
    from .test_hpprofile import build_events
    blocks = [(5, 0.0, 0.0, False, False)]
    for temp in (-4.0, -2.0, 2.0):
        for f in (25.0, 50.0, 75.0):
            blocks += [(80, f, temp, False, False), (5, 0.0, temp, False, False)]
    ev, end = build_events(blocks)
    st = hp.empty()
    hp.add_samples(st, hp.steady(hp.minute_frame(ev, pd.Timestamp("2026-11-27T00:00:00Z"), end)))
    st["last_ts"] = end.isoformat()
    hp.save(st)
    assert hp.fit(st)["calibrated"]


def defrost_events(blocks, t0=T0, sensor=True, rh=None):
    """``blocks``: (freq, temp, minutes between defrosts, cycles).  Heat per minute, a defrost of
    DFR_MIN minutes at DFR_KW, evaporator and countdown like the owner's NIBE."""
    ev = {k: [] for k in ("freq", "power_w", "el_w", "outdoor", "dhw", "defrost", "bt16", "cd")}
    t = t0
    for f, temp, between, n in blocks:
        for _ in range(n):
            for k in range(between):
                q = true_heat(f, temp)
                bt16 = temp + 1.0 - 0.15 * f * k / between
                ev["freq"].append((t, f)); ev["power_w"].append((t, 1000 * q)); ev["el_w"].append((t, 250 * q))
                ev["outdoor"].append((t, temp)); ev["dhw"].append((t, 0.0)); ev["defrost"].append((t, 0.0))
                ev["bt16"].append((t, bt16))
                ev["cd"].append((t, 65535.0 if bt16 > -3.0 else max(0.0, between - k)))
                t += pd.Timedelta(minutes=1)
            for k in range(DFR_MIN):
                ev["freq"].append((t, 60.0)); ev["power_w"].append((t, 1000 * DFR_KW)); ev["el_w"].append((t, 500.0))
                ev["outdoor"].append((t, temp)); ev["dhw"].append((t, 0.0)); ev["defrost"].append((t, 1.0))
                ev["bt16"].append((t, 5.0)); ev["cd"].append((t, 0.0))
                t += pd.Timedelta(minutes=1)
    if not sensor:
        ev.pop("defrost")
    return ev, t


def expected_factor(f, temp, between):
    q = true_heat(f, temp)
    return (between * q + DFR_MIN * DFR_KW) / ((between + DFR_MIN) * q)


def learn(blocks, sensor=True, humidity=None):
    ev, end = defrost_events(blocks, sensor=sensor)
    df = dp.minute_frame(ev, T0, end, humidity)
    res = dp.cycles(df, T0, end)
    st = dp.empty()
    dp.add_cycles(st, res["cycles"])
    st["events"], st["cd_starts"] = res["events"], res["cd_starts"]
    st["last_ts"] = end.isoformat()
    dp.save(st)
    return st, res


def test_net_factor_and_cop_per_frequency():
    calibrate_compressor()
    st, res = learn([(25.0, -2.0, 75, 6), (75.0, -2.0, 30, 6)])
    assert len(res["cycles"]) == 10       # the first defrost opens the first cycle, the last has no end yet
    assert dp.net_factor(25.0, -2.0, None, st) == pytest.approx(expected_factor(25.0, -2.0, 75), abs=0.03)
    assert dp.net_factor(75.0, -2.0, None, st) == pytest.approx(expected_factor(75.0, -2.0, 30), abs=0.03)
    assert dp.net_factor(25.0, 9.0, None, st) == 1.0                    # no frost
    cop_lo, cop_hi = dp.net_cop(25.0, -2.0, None, st), dp.net_cop(75.0, -2.0, None, st)
    assert cop_lo < 3.4 and cop_hi < 3.4                                # COP 4 while running, defrosts counted
    rows = dp.summary(st)["rows"]
    assert {r["freq_hz"] for r in rows} == {20, 70} and all(r["net_factor"] < 1 for r in rows)


def test_net_limits_and_gross_for_net():
    calibrate_compressor()
    st, _ = learn([(25.0, -2.0, 75, 6), (75.0, -2.0, 30, 6)])
    gross = {"min_kw": [true_heat(25.0, -2.0), true_heat(25.0, 9.0)],
             "max_kw": [true_heat(77.0, -2.0), true_heat(77.0, 9.0)], "f_high_hz": 77.0, "f_min_hz": [25.0, 25.0]}
    lim = dp.net_limits([-2.0, 9.0], [None, None], gross)
    assert lim["max_kw"][0] == pytest.approx(gross["max_kw"][0] * expected_factor(75.0, -2.0, 30), rel=0.06)
    assert lim["min_kw"][0] < gross["min_kw"][0] and lim["max_kw"][1] == pytest.approx(gross["max_kw"][1])
    g = dp.gross_for_net(3.5, -2.0, None, st)
    assert g["factor"] is not None and g["gross_kw"] > 3.5 * 1.2
    assert dp.gross_for_net(3.5, 9.0, None, st)["gross_kw"] == 3.5          # no frost: unchanged


def test_humidity_class_is_preferred():
    calibrate_compressor()
    T1 = T0
    hum = [(T1, 97.0)]
    ev_wet, end = defrost_events([(25.0, -2.0, 40, 14)])              # ≥ POOL_WEIGHT cycles each (0.55.1)
    ev_dry, end2 = defrost_events([(25.0, -2.0, 90, 14)], t0=end + pd.Timedelta(hours=13))
    hum.append((end + pd.Timedelta(hours=12), 70.0))
    ev = {k: ev_wet[k] + ev_dry[k] for k in ev_wet}
    df = dp.minute_frame(ev, T0, end2, hum)
    res = dp.cycles(df, T0, end2)
    st = dp.empty()
    dp.add_cycles(st, res["cycles"])
    wet, dry = dp.net_factor(25.0, -2.0, 97.0, st), dp.net_factor(25.0, -2.0, 70.0, st)
    assert wet == pytest.approx(expected_factor(25.0, -2.0, 40), abs=0.03)
    assert dry == pytest.approx(expected_factor(25.0, -2.0, 90), abs=0.03)
    assert dp.net_factor(25.0, -2.0, None, st) is not None              # unknown humidity: all classes


def test_defrost_found_without_a_sensor():
    calibrate_compressor()
    st, res = learn([(50.0, -2.0, 60, 5)], sensor=False)
    assert len(res["cycles"]) == 3
    assert dp.net_factor(50.0, -2.0, None, st) == pytest.approx(expected_factor(50.0, -2.0, 60), abs=0.04)


def test_thresholds_from_evaporator_and_countdown():
    st, res = learn([(25.0, -2.0, 75, 4), (75.0, -2.0, 30, 4)])
    th = dp.thresholds(st)
    assert th["defrosts"] == 7 and th["countdown_starts"] >= 6           # the last defrost has no end yet
    assert -3.5 < th["countdown_below_c"] <= -3.0
    assert th["early_defrosts"] == 0 and th["defrost_minutes"] == DFR_MIN
    # an early defrost: countdown still at 20 when it starts
    ev, end = defrost_events([(75.0, -2.0, 30, 3)])
    ev["cd"] = [(t, 20.0 if v == 1.0 else v) for (t, v) in ev["cd"]]
    res = dp.cycles(dp.minute_frame(ev, T0, end), T0, end)
    assert any(e["early"] for e in res["events"])


def test_live_countdown():
    config.set_option("hp_time_to_defrost_entity", "sensor.cd")
    config.set_option("hp_evaporator_temperature_entity", "sensor.bt16")
    live = dp.live({"sensor.cd": {"state": "25"}, "sensor.bt16": {"state": "-7.5"}})
    assert live == {"evaporator_c": -7.5, "countdown_running": True, "minutes_to_defrost": 25.0}
    live = dp.live({"sensor.cd": {"state": "65535"}, "sensor.bt16": {"state": "1.0"}})
    assert not live["countdown_running"] and live["minutes_to_defrost"] is None


class HistoryHA:
    def __init__(self, ev, ids, humidity=None):
        self.ev, self.ids, self.humidity, self.calls = ev, ids, humidity or [], 0

    def get_history_bulk(self, entity_ids, start, end=None, timeout=120):
        self.calls += 1
        s, e = pd.Timestamp(start), pd.Timestamp(end)
        return [[{"entity_id": eid, "state": str(v), "last_changed": t.isoformat()}
                 for t, v in self.ev[key] if s <= t <= e] for key, eid in self.ids.items() if eid in entity_ids]

    def get_attribute_history(self, entity_id, attribute, start, end=None, timeout=120):
        return [(t.isoformat(), v) for t, v in self.humidity]


def test_update_from_history_once_then_incrementally():
    calibrate_compressor()
    ids = {"freq": "sensor.cpr_hz", "power_w": "sensor.pth", "el_w": "sensor.el", "outdoor": "sensor.outdoor",
           "dhw": "binary_sensor.dhw", "defrost": "binary_sensor.defrost", "bt16": "sensor.bt16", "cd": "sensor.cd"}
    for opt, eid in (("hp_compressor_frequency_entity", "sensor.cpr_hz"), ("power_consumption_entity", "sensor.el"),
                     ("hp_evaporator_temperature_entity", "sensor.bt16"), ("hp_time_to_defrost_entity", "sensor.cd"),
                     ("openweathermap_temp_entity", "weather.home"), ("two_node_fit_window_days", 3)):
        config.set_option(opt, eid)
    ev, end = defrost_events([(25.0, -2.0, 75, 8), (75.0, -2.0, 30, 8)], t0=end_minus(3))
    ha = HistoryHA(ev, ids, humidity=[(end_minus(3), 96.0)])
    info = dp.update(ha, now=(end + pd.Timedelta(minutes=10)).to_pydatetime())
    assert info["status"] == "ok" and info["cycles_added"] >= 14
    st = dp.load()
    assert all(k.endswith("|wet") for k in st["bins"])                 # humidity from the weather entity
    info2 = dp.update(ha, now=(end + pd.Timedelta(minutes=40)).to_pydatetime())
    assert info2["cycles_added"] == 0
    assert dp.summary()["calibrated"]


def _old_store(tmp_path, monkeypatch):
    """A store from before 0.111.2: all cycles in the bins, but only the last 3 defrosts."""
    calibrate_compressor()
    ids = {"freq": "sensor.cpr_hz", "power_w": "sensor.pth", "el_w": "sensor.el", "outdoor": "sensor.outdoor",
           "dhw": "binary_sensor.dhw", "defrost": "binary_sensor.defrost", "bt16": "sensor.bt16", "cd": "sensor.cd"}
    for opt, eid in (("hp_compressor_frequency_entity", "sensor.cpr_hz"), ("power_consumption_entity", "sensor.el"),
                     ("hp_evaporator_temperature_entity", "sensor.bt16"), ("hp_time_to_defrost_entity", "sensor.cd"),
                     ("two_node_fit_window_days", 3)):
        config.set_option(opt, eid)
    monkeypatch.setattr(dp, "_path", lambda: str(tmp_path / "defrost_profile.json"))
    ev, end = defrost_events([(25.0, -2.0, 75, 8), (75.0, -2.0, 30, 8)], t0=end_minus(3))
    ha, now = HistoryHA(ev, ids), (end + pd.Timedelta(minutes=10)).to_pydatetime()
    dp.update(ha, now=now)
    full = dp.load()
    old = {k: v for k, v in full.items() if k not in ("events_full", "defrosts")}
    dp.save(dict(old, events=full["events"][-3:], cd_starts=full["cd_starts"][-3:]))
    return ha, now, full


def test_older_defrosts_are_added_once_and_the_bins_stay(tmp_path, monkeypatch):
    """0.111.2, owner 2026-12-25: all defrosts are stored, not only the last 400."""
    ha, now, full = _old_store(tmp_path, monkeypatch)
    assert len(full["events"]) >= 14 and full["events_full"] and full["defrosts"] == len(full["events"])
    assert not dp.thresholds()["events_full"] and dp.thresholds()["defrosts"] == 3
    info = dp.add_old_events(ha, now=now)
    st = dp.load()
    assert info["status"] == "ok" and st["events"] == full["events"] and st["cd_starts"] == full["cd_starts"]
    assert st["bins"] == full["bins"] and st["cycles"] == full["cycles"] and st["last_ts"] == full["last_ts"]
    assert st["defrosts"] == full["defrosts"] and st["events_full"]
    calls = ha.calls
    assert dp.add_old_events(ha, now=now)["status"] == "skipped" and ha.calls == calls


def test_a_failed_fetch_leaves_the_store_and_is_tried_again(tmp_path, monkeypatch):
    ha, now, full = _old_store(tmp_path, monkeypatch)
    before = dp.load()
    monkeypatch.setattr(ha, "get_history_bulk", lambda *a, **k: None)
    assert dp.add_old_events(ha, now=now)["status"] == "error" and dp.load() == before
    ran = []
    monkeypatch.setattr(dp, "add_old_events", lambda h: ran.append("old"))
    monkeypatch.setattr(dp, "update", lambda *a, **k: ran.append("update"))
    monkeypatch.setattr(dp, "_LAST_TRY", None)
    monkeypatch.setattr(dp, "_THREAD", None)
    assert dp.maybe_backfill(ha)
    dp._THREAD.join(5)
    assert ran == ["old"]
    dp.save(dict(before, events_full=True))
    monkeypatch.setattr(dp, "_LAST_TRY", None)
    assert not dp.maybe_backfill(ha)


def test_the_limit_counts_per_frequency_and_temperature(tmp_path, monkeypatch):
    rows = [{"t": i, "f": 25.0, "at": -1.0} for i in range(dp.MAX_PER_CLASS + 50)]
    rare = [{"t": -2, "f": 75.0, "at": -9.0}, {"t": -1, "f": None, "at": -9.0}]
    kept = dp.keep_per_class(rare + rows)
    assert kept[:2] == rare and len(kept) == dp.MAX_PER_CLASS + 2
    assert kept[2]["t"] == 50 and kept[-1] == rows[-1]                 # the newest stay, in order
    # the total goes on counting beyond the limit
    ha, now, full = _old_store(tmp_path, monkeypatch)
    monkeypatch.setattr(dp, "MAX_PER_CLASS", 2)
    dp.add_old_events(ha, now=now)
    th = dp.thresholds()
    assert th["defrosts"] == full["defrosts"] and th["defrosts_stored"] == 4 and th["max_per_class"] == 2


def end_minus(hours):
    return pd.Timestamp("2026-12-03T00:00:00Z") - pd.Timedelta(hours=hours * 24 / 3 * 0.5)


def test_not_configured_for_ground_source():
    config.set_option("hp_compressor_frequency_entity", "sensor.cpr_hz")
    assert dp.configured()
    config.set_option("hp_source_temperature_entity", "sensor.brine")
    assert not dp.configured()
    assert dp.update(object())["status"] == "skipped"


def test_reset_frequencies_keeps_the_fit():
    calibrate_compressor()
    before = hp.load()
    assert before["hist"] and hp.heat_limits([0.0]) is not None
    hp.reset_frequencies()
    st = hp.load()
    assert st["hist"] == {} and st["bins"] == before["bins"] and st["freq_reset_at"]
    assert hp.fit(st)["calibrated"] and hp.heat_limits([0.0]) is None   # options until new data


def test_humidity_forecast_is_cached():
    from datetime import datetime, timezone

    from .fake_ha import FakeHA
    now = datetime(2026, 12, 3, 5, 0, tzinfo=timezone.utc)
    ha = FakeHA()
    ha.get_hourly_forecast_points = lambda e, n: [(now.timestamp() + 3600 * k, -2.0) for k in range(30)]
    ha.get_hourly_forecast_humidity = lambda e, n: [(now.timestamp() + 3600 * k, 90.0 + k) for k in range(30)]
    config.set_option("openweathermap_temp_entity", "weather.home")
    forecast.outdoor_hourly(ha, 3, -2.0, now)
    assert forecast.humidity_hourly(2, now) == pytest.approx([90.0, 91.0, 92.0])


def test_cycle_plans_net_heat_and_drives_the_gross_heat():
    from datetime import datetime, timezone

    from floortwin import cycle

    from .fake_ha import BASE, FakeHA
    calibrate_compressor()
    learn([(25.0, 0.0, 75, 6), (50.0, 0.0, 60, 6), (75.0, 0.0, 30, 6)])
    config.set_option("storage_mode", "active")
    config.set_option("hp_compressor_frequency_entity", "sensor.cpr_hz")
    t0 = datetime(2026, 12, 1, 9, 0, tzinfo=timezone.utc).timestamp()
    ha = FakeHA(BASE)
    ft = cycle.FloorTwin(ha)
    ft.run_cycle(t0)
    row = ft.run_cycle(t0 + 600)
    s = row["storage"]
    assert s["heat_limits_source"] == "profile+defrost"
    # 0.72.0: the frequency each plan hour needs, from the gross heat (net / defrost factor)
    hz = s["freq_hz"]
    assert len(hz) == len(s["heat_kw"]) and ha.written["sensor.floortwin_storage_plan"][1]["freq_hz"] == hz
    assert all((f is None) == (q < cycle.PLAN_OFF_KW) for f, q in zip(hz, s["heat_kw"]))
    assert all(isinstance(f, int) and 20 <= f <= config.HP_FREQ_LIMIT_MAX_HZ for f in hz if f is not None)
    assert s["defrost_factor_max_h"][0] < 0.9
    # 0.32.1: the chart shows the planner's net maximum next to the compressor's gross maximum
    assert s["max_heat_kw_h"][0] < s["gross_max_heat_kw_h"][0]
    c = row["C"] or {}
    assert c["source"] == "storage" and not c["off"]
    assert c["power_kw"] > c["plan_net_kw"] and c["defrost_factor"] < 1     # more heat while running
    config.set_option("storage_defrost_net_heat", False)
    row = ft.run_cycle(t0 + 1200)
    assert row["storage"]["heat_limits_source"] == "profile"


def _bin(w, heat, el, steady=None):
    b = {k: 0.0 for k in dp.SUMS}
    b.update(w=w, n=w, minutes=60.0 * w, run_min=55.0 * w, dfr_min=5.0 * w, heat_kwh=heat * w,
             el_kwh=el * w, el_minutes=60.0 * w)
    return b


def test_thin_humidity_bin_is_pooled_with_all_classes():
    """0.55.1, owner export 09.12.: 20 Hz −2 °C wet, 5 cycles, net COP 2.68 against 3.3 over all
    classes – the single thin bin set the plan's price."""
    st = dp.empty()
    st["bins"] = {"20|-2|wet": _bin(5.0, 2.68, 1.0), "20|-2|na": _bin(42.0, 3.3, 1.0)}
    cop = dp.net_cop(25.0, -1.0, 96.0, st)
    assert 2.9 < cop < 3.3                                     # weighted 5 : 7 → ≈ 3.04
    assert cop == pytest.approx((5 * 2.68 + 7 * 3.3) / 12, abs=0.01)
    st["bins"]["20|-2|wet"] = _bin(20.0, 2.68, 1.0)            # well filled: as measured
    assert dp.net_cop(25.0, -1.0, 96.0, st) == pytest.approx(2.68, abs=0.01)


def test_cop_has_no_step_at_the_temperature_bin_edge():
    """0.62.0, owner 2026-12-11: the plan's COP jumped by 0.5 at 2.0 °C (bins 0–2 / 2–4 °C)."""
    st = dp.empty()
    st["bins"] = {"20|0|na": _bin(40.0, 3.6, 1.0), "20|2|na": _bin(40.0, 4.2, 1.0)}
    c = [dp.net_cop(25.0, t, None, st) for t in (1.0, 1.9, 2.0, 2.1, 3.0)]
    assert c[0] == pytest.approx(3.6, abs=0.01) and c[-1] == pytest.approx(4.2, abs=0.01)
    assert all(b >= a - 1e-9 for a, b in zip(c, c[1:]))                 # monotone between the centres
    assert abs(c[2] - c[1]) < 0.02 * c[1] and abs(c[3] - c[2]) < 0.02 * c[2]
    assert c[2] == pytest.approx(3.9, abs=0.02)                            # midway between the centres


def test_outermost_bin_and_missing_neighbour_are_used_alone():
    st = dp.empty()
    st["bins"] = {"20|0|na": _bin(40.0, 3.6, 1.0)}
    for t in (0.2, 1.0, 1.8):
        assert dp.net_cop(25.0, t, None, st) == pytest.approx(3.6, abs=0.01)


def test_humidity_classes_blend_between_their_centres():
    """0.62.0: classes 90 / 96 % (owner: winter forecast 93–99 %), linear between 93 and 98 %."""
    assert dp.rh_class(89.0) == "dry" and dp.rh_class(93.0) == "humid" and dp.rh_class(97.0) == "wet"
    st = dp.empty()
    st["bins"] = {"20|0|humid": _bin(20.0, 3.5, 1.0), "20|0|wet": _bin(20.0, 3.0, 1.0)}
    assert dp.net_cop(25.0, 1.0, 93.0, st) == pytest.approx(3.5, abs=0.01)
    assert dp.net_cop(25.0, 1.0, 98.0, st) == pytest.approx(3.0, abs=0.01)
    mid = dp.net_cop(25.0, 1.0, 95.5, st)
    assert 3.0 < mid < 3.5
    assert dp.net_cop(25.0, 1.0, 94.0, st) > mid > dp.net_cop(25.0, 1.0, 97.0, st)


def test_old_store_class_bins_are_merged_into_na(tmp_path, monkeypatch):
    import json
    old = dp.empty()
    old["version"] = 1
    old["bins"] = {"20|0|wet": _bin(3.0, 3.0, 1.0), "20|0|dry": _bin(2.0, 3.5, 1.0), "20|0|na": _bin(5.0, 3.3, 1.0),
                   "30|2|humid": _bin(4.0, 4.0, 1.0)}
    path = tmp_path / "defrost_profile.json"
    path.write_text(json.dumps(old))
    monkeypatch.setattr(dp, "_path", lambda: str(path))
    st = dp.load()
    assert st["version"] == dp.VERSION and set(st["bins"]) == {"20|0|na", "30|2|na"}
    assert st["bins"]["20|0|na"]["w"] == pytest.approx(10.0)
    assert st["bins"]["20|0|na"]["heat_kwh"] == pytest.approx(3 * 3.0 + 2 * 3.5 + 5 * 3.3)


def test_cycle_parts_give_the_heating_phase_cop_and_the_breakdown():
    """0.73.0, owner 2026-12-11: "why COP 3.3 and not 4.9 as in the heating phase without defrost"."""
    st, res = learn([(25.0, -2.0, 75, 6)])
    c = res["cycles"][0]
    assert c["run_minutes"] == 75 - hp.DEFROST_AFTER_MIN                    # recovery left out
    assert c["run_heat_kwh"] / c["run_el_kwh"] == pytest.approx(4.0)           # el = heat / 4 while heating
    assert c["dfr_heat_kwh"] == pytest.approx(DFR_KW * DFR_MIN / 60.0)
    assert c["dfr_el_kwh"] == pytest.approx(0.5 * DFR_MIN / 60.0)
    br = dp.cop_breakdown(25.0, -2.0, None, st)
    assert br["steady_cop"] == pytest.approx(4.0, abs=0.01) and br["frost"]
    assert br["cycle_cop"] == pytest.approx(dp.net_cop(25.0, -2.0, None, st), rel=1e-6) and br["cycle_cop"] < 3.4
    assert br["cycle_cop"] == pytest.approx(br["steady_cop"] * br["heat_factor"] / br["el_factor"], rel=1e-9)
    assert br["heat_factor"] == pytest.approx(expected_factor(25.0, -2.0, 75), abs=0.01)
    el_h = 0.25 * true_heat(25.0, -2.0)
    assert br["el_factor"] == pytest.approx((75 * el_h + DFR_MIN * 0.5) / ((75 + DFR_MIN) * el_h), abs=0.01)
    assert br["defrost_min"] == pytest.approx(DFR_MIN) and br["cycle_min"] == pytest.approx(75 + DFR_MIN)
    assert br["defrost_heat_kwh"] == pytest.approx(-0.2) and br["defrost_el_kwh"] == pytest.approx(0.1, abs=0.01)
    assert dp.summary(st)["rows"][0]["steady_cop"] == pytest.approx(4.0, abs=0.01)
    assert dp.cop_breakdown(25.0, 12.0, None, dp.empty()) is None


def test_v2_store_keeps_its_bins_and_is_relearned_once(tmp_path, monkeypatch):
    import json
    old = dp.empty()
    old["version"] = 2
    old["last_ts"] = "2026-12-10T00:00:00+00:00"
    b = _bin(5.0, 3.3, 1.0)
    for k in ("run_minutes", "run_heat_kwh", "run_el_kwh", "dfr_heat_kwh", "dfr_el_kwh", "dfr_el_minutes"):
        b.pop(k)
    old["bins"] = {"20|0|na": b}
    path = tmp_path / "defrost_profile.json"
    path.write_text(json.dumps(old))
    monkeypatch.setattr(dp, "_path", lambda: str(path))
    st = dp.load()
    assert st["version"] == dp.VERSION and st["relearn"] and st["bins"]["20|0|na"]["run_el_kwh"] == 0.0
    assert dp.net_cop(25.0, 1.0, None, st) == pytest.approx(3.3, abs=0.01)    # still usable meanwhile
    assert dp.cop_breakdown(25.0, 1.0, None, st) is None                          # no heating-phase data yet
    config.set_option("hp_compressor_frequency_entity", "sensor.cpr_hz")
    calls = []
    monkeypatch.setattr(dp, "update", lambda ha, **kw: calls.append(kw))
    monkeypatch.setattr(dp, "_LAST_TRY", None)
    monkeypatch.setattr(dp, "_THREAD", None)
    assert dp.maybe_backfill(object())
    dp._THREAD.join(5)
    assert calls == [{"since": None, "reset": True}]


def test_v3_store_is_relearned_from_the_import_start(tmp_path, monkeypatch):
    """0.73.1: the 0.73.0 relearn read only the fit window; a v3 store is learned again from the
    start of the applied history import (or its oldest event without one)."""
    import json
    from datetime import datetime, timezone
    from floortwin import influx_import
    old = dp.empty()
    old["version"] = 3
    old["last_ts"] = "2026-12-12T05:00:00+00:00"
    old["events"] = [{"t": "2026-10-13T04:00:00+00:00"}, {"t": "2026-12-11T04:00:00+00:00"}]
    old["last_run"] = {"from": "2026-10-13T05:00:00+00:00"}
    old["bins"] = {"20|0|na": _bin(5.0, 3.3, 1.0)}
    path = tmp_path / "defrost_profile.json"
    path.write_text(json.dumps(old))
    monkeypatch.setattr(dp, "_path", lambda: str(path))
    st = dp.load()
    assert st["version"] == dp.VERSION == 4 and st["relearn"] and st["bins"] == old["bins"]
    monkeypatch.setattr(influx_import, "load_manifest", lambda: None)
    assert dp.relearn_since(st) == datetime(2026, 10, 13, 4, tzinfo=timezone.utc)
    monkeypatch.setattr(influx_import, "load_manifest", lambda: {"from": 1774742400.0})
    assert dp.relearn_since(st) == datetime(2026, 3, 29, tzinfo=timezone.utc)
    assert dp.relearn_since(dp.empty()) == datetime(2026, 3, 29, tzinfo=timezone.utc)
    monkeypatch.setattr(influx_import, "load_manifest", lambda: {"from": "garbage"})
    assert dp.relearn_since(dp.empty()) is None
    monkeypatch.setattr(influx_import, "load_manifest", lambda: {"from": 1774742400.0})
    config.set_option("hp_compressor_frequency_entity", "sensor.cpr_hz")
    calls = []
    monkeypatch.setattr(dp, "update", lambda ha, **kw: calls.append(kw))
    monkeypatch.setattr(dp, "_LAST_TRY", None)
    monkeypatch.setattr(dp, "_THREAD", None)
    assert dp.maybe_backfill(object())
    dp._THREAD.join(5)
    assert calls == [{"since": datetime(2026, 3, 29, tzinfo=timezone.utc), "reset": True}]
