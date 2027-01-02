"""0.115.0: calm control per heating window (``hp_freq_limit_window``, under trial)."""

import json
import math

import pytest

from floortwin import config, development, freqctl, freqlimit, freqlimit_texts, heatwindow as hw, hpdrive
from floortwin.web import hp as web_hp

from .test_freqctl import _ctx, _run
from .test_freqlimit import _heat, _profile

T0 = 1_798_000_000.0


@pytest.fixture(autouse=True)
def _option():
    new = {"thermal_power_entity": "sensor.heat", "hp_compressor_frequency_entity": "sensor.hz", "hp_freq_limit_enabled": True,
           "hp_freq_limit_min_hz": 25, "hp_freq_limit_max_hz": 120, "hp_freq_limit_window": True}
    old = {k: getattr(config, k.upper()) for k in new}
    for k, v in new.items():
        config.set_option(k, v)
    yield
    for k, v in old.items():
        config.set_option(k, v)


def hz_for(kw):
    return round(kw * 10.0)                       # 0.1 kW per Hz


def window(st, t, *, minutes=60, heat=3.0, net=2.5, base=3.0, hz=30, temp=0.0, rh=92.0, defrost=True, used=True):
    """One heating window of ``minutes`` with constant heat, then 6 min defrost and 10 min recovery."""
    for _ in range(minutes):
        t += 60
        hw.minute(st, t, phase="settled", freq=hz, power_kw=heat, net_kw=net, base_kw=base, temp=temp, rh=rh, hz=hz, used=used)
    if defrost:
        for i in range(16):
            t += 60
            hw.minute(st, t, phase="defrost" if i < 6 else "after_defrost", freq=60, power_kw=-6.0 if i < 6 else 5.0,
                      net_kw=net, temp=temp, rh=rh, hz=hz, used=used)
    return t


def close(st, t):
    hw.minute(st, t + 60, phase="off", freq=0, power_kw=0.0, net_kw=None)


def plan(st, t, net=2.5, temp=0.0, **kw):
    return hw.plan(st, t, net_kw=net, temp=temp, rh=92.0, hz_for=hz_for, **kw)


def test_account_and_learning_of_a_window():
    st = {}
    t = window(st, window(st, T0))
    close(st, t)
    first, second = hw.windows(st)
    assert not first["full"] and second["full"]                    # the first began in the middle
    assert second["minutes"] == pytest.approx(71, abs=2)             # from the end of the defrost on
    assert second["factor"] == pytest.approx(1.0)
    assert second["lost_min"] == pytest.approx(16, abs=1)
    assert second["lost_heat"] == pytest.approx(-6 * 6 / 60 + 5 * 10 / 60, abs=0.1)
    # planned minus delivered, defrost included, plus what came in
    want = second["carry_kwh"] + (2.5 - 3.0) * 1.0 + 2.5 * 16 / 60 - second["lost_heat"]
    assert second["miss_kwh"] == pytest.approx(want, abs=0.08)


def test_carried_heat_is_not_learned():
    """Owner 2026-12-27: the heat carried over must not count for the learning."""
    seen = []
    for carry in (0.0, 0.9, -0.9):
        st = {}
        t = window(st, T0)
        st["window"]["cur"]["miss"] = st["window"]["cur"]["carry"] + carry
        close(st, window(st, t))
        w = hw.windows(st)[-1]
        assert w["carry_kwh"] == pytest.approx(carry)
        seen.append({k: w[k] for k in ("minutes", "factor", "lost_min", "lost_heat", "temp", "rh", "hz")})
        e = hw.expect(st, t, 0.0, 92.0, 30.0)
        seen[-1].update(e)
    assert seen[0] == seen[1] == seen[2]


def test_carry_goes_on_once_only():
    cur = {"miss": 0.8, "carry": 0.0}
    assert hw._carry(cur) == pytest.approx(0.8)
    assert hw._carry({"miss": 0.8, "carry": 0.8}) == 0.0           # still there: the plan's business now
    assert hw._carry({"miss": 1.0, "carry": 0.7}) == pytest.approx(0.3)
    assert hw._carry({"miss": -0.4, "carry": 0.7}) == pytest.approx(-0.4)
    assert hw._carry({"miss": 5.0, "carry": 0.0}) == hw.CARRY_MAX_KWH


def test_similar_window_starts_with_the_learned_frequency():
    fresh = plan({}, T0)
    st = {}
    t = T0
    for _ in range(4):                                             # 10 % less heat than the profile here
        t = window(st, t, heat=2.7, base=3.0)
    close(st, t)
    learned = plan(st, t + 3600)
    assert learned["factor"] == pytest.approx(0.9, abs=0.02)
    assert learned["profile_kw"] > learned["kw"] * 1.08
    assert hz_for(learned["profile_kw"]) > hz_for(fresh["profile_kw"])
    far = plan({"window": {"log": hw.windows(st)}}, t + 3600, temp=-12.0)     # another situation: untouched
    assert far["factor"] == pytest.approx(1.0, abs=0.01)


def test_one_frequency_through_the_window():
    """More heat at first and less at the end is planned for: no change."""
    st = {}
    t = window(st, T0)
    first = plan(st, t)
    assert not first["hold"]
    q = first["profile_kw"]
    for i in range(6):
        heat = q * (1.04 - 0.016 * i)
        for _ in range(10):
            t += 60
            hw.minute(st, t, phase="settled", freq=hz_for(q), power_kw=heat, net_kw=2.5, base_kw=q, temp=0.0, rh=92.0, hz=30)
        p = plan(st, t, held_kw=q)
        assert p["hold"] and p["kw"] == first["kw"]
    assert st["window"]["cur"]["changes"] == 0


def test_plan_change_and_big_miss_change_the_frequency():
    st = {}
    t = window(st, T0)
    first = plan(st, t)
    assert plan(st, t + 600, net=2.6, held_kw=first["profile_kw"])["hold"]
    more = plan(st, t + 600, net=3.6, held_kw=first["profile_kw"])
    assert not more["hold"] and more["kw"] > first["kw"] + 0.8
    st["window"]["cur"].update(losing=False, miss=1.4)
    assert plan(st, t + 700, net=3.6, held_kw=more["profile_kw"])["kw"] > more["kw"]


def test_longer_window_is_planned_on():
    """Past the expected end the heat for the defrost is not added again and again."""
    st = {}
    t = window(st, T0)
    q = plan(st, t)["profile_kw"]
    for _ in range(24):
        for _ in range(10):
            t += 60
            hw.minute(st, t, phase="settled", freq=30, power_kw=q, net_kw=2.5, base_kw=q, temp=0.0, rh=92.0, hz=30)
        p = plan(st, t, held_kw=q)
        q = p["profile_kw"]
        assert p["rest_min"] >= hw.MIN_REST_MIN
    assert q == pytest.approx(2.5, abs=0.6)
    assert -1.3 < st["window"]["cur"]["miss"] < 0.3                  # the defrost's heat is stored, no more


def test_limits_mild_weather_and_history():
    st = {"window": {"cur": None}}
    w = plan(st, T0, net=2.0, temp=10.0)
    assert w["minutes"] is None and w["loss_kwh"] == 0 and w["kw"] == pytest.approx(2.0)
    assert plan({}, T0, net=5.0, max_kw=5.1)["kw"] <= 5.1
    ev = [{"t": f"2026-12-01T{h:02d}:00:00+00:00", "dur_min": 10.0, "at": -2.0, "f": 30.0} for h in range(0, 20, 2)]
    hist = hw.history_minutes(ev + [{"t": "x"}])
    assert len(hist) == 9 and hist[0] == (-2.0, 30.0, 110.0)
    assert hw.expect({}, T0, -2.0, None, 30.0, hist)["minutes"] == 110.0
    assert hw.expect({}, T0, -2.0, None, 30.0)["minutes"] == hw.DEFAULT_MINUTES


def test_restart_gap_hot_water_and_missing_values():
    st = {}
    t = window(st, T0, minutes=20, defrost=False)
    miss = st["window"]["cur"]["miss"]
    hw.minute(st, t + 7200, phase="settled", freq=30, power_kw=9.0, net_kw=2.5, base_kw=3.0, temp=0.0, hz=30)
    assert st["window"]["cur"]["miss"] == miss                      # a gap is not booked
    hw.minute(st, t + 7260, phase="settled", freq=30, power_kw=None, net_kw=2.5, temp=0.0, hz=30)
    assert st["window"]["cur"]["miss"] == miss
    hw.minute(st, t + 7320, phase="defrost", freq=60, power_kw=5.0, net_kw=2.5, temp=0.0, dhw=True)
    assert st["window"]["cur"] is None and hw.windows(st)[-1]["ended_by"] == "dhw"
    assert not hw.windows(st)[-1]["full"]


def test_setpoint_stays_while_the_degree_minutes_fit():
    assert hw.keep_setpoint(28.0, 28.4, -285.0, -280.0, "cap")
    assert not hw.keep_setpoint(28.0, 23.0, -285.0, -280.0, "cap")    # just after a defrost: they would fall
    assert not hw.keep_setpoint(28.0, 28.0, -250.0, -280.0, "cap")
    assert not hw.keep_setpoint(None, 28.0, -280.0, -280.0, "cap")
    assert not hw.keep_setpoint(28.0, 28.0, -235.0, -220.0, "low")
    est = {"gm_now": -284.0, "gm_start": -200.0, "status": "running"}
    kw = dict(supply=28.3, est=est, delivered_kw=2.5, now=T0, freq_mode="cap", gm_target=-280.0)
    out, info = hpdrive.drive(30.0, 2.5, False, st={}, setpoint=28.0, **kw)
    assert out == pytest.approx(28.0) and info["setpoint_kept"]
    out, info = hpdrive.drive(30.0, 2.5, False, st={}, **kw)
    assert out == pytest.approx(28.3) and "setpoint_kept" not in info
    assert "setpoint_kept" not in hpdrive.drive(30.0, 2.5, False, st={}, setpoint=28.0, freq_lagging=True, **kw)[1]


def test_no_spike_before_hot_water():
    assert hw.rate_before_dhw(2.0, 6.2, [2.0, 2.2, 2.2, 2.2]) == 2.2
    assert hw.rate_before_dhw(2.0, 2.1, [2.0, 3.0]) == 2.1
    assert hw.rate_before_dhw(2.4, 4.8, [2.4, 0.0, None, 0.0]) == 2.4


def test_decide_uses_the_window_and_holds():
    t0, prof, st = T0, _profile(), {"trim_kw": 0.8}
    win = {"kw": 4.0, "profile_kw": 4.0, "factor": 1.0, "hold": False}
    args = dict(on=True, sending=True, demand_kw=9.0, temp=-5.0, dhw_on=False, f_low=None, prof=prof)
    a = freqlimit.decide(st, t0, window=lambda: win, **args)
    assert a["wanted_kw"] == 4.0 and a["window"]["kw"] == 4.0 and st["trim_kw"] == 0.0
    assert a["hz"] == freqlimit.hz_for_heat(4.0, -5.0, st, prof)["hz"]
    # a held limit stays, also after the usual 30 min and with ice
    b = freqlimit.decide(st, t0 + 7200, evap=-20.0, window=lambda: dict(win, profile_kw=4.6, hold=True), **args)
    assert b["hz"] == a["hz"] and b["kept"]
    c = freqlimit.decide(st, t0 + 7800, window=lambda: dict(win, profile_kw=4.1), **args)
    assert c["hz"] == freqlimit.hz_for_heat(4.1, -5.0, st, prof)["hz"]
    # released: the window is not asked
    r = freqlimit.decide(st, t0 + 8000, window=lambda: pytest.fail("asked"), **dict(args, dhw_on=True))
    assert r["status"] == "released"


def test_minute_loop_leaves_the_window_alone():
    for win, changed in ((False, True), (True, False)):
        out = _run({}, _profile(), _ctx(wanted_kw=_heat(60, -5.0), window=win), 40, 60.0, _heat(60, -5.0) - 0.8)
        assert any("cap" in o for o in out) is changed


def test_texts_view_and_results(monkeypatch):
    st = {}
    t = window(st, window(st, T0, used=False), used=False)
    t = window(st, window(st, t))
    close(st, t)
    p = plan(st, t)
    info = {"status": "limiting", "mode": "cap", "hz": 28, "wanted_kw": p["kw"], "predicted_kw": 2.8, "floor_hz": 25,
            "window": dict(p, miss_kwh=-0.2, end_miss_kwh=0.1, hold=True), "gap_k": 8.0, "gap_ref_k": 5.0, "ice_factor": 0.9,
            "freq_now_hz": 28, "delivered_kw": 2.7}
    block = " ".join(freqlimit_texts.freqlimit_block(info))
    assert "Heizfenster" in block and "Vereisung" not in block and "0,20 kWh mehr" in block
    chain = freqlimit_texts.hz_chain({"freqlimit": info, "C": {}, "storage": {"freq_hz": [27], "heat_kw": [2.5], "outdoor": [0.0]}})
    assert len(chain) == 6 and "Konto" in chain[2] and "Halten" in chain[4] and "Vereisung" not in " ".join(chain)
    rows = web_hp.windows_view(st)
    assert rows and {r["used"] for r in rows} == {True, False}
    from floortwin import state
    monkeypatch.setattr(state, "load", lambda: {"freqlimit": st})
    r = development.window_results()
    assert len(r["columns"]) == 3 and len(r["rows"]) == 5
    monkeypatch.setattr(state, "load", lambda: {})
    assert development.window_results()["rows"] == []


def test_needs_the_two_sensors():
    assert hw.enabled()
    config.set_option("thermal_power_entity", "")
    assert not hw.enabled()
    assert development.window_results()["rows"] == []


def test_phases_match_the_minute_loop():
    """The account reads the phases of freqctl.tick by name."""
    assert {"defrost", "after_defrost", "off", "settled"} <= set(freqlimit_texts.TICK_PHASE)
    assert freqctl.TICK_S == 60.0


def test_in_the_cycle_only_when_switched_on(monkeypatch):
    """Off: the row looks as before, but the account runs.  On: one frequency through noise of the plan and the measurement."""
    from floortwin import storage

    from .test_dhw_gm import _fake_plan, _gm_ha, _t
    monkeypatch.setattr(freqlimit.hpprofile, "load", lambda: _profile())
    config.set_option("mode", "active")
    config.set_option("heating_power_entity", "")
    seen = {}
    for on in (False, True):
        config.set_option("hp_freq_limit_window", on)
        t0 = _t(12)
        ha, ft = _gm_ha(t0, [-300.0])
        ha.values.update({"binary_sensor.dhw": "off", "sensor.hz": "55", "sensor.heat": "4600", "sensor.supply": "30"})
        rows = []
        for k in range(9):
            heat = 4.0 + (0.25 if k % 2 else -0.25)
            monkeypatch.setattr(storage, "plan", lambda *a, h=heat, **kw: _fake_plan([h]))
            row = ft.run_cycle(t0 + 600 * k)
            assert "failed" not in str(row.get("freqlimit", {}).get("status"))
            rows.append(row)
            hz = row["freqlimit"]["hz"]                                    # the compressor follows, the heat as in the profile
            ha.values.update({"sensor.hz": str(hz), "sensor.heat": str(1000.0 * _heat(hz, row["meas"]["outdoor"]))})
            for m in range(10):
                ft.freq_tick(t0 + 600 * k + 60 * m + 1)
        fl = [r["freqlimit"] for r in rows]
        assert all(f["status"] == "limiting" and bool(f.get("window")) is on for f in fl)
        assert ft.state["freqlimit"]["window"]["cur"]["min"] > 60          # booked in both cases
        seen[on] = [f["hz"] for f in fl]
        json.dumps(rows[-1])
    assert len(set(seen[True])) <= 2 and len([1 for a, b in zip(seen[False], seen[False][1:]) if a != b]) > 4, seen


# ------------------------------------------------------------------ 0.119.0: countdown, minutes above the limit, net start
def test_the_countdown_of_the_heat_pump_sets_the_length():
    st = {}
    t = window(st, window(st, T0), minutes=100, defrost=False)              # longer than expected
    late = plan(st, t)
    assert late["rest_min"] == hw.MIN_REST_MIN and not late["countdown"]
    waiting = plan(st, t, countdown={"minutes": None, "start": 60.0})        # it has not even started
    assert waiting["rest_min"] == hw.COUNTDOWN_AHEAD_MIN and not waiting["countdown"]
    known = plan(st, t, countdown={"minutes": 50.0, "start": 60.0})
    assert known["rest_min"] == 50 and known["countdown"] and known["minutes"] == known["elapsed_min"] + 50
    assert plan(st, t, countdown={"minutes": 5.0, "start": 60.0})["rest_min"] == hw.MIN_REST_MIN
    assert plan(st, t, temp=9.0, countdown={"minutes": None, "start": 60.0})["rest_min"] == hw.MILD_REST_MIN
    assert "Countdown" in freqlimit_texts.window_paragraph({"window": known})


def test_minutes_above_the_limit_count_as_heat_only():
    st = {}
    t = window(st, T0)
    for loose in (False, True):
        for _ in range(30):
            t += 60
            hw.minute(st, t, phase="settled", freq=70 if loose else 40, power_kw=6.0 if loose else 4.0, net_kw=3.0,
                      base_kw=5.0 if loose else 4.0, temp=0.0, rh=92.0, hz=40, used=True, loose=loose)
    cur = st["window"]["cur"]
    assert cur["heat"] > 4.5                                                 # the heat is in the house
    t = window(st, t, minutes=1)
    close(st, t)
    r = hw.windows(st)[-1] if hw.windows(st)[-1]["full"] else hw.windows(st)[-2]
    assert r["loose_min"] == pytest.approx(30, abs=1.5) and r["hz"] == pytest.approx(40, abs=1) and r["factor"] == pytest.approx(1.0, abs=0.01)
    assert hw.expect(st, t, 0.0, 92.0, 40)["minutes"] == hw.DEFAULT_MINUTES   # its length teaches nothing
    assert web_hp.windows_view(st)[-1]["loose"] is not None


def test_the_minute_loop_sees_when_the_limit_is_ignored():
    prof = _profile()
    for calm in (True, False):
        st = {}
        out = _run(st, prof, _ctx(window=calm, hz=42), 40, 71.0, _heat(71, -5.0))
        assert all(o.get("loose") for o in out[21:]) and not out[5].get("loose")      # not in the start programme
        assert any(o.get("sample") for o in out) is not calm                 # the usual control learns as before
    assert not any(o.get("loose") for o in _run({}, prof, _ctx(hz=25), 40, 33.0, _heat(33, -5.0)))    # its smallest frequency
    assert not any(o.get("loose") for o in _run({}, prof, _ctx(hz=42, cap_since=1500.0), 30, 71.0, 6.0))    # it follows slowly


def test_the_plan_starts_from_net_heat(monkeypatch):
    from floortwin import cycle, dfprofile
    ft = cycle.FloorTwin.__new__(cycle.FloorTwin)
    ft._delivered, ft.state = 4.1, {"plan_q_applied": {"kw": 3.6, "at": T0}}
    monkeypatch.setattr(cycle.FloorTwin, "_defrost_net", staticmethod(lambda: True))
    monkeypatch.setattr(dfprofile, "net_factor", lambda *a, **k: 0.75)
    monkeypatch.setattr(freqlimit, "hz_for_heat", lambda *a, **k: {"hz": 42})
    assert ft._heat_now(T0 + 600, [2.0], [95]) == 3.6                        # as the execution
    assert ft._heat_now(T0 + 9000, [2.0], [95]) == pytest.approx(3.075)      # after a gap: the measurement, net
    assert ft._heat_now(T0 + 9000, [], []) == 4.1
    config.set_option("hp_freq_limit_window", False)
    assert ft._heat_now(T0 + 600, [2.0], [95]) == 4.1


def test_reasons_for_the_difference_to_the_plan():
    w = {"kw": 3.97, "need_kw": 4.22, "factor": 1.0, "net_kw": 3.79, "loss_kwh": 1.23, "miss_kwh": -0.97, "end_miss_kwh": 0.14,
         "minutes": 73, "elapsed_min": 40, "rest_min": 33, "hold": True, "countdown": True}
    row = {"freqlimit": {"status": "limiting", "mode": "cap", "hz": 42, "window": w, "freq_now_hz": 42},
           "C": {"soft_start": "ramp", "soft_start_from_kw": 4.5, "soft_start_kw": 3.79},
           "storage": {"freq_hz": [68], "heat_kw": [4.5], "outdoor": [2.0]}}
    text = " ".join(freqlimit_texts.hz_chain(row))
    assert "26 Hz darunter" in text and "3,79 statt 4,50 kW" in text and "0,97 kWh zu viel" in text and "0,5 kWh" in text
    assert "4,22 kW" in text and "Countdown" in text
    row["storage"]["freq_hz"] = [30]
    w["miss_kwh"] = 0.4
    assert "12 Hz darüber: es fehlen noch 0,40 kWh" in " ".join(freqlimit_texts.hz_chain(row))


def test_a_restart_during_a_defrost_teaches_no_loss():
    """0.121.0: owner's log of 28.12.2026, 0:43 – 1 minute and 0.06 kWh were learned as the loss."""
    st = {}
    t = window(st, window(st, T0), defrost=False)
    for phase, wait, kw in (("defrost", 60, -6.0), ("after_defrost", 660, 5.0), ("after_defrost", 60, 5.0)):
        t += wait
        hw.minute(st, t, phase=phase, freq=60, power_kw=kw, net_kw=2.5, temp=0.0, rh=92.0, hz=30, used=True)
    t = window(st, t, minutes=20, defrost=False)
    r = hw.windows(st)[-1]
    assert r["ended_by"] == "defrost" and r["full"] and "lost_heat" not in r and "lost_min" not in r
    # a record from before the fix does not count either
    good = {"window": {"log": [dict(hw.windows(st)[0])]}}
    bad = {"window": {"log": good["window"]["log"] + [dict(r, lost_min=1.0, lost_heat=-0.06)]}}
    a, b = (hw.expect(s, t, 0.0, 92.0, 30.0) for s in (good, bad))
    assert a["lost_min"] == pytest.approx(b["lost_min"]) and a["lost_heat"] == pytest.approx(b["lost_heat"])


def test_no_planned_heat_is_no_pause_while_the_compressor_runs():
    """0.121.0: owner's log of 28.12.2026, 8:49 – the stop was taken back after 20 minutes."""
    st = {}
    t = window(st, T0, minutes=60, defrost=False)
    miss = st["window"]["cur"]["miss"]
    for _ in range(20):
        t += 60
        hw.minute(st, t, phase="settled", freq=20, power_kw=2.0, net_kw=None, temp=0.0, rh=92.0)
    assert not hw.windows(st) and st["window"]["cur"]["miss"] == pytest.approx(miss)       # open, nothing booked
    t = window(st, t, minutes=10, defrost=False)
    close(st, t)
    (r,) = hw.windows(st)
    assert r["ended_by"] == "pause" and r["minutes"] == pytest.approx(90, abs=2)


def test_a_defrost_without_planned_heat_closes_the_window():
    st = {}
    t = window(st, T0, minutes=60, defrost=False)
    for i in range(16):
        t += 60
        hw.minute(st, t, phase="defrost" if i < 6 else "after_defrost", freq=60, power_kw=2.0, net_kw=None, temp=0.0)
    hw.minute(st, t + 60, phase="settled", freq=20, power_kw=2.0, net_kw=None, temp=0.0)
    assert hw.windows(st)[-1]["ended_by"] == "defrost" and st["window"]["cur"] is None


def test_the_parts_of_a_window_keep_each_frequency():
    """0.122.0: a new limit starts a new part; the account and the mean stay those of the whole window."""
    st, t = {}, T0
    def run(n, hz, freq):
        nonlocal t
        for i in range(n):
            t += 60
            hw.minute(st, t, phase="settled", freq=20 if i < 3 and hz == 31 else freq, power_kw=2.6, net_kw=2.5, base_kw=2.6,
                      temp=3.0, rh=92.0, hz=hz)
    run(31, 20, 20)
    run(40, 31, 31)                                                  # the first 3 minutes still at 20 Hz
    now = web_hp.windows_view(st)[-1]
    assert now["ended_by"] is None and now["parts"] == [[20, 30], [31, 40]] and not now["mean"]
    run(20, 32, 31)                                                  # another limit, the same frequency: one part
    close(st, t)
    w = hw.windows(st)[-1]
    assert w["parts"] == [[20, 30], [31, 60]] and w["changes"] == 2
    assert w["hz"] == pytest.approx((33 * 20 + 57 * 31) / 90, abs=0.1)
    assert json.loads(json.dumps(st)) == st


def test_parts_of_older_windows_and_too_many_changes():
    st = {}
    t = window(st, T0, minutes=30, defrost=False)
    st["window"]["cur"].pop("parts")                                 # opened by 0.121
    for _ in range(20):
        t += 60
        hw.minute(st, t, phase="settled", freq=45, power_kw=3.0, net_kw=2.5, temp=0.0, rh=92.0, hz=45)
    assert hw.running(st)["parts"] == [[30, 29], [45, 20]]
    for i in range(40):
        t += 60
        hw.minute(st, t, phase="settled", freq=50 + i, power_kw=3.0, net_kw=2.5, temp=0.0, rh=92.0, hz=50 + i)
    r = hw.running(st)
    assert len(r["parts"]) <= hw.PARTS_MAX and sum(m for _, m in r["parts"]) == pytest.approx(89, abs=3)
    old = {"window": {"log": [{k: v for k, v in dict(r, ended_by="pause").items() if k != "parts"}]}}
    v = web_hp.windows_view(old)[0]
    assert v["mean"] and len(v["parts"]) == 1


# ------------------------------------------------------------------ 0.126.0: windows without a defrost, controller C
def _done(minutes, end="defrost", full=True, **kw):
    return {"start": T0 - 3600.0, "end": T0, "ended_by": end, "minutes": minutes, "full": full and end == "defrost", "temp": 0.0, "rh": 92.0,
            "hz": 30.0, "miss_kwh": 0.0, **kw}


def _expect(*rows):
    return hw.expect({"window": {"log": list(rows)}}, T0, 0.0, 92.0, 30.0)


def test_a_window_without_a_defrost_lasted_at_least_that_long():
    assert _expect(_done(60.0), _done(80.0), _done(100.0))["minutes"] == 80.0
    long = _expect(_done(60.0), _done(300.0, "pause"), _done(260.0, "dhw"), _done(280.0, "pause"))["minutes"]
    assert long >= 260.0                                            # before: 60
    assert _expect(_done(60.0), _done(80.0), _done(20.0, "dhw"))["minutes"] in (60.0, 80.0)      # a short one shortens nothing
    assert _expect(_done(20.0, "pause"))["minutes"] == hw.DEFAULT_MINUTES
    assert _expect(_done(90.0, full=False), _done(60.0), _done(70.0))["minutes"] == 70.0         # began with old ice


def test_the_loss_counts_by_the_share_that_ended_with_a_defrost():
    st = {"window": {"log": [_done(200.0, "pause") for _ in range(9)] + [_done(80.0, lost_min=16.0, lost_heat=-0.2)]}}
    usual = {"window": {"log": [_done(80.0, lost_min=16.0, lost_heat=-0.2) for _ in range(10)]}}
    waiting = {"minutes": None, "start": 60.0}
    few, many = plan(st, T0, countdown=waiting), plan(usual, T0, countdown=waiting)
    assert few["defrost_share"] < 0.2 and many["defrost_share"] == 1.0
    assert few["loss_kwh"] < 0.25 * many["loss_kwh"] and few["kw"] < many["kw"]
    sure = plan(st, T0, countdown={"minutes": 40.0, "start": 60.0})                 # the heat pump announces it
    assert sure["defrost_share"] == 1.0 and sure["loss_kwh"] > 3 * few["loss_kwh"]


def test_controller_c_is_not_charged_twice_for_too_much_heat():
    """It sees the warmer screed itself: hours at the smallest output must not hold back a higher demand later."""
    st = {}
    window(st, T0, minutes=100, heat=3.0, net=0.8, defrost=False)
    assert st["window"]["cur"]["miss"] < -3.0
    t = T0 + 6100
    kw = {who: plan({"window": json.loads(json.dumps(st["window"]))}, t, net=3.0, by_plan=who)["kw"] for who in (True, False)}
    assert kw[True] < 2.5 and kw[False] == pytest.approx(3.0, abs=0.01)


def test_the_allowed_deviation_is_an_option():
    """Owner, 2026-12-30: the 0.5 kWh are ``hp_freq_limit_window_budget_kwh``; the default changes nothing."""
    assert config.DEFAULTS["hp_freq_limit_window_budget_kwh"] == 0.5
    old = config.HP_FREQ_LIMIT_WINDOW_BUDGET_KWH
    try:
        for by_plan in (True, False):                          # storage plan and controller C
            hold = {}
            for budget in (0.1, 0.5, 1.0, 9.0, 0.0):           # the last two: only by hand in a file, kept in the range
                config.set_option("hp_freq_limit_window_budget_kwh", budget)
                st = {}
                t = window(st, T0)
                first = plan(st, t, by_plan=by_plan)
                rest = first["rest_min"] / 60.0
                p = {miss: plan(json.loads(json.dumps(st)), t + 600, net=2.5 + miss / rest, held_kw=first["profile_kw"], by_plan=by_plan)
                     for miss in (0.3, 0.8)}
                hold[budget] = [x["hold"] for x in p.values()]
                assert p[0.3]["budget_kwh"] == hw.budget_kwh() == min(1.0, max(0.1, budget))
            assert hold == {0.1: [False, False], 0.5: [True, False], 1.0: [True, True], 9.0: [True, True], 0.0: [False, False]}, by_plan
    finally:
        config.set_option("hp_freq_limit_window_budget_kwh", old)


def test_texts_name_the_deviation_the_cycle_used():
    w = {"kw": 3.0, "need_kw": 3.0, "factor": 1.0, "net_kw": 3.0, "loss_kwh": 0.0, "miss_kwh": -0.27, "end_miss_kwh": 0.1, "minutes": 70,
         "elapsed_min": 20, "rest_min": 50, "hold": True, "countdown": False}
    row = {"freqlimit": {"status": "limiting", "mode": "cap", "hz": 33, "window": w, "freq_now_hz": 33}, "C": {},
           "storage": {"freq_hz": [39], "heat_kw": [3.1], "outdoor": [4.1]}}
    for budget, shown in ((None, "0,5 kWh"), (0.8, "0,8 kWh"), (0.25, "0,25 kWh")):
        w["budget_kwh"] = budget
        chain = freqlimit_texts.hz_chain(row)
        assert sum(shown in x for x in chain) == 2, chain       # the step "Halten" and the measurement
        assert shown in " ".join(freqlimit_texts.freqlimit_block(row["freqlimit"]))


# --- 0.143.0: all missing heat goes on (``hp_freq_limit_window_carry_all``, under trial) ---------------------------------------
@pytest.fixture
def carry_all():
    config.set_option("hp_freq_limit_window_carry_all", True)
    yield
    config.set_option("hp_freq_limit_window_carry_all", False)


def test_carry_all_is_off_by_default_and_needs_the_calm_control(carry_all):
    assert config.DEFAULTS["hp_freq_limit_window_carry_all"] is False
    assert hw.carry_all()
    config.set_option("hp_freq_limit_window", False)
    assert not hw.carry_all()
    assert hw._carry({"miss": 5.0, "carry": 0.0}) == hw.CARRY_MAX_KWH


def test_all_missing_heat_goes_on_too_much_heat_as_before(carry_all):
    assert hw._carry({"miss": 3.7, "carry": 0.0}) == pytest.approx(3.7)
    assert hw._carry({"miss": 3.7, "carry": 3.0}) == pytest.approx(3.7)           # still missing: not dropped
    assert hw._carry({"miss": 50.0, "carry": 0.0}) == hw.CARRY_ALL_MAX_KWH
    assert hw._carry({"miss": -0.8, "carry": -0.8}) == 0.0
    assert hw._carry({"miss": -5.0, "carry": 0.0}) == -hw.CARRY_MAX_KWH


@pytest.mark.parametrize("by_plan", [True, False])
def test_three_short_windows_are_made_up_for_in_both_modes(by_plan, carry_all):
    """The night of 2 January: windows cut short by early defrosts left heat missing that was dropped."""
    def rest(on):
        config.set_option("hp_freq_limit_window_carry_all", on)
        st, t = {}, T0
        for _ in range(3):
            t = window(st, t, minutes=35, heat=2.5)
        t = window(st, t, minutes=10, heat=2.5, defrost=False)
        missing, p = st["window"]["cur"]["miss"], plan(st, t, by_plan=by_plan)
        for _ in range(4):                                                        # quiet again: as much heat as asked for
            for _ in range(60):
                t += 60
                hw.minute(st, t, phase="settled", freq=30, power_kw=p["kw"], net_kw=2.5, temp=0.0, rh=92.0, hz=30)
            p = plan(st, t, by_plan=by_plan, held_kw=p["profile_kw"])
        return missing, st["window"]["cur"]["miss"], p
    before, _, _ = rest(False)
    missing, left, p = rest(True)
    assert missing > before + 0.8
    assert left < 0.6                                                             # delivered
    assert p["kw"] <= 2.5 + hw.RAISE_MAX_KW


@pytest.mark.parametrize("by_plan", [True, False])
def test_the_raise_stays_limited(by_plan, carry_all):
    st = {}
    t = window(st, T0, defrost=False)
    st["window"]["cur"]["miss"] = 9.0
    assert plan(st, t, by_plan=by_plan)["kw"] == pytest.approx(2.5 + hw.RAISE_MAX_KW)
    assert plan(st, t, by_plan=by_plan, max_kw=3.0)["kw"] == pytest.approx(3.0)


@pytest.mark.parametrize("on, hours, expected", [(True, 1.0, 2.0), (True, 4.0, 0.0), (False, 1.0, 0.0)])
def test_missing_heat_waits_through_hot_water(on, hours, expected, carry_all):
    config.set_option("hp_freq_limit_window_carry_all", on)
    st = {}
    t = window(st, T0, defrost=False)
    st["window"]["cur"]["miss"] = 2.0
    hw.minute(st, t + 60, phase="off", freq=40, power_kw=0.0, net_kw=0.0, dhw=True)
    t += 60 + 3600 * hours
    assert plan(st, t)["miss_kwh"] == pytest.approx(expected)
    hw.minute(st, t, phase="settled", freq=30, power_kw=2.5, net_kw=2.5, temp=0.0, hz=30)
    assert st["window"]["cur"]["carry"] == pytest.approx(expected)
    assert not st["window"].get("rest")


def test_a_wanted_pause_ends_the_account(carry_all):
    st = {}
    t = window(st, T0, defrost=False)
    st["window"]["cur"]["miss"] = 2.0
    hw.minute(st, t + 60, phase="off", freq=0, power_kw=0.0, net_kw=0.0)
    assert not st["window"].get("rest") and plan(st, t + 600)["miss_kwh"] == 0.0


def test_card_compares_what_went_on(carry_all, monkeypatch):
    from floortwin import development, state
    st = {}
    t = T0
    for on in (False, True):
        config.set_option("hp_freq_limit_window_carry_all", on)
        t = window(st, t, minutes=30, heat=1.0)
        t = window(st, t, minutes=30, heat=1.0)
    close(st, t)
    monkeypatch.setattr(state, "load", lambda *a, **k: {"freqlimit": st})
    r = development.carry_results()
    assert [len(x) for x in r["rows"]] == [3, 3, 3]
    assert r["rows"][0][1:] != ["0", "0"] and "1,00 kWh" in r["rows"][2][1]
    monkeypatch.setattr(state, "load", lambda *a, **k: {})
    assert development.carry_results()["rows"] == []


# --- 0.144.0: the length learns along (``hp_freq_limit_window_adapt``, under trial) ---------------------------------------------
@pytest.fixture
def adapt():
    config.set_option("hp_freq_limit_window_adapt", True)
    yield
    config.set_option("hp_freq_limit_window_adapt", False)


def _past(minutes, end="defrost", learned=80.0, ago_h=1.0, **kw):
    return dict(_done(minutes, end, **kw), learned_min=learned, end=T0 - 3600.0 * ago_h)


def _factor(*rows, began="defrost"):
    return hw.length_factor({"window": {"log": list(rows)}}, T0, 0.0, began)


def test_short_windows_in_a_row_shorten_the_next_one():
    assert _factor() == {"trend": 1.0, "start": 1.0}
    one, three = _factor(_past(40.0)), _factor(*[_past(40.0, ago_h=h) for h in (5.0, 3.0, 1.0)])
    assert 0.5 < three["trend"] < one["trend"] < 1.0
    assert _factor(*[_past(40.0, ago_h=20.0)] * 3)["trend"] == 1.0                     # another day
    assert _factor(*[_past(5.0)] * 20)["trend"] == pytest.approx(math.exp(-hw.TREND_MAX))
    assert _factor(*[_past(160.0)] * 3)["trend"] > 1.0


def test_hot_water_and_pause_count_apart_and_do_not_shorten():
    assert _factor(_past(20.0, "dhw"), _past(20.0, "pause"))["trend"] == 1.0           # cut short by something else
    rows = [_past(30.0, full=False, began="dhw"), _past(64.0, full=False, began="pause")] * 3
    dhw, pause = _factor(*rows, began="dhw"), _factor(*rows, began="pause")
    assert dhw["start"] < pause["start"] < 1.0 and dhw["trend"] == 1.0
    assert _factor(*rows)["start"] == 1.0


def test_older_records_tell_how_they_began():
    rows = [_past(80.0, "dhw"), _past(30.0, full=False), _past(60.0, "pause"), _past(70.0, full=False)]
    assert [b for _, b in hw._began({"window": {"log": rows}})] == ["pause", "dhw", "defrost", "pause"]  # the third follows a defrost


def test_a_window_after_hot_water_is_recorded_as_such():
    st = {}
    t = window(st, T0, defrost=False)
    hw.minute(st, t + 60, phase="off", freq=40, power_kw=0.0, net_kw=0.0, dhw=True)
    plan(st, t + 3600)
    close(st, window(st, t + 3600, minutes=30))
    r = hw.windows(st)[-1]
    assert r["began"] == "dhw" and r["learned_min"] and not r.get("adapt")


@pytest.mark.parametrize("by_plan", [True, False])
def test_adaptive_plan_gives_the_loss_before_an_early_defrost(by_plan, adapt):
    st = {"window": {"log": [_past(35.0, ago_h=h) for h in (5.0, 3.0, 1.5)]}}
    now = plan(st, T0, by_plan=by_plan)
    config.set_option("hp_freq_limit_window_adapt", False)
    before = plan({"window": {"log": [_past(35.0, ago_h=h) for h in (5.0, 3.0, 1.5)]}}, T0, by_plan=by_plan)
    assert now["minutes"] < before["minutes"] and now["kw"] > before["kw"]


@pytest.mark.parametrize("by_plan", [True, False])
def test_adaptive_plan_aims_at_the_end_of_the_countdown(by_plan, adapt):
    def rest(minutes):
        st = {}
        t = window(st, T0, defrost=False)
        st["window"]["cur"]["miss"] = 0.3
        return plan(st, t, by_plan=by_plan, countdown={"minutes": minutes, "start": 60.0})
    assert rest(18.0)["rest_min"] == 18 and rest(5.0)["rest_min"] == hw.SURE_REST_MIN
    assert rest(5.0)["kw"] <= 2.5 + hw.RAISE_ADAPT_KW + 1e-6
    config.set_option("hp_freq_limit_window_adapt", False)
    assert rest(18.0)["rest_min"] == hw.MIN_REST_MIN and rest(5.0)["kw"] <= 2.5 + hw.RAISE_MAX_KW + 1e-6


def test_adaptive_card(adapt, monkeypatch):
    from floortwin import development, state
    rows = [_past(40.0, miss_kwh=0.9), _past(70.0, miss_kwh=0.1, adapt=True), _past(30.0, full=False, began="dhw", miss_kwh=0.5)]
    monkeypatch.setattr(state, "load", lambda *a, **k: {"freqlimit": {"window": {"log": rows}}})
    r = development.adapt_results()
    assert r["rows"][0][1:] == ["2", "1"] and r["rows"][1][2] == "0,10 kWh" and r["rows"][2][2] == "100 %"
    monkeypatch.setattr(state, "load", lambda *a, **k: {})
    assert development.adapt_results()["rows"] == []
