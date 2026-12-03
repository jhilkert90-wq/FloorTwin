"""Regression tests for the code review and coverage of the remaining modules."""

import json
import os
import time
from datetime import datetime, timedelta, timezone

import numpy as np
import pandas as pd
import pytest

from floortwin import config, controller, cycle, fit, forecast, legacy_import, outputs, pricing
from floortwin import model as tn
from floortwin import observer as obs
from floortwin import report as rep
from floortwin.__main__ import describe, run_forever

from .fake_ha import BASE, FakeHA, House

T0 = 1_796_000_000.0
P = tn.TwoNodeParams()


# ---------------------------------------------------------------------------
# Review fixes
# ---------------------------------------------------------------------------
def test_switch_shadow_to_active_starts_from_sent_outlet():
    """No jump: the first active cycle is step-limited against the outlet in HA."""
    config.set_option("mode", "shadow")
    ha = FakeHA(dict(BASE, **{"sensor.room": 21.6}))      # cold room, heat pump running: C wants more
    ft = cycle.FloorTwin(ha)
    for k in range(3):
        ft.run_cycle(T0 + k * 600)
    assert "last_sent" not in ft.state
    ha.written["sensor.ml_vorlauftemperatur"] = (24.0, {})   # legacy sent 24 °C
    config.set_option("mode", "active")
    row = ft.run_cycle(T0 + 1800)
    assert row["C"]["hp"]["phase"] == "running"
    assert row["sent"] and row["C"]["outlet"] == 24.0 + config.MAX_STEP_UP_K    # step-limited upwards
    assert ft.state["last_sent"] == row["C"]["outlet"]


def test_grace_holds_what_reached_the_heat_pump_within_bounds():
    ha = FakeHA(BASE)
    ha.written["sensor.ml_vorlauftemperatur"] = (40.0, {})   # above clamp_max_abs
    ft = cycle.FloorTwin(ha)
    ha.values["binary_sensor.dhw"] = "on"
    ft.run_cycle(T0)
    ha.values["binary_sensor.dhw"] = "off"
    row = ft.run_cycle(T0 + 600)
    assert row["status"] == outputs.STATE_GRACE
    assert config.CLAMP_MIN_ABS <= row["C"]["outlet"] <= config.CLAMP_MAX_ABS


def test_outside_active_hours_sends_heating_curve_and_freezes_integral():
    config.set_option("active_hours", "00:00-00:01")
    ha = FakeHA(dict(BASE, **{"sensor.room": 22.0}))
    ft = cycle.FloorTwin(ha)
    noon = datetime(2026, 12, 1, 12, 0).astimezone().timestamp()
    ft.run_cycle(noon)
    row = ft.run_cycle(noon + 600)
    assert row["outside_active_hours"] and row["sent"]
    assert row["C"]["source"] == "curve_outside_hours" and row["status"] == outputs.STATE_FALLBACK
    assert ft.ctrl.get("i", 0.0) == 0.0
    value, attrs = ha.written["sensor.ml_heating_state"]
    assert value == 1 and attrs["floortwin_code"] == outputs.STATE_FALLBACK


def test_active_hours_full_day_spec():
    assert cycle.in_active_hours("08:00-08:00", datetime(2026, 12, 1, 3))
    assert cycle.in_active_hours("garbage", datetime(2026, 12, 1, 3))


def test_finalize_bounds_win_over_step_limit():
    config.set_option("clamp_max_abs", 35.0)
    r = controller.finalize(36.0, 40.0, (18.0, 35.0))
    assert r["outlet"] == 35.0 and "clamp" in r["steps"]
    r = controller.finalize(17.0, 17.5, (18.0, 35.0))
    assert r["outlet"] == 18.0
    h = controller.hold(40.0, (18.0, 35.0))
    assert h["outlet"] == 35.0 and h["steps"] == ["grace", "clamp"]


def test_shared_state_uses_legacy_codes_only():
    assert set(outputs.LEGACY_CODE.values()) <= {0, 1, 2, 3, 4, 6, 7}
    ha = FakeHA(dict(BASE, **{"climate.hp": "cool"}))
    cycle.FloorTwin(ha).run_cycle(T0)
    value, attrs = ha.written["sensor.ml_heating_state"]
    assert value == 6 and attrs["floortwin_code"] == outputs.STATE_COOLING_INACTIVE
    assert ha.written["sensor.floortwin_status"][1]["code"] == outputs.STATE_COOLING_INACTIVE


def test_legacy_import_retries_until_data_exists(tmp_path, monkeypatch):
    config.set_option("legacy_import", True)
    root = tmp_path / "configs"
    monkeypatch.setenv("FLOORTWIN_ADDON_CONFIGS", str(root))
    assert legacy_import.addon_configs_root() == str(root)
    assert legacy_import.run({})["status"] == "no_legacy_data"
    assert not os.path.exists(os.path.join(config.DATA_DIR, legacy_import.MARKER))
    (root / "x_ml_heating_underfloor" / "ml_heating").mkdir(parents=True)
    assert legacy_import.run({})["status"] == "imported"
    assert legacy_import.run({})["status"] == "skipped"


def test_fit_scheduler_starts_subprocess_and_closes_log(monkeypatch):
    config.set_option("two_node_fit_enabled", True)
    started = {}

    class FakeProc:
        def __init__(self, args, cwd, stdout, stderr, preexec_fn):
            started["args"], started["stdout"] = args, stdout

        def poll(self):
            return 0

    monkeypatch.setattr(fit.subprocess, "Popen", FakeProc)
    monkeypatch.setattr(fit, "_PROC", None)
    os.makedirs(fit.data_dir(), exist_ok=True)
    open(fit.flag_file(), "w").close()
    assert fit.maybe_start(datetime(2026, 12, 1, 12, 0).astimezone()) == "started"
    assert started["args"][-1] == "floortwin.fit" and started["stdout"].closed
    assert not os.path.exists(fit.flag_file())


def test_main_loop_runs_cycles_and_reacts_to_blocking():
    class FT:
        def __init__(self):
            self.n, self.polls = 0, 0

        def run_cycle(self, now):
            self.n += 1
            if self.n == 2:
                raise RuntimeError("boom")      # a failing cycle must not stop the loop
            return {"status": 0, "sent": False, "C": {"outlet": 28.0, "source": "C"}}

        def blocking_changed(self):
            self.polls += 1
            return self.polls % 2 == 0

    t = {"now": 0.0}
    ft = FT()
    done = run_forever(ft, 600, max_cycles=3, clock=lambda: t["now"],
                       sleep=lambda s: t.__setitem__("now", t["now"] + s))
    assert done == 3 and ft.n == 3 and ft.polls >= 2
    assert "not sent" in describe({"C": {"outlet": 1}, "sent": False})
    assert "not sent" not in describe({"C": {"outlet": 1}, "sent": True})


def test_legacy_lock_expires():
    old = (datetime.now(timezone.utc) - timedelta(minutes=config.LEGACY_LOCK_MINUTES + 1)).isoformat()
    fresh = datetime.now(timezone.utc).isoformat()
    st = {"sensor.ml_heating_state": {"state": "0", "attributes": {}, "last_updated": old}}
    assert not outputs.legacy_active(None, st)
    st["sensor.ml_heating_state"]["last_updated"] = fresh
    assert outputs.legacy_active(None, st)
    st["sensor.ml_heating_state"]["attributes"]["producer"] = "floortwin"
    assert not outputs.legacy_active(None, st)


# ---------------------------------------------------------------------------
# Coverage: forecast, pricing, observer input, HA client, report, dashboard
# ---------------------------------------------------------------------------
def _pv_states(now):
    watts = {(now + timedelta(minutes=30 * k)).isoformat(): 1000.0 * k for k in range(12)}
    return {"sensor.pv_fc": {"state": "1", "attributes": {"watts": watts}}}


def test_pv_forecast_parsing():
    config.set_option("pv_forecast_entity", "sensor.pv_fc")
    now = datetime(2026, 12, 1, 10, 0, tzinfo=timezone.utc)
    st = _pv_states(now)
    pv = forecast.pv_hourly_w(st, 7, now)        # forecast covers +0 ... +5.5 h
    assert pv[0] == pytest.approx(2000.0) and pv[3] == pytest.approx(8000.0)
    assert pv[5] == 0.0 and pv[6] == 0.0                 # beyond the forecast: no PV
    assert forecast.pv_hourly_w({}, 4, now) == []


def test_outdoor_forecast_uses_timestamps():
    # the weather entity starts with the current hour (14:00) and the cache is 40 min old:
    # +1 h must still be 15:40, not the second entry
    now = datetime(2026, 12, 1, 14, 40, tzinfo=timezone.utc)
    start = now.replace(minute=0).timestamp()
    ha = FakeHA()
    ha.get_hourly_forecast_points = lambda e, n: [(start + 3600 * k, float(k)) for k in range(10)]
    out = forecast.outdoor_hourly(ha, 3, 0.5, now)
    assert out[0] == 0.5 and out[1:] == pytest.approx([1 + 40 / 60, 2 + 40 / 60, 3 + 40 / 60])


def test_outdoor_forecast_cache_and_fill():
    ha = FakeHA()
    ha.forecast = [1.0, 2.0]
    out = forecast.outdoor_hourly(ha, 4, 0.5)
    assert out == [0.5, 1.0, 2.0, 2.0, 2.0]
    ha.forecast = [9.0] * 4
    assert forecast.outdoor_hourly(ha, 4, 0.5)[1] == 1.0          # cached
    forecast._WEATHER_CACHE["t"] = 0.0
    assert forecast.outdoor_hourly(ha, 4, None)[0] == 9.0


def test_horizon_inputs_with_fireplace_and_disturbance():
    m = obs.Measurement(room=22, outdoor=0, outlet=28, inlet=25, power_kw=2, flow_lpm=None,
                        pv_kw=0.0, sun=0.0, fireplace=1.0, dhw=False)
    ta, gain = forecast.horizon_inputs(P, m, FakeHA(), {}, 12, disturbance_kw=0.5)
    n_fire = int(round(config.FIREPLACE_DURATION_HOURS / tn.STEP_H))
    assert len(ta) == 72 and gain[0] == pytest.approx(P.gfp + P.q0 + 0.5 * np.exp(-1 / 12 / 3), rel=1e-3)
    assert gain[n_fire] < gain[n_fire - 1] - 1.0


def test_interval_mean_power_from_history():
    start, end = T0 - 600, T0

    class HA(FakeHA):
        def get_history_bulk(self, ids, s, e=None, timeout=120):
            iso = lambda t: datetime.fromtimestamp(t, tz=timezone.utc).isoformat()
            return [[{"entity_id": "sensor.pth", "state": "3000", "last_changed": iso(start - 60)},
                     {"state": "-1000", "last_changed": iso(start + 300)}],
                    [{"entity_id": "binary_sensor.dhw", "state": "off", "last_changed": iso(start - 60)}]]

    v = obs.interval_mean_power(HA(), start, end)
    assert v == pytest.approx(1.0, abs=0.05)                     # 5 min 3 kW, 5 min -1 kW
    assert obs.interval_mean_power(FakeHA(), start, end) is None
    assert obs.interval_mean_power(HA(), start, start + 10) is None


def test_ha_client_requests(monkeypatch):
    from floortwin import ha as hamod

    class Resp:
        def __init__(self, data, code=200):
            self._d, self.code = data, code

        def raise_for_status(self):
            if self.code >= 400:
                raise hamod.requests.HTTPError("bad")

        def json(self):
            return self._d

    calls = []

    def fake_get(url, headers=None, timeout=None, params=None):
        calls.append(("get", url, params))
        if url.endswith("/api/states"):
            return Resp([{"entity_id": "sensor.a", "state": "1.5"}])
        return Resp([[{"entity_id": "sensor.a", "state": "1"}]])

    def fake_post(url, headers=None, json=None, timeout=None, params=None):
        calls.append(("post", url, json))
        if "tibber" in url:
            return Resp({"service_response": {"prices": {"home": [{"start_time": "x", "price": 1}]}}})
        if "weather" in url:
            return Resp({"service_response": {"weather.home": {"forecast": [{"temperature": None}, {"temperature": 3}]}}})
        return Resp({}, 500 if "fail" in url else 200)

    monkeypatch.setattr(hamod.requests, "get", fake_get)
    monkeypatch.setattr(hamod.requests, "post", fake_post)
    c = hamod.HAClient("http://ha/", "t")
    st = c.get_all_states()
    assert c.get_state("sensor.a", st) == 1.5 and c.get_state("sensor.x", st) is None
    assert c.get_state("b", {"b": {"state": "on"}}, is_binary=True) is True
    assert c.get_state("b", {"b": {"state": "unavailable"}}) is None
    assert c.set_state("sensor.out", 28.26, {"v": np.float64(1.0), "n": float("nan")}, round_digits=1)
    assert calls[-1][2] == {"state": "28.3", "attributes": {"v": 1.0, "n": None}}
    assert not c.set_state("sensor.fail", 1.0)
    assert c.call_tibber_get_prices("a", "b") == [{"start_time": "x", "price": 1}]
    assert c.get_hourly_forecast("weather.home", 3) == [3.0, 3.0, 3.0]
    assert c.get_history_bulk(["sensor.a"], datetime.now(timezone.utc))[0][0]["state"] == "1"
    monkeypatch.setenv("SUPERVISOR_TOKEN", "s")
    assert hamod.create_ha_client().url == "http://supervisor/core"


def _closed_loop_log(mode):
    config.set_option("mode", mode)
    ha = FakeHA()
    house = House(ha, room=22.3)
    ft = cycle.FloorTwin(ha)
    start = datetime.now(timezone.utc).timestamp() - 2 * 86400
    for k in range(6 * 48):
        if mode == "shadow":
            ha.written["sensor.ml_vorlauftemperatur"] = (28.5, {})
        ft.run_cycle(start + k * 600)
        house.advance(10)
    return os.path.join(config.DATA_DIR, cycle.LOG_FILE)


@pytest.mark.parametrize("mode", ["shadow", "active"])
def test_report_floortwin_texts(mode):
    res, cyc = rep.load_log(_closed_loop_log(mode))
    s = rep.summarize_floortwin(res, cyc)
    assert s["mode"] == mode and s["status_share"][0] == pytest.approx(1.0)
    lines = rep.explain_floortwin(s)
    text = " ".join(lines)
    assert "Zeitraum" in text and "Bewertung" in text
    if mode == "shadow":
        assert "FloorTwin gegen Legacy" in text
    else:
        assert "Komfort (FloorTwin)" in text and "Ruhe im Stellsignal" in text
    assert rep.explain_floortwin(rep.summarize_floortwin(pd.DataFrame(), pd.DataFrame()))[0].startswith("Im gewählten")


def test_readiness_floortwin_active_criteria():
    ok = {"mode": "active", "comfort": {"within_02": 0.95, "night_min": -0.1, "mean": 0.0}}
    assert "✅" in rep.readiness_floortwin(ok)[0]
    bad = {"mode": "active", "comfort": {"within_02": 0.7, "night_min": -0.5, "mean": -0.2}}
    txt = rep.readiness_floortwin(bad)[0]
    assert "⏳" in txt and "70" in txt and "0,50" in txt


def test_dashboard_renders(tmp_path, monkeypatch):
    pytest.importorskip("streamlit")
    from streamlit.testing.v1 import AppTest
    _closed_loop_log("active")
    opts = tmp_path / "options.json"
    opts.write_text(json.dumps(config.OPTIONS))
    monkeypatch.setenv("FLOORTWIN_OPTIONS", str(opts))
    monkeypatch.setattr(config, "OPTIONS_FILE", str(opts))
    path = os.path.join(os.path.dirname(cycle.__file__), "dashboard", "app.py")
    at = AppTest.from_file(path, default_timeout=60)
    at.run()
    assert not at.exception and at.session_state["page"] == "Einrichtung"      # first start: assistant
    at.session_state["page"] = "Status"
    at.run()
    assert not at.exception
    screed = [m for m in at.metric if m.label == "Estrich (Modell)"]
    assert screed and "Rücklauf jetzt" in (screed[0].help or "")        # 0.29.0: moved out of the cut-off delta
    for page in ("Verlauf", "Speicher", "Nächtlicher Fit"):          # every page renders
        at.session_state["page"] = page
        at.run()
        assert not at.exception, page
    at.session_state["page"] = "Log-Auswertung"
    at.run()
    at.button(key="ft_eval").click().run()
    assert not at.exception
    assert any("Bewertung" in md.value for md in at.markdown)


def test_all_workflows_are_valid_yaml():
    import pathlib

    import yaml
    root = pathlib.Path(__file__).resolve().parents[1] / ".github" / "workflows"
    for f in list(root.glob("*.yaml")) + list(root.glob("*.yml")):
        doc = yaml.safe_load(f.read_text())
        assert "jobs" in doc, f


# ---------------------------------------------------------------------------
# 0.6.1: imported disturbance, robust observer state, explanatory logs
# ---------------------------------------------------------------------------
def test_imported_disturbance_is_reset_on_first_start(tmp_path, monkeypatch):
    config.set_option("legacy_import", True)
    config.set_option("two_node_params_source", "auto")
    root = tmp_path / "configs" / "x_ml_heating_underfloor" / "ml_heating"
    root.mkdir(parents=True)
    (root / "unified_thermal_state.json").write_text(json.dumps({"operational_state": {"two_node_auto": {
        "t": T0 - 600, "x": [22.3, 25.5, -2.6], "P": [[4e-4, 0, 0], [0, 0.05, 0], [0, 0, 4e-6]]}}}))
    monkeypatch.setenv("FLOORTWIN_ADDON_CONFIGS", str(tmp_path / "configs"))
    ha = FakeHA(BASE)
    ft = cycle.FloorTwin(ha)
    assert ft.observer.state["obs"] == []                     # missing lists are created
    row = ft.run_cycle(T0)
    assert row["observer_rebased"] == "first start / legacy import"
    assert abs(row["state"]["dist_kw"]) < 0.2                # not -2.6 any more
    row = ft.run_cycle(T0 + 600)
    assert "observer_rebased" not in row                      # same parameters: no reset


def test_disturbance_reset_when_parameters_change():
    ha = FakeHA(BASE)
    ft = cycle.FloorTwin(ha)
    ft.run_cycle(T0)
    ft.observer.state["x"][2] = 1.5
    config.set_option("two_node_gfp", 3.0)                   # e.g. a newly accepted fit
    row = ft.run_cycle(T0 + 600)
    assert row["observer_rebased"] == "parameter set changed" and abs(row["state"]["dist_kw"]) < 0.2


def test_cycle_explains_itself_in_the_log(caplog):
    import logging
    config.set_option("pv_forecast_entity", "sensor.pv_fc")
    ha = FakeHA(dict(BASE, **{"sensor.pv_fc": 1}))
    now = datetime.fromtimestamp(T0, tz=timezone.utc)
    ha.attrs["sensor.pv_fc"] = {"watts": {(now + timedelta(hours=h)).isoformat(): 1000.0 for h in range(8)}}
    with caplog.at_level(logging.INFO, logger="floortwin"):
        ft = cycle.FloorTwin(ha)
        ft.run_cycle(T0)
        ft.run_cycle(T0 + 600)
    text = caplog.text
    assert "Controller C: target" in text and "forecast [1000" in text
    assert "Observer: room" in text and "Outlet: raw" in text and "Load forecast: this hour" in text
    assert "Logging error" not in text
    attrs = ha.written["sensor.floortwin_controller"][1]
    assert attrs["pv_forecast_w"][0] == 1000 and "dist_kw" in attrs


def test_missing_pv_forecast_is_reported(caplog):
    import logging
    config.set_option("pv_forecast_entity", "sensor.missing")
    with caplog.at_level(logging.WARNING, logger="floortwin"):
        cycle.FloorTwin(FakeHA(BASE)).run_cycle(T0)
    assert "has no usable 'watts' attribute" in caplog.text


# ---------------------------------------------------------------------------
# 0.7.1: remaining fireplace burn time
# ---------------------------------------------------------------------------
def _fire_states(since, state="on"):
    return {"binary_sensor.fire": {"state": state, "last_changed": since.isoformat()}}


def test_fireplace_remaining_time_counts_down():
    now = datetime(2026, 12, 1, 8, 54, tzinfo=timezone.utc)
    t = forecast.fireplace_times(_fire_states(now - timedelta(minutes=23)), now)      # lit 09:31, now 09:54
    assert t["elapsed_h"] == pytest.approx(23 / 60) and t["remaining_h"] == pytest.approx(3.5 - 23 / 60)
    t = forecast.fireplace_times(_fire_states(now - timedelta(hours=5)), now)         # burns longer than usual
    assert t["remaining_h"] == forecast.MIN_FIRE_REMAINING_H
    assert forecast.fireplace_times(_fire_states(now, "off"), now) is None
    assert forecast.fireplace_times({}, now) is None


def test_horizon_gains_use_remaining_burn_time():
    now = datetime(2026, 12, 1, 12, 0, tzinfo=timezone.utc)
    m = obs.Measurement(room=22, outdoor=0, outlet=28, inlet=25, power_kw=2, flow_lpm=None,
                        pv_kw=0.0, sun=0.0, fireplace=1.0, dhw=False)

    def fire_steps(states):
        _, gain = forecast.horizon_inputs(P, m, FakeHA(), states, 12, now=now)
        return int(np.sum(gain > P.q0 + P.gfp / 2))

    assert fire_steps(_fire_states(now - timedelta(minutes=10))) == round((3.5 - 1 / 6) * 6)
    assert fire_steps(_fire_states(now - timedelta(hours=3))) == 3                    # 0.5 h left
    assert fire_steps({}) == round(3.5 * 6)                                           # start unknown: full duration


def test_cycle_logs_fireplace_and_sets_attributes(caplog):
    import logging
    ha = FakeHA(dict(BASE, **{"binary_sensor.fire": "on"}))
    ha.changed["binary_sensor.fire"] = (datetime.fromtimestamp(T0, tz=timezone.utc) - timedelta(hours=2)).isoformat()
    with caplog.at_level(logging.INFO, logger="floortwin"):
        ft = cycle.FloorTwin(ha)
        ft.run_cycle(T0)
        row = ft.run_cycle(T0 + 600)
    assert row["C"]["fireplace_remaining_h"] == pytest.approx(3.5 - 2 - 1 / 6, abs=0.01)
    assert "Fireplace: burning for 2.2 h, assumed 1.3 h more" in caplog.text


# ---------------------------------------------------------------------------
# 0.7.2: expected power survives restarts, clearer log when gains exceed losses
# ---------------------------------------------------------------------------
def test_expected_power_samples_survive_restart():
    from floortwin.price import get_hp_power_tracker
    tracker = get_hp_power_tracker()
    now = datetime.now(timezone.utc)
    for k in range(3):
        tracker.record({"power_consumption": 1200.0, "thermal_power_kw": 4.0}, "heating", now=now - timedelta(minutes=10 * k))
    ft = cycle.FloorTwin(FakeHA(BASE))
    ft._save()
    saved = ft.state["hp_power_samples"]
    assert len(saved) >= 3
    tracker.load([])                                      # "restart": memory empty
    assert tracker.sample_count == 0
    ft2 = cycle.FloorTwin(FakeHA(BASE))                   # restores from the state file
    assert get_hp_power_tracker().sample_count == len(saved)
    old = [[(now - timedelta(days=3)).timestamp(), 999.0]]
    assert get_hp_power_tracker().load(old) == 0          # outside the window: dropped
    assert ft2 is not None


def test_log_explains_no_heat_when_gains_exceed_losses(caplog):
    import logging
    ha = FakeHA(dict(BASE, **{"binary_sensor.fire": "on", "sensor.room": 22.5, "sensor.outdoor": 5.0}))
    with caplog.at_level(logging.INFO, logger="floortwin"):
        ft = cycle.FloorTwin(ha)
        ft.run_cycle(T0)
        ft.run_cycle(T0 + 600)
    assert "gains exceed losses – the heat pump can only heat, so no heat needed" in caplog.text


# ---------------------------------------------------------------------------
# 0.8.1: DHW with an operating-mode sensor that is not "heat"; fireplace flaps
# ---------------------------------------------------------------------------
def test_dhw_with_mode_sensor_off_is_blocking_not_off():
    ha = FakeHA(BASE)
    ft = cycle.FloorTwin(ha)
    ft.run_cycle(T0)                                            # heating: remembers the mode
    ha.values.update({"climate.hp": "Brauchwasser", "binary_sensor.dhw": "on"})
    row = ft.run_cycle(T0 + 600)
    assert row["status"] == outputs.STATE_BLOCKING and row["climate"] == "heating"
    assert row["mode_during_blocking"] == "Brauchwasser"
    assert row["load_forecast"]["next24h"] > 3.0                # heating still forecast for EOS
    ha.values["binary_sensor.dhw"] = "off"                      # DHW ends, heating switched off
    ha.values["climate.hp"] = "off"
    row = ft.run_cycle(T0 + 1200)
    assert row["status"] == outputs.STATE_GRACE                 # grace after DHW still counts as heating
    row = ft.run_cycle(T0 + 1800 + config.GRACE_MINUTES * 60)
    assert row["status"] == outputs.STATE_OFF                   # really off: status 6


def test_fireplace_flap_does_not_restart_the_burn_time():
    lit = datetime(2026, 12, 1, 8, 31, tzinfo=timezone.utc)
    t1 = lit + timedelta(hours=1, minutes=50)
    a = forecast.fireplace_times(_fire_states(lit), t1)
    assert not a["continued"] and a["elapsed_h"] == pytest.approx(110 / 60)
    # off for 5 minutes, back on: last_changed is the new switch-on time
    t2 = t1 + timedelta(minutes=10)
    b = forecast.fireplace_times(_fire_states(t2 - timedelta(minutes=1)), t2)
    assert b["continued"] and b["elapsed_h"] == pytest.approx(2.0)
    # a new fire after a long break starts fresh
    t3 = t2 + timedelta(hours=3)
    c = forecast.fireplace_times(_fire_states(t3), t3)
    assert not c["continued"] and c["elapsed_h"] == 0.0


def test_fire_memory_survives_restart():
    ha = FakeHA(dict(BASE, **{"binary_sensor.fire": "on"}))
    start = datetime.fromtimestamp(T0, tz=timezone.utc) - timedelta(hours=2)
    ha.changed["binary_sensor.fire"] = start.isoformat()
    ft = cycle.FloorTwin(ha)
    ft.run_cycle(T0)
    assert ft.state["fire"]["start"] == pytest.approx(start.timestamp())
    forecast.FIRE_STATE.clear()                                 # restart: memory gone ...
    ha.changed["binary_sensor.fire"] = datetime.fromtimestamp(T0 + 300, tz=timezone.utc).isoformat()  # a flap
    ft2 = cycle.FloorTwin(ha)                                   # ... and restored from the state
    row = ft2.run_cycle(T0 + 600)
    assert row["C"]["fireplace_elapsed_h"] == pytest.approx(2 + 1 / 6, abs=0.01)


def test_outdoor_forecast_bias_fades_and_learns_the_lasting_part():
    """0.27.0: measured − forecast now shifts the forecast; the current part fades, a lasting
    part (sensor location) is learned slowly and applies to all hours."""
    import math
    now = datetime(2026, 12, 3, 5, 0, tzinfo=timezone.utc)
    start = now.timestamp()
    ha = FakeHA()
    ha.get_hourly_forecast_points = lambda e, n: [(start + 3600 * k, -2.0) for k in range(30)]
    forecast.outdoor_hourly(ha, 3, -2.5, now)                    # fills the cache
    info = forecast.update_bias(-2.5, now)
    assert info["error_k"] == pytest.approx(-0.5)
    out = forecast.outdoor_hourly(ha, 12, -2.5, now)
    tau = config.OUTDOOR_FORECAST_BIAS_DECAY_HOURS
    assert out[1] == pytest.approx(-2.0 - 0.5 * math.exp(-1 / tau), abs=1e-6)
    assert out[12] == pytest.approx(-2.0, abs=0.01)              # faded
    for k in range(1, 6 * 48):                                   # the error stays for 2 days
        forecast.update_bias(-2.5, now + timedelta(minutes=10 * k))
    assert -0.5 < forecast.bias_k(24.0) < -0.25                   # lasting part learned
    config.set_option("outdoor_forecast_bias_correction", False)
    assert forecast.bias_k(1.0) == 0.0
    forecast._BIAS.clear()                                       # persisted
    config.set_option("outdoor_forecast_bias_correction", True)
    assert forecast.bias_k(24.0) < -0.25


def test_outdoor_bias_needs_a_forecast_and_is_capped():
    assert forecast.update_bias(1.0) is None                     # no forecast cached
    now = datetime(2026, 12, 3, 5, 0, tzinfo=timezone.utc)
    forecast._WEATHER_CACHE.update(t=time.time(), points=[(now.timestamp(), 0.0), (now.timestamp() + 7200, 0.0)])
    forecast.update_bias(20.0, now)
    assert forecast.bias_k(0.0) == forecast.BIAS_MAX_K
