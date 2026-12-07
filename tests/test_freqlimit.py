"""0.44.0: compressor frequency limit, smallest stage, DHW preheat without direct starts."""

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
    r = freqlimit.decide(st, 0.0, on=True, sending=True, demand_kw=_heat(19.5, 3.0), temp=3.0, dhw_on=False,
                         f_low=20.0, prof=prof)
    assert r["mode"] == "smallest" and r["hz"] == 25 and r["floor_hz"] == 20.0
    est = {"gm_now": -150.0, "gm_start": -200.0}
    assert freqlimit.gm_target(est, "smallest") == -220.0
    assert freqlimit.gm_target(est, "cap") == -325.0                      # NIBE stage 3 below −312
    config.set_option("hp_freq_limit_gm_target", -500)                    # never closer than 20 GM to the aux start
    assert freqlimit.gm_target(est, "cap") == -330.0
    # frost: the NIBE's own smallest stage is 31 Hz, the 25-Hz cap goes below it
    assert freqlimit.floor_hz(31.0) == 25.0 and freqlimit.floor_hz(20.0) == 20.0
    lim = {"min_kw": [_heat(20, 6.0), _heat(31, -6.0)], "max_kw": [7.0, 6.0], "f_min_hz": [20.0, 31.0]}
    out = freqlimit.adjust_limits(lim, [6.0, -6.0], {}, prof)
    assert out["freqlimit"] and out["f_min_hz"] == [20.0, 25.0]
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
    assert ls["ref_hz"] == 50.0 and ls["steady_min"] == 10 and ls["next_in_min"] == 35
    _learn(st, prof, 2400.0, 4, 50.0, _heat(50, 0.0) - 0.05)              # settled + averaged: one block
    ls = freqlimit.learn_status(st, 4200.0)
    assert ls["last"]["changed"] is False and ls["last"]["measured_kw"] > 0
    freqlimit.learn(st, 4800.0, 60.0, 3.0, 0.0, False, prof)
    ls = freqlimit.learn_status(st, 4800.0)
    assert ls["blocked"] == "freq_change" and ls["ref_hz"] == 60.0 and ls["steady_min"] == 0
    freqlimit.learn(st, 5400.0, None, None, 0.0, False, prof)
    assert freqlimit.learn_status(st, 5400.0)["blocked"] == "off"


def test_learn_text_on_the_dashboard():
    from floortwin.dashboard.app import freqlimit_learn_text
    assert freqlimit_learn_text({}) == ""
    last = {"freq_hz": 78.0, "measured_kw": 5.92, "predicted_kw": 6.05, "error_kw": -0.13, "changed": False,
            "at": 0.0}
    txt = freqlimit_learn_text({"learn": {"last": last, "ref_hz": 78.0, "steady_min": 22, "next_in_min": 23}})
    assert "gemessen 5,92 kW gegen 6,05 kW" in txt and "im Totband" in txt and "nächster Abgleich in ~23 min" in txt
    txt = freqlimit_learn_text({"learn": {"last": dict(last, changed=True, offset_kw=-0.3), "blocked": "start",
                                          "start_left_min": 12}})
    assert "übernommen, Korrektur jetzt -0,30 kW" in txt.replace("−", "-") and "noch 12 min" in txt
    txt = freqlimit_learn_text({"learn": {"last": None, "blocked": "freq_change", "ref_hz": 60.0, "steady_min": 0}})
    assert "noch kein Abgleich" in txt and "Frequenz hat sich geändert" in txt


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
