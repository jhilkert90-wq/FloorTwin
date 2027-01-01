"""0.125.0: controller C's forecast, the displays while it is in charge, and the degree minutes from sensor or option."""
import json
from datetime import datetime, timedelta, timezone

import numpy as np
import pytest

from floortwin import cforecast, config, ctune, cycle, freqlimit, hpdrive, hpsim, planeval
from floortwin import model as tn
from floortwin.web import data, why

from .fake_ha import BASE, FakeHA
from .test_dhw_gm import _fake_plan, _t
from .test_web import _row, _write_log

P = tn.TwoNodeParams(kv=0.0)


# ------------------------------------------------------------------ degree minutes: sensor, then option
def _est(**attrs):
    config.set_option("hp_start_estimate_entity", "sensor.gm")
    return hpdrive.read_start_estimate({"sensor.gm": {"state": "unknown", "attributes": attrs}})


def test_the_sensor_comes_before_the_options():
    config.set_option("hp_gm_start", -60)
    config.set_option("hp_gm_aux_start_difference", 300)
    e = _est(gm_now=-10, gm_start=-200, gm_stop=5, gm_aux_start_difference=100)
    assert (e["gm_start"], e["gm_stop"], e["gm_aux"]) == (-200.0, 5.0, 100.0)
    assert freqlimit.gm_target(e, "cap") == -280.0                       # 20 above −200 − 100
    e = _est(gm_now=-10)
    assert (e["gm_start"], e["gm_stop"], e["gm_aux"]) == (-60.0, 0.0, 300.0)
    config.set_option("hp_gm_start", 0)                                  # neither knows it: as before
    assert _est(gm_now=-10)["gm_start"] is None and _est() is None


def test_the_emulator_starts_and_stops_with_these_values():
    config.set_option("hp_gm_start", -60)
    assert hpsim.limits() == {"start": -60.0, "stop": 0.0, "aux": 150.0}
    assert hpsim.limits({"start": -400, "stop": -20})["start"] == -400.0
    config.set_option("hp_gm_start", 0)
    assert hpsim.limits()["start"] == hpsim.GM_START
    assert hpsim.limits({"start": -100, "stop": -150})["stop"] == 0.0     # impossible
    for start, minutes in ((-60.0, 20), (-400.0, 90)):
        hp = hpsim.HeatPump(25.0, False, {"start": start, "stop": 0.0, "aux": 150.0})
        hp.minutes(minutes - 8, 30.0, 25.0, 1.0, 2.0, 6.0, 6.0)
        assert not hp.running or minutes == 20
        hp.minutes(8, 30.0, 25.0, 1.0, 2.0, 6.0, 6.0)
        assert hp.running


def test_the_values_of_the_sensor_are_kept_for_the_nightly_replay():
    config.set_option("hp_start_estimate_entity", "sensor.gm")
    st = {}
    cforecast.remember_gm(st, {"sensor.gm": {"attributes": {"gm_now": 3, "gm_start": -200}}})
    assert st == {"hp_gm": {"start": -200.0}}
    cforecast.remember_gm(st, {})                                        # sensor away: the last ones stay
    assert st["hp_gm"]["start"] == -200.0


# ------------------------------------------------------------------ the forecast
def _run(**kw):
    a = dict(room=22.7, screed=23.9, target=22.3, ta=np.full(144, 4.0), known=0.3, true=0.3, running=True, delivered=2.0,
             supply=26.0, setpoint=26.0)
    a.update(kw)
    return cforecast.run(P, **a)


def test_a_warm_room_runs_at_the_smallest_output_or_pauses():
    r = _run()
    assert len(r["heat_kw"]) == len(r["room_end_of_hour"]) == len(r["supply"]) == 24
    low = config.HP_MIN_HEAT_KW
    assert all(q == 0.0 or q >= 0.0 for q in r["heat_kw"]) and max(r["heat_kw"]) < low + 1.5
    assert r["room_end_of_hour"][-1] < 22.6 and abs(r["room_end_of_hour"][-1] - 22.3) < 0.25
    assert [s is None for s in r["supply"]] == [q <= cforecast.RUNNING_KW for q in r["heat_kw"]]


def test_hot_water_and_missing_heat_count():
    dry, wet = _run(room=22.0), _run(room=22.0, blocked=cforecast.blocked_steps([0, 0, 1.0], 144))
    assert wet["heat_kw"][2] == 0.0 < dry["heat_kw"][2]
    assert _run(true=0.8)["room_end_of_hour"][-1] > _run()["room_end_of_hour"][-1]
    assert cforecast.blocked_steps([0.5], 12).tolist() == [1, 1, 1] + [0] * 9


def test_the_replay_of_the_nights_is_the_same_as_before():
    n = 288
    d = ctune.Replay(ta=np.full(n, 3.0), known=np.full(n, 0.2), true=np.full(n, 0.2), dist=np.zeros(n), slow=np.zeros(n),
                     fire=np.zeros(n), dhw=np.zeros(n), sink=np.zeros(n), q_min=np.full(n, 1.5), q_max=np.full(n, 6.0),
                     count=np.ones(n, dtype=bool), target=22.0)
    r = ctune.simulate(d, P, (2.0, 12.0, 2.5))
    assert abs(r["room"][-100:].mean() - 22.0) < 0.1 and r["room"][0] == 22.0


# ------------------------------------------------------------------ the control cycle
@pytest.mark.parametrize("mode", ["shadow", "off", "active"])
def test_the_cycle_logs_it_only_while_controller_c_heats(monkeypatch, mode):
    from floortwin import storage
    config.set_option("storage_mode", mode)
    monkeypatch.setattr(storage, "plan", lambda *a, **k: _fake_plan([2.0] * 24))
    ha, t0 = FakeHA(dict(BASE)), _t(10)
    ft = cycle.FloorTwin(ha)
    ft.observer.state.update(t=t0 - 600, x=[22.3, 24.5, 0.0], P=[[4e-4, 0, 0], [0, 0.05, 0], [0, 0, 1e-4]])
    row = ft.run_cycle(t0)
    if mode == "active":
        assert row["C"]["source"] == "storage" and "c_forecast" not in row
    else:
        assert row["C"]["source"] == "C" and len(row["c_forecast"]["heat_kw"]) == 24


# ------------------------------------------------------------------ the pages
def _c_rows(age_min=0, **extra):
    t0 = datetime(2026, 12, 30, 13, 23, tzinfo=timezone.utc)
    cf = {"heat_kw": [2.0] * 20 + [0.0] * 4, "room_end_of_hour": [22.5] * 24, "screed_end_of_hour": [24.0] * 24,
          "supply": [26.0] * 24, "outdoor": [4.0] * 24, "target": [22.4] * 24, "starts": 0}
    rows = [_row(t0 - timedelta(minutes=10 * i)) for i in range(12, 0, -1)] + [_row(t0)]
    for r in rows[-1 - age_min // 10:]:
        r["C"] = dict(r["C"], source="C", power_kw=0.76, off=False)
        r["C"]["hp"] = dict(r["C"]["hp"], delivered_kw=2.05)
    rows[-1 - age_min // 10]["c_forecast"] = cf
    rows[-1].update(extra)
    _write_log(rows)
    return rows


def test_the_charts_show_controller_c_and_the_plan_as_comparison():
    rows = _c_rows()
    tl = data.timeline(24)
    assert tl["controls"] == "C" and [p["heat"] for p in tl["plan"]] == [2.0] * 20 + [0.0] * 4
    n = len(rows[-1]["storage"]["heat_kw"])
    assert [p["base"] for p in tl["plan"]][:n] == rows[-1]["storage"]["heat_kw"][:24]
    assert tl["plan"][0]["price"] == 37.5 and tl["plan"][0]["target"] == 22.4 and tl["band"]["c_k"] == 0.2
    assert tl["history"][0]["ctl"] == "storage" and tl["history"][-1]["ctl"] == "C"


def test_without_a_storage_plan_the_forecast_is_there_too():
    config.set_option("storage_mode", "off")
    rows = _c_rows()
    for r in rows:
        r.pop("storage")
    _write_log(rows)
    tl = data.timeline(24)
    assert len(tl["plan"]) == 24 and tl["plan"][0]["base"] is None and not tl["has_plan"]
    json.dumps(tl)


def test_an_old_or_missing_forecast_never_shows_the_plans_pauses():
    rows = _c_rows(age_min=100)
    rows[-1]["storage"]["baseline_heat_kw"] = [1.1] * 24
    _write_log(rows)
    tl = data.timeline(24)
    assert tl["controls"] == "C" and {p["heat"] for p in tl["plan"]} == {1.1}


def test_the_plan_in_charge_looks_as_before():
    t0 = datetime(2026, 12, 30, 13, 23, tzinfo=timezone.utc)
    row = _row(t0)
    _write_log([row])
    tl = data.timeline(24)
    assert tl["controls"] == "storage" and [p["heat"] for p in tl["plan"]] == row["storage"]["heat_kw"]


def test_the_words_say_who_controls():
    items = why.explain(_c_rows()[-1])
    assert items[0]["key"] == "Regler C" and "0,8 kW" in items[0]["text"] and "2,0" in items[0]["text"]
    assert "würde" in items[1]["text"] and "steuert nicht" in items[1]["text"]
    assert why.explain(_row(datetime(2026, 12, 30, tzinfo=timezone.utc)))[0]["key"] == "Speicherplan"


def test_every_hour_is_judged_by_the_band_of_its_control():
    def r(k, room, source):
        return {"_t": 600.0 * k, "target": 22.0, "meas": {"room": room}, "C": {"source": source} if source else {}}
    rows = [r(k, 22.4, "storage") for k in range(6)] + [r(k, 22.4, "C") for k in range(6, 11)] + [r(11, 22.4, None)]
    assert planeval.band_comfort(rows, 0.1, 0.5, c_k=0.2)["share"] == pytest.approx(0.5)
    assert planeval.band_comfort(rows, 0.1, 0.5)["share"] == 1.0


# ------------------------------------------------------------------ 0.140.1: the decided hot water, not the storage plan's
def _with_plans_charge(rows, **dhw):
    """The storage plan, which only compares, has its charge in hour 3; ``dhw``: what FloorTwin decided."""
    rows[-1]["storage"].update(heat_kw=[2.0] * 24, dhw_heat_kw=[0.0] * 3 + [5.0] + [0.0] * 20,
                               dhw_occ=[0.0] * 3 + [1.0] + [0.0] * 20, dhw_start_h=3.0)
    rows[-1]["dhw"] = dhw
    _write_log(rows)
    return data.timeline(24)


@pytest.mark.parametrize("mode", ["shadow", "off"])
@pytest.mark.parametrize("forecast", [True, False])
def test_the_charts_show_the_charge_that_will_come(mode, forecast):
    config.set_option("storage_mode", mode)
    rows = _c_rows()
    if not forecast:
        rows[-1].pop("c_forecast")
    at = datetime.fromisoformat(rows[-1]["ts"])
    tl = _with_plans_charge(rows, status="planned", planned_start=(at + timedelta(hours=12.5)).isoformat(), duration_h=1.0,
                            heat_kwh=5.0, source="cheapest")
    assert {h: (p["dhw_occ"], p["dhw"]) for h, p in enumerate(tl["plan"]) if p["dhw_occ"]} == {12: (0.5, 2.5), 13: (0.5, 2.5)}
    assert datetime.fromisoformat(tl["dhw_window"]["start"]) == at + timedelta(hours=12.5)
    tl = _with_plans_charge(rows, status="no_demand")
    assert not any(p["dhw"] for p in tl["plan"]) and tl["dhw_window"] is None
    tl = _with_plans_charge(rows, status="running", duration_h=0.5, heat_kwh=2.5)
    assert tl["plan"][0]["dhw_occ"] == 0.5 and not any(p["dhw"] for p in tl["plan"][1:])


def test_with_the_storage_plan_in_charge_its_own_charge_stays():
    config.set_option("storage_mode", "active")
    rows = _c_rows()
    rows[-1].pop("c_forecast")
    rows[-1]["C"]["source"] = "storage"
    tl = _with_plans_charge(rows, status="planned", planned_start=rows[-1]["ts"], duration_h=1.0, source="storage_plan")
    assert [h for h, p in enumerate(tl["plan"]) if p["dhw"]] == [3] and tl["controls"] == "storage"
