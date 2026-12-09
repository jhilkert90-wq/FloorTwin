"""FloorTwin: controller, safety chain, cycle routes, outputs, cooling planner."""

import json
import os

import numpy as np
import pytest

from floortwin import blocking, config, controller, cooling, cycle, legacy_import, outputs
from floortwin import model as tn
from floortwin.observer import Observer, read_measurement

from .fake_ha import BASE, FakeHA, House

P = tn.TwoNodeParams()
T0 = 1_796_000_000.0          # fixed epoch (Dec 2026)


# ---------------------------------------------------------------------------
# Controller C
# ---------------------------------------------------------------------------
def _steady(target=22.3, ta=0.0):
    return tn.steady_state(P, target, ta, P.q0)


def test_cascade_holds_steady_state():
    ss = _steady()
    st = {}
    c = controller.cascade(P, st, T0, 22.3, 22.3, ss["slab"], 0.0, P.q0)
    assert c["outlet_raw"] == pytest.approx(ss["outlet"], abs=0.05)
    assert not c["off"] and c["error"] == 0.0


def test_cascade_reacts_to_cold_room_and_turns_off_when_warm():
    ss = _steady()
    cold = controller.cascade(P, {}, T0, 22.0, 22.3, ss["slab"], 0.0, P.q0)
    assert cold["slab_target"] > ss["slab"] and cold["outlet_raw"] > ss["outlet"] + 0.5
    warm = controller.cascade(P, {}, T0, 23.5, 22.3, ss["slab"], 0.0, P.q0)
    assert warm["off"] and warm["outlet_raw"] == pytest.approx(ss["slab"] - config.OFF_MARGIN_K, abs=0.01)


def test_integral_accumulates_and_freezes():
    ss = _steady()
    st = {}
    for k in range(6):
        controller.cascade(P, st, T0 + k * 600, 22.2, 22.3, ss["slab"], 0.0, P.q0)   # inside the I zone
    assert st["i"] == pytest.approx(0.1 * 5 * 600 / 3600, rel=1e-6)
    frozen = dict(st)
    controller.cascade(P, frozen, T0 + 6 * 600, 22.2, 22.3, ss["slab"], 0.0, P.q0, freeze=True)
    assert frozen["i"] == st["i"]


def test_integral_does_not_wind_up_against_upper_limit():
    st = {}
    for k in range(10):
        c = controller.cascade(P, st, T0 + k * 600, 20.0, 22.3, 20.0, -15.0, P.q0, bounds=(18.0, 30.0))
    assert c["limited"] in ("max", "p_max") and c["frozen"] and st["i"] == 0.0


def test_ti_zero_means_p_only():
    config.set_option("cascade_ti_hours", 0.0)
    st = {}
    for k in range(3):
        controller.cascade(P, st, T0 + k * 600, 22.0, 22.3, 25.0, 0.0, P.q0)
    assert st["i"] == 0.0


def test_finalize_clamp_step_deadband_round():
    assert controller.finalize(40.0, None, (18, 35))["outlet"] == 35.0
    r = controller.finalize(31.0, 28.0, (18, 35))
    assert r["outlet"] == 29.0 and "step" in r["steps"]
    r = controller.finalize(24.0, 28.0, (18, 35))
    assert r["outlet"] == 26.0
    r = controller.finalize(28.15, 28.0, (18, 35))
    assert r["outlet"] == 28.0 and "deadband" in r["steps"]
    assert controller.finalize(28.26, 28.0, (18, 35))["outlet"] == 28.3


def test_emergency_curve_rises_with_cold():
    assert controller.emergency_curve(P, 22.3, -10.0) > controller.emergency_curve(P, 22.3, 5.0)
    assert controller.emergency_curve(P, 22.3, 25.0) < 22.3  # no heat needed -> below screed


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------
def test_active_hours():
    from datetime import datetime
    assert cycle.in_active_hours("", datetime(2026, 12, 1, 3))
    assert cycle.in_active_hours("08:00-20:00", datetime(2026, 12, 1, 12))
    assert not cycle.in_active_hours("08:00-20:00", datetime(2026, 12, 1, 21))
    assert cycle.in_active_hours("22:00-06:00", datetime(2026, 12, 1, 23))
    assert not cycle.in_active_hours("22:00-06:00", datetime(2026, 12, 1, 12))


def test_blocking_and_grace():
    st = {}
    assert blocking.update(st, 0, ["binary_sensor.dhw"]) == (True, False)
    assert blocking.update(st, 600, []) == (False, True)
    assert blocking.update(st, 600 + config.GRACE_MINUTES * 60 - 1, []) == (False, True)
    assert blocking.update(st, 600 + config.GRACE_MINUTES * 60 + 1, []) == (False, False)


def test_climate_mode_mapping():
    assert config.climate_mode("heat") == "heating"
    assert config.climate_mode("auto") == "heating"
    assert config.climate_mode("cool") == "cooling"
    assert config.climate_mode("off") == "off" and config.climate_mode(None) == "off"


def test_options_file(tmp_path):
    f = tmp_path / "options.json"
    f.write_text(json.dumps({"mode": "active", "cascade_kp": "3", "two_node_fit_enabled": "false"}))
    config.load(str(f))
    assert config.MODE == "active" and config.CASCADE_KP == 3.0 and config.TWO_NODE_FIT_ENABLED is False
    assert config.TWO_NODE_CR == config.DEFAULTS["two_node_cr"]       # alias for taken-over modules


def test_measurement_dhw_means_no_heat():
    ha = FakeHA(dict(BASE, **{"binary_sensor.dhw": "on"}))
    m = read_measurement(ha, ha.get_all_states())
    assert m.dhw and m.power_kw == 0.0 and not m.heating_floor


# ---------------------------------------------------------------------------
# Cycle routes
# ---------------------------------------------------------------------------
def test_active_cycle_writes_shared_sensors():
    ha = FakeHA(BASE)
    ft = cycle.FloorTwin(ha)
    row = ft.run_cycle(T0)
    assert row["status"] == outputs.STATE_OK and row["C"]["source"] == "C"
    outlet, attrs = ha.written["sensor.ml_vorlauftemperatur"]
    assert 18 <= outlet <= 35 and attrs["producer"] == "floortwin"
    assert attrs["unique_id"] == "ml_heating_target_outlet_temp"
    assert ha.written["sensor.ml_heating_state"][0] == outputs.STATE_OK
    for e in ("sensor.ml_heating_two_node_slab_temp", "sensor.ml_heating_two_node_predicted_indoor",
              "sensor.ml_heating_two_node_outlet_cascade", "sensor.floortwin_outlet",
              "sensor.floortwin_controller"):
        assert e in ha.written, e
    assert os.path.exists(os.path.join(config.DATA_DIR, "floortwin_state.json"))
    assert os.path.exists(os.path.join(config.DATA_DIR, cycle.LOG_FILE))


def test_shadow_mode_only_writes_own_sensors():
    config.set_option("mode", "shadow")
    ha = FakeHA(BASE)
    cycle.FloorTwin(ha).run_cycle(T0)
    assert "sensor.ml_vorlauftemperatur" not in ha.written
    assert "sensor.ml_heating_state" not in ha.written
    assert "sensor.floortwin_outlet" in ha.written


def test_legacy_lock_prevents_sending():
    ha = FakeHA(dict(BASE, **{"sensor.ml_heating_state": 0}))
    row = cycle.FloorTwin(ha).run_cycle()
    assert row["legacy_lock"] and "sensor.ml_vorlauftemperatur" not in ha.written
    assert ha.written["sensor.floortwin_status"][1]["legacy_lock"]


def test_blocking_mirrors_floortwin_then_grace_uses_the_drive():
    # 0.19.1 (owner): during DHW/defrost FloorTwin shows the heat pump what it wants
    ha = FakeHA(BASE)
    ft = cycle.FloorTwin(ha)
    ft.run_cycle(T0)
    sent = ha.written["sensor.ml_vorlauftemperatur"][0]
    ha.values["binary_sensor.dhw"] = "on"
    row = ft.run_cycle(T0 + 600)
    assert row["status"] == outputs.STATE_BLOCKING and row["blocking_setpoint"]["phase"] == "gm_neutral"
    held = row["blocking_setpoint"]["outlet"]
    assert ha.written["sensor.ml_vorlauftemperatur"][0] == held and sent is not None
    ha.values["binary_sensor.dhw"] = "off"
    ha.values["sensor.room"] = 21.5            # would demand a big jump
    row = ft.run_cycle(T0 + 1200)
    assert row["status"] == outputs.STATE_GRACE and row["C"]["hp"]["phase"] != "frozen"   # drive decides
    limit = config.CLAMP_MAX_ABS if "start_push" in row["C"]["steps"] else held + config.MAX_STEP_UP_K
    assert row["C"]["outlet"] <= limit + 1e-9


def test_off_cooling_and_missing_sensor_routes():
    ha = FakeHA(dict(BASE, **{"climate.hp": "off"}))
    assert cycle.FloorTwin(ha).run_cycle(T0)["status"] == outputs.STATE_OFF
    assert "sensor.ml_vorlauftemperatur" not in ha.written
    ha = FakeHA(dict(BASE, **{"climate.hp": "cool", "sensor.room": 25.0, "sensor.outdoor": 30.0}))
    row = cycle.FloorTwin(ha).run_cycle(T0)
    assert row["status"] == outputs.STATE_COOLING_INACTIVE and "sensor.ml_vorlauftemperatur" not in ha.written
    assert "cooling_plan" in row
    ha = FakeHA({k: v for k, v in BASE.items() if k != "input_number.target"})
    row = cycle.FloorTwin(ha).run_cycle(T0)
    assert row["status"] == outputs.STATE_MISSING_SENSORS and row["status"] == 4


def test_network_error_is_logged():
    ha = FakeHA(BASE)
    ha.fail = True
    assert cycle.FloorTwin(ha).run_cycle(T0)["status"] == outputs.STATE_NETWORK


def test_fallback_curve_without_room_history():
    ha = FakeHA(BASE)
    ft = cycle.FloorTwin(ha)
    ft.observer = Observer()                       # not ready
    ha.values.pop("sensor.room")
    ha.values["sensor.room"] = 22.0
    ft.observer.state["x"] = None
    row = ft.run_cycle(T0)                         # first cycle restarts observer -> ready
    assert row["C"]["source"] == "C"
    ft.observer.state.update(t=T0 - 10 * 3600)     # stale and reset impossible
    ha.values.pop("sensor.room")
    row = ft.run_cycle(T0 + 600)
    assert row["status"] == outputs.STATE_MISSING_SENSORS


@pytest.mark.parametrize("storage_mode", ["off", "shadow", "active"])
def test_price_offsets_never_shift_the_target(monkeypatch, storage_mode):
    # owner's decision 0.13.0: the offsets are only the storage planner's comfort band
    for k, v in (("storage_mode", storage_mode), ("pv_offset_k", 0.5), ("price_cheap_offset_k", 0.3),
                 ("electricity_price_enabled", True)):
        config.set_option(k, v)
    ha = FakeHA(dict(BASE, **{"sensor.pv": 5000.0}))                # PV covers everything
    row = cycle.FloorTwin(ha).run_cycle(T0)
    assert row["target_eff"] == pytest.approx(22.3) and row["target_offset"] == 0.0


# ---------------------------------------------------------------------------
# Closed loop: FloorTwin controls the simulated house
# ---------------------------------------------------------------------------
def _run_loop(house, ft, hours, start=T0, extra=None):
    rooms = []
    for k in range(int(hours * 6)):
        now = start + k * 600
        ft.run_cycle(now)
        house.advance(10, extra(k) if extra else 0.0)
        rooms.append(house.tr)
    return np.array(rooms)


def test_closed_loop_reaches_target_after_setpoint_step():
    ha = FakeHA()
    house = House(ha, room=21.8, outdoor=0.0, target=22.3)
    ft = cycle.FloorTwin(ha)
    rooms = _run_loop(house, ft, 48)
    assert rooms[-36:].mean() == pytest.approx(22.3, abs=0.15)
    assert rooms.max() < 22.3 + 0.4
    sent = ha.written["sensor.ml_vorlauftemperatur"][0]
    assert 18 <= sent <= 35


def test_closed_loop_rejects_unmodelled_heat_loss():
    ha = FakeHA()
    house = House(ha, room=22.3, outdoor=-5.0, target=22.3)
    ft = cycle.FloorTwin(ha)
    rooms = _run_loop(house, ft, 72, extra=lambda k: -0.6)   # e.g. ventilation, not in the model
    assert abs(rooms[-36:].mean() - 22.3) < 0.2


# ---------------------------------------------------------------------------
# Cooling planner (prepared)
# ---------------------------------------------------------------------------
def test_cooling_feasibility_and_plan():
    assert cooling.feasible(P, 24.0) and not cooling.feasible(P, 19.5)
    n = 72
    ta = np.full(n, 30.0)
    gain = np.full(n, 2.5)
    plan = cooling.plan(P, 24.0, 24.5, 24.0, ta, gain)
    assert plan["need"] and plan["start_in_h"] is not None
    assert plan["peak_planned"] <= plan["peak_passive"]
    calm = cooling.plan(P, 22.0, 22.0, 25.0, np.full(n, 15.0), np.zeros(n))
    assert not calm["need"]


# ---------------------------------------------------------------------------
# Legacy import
# ---------------------------------------------------------------------------
def test_legacy_import(tmp_path):
    config.set_option("legacy_import", True)
    root = tmp_path / "addon_configs"
    base = root / "abc123_ml_heating_underfloor" / "ml_heating"
    (base / "two_node_data" / "seed").mkdir(parents=True)
    (base / "two_node_data" / "grid.csv.gz").write_bytes(b"x")
    (base / "two_node_data" / "params_auto.json").write_text("{}")
    (base / "two_node_data" / "seed" / "s.csv.gz").write_bytes(b"y")
    (base / "unified_thermal_state.json").write_text(json.dumps(
        {"operational_state": {"two_node": {"t": 1.0, "x": [22, 25, 0], "P": [[1, 0, 0], [0, 1, 0], [0, 0, 1]],
                                            "pending": [{"legacy": 1}]}}}))
    st = {}
    s = legacy_import.run(st, root=str(root))
    assert s["status"] == "imported" and s["observer"] == "two_node"
    assert st["observer"]["x"] == [22, 25, 0] and st["observer"]["pending"] == []
    dst = os.path.join(config.DATA_DIR, "two_node_data")
    assert os.path.exists(os.path.join(dst, "grid.csv.gz")) and os.path.exists(os.path.join(dst, "seed", "s.csv.gz"))
    assert legacy_import.run({}, root=str(root))["status"] == "skipped"


def test_shared_contract_matches_legacy():
    """Shared sensors keep the legacy unique ids and units (frozen legacy contract)."""
    import pathlib
    fixture = pathlib.Path(__file__).parent / "fixtures" / "legacy_sensor_contract.json"
    legacy = json.loads(fixture.read_text())["sensors"]
    meta = outputs.shared_meta()
    assert len(meta) == len(legacy)
    for entity, m in meta.items():
        key = "<target_outlet_temp_entity>" if entity == config.TARGET_OUTLET_TEMP_ENTITY else entity
        assert legacy[key]["unique_id"] == m["unique_id"], entity
        assert legacy[key]["unit_of_measurement"] == m.get("unit_of_measurement"), entity


def test_integral_does_not_wind_up_on_large_errors():
    from floortwin import controller, model as tn
    p = tn.TwoNodeParams()
    st = {"i": 0.0, "t": 0.0}
    # room 0.35 K too warm for 3 h after the fireplace: P part only, no integration
    for k in range(1, 19):
        c = controller.cascade(p, st, k * 600.0, 22.65, 22.3, 24.5, 2.0, p.q0)
    assert st["i"] == 0.0 and c["i_outside_zone"]
    # small lasting error: integrated
    for k in range(19, 37):
        controller.cascade(p, st, k * 600.0, 22.38, 22.3, 24.5, 2.0, p.q0)
    assert st["i"] < 0.0


def test_wound_up_integral_is_reset_once(tmp_path):
    ha = FakeHA(BASE)
    ft = cycle.FloorTwin(ha)
    ft.ctrl["i"] = -1.5
    ft.state["i_zone_reset"] = False
    ft._save()
    ft2 = cycle.FloorTwin(ha)
    assert ft2.ctrl["i"] == 0.0 and ft2.state["i_zone_reset"]
    ft2.ctrl["i"] = -0.2
    ft2._save()
    assert cycle.FloorTwin(ha).ctrl["i"] == pytest.approx(-0.2)        # only once
