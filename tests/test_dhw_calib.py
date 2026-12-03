"""Hot water 0.34.0: calibration from the history, learned tank cooling, extra charge, start modelling."""

import os
from datetime import datetime, timedelta, timezone

import pytest

from floortwin import config, dhw, dhw_calib, fit

from .test_dhw import _cands, _plan, _t


@pytest.fixture(autouse=True)
def dhw_options():
    config.set_option("dhw_plan_enabled", True)
    config.set_option("dhw_load_temp_entity", "sensor.bt6")
    config.set_option("dhw_top_temp_entity", "sensor.bt7")
    config.set_option("dhw_window_start", "06:00")
    config.set_option("dhw_window_end", "18:00")
    config.set_option("power_consumption_entity", "sensor.pel")


def _history(days=4, t0=None):
    """Hourly sensor rows; one 1 h charge per day at 10:00 local (heat 5 kW, el 1.6 kW)."""
    t0 = t0 or _t(0, day=1)
    ev = {"dhw": [], "load": [], "top": [], "heat_w": [], "el_w": [], "outdoor": []}
    load, top = 45.0, 50.0
    for h in range(days * 24):
        t = t0 + h * 3600.0
        hour = datetime.fromtimestamp(t).hour
        charging = hour == 10
        ev["dhw"].append((t, 1.0 if charging else 0.0))
        ev["heat_w"].append((t, 5000.0 if charging else 0.0))
        ev["el_w"].append((t, 1600.0 if charging else 0.0))
        ev["outdoor"].append((t, 2.0))
        if hour == 11:
            load, top = 46.0, 50.0                      # after the charge
        ev["load"].append((t, load))
        ev["top"].append((t, top))
        load -= 0.5
        top -= 0.3 if 18 <= hour <= 21 else 0.1        # tapping in the evening
    return t0, ev


def test_evaluate_finds_charges_and_cooling_per_hour():
    t0, ev = _history()
    res = dhw_calib.evaluate(ev, t0, t0 + 4 * 86400)
    ch = res["charges"]
    assert len(ch) == 4 and all(c["source"] == "history" for c in ch)
    assert ch[0]["hours"] == pytest.approx(1.0) and ch[0]["heat_kwh"] == pytest.approx(5.0, abs=0.01)
    assert ch[0]["el_kwh"] == pytest.approx(1.6, abs=0.01) and ch[0]["ta"] == 2.0
    top = res["drop"]["top"]
    assert top[19] == pytest.approx(0.3, abs=1e-3) and top[3] == pytest.approx(0.1, abs=1e-3)
    assert res["drop"]["load"][3] == pytest.approx(0.5, abs=1e-3)
    assert res["drop"]["top_samples"] >= 3


def test_merge_takes_the_result_over_and_keeps_newer_charges():
    t0, ev = _history()
    res = dhw_calib.evaluate(ev, t0, t0 + 4 * 86400)
    until = datetime.fromtimestamp(t0 + 4 * 86400, tz=timezone.utc)
    dhw_calib._write({"status": "ok", "at": until.isoformat(), "until": until.isoformat(), "days": 30, **res})
    st = {"charges": [{"start": t0 - 86400}, {"start": t0 + 5 * 86400, "heat_kwh": 4.0}]}
    info = dhw_calib.merge(st)
    assert info["charges"] == 4 and info["samples"]["top"] >= 3
    assert len(st["charges"]) == 5 and st["charges"][-1]["heat_kwh"] == 4.0   # booked meanwhile: kept
    assert "top_samples" not in st["drop"] and st["calib"]["at"] == until.isoformat()
    assert dhw_calib.merge(st) is None                                        # file taken over once
    dhw_calib._write({"status": "error", "reason": "history request failed"})
    dhw_calib.merge(st)
    assert st["calib"]["at"] == until.isoformat() and st["calib"]["last_error"]["status"] == "error"


def test_due_never_nightly_and_button():
    now = datetime(2026, 12, 3, 12, 0).astimezone()
    assert dhw_calib.due({}, now)                                             # never calibrated
    st = {"calib": {"at": now.replace(hour=4).isoformat()}}
    assert not dhw_calib.due(st, now)
    assert dhw_calib.due({"calib": {"at": (now - timedelta(days=1)).isoformat()}}, now)   # after 03:40
    assert not dhw_calib.due({"calib": {"at": (now - timedelta(days=1)).isoformat()}}, now.replace(hour=3))
    dhw_calib.request()
    assert dhw_calib.requested() and dhw_calib.due(st, now)
    assert os.path.exists(os.path.join(fit.data_dir(), dhw_calib.FLAG_FILE))


def test_calibrate_reads_the_history_in_day_chunks_and_writes_the_result():
    calls = []

    class HA:
        def get_history_bulk(self, ids, start, end, timeout=0):
            calls.append((start, end))
            return []

    out = dhw_calib.calibrate(HA(), now=datetime(2026, 12, 3, 12, tzinfo=timezone.utc))
    assert out["status"] == "ok" and len(calls) == dhw_calib.CALIB_DAYS
    st = {}
    assert dhw_calib.merge(st)["status"] == "ok" and st["calib"]["at"]


def test_online_cooling_prediction_and_crossing():
    st = {}
    t = _t(12)
    dhw.learn_drop(st, t, 40.0, 46.0, False)
    dhw.learn_drop(st, t + 900, 39.9, 45.8, False)                            # 0.8 K/h at the top
    assert st["drop"]["top"][12] == pytest.approx(0.8)
    assert dhw.predict(st, "top", 45.8, t, 2.0) == pytest.approx(45.8 - 1.6)  # unknown hours use the median
    before = list(st["drop"]["top"])  # unknown hours use the median
    assert dhw.cross_h(st, 44.9, t, 43.0, 6.0) == pytest.approx(2.5)
    assert dhw.cross_h(st, 44.9, t, 43.0, 2.0) is None
    assert dhw.cross_h(st, 42.0, t, 43.0, 2.0) == 0.0
    dhw.learn_drop(st, t + 1800, 45.0, 52.0, True)                            # charging: not learned
    dhw.learn_drop(st, t + 2700, 45.0, 52.0, False)
    assert st["drop"]["top"] == pytest.approx(before)


def test_extra_charge_is_predicted_and_planned_only_after_the_crossing_inside_the_window():
    st = {"days": {"2026-12-03": {"charges": 1, "mandatory_done": True, "extra_done": False}},
          "drop": {"top": [1.0] * 24, "load": [0.5] * 24}}
    now = _t(12)
    d = dhw.demand(st, now, 40.0, 45.9)                                       # below 43 °C in 3 h
    assert d["kind"] == "extra" and d["reason"] == "extra_predicted" and d["extra_from_h"] == pytest.approx(3.0)
    prep = dhw.prepare(st, now, d, [0.0] * 24, 24, False, 40.0)
    starts = [c["start_h"] for c in prep["candidates"]]
    assert starts[0] == pytest.approx(3.0)
    assert all(s + c["duration_h"] <= 6.0 + 1e-6 for s, c in zip(starts, prep["candidates"]))   # ends by 18:00
    assert prep["candidates"][1]["heat_kwh"] > prep["candidates"][0]["heat_kwh"]  # the load sensor cools further
    assert dhw.demand(st, _t(16), 40.0, 46.0)["kind"] is None                   # crossing after the window end
    assert dhw.demand({}, now, 40.0, 46.0)["kind"] == "mandatory"               # mandatory first


def test_manual_charge_outside_the_window_counts_as_the_mandatory_one():
    st = {}
    dhw.track(st, _t(4), True, 36.0, 0.0)
    dhw.track(st, _t(5), False, 46.0, 0.0)
    ds = st["days"]["2026-12-03"]
    assert ds["mandatory_done"] and ds["charges"] == 1
    assert dhw.demand(st, _t(9), 36.0, 50.0)["kind"] is None


def test_storage_plan_counts_a_charge_from_standstill_as_a_start():
    H = 24
    idle = _plan([0.30] * H, _cands(H, [0]), outdoor=15.0, running_now=False)  # heat pump idle now
    assert idle["dhw_start_h"] == 0 and idle["dhw_from_standstill"]
    assert idle["heat_kw"][0] <= 0.05 and idle["heat_kw"][1] > 0.5               # floor continues: no 2nd start
    assert sum(idle["heat_kw"]) > 0
    running = _plan([0.30] * H, _cands(H, [0]), outdoor=15.0, running_now=True)
    assert not running["dhw_from_standstill"]
    later = _plan([0.30] * H, _cands(H, [6]), outdoor=-8.0)                    # floor runs right before it
    assert later["dhw_start_h"] == 6 and not later["dhw_from_standstill"]


def test_dashboard_text_extra_predicted_cooling_and_standstill():
    pytest.importorskip("streamlit")
    from floortwin.dashboard.app import dhw_text
    d = {"status": "planned", "reason": "extra_predicted", "extra_from_h": 2.5, "planned_start": "2026-12-03T15:00+01:00",
         "source": "storage_plan", "heat_kwh": 2.0, "duration_h": 0.4, "el_kwh": 0.6, "load_temp": 40.0,
         "top_temp": 45.0, "window_start": "2026-12-03T06:00+01:00", "window_end": "2026-12-03T18:00+01:00",
         "charges_today": 1, "rate_kw": 5.0, "cop": 3.1, "volume_l": 400, "charges_learned": 12, "from_data": True,
         "from_standstill": True, "cooling_k_per_h": {"top": [0.2] * 23 + [0.8], "load": [0.4] * 24}}
    txt = " ".join(dhw_text(d))
    assert "Extra-Ladung absehbar" in txt and "2,5 h" in txt and "43 °C" in txt
    assert "Verdichterstart" in txt and "oben im Mittel 0,23 K/h (max. 0,8" in txt


def test_plan_reports_the_heat_of_the_charge():
    H = 24
    r = _plan([0.30] * H, _cands(H, [6], dur=1.0))
    assert r["dhw_heat_kw"][6] == pytest.approx(5.0) and sum(r["dhw_heat_kw"]) == pytest.approx(5.0)
    run = _plan([0.30] * H, {"fixed_occ": dhw.occupancy(0.0, 0.5, H), "fixed_el_kwh": [0.8] + [0.0] * 23,
                             "fixed_rate_kw": 5.5, "candidates": []})
    assert run["dhw_heat_kw"][0] == pytest.approx(2.75)
