"""0.112.0: the lowering log – the plan at the start of a lowering against what followed, split into the causes."""

import json
import os
from dataclasses import replace
from datetime import datetime, timezone

import numpy as np
import pytest

from floortwin import config, cycle, development, forecast, lowering, observer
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
    assert res["rows"][0][1] == f"{r['hours']} h" and res["rows"][0][3].startswith("+")


def test_the_dashboard_sees_a_file_written_by_the_control(tmp_path):
    assert lowering.records() == []
    os.makedirs(os.path.dirname(lowering._path()), exist_ok=True)
    with open(lowering._path(), "w", encoding="utf-8") as fh:
        fh.write('{"kind": "lowering", "t": 1000, "hours": 3}\nbroken\n')
    assert len(lowering.records()) == 1


def test_the_cycle_logs_the_expected_valve_share(monkeypatch):
    monkeypatch.setattr(forecast, "valve_steps", lambda p, m, h, now=None: np.repeat(0.25, int(h * 6)))
    config.set_option("storage_mode", "active")
    row = cycle.FloorTwin(FakeHA(dict(BASE, **{"sensor.room": 22.3, "input_number.target": 22.3}))).run_cycle(T0)
    assert row["storage"]["valve_share"] == [0.25] * 24
