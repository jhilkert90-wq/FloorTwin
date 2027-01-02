"""0.141.0: controller C by the course of the forecast, the plan aims higher around a fire (``forecast_course``)."""
import json
import time
from datetime import datetime, timezone

import numpy as np
import pytest

from floortwin import cforecast, config, controller, ctune, cycle, development, foresight, loadforecast, storage
from floortwin import model as tn

from .fake_ha import FakeHA, House

P = tn.TwoNodeParams(kv=0.0)
N = 72
COLD, LITTLE = np.full(N, 2.0), np.full(N, 0.2)
SLAB = tn.steady_state(P, 22.3, 2.0, 0.2)["slab"]
STEADY = tn.steady_state(P, 22.3, 2.0, 0.2)["power_kw"]


def _c(kw=2.0, i_part=0.0):
    return {"power_kw": kw, "off": kw <= 0, "i_part": i_part, "limited": None, "outlet_raw": 27.0, "slab_target": SLAB}


def test_a_house_at_rest_gets_its_steady_heat():
    q = foresight.course(P, 22.3, SLAB, 22.3, COLD, LITTLE)
    assert len(q) == foresight.HOURS and q == pytest.approx(np.full(len(q), STEADY), abs=0.05)
    c = foresight.apply(P, _c(), 22.3, SLAB, 22.3, COLD, LITTLE, 0.0, 1.5, 6.0)
    assert c["power_kw"] == pytest.approx(STEADY, abs=0.05) and not c["off"]
    assert c["outlet_raw"] == pytest.approx(SLAB + c["power_kw"] / P.kw, abs=0.01)
    assert c["slab_target"] == pytest.approx(SLAB, abs=0.05) and c["course"]["mean_kw"] == 2.0
    # what the return valves take comes on top; a short forecast goes on with its last value
    assert foresight.course(P, 22.3, SLAB, 22.3, COLD, LITTLE, 0.4)[0] == pytest.approx(STEADY + 0.4, abs=0.05)
    assert foresight.course(P, 22.3, SLAB, 22.3, COLD[:12], LITTLE[:12], [0.0]) == pytest.approx(q)


def test_the_integral_raises_the_heat():
    low, high = (foresight.apply(P, _c(i_part=i), 22.3, SLAB, 22.3, COLD, LITTLE, 0.0, 0.5)["power_kw"] for i in (0.0, 0.1))
    assert high > low + 0.1


def test_the_end_of_a_fire_is_seen_and_the_average_is_not():
    """3 kW for two hours: the average asks for little now; by its course the heat goes on at the smallest stage."""
    gain = LITTLE.copy()
    gain[:12] += 3.0
    c = foresight.apply(P, _c(0.0), 22.35, SLAB, 22.3, COLD, gain, 0.0, 1.5)
    assert c["power_kw"] >= 1.5 and not c["off"]
    warm = foresight.apply(P, _c(1.0), 23.3, SLAB + 1.0, 22.3, np.full(N, 12.0), np.full(N, 2.0), 0.0, 1.5)
    assert warm["off"] and warm["power_kw"] == 0.0 and warm["outlet_raw"] == pytest.approx(SLAB + 1.0 - config.OFF_MARGIN_K, abs=0.01)


def test_the_heat_pumps_limits():
    q = np.array([0.1, 2.0, 2.0, 2.0])
    assert foresight.demand(q, 1.5) == 1.5 and foresight.demand(np.array([0.1, 0.1, 0.1, 0.1]), 1.5) == 0.0
    assert foresight.demand(np.array([3.0, 0.0, 0.0, 0.0]), 1.5) == 3.0
    c = foresight.apply(P, _c(), 20.0, 21.0, 22.3, np.full(N, -10.0), LITTLE, 0.0, 1.5, 4.0)
    assert c["power_kw"] == 4.0
    assert foresight.apply(P, _c(), 20.0, 21.0, 22.3, np.full(N, -10.0), LITTLE, 0.0, 1.5)["power_kw"] <= P.p_max


def _forecast(**kw):
    gain = np.full(144, 0.2)
    gain[:30] += 2.0
    return cforecast.run(P, room=22.35, screed=SLAB, target=22.3, ta=np.full(144, 2.0), known=gain, true=gain, running=True, delivered=2.0,
                         supply=SLAB + 2.0, setpoint=SLAB + 2.0, est={"gm_now": -210.0, "gm_start": -200.0, "gm_stop": 0.0},
                         state={"i": 0.0, "ti": 12.0}, **kw)


def test_the_forecast_on_the_pages_does_the_same_without_the_peak():
    before = _forecast()
    config.set_option("forecast_course", True)
    after = _forecast()
    assert min(after["room_end_of_hour"]) >= min(before["room_end_of_hour"]) - 0.01
    assert max(after["heat_kw"]) < max(before["heat_kw"]) - 0.3


def test_the_weekly_tuning_keeps_to_the_average():
    n = 3 * 144
    d = ctune.Replay(ta=np.full(n, 3.0), known=np.full(n, 0.2), true=np.full(n, 0.2), dist=np.zeros(n), slow=np.zeros(n), fire=np.zeros(n),
                     dhw=np.zeros(n), sink=np.zeros(n), q_min=np.full(n, 1.5), q_max=np.full(n, 6.0), count=np.ones(n, dtype=bool), target=22.3)
    old = ctune.simulate(d, P, (2.0, 12.0, 2.5))["heat"]
    config.set_option("forecast_course", True)
    assert ctune.simulate(d, P, (2.0, 12.0, 2.5))["heat"] == pytest.approx(old)


def test_the_demand_after_hot_water_follows_the_same_rule():
    args = (P, {"i": 0.0, "ti": 12.0}, 22.3, SLAB, 22.3, np.full(100, 2.0), np.full(100, 0.2), 0.0)
    config.set_option("forecast_course", True)
    kw = controller.demand_ahead(*args, start_h=1.0)
    assert kw > STEADY and kw != controller.demand_ahead(*args, start_h=1.0, course=False)


# ------------------------------------------------------------------ the storage plan
def test_the_plan_aims_higher_around_a_fire_only():
    now = 1_000_000.0
    assert foresight.fire_lift_k(now, now) == 0.0
    config.set_option("forecast_course", True)
    assert foresight.fire_lift_k(now, now - 3600.0) == foresight.FIRE_LIFT_K
    assert foresight.fire_lift_k(now, None) == 0.0 == foresight.fire_lift_k(now, now - 13 * 3600.0)
    ta, gain = np.full(144, 2.0), np.full(144, 0.2)
    a = dict(room=22.3, screed=SLAB, ta=ta, gain=gain, target=22.3, prices=[0.45] * 16 + [0.1] * 8, pv_surplus_kw=[0.0] * 24, cop=[4.0] * 24,
             baseline_heat=loadforecast.simulate_heat(P, 22.3, SLAB, ta, gain, 22.3), running_now=True)
    plain, more = storage.plan(P, **a), storage.plan(P, fire_lift_k=0.1, **a)
    assert more["band"]["fire_lift_k"] == 0.1 and plain["band"]["fire_lift_k"] == 0.0
    assert more["band"]["reserve_max_k"] == plain["band"]["reserve_max_k"] and more["target_shift_k"] is None
    assert more["band"]["low"] == plain["band"]["low"]
    assert min(more["room_end_of_hour"][2:22]) > min(plain["room_end_of_hour"][2:22]) + 0.03


# ------------------------------------------------------------------ the control cycle, in every mode
@pytest.mark.parametrize("mode", ["active", "shadow", "off"])
@pytest.mark.parametrize("on", [False, True])
def test_every_mode_after_a_fire(caplog, mode, on):
    config.set_option("storage_mode", mode)
    config.set_option("forecast_course", on)
    ha = FakeHA()
    house = House(ha, room=22.3, outdoor=2.0)
    ft = cycle.FloorTwin(ha)
    now = datetime(2026, 12, 3, 20, 0, tzinfo=timezone.utc).timestamp()
    ft.observer.state.update(t=now - 600, x=[house.tr, house.ts, 0.0], P=[[4e-4, 0, 0], [0, 0.05, 0], [0, 0, 1e-4]])
    ha.values["binary_sensor.fire"] = "on"
    rows = [ft.run_cycle(now)]
    ha.values["binary_sensor.fire"] = "off"
    for k in range(1, 4):
        house.advance()
        rows.append(ft.run_cycle(now + 600.0 * k))
    assert not [r for r in caplog.records if r.exc_info]
    for r in rows:
        c = r["C"]
        assert c["source"] == ("storage" if mode == "active" else "C") and c["course"]["used"] is on
        assert config.CLAMP_MIN_ABS <= c["outlet"] <= config.CLAMP_MAX_ABS
        if mode != "active":                                         # both ways in the log, the one in force counts
            assert c["course"]["kw"] is not None and c["course"]["mean_kw"] is not None
            if not any(c.get(k) for k in ("pause_held_min", "start_kept", "after_dhw")):
                assert c["power_kw"] == pytest.approx(c["course"]["kw" if on else "mean_kw"])
    assert ft.state["fire_seen"] == now
    if mode != "off":
        assert ft.plan_args["fire_lift_k"] == (foresight.FIRE_LIFT_K if on else 0.0)
        assert storage.load_inputs()["fire_lift_k"] == ft.plan_args["fire_lift_k"]


def test_without_a_solution_the_average_decides(monkeypatch):
    config.set_option("storage_mode", "off")
    config.set_option("forecast_course", True)
    ha = FakeHA()
    house = House(ha, room=22.3, outdoor=2.0)
    ft = cycle.FloorTwin(ha)
    now = datetime(2026, 12, 3, 20, 0, tzinfo=timezone.utc).timestamp()
    ft.observer.state.update(t=now - 600, x=[house.tr, house.ts, 0.0], P=[[4e-4, 0, 0], [0, 0.05, 0], [0, 0, 1e-4]])

    def broken(*a, **k):
        raise RuntimeError("no solution")
    monkeypatch.setattr("scipy.optimize.nnls", broken)
    c = ft.run_cycle(now)["C"]
    assert c["power_kw"] > 0.5 and c["course"] == {"used": True}


def test_the_card_judges_by_who_heated(tmp_path):
    development._COURSE.clear()
    assert "beginnt" in development.course_results()["text"]
    now = time.time()
    rows = [{"ts": datetime.fromtimestamp(now - 600 * (30 - k), tz=timezone.utc).isoformat(),
             "C": {"source": "storage" if k < 10 else "C", "error": 0.2 if k >= 24 else 0.0,
                   "course": {"used": k >= 20} if k < 10 else {"used": k >= 20, "kw": 2.0, "mean_kw": 0.0 if k % 2 else 3.0}}} for k in range(30)]
    (tmp_path / "floortwin").mkdir(exist_ok=True)
    (tmp_path / "floortwin" / "floortwin_log.jsonl").write_text("\n".join(json.dumps(r) for r in rows) + "\n")
    development._COURSE.clear()
    card = development.course_results()
    assert [r[:2] for r in card["rows"]] == [["Regler C", "aus"], ["Regler C", "an"], ["Speicherplan", "aus"]]
    assert card["rows"][1][3] == "1,0 h" and card["rows"][0][3] == "0,0 h"
    assert card["more"][0]["rows"][2] == ["Zeit ohne Bedarf", "50,0 %", "0,0 %"]
    development._COURSE.clear()
