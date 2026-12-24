"""0.44.0: compressor frequency limit, smallest stage, DHW preheat without direct starts."""

import math

import numpy as np
import pandas as pd
import pytest

from floortwin import config, dhw, fireplace, freqlimit, hpdrive, hpprofile, storage

from .test_dhw_gm import _fake_plan, _gm_ha, _t


def _heat(f, t):
    return 0.5 + 0.075 * f + 0.05 * t


def _profile(temps=(-6.0, -3.0, 0.0, 3.0, 6.0), freqs=range(20, 81, 5), minutes=40):
    st = hpprofile.empty()
    rows = [(float(f), _heat(f, t), t) for t in temps for f in freqs for _ in range(minutes)]
    hpprofile.add_samples(st, pd.DataFrame(rows, columns=["freq", "heat_kw", "temp"]))
    return st


@pytest.fixture(autouse=True)
def fl_options():
    config.set_option("hp_freq_limit_enabled", True)
    config.set_option("hp_freq_limit_switch_entity", "")
    config.set_option("hp_freq_limit_min_hz", 25)
    config.set_option("hp_freq_limit_max_hz", 120)
    config.set_option("hp_freq_limit_gm_target", -325)
    config.set_option("hp_freq_limit_low_zone_above_c", 1.0)
    config.set_option("hp_freq_limit_low_min_hz", 20)
    config.set_option("hp_freq_limit_low_gm_tolerance", 20)
    yield
    config.set_option("hp_freq_limit_enabled", False)


def test_hz_for_heat_inverts_the_profile_and_clamps():
    prof = _profile()
    for q, t in ((3.0, -3.0), (4.5, 0.0), (5.5, 3.0)):
        r = freqlimit.hz_for_heat(q, t, {}, prof)
        f = (q - 0.5 - 0.05 * t) / 0.075
        assert r["source"] == "bins" and abs(r["hz"] - f) <= 1.0 and r["predicted_kw"] >= q - 1e-6
    assert freqlimit.hz_for_heat(0.5, 0.0, {}, prof)["hz"] == 25          # never below the lowest cap
    assert freqlimit.hz_for_heat(50.0, 0.0, {}, prof)["hz"] == 120        # never above the max
    curve_f, curve_q, _ = freqlimit.curve(0.0, prof)
    assert all(b >= a for a, b in zip(curve_q, curve_q[1:]))             # monotone


def test_fit_fallback_far_from_the_bins_and_extrapolation_below_them():
    prof = _profile(temps=(0.0, 6.0))
    r = freqlimit.hz_for_heat(_heat(50, -15.0), -15.0, {}, prof)         # no bin within 3 K
    assert r["source"] == "fit" and abs(r["hz"] - 50) <= 1
    prof2 = _profile(freqs=range(30, 81, 5))                              # frost: no bin below 30 Hz
    assert freqlimit.heat_at(25.0, 0.0, {}, prof2) == pytest.approx(_heat(25, 0.0), abs=0.05)


def test_hysteresis_holds_small_changes():
    prof = _profile()
    st = {}
    kw = dict(on=True, sending=True, temp=0.0, dhw_on=False, f_low=20.0, prof=prof)
    a = freqlimit.decide(st, 0.0, demand_kw=_heat(50, 0.0), **kw)
    assert a["status"] == "limiting" and a["mode"] == "cap" and abs(a["hz"] - 50) <= 1
    b = freqlimit.decide(st, 600.0, demand_kw=_heat(51, 0.0), **kw)       # +1 Hz: held
    assert b["hz"] == a["hz"]
    c = freqlimit.decide(st, 1200.0, demand_kw=_heat(54, 0.0), **kw)      # ≥ 2 Hz: published
    assert c["hz"] != a["hz"] and abs(c["hz"] - 54) <= 1
    d = freqlimit.decide(st, 1200.0 + 1900.0, demand_kw=_heat(55, 0.0), **kw)   # held > 30 min: taken
    assert abs(d["hz"] - 55) <= 1


def test_release_cases_publish_the_max():
    prof = _profile()
    kw = dict(temp=0.0, f_low=20.0, prof=prof)
    assert freqlimit.decide({}, 0.0, on=False, sending=True, demand_kw=4.0, dhw_on=False, **kw)["hz"] == 120
    r = freqlimit.decide({}, 0.0, on=True, sending=True, demand_kw=4.0, dhw_on=True, **kw)
    assert r["hz"] == 120 and r["reason"] == "dhw" and r["mode"] is None
    assert freqlimit.decide({}, 0.0, on=True, sending=True, demand_kw=0.0, dhw_on=False, **kw)["reason"] == "no_demand"
    s = freqlimit.decide({}, 0.0, on=True, sending=False, demand_kw=4.0, dhw_on=False, **kw)
    assert s["status"] == "shadow" and s["hz"] == 120 and s["mode"] is None and abs(s["would_hz"] - 47) <= 1


def test_switch_entity_turns_it_off_live():
    class HA:
        def __init__(self, on):
            self.on = on

        def get_state(self, ent, states, is_binary=False):
            return self.on
    config.set_option("hp_freq_limit_switch_entity", "input_boolean.wp_hz")
    assert freqlimit.enabled(HA(True), {}) and not freqlimit.enabled(HA(False), {})
    config.set_option("hp_freq_limit_enabled", False)
    assert not freqlimit.enabled(HA(True), {})


def test_smallest_stage_when_it_is_enough():
    prof = _profile()
    st = {}
    r = freqlimit.decide(st, 0.0, on=True, sending=True, demand_kw=_heat(24.5, -3.0), temp=-3.0, dhw_on=False,
                         f_low=20.0, prof=prof)
    assert r["mode"] == "smallest" and r["hz"] == 25 and r["floor_hz"] == 25 and not r["low_zone"]
    est = {"gm_now": -150.0, "gm_start": -200.0}
    assert freqlimit.gm_target(est, "smallest") == -220.0
    assert freqlimit.gm_target(est, "cap") == -325.0                      # NIBE stage 3 below −312
    config.set_option("hp_freq_limit_gm_target", -500)                    # never closer than 20 GM to the aux start
    assert freqlimit.gm_target(est, "cap") == -330.0
    # frost: the NIBE's own smallest stage is 31 Hz, the 25-Hz cap goes below it
    assert freqlimit.floor_hz() == 25.0                                     # no temperature: lowest cap
    assert freqlimit.floor_hz(3.0) == 20.0 and freqlimit.floor_hz(-3.0) == 25.0
    lim = {"min_kw": [_heat(20, 6.0), _heat(31, -6.0)], "max_kw": [7.0, 6.0], "f_min_hz": [20.0, 31.0]}
    out = freqlimit.adjust_limits(lim, [6.0, -6.0], {}, prof)
    assert out["freqlimit"] and out["f_min_hz"] == [20, 25]
    assert out["min_kw"][0] == pytest.approx(_heat(20, 6.0), abs=0.05)
    assert out["min_kw"][1] < lim["min_kw"][1]


def _learn(st, prof, t0, n, freq, kw, temp=0.0, blocked=False):
    out = None
    for k in range(n):
        r = freqlimit.learn(st, t0 + 600.0 * k, freq, kw, temp, blocked, prof)
        out = r or out
    return out


def test_learning_waits_for_settling_and_ignores_sensor_steps():
    prof = _profile()
    st = {}
    # noise of one 0.1-K step (±0.09 kW) around the profile: no change of the offset
    for k in range(30):
        q = _heat(50, 0.0) + (0.09 if k % 2 else -0.09)
        freqlimit.learn(st, 600.0 * k, 50.0, q, 0.0, False, prof)
    assert freqlimit.offset_kw(st, 0.0) == 0.0 and st["last_learn"]["changed"] is False
    # a lasting shortfall of 0.5 kW: the offset follows, the cap for the same heat rises
    st2 = {}
    first = _learn(st2, prof, 0.0, 3, 50.0, _heat(50, 0.0) - 0.5)
    assert first is None                                                 # start + settling not over
    _learn(st2, prof, 0.0, 40, 50.0, _heat(50, 0.0) - 0.5)
    assert freqlimit.offset_kw(st2, 0.0) < -0.2
    assert freqlimit.hz_for_heat(_heat(50, 0.0), 0.0, st2, prof)["hz"] > freqlimit.hz_for_heat(
        _heat(50, 0.0), 0.0, {}, prof)["hz"]
    # a frequency change restarts the settling; blocked (DHW / defrost) learns nothing
    st3 = {}
    _learn(st3, prof, 0.0, 30, 50.0, _heat(50, 0.0) - 0.5, blocked=True)
    assert freqlimit.offset_kw(st3, 0.0) == 0.0
    for k in range(30):
        freqlimit.learn(st3, 600.0 * k, 50.0 if k % 2 else 60.0, 1.0, 0.0, False, prof)
    assert freqlimit.offset_kw(st3, 0.0) == 0.0


def test_learn_status_tells_why_and_when_the_next_comparison_comes():
    prof = _profile()
    st = {}
    freqlimit.learn(st, 0.0, 50.0, _heat(50, 0.0), 0.0, False, prof)
    ls = freqlimit.learn_status(st, 480.0)
    assert ls["blocked"] == "start" and ls["start_left_min"] == 12 and ls["last"] is None
    freqlimit.learn(st, 600.0, 50.0, 1.0, 0.0, True, prof, why="dhw")
    assert freqlimit.learn_status(st, 600.0)["blocked"] == "dhw"
    st = {}
    _learn(st, prof, 0.0, 4, 50.0, _heat(50, 0.0))                        # 0–30 min: start, then reference
    ls = freqlimit.learn_status(st, 1800.0)
    assert ls["ref_hz"] == 50.0 and ls["steady_min"] == 10 and ls["next_in_min"] == 10
    _learn(st, prof, 2400.0, 4, 50.0, _heat(50, 0.0) - 0.05)              # settled + averaged: one block
    ls = freqlimit.learn_status(st, 4200.0)
    assert ls["last"]["changed"] is False and ls["last"]["measured_kw"] > 0
    freqlimit.learn(st, 4800.0, 60.0, 3.0, 0.0, False, prof)
    ls = freqlimit.learn_status(st, 4800.0)
    assert ls["blocked"] == "freq_change" and ls["ref_hz"] == 60.0 and ls["steady_min"] == 0
    freqlimit.learn(st, 5400.0, None, None, 0.0, False, prof)
    assert freqlimit.learn_status(st, 5400.0)["blocked"] == "off"


def test_icing_factor_is_learned_and_lifts_the_cap_step_by_step():
    """0.46.0: heat ∝ 1 − a · (gap − mean gap); the owner's data give a ≈ 3.2 %/K at every frequency."""
    prof = _profile()
    st = {"run_since": -7200.0}
    t = 0.0
    for k in range(120):                                                  # settled at 60 Hz, gap 3…11 K
        gap = 7.0 + 4.0 * math.sin(k / 5.0)
        q = _heat(60, -3.0) * (1.0 - 0.05 * (gap - 7.0))
        freqlimit.learn(st, t, 60.0, q, -3.0, False, prof, evap=-3.0 - gap)
        t += 600.0
    assert freqlimit.gap_ref(st, -3.0) == pytest.approx(7.0, abs=0.8)
    assert 0.036 < freqlimit.ice_slope(st) < 0.05                         # learned 5 %, pulled to the 3.2 % prior
    assert freqlimit.offset_kw(st, -3.0) == pytest.approx(0.0, abs=0.2)     # icing is not taken as offset
    assert freqlimit.ice_factor(st, -3.0, None) == 1.0
    # live: more ice than on average → the cap rises, the icing part at most 2 Hz per cycle
    st2 = {"ice": {"gap": {"-4": 7.0}, "gap_all": 7.0, "a": 0.032}}
    want = _heat(60, -3.0)
    clean = freqlimit.decide(st2, 0.0, on=True, sending=True, demand_kw=want, temp=-3.0, dhw_on=False,
                             f_low=25.0, prof=prof)
    hz = [clean["hz"]]
    for k in range(1, 12):
        r = freqlimit.decide(st2, 600.0 * k, on=True, sending=True, demand_kw=want, temp=-3.0, dhw_on=False,
                             f_low=25.0, prof=prof, evap=-3.0 - 13.0)        # 6 K above the mean: −19 %
        hz.append(r["hz"])
    assert r["ice_factor"] == pytest.approx(1 - 0.032 * 6, abs=1e-3) and r["gap_k"] == 13.0
    assert hz[1] - hz[0] <= 2 and hz[-1] > hz[0] + 6
    assert r["predicted_kw"] == pytest.approx(want, abs=0.15)
    after = freqlimit.decide(st2, 8000.0, on=True, sending=True, demand_kw=want, temp=-3.0, dhw_on=False,
                             f_low=25.0, prof=prof, evap=-3.0 - 3.0)          # clean after a defrost: lower at once
    assert after["hz"] < clean["hz"] and after["ice_extra_hz"] < 0
    # 0.73.0: the steps of the chain are logged (Regelkreis on Modell & Fit)
    first = freqlimit.decide({"ice": {"gap": {"-4": 7.0}, "gap_all": 7.0, "a": 0.032}}, 0.0, on=True, sending=True,
                             demand_kw=want, temp=-3.0, dhw_on=False, f_low=25.0, prof=prof, evap=-16.0)
    assert first["base_hz"] == clean["hz"] and first["ice_full_hz"] > first["ice_extra_hz"] == 2
    assert first["want_hz"] == first["hz"] == first["base_hz"] + 2 and first["kept"] is False
    assert first["base_kw"] == pytest.approx(want, abs=0.15)


def test_smallest_frequency_is_learned_per_degree():
    """0.46.0: owner – a 25-Hz cap at −2 °C runs at 30 Hz; export 07.12. 06:00: cap 26–31 Hz, 32 Hz at −6 °C."""
    prof = _profile()
    st = {"run_since": -7200.0}
    for k in range(6):
        freqlimit.learn(st, 600.0 * k, 32.3, _heat(32, -6.0), -6.0, False, prof, cap=26.0)
    assert freqlimit.floor_learned(st, -6.0) == 32 and isinstance(st["floor"]["-6"], int)   # whole Hz
    assert freqlimit.floor_hz(-6.0, st) == 32
    assert freqlimit.floor_learned(st, -4.5) == 32                         # nearest within 3 K
    assert freqlimit.floor_learned(st, 0.0) is None and freqlimit.floor_hz(3.0, st) == 20.0   # 20–25 Hz range
    lim = {"min_kw": [_heat(31, -6.0)], "max_kw": [6.0], "f_min_hz": [31.0]}
    out = freqlimit.adjust_limits(lim, [-6.0], st, prof)
    assert out["f_min_hz"][0] == 32
    assert out["min_kw"][0] == pytest.approx(_heat(32, -6.0), abs=0.1)        # the real smallest heat
    r = freqlimit.decide(st, 4000.0, on=True, sending=True, demand_kw=_heat(30, -6.0), temp=-6.0,
                         dhw_on=False, f_low=31.0, prof=prof)
    assert r["mode"] == "smallest" and r["floor_learned"] is True
    # it runs at a cap below the learned value → the learned value comes down
    st["prev_f"], st["learn"] = None, {}
    for k in range(10):
        freqlimit.learn(st, 7200.0 + 600.0 * k, 27.0, _heat(27, -6.0), -6.0, False, prof, cap=27.0)
    assert freqlimit.floor_learned(st, -6.0) == 27                         # 1 Hz per observation down to the cap
    # at the cap or without a cap: nothing learned
    st3 = {"run_since": -7200.0}
    for k in range(6):
        freqlimit.learn(st3, 600.0 * k, 40.0, _heat(40, -6.0), -6.0, False, prof, cap=40.0)
        freqlimit.learn(st3, 600.0 * k + 1, 40.0, _heat(40, -6.0), -6.0, False, prof)
    assert not st3.get("floor")


def test_learning_fits_between_two_defrosts():
    """0.46.0: the open defrost balance no longer blocks; only the defrost and 20 min after it."""
    prof = _profile()
    st = {}
    freqlimit.learn(st, 0.0, 60.0, -4.0, -4.0, True, prof, why="defrost")
    got = None
    for k in range(1, 7):                                                 # 10…60 min after the defrost
        r = freqlimit.learn(st, 600.0 * k, 60.0, _heat(60, -4.0) - 0.4, -4.0, False, prof)
        if k == 1:
            assert freqlimit.learn_status(st, 600.0)["blocked"] == "start"
        got = r or got
    assert got and got["changed"] is True
    st2 = {"run_since": -7200.0}
    freqlimit.learn(st2, 0.0, 60.0, -4.0, -4.0, True, prof, why="defrost")
    freqlimit.learn(st2, 600.0, 80.0, 7.0, -4.0, False, prof)
    assert freqlimit.learn_status(st2, 600.0)["blocked"] == "after_defrost"


def test_ice_and_floor_texts():
    from floortwin.freqlimit_texts import ice_text
    fl = {"gap_k": 12.5, "gap_ref_k": 6.5, "ice_factor": 0.81, "ice_extra_hz": 6}
    txt = ice_text(fl)
    assert "12,5 K unter außen (Mittel 6,5 K)" in txt and "mehr Eis" in txt and "19 %" in txt and "+6 Hz" in txt
    assert ice_text({"gap_k": None}) == ""


def test_drive_in_limit_mode_steers_the_gm_without_wind_up():
    st = {"corr": 3.0}
    est = {"gm_now": -200.0, "gm_start": -200.0, "status": "running"}
    out, info = hpdrive.drive(30.0, 6.0, False, supply=28.0, est=est, delivered_kw=2.5, st=st, now=1000.0,
                              freq_mode="cap", gm_target=-300.0)
    assert info["freq_mode"] == "cap" and info["correction_k"] == 0.0 and st["corr"] == 0.0
    assert out == pytest.approx(28.0 + 5.0)                               # 100 GM in about 20 min
    out, _ = hpdrive.drive(30.0, 6.0, False, supply=28.0, est=dict(est, gm_now=-305.0), delivered_kw=2.5,
                           st=st, now=1600.0, freq_mode="cap", gm_target=-300.0)
    assert out == pytest.approx(28.0)                                     # at the target: hold
    out, _ = hpdrive.drive(30.0, 6.0, False, supply=28.0, est=dict(est, gm_now=-340.0), delivered_kw=2.5,
                           st=st, now=2200.0, freq_mode="cap", gm_target=-300.0)
    assert out < 28.0 and st["corr"] == 0.0                               # too deep: GM rise slowly
    # without the limit the same shortfall winds the correction up as before
    st2 = {"t": 1000.0}
    hpdrive.drive(30.0, 6.0, False, supply=28.0, est=est, delivered_kw=2.5, st=st2, now=1600.0)
    assert st2["corr"] > 0.0


def test_hot_water_releases_the_cap_in_the_cycle(monkeypatch):
    gm = [100.0]
    t0 = _t(10)
    ha, ft = _gm_ha(t0, gm)
    config.set_option("mode", "active")
    monkeypatch.setattr(storage, "plan", lambda *a, **k: _fake_plan([2.0]))
    row = ft.run_cycle(t0)
    assert row["freqlimit"]["reason"] == "dhw"
    assert row["freqlimit"]["learn"]["blocked"] == "dhw"                  # 0.45.1: learning state shown
    assert ha.written["sensor.floortwin_compressor_max_hz"][0] == 120


def test_dhw_preheat_ignores_direct_starts_and_uses_the_owner_prior():
    config.set_option("hp_compressor_frequency_entity", "sensor.cpr_hz")
    direct = [{"ta": -2.0, "cold": True, "preheat_h": 2 / 60, "hours": 1.0} for _ in range(40)]
    st = {"charges": list(direct)}
    assert dhw.preheat_at(st, -3.0) == pytest.approx(0.75)                # 45 min at −3 °C
    assert dhw.preheat_at(st, 25.0) == pytest.approx(0.25)                # 15 min in summer
    info = dhw.learned(st, -3.0)
    assert info["preheat_min"] == 45 and info["preheat_learned_from"] == 0 and info["preheat_direct"] == 40
    valid = [{"ta": -1.0, "cold": True, "preheat_h": 0.6, "hours": 1.5} for _ in range(5)]
    summer = [{"ta": 24.0, "cold": True, "preheat_h": 0.25, "hours": 1.0} for _ in range(10)]
    st = {"charges": direct + summer + valid}
    assert dhw.preheat_at(st, -2.0) == pytest.approx(0.6)                 # valid winter charges near −2 °C
    assert dhw.learned(st, -2.0)["preheat_learned_from"] == 5
    assert dhw.preheat_at(st, 10.0) == pytest.approx(dhw.preheat_prior(10.0))   # none near 10 °C: prior
    config.set_option("hp_compressor_frequency_entity", "")


def test_fireplace_grid_reaches_down_to_28():
    assert min(fireplace.T0_GRID) == 28.0 and max(fireplace.T0_GRID) == 56.0
    assert hpprofile.STEADY_WINDOW_MIN >= 10


# -- 0.45.0: control entity ----------------------------------------------------------------------
class _Pub:
    def __init__(self, active):
        self.active = active


def _ctl_ft(state="120", attrs=None):
    from floortwin import cycle
    from .fake_ha import BASE, FakeHA
    config.set_option("hp_freq_limit_control_entity", "number.nibe_max_cpr_hz")
    ha = FakeHA(dict(BASE, **{"number.nibe_max_cpr_hz": state}))
    ha.attrs["number.nibe_max_cpr_hz"] = attrs if attrs is not None else {"min": 25, "max": 120, "step": 1}
    return ha, cycle.FloorTwin(ha)


def test_control_entity_is_set_only_on_change_and_only_when_sending():
    ha, ft = _ctl_ft()
    info = {"hz": 47, "status": "limiting"}
    out = ft._freqlimit_control(_Pub(True), ha.get_all_states(), info, 0.0, True)
    assert out["control_written"] == 47 and ha.numbers == [("number.nibe_max_cpr_hz", 47)]
    out = ft._freqlimit_control(_Pub(True), ha.get_all_states(), info, 600.0, True)
    assert out["control_skipped"] == "unchanged" and len(ha.numbers) == 1
    out = ft._freqlimit_control(_Pub(False), ha.get_all_states(), {"hz": 120, "would_hz": 52}, 1200.0, True)
    assert out["control_skipped"].startswith("shadow") and len(ha.numbers) == 1      # shadow / legacy lock
    config.set_option("hp_freq_limit_control_entity", "")


def test_control_entity_release_once_when_switched_off_and_clamped():
    ha, ft = _ctl_ft(attrs={"min": 30, "max": 100, "step": 5})
    out = ft._freqlimit_control(_Pub(True), ha.get_all_states(), {"hz": 27}, 0.0, True)
    assert out["control_written"] == 30                                           # min of the entity
    ft._freqlimit_control(_Pub(True), ha.get_all_states(), {"hz": 62}, 600.0, True)
    assert ha.numbers[-1][1] == 60                                                 # step 5
    out = ft._freqlimit_control(_Pub(True), ha.get_all_states(), {"hz": 120, "status": "switched_off"}, 1200.0, False)
    assert out["control_written"] == 100                                           # max of the entity, once
    ha.values["number.nibe_max_cpr_hz"] = "70"                                     # owner sets it by hand
    out = ft._freqlimit_control(_Pub(True), ha.get_all_states(), {"hz": 120, "status": "switched_off"}, 1800.0, False)
    assert out["control_skipped"] == "switched_off" and len(ha.numbers) == 3
    config.set_option("hp_freq_limit_control_entity", "")


def test_hot_water_writes_the_max_to_the_control_entity(monkeypatch):
    gm = [100.0]
    t0 = _t(10)
    ha, ft = _gm_ha(t0, gm)
    config.set_option("mode", "active")
    config.set_option("hp_freq_limit_control_entity", "number.nibe_max_cpr_hz")
    ha.values["number.nibe_max_cpr_hz"] = "47"
    monkeypatch.setattr(storage, "plan", lambda *a, **k: _fake_plan([2.0]))
    row = ft.run_cycle(t0)
    assert row["freqlimit"]["control_written"] == 120 and ha.numbers == [("number.nibe_max_cpr_hz", 120)]
    config.set_option("hp_freq_limit_control_entity", "")


def test_ha_set_number_posts_without_return_response(monkeypatch):
    from floortwin import ha as ha_mod
    calls = []

    class Resp:
        def raise_for_status(self):
            return None

    def post(url, **kw):
        calls.append((url, kw))
        return Resp()
    monkeypatch.setattr(ha_mod.requests, "post", post)
    client = ha_mod.HAClient("http://ha", "token")
    assert client.set_number("number.nibe_max_cpr_hz", 47)
    url, kw = calls[0]
    assert url == "http://ha/api/services/number/set_value" and "params" not in kw
    assert kw["json"] == {"entity_id": "number.nibe_max_cpr_hz", "value": 47}


def test_low_range_20_to_25_hz_above_the_outdoor_threshold():
    """0.48.0, owner 2026-12-08: from the threshold up the NIBE itself runs 20–25 Hz (GM-led); FloorTwin
    cannot set a frequency there, only the GM (gm_start − tolerance). More heat → back to the cap."""
    prof = _profile()
    st = {}
    kw = dict(on=True, sending=True, dhw_on=False, f_low=None, prof=prof)
    r = freqlimit.decide(st, 0.0, demand_kw=_heat(22, 3.0), temp=3.0, **kw)
    assert r["mode"] == "low" and r["hz"] == 25 and r["low_zone"] and r["floor_hz"] == 20
    assert r["predicted_kw"] == pytest.approx(_heat(20, 3.0), abs=0.05)
    assert r["low_cap_kw"] == pytest.approx(_heat(25, 3.0), abs=0.05)
    est = {"gm_now": -150.0, "gm_start": -200.0}
    assert freqlimit.gm_target(est, "low") == -220.0
    config.set_option("hp_freq_limit_low_gm_tolerance", 60)
    assert freqlimit.gm_target(est, "low") == -260.0
    config.set_option("hp_freq_limit_low_gm_tolerance", 140)                 # never closer than 20 GM to the aux start
    assert freqlimit.gm_target(est, "low") == -330.0
    # more heat than at 25 Hz → cap mode with deep GM
    r = freqlimit.decide(st, 600.0, demand_kw=_heat(35, 3.0), temp=3.0, **kw)
    assert r["mode"] == "cap" and abs(r["hz"] - 35) <= 1
    # back into the range only clearly below the 25-Hz heat (0.2 kW), staying in it up to it
    assert freqlimit.decide(st, 1200.0, demand_kw=_heat(25, 3.0) - 0.1, temp=3.0, **kw)["mode"] == "cap"
    assert freqlimit.decide(st, 1800.0, demand_kw=_heat(25, 3.0) - 0.3, temp=3.0, **kw)["mode"] == "low"
    assert freqlimit.decide(st, 2400.0, demand_kw=_heat(25, 3.0) - 0.1, temp=3.0, **kw)["mode"] == "low"
    # the outdoor threshold with 0.5 K hysteresis; below it the lowest cap is the bound again
    assert freqlimit.decide(st, 3000.0, demand_kw=_heat(22, 0.7), temp=0.7, **kw)["mode"] == "low"
    r = freqlimit.decide(st, 3600.0, demand_kw=_heat(22, 0.3), temp=0.3, **kw)
    assert r["mode"] == "smallest" and r["floor_hz"] == 25 and not r["low_zone"]
    assert freqlimit.decide(st, 4200.0, demand_kw=_heat(22, 0.8), temp=0.8, **kw)["mode"] == "smallest"
    # the plan: smallest heat at 20 Hz above the threshold, at 25 Hz below
    lim = {"min_kw": [3.0, 3.0], "max_kw": [7.0, 7.0], "f_min_hz": [22.0, 22.0]}
    out = freqlimit.adjust_limits(lim, [3.0, -2.0], {}, prof)
    assert out["f_min_hz"] == [20, 25] and out["min_kw"][0] == pytest.approx(_heat(20, 3.0), abs=0.05)
    # the minute loop left the range (heat short): no return for LOW_BLOCK_MIN
    st["low_block_until"] = 9000.0
    assert freqlimit.decide(st, 6000.0, demand_kw=_heat(22, 3.0), temp=3.0, **kw)["mode"] == "cap"
    assert freqlimit.decide(st, 9600.0, demand_kw=_heat(22, 3.0), temp=3.0, **kw)["mode"] == "low"
    # the drive steers the GM in low mode like in the other limit modes
    hp = {}
    out, info = hpdrive.drive(35.0, 2.0, False, supply=30.0, est={"gm_now": -150.0, "gm_start": -200.0, "running": True},
                              delivered_kw=2.0, st=hp, now=0.0, freq_mode="low", gm_target=-220.0)
    assert info.get("freq_mode") == "low" and info.get("gm_target") == -220


def test_cap_block_in_paragraphs_with_the_ice_of_the_comparison():
    """0.53.2 (owner 2026-12-08): '53 Hz mit 4,2 kW und 52 Hz mit 3,35 kW können ja nicht sein' –
    the comparison was taken iced just before a defrost; the block says so, in paragraphs."""
    from floortwin.freqlimit_texts import freqlimit_block
    fl = {"enabled": True, "hz": 53, "mode": "cap", "status": "limiting", "wanted_kw": 4.196, "predicted_kw": 4.278,
          "offset_kw": 0.057, "ice_factor": 0.963, "ice_extra_hz": 3, "trim_kw": 0.0, "gap_k": 6.8, "gap_ref_k": 5.7,
          "tick": {"phase": "defrost"},
          "learn": {"blocked": "after_defrost", "last_defrost": 2000.0, "floor": {"-5": 31, "-2": 28},
                    "last": {"freq_hz": 52, "temp_c": -1.7, "measured_kw": 3.35, "predicted_kw": 3.313,
                             "error_kw": 0.046, "changed": False, "ice_factor": 0.77, "at": 1000.0}}}
    paras = freqlimit_block(fl)
    assert len(paras) == 5
    assert paras[0].startswith("**Verdichtergrenze**: 53 Hz") and "+0,06 kW" in paras[0]
    assert "−4 %" in paras[1] and "um 3 Hz angehoben (ohne Eis wären es 50 Hz)" in paras[1]
    assert paras[2] == "**Minutenregler:** Abtauung."
    assert "vor der letzten Abtauung" in paras[3] and "−23 %, eisfrei 4,30 kW" in paras[3]
    assert "nach der Abtauung" in paras[3] and paras[4].startswith("**Kleinste Frequenz gelernt:**")
    assert freqlimit_block({}) == []


def test_learned_25_hz_does_not_block_the_20_25_hz_range():
    """0.55.1, owner 2026-12-09: threshold moved from +1 to −1 °C; values learned at the 25-Hz cap
    (−1 and 0 °C) kept the plan at 25 Hz up to +3 °C."""
    config.set_option("hp_freq_limit_low_zone_above_c", -1.0)
    prof = _profile()
    st = {"floor": {"-5": 31, "-2": 28, "-1": 25, "0": 25}}
    assert freqlimit.floor_hz(0.4, st) == 20.0
    assert freqlimit.floor_hz(-1.0, st) == 20.0
    assert freqlimit.floor_hz(-2.0, st) == 28.0          # below the range: learned value holds
    lim = {"min_kw": [1.0, 1.0, 1.0], "max_kw": [6.0] * 3, "f_min_hz": [25.0] * 3}
    out = freqlimit.adjust_limits(lim, [0.4, 2.0, -2.0], st, prof)
    assert out["f_min_hz"] == [20, 20, 28]
    st["floor"]["0"] = 28                                      # 0.111.1: nothing learned counts there
    assert freqlimit.floor_hz(0.0, st) == 20.0


def test_the_chart_line_shows_the_step_at_the_threshold():
    """0.111.1, owner 2026-12-24: −2 °C 25 Hz joined to 6 °C 20 Hz showed 24 Hz at 0 °C."""
    config.set_option("hp_freq_limit_low_zone_above_c", 0.0)
    try:
        st = {"floor": {"-5": 31, "-2": 25, "6": 20}}
        assert freqlimit.learned_floors(st) == {"-5": 31, "-2": 25}
        line = freqlimit.floor_line(st)
        assert line[0] == (-5.0, 31.0) and line[-3:] == [(0.0, 25.0), (0.0, 20.0), (6.0, 20.0)]
        assert [t for t, _ in line] == sorted(t for t, _ in line)
        assert all(hz == freqlimit.floor_hz(t, st) for t, hz in line if t < 0)
        assert freqlimit.floor_line({}) == []
        config.set_option("hp_freq_limit_low_min_hz", 25)      # no 20–25 Hz range: learned everywhere
        assert freqlimit.learned_floors(st) == st["floor"]
        assert freqlimit.floor_line(st)[-1][0] == 7.0
    finally:
        config.set_option("hp_freq_limit_low_min_hz", 20)
        config.set_option("hp_freq_limit_low_zone_above_c", 1.0)


def test_floor_is_learned_only_once_the_cap_has_held():
    """0.55.1: the minute trim lowered the cap 32 → 28 while the NIBE still ran 32 Hz → false floor."""
    prof = _profile()
    st = {"run_since": -7200.0}
    for k in range(3):
        freqlimit.learn(st, 600.0 * k, 32.0, _heat(32, -6.0), -6.0, False, prof, cap=32.0)
    freqlimit.learn(st, 1800.0, 32.0, _heat(32, -6.0), -6.0, False, prof, cap=28.0)    # just lowered
    assert not st.get("floor")
    freqlimit.learn(st, 2100.0, 32.0, _heat(32, -6.0), -6.0, False, prof, cap=28.0)    # 5 min later
    assert not st.get("floor")
    freqlimit.learn(st, 2400.0, 32.0, _heat(32, -6.0), -6.0, False, prof, cap=28.0)    # held 10 min
    assert freqlimit.floor_learned(st, -6.0) == 32


def test_gm_rise_fast_only_in_the_20_25_hz_range():
    """0.55.2, owner 2026-12-09: GM −289 → −276 in 17 min with target −220 – the low mode never acted."""
    out, push = hpdrive.gm_steer(28.0, -289.0, -220.0, mode="low")
    assert push == pytest.approx(-3.0) and out == pytest.approx(25.0)
    assert hpdrive.gm_steer(28.0, -235.0, -220.0, mode="low")[1] == pytest.approx(-0.75)
    assert hpdrive.gm_steer(28.0, -289.0, -220.0, mode="cap")[1] == pytest.approx(-hpdrive.RUN_FLOOR_BELOW_K)


def test_learned_entries_are_dropped_in_the_20_25_hz_range():
    config.set_option("hp_freq_limit_low_zone_above_c", -1.0)
    st = {"floor": {"-5": 31, "-2": 25, "-1": 25, "0": 25, "1": 28}}
    assert freqlimit.low_zone(st, 0.2)
    assert st["floor"] == {"-5": 31, "-2": 25}                     # below the threshold kept (0.111.1: all others go)


def test_lagging_needs_cap_mode_a_clear_gap_and_short_heat():
    """0.61.2, owner 2026-12-10: cap 49 Hz, compressor 43 Hz, 4.49 of 4.98 kW."""
    fl = {"mode": "cap", "hz": 49, "freq_now_hz": 43, "wanted_kw": 4.982, "delivered_kw": 4.488}
    assert freqlimit.lagging(fl)
    assert not freqlimit.lagging(dict(fl, freq_now_hz=47))             # within LAG_HZ
    assert not freqlimit.lagging(dict(fl, delivered_kw=5.1))           # heat enough
    assert not freqlimit.lagging(dict(fl, mode="low"))
    assert not freqlimit.lagging(dict(fl, freq_now_hz=None))
    assert not freqlimit.lagging(None)


def test_lagging_target_goes_past_the_highest_stage_but_keeps_the_aux_margin():
    """0.61.2: the NIBE reaches its highest stage at gm_start − 0.75 × aux start difference."""
    est = {"gm_start": -200.0, "gm_now": -268.0}
    config.set_option("hp_freq_limit_gm_target", -290)
    try:
        config.set_option("hp_gm_aux_start_difference", 100)
        assert freqlimit.gm_target(est, "cap") == -280.0                   # aux −300 + 20
        assert freqlimit.gm_target(est, "cap", lagging=True) == -280.0     # past −275, margin holds
        config.set_option("hp_gm_aux_start_difference", 150)
        assert freqlimit.gm_target(est, "cap") == -290.0
        assert freqlimit.gm_target(est, "cap", lagging=True) == pytest.approx(-317.5)
        assert freqlimit.gm_target(est, "low", lagging=True) == freqlimit.gm_target(est, "low")
    finally:
        config.set_option("hp_gm_aux_start_difference", config.DEFAULTS["hp_gm_aux_start_difference"])


def test_lagging_pulls_the_gm_to_the_target_without_hold_band():
    """0.61.2: before, the push stopped 10 GM before the target (GM −270 instead of −280)."""
    assert hpdrive.gm_steer(30.0, -272.0, -280.0, mode="cap")[1] == 0.0             # hold band
    out, push = hpdrive.gm_steer(30.0, -272.0, -280.0, mode="cap", lagging=True)
    assert push == pytest.approx(hpdrive.GM_LAG_PUSH_MIN_K) and out == pytest.approx(31.5)
    assert hpdrive.gm_steer(30.0, -232.0, -280.0, mode="cap", lagging=True)[1] == pytest.approx(6.0)
    assert hpdrive.gm_steer(30.0, -260.0, -280.0, mode="cap", lagging=True)[1] == pytest.approx(2.5)
    # at or below the target nothing changes
    assert hpdrive.gm_steer(30.0, -285.0, -280.0, mode="cap", lagging=True)[1] == 0.0
    assert hpdrive.gm_steer(30.0, -295.0, -280.0, mode="cap", lagging=True)[1] == \
        pytest.approx(-hpdrive.RUN_FLOOR_BELOW_K)
    # never in the other modes
    assert hpdrive.gm_steer(30.0, -230.0, -220.0, mode="low", lagging=True)[1] == 0.0


def test_drive_passes_the_lag_through():
    st = {}
    est = {"gm_now": -268.0, "gm_start": -200.0, "minutes_to_start": 0.0}
    out, info = hpdrive.drive(30.0, 4.98, False, supply=30.0, est=est, delivered_kw=4.49, st=st, now=1000.0,
                              freq_mode="cap", gm_target=-280.0, freq_lagging=True)
    assert info["gm_lagging"] is True and info["gm_push_k"] == pytest.approx(1.5)
    out, info = hpdrive.drive(30.0, 4.98, False, supply=30.0, est=est, delivered_kw=4.49, st=st, now=1600.0,
                              freq_mode="cap", gm_target=-280.0)
    assert info["gm_lagging"] is False and info["gm_push_k"] == pytest.approx(0.6)


# -- 0.72.0: the frequency each plan hour needs ------------------------------------------------------
def test_plan_freqs_follow_heat_and_temperature(monkeypatch):
    import time
    from floortwin import dfprofile
    prof = _profile()
    assert freqlimit.plan_freqs([3.0], [0.0], st={}, prof=prof) == [None]        # no frequency entity
    config.set_option("hp_compressor_frequency_entity", "sensor.freq")
    assert freqlimit.plan_freqs([3.0], [0.0], st={}, prof=hpprofile.empty()) == [None]   # not calibrated
    monkeypatch.setattr(dfprofile, "calibrated", lambda st=None: False)
    t0 = time.time()
    hz = freqlimit.plan_freqs([3.0, 4.5, 4.5, 0.0, 0.02, 0.5, 50.0, None] + [4.0] * 16,
                              [0.0, 0.0, -3.0, 0.0, 0.0, -3.0, 0.0, 0.0] + [-3.0] * 16, st={}, prof=prof)
    assert time.time() - t0 < 2.0
    for q, t, f in ((3.0, 0.0, hz[0]), (4.5, 0.0, hz[1]), (4.5, -3.0, hz[2])):
        assert abs(f - (q - 0.5 - 0.05 * t) / 0.075) <= 1.0 and freqlimit.heat_at(f, t, {}, prof) >= q - 1e-6
    assert hz[1] > hz[0] and hz[2] > hz[1]                       # more heat / colder → higher
    assert hz[3] is None and hz[4] is None and hz[7] is None     # no heat
    assert hz[5] == 25 and hz[6] == 120                          # floor below 1 °C, max on top
    assert freqlimit.plan_freqs([0.5], [3.0], st={}, prof=prof) == [20]    # 20–25 Hz zone above 1 °C
    # 0.73.1: a hot-water charge takes part of the hour → the mean comes in the rest of it
    assert freqlimit.rate_kw(1.956, 0.571) == pytest.approx(4.559, abs=0.01)
    assert freqlimit.rate_kw(2.0, None) == 2.0 and freqlimit.rate_kw(2.0, 1.0) == pytest.approx(40.0)
    occ_hz = freqlimit.plan_freqs([1.956, 1.956], [0.0, 0.0], st={}, prof=prof, occ=[0.571, 0.0])
    assert occ_hz[0] == freqlimit.plan_freqs([1.956 / 0.429], [0.0], st={}, prof=prof)[0] > occ_hz[1]
    # plan net of defrosts → the gross heat while running needs more
    config.set_option("storage_defrost_net_heat", True)
    monkeypatch.setattr(dfprofile, "configured", lambda: True)
    monkeypatch.setattr(dfprofile, "calibrated", lambda st=None: True)
    monkeypatch.setattr(dfprofile, "gross_for_net", lambda q, t, rh=None, st=None: {"gross_kw": q / 0.8})
    assert freqlimit.plan_freqs([4.0], [-3.0], st={}, prof=prof)[0] > hz[8]


def test_track_remembers_the_last_event_and_the_time_above_the_limit():
    """0.82.2: start, hot water, defrost and a lowered limit; minutes above the limit."""
    st, t0 = {}, 1_000_000.0
    lim = lambda hz, f: {"status": "limiting", "hz": hz, "freq_now_hz": f}
    assert freqlimit.track(st, t0, lim(30, 0)) == {}                      # standing
    out = freqlimit.track(st, t0 + 600, lim(30, 40))                     # start, above the limit
    assert out == {"last_event": "start", "last_event_min": 0, "above_min": 0}
    out = freqlimit.track(st, t0 + 1200, lim(27, 33))                    # limit lowered, still above
    assert out["last_event"] == "lowered" and out["above_min"] == 10
    out = freqlimit.track(st, t0 + 1800, lim(27, 28))                    # within 2 Hz: not above
    assert "above_min" not in out and out["last_event_min"] == 10
    out = freqlimit.track(st, t0 + 2400, {"status": "released", "reason": "dhw", "hz": 80, "freq_now_hz": 60})
    assert out["last_event"] == "dhw" and "above_min" not in out
    out = freqlimit.track(st, t0 + 3000, {"status": "held", "reason": "defrost", "hz": 27, "freq_now_hz": 0})
    assert out["last_event"] == "defrost"


def test_floor_plausible_does_not_rise_towards_warmer():
    """0.87.3: the smallest frequency falls (or stays) towards warmer temperatures."""
    fl = {"-5": 31, "-2": 25}
    assert not freqlimit.floor_plausible(fl, 0.0, 48)
    assert freqlimit.floor_plausible(fl, 0.0, 30) and freqlimit.floor_plausible({"-2": 25}, -5.0, 31)
    assert freqlimit.floor_plausible({}, 0.0, 48) and freqlimit.floor_plausible({"-9": 25}, 0.0, 48)
    assert freqlimit.implausible_floors({"-5": 31, "-2": 25, "0": 48}) == ["0"]
