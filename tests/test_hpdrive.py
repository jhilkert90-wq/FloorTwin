"""Heat pump drive via degree minutes (0.16.0) – the owner's 2026-12-01 afternoon."""

import math
from datetime import datetime, timezone

import pytest

from floortwin import config, cycle, hpdrive

from .fake_ha import BASE, FakeHA

T0 = datetime(2026, 12, 1, 12, 10, tzinfo=timezone.utc).timestamp()


def _est(gm_now, status="waiting", gm_start=-200.0, supply=24.2):
    return {"status": status, "gm_now": gm_now, "gm_start": gm_start, "gm_stop": 0.0, "supply": supply,
            "minutes_to_start": None}


def test_owner_case_start_within_the_allowed_delay():
    # 12:10: GM +100 (capped after the fireplace), water 24.2 °C, C wants 1.8 kW with outlet 25.3 °C
    assert hpdrive.minutes_to_start(_est(100.0), 24.2, 25.3) == pytest.approx(300 / 1.1)   # ≈ 4.5 h as seen
    st = {}
    out, info = hpdrive.drive(25.3, 1.8, False, supply=24.2, est=_est(100.0), delivered_kw=0.0, st=st, now=T0)
    assert info["phase"] == "waiting_for_start" and info["allowed_delay_min"] == pytest.approx(45.0)
    assert out == pytest.approx(24.2 + 300 / 45.0, abs=0.01) and info["minutes_to_start"] == pytest.approx(45.0, abs=0.5)
    # 30 minutes later, GM at −100: 15 minutes left → steeper push
    out, info = hpdrive.drive(25.3, 1.8, False, supply=24.2, est=_est(-100.0), delivered_kw=0.0, st=st,
                              now=T0 + 1800)
    assert info["waited_min"] == pytest.approx(30.0) and out == pytest.approx(24.2 + 100 / 15.0, abs=0.01)


def test_small_demand_waits_longer():
    out, info = hpdrive.drive(24.9, 0.75, False, supply=24.2, est=_est(100.0), delivered_kw=0.0, st={}, now=T0)
    assert info["allowed_delay_min"] == pytest.approx(90.0) and out == pytest.approx(24.2 + 300 / 90.0, abs=0.01)


def test_off_soft_when_stopped_deep_when_running():
    out, info = hpdrive.drive(21.5, 0.0, True, supply=25.0, est=_est(50.0), delivered_kw=0.0, st={}, now=T0)
    assert info["phase"] == "off" and out == pytest.approx(25.0 - config.HP_OFF_BELOW_SUPPLY_K)
    out, info = hpdrive.drive(21.5, 0.0, True, supply=29.0, est=_est(-250.0, "running"), delivered_kw=6.0,
                              st={}, now=T0)
    assert info["phase"] == "stopping" and out == 21.5


def test_running_shortfall_raises_the_outlet_and_surplus_lowers_it():
    st = {}
    for k in range(7):                                   # 1 h, wanted 3 kW, delivered 1 kW
        out, info = hpdrive.drive(27.0, 3.0, False, supply=27.0, est=_est(-210.0, "running"), delivered_kw=1.0,
                                  st=st, now=T0 + 600 * k)
    assert info["phase"] == "running" and info["correction_k"] == pytest.approx(2.0, abs=0.01)
    assert info["feedback_p_k"] == pytest.approx(2.0 * hpdrive.FEEDBACK_P_K_PER_KW) and out == pytest.approx(29.0 + info["feedback_p_k"], abs=0.01)
    for k in range(7, 13):                               # then 1 h with 2 kW too much
        out, info = hpdrive.drive(27.0, 3.0, False, supply=26.5, est=_est(-300.0, "running"), delivered_kw=5.0,
                                  st=st, now=T0 + 600 * k)
    assert info["correction_k"] == pytest.approx(0.0, abs=0.01)


def test_without_sensor_the_push_grows_with_the_heat_not_delivered():
    st = {}
    outs = [hpdrive.drive(25.0, 2.0, False, supply=24.0, est=None, delivered_kw=0.0, st=st, now=T0 + 600 * k)[0]
            for k in range(4)]
    assert outs[0] == pytest.approx(25.0) and outs[-1] > outs[1] > 25.0
    assert not hpdrive.is_running(None, 0.1) and hpdrive.is_running(None, 2.0)


def test_cycle_uses_the_sensor_and_skips_the_step_limit_for_the_start():
    config.set_option("hp_start_estimate_entity", "sensor.wp_start")
    values = dict(BASE)
    values["sensor.wp_start"] = "273"
    ha = FakeHA(values)
    ha.attributes = getattr(ha, "attributes", {})
    states_attr = {"status": "waiting", "gm_now": 100, "gm_start": -200, "gm_stop": 0,
                   "supply_actual_c": float(BASE["sensor.supply"]), "required_supply_c": 25.3}
    orig = ha.get_all_states

    def states():
        s = orig()
        s["sensor.wp_start"] = {"state": "273", "attributes": states_attr}
        return s

    ha.get_all_states = states
    ft = cycle.FloorTwin(ha)
    ft.run_cycle(T0)
    row = ft.run_cycle(T0 + 600)
    hp = row["C"]["hp"]
    assert hp["sensor"] and hp["gm_now"] == 100 and hp["phase"] == "waiting_for_start"
    assert row["C"]["outlet"] > row["C"]["outlet_model"] + 1.0                 # pushed above the model outlet
    assert "start_push" in row["C"]["steps"] and row["C"]["outlet"] <= config.CLAMP_MAX_ABS


def test_owner_morning_start_follows_the_storage_plan():
    # 2026-12-02 08:43: GM +100, water 25.5 °C, plan 0.17 / 2.1 / 3.9 / 4.6 kW – heat needed from the next hour
    est = _est(100.0, supply=25.5)
    out, info = hpdrive.drive(24.55, 0.168, False, supply=25.5, est=est, delivered_kw=0.0, st={}, now=T0,
                              plan_heat_kw=[0.168, 2.101, 3.925, 4.583])
    assert info["plan_due_min"] == 60.0 and info["remaining_min"] == pytest.approx(60.0)
    assert out == pytest.approx(25.5 + 300 / 60.0, abs=0.01) and info["minutes_to_start"] == pytest.approx(60.0, abs=0.5)
    # without the plan: the small heat of this hour alone would allow ~400 min (the old behaviour)
    _, old = hpdrive.drive(24.55, 0.168, False, supply=25.5, est=est, delivered_kw=0.0, st={}, now=T0)
    assert old["allowed_delay_min"] > 300


def test_plan_without_big_hours_keeps_the_normal_delay():
    out, info = hpdrive.drive(24.9, 0.75, False, supply=24.2, est=_est(100.0), delivered_kw=0.0, st={}, now=T0,
                              plan_heat_kw=[0.75, 0.8, 0.9, 1.0])
    assert info["plan_due_min"] is None and info["remaining_min"] == pytest.approx(90.0)


def test_step_limit_only_where_it_protects():
    assert hpdrive.step_limit_free("waiting_for_start", 30.0, 26.0)
    assert hpdrive.step_limit_free("stopping", 21.5, 24.8)         # shutting down at once
    assert hpdrive.step_limit_free("off", 25.0, 22.5)              # soft off up towards the supply
    assert not hpdrive.step_limit_free("running", 30.0, 26.0)      # running: step limit protects
    assert not hpdrive.step_limit_free("stopping", 26.0, 24.8)
    assert not hpdrive.step_limit_free("off", 22.0, 22.5)
    assert not hpdrive.step_limit_free("waiting_for_start", 30.0, None)


def test_running_with_heat_wanted_does_not_steer_to_the_stop():
    # owner 2026-12-02 11:05–13:06: wanted ~1.4 kW, the smallest stage delivered 2.05 kW
    st = {"corr": -1.0, "t": T0}
    out, info = hpdrive.drive(25.5, 1.4, False, supply=27.4, est=_est(-197.0, "running"), delivered_kw=2.05,
                              st=st, now=T0 + 600)
    below = (197.0 - hpdrive.RUN_STOP_MARGIN_GM) / hpdrive.RUN_MIN_TO_STOP_MIN    # GM deep: may rise faster
    assert out == pytest.approx(27.4 - below) and info["run_floor"] == "below_supply"
    assert st["corr"] == pytest.approx(-1.0)                     # anti-windup: frozen, never raised by the floor
    out, info = hpdrive.drive(25.5, 1.4, False, supply=27.5, est=_est(-30.0, "running"), delivered_kw=2.05,
                              st=st, now=T0 + 1200)
    assert out == pytest.approx(27.5) and info["run_floor"] == "at_supply"   # GM stay below 0: keeps running
    # no heat wanted: the stop is allowed
    out, info = hpdrive.drive(21.5, 0.0, True, supply=27.5, est=_est(-30.0, "running"), delivered_kw=2.05,
                              st=st, now=T0 + 1800)
    assert info["phase"] == "stopping" and out == 21.5


def test_plan_start_deadline_uses_the_plan_minimum_per_hour():
    # profile minimum 1.7 kW in mild weather: a planned 1.8-kW hour is a real run (option says 2.0)
    config.set_option("hp_min_heat_kw", 2.0)
    _, info = hpdrive.drive(24.9, 0.3, False, supply=24.2, est=_est(100.0), delivered_kw=0.0, st={}, now=T0,
                            plan_heat_kw=[0.3, 1.8, 1.8], plan_min_kw=[1.7, 1.7, 1.7])
    assert info["plan_due_min"] == 60.0
    _, old = hpdrive.drive(24.9, 0.3, False, supply=24.2, est=_est(100.0), delivered_kw=0.0, st={}, now=T0,
                           plan_heat_kw=[0.3, 1.8, 1.8])
    assert old["plan_due_min"] is None


class Nibe:
    """Minimal NIBE (owner 2026-12-02): GM += supply − setpoint per minute (−349…+100), start at
    −200, stages by "Startdifferenz Zusatzheizung" 150, stage heat 2.2 / 4.3 / 6.5 kW."""
    GS, DM, KW = -200.0, 150.0, 0.92
    STAGE_KW = {0: 0.0, 1: 2.2, 2: 4.3, 3: 6.5}

    def __init__(self, gm, stage, supply, screed=24.6):
        self.gm, self.stage, self.supply, self.screed, self.stops = gm, stage, supply, screed, 0

    def minute(self, setpoint):
        self.gm = min(100.0, max(-349.0, self.gm + self.supply - setpoint))
        s, g, gs, dm = self.stage, self.gm, self.GS, self.DM
        if s == 0 and g <= gs:
            s = 1
        if s > 0 and g > 0:
            s, self.stops = 0, self.stops + 1
        if s == 1 and g < gs - dm / 2:
            s = 2
        if s == 2 and g < gs - dm * 3 / 4:
            s = 3
        if s == 3 and g > gs - dm / 2:
            s = 2
        if s == 2 and g > gs - dm / 4:
            s = 1
        self.stage = s
        q = self.STAGE_KW[s]
        self.supply += (self.screed + (q / self.KW if q else 0.3) - self.supply) / 5.0
        return q

    def est(self):
        return {"status": "running" if self.stage else "waiting", "gm_now": self.gm, "gm_start": self.GS,
                "gm_stop": 0.0, "supply": self.supply, "minutes_to_start": None}


@pytest.mark.parametrize("want", [3.0, 4.0])
def test_high_stage_after_a_defrost_comes_down(want):
    """Owner 2026-12-02 21:27: after a defrost GM −349 (stage 3, 6.5 kW) for a wanted ~4 kW; the
    setpoint stayed at supply − 0.5 K and the corrections piled up to 32 °C. Now the delivered heat
    over 6 h matches the wanted heat within 10 % and the compressor keeps running."""
    hp, st, delivered, total = Nibe(-349.0, 3, 31.7), {"corr": 0.0}, None, 0.0
    for k in range(36):
        raw = hp.screed + want / hp.KW
        out, info = hpdrive.drive(raw, want, False, supply=hp.supply, est=hp.est(), delivered_kw=delivered,
                                  st=st, now=T0 + 600 * k)
        delivered = sum(hp.minute(out) for _ in range(10)) / 10.0
        total += delivered / 6.0
        if k == 3:
            assert hp.stage < 3                                  # out of stage 3 within 40 min
    assert total == pytest.approx(6 * want, rel=0.1) and hp.stops == 0


def test_no_step_limit_down_while_delivering_too_much():
    # owner 2026-12-02 23:49: model 29.7 °C, held 32.3 °C from the defrost, 6.05 kW for 4.49 kW wanted
    assert hpdrive.too_much({"phase": "running", "delivered_kw": 6.05, "demand_kw": 4.49})
    assert not hpdrive.too_much({"phase": "running", "delivered_kw": 4.6, "demand_kw": 4.49})
    assert hpdrive.step_limit_free("running", 29.7, 32.3, surplus=True)
    assert not hpdrive.step_limit_free("running", 29.7, 32.3, surplus=False)
    assert not hpdrive.step_limit_free("running", 33.0, 32.3, surplus=True)      # up stays limited


def test_min_heat_from_the_profile_sets_the_start_delay():
    config.set_option("hp_min_heat_kw", 2.1)
    _, info = hpdrive.drive(25.0, 1.0, False, supply=24.2, est=_est(100.0), delivered_kw=0.0, st={}, now=T0,
                            min_heat_kw=2.4)
    assert info["min_heat_kw"] == 2.4 and info["allowed_delay_min"] == pytest.approx(45.0 * 2.4)
    _, info = hpdrive.drive(25.0, 1.0, False, supply=24.2, est=_est(100.0), delivered_kw=0.0, st={}, now=T0)
    assert info["min_heat_kw"] == 2.1
