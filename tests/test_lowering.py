"""0.112.0: the lowering log – the plan at the start of a lowering against what followed, split into the causes."""

import json
import os
from dataclasses import replace
from datetime import datetime, timezone

import numpy as np
import pytest

from floortwin import config, cycle, development, forecast, lowering, observer, overshoot, violations
from floortwin import model as tn
from floortwin.observer import active_params

from .fake_ha import BASE, FakeHA

T0 = datetime(2026, 12, 10, 1, 0, tzinfo=timezone.utc).timestamp()
HOURS = 24


@pytest.fixture(autouse=True)
def _fresh():
    lowering.reset()
    yield
    lowering.reset()


def _write(path, hours=16, start=22.4, extra_kw=0.0, colder_k=0.0, pv_kw=0.0, valve=0.0, lack_kw=0.0, fire=0.0, price=None,
           drop=()):
    """A house that is the model: the plan pauses, the measured inputs differ from it as asked."""
    p = active_params()[0]
    n = HOURS * 6
    ts0 = float(tn.steady_state(p, start, 0.0, p.q0)["slab"])
    price = price or [0.2, 0.2, 0.3, 0.4, 0.4, 0.4, 0.4, 0.4] + [0.2] * 16
    heat_h = np.array([0.0] * 8 + [6.0] * 16)
    zero = np.zeros(n)
    plan = tn.simulate(p, start, ts0, zero, zero + p.q0, power=np.repeat(heat_h, 6), valve=zero)[0][5::6]
    ta = zero - colder_k
    gain = np.asarray(tn.gains_kw(p, zero + pv_kw, afternoon_share=tn.afternoon(T0 + (np.arange(n) + 0.5) * 600.0))) - lack_kw
    room = np.concatenate([[start], tn.simulate(p, start, ts0, ta, gain, power=np.repeat(heat_h, 6) + extra_kw,
                                                valve=zero + valve)[0]])
    rows = []
    for k in range(hours * 6 + 1):
        h = k // 6
        roll = {"room_end_of_hour": list(plan[h:]), "heat_kw": list(heat_h[h:]), "price": price[h:],
                "outdoor": [0.0] * (HOURS - h), "pv_kw": [0.0] * (HOURS - h), "valve_share": [0.0] * (HOURS - h)}
        rows.append({"type": "cycle", "ts": datetime.fromtimestamp(T0 + 600 * k, tz=timezone.utc).isoformat(),
                     "meas": {"room": float(room[k]), "outdoor": -colder_k, "pv_kw": pv_kw, "sun": 0.0, "valve": valve,
                              "fireplace": fire},
                     "state": {"room": float(room[k])}, "observer": {"airing": False},
                     "energy": {"heat_kwh": float((heat_h[max(k - 1, 0) // 6] + extra_kw) / 6.0)}, "storage": roll})
    path.write_text("\n".join(json.dumps(r) for i, r in enumerate(rows) if i not in drop) + "\n")
    return T0 + hours * 3600.0


def _run(path, now):
    config.set_option("lowering_log", True)
    lowering.maybe_update(str(path), now, force=True)
    return [r for r in lowering.records() if r["kind"] == "lowering"]


def test_off_it_writes_nothing(tmp_path):
    now = _write(tmp_path / "log.jsonl")
    assert config.DEFAULTS["lowering_log"] is False
    config.set_option("lowering_log", False)
    assert lowering.maybe_update(str(tmp_path / "log.jsonl"), now, force=True) is None and lowering.records() == []


def test_a_lowering_as_planned_has_no_error(tmp_path):
    r = _run(tmp_path / "log.jsonl", _write(tmp_path / "log.jsonl"))[0]
    assert 3 <= r["hours"] <= 12 and r["planned_c"] < 22.32
    for k in ("diff_k", "at_plan_heat_k", "rest_k", "heat_k", "sun_k", "outdoor_k", "valve_k"):
        assert r[k] == pytest.approx(0.0, abs=0.012), k
    assert r["extra_kwh"] == pytest.approx(0.0, abs=0.05)


@pytest.mark.parametrize("cause, args, sign", [("heat_k", {"extra_kw": 1.0}, 1), ("sun_k", {"pv_kw": 1.0}, 1),
                                               ("outdoor_k", {"colder_k": 6.0}, -1), ("valve_k", {"valve": 1.0}, -1),
                                               ("rest_k", {"lack_kw": 0.6}, -1)])
def test_each_cause_gets_its_own_share(tmp_path, monkeypatch, cause, args, sign):
    p = replace(active_params()[0], kv=0.8, gpv=1.0)
    monkeypatch.setattr(observer, "active_params", lambda *a, **k: (p, "auto"))
    monkeypatch.setitem(globals(), "active_params", observer.active_params)
    r = _run(tmp_path / "log.jsonl", _write(tmp_path / "log.jsonl", **args))[0]
    assert sign * r[cause] > 0.03 and r[cause] == pytest.approx(r["diff_k"], abs=0.015)
    if cause == "heat_k":                                   # the added heat hides nothing here
        assert r["extra_kwh"] == pytest.approx(r["hours"], abs=0.1) and r["at_plan_heat_k"] == pytest.approx(0.0, abs=0.015)


def test_added_heat_hides_an_error(tmp_path):
    r = _run(tmp_path / "log.jsonl", _write(tmp_path / "log.jsonl", extra_kw=1.0, lack_kw=0.6))[0]
    assert r["at_plan_heat_k"] < r["diff_k"] - 0.03 and r["rest_k"] == pytest.approx(r["at_plan_heat_k"], abs=0.015)


def test_only_a_fall_into_dear_hours_counts(tmp_path):
    assert _run(tmp_path / "log.jsonl", _write(tmp_path / "log.jsonl", price=[0.3] * 24)) == []


def test_unfinished_waits_and_nothing_counts_twice(tmp_path):
    log = tmp_path / "log.jsonl"
    assert _run(log, _write(log, hours=5)) == []             # the low point is still ahead
    first = _run(log, _write(log))
    assert len(first) == 1 and len(_run(log, _write(log))) == 1
    checks = [r["t"] for r in lowering.records() if r["kind"] == "check"]
    assert len(checks) == len(set(checks)) >= 4
    lowering._STATE["day"] = None
    assert lowering.maybe_update(str(log), T0 + 86400.0) is not None
    assert lowering.maybe_update(str(log), T0 + 86400.0) is None            # once a day


def test_a_gap_is_not_judged_and_a_fire_not_averaged(tmp_path):
    log = tmp_path / "log.jsonl"
    assert _run(log, _write(log, drop=range(8, 18))) == []
    r = _run(log, _write(log, fire=1.0))
    assert r[0]["fire"] is True and lowering.summary()["count"] == 0


def test_card(tmp_path):
    assert development.lowering_results()["rows"] == []
    log = tmp_path / "log.jsonl"
    r = _run(log, _write(log, extra_kw=1.0))[0]
    res = development.lowering_results()
    assert len(res["rows"]) == 1 and len(res["columns"]) == len(res["rows"][0])
    assert res["rows"][0][2] == f"{r['hours']} h" and res["rows"][0][4].startswith("+")
    assert res["more"][0]["rows"] == [] and res["more"][0]["text"]


def test_the_dashboard_sees_a_file_written_by_the_control(tmp_path):
    assert lowering.records() == []
    os.makedirs(os.path.dirname(lowering._path()), exist_ok=True)
    with open(lowering._path(), "w", encoding="utf-8") as fh:
        fh.write('{"kind": "lowering", "t": 1000, "hours": 3}\nbroken\n')
    assert len(lowering.records()) == 1


def test_the_cycle_logs_the_expected_valve_share(monkeypatch):
    monkeypatch.setattr(forecast, "valve_steps", lambda p, m, h, now=None, plan=False: np.repeat(0.25, int(h * 6)))
    config.set_option("storage_mode", "active")
    row = cycle.FloorTwin(FakeHA(dict(BASE, **{"sensor.room": 22.3, "input_number.target": 22.3}))).run_cycle(T0)
    assert row["storage"]["valve_share"] == [0.25] * 24


# ------------------------------------------------------------------ 0.116.0: raises and times outside the band
def _house(path, heat_kw, plan_k, target=22.3, max_kw=6.0, pv_heat=0.0, price=None, gain_kw=0.0, start=22.25, climate="heating",
           pv_surplus=0.0, slab=None, drop=()):
    """32 h of a house that is the model: heat (and gains) per hour as given, the plan is the real course plus ``plan_k`` per hour ahead."""
    p, hours = active_params()[0], len(heat_kw) - 12
    n = len(heat_kw) * 6
    heat, zero = np.repeat(np.array(heat_kw, float), 6), np.zeros(n)
    room = np.concatenate([[start], tn.simulate(p, start, slab or float(tn.steady_state(p, start, 0.0, p.q0)["slab"]), zero,
                                                zero + p.q0 + np.repeat(np.broadcast_to(gain_kw, len(heat_kw)), 6), power=heat, valve=zero)[0]])
    rows = []
    for k in range(hours * 6 + 1):
        h = [k + 6 * (i + 1) for i in range(12) if k + 6 * (i + 1) <= n]
        plan = [float(room[j]) + plan_k for j in h]
        rows.append({"type": "cycle", "ts": datetime.fromtimestamp(T0 + 600 * k, tz=timezone.utc).isoformat(),
                     "climate": climate, "target": target,
                     "meas": {"room": float(room[k]), "outdoor": 0.0, "pv_kw": 0.0, "sun": 0.0, "valve": 0.0, "fireplace": 0.0},
                     "state": {"room": float(room[k])}, "observer": {"airing": False},
                     "energy": {"heat_kwh": float(heat[max(k - 1, 0)] / 6.0)},
                     "storage": {"room_end_of_hour": plan, "heat_kw": [float(heat[j - 6:j].mean()) for j in h],
                                 "heat_pv_kw": [pv_heat] * len(h), "price": (price or [0.3] * 80)[k // 6:][:len(h)],
                                 "outdoor": [0.0] * len(h), "pv_kw": [0.0] * len(h), "valve_share": [0.0] * len(h),
                                 "pv_surplus_kw": [pv_surplus] * len(h), "max_heat_kw_h": [max_kw] * len(h),
                                 "band": {"low": 22.2, "grid_high": 22.5, "pv_high": 22.8}}})
    path.write_text("\n".join(json.dumps(r) for i, r in enumerate(rows) if i not in drop) + "\n")
    return T0 + hours * 3600.0


def _outside(path, *args, **kw):
    config.set_option("storage_mode", "active")
    _run(path, _house(path, *args, **kw))
    return [r for r in lowering.records() if r["kind"] == "violation"]


COLD = [2.98] * 13 + [0.0] * 4 + [6.0] * 4 + [2.98] * 23      # a pause that lets the room fall to 22.08
WARM = [3.0] * 13 + [6.0] * 4 + [0.0] * 5 + [2.98] * 22       # from 22.4 up to 22.58


def test_a_raise_is_judged_like_a_lowering(tmp_path):
    log = tmp_path / "log.jsonl"
    for pv, price, source in ((1.0, None, "pv"), (0.0, [0.3] * 13 + [0.1] * 6 + [0.3] * 61, "grid")):
        lowering.reset()
        if os.path.exists(lowering._path()):
            os.remove(lowering._path())
        _run(log, _house(log, WARM, 0.0, start=22.4, pv_heat=pv, price=price))
        up = [r for r in lowering.records() if r["kind"] == "raise"]
        assert up and up[0]["source"] == source and up[0]["diff_k"] == pytest.approx(0.0, abs=0.02)
    assert lowering.summary()["raise"]["count"] == len(up)


def test_a_flat_price_without_pv_is_no_raise(tmp_path):
    log = tmp_path / "log.jsonl"
    _run(log, _house(log, WARM, 0.0, start=22.4))
    assert [r for r in lowering.records() if r["kind"] == "raise"] == []


def test_below_the_band_known_to_the_plan_was_avoidable(tmp_path):
    r, = _outside(tmp_path / "log.jsonl", COLD, 0.0)
    assert (r["side"], r["verdict"], r["why"]) == ("below", "yes", "known")
    assert r["avoid_h"] == r["hours"] > 1.0 and 0.0 < r["react_h"] <= 12.75 and r["room_c"] < r["edge_c"] == pytest.approx(22.2)


def test_below_the_band_a_surprise_needs_a_better_forecast(tmp_path):
    r, = _outside(tmp_path / "log.jsonl", COLD, 0.3)
    assert (r["verdict"], r["why"]) == ("forecast", "rest_k") and r["avoid_h"] < r["hours"]


def test_no_heat_left_is_not_avoidable(tmp_path):
    r, = _outside(tmp_path / "log.jsonl", COLD, 0.0, max_kw=0.0)
    assert (r["verdict"], r["react_h"], r["avoid_h"]) == ("no", None, 0.0)


def test_above_the_band(tmp_path):
    r, = _outside(tmp_path / "log.jsonl", WARM, 0.0, start=22.4)
    assert (r["side"], r["verdict"], r["why"]) == ("above", "yes", "known") and r["edge_c"] == pytest.approx(22.5)


def test_too_warm_without_heating_is_not_avoidable(tmp_path):
    r, = _outside(tmp_path / "log.jsonl", [0.0] * 44, 0.0, start=22.35, slab=22.35, gain_kw=[2.98] * 13 + [5.5] * 5 + [0.5] * 26)
    assert (r["side"], r["verdict"], r["react_h"], r["avoid_h"]) == ("above", "no", None, 0.0)


def test_pv_surplus_allows_more(tmp_path):
    assert _outside(tmp_path / "log.jsonl", WARM, 0.0, start=22.4, pv_surplus=1.0) == []


def test_the_pv_edge_holds_until_the_room_is_back():
    class Log:
        grid_high, pv_high = np.full(6, 22.5), np.full(6, 22.8)
        pv_surplus = np.array([0.0, 1.0, 0.0, 0.0, 0.0, 0.0])
    edge = violations._upper(Log, np.array([22.6, 22.6, 22.7, 22.6, 22.4, 22.6]))
    assert list(edge) == [22.5, 22.8, 22.8, 22.8, 22.5, 22.5]


def test_edges_follow_the_room_control_and_old_rows_use_the_options():
    row = {"climate": "heating", "target": 22.0, "rooms": {"mode": "active", "target_ref": 22.2},
           "storage": {"band": {"low": 21.9, "grid_high": 22.2, "pv_high": 22.5}}}
    assert violations.edges(row) == pytest.approx((22.1, 22.4, 22.7))
    config.set_option("price_expensive_offset_k", 0.3)
    assert violations.edges({"target": 22.0})[0] == pytest.approx(21.7)
    assert np.isnan(violations.edges(dict(row, climate="cooling"))).all() and np.isnan(violations.edges({})).all()


def test_violations_count_once_and_only_with_an_executed_plan(tmp_path):
    log = tmp_path / "log.jsonl"
    assert _outside(log, COLD, 0.0, climate="cooling") == []
    assert len(_outside(log, COLD, 0.0)) == len(_outside(log, COLD, 0.0)) == 1


def test_nothing_is_judged_while_controller_c_heats(tmp_path):
    """0.126.0: every cycle by who heated then, not by the option of today."""
    log = tmp_path / "log.jsonl"
    config.set_option("storage_mode", "shadow")
    assert len(_outside(log, COLD, 0.0)) == 1                       # the plan heated, controller C only since today
    rows = [dict(json.loads(line), C={"source": "C"}) for line in log.read_text().splitlines()]
    log.write_text("".join(json.dumps(r) + "\n" for r in rows))
    assert lowering.read_log(str(log), 0.0) == []


def test_a_gap_before_leaves_the_verdict_open(tmp_path):
    r, = _outside(tmp_path / "log.jsonl", COLD, 0.0, drop=range(60, 72))
    assert r["verdict"] == "open" and r["avoid_h"] is None


@pytest.mark.parametrize("heat, plan_k", [(COLD, 0.0), (COLD, 0.3), (WARM, 0.0)])
def test_the_table_of_the_times_outside(tmp_path, heat, plan_k):
    _outside(tmp_path / "log.jsonl", heat, plan_k, start=22.4 if heat is WARM else 22.25)
    table = development.lowering_results()["more"][0]
    assert len(table["rows"]) == 1 and len(table["rows"][0]) == len(table["columns"]) and table["title"] and table["text"]


# ------------------------------------------------------------------ 0.117.0: overshoot after a heating stop
def _stops(path, heat, plan_k=0.0, **kw):
    _run(path, _house(path, heat, plan_k, **kw))
    return [r for r in lowering.records() if r["kind"] == "overshoot"]


def test_the_rise_after_a_stop_inside_the_band(tmp_path):
    r, = _stops(tmp_path / "log.jsonl", WARM, start=22.25)
    assert datetime.fromisoformat(r["start"]).timestamp() == T0 + 17 * 3600.0            # the stop, not the first cycle without heat
    assert r["rise_k"] > 0.03 and 0.5 < r["hours"] < r["pause_h"] == pytest.approx(5.0, abs=0.01) and r["peak_c"] < 22.5
    assert r["extra_k"] == pytest.approx(0.0, abs=0.02) and r["sun_k"] == pytest.approx(0.0)
    assert len(_stops(tmp_path / "log.jsonl", WARM, start=22.25)) == 1                    # not twice
    table = development.lowering_results()["more"][1]
    assert len(table["rows"]) == 1 and len(table["rows"][0]) == len(table["columns"])


def test_more_than_the_plan_expected(tmp_path):
    r, = _stops(tmp_path / "log.jsonl", WARM, plan_k=-0.5, start=22.25)
    assert r["planned_k"] == 0.0 and r["extra_k"] == r["rise_k"]


def test_a_stop_without_a_rise_is_counted_but_not_listed(tmp_path):
    r, = _stops(tmp_path / "log.jsonl", [2.98] * 5 + [2.0] * 8 + [0.0] * 4 + [2.98] * 27)
    assert r["rise_k"] < overshoot.SHOW_K and lowering.summary()["overshoot"]["count"] == 1
    table = development.lowering_results()["more"][1]
    assert table["rows"] == [] and table["text"]


def test_a_running_pause_waits_and_a_gap_or_a_defrost_is_no_stop(tmp_path):
    log = tmp_path / "log.jsonl"
    assert _stops(log, [3.0] * 28 + [0.0] * 16) == []                       # 4 h without heat at the end of the log
    assert _stops(log, WARM, drop=range(104, 116)) == []
    p = active_params()[0]
    rows = [dict(t=T0 + 600.0 * k, heat_kwh=-0.2 if k in (60, 61) else 0.5) for k in range(120)]
    base = dict(room=22.3, outdoor=0.0, sun=0.0, shade=0.0, valve=0.0, fire=False, airing=False, low=22.2, grid_high=22.5,
                pv_high=22.8, dhw=0.0, pv_surplus=0.0, max_kw=6.0, start=22.3, plan=None)
    rows = [dict(base, **r) for r in rows]
    assert overshoot.collect(rows, lowering._Log(rows), p, 0.0) == []
