"""0.84.0: room models and the weighted room mean (rooms.py, cycle, plan, Diagnose → Räume)."""

from datetime import datetime, timezone

import os
import numpy as np
import pandas as pd
import pytest
from fastapi.testclient import TestClient

from floortwin import balance, balance_job, config, cycle, rooms, storage
from floortwin import loadforecast as lf
from floortwin import model as tn
from floortwin.web import server

from .fake_ha import BASE, FakeHA


def _setup(rooms_list):
    data = balance_job.load()
    setup = balance.Setup(rooms=rooms_list, circuits=[balance.Circuit(name="c1", room=rooms_list[0].name)],
                          distributors=[balance.Distributor(name="d1")])
    balance_job.save_setup(data, setup)
    balance_job.save(data)


ROOMS = [balance.Room("WZ", "sensor.wz", "regulate"), balance.Room("Bad", "sensor.bad", "regulate"),
         balance.Room("SZ", "sensor.sz", "ignore"), balance.Room("Abstell", "", "regulate")]


# ------------------------------------------------------------------ fit
def _synthetic(days=20, a=-1.0 / (6 * 8), b_fire=0.012, b_pv=-0.004, seed=1):
    rng = np.random.default_rng(seed)
    n = days * 144
    idx = pd.date_range("2026-11-01", periods=n, freq="10min", tz="UTC")
    hour = (np.arange(n) % 144) / 6.0
    fire = ((hour >= 18) & (hour < 22) & (np.arange(n) // 144 % 2 == 0)).astype(float)
    pv = np.clip(np.sin((hour - 8) / 8 * np.pi), 0, None) * 4.0 * (np.arange(n) // 144 % 3 != 0)
    heat = np.full(n, 2.0)
    dout = np.full(n, -20.0)
    d = np.zeros(n)
    k = 0.002
    for i in range(1, n):
        d[i] = d[i - 1] + a * d[i - 1] + b_fire * fire[i - 1] + b_pv * pv[i - 1] + k + rng.normal(0, 0.003)
    X = pd.DataFrame({"fire": fire, "pv": pv, "heat": heat, "dout": dout}, index=idx)
    return pd.Series(d, index=idx), X


def test_fit_recovers_fire_pv_and_tau():
    d, X = _synthetic()
    res = rooms.fit_room(d, X, pd.Series(True, index=d.index))
    assert res["status"] == "ok" and res["accepted"]
    assert res["fire_k_per_h"] > 0.03 and res["pv_k_per_h_kw"] < -0.01
    assert 5.0 <= res["tau_h"] <= 12.0
    assert res["mae3h_model"] < res["mae3h_const"]


def test_fit_needs_data():
    d, X = _synthetic(days=2)
    assert rooms.fit_room(d, X, pd.Series(True, index=d.index))["status"] == "too_little_data"


def test_clean_drops_shower_jumps():
    s = pd.Series([21.0] * 20)
    s.iloc[10] = 22.0                       # shower
    out = rooms.clean(s)
    assert np.isnan(out.iloc[10]) and out.drop(10).notna().all()


def test_features_in_kw():
    """The fit store has P in kW already and PV in W (0.85.1: 0.84.0 divided P by 1000 again)."""
    house = pd.DataFrame({"fireplace": [0.0, 1.0], "PV": [2000.0, 0.0], "P": [3.0, 1.0],
                          "AT": [0.0, 1.0], "RT": [22.0, 22.0]})
    f = rooms.features(house)
    assert list(f["pv"]) == [2.0, 0.0] and list(f["heat"]) == [3.0, 1.0] and list(f["dout"]) == [-22.0, -21.0]


# ------------------------------------------------------------------ weights and shift
def test_default_weights_and_saved_weights():
    w = rooms.weights(ROOMS, stored={})
    assert w == {"WZ": 1.0, "Bad": 1.0, "SZ": 0.0, "Abstell": 0.0}
    rooms.save_weights({"Bad": 3, "WZ": 9, "SZ": -1})
    assert rooms.load_weights() == {"Bad": 3.0, "WZ": 5.0, "SZ": 0.0}


def test_target_shift_weighted_and_limited():
    X = np.zeros((18, 4))
    model = {"rooms": {}}
    dev = {"WZ": 0.5, "Bad": -0.3}
    r = rooms.target_shift(ROOMS, model, dev, X, 0.5, {"WZ": 0.5, "Bad": 2.0})
    assert r["shift"][0] == pytest.approx(-(0.5 * 0.5 + 2.0 * -0.3) / 2.5)      # +0.14: heat more
    assert np.allclose(r["shift"], r["shift"][0])                               # no model: constant
    assert not r["limited"] and r["rooms"]["Bad"]["d_3h"] == -0.3
    r0 = rooms.target_shift(ROOMS, model, dev, X, 0.5, {})
    assert not np.any(r0["shift"]) and r0["weight_sum"] == 0.0
    r2 = rooms.target_shift(ROOMS, model, {"Bad": -2.0}, X, 0.5, {"Bad": 1.0})
    assert r2["shift"][0] == pytest.approx(0.5) and r2["limited"]


def test_target_shift_follows_the_model():
    X = np.zeros((18, 4))
    X[:, 0] = 1.0                                                               # fire burns
    model = {"rooms": {"WZ": {"accepted": True, "coef": {"a": -0.02, "fire": 0.02, "pv": 0, "heat": 0, "dout": 0, "k": 0}}}}
    r = rooms.target_shift(ROOMS, model, {"WZ": 0.0}, X, 1.0, {"WZ": 1.0})
    assert r["rooms"]["WZ"]["d_3h"] > 0.2 and r["shift"][-1] < r["shift"][0] <= 0.0


def test_live_update_clips_a_shower():
    st = {}
    assert rooms.live_update(st, "Bad", -0.2, None, [0, 0, 0, 0]) == -0.2
    v = rooms.live_update(st, "Bad", 1.5, None, [0, 0, 0, 0])
    assert v == pytest.approx(-0.2 + rooms.LIVE_GAIN * rooms.LIVE_CLIP_K)
    assert rooms.live_update(st, "Bad", None, None, [0, 0, 0, 0]) == v



def test_live_update_reads_old_float_state():
    st = {"Bad": 0.3}
    v = rooms.live_update(st, "Bad", 0.3, None, [0, 0, 0, 0])
    assert v == pytest.approx(0.3) and st["Bad"]["d"] == pytest.approx(0.3)


def test_live_update_restarts_on_a_new_model():
    st = {"WZ": {"d": -2.84, "epoch": "2026-12-17T17:43:00+00:00", "miss": 0}}
    v = rooms.live_update(st, "WZ", -0.2, None, [0, 0, 0, 0], epoch="2026-12-18T15:01:00+00:00")
    assert v == pytest.approx(-0.2) and st["WZ"]["epoch"] == "2026-12-18T15:01:00+00:00"
    # the same model keeps filtering
    v = rooms.live_update(st, "WZ", 1.0, None, [0, 0, 0, 0], epoch="2026-12-18T15:01:00+00:00")
    assert v == pytest.approx(-0.2 + rooms.LIVE_GAIN * rooms.LIVE_CLIP_K)


def test_live_update_snaps_after_a_lasting_gap():
    st = {"Ankleide": {"d": 9.0, "epoch": "e", "miss": 0}}
    for _ in range(rooms.LIVE_SNAP_CYCLES - 1):
        v = rooms.live_update(st, "Ankleide", -3.6, None, [0, 0, 0, 0], epoch="e")
    assert v > 8.0
    v = rooms.live_update(st, "Ankleide", -3.6, None, [0, 0, 0, 0], epoch="e")
    assert v == pytest.approx(-3.6) and st["Ankleide"]["miss"] == 0


def test_live_update_short_shower_does_not_snap():
    st = {"Bad OG": {"d": 0.0, "epoch": "e", "miss": 0}}
    for meas in (1.5, 1.5, 0.0, 1.5, 1.5, 0.0, 0.0):
        v = rooms.live_update(st, "Bad OG", meas, None, [0, 0, 0, 0], epoch="e")
    assert abs(v) < 0.3


def test_live_update_shower_and_airing_do_not_snap():
    """0.87.5, owner 2026-12-19: Bad OG +1 K for 90 min (shower), then −2 K (airing), then back –
    the measurement swings, so the state never jumps to it; a large held step (a faulty model) snaps
    once the last hour is steady, a small one is followed at the clipped rate."""
    st = {}
    rise = [0.0, 0.35, 0.7, 0.9, 1.0, 1.05, 1.0, 0.95, 0.9]                 # shower, 90 min
    air = [-0.5, -1.5, -2.0, -1.8, -1.4, -1.0, -0.7, -0.5, -0.3, -0.2]        # window open, back
    path = [rooms.live_update(st, "Bad OG", m, None, [0, 0, 0, 0], epoch="e") for m in [0.0] * 6 + rise + air]
    assert max(path) < 0.6 and min(path) > -0.6                            # rate-limited, never snapped
    st2 = {}
    for _ in range(6):
        rooms.live_update(st2, "WZ", 0.0, None, [0, 0, 0, 0], epoch="e")
    held = [rooms.live_update(st2, "WZ", 1.5, None, [0, 0, 0, 0], epoch="e") for _ in range(6)]
    assert held[-2] < 0.5 and held[-1] == pytest.approx(1.5)                 # steady 1 h → snapped
    assert len(st2["WZ"]["hist"]) == rooms.LIVE_STEADY_N
    small = [rooms.live_update(st2, "WZ", 2.3, None, [0, 0, 0, 0], epoch="e") for _ in range(16)]
    assert small[-1] == pytest.approx(2.3, abs=0.05)                         # 0.8 K: followed at 0.06 K/cycle


def test_accepted_model_refits_on_all_rows(monkeypatch):
    d, X = _synthetic()
    seen = []
    orig = rooms._fit_coef
    monkeypatch.setattr(rooms, "_fit_coef", lambda rows, split=False: seen.append(len(rows)) or orig(rows, split=split))
    res = rooms.fit_room(d, X, pd.Series(True, index=d.index))
    assert res["accepted"] and res["refit_all"]
    assert len(seen) == 2 and seen[1] > seen[0] == res["rows"]
    assert res["mae3h_model"] < res["mae3h_const"]


def _with_am(d, X, b_am, b_pm, seed=3):
    """Synthetic room with a PV effect b_am before local noon and b_pm after it."""
    rng = np.random.default_rng(seed)
    X = X.copy()
    X["am"] = rooms.morning(X.index)
    a = -1.0 / (6 * 8)
    v = np.zeros(len(X))
    for i in range(1, len(X)):
        b = b_am if X["am"].iloc[i - 1] else b_pm
        v[i] = v[i - 1] + a * v[i - 1] + b * X["pv"].iloc[i - 1] + 0.012 * X["fire"].iloc[i - 1] + rng.normal(0, 0.003)
    return pd.Series(v, index=X.index), X


def test_path_clip_is_around_the_start_value():
    c = {"a": -1.0 / (6 * 9), "fire": 0, "pv": 0, "heat": 0, "dout": 0, "k": 3.7 / (6 * 9) * -1}
    path = rooms.simulate(c, -3.7, np.zeros((18, 4)))
    assert path[-1] == pytest.approx(-3.7, abs=0.01)                    # 0.85.1 forced it to −3 K
    c2 = {"a": 0.0, "fire": 1.0, "pv": 0, "heat": 0, "dout": 0, "k": 0}
    assert rooms.simulate(c2, -3.7, np.c_[np.ones(18), np.zeros((18, 3))])[-1] == pytest.approx(-0.7)


def test_morning_only_pv_selects_the_split():
    d, X = _synthetic()
    d, X = _with_am(d, X, b_am=0.015, b_pm=0.0)
    res = rooms.fit_room(d, X, pd.Series(True, index=d.index))
    assert res["accepted"] and res["pv_split"]
    assert res["pv_am_k_per_h_kw"] > 0.06 and abs(res["pv_k_per_h_kw"]) < 0.02


def test_even_pv_stays_single():
    d, X = _synthetic()
    d, X = _with_am(d, X, b_am=-0.004, b_pm=-0.004)
    res = rooms.fit_room(d, X, pd.Series(True, index=d.index))
    assert res["accepted"] and not res["pv_split"] and res["pv_am_k_per_h_kw"] is None


def test_split_model_uses_the_am_column():
    c = {"a": 0.0, "fire": 0, "pv": 0.0, "heat": 0, "dout": 0, "k": 0, "pv_am": 0.01}
    X = np.zeros((6, 5))
    X[:, 1] = 2.0
    assert rooms.simulate(c, 0.0, X)[-1] == pytest.approx(0.0)              # afternoon
    X[:, 4] = 1.0
    assert rooms.simulate(c, 0.0, X)[-1] == pytest.approx(0.12)             # morning
    assert rooms.simulate(c, 0.0, X[:, :4])[-1] == pytest.approx(0.0)        # 4 columns: afternoon


def test_recent_days_weigh_more():
    idx = pd.date_range("2026-11-01", periods=40 * 144, freq="10min", tz="UTC")
    rows = pd.DataFrame({"d": 0.0, "dn": 0.0, "fire": 0.0, "pv": 0.0, "heat": 0.0, "dout": 0.0}, index=idx)
    rng = np.random.default_rng(5)
    rows["d"] = rng.normal(0, 0.05, len(idx))
    rows["dn"] = rows["d"] * (1 - 1.0 / 60) + np.where(idx < idx[-1] - pd.Timedelta(days=7), 0.004, -0.004)
    c = rooms._fit_coef(rows)
    # unweighted: (33 − 7) / 40 · 0.004 = 0.0026; with a 14-day half-life the last week pulls it to ≈ 0.0013
    assert 0.0005 < c["k"] < 0.0018


def test_a_tie_with_constant_is_not_accepted(monkeypatch):
    d, X = _synthetic()
    monkeypatch.setattr(rooms, "_validate", lambda c, dv, ok, Xv: ([0.1] * 60, [0.1] * 60))
    assert not rooms.fit_room(d, X, pd.Series(True, index=d.index))["accepted"]


def test_horizon_inputs_mark_local_morning(monkeypatch):
    monkeypatch.setattr(rooms.location, "time_zone", lambda: "Europe/Berlin")
    t0 = pd.Timestamp("2026-12-18T10:30:00Z")                            # 11:30 in Berlin
    X = rooms.horizon_inputs(12, fire=[0], pv_kw=[1.0], heat_kw=[2.0], ta=[0.0], room_ref=22.0, start=t0.timestamp())
    assert X.shape == (12, 5)
    assert list(X[:3, 4]) == [1.0, 1.0, 1.0] and X[3, 4] == 0.0

# ------------------------------------------------------------------ plan
P = tn.TwoNodeParams()
H, N = 24, 144


def _plan(shift=None):
    config.set_option("storage_objective", "weights")
    config.set_option("storage_ramp_kw_per_h", 0.0)
    ss = tn.steady_state(P, 22.3, 0.0, P.q0)
    ta, gain = np.zeros(N), np.full(N, P.q0)
    base = lf.simulate_heat(P, 22.3, ss["slab"], ta, gain, 22.3)
    return storage.plan(P, room=22.3, screed=ss["slab"], ta=ta, gain=gain, target=22.3, prices=[0.30, 0.45] * 12,
                        pv_surplus_kw=[0.0] * H, cop=[4.6] * H, baseline_heat=base, target_shift=shift)


def test_plan_zero_shift_is_the_plain_plan():
    a, b = _plan(), _plan([0.0] * N)
    assert a["heat_kw"] == b["heat_kw"] and b["target_shift_k"] is None


def test_plan_shift_raises_the_room():
    a, b = _plan(), _plan([0.3] * N)
    assert b["target_shift_k"][0] == pytest.approx(0.3)
    assert sum(b["heat_kw"]) > sum(a["heat_kw"])
    assert min(b["room_end_of_hour"][6:]) > min(a["room_end_of_hour"][6:])


def test_baseline_holds_the_same_shifted_target():
    """0.95.5, owner 2026-12-21: the band moves with the shift, "ohne Speicher" kept the plain target
    and the savings came out too small with a positive shift."""
    ss = tn.steady_state(P, 22.3, 0.0, P.q0)
    ta, gain = np.zeros(N), np.full(N, P.q0)
    plain = lf.simulate_heat(P, 22.3, ss["slab"], ta, gain, 22.3)
    assert np.allclose(lf.simulate_heat(P, 22.3, ss["slab"], ta, gain, 22.3, target_shift=[0.0] * N), plain)
    shifted = lf.simulate_heat(P, 22.3, ss["slab"], ta, gain, 22.3, target_shift=[0.3] * 6)   # last value holds
    assert np.allclose(shifted, lf.simulate_heat(P, 22.3, ss["slab"], ta, gain, 22.6))
    b = storage.plan(P, room=22.3, screed=ss["slab"], ta=ta, gain=gain, target=22.3, prices=[0.30, 0.45] * 12,
                     pv_surplus_kw=[0.0] * H, cop=[4.6] * H, baseline_heat=shifted, target_shift=[0.3] * N)
    assert min(b["baseline_room_end_of_hour"][12:]) > 22.45           # baseline at the shifted target too


# ------------------------------------------------------------------ cycle
def _cycle(mode, values):
    config.set_option("room_control_mode", mode)
    _setup(ROOMS)
    rooms.save_weights({"WZ": 0.5, "Bad": 2.0})
    ha = FakeHA(dict(BASE, **values))
    t0 = datetime(2026, 12, 1, 9, 0, tzinfo=timezone.utc).timestamp()
    ft = cycle.FloorTwin(ha)
    ft.run_cycle(t0)
    return ft.run_cycle(t0 + 600), ha


def test_cycle_shadow_shows_but_does_not_shift():
    row, ha = _cycle("shadow", {"sensor.wz": 22.8, "sensor.bad": 22.0, "sensor.sz": 19.0})
    R = row["rooms"]
    assert R["mode"] == "shadow" and R["status"] == "ok"
    assert R["weighted_mean"] == pytest.approx((0.5 * 22.8 + 2.0 * 22.0) / 2.5, abs=0.01)
    assert R["target_ref"] > R["target"]                      # bath too cold → heat the reference more
    assert row["target_eff"] == pytest.approx(22.3)           # shadow: control unchanged
    assert "SZ" in R["rooms"] and R["rooms"]["SZ"]["weight"] == 0.0
    value, attrs = ha.written["sensor.floortwin_room_weighted"]
    assert value == pytest.approx(R["weighted_mean"]) and attrs["room_control_mode"] == "shadow"


def test_cycle_active_shifts_the_target():
    row, _ = _cycle("active", {"sensor.wz": 22.8, "sensor.bad": 22.0, "sensor.sz": 19.0})
    assert row["target_eff"] == pytest.approx(row["rooms"]["target_ref"], abs=0.01) and row["target_eff"] > 22.3


def test_cycle_logs_the_shift_the_plan_used():
    """0.111.3: without it the charts drew the future band around the plain target."""
    config.set_option("storage_mode", "active")
    row, _ = _cycle("active", {"sensor.wz": 22.8, "sensor.bad": 22.0, "sensor.sz": 19.0})
    shift = row["storage"]["target_shift_k"]
    assert len(shift) == len(row["storage"]["heat_kw"])
    assert shift[0] == pytest.approx(row["rooms"]["shift_k"], abs=0.02) and shift[0] > 0


def test_cycle_off_has_no_room_block():
    row, ha = _cycle("off", {"sensor.wz": 22.8, "sensor.bad": 22.0})
    assert "rooms" not in row and "sensor.floortwin_room_weighted" not in ha.written


# ------------------------------------------------------------------ web
def test_rooms_page_and_actions(monkeypatch):
    _setup(ROOMS)
    c = TestClient(server.create_app())
    j = c.get("/api/rooms").json()
    assert j["configured"] and j["mode"] == config.ROOM_CONTROL_MODE
    assert [r["name"] for r in j["rooms"]] == ["WZ", "Bad", "SZ"] and j["rooms"][2]["weight"] == 0.0
    monkeypatch.setattr(server, "is_ingress", lambda conn: True)
    r = c.post("/api/action/rooms_weights", json={"weights": {"Bad": "2,5", "Nope": 1},
                                                    "offsets": {"Bad": "1,0", "SZ": "−1,5"}}).json()
    assert r["ok"] and rooms.load_weights() == {"Bad": 2.5}
    assert rooms.load_offsets() == {"Bad": 1.0, "SZ": -1.5}
    j = c.get("/api/rooms").json()
    assert j["rooms"][1]["offset_k"] == 1.0 and j["rooms"][0]["offset_k"] == 0.0 and j["max_offset_k"] == 2.0
    assert not c.post("/api/action/rooms_weights", json={"offsets": {"Bad": "x"}}).json()["ok"]
    assert not c.post("/api/action/rooms_mode", json={"mode": "bogus"}).json()["ok"]


def test_nightly_fits_and_stores(monkeypatch):
    config.set_option("room_control_mode", "shadow")
    _setup(ROOMS)
    d, X = _synthetic()
    house = pd.DataFrame({"RT": 22.0, "AT": X["dout"] + 22.0, "P": X["heat"], "PV": X["pv"] * 1000,
                          "fireplace": X["fire"], "dhw": 0.0, "ok": True}, index=d.index)
    grid = pd.DataFrame({"WZ": 22.0 + d, "Bad": 22.0 - d}, index=d.index)
    monkeypatch.setattr(rooms, "ingest", lambda ha, g, rl, now=None: (grid, {"status": "ok"}))
    out = rooms.nightly(None, house, now=d.index[-1].to_pydatetime())
    assert out["status"] == "ok" and set(out["accepted"]) == {"WZ", "Bad"}
    m = rooms.load_model()
    assert m["rooms"]["Bad"]["fire_k_per_h"] < 0 < m["rooms"]["WZ"]["fire_k_per_h"]
    assert list(rooms.load_grid().columns) == ["WZ", "Bad"]
    config.set_option("room_control_mode", "off")
    assert rooms.nightly(None, house)["status"] == "skipped"


# ------------------------------------------------------------------ 0.84.1: own offsets
def test_offsets_default_store_and_clip():
    rl = [balance.Room("Bad", "sensor.bad", "regulate", target_offset_k=0.5), balance.Room("WZ", "sensor.wz")]
    assert rooms.offsets(rl, stored={}) == {"Bad": 0.5, "WZ": 0.0}
    rooms.save_offsets({"Bad": 3.0, "WZ": -0.73})
    assert rooms.load_offsets() == {"Bad": 2.0, "WZ": -0.75}
    assert rooms.offsets(rl) == {"Bad": 2.0, "WZ": -0.75}


def test_target_shift_uses_own_offsets():
    X = np.zeros((18, 4))
    w = {"WZ": 1.0, "Bad": 1.0}
    r = rooms.target_shift(ROOMS, {}, {"WZ": 0.0, "Bad": 0.0}, X, 2.0, w, {"WZ": 0.0, "Bad": 1.0})
    assert r["shift"][0] == pytest.approx(0.5) and r["rooms"]["Bad"]["offset_k"] == 1.0
    r0 = rooms.target_shift(ROOMS, {}, {"WZ": 0.4, "Bad": -0.3}, X, 2.0, w, {"WZ": 0.4, "Bad": -0.3})
    assert r0["shift"][0] == pytest.approx(0.0)


def test_cycle_reports_room_targets_and_error():
    rooms.save_offsets({"Bad": 0.5})
    row, ha = _cycle("shadow", {"sensor.wz": 22.8, "sensor.bad": 22.0})
    R = row["rooms"]
    assert R["rooms"]["Bad"]["room_target"] == pytest.approx(22.8) and R["rooms"]["Bad"]["error_k"] == pytest.approx(-0.8)
    assert R["weighted_error_k"] == pytest.approx((0.5 * 0.5 + 2.0 * -0.8) / 2.5, abs=0.002)
    assert ha.written["sensor.floortwin_room_weighted"][1]["weighted_error_k"] == R["weighted_error_k"]


# ------------------------------------------------------------------ 0.85.1: units and guards
def test_live_inputs_in_kw_stay_plausible(monkeypatch):
    """Nightly fit on store units, then the live forecast with heat in kW: tenths of a K, not tens."""
    config.set_option("room_control_mode", "shadow")
    _setup(ROOMS)
    rng = np.random.default_rng(3)
    d, X = _synthetic()
    X["heat"] = np.clip(2.0 + rng.normal(0, 1.0, len(X)), 0, 6)
    house = pd.DataFrame({"RT": 22.0, "AT": X["dout"] + 22.0, "P": X["heat"], "PV": X["pv"] * 1000,
                          "fireplace": X["fire"], "dhw": 0.0, "ok": True}, index=d.index)
    grid = pd.DataFrame({"WZ": 22.0 + d, "Bad": 22.0 - d}, index=d.index)
    monkeypatch.setattr(rooms, "ingest", lambda ha, g, rl, now=None: (grid, {"status": "ok"}))
    rooms.nightly(None, house, now=d.index[-1].to_pydatetime())
    model = rooms.load_model()
    assert model["version"] == rooms.MODEL_VERSION
    Xl = rooms.horizon_inputs(18, fire=np.zeros(18), pv_kw=np.zeros(18), heat_kw=np.full(18, 4.0),
                              ta=np.full(18, 2.0), room_ref=22.0)
    r = rooms.target_shift(ROOMS, model, {"WZ": 0.1, "Bad": -0.1}, Xl, 0.5, {"WZ": 1.0, "Bad": 1.0})
    for name in ("WZ", "Bad"):
        assert abs(r["rooms"][name]["d_3h"]) < 0.5


def test_old_model_version_is_not_used():
    rooms.save_model({"status": "ok", "rooms": {"WZ": {"accepted": True, "coef": {"a": -0.02, "heat": 50.0}}}})
    assert rooms.load_model() == {}


def test_inputs_clipped_to_the_learned_range():
    coef = {"a": -0.02, "fire": 0.0, "pv": 0.0, "heat": 0.01, "dout": 0.0, "k": 0.0,
            "x_lo": [0, 0, 0, -30], "x_hi": [1, 8, 0.008, 10]}
    X = np.zeros((18, 4))
    X[:, 2] = 4.0                                     # kW, while the model knew 0 … 0.008
    path = rooms.simulate(coef, 0.0, X)
    assert abs(path[-1]) < 0.01
    big = dict(coef, heat=10.0, x_lo=None, x_hi=None)
    assert rooms.simulate(big, 0.0, X)[-1] == rooms.PATH_CLIP_K


def test_export_holds_the_room_files():
    from floortwin import export
    import io, zipfile
    rooms.save_weights({"WZ": 1.0})
    rooms.save_offsets({"WZ": 0.5})
    rooms.save_model({"status": "ok", "version": rooms.MODEL_VERSION, "rooms": {}})
    names = set(zipfile.ZipFile(io.BytesIO(export.build_zip(days=1))).namelist())
    assert {"state/rooms_model.json", "state/rooms_weights.json", "state/rooms_offsets.json"} <= names


# ------------------------------------------------------------------ 0.87.0: input for the circuit balancing
def _house_grid():
    d, X = _synthetic()
    house = pd.DataFrame({"RT": 22.0, "AT": X["dout"] + 22.0, "P": X["heat"], "PV": X["pv"] * 1000,
                          "fireplace": X["fire"], "dhw": 0.0, "ok": True}, index=d.index)
    grid = pd.DataFrame({"WZ": 22.0 + d}, index=d.index)
    return d, house, grid


def test_disturbance_response_removes_the_fire_days():
    d, house, grid = _house_grid()
    model = rooms.fit_all(house, grid, [ROOMS[0]], now=d.index[-1])
    assert model["rooms"]["WZ"]["accepted"]
    bi = rooms.balance_input(house, grid, model, [ROOMS[0]], now=d.index[-1])
    wz = bi["rooms"]["WZ"]
    # a fire every other evening makes the raw daily means jump; the corrected ones stay flat
    assert wz["noise_corr"] < 0.5 * wz["noise_day"] and wz["source"] == "corrected"
    days = list(wz["days"].values())
    assert len(days) >= 10 and all(v["night"] is not None for v in days[1:])


def test_balance_temps_only_after_the_revision():
    stored = {"balance_input": {"rooms": {
        "WZ": {"source": "corrected", "days": {"2026-12-08": {"day": 23.0, "corr": 22.0, "night": 22.5},
                                               "2026-12-10": {"day": 23.0, "corr": 22.2, "night": 22.5},
                                               "2026-12-11": {"day": 23.0, "corr": 22.4, "night": 22.5}}},
        "SZ": {"source": "day", "days": {"2026-12-11": {"day": 20.0, "corr": 19.0, "night": 21.0}}}}}}
    t = rooms.balance_temps(since="2026-12-09T11:28:00+00:00", stored=stored)
    assert t["WZ"] == {"temp": pytest.approx(22.3), "days": 2, "source": "corrected"}
    assert t["SZ"]["temp"] == pytest.approx(20.0)


def test_with_room_temps_recomputes_bias_and_spread():
    setup = balance.Setup(rooms=[balance.Room("A", "s.a", "regulate"), balance.Room("B", "s.b", "regulate"),
                                 balance.Room("C", "s.c", "ignore")])
    summ = {"rooms": {n: {"temp": 22.0, "target": 22.0, "bias": 0.0, "bias_rel": 0.0, "heat_w": 300.0} for n in "ABC"},
            "mean_bias": 0.0, "spread": 0.0}
    out = balance.with_room_temps(summ, setup, {"A": {"temp": 22.4, "source": "corrected"}})
    assert out["rooms"]["A"]["bias"] == pytest.approx(0.4) and out["rooms"]["A"]["temp_nights"] == 22.0
    assert out["spread"] == pytest.approx(0.4) and out["mean_bias"] == pytest.approx(0.2)
    assert out["rooms"]["B"]["bias_rel"] == pytest.approx(-0.2)
    assert out["room_source"] == {"A": "corrected", "B": "nights", "C": "nights"}
    assert summ["rooms"]["A"]["temp"] == 22.0                                # input untouched


def test_balancing_switch(monkeypatch):
    setup = balance.Setup(rooms=[balance.Room("A", "s.a", "regulate"), balance.Room("B", "s.b", "regulate")])
    summ = {"rooms": {n: {"temp": 22.0, "target": 22.0, "bias": 0.0, "bias_rel": 0.0} for n in "AB"}}
    rev = {"id": 2, "settle_until": "2026-12-09T11:28:00+00:00"}
    temps = {"A": {"temp": 22.5, "days": 5, "source": "corrected"}, "B": {"temp": 22.0, "days": 5, "source": "day"}}
    monkeypatch.setattr(rooms, "balance_temps", lambda since=None, stored=None: temps)
    config.set_option("balance_room_source", "nights")
    assert balance_job.room_model_summary(summ, setup, rev) is summ
    config.set_option("balance_room_source", "room_model")
    out = balance_job.room_model_summary(summ, setup, rev)
    assert out["rooms"]["A"]["bias_rel"] == pytest.approx(0.25) and out["spread"] == pytest.approx(0.5)
    temps["B"]["days"] = 2                                                   # too few days: the nights stay
    out = balance_job.room_model_summary(summ, setup, rev)
    assert out["room_source_note"] == "too_few_days" and out["rooms"]["A"]["temp"] == 22.0
    config.set_option("balance_room_source", "nights")


def test_rooms_page_shows_the_balancing_input(monkeypatch):
    data = balance_job.load()
    balance_job.save_setup(data, balance.Setup(rooms=ROOMS, circuits=[balance.Circuit(name="c1", room="WZ")],
                                               distributors=[balance.Distributor(name="d1")]),
                           since=datetime(2026, 10, 1, tzinfo=timezone.utc))
    balance_job.save(data)
    d, house, grid = _house_grid()
    model = rooms.fit_all(house, grid, [ROOMS[0]], now=d.index[-1])
    model["balance_input"] = rooms.balance_input(house, grid, model, [ROOMS[0]], now=d.index[-1])
    rooms.save_model(model)
    from floortwin.web import roomsview
    b = roomsview.rooms_view()["balance"]
    assert b["source"] == "nights" and b["sources"] == ["nights", "room_model"] and b["status"] == "ok"
    wz = next(r for r in b["rooms"] if r["name"] == "WZ")
    assert wz["days"] >= 10 and wz["corr"] is not None and wz["source"] == "corrected"
    saved = {}
    from floortwin.web import settings
    monkeypatch.setattr(settings, "expert_save", lambda body: saved.update(body["values"]) or {"ok": True})
    assert roomsview.set_balance_source({"source": "room_model"})["ok"] and saved == {"balance_room_source": "room_model"}
    assert not roomsview.set_balance_source({"source": "x"})["ok"]


def test_balancing_card_says_why_it_is_empty():
    """0.87.1: before the first room fit after the update the page says what is missing."""
    _setup(ROOMS)
    from floortwin.web import roomsview
    config.set_option("room_control_mode", "shadow")
    rooms.save_model({"version": rooms.MODEL_VERSION, "fitted_at": "2026-12-18T15:01:00+00:00", "rooms": {}})
    assert roomsview.rooms_view()["balance"]["status"] == "pending"
    config.set_option("room_control_mode", "off")
    assert roomsview.rooms_view()["balance"]["status"] == "mode_off"
    config.set_option("room_control_mode", "shadow")
    d, house, grid = _house_grid()
    model = rooms.fit_all(house, grid, [ROOMS[0]], now=d.index[-1])
    model["balance_input"] = rooms.balance_input(house, grid, model, [ROOMS[0]], now=d.index[-1])
    rooms.save_model(model)
    assert roomsview.rooms_view()["balance"]["status"] == "no_days"         # revision newer than the data


def test_circuits_page_says_which_room_temperatures(monkeypatch):
    """0.87.2: the Heizkreise page shows the source in effect; a switch asks for a new evaluation."""
    from floortwin.web import circuits, roomsview, settings
    config.set_option("balance_room_source", "room_model")
    assert circuits.room_source({})["note"] == "pending"                     # summary from before the switch
    assert circuits.room_source({"room_source_note": "too_few_days"}) == {
        "option": "room_model", "used": "nights", "note": "too_few_days"}
    assert circuits.room_source({"room_source": {"A": "corrected"}}) == {"option": "room_model", "used": "room_model", "note": None}
    config.set_option("balance_room_source", "nights")
    setup = balance.Setup(rooms=[balance.Room("A", "s.a", "regulate")])
    data = {"summary": {"rooms": {"A": {"temp": 22.4, "temp_nights": 22.1, "bias": 0.4, "bias_rel": 0.0}},
                        "room_source": {"A": "corrected"}}}
    row = circuits.rooms(data, setup)[0]
    assert row["temp_nights"] == 22.1 and row["source"] == "corrected"
    monkeypatch.setattr(settings, "expert_save", lambda body: {"ok": True})
    if os.path.exists(balance_job.flag_path()):
        os.remove(balance_job.flag_path())
    assert roomsview.set_balance_source({"source": "room_model"})["ok"]
    assert os.path.exists(balance_job.flag_path())


# ------------------------------------------------------------------ 0.87.5: smoothed values on the page
def test_cycle_and_page_report_the_smoothed_values(monkeypatch):
    rooms.save_offsets({"Bad": 0.5})
    row, _ = _cycle("shadow", {"sensor.wz": 22.8, "sensor.bad": 22.0})
    R = row["rooms"]
    bad = R["rooms"]["Bad"]
    assert bad["temp_smooth"] == pytest.approx(bad["temp"], abs=0.02)        # steady: smoothed = measured
    assert bad["error_smooth_k"] == pytest.approx(bad["error_k"], abs=0.02)
    assert R["weighted_mean_smooth"] == pytest.approx(R["weighted_mean"], abs=0.02)
    assert R["weighted_error_smooth_k"] == pytest.approx(R["weighted_error_k"], abs=0.02)
    from floortwin.web import roomsview
    monkeypatch.setattr(roomsview, "last_cycle_with", lambda pred, max_rows=12: row)
    v = roomsview.rooms_view()
    assert v["live"]["weighted_mean_smooth"] == R["weighted_mean_smooth"]
    assert v["live"]["weighted_error_smooth_k"] == R["weighted_error_smooth_k"]
    b = next(r for r in v["rooms"] if r["name"] == "Bad")
    assert b["temp_smooth"] == pytest.approx(bad["temp_smooth"]) and b["error_smooth_k"] == pytest.approx(bad["error_smooth_k"])
