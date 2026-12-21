"""Hydraulic balancing core (balance.py) on the owner's nights 2026-11-28…12-01."""

import json
import os

import numpy as np
import pandas as pd
import pytest

from floortwin import balance as b

FIX = os.path.join(os.path.dirname(__file__), "fixtures", "balance_owner_nights.json")


@pytest.fixture(scope="module")
def owner():
    with open(FIX, encoding="utf-8") as fh:
        data = json.load(fh)
    setup = b.Setup.from_dict(data["setup"])
    summary = b.summarize(data["nights"], setup, data["target"])
    return setup, data, summary


@pytest.fixture(scope="module")
def rec(owner):
    setup, _, summary = owner
    return b.recommend(setup, summary, goal="equal")          # the exact balance (before 0.49.0 the only one)


def test_setup_roundtrip_and_valid(owner):
    setup, data, _ = owner
    assert setup.validate() == []
    assert b.Setup.from_dict(setup.to_dict()) == setup
    assert sum(c.flow_lpm for c in setup.circuits) == pytest.approx(12.75)


def test_setup_validation_messages():
    s = b.Setup(rooms=[b.Room("A", "", "regulate", 10), b.Room("B", "sensor.b", "regulate", 10)],
                circuits=[b.Circuit("c1", "X", "EG", "", 0, 0)], distributors=[b.Distributor("EG", "")])
    msgs = " ".join(s.validate())
    assert "Raum A: kein Temperaturfühler" in msgs
    assert "Raum B: kein Heizkreis" in msgs
    assert "Kreis c1: Raum 'X'" in msgs and "kein Rücklauffühler" in msgs
    assert "Verteiler EG: kein Vorlauffühler" in msgs


def test_owner_nights_valid_and_energy_balance(owner):
    _, data, summary = owner
    assert all(n["valid"] for n in data["nights"])
    assert summary["nights"] == 4
    # circuits (flow × spread) vs heat pump thermal power: flows and sensors consistent
    assert 0.85 < summary["energy_ratio"] < 1.1


def test_owner_bias_relative_to_room_mean(owner):
    setup, _, summary = owner
    rooms = summary["rooms"]
    reg = [r.name for r in setup.rooms if r.role == "regulate"]
    assert np.mean([rooms[r]["bias_rel"] for r in reg]) == pytest.approx(0.0, abs=1e-9)
    assert min(reg, key=lambda r: rooms[r]["bias_rel"]) == "K2"
    assert max(reg, key=lambda r: rooms[r]["bias_rel"]) == "Küche"
    assert summary["spread"] == pytest.approx(0.745, abs=0.02)


def test_recommendation_reduces_spread_and_respects_limits(owner, rec):
    setup, _, _ = owner
    assert rec["spread_after"] < rec["spread_now"] - 0.15
    assert rec["spread_full"] < 0.2
    assert rec["total_after"] <= rec["total_now"] + 1e-9           # constant pump
    by = {c["circuit"]: c for c in rec["circuits"]}
    for c in setup.circuits:
        new = by[c.name]["new"]
        assert new == pytest.approx(round(new / b.FLOW_STEP) * b.FLOW_STEP)
        assert new >= c.min_flow_lpm
        if c.fully_open:
            assert new <= c.flow_lpm + 1e-9
    assert by["sz"]["new"] == 0.55                                   # ignored room keeps its flow
    assert by["kueche_1"]["delta"] < 0 and by["wohnen_1"]["delta"] < 0
    # low priority: only a weak wish, no large jump
    assert by["wf"]["new"] <= 0.8
    # order: throttle first, then open
    deltas = [by[c]["delta"] for c in rec["order"]]
    first_up = next(i for i, d in enumerate(deltas) if d > 0)
    assert all(d < 0 for d in deltas[:first_up]) and all(d > 0 for d in deltas[first_up:])


def test_goal_open_keeps_the_circuits_open(owner, rec):
    """0.49.0, owner 2026-12-08: the exact balance throttles every circuit because the coldest rooms
    (K1, K2) are fully open – "open" throttles only the clearly warm rooms and opens the cold ones."""
    setup, _, summary = owner
    op = b.recommend(setup, summary)                                 # default goal: open
    bal = b.recommend(setup, summary, goal="balanced")
    assert op["goal"] == "open" and b.DEFAULT_GOAL == "open"
    assert op["throttled"] < bal["throttled"] < rec["throttled"]
    assert op["total_after"] > bal["total_after"] > rec["total_after"]
    assert op["supply_change_full"] < bal["supply_change_full"] < rec["supply_change_full"]
    assert rec["spread_full"] < bal["spread_full"] < op["spread_full"] < op["spread_now"]
    by = {c["circuit"]: c for c in op["circuits"]}
    assert by["k3"]["delta"] > 0                                     # cold and not fully open: opened
    assert all(by[c]["delta"] == 0 for c in ("wohnen_1", "wohnen_2", "essen", "bad_dusche", "ankleide_1", "wf"))
    assert by["flur_og"]["delta"] < 0                                # the warmest room still gets less
    for c in setup.circuits:                                         # no throttling inside a room by length
        if c.fully_open:
            assert by[c.name]["new"] <= c.flow_lpm + 1e-9
    # a low-priority room is never opened beyond today's flow
    assert all(by[c]["new"] <= by[c]["now"] for c in ("ankleide_1", "ankleide_2", "wf"))


def test_without_caps_the_cold_rooms_get_more(owner):
    setup, _, summary = owner
    free = b.Setup.from_dict(setup.to_dict())
    for c in free.circuits:
        c.fully_open = False
    rec = b.recommend(free, summary)
    by = {c["circuit"]: c for c in rec["circuits"]}
    assert by["k2"]["delta"] > 0


def test_pump_check(owner, rec):
    assert rec["pump"]["advise"] is False                          # balance works at 90 %
    assert "faster" in rec["pump"] and rec["pump"]["gain"] == pytest.approx(100 / 90)
    assert rec["pump"]["gain_measured"] is False
    by = {c["circuit"]: c for c in rec["circuits"]}
    assert "Pumpendrehzahl" in by["k2"]["note"]
    setup, _, summary = owner
    no_speed = b.Setup.from_dict(setup.to_dict())
    no_speed.pump_speed_max_pct = None
    r = b.recommend(no_speed, summary)
    assert r["pump"]["advise"] is False


# ---------------------------------------------------------------------------
# One night on synthetic data
# ---------------------------------------------------------------------------
def _setup():
    return b.Setup(rooms=[b.Room("A", "sensor.a", "regulate", 10), b.Room("B", "sensor.b", "regulate", 10),
                          b.Room("F", "sensor.f", "passive", 5)],
                   circuits=[b.Circuit("ca", "A", "D", "sensor.ra", 60, 0.5),
                             b.Circuit("cb", "B", "D", "sensor.rb", 60, 0.5)],
                   distributors=[b.Distributor("D", "sensor.vl")])


def _frame(**over):
    idx = pd.date_range("2026-12-01 00:00", "2026-12-01 06:00", freq="5min", tz="Europe/Berlin")
    h = (idx - idx[0]).total_seconds() / 3600
    f = pd.DataFrame({"sensor.vl": 28.0, "sensor.ra": 25.0, "sensor.rb": 26.0,
                      "sensor.a": 22.5 - 0.2 * h, "sensor.b": 22.0 + 0.0 * h, "sensor.f": 22.2,
                      "outdoor": 0.0, "pth_kw": 0.5, "dhw": False, "fire": False}, index=idx)
    for k, v in over.items():
        f[k] = v
    return f


def test_night_record_trend_and_heat():
    rec = b.night_record(_frame(), _setup(), 22.0)
    assert rec["valid"]
    assert rec["circuits"]["ca"]["heat_w"] == pytest.approx(b.CP_W * 0.5 * 3.0)
    # A falls relative to the mean of A and B (−0.1 K/h each way) → "fällt", value = last hour
    assert rec["rooms"]["A"]["trend"] == "fällt" and rec["rooms"]["B"]["trend"] == "steigt"
    assert rec["rooms"]["A"]["temp"] == pytest.approx(22.5 - 0.2 * 5.5, abs=0.02)
    assert rec["rooms"]["A"]["weight"] == 0.25 and rec["rooms"]["B"]["weight"] == 0.25
    assert rec["rooms"]["F"]["trend"] == "steigt"            # constant while the regulated mean falls
    assert rec["energy_ratio"] == pytest.approx(b.CP_W * 0.5 * 5.0 / 500.0)


def test_night_record_rejects_dhw_fire_and_missing_return():
    assert not b.night_record(_frame(dhw=True), _setup(), 22.0)["valid"]
    r = b.night_record(_frame(fire=True), _setup(), 22.0)
    assert not r["valid"] and "Kamin" in r["reason"]
    r = b.night_record(_frame().drop(columns=["sensor.rb"]), _setup(), 22.0)
    assert not r["valid"] and "sensor.rb" in r["reason"]


def test_missing_room_sensor_only_drops_that_room():
    rec = b.night_record(_frame(**{"sensor.f": np.nan}), _setup(), 22.0)
    assert rec["valid"] and "F" not in rec["rooms"] and "A" in rec["rooms"]


def test_trend_helpers():
    assert b.trend_label(None) == "unbekannt"
    assert b.trend_label(0.01) == "waagrecht"
    assert b.trend_label(-0.03) == "fällt" and b.trend_label(0.03) == "steigt"
    assert [b.trend_weight(s) for s in (0.0, 0.04, 0.2, None)] == [1.0, 0.5, 0.25, 0.0]


def test_measured_pump_gain_is_used(owner):
    setup, _, summary = owner
    s = b.Setup.from_dict(setup.to_dict())
    s.pump_flow_gain = 1.05
    r = b.recommend(s, summary)
    assert r["pump"]["gain"] == 1.05 and r["pump"]["gain_measured"] is True


def test_pressure_coupling_moves_the_other_circuits(owner):
    """0.50.0, owner: opening a circuit in the EG gives the OG circuits less water."""
    setup, _, summary = owner
    now = {c.name: c.flow_lpm for c in setup.circuits}
    q0 = sum(now.values())
    assert b.apply_pressure(setup, now, {"EG": -0.5, "OG": -0.5}, q0) == pytest.approx(now)
    assert b.apply_pressure(setup, dict(now, essen=now["essen"] + 1.0), None, q0)["k1"] == now["k1"]
    eg = next(c.name for c in setup.circuits if c.distributor == "EG")
    og = next(c.name for c in setup.circuits if c.distributor == "OG")
    opened = dict(now, **{eg: now[eg] + 1.0})
    act = b.apply_pressure(setup, opened, {"EG": -0.3, "OG": -0.6}, q0)
    rel = sum(act.values()) / q0 - 1.0
    assert 0 < rel < 1.0 / q0                                          # the total rises less than the opening
    assert act[og] == pytest.approx(now[og] * (1 - 0.6 * rel))         # OG loses more than EG
    eg2 = next(c.name for c in setup.circuits if c.distributor == "EG" and c.name != eg)
    assert act[og] / now[og] < act[eg2] / now[eg2] < 1.0
    # in the recommendation: untouched circuits are expected to change at the end, the total too
    r0 = b.recommend(setup, summary, goal="equal")
    r = b.recommend(setup, summary, goal="equal", pressure={"EG": -0.8, "OG": -0.8})
    assert r["pressure"] == {"EG": -0.8, "OG": -0.8} and not r0["pressure"]
    moved = [c for c in r["circuits"] if c["delta"] == 0 and abs(c["expected"] - c["new"]) >= 0.01]
    assert moved and all(c["expected"] > c["new"] for c in moved)      # the total falls: the others get more
    assert r["total_after"] == pytest.approx(sum(c["expected"] for c in r["circuits"]), abs=0.05)
    assert all(c["expected"] == c["new"] for c in r0["circuits"])


def test_equal_keeps_the_circuits_open_at_the_same_spread(owner):
    """0.51.0, owner 2026-12-08: the exact balance throttled every circuit – the controller holds the
    mean via the supply, so only the flow ratios matter and the level was left to chance.  The second
    stage reaches (almost) the same spread with the circuits as open as possible."""
    setup, _, summary = owner
    free = b.Setup.from_dict(setup.to_dict())
    for c in free.circuits:
        c.fully_open = False                          # the cold rooms could be opened
    one = b.optimise(free, summary, goal="equal", as_open=False)
    two = b.optimise(free, summary, goal="equal")
    assert one["stage"] == 1 and two["stage"] == 2
    q_now = sum(c.flow_lpm for c in free.circuits)
    assert sum(one["flows"].values()) < q_now < sum(two["flows"].values())
    assert two["supply"] < one["supply"] - 0.5                     # no warmer supply needed

    def rms(res):
        t = res["model"].temps(res["actual"], res["supply"])
        dev = [t[r] - res["target"][r] for r in res["reg"]]
        return float(np.sqrt(np.mean((np.array(dev) - np.mean(dev)) ** 2)))
    assert rms(two) <= rms(one) + 2 * b.EQUAL_RMS_TOL_K
    by = {c["circuit"]: c for c in b.recommend(free, summary, goal="equal")["circuits"]}
    assert by["k1"]["delta"] > 0 and by["k2"]["delta"] > 0           # the coldest rooms are opened


def test_bottleneck_names_the_cold_fully_open_room(owner, rec):
    """0.95.3, owner 2026-12-20: "why throttle every circuit?" – K2 is the coldest and fully open."""
    setup, _, summary = owner
    assert rec["bottleneck"] == "K2"
    free = b.Setup.from_dict(setup.to_dict())
    for c in free.circuits:
        c.fully_open = False                          # the cold rooms could be opened: no bottleneck
    assert b.recommend(free, summary, goal="equal")["bottleneck"] is None
    with open(os.path.join(os.path.dirname(__file__), "..", "app/floortwin/web/static/app.js"), encoding="utf-8") as fh:
        js = fh.read()
    assert 'R.goal_key === "equal" && R.bottleneck' in js
