"""Before / after of a valve change and the test change (0.128.0, ``balance_compare``)."""

import json
import os
from datetime import datetime, timedelta, timezone

import numpy as np
import pytest
from fastapi.testclient import TestClient

from floortwin import balance as b
from floortwin import balance_compare as bc
from floortwin import balance_job as bj
from floortwin import config, development
from floortwin.web import circuits, server

ROOMS = {"A": 0.20, "B": -0.18, "C": 0.10, "D": -0.05, "E": -0.07}      # deviation from the mean before
T0 = datetime(2026, 12, 1, tzinfo=timezone.utc)
FLOOR = 0.8                                                               # floor side of a circuit in l/min


def _setup(**flows):
    rooms = [b.Room(r, f"sensor.{r.lower()}", "regulate", 15) for r in ROOMS]
    cs = [b.Circuit(f"{r.lower()}{i}", r, "D", f"sensor.r{r.lower()}{i}", 80, flows.get(f"{r.lower()}{i}", 0.8),
                    fully_open=r == "E") for r in ROOMS for i in (1, 2)]
    return b.Setup(rooms=rooms, circuits=cs, distributors=[b.Distributor("D", "sensor.vl")])


def _night(day, setup, temps, rng, *, noise=0.05, mode="C", valve=1.0, real=None):
    """A night whose returns follow the real flows (``real``) while the setup holds the readings."""
    ta, vl = float(rng.normal(1.0, 3.0)), 27.0
    level = float(rng.normal(0.0, 0.1))
    rooms = {r: {"temp": t + level + float(rng.normal(0, noise)), "temp_mean": t + level, "weight": 1.0, "trend": "waagrecht"}
             for r, t in temps.items()}
    cs, total = {}, 0.0
    for c in setup.circuits:
        q = (real or {}).get(c.name, c.flow_lpm)
        room = rooms[c.room]["temp_mean"]
        ret = room + (vl - room) / (1.0 + FLOOR / q)
        heat = b.cp_w() * c.flow_lpm * (vl - ret)
        cs[c.name] = {"heat_w": heat, "return": ret}
        total += heat
    for r in rooms:
        rooms[r]["heat_w"] = sum(cs[c.name]["heat_w"] for c in setup.circuits_of(r))
    out = {"date": f"n{day:03d}", "valid": True, "supply": vl, "outdoor": ta, "rooms": rooms, "circuits": cs, "target": 22.0,
           "heat_sum_w": total, "energy_ratio": 1.0, "coverage": 1.0}
    if mode:
        out["run"] = {"mode": mode, "cycles": 36, "valve": valve, "heating": 1.0}
    return out


TEMPS = {r: 22.0 + d for r, d in ROOMS.items()}


def _nights(n, setup, temps=None, seed=0, start=0, **kw):
    rng = np.random.default_rng(seed)
    return [_night(start + i, setup, temps or TEMPS, rng, **kw) for i in range(n)]


def _after(setup, flows, coupling):
    """The rooms a house with this coupling reaches with the new flows."""
    base = b.summarize(_nights(20, setup, noise=0.0), setup, 22.0)
    m = b.RoomModel(setup, base, coupling)
    t, _vl = bc._solve(m, flows, bc.regulated(setup))
    mean = np.mean(list(t.values())) - 22.0
    return {r: v - mean for r, v in t.items()}


CHANGE = {"a1": 0.6, "a2": 0.6, "b1": 1.0, "b2": 1.0}


def test_linear_solution_is_the_room_model():
    setup = _setup()
    m = b.RoomModel(setup, b.summarize(_nights(5, setup), setup, 22.0), 3.0)
    reg = bc.regulated(setup)
    flows = {c.name: c.flow_lpm for c in setup.circuits} | CHANGE
    temps, supply = bc._solve(m, flows, reg)
    vl = m.solve_supply(flows, reg, float(np.mean([m.t0[r] for r in reg])))
    assert supply == pytest.approx(vl, abs=1e-4)
    assert temps == pytest.approx(m.temps(flows, vl), abs=1e-4)


@pytest.mark.parametrize("mode", ["storage", "C"])
def test_a_deliberate_change_is_found_as_expected(mode):
    sb, sa = _setup(), _setup(**CHANGE)
    flows = {c.name: c.flow_lpm for c in sa.circuits}
    res = bc.compare(_nights(9, sb, mode=mode), _nights(9, sa, _after(sb, flows, 3.0), seed=1, start=20, mode=mode), sb, sa)
    by = {r["room"]: r for r in res["rooms"]}
    assert res["enough"] and res["same_mode"] and res["modes"] == [mode]
    assert by["A"]["verdict"] == by["B"]["verdict"] == "as_expected" and by["A"]["exp"] < -0.1 < 0.1 < by["B"]["exp"]
    assert by["C"]["verdict"] in ("still", "too_small") and res["measurable"]
    assert res["learned"]["clear"] and res["learned"]["share"] == pytest.approx(1.0, abs=0.3)
    assert res["learned"]["coupling_lo"] <= 3.0 <= res["learned"]["coupling_hi"]
    turned = {c["circuit"]: c for c in res["circuits"] if c["turned"]}
    assert set(turned) == set(CHANGE) and {c["verdict"] for c in turned.values()} == {"as_read"}
    assert turned["a1"]["implied"] == pytest.approx(0.6, abs=0.03)


def test_rooms_that_even_out_more_show_a_higher_coupling():
    sb, sa = _setup(), _setup(**CHANGE)
    flows = {c.name: c.flow_lpm for c in sa.circuits}
    res = bc.compare(_nights(12, sb), _nights(12, sa, _after(sb, flows, 12.0), seed=1), sb, sa)
    assert res["learned"]["share"] < 0.6 and res["learned"]["coupling"] > 6.0


def test_the_weather_does_not_pass_for_an_effect():
    """K rooms that get colder with the frost: different weather before and after is no effect of the valves."""
    sb = _setup()

    def nights(ta, seed):
        out = _nights(10, sb, seed=seed, noise=0.03)
        rng = np.random.default_rng(seed + 50)
        for n in out:
            n["outdoor"] = ta + float(rng.normal(0, 3))
            n["rooms"]["B"]["temp"] += 0.02 * n["outdoor"]
            n["rooms"]["A"]["temp"] -= 0.02 * n["outdoor"]
        return out

    res = bc.compare(nights(-5.0, 3), nights(4.0, 4), sb, _setup(c1=0.9))
    by = {r["room"]: r for r in res["rooms"]}
    assert abs(by["B"]["k"]) < 0.09 and by["B"]["verdict"] == "still"          # raw difference 0.18 K


def test_a_changed_controller_is_not_an_effect_of_the_valves():
    sb, sa = _setup(), _setup(**CHANGE)
    flows = {c.name: c.flow_lpm for c in sa.circuits}
    warm = _after(sb, flows, 3.0)
    res = bc.compare(_nights(9, sb, mode="storage"), _nights(9, sa, warm, seed=1, mode="C"), sb, sa)
    assert not res["same_mode"] and res["learned"] is None and res["verdict"] in ("mode_changed", "same")
    # enough nights of one controller on both sides: only these count
    res = bc.compare(_nights(9, sb, mode="storage") + _nights(6, sb, seed=5, mode="C"), _nights(9, sa, warm, seed=1, mode="C"), sb, sa)
    assert res["same_mode"] and res["modes"] == ["C"] and res["nights_before"] == 6
    # an unknown controller before (nights older than the log) is not taken for the same one
    assert not bc.pick(_nights(6, sb, mode=None), _nights(6, sa, mode="C"))["same_mode"]
    assert bc.pick(_nights(6, sb, mode=None), _nights(6, sa, mode=None))["same_mode"]


def test_few_nights_and_small_changes_are_said_so():
    sb, sa = _setup(), _setup(a1=0.75, b1=0.85)
    res = bc.compare(_nights(9, sb), _nights(3, sa, seed=1), sb, sa)
    assert not res["enough"] and res["verdict"] == "collecting" and {r["verdict"] for r in res["rooms"]} == {"collecting"}
    res = bc.compare(_nights(9, sb, noise=0.1), _nights(9, sa, seed=1, noise=0.1), sb, sa)
    assert not res["measurable"] and not res["learned"]["clear"]
    assert bc.compare([], [], sb, sa)["rooms"] == []


def test_a_valve_that_was_not_really_turned_is_named():
    sb, sa = _setup(), _setup(**CHANGE)
    real = {c.name: c.flow_lpm for c in sa.circuits} | {"a1": 0.8}               # read 0.6, still passes 0.8
    res = bc.compare(_nights(9, sb), _nights(9, sa, seed=1, real=real), sb, sa)
    by = {c["circuit"]: c["verdict"] for c in res["circuits"]}
    assert by["a1"] == "not_as_read" and by["a2"] == "as_read"


def test_proposal_turns_few_valves_far_enough():
    setup = _setup()
    nights = _nights(9, setup)
    p = bc.propose(setup, b.summarize(nights, setup, 22.0), nights, mode="C")
    rooms = {r["room"]: r for r in p["rooms"]}
    turned = {c["circuit"]: c["delta"] for c in p["circuits"]}
    assert rooms["A"]["tested"] and rooms["B"]["tested"] and not rooms["E"]["tested"]     # E is cold, but fully open
    assert turned["a1"] < 0 < turned["b1"] and len(setup.circuits) - len(turned) >= 3
    for r in p["rooms"]:
        if r["tested"]:
            assert 0.1 <= abs(r["exp"]) <= bc.TEST_MAX_K + 1e-6 and r["exp"] * r["now"] < 0
    assert [c["delta"] for c in p["circuits"]] == sorted(c["delta"] for c in p["circuits"])
    assert p["ready"] and p["nights_after"] >= bc.TEST_NIGHTS
    assert not bc.propose(setup, b.summarize(nights, setup, 22.0), nights, mode="storage")["ready"]
    even = {r: 22.0 for r in ROOMS}
    flat = _nights(9, setup, even, noise=0.001)
    assert bc.propose(setup, b.summarize(flat, setup, 22.0), flat) is None                  # nothing to test


# ------------------------------------------------------------------ store, log, page
def _store(tmp_mode="C", after=9):
    data = bj.load()
    setup = _setup()
    bj.save_setup(data, setup, T0)
    for n in _nights(9, setup, mode=tmp_mode):
        data["nights"][n["date"]] = dict(n, revision=1)
    bj.refresh_recommendation(data)
    flows = {c.name: c.flow_lpm for c in setup.circuits} | CHANGE
    if after is not None:
        bj.new_revision(data, flows, [], T0 + timedelta(days=30), adjusted=list(CHANGE), all_read=True)
        for n in _nights(after, _setup(**CHANGE), _after(setup, flows, 3.0), seed=1, start=40, mode=tmp_mode):
            data["nights"][n["date"]] = dict(n, revision=2)
    bj.refresh_recommendation(data)
    return data


def test_the_expectation_is_kept_with_the_new_state():
    data = json.loads(json.dumps(_store(), default=bj._default))
    exp = data["revisions"][1]["expected"]
    assert exp["base"] == 1 and exp["rooms"]["A"]["k"] < -0.1
    assert bc.comparisons(data)[0]["frozen"]
    exp["rooms"]["A"].update(k=0.5, lo=0.4, hi=0.6)                    # the kept one counts, not a new calculation
    assert {r["room"]: r for r in bc.comparisons(data)[0]["rooms"]}["A"]["verdict"] == "opposite"
    del data["revisions"][1]["expected"]
    assert not bc.comparisons(data)[0]["frozen"]


def test_a_state_without_nights_is_skipped_and_the_current_one_is_shown():
    data = _store(after=0)
    c = bc.comparisons(data)
    assert len(c) == 1 and c[0]["nights_after"] == 0 and not c[0]["enough"]
    bj.new_revision(data, dict(data["revisions"][1]["flows"], c1=1.0), [], T0 + timedelta(days=31))
    c = bc.comparisons(data)                                                # state 2 never had a night: 1 against 3
    assert [(x["base"], x["revision"]) for x in c] == [(1, 3)]


def _log(rows, name="floortwin_log.jsonl"):
    with open(os.path.join(str(config.DATA_DIR), name), "w", encoding="utf-8") as fh:
        for r in rows:
            fh.write((r if isinstance(r, str) else json.dumps(r)) + "\n")


def _cycles(day, source, n=36, valve=1.0):
    start = datetime.fromisoformat(f"{day}T00:00:00+01:00").astimezone(timezone.utc)
    return [{"type": "cycle", "ts": (start + timedelta(minutes=10 * i)).isoformat(), "C": {"source": source if isinstance(source, str) else source[i]},
             "meas": {"power_kw": 2.0 if i % 2 else 0.0, "valve": valve}} for i in range(n)]


def test_who_heated_comes_from_the_log():
    data = bj.load()
    bj.save_setup(data, _setup(), T0)
    for day in ("2026-12-10", "2026-12-11", "2026-12-12", "2026-12-13", "2026-12-14"):
        data["nights"][day] = {"valid": day != "2026-12-14", "revision": 1}
    _log(_cycles("2026-12-10", "storage"), "floortwin_log.jsonl.1")
    _log(_cycles("2026-12-11", "C", valve=0.0) + ["broken {", '{"ts": "2026-12-11T01'] + _cycles("2026-12-12", ["storage"] * 18 + ["C"] * 18)
         + _cycles("2026-12-13", "C", n=5))
    assert bc.annotate(data, "Europe/Berlin") == 3
    n = data["nights"]
    assert [bc.mode_of(n[f"2026-12-{d}"]) for d in (10, 11, 12, 13)] == ["storage", "C", "mixed", None]
    assert n["2026-12-11"]["run"] == {"cycles": 36, "mode": "C", "heating": 0.5, "valve": 0.0}
    assert "run" not in n["2026-12-14"] and bc.annotate(data, "Europe/Berlin") == 0


@pytest.mark.parametrize("mode", ["active", "shadow", "off"])
def test_page_and_trial_in_every_mode(mode):
    """Off: nothing of it on the page. On: proposal and comparison, ready only with nights of today's controller."""
    config.set_option("storage_mode", mode)
    bj.save(_store("C", after=None))
    client = TestClient(server.create_app())
    assert client.get("/api/circuits").json()["compare"] is None
    config.set_option("balance_compare", True)
    v = client.get("/api/circuits").json()["compare"]
    assert v["states"] == [] and v["test"]["circuits"] and v["test"]["ready"] == (mode != "active")
    bj.save(_store("storage" if mode == "active" else "C"))
    s = client.get("/api/circuits?lang=en").json()["compare"]["states"][0]
    assert client.get("/api/circuits").json()["compare"]["test"] is None          # measured: the recommendation comes next
    assert s["enough"] and not s["hints"] and {r["room"]: r["text"] for r in s["rooms"]}["A"] == "as expected"
    assert "closer together" in s["text"] and "arrived" in s["learned"]
    res = development.balance_compare_results()
    assert res["rows"][0][0] == "1 → 2" and res["rows"][0][1] == "9 / 9"
    assert {"compare.json", "compare_rooms.csv", "compare_circuits.csv"} <= set(bj.export_tables(bj.load()))


def test_texts_for_every_outcome():
    sb, sa = _setup(), _setup(**CHANGE)
    config.set_option("balance_compare", True)
    data = _store("storage")
    for key, n in data["nights"].items():
        if n["revision"] == 2:
            n["run"].update(mode="C", valve=0.0)
    data["revisions"][1]["all_read"] = False
    s = circuits.compare_view(data)["states"][0]
    assert len(s["hints"]) == 3 and s["learned"] == ""
    for v in ("better", "worse", "same", "mode_changed"):
        c = dict(bc.compare(_nights(9, sb), _nights(9, sa, seed=1), sb, sa), verdict=v)
        assert circuits._compare_text(c)
    assert set(circuits.ROOM_VERDICT) == {"collecting", "still", "moved", "too_small", "as_expected", "stronger", "weaker", "no_effect", "opposite"}


def test_a_broken_store_does_not_break_the_page(monkeypatch):
    config.set_option("balance_compare", True)
    monkeypatch.setattr(bc, "comparisons", lambda data: 1 / 0)
    assert circuits.compare_view(_store())["error"]
