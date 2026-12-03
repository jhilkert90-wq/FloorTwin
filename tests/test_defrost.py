"""Defrost as a ± energy balance (0.16.1)."""

from datetime import datetime, timezone

import pytest

from floortwin import config, cycle, hpdrive

from .fake_ha import BASE, FakeHA

T0 = datetime(2026, 12, 1, 16, 50, tzinfo=timezone.utc).timestamp()
DAY = "2026-12-01"
DT = 10 / 60


def _e(pos_kwh, neg_kwh=0.0):
    return {"heat_pos_kwh": pos_kwh, "heat_neg_kwh": neg_kwh, "heat_known_hours": DT}


def test_defrost_repaid_by_the_recovery_leaves_the_feedback_alone():
    st = {"last_demand_kw": 4.0, "corr": 1.0}
    # 10 min: +4 kW for 2 min, then −6 kW for 5 min, +2 kW for 3 min (signal on)
    info = hpdrive.defrost_update(st, T0, True, _e(4 * 2 / 60 + 2 * 3 / 60, -6 * 5 / 60), DT, DAY)
    assert info["open"] and info["taken_kwh"] == pytest.approx(0.5) and info["balance_kwh"] < -0.5
    # recovery with +7 kW (signal off): two intervals repay it
    info = hpdrive.defrost_update(st, T0 + 600, False, _e(7 * DT), DT, DAY)
    assert info["open"]
    info = hpdrive.defrost_update(st, T0 + 1200, False, _e(7 * DT), DT, DAY)
    assert info["closed"] == "repaid" and info["rest_kwh"] == 0.0
    assert st["corr"] == 1.0                                         # nothing one-sided
    day = st["defrost_day"]
    assert day["count"] == 1 and day["taken_kwh"] == pytest.approx(0.5) and day["rest_kwh"] == 0.0


def test_back_to_back_defrosts_share_one_balance():
    st = {"last_demand_kw": 3.0}
    hpdrive.defrost_update(st, T0, True, _e(0.1, -0.6), DT, DAY)
    hpdrive.defrost_update(st, T0 + 600, False, _e(0.6), DT, DAY)          # recovery not finished ...
    info = hpdrive.defrost_update(st, T0 + 1200, True, _e(0.05, -0.5), DT, DAY)   # ... next defrost
    assert info["open"] and info["defrosts"] == 2 and st["defrost_day"]["count"] == 2
    assert info["taken_kwh"] == pytest.approx(1.1)


def test_rest_is_reported_but_not_booked_into_the_outlet():
    # the observer already sees the heat taken from the screed and C asks for more: booking the
    # rest again would count it twice (owner's night 2026-12-01: correction up to +2.3 K)
    config.set_option("defrost_recovery_grace_minutes", 30)
    st = {"last_demand_kw": 4.0, "corr": 0.0}
    hpdrive.defrost_update(st, T0, True, _e(0.1, -0.8), DT, DAY)
    for k in range(1, 4):                                            # recovery only at the wanted 4 kW
        info = hpdrive.defrost_update(st, T0 + 600 * k, False, _e(4 * DT), DT, DAY)
    info = hpdrive.defrost_update(st, T0 + 600 * 4, False, _e(4 * DT), DT, DAY)
    assert info["closed"] == "recovery_time_over" and info["rest_kwh"] > 0.5
    assert st["corr"] == 0.0 and st["defrost_day"]["rest_kwh"] == pytest.approx(info["rest_kwh"], abs=1e-3)


def test_running_feedback_frozen_while_the_event_is_open():
    st = {"defrost": {"open": True}, "corr": 0.5, "t": T0}
    out, info = hpdrive.drive(27.0, 3.0, False, supply=27.0, est={"status": "running"}, delivered_kw=-3.0,
                              st=st, now=T0 + 600)
    assert info["defrost_balance_open"] and st["corr"] == 0.5 and out == pytest.approx(27.5)


def test_running_feedback_resumes_soon_after_the_defrost_signal():
    # owner 2026-12-02 23:27: balance still open 30 min after the defrost, stage 3 delivered 6.6 kW
    # for 4.4 kW wanted – the feedback must work again 10 min after the signal
    st = {"defrost": {"open": True, "flag_end": T0 - 1200}, "corr": 2.45, "t": T0 - 600}
    out, info = hpdrive.drive(29.6, 4.43, False, supply=32.1, est={"status": "running", "gm_now": -349.0},
                              delivered_kw=6.6, st=st, now=T0)
    assert "defrost_balance_open" not in info and st["corr"] < 2.45 and info["feedback_p_k"] < -1.0
    assert out < 29.6 + 2.45 - 1.0


def test_cycle_books_the_defrost_while_blocked():
    config.set_option("defrost_status_entity", "binary_sensor.defrost")
    ha = FakeHA(BASE)
    ft = cycle.FloorTwin(ha)
    ft.run_cycle(T0)
    ft.ctrl.setdefault("hp", {})["last_demand_kw"] = 3.0
    ha.values["binary_sensor.defrost"] = "on"
    row = ft.run_cycle(T0 + 600)
    assert row["status"] == 2 and row["defrost"]["open"] and row["defrost"]["wanted_kw"] == 3.0


def test_wound_up_correction_is_reset_once():
    from floortwin import state as state_store
    ft = cycle.FloorTwin(FakeHA(BASE))
    ft.ctrl.setdefault("hp", {})["corr"] = 2.455
    ft.state.pop("hp_corr_reset_0262", None)
    ft._save()
    ft2 = cycle.FloorTwin(FakeHA(BASE))
    assert ft2.ctrl["hp"]["corr"] == 0.0 and state_store.load().get("controller") is not None
    ft2.ctrl["hp"]["corr"] = 1.0
    ft2._save()
    assert cycle.FloorTwin(FakeHA(BASE)).ctrl["hp"]["corr"] == 1.0          # only once


def test_defrost_counts_as_running():
    """0.26.4: negative heat during a defrost is no stop – the run continues without a start."""
    assert hpdrive.is_running(None, -4.0, defrost=True)
    assert not hpdrive.is_running(None, -4.0)
    assert not hpdrive.is_running({"status": "off"}, -4.0, defrost=True)      # explicit status wins


def test_plan_during_a_defrost_starts_no_new_run():
    """Owner's log 2026-12-03: every plan made during a defrost started a fresh 6-h run, so the
    planned stop vanished and came back with each defrost.  The plan now continues the run."""
    config.set_option("defrost_status_entity", "binary_sensor.defrost")
    config.set_option("storage_mode", "shadow")
    ha = FakeHA(BASE)
    ft = cycle.FloorTwin(ha)
    ft.run_cycle(T0)
    ha.values["binary_sensor.defrost"] = "on"
    ha.values["sensor.pth"] = -4000.0                       # heat taken from the floor
    row = ft.run_cycle(T0 + 600)
    assert row["status"] == 2
    assert row["storage"]["running_now"] is True
