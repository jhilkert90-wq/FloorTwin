"""0.47.0: minute loop of the frequency limit – live floor, heat trim, learning from settled minutes."""

import pytest

from floortwin import config, freqctl, freqlimit

from .test_freqlimit import _heat, _profile  # noqa: F401  (fixture fl_options is autouse there only)


@pytest.fixture(autouse=True)
def fl_options():
    config.set_option("hp_freq_limit_enabled", True)
    config.set_option("hp_freq_limit_min_hz", 25)
    config.set_option("hp_freq_limit_max_hz", 120)
    config.set_option("hp_freq_limit_low_zone_above_c", 1.0)
    config.set_option("hp_freq_limit_low_min_hz", 20)
    yield
    config.set_option("hp_freq_limit_enabled", False)


def _ctx(**kw):
    c = {"status": "limiting", "mode": "cap", "hz": 60, "cap_since": -3600.0, "wanted_kw": None, "temp": -5.0,
         "sending": True, "blocking": False}
    c.update(kw)
    return c


def _run(st, prof, ctx, minutes, freq, power, t0=0.0, evap=None):
    out = []
    for k in range(minutes):
        f = freq(k) if callable(freq) else freq
        p = power(k) if callable(power) else power
        out.append(freqctl.tick(st, t0 + 60.0 * k, ctx=ctx, freq=f, power_kw=p, evap=evap, prof=prof))
    return out


def test_floor_is_detected_within_minutes_and_follows_a_lower_cap():
    """Owner 2026-12-08: cap 26, the NIBE runs 31 Hz at −5 °C – the floor is 31 at once, not after hours."""
    prof = _profile()
    st = {}
    ctx = _ctx(mode="smallest", hz=26)
    res = _run(st, prof, ctx, 20, 70.0, _heat(70, -5.0))                  # start programme
    assert res[-1]["phase"] == "start" and not st.get("floor")
    res = _run(st, prof, ctx, 6, lambda k: 31.4 if k % 2 else 30.8, _heat(31, -5.0), t0=1200.0)
    floors = [r["floor"] for r in res if r.get("floor")]
    assert floors and floors[0]["floor_hz"] == 31 and st["floor"]["-5"] == 31
    assert freqlimit.floor_hz(-5.0, st) == 31
    # warmer later: it follows the 26-Hz cap → the floor comes down to 26
    res = _run(st, prof, ctx, 7, 26.0, _heat(26, -5.0), t0=3000.0)
    assert st["floor"]["-5"] == 26
    # a high cap teaches nothing; a cap that just changed neither
    st2 = {}
    _run(st2, prof, _ctx(hz=50), 30, 53.0, _heat(53, -5.0))
    _run(st2, prof, _ctx(hz=26, cap_since=1790.0), 3, 31.0, 2.3, t0=1800.0)
    assert not st2.get("floor")


def test_trim_lifts_the_cap_on_a_shortfall_step_limited_and_resets():
    prof = _profile()
    st = {}
    want = _heat(60, -5.0)
    ctx = _ctx(hz=60, wanted_kw=want)
    res = _run(st, prof, ctx, 30, 60.0, want - 0.6)                         # 0.6 kW missing at the cap
    caps = [(k, r["cap"]) for k, r in enumerate(res) if r.get("cap")]
    assert caps and caps[0][1] > 60 and caps[0][1] - 60 <= freqctl.TRIM_STEP_HZ
    assert st["trim_kw"] > 0.15                                          # what the step-limited cap stands for
    assert all(b[0] - a[0] >= freqctl.TRIM_EVERY_MIN for a, b in zip(caps, caps[1:]))
    # the decision of the next cycle keeps the trim
    r = freqlimit.decide(st, 1900.0, on=True, sending=True, demand_kw=want, temp=-5.0, dhw_on=False,
                         f_low=25.0, prof=prof)
    assert r["trim_kw"] == pytest.approx(st["trim_kw"]) and r["hz"] > freqlimit.hz_for_heat(want, -5.0, {}, prof)["hz"]
    # a defrost drops the trim; the NIBE runs free until it is back at the cap for 2 min
    freqctl.tick(st, 2000.0, ctx=ctx, freq=60.0, power_kw=-4.0, evap=None, prof=prof)
    assert st["trim_kw"] == 0.0
    assert freqctl.tick(st, 2060.0, ctx=ctx, freq=80.0, power_kw=7.0, evap=None, prof=prof)["phase"] == "after_defrost"
    freqctl.tick(st, 2120.0, ctx=ctx, freq=60.0, power_kw=6.0, evap=None, prof=prof)
    assert freqctl.tick(st, 2180.0, ctx=ctx, freq=60.0, power_kw=6.0, evap=None, prof=prof)["phase"] != "after_defrost"
    # a stop and a new start: no trim
    st["trim_kw"] = 1.0
    assert freqctl.tick(st, 2240.0, ctx=ctx, freq=0.0, power_kw=0.0, evap=None, prof=prof)["phase"] == "off"
    assert st["trim_kw"] == 0.0


def test_no_trim_inside_the_deadband_nor_in_shadow():
    prof = _profile()
    want = _heat(60, -5.0)
    st = {}
    res = _run(st, prof, _ctx(hz=60, wanted_kw=want), 30, 60.0, want - 0.1)
    assert not any(r.get("cap") for r in res)
    st = {}
    res = _run(st, prof, _ctx(hz=60, wanted_kw=want, status="shadow"), 30, 60.0, want - 0.8)
    assert not any(r.get("cap") for r in res) and any(r.get("sample") for r in res)     # learns, no write


def test_samples_learn_the_icing_and_offset_from_settled_minutes():
    prof = _profile()
    st = {}
    ctx = _ctx(hz=60, wanted_kw=None)
    n = 0
    for cyc in range(6):                                                   # 6 defrost cycles of 50 min
        t0 = cyc * 3000.0
        freqctl.tick(st, t0, ctx=ctx, freq=60.0, power_kw=-3.0, evap=None, prof=prof)
        for k in range(1, 50):
            gap = 4.0 + 0.2 * k                                              # ice grows over the cycle
            q = _heat(60, -5.0) * (1 - 0.032 * (gap - 8.0)) - 0.3
            r = freqctl.tick(st, t0 + 60.0 * k + 1, ctx=dict(ctx, temp=-5.0), freq=60.0, power_kw=q,
                             evap=-5.0 - gap, prof=prof)
            n += bool(r.get("sample"))
    assert n >= 24                                                        # ≥ 4 per defrost cycle, not 0–1
    assert freqlimit.gap_ref(st, -5.0) == pytest.approx(8.0, abs=2.0)
    assert freqlimit.offset_kw(st, -5.0) < -0.1


def test_freq_tick_in_the_cycle_writes_the_control_entity(monkeypatch):
    from floortwin import cycle
    from .fake_ha import BASE, FakeHA
    prof = _profile()
    monkeypatch.setattr(freqlimit.hpprofile, "load", lambda: prof)
    config.set_option("hp_freq_limit_control_entity", "number.nibe_max_cpr_hz")
    config.set_option("hp_compressor_frequency_entity", "sensor.cpr_hz")
    config.set_option("thermal_power_entity", "sensor.th_w")
    try:
        want = _heat(60, -5.0)
        ha = FakeHA(dict(BASE, **{"number.nibe_max_cpr_hz": "60", "sensor.cpr_hz": "60",
                                  "sensor.th_w": str((want - 0.7) * 1000.0)}))
        ha.attrs["number.nibe_max_cpr_hz"] = {"min": 25, "max": 120, "step": 1}
        ft = cycle.FloorTwin(ha)
        assert ft.freq_tick(0.0) is None                                   # no cycle yet: nothing
        ft._fl_ctx = _ctx(hz=60, wanted_kw=want, enabled=True)
        ft.state.setdefault("freqlimit", {})["ctl"] = {"run_since": -7200.0}
        res = None
        for k in range(12):
            res = ft.freq_tick(60.0 * k) or res
            if getattr(ha, "numbers", None):
                break
        assert getattr(ha, "numbers", None) and ha.numbers[-1][0] == "number.nibe_max_cpr_hz" and ha.numbers[-1][1] > 60
        assert ft.state["freqlimit"]["held"]["hz"] == ha.numbers[-1][1]
        assert ha.written["sensor.floortwin_compressor_max_hz"][0] == ha.numbers[-1][1]
        assert ft.freq_tick(60.0 * k + 10) is None                         # once a minute
        ft._fl_ctx["sending"] = False                                      # shadow / legacy lock: no write
        before = len(ha.numbers)
        for j in range(12):
            ft.freq_tick(60.0 * (k + 1 + j) + 61)
        assert len(ha.numbers) == before
    finally:
        config.set_option("hp_freq_limit_control_entity", "")
        config.set_option("hp_compressor_frequency_entity", "")
        config.set_option("thermal_power_entity", "")


def test_main_loop_calls_the_tick_and_survives_its_errors():
    from floortwin.__main__ import run_forever

    class FT:
        def __init__(self):
            self.ticks = 0

        def run_cycle(self, now):
            return {"status": 0, "sent": False, "C": {}}

        def blocking_changed(self):
            return False

        def freq_tick(self, now):
            self.ticks += 1
            raise RuntimeError("boom")

    t = {"now": 0.0}
    ft = FT()
    assert run_forever(ft, 600, max_cycles=2, clock=lambda: t["now"],
                       sleep=lambda s: t.__setitem__("now", t["now"] + s)) == 2
    assert ft.ticks >= 30


def test_low_mode_learns_no_floor_and_leaves_the_range_when_heat_is_short():
    """0.48.0: 20–25 Hz – the NIBE runs 21 Hz at +3 °C with shallow GM. 0.111.1 (owner): nothing is
    learned there, the set minimum (20 Hz) holds."""
    prof = _profile()
    st = {}
    want = _heat(22, 3.0)
    ctx = _ctx(mode="low", hz=25, temp=3.0, wanted_kw=want)
    res = _run(st, prof, ctx, 30, 21.0, _heat(21, 3.0) + 0.1)
    assert not st.get("floor") and not any(r.get("floor") or r.get("cap") for r in res)
    assert freqlimit.floor_hz(3.0, st) == 20
    # at the lowest cap and still short of heat: back to the cap (above 25 Hz), no return for 30 min
    st2 = {}
    want = _heat(30, 3.0)
    res = _run(st2, prof, _ctx(mode="low", hz=25, temp=3.0, wanted_kw=want), 30, 25.0, _heat(25, 3.0))
    sw = [r for r in res if r.get("mode_switch")]
    assert sw and sw[0]["cap"] > 25 and sw[0]["cap"] - 25 <= freqctl.TRIM_STEP_HZ
    assert st2["low_block_until"] > 0 and st2["last_mode"] == "cap"
    # no switch while the NIBE runs below 25 Hz (it raises the frequency itself) or in the deadband
    st3 = {}
    res = _run(st3, prof, _ctx(mode="low", hz=25, temp=3.0, wanted_kw=_heat(25, 3.0) + 0.1), 30, 25.0, _heat(25, 3.0))
    assert not any(r.get("mode_switch") for r in res)
    st4 = {}
    res = _run(st4, prof, _ctx(mode="low", hz=25, temp=3.0, wanted_kw=want), 30, 22.0, _heat(22, 3.0))
    assert not any(r.get("mode_switch") for r in res)


def test_trim_text():
    from floortwin.freqlimit_texts import trim_text
    assert trim_text({}) == ""
    txt = trim_text({"trim_kw": 0.42, "tick": {"phase": "settled"}})
    assert "+0,42 kW" in txt and "Grenze höher" in txt and "eingeschwungen" in txt
    assert "Grenze tiefer" in trim_text({"trim_kw": -0.3})
    from floortwin.freqlimit_texts import freqlimit_text
    txt = freqlimit_text({"status": "limiting", "mode": "low", "hz": 25, "wanted_kw": 2.1, "low_cap_kw": 2.4,
                          "floor_hz": 20, "floor_kw": 2.0})
    assert "20–25 Hz regelt die WP selbst" in txt and "GM-Start" in txt and "Frequenzgrenze" in txt


def test_floor_waits_until_a_lowered_cap_has_held():
    """0.55.1, owner export 09.12.: the trim lowered the cap 32 → 28 while the NIBE still ran 32 Hz;
    two minutes later 32 Hz was learned as floor and the mode jumped to the smallest stage."""
    prof = _profile()
    st = {}
    ctx = _ctx(mode="cap", hz=32, temp=-1.0)
    _run(st, prof, ctx, 30, 32.0, _heat(32, -1.0))                       # settled at the cap
    assert not st.get("floor")
    ctx.update(hz=28, cap_since=1800.0)                                   # just lowered
    res = _run(st, prof, ctx, 9, 32.0, _heat(32, -1.0), t0=1800.0)
    assert not st.get("floor") and not any(r.get("floor") for r in res)
    _run(st, prof, ctx, 3, 32.0, _heat(32, -1.0), t0=1800.0 + 9 * 60.0)   # held 10 min: a real floor
    assert st["floor"]["-1"] == 32


def test_following_the_lowest_cap_in_the_20_25_hz_range_removes_the_entry():
    """0.55.2: 15:17 the minute loop wrote 25 Hz at 0 °C again (following a cap below 39 Hz)."""
    config.set_option("hp_freq_limit_low_zone_above_c", -1.0)
    config.set_option("hp_freq_limit_low_min_hz", 20)
    try:
        prof = _profile()
        st = {"floor": {"0": 39}}
        _run(st, prof, _ctx(mode="cap", hz=25, temp=0.0), 30, 25.0, _heat(25, 0.0))
        assert "0" not in st["floor"]
        st = {"floor": {"-5": 39}}                                         # below the range: as before
        _run(st, prof, _ctx(mode="cap", hz=25, temp=-5.0), 30, 25.0, _heat(25, -5.0))
        assert st["floor"]["-5"] == 25
    finally:
        config.set_option("hp_freq_limit_low_zone_above_c", 1.0)


def test_nothing_is_learned_from_the_threshold_up():
    """0.111.1, owner 2026-12-24: a learned 20 Hz was deleted every cycle and learned again. From the
    threshold up the minimum set in the heat pump holds; stored steps there go."""
    config.set_option("hp_freq_limit_low_zone_above_c", 0.0)
    try:
        prof = _profile()
        for temp, hz, mode in ((5.0, 20.0, "low"), (5.0, 31.0, "cap"), (0.0, 31.0, "cap"), (-0.3, 21.0, "low"),
                               (-0.3, 31.0, "smallest")):
            st = {"floor": {"-5": 31, "-2": 25, "6": 20}}
            res = _run(st, prof, _ctx(mode=mode, hz=25, temp=temp), 30, hz, _heat(hz, temp))
            assert st["floor"] == {"-5": 31, "-2": 25} and not any(r.get("floor") for r in res)
            for k in range(8):
                freqlimit.learn(st, 90000.0 + 600.0 * k, hz, _heat(hz, temp), temp, False, prof=prof, cap=25.0)
            assert st["floor"] == {"-5": 31, "-2": 25}
    finally:
        config.set_option("hp_freq_limit_low_zone_above_c", 1.0)


def test_a_defrost_ramp_teaches_no_floor():
    """Owner 2026-12-18 23:30: after a defrost the NIBE passed the 25-Hz cap while ramping up (the
    recovery ended), then ran settled at 48 Hz – that taught floor[0 °C] = 48 next to 25 at −2 °C
    and the plan paused the night (smallest heat 3.1 kW above the 2-kW demand)."""
    prof = _profile()
    st = {"floor": {"-5": 31, "-2": 25}}
    ctx = _ctx(mode="smallest", hz=25, temp=0.0)
    _run(st, prof, ctx, 30, 25.0, _heat(25, 0.0))                            # settled at the cap
    assert freqctl.tick(st, 1800.0, ctx=ctx, freq=60.0, power_kw=-3.0, evap=None, prof=prof)["phase"] == "defrost"
    res = _run(st, prof, ctx, 3, 25.0, _heat(25, 0.0), t0=1860.0)           # passes the cap: recovered
    assert res[-1]["phase"] != "after_defrost"
    res = _run(st, prof, ctx, 12, 48.0, _heat(48, 0.0), t0=2100.0)          # post-defrost programme
    assert not any(r.get("floor") for r in res) and "0" not in st["floor"]
    # later, outside the defrost window, 48 Hz is still implausible next to 25 at −2 °C
    res = _run(st, prof, ctx, 10, 48.0, _heat(48, 0.0), t0=4000.0)
    assert "0" not in st["floor"]
    rej = [e for e in st["log"] if e.get("kind") == "floor_rejected"]
    assert len(rej) == 1 and rej[0]["temp_c"] == 0


def test_a_stored_implausible_floor_is_removed():
    prof = _profile()
    st = {"floor": {"-5": 31, "-2": 25, "0": 48}}
    assert freqlimit.floor_learned(st, 0.0) == 25.0                         # skipped at once
    _run(st, prof, _ctx(mode="smallest", hz=25, temp=0.0), 30, 25.0, _heat(25, 0.0))
    assert st["floor"] == {"-5": 31, "-2": 25}
    assert any(e.get("kind") == "floor_rejected" and e["floor_hz"] == 48 for e in st["log"])


def test_a_gap_in_the_limit_never_becomes_a_floor():
    """Owner 2026-12-19: 23:30–00:00 the limit had a gap (the NIBE ran above the cap). Generally:
    when it followed the low cap at this °C within 6 h, a higher frequency is a gap, whatever the
    cause, and teaches nothing – no colder step needed."""
    prof = _profile()
    st = {}
    ctx = _ctx(mode="smallest", hz=25, temp=0.0)
    _run(st, prof, ctx, 30, 25.0, _heat(25, 0.0))                            # follows the cap
    res = _run(st, prof, ctx, 15, 48.0, _heat(48, 0.0), t0=7200.0)          # gap, no defrost seen
    assert not any(r.get("floor") for r in res) and not st.get("floor")
    res = _run(st, prof, _ctx(mode="smallest", hz=25, temp=1.0), 15, 40.0, _heat(40, 1.0), t0=9000.0)
    assert not st.get("floor")                                               # the neighbouring °C too
    # after 6 h without running at the cap here, a settled frequency above it is a floor again
    _run(st, prof, ctx, 25, 31.0, _heat(31, 0.0), t0=1800.0 + 6.5 * 3600.0)
    assert st["floor"]["0"] == 31


def test_the_cycle_learner_skips_a_gap_too():
    prof = _profile()
    st = {}
    t = 0.0
    for k in range(8):                                                       # 80 min at the cap, 0 °C
        freqlimit.learn(st, t + 600.0 * k, 25.0, _heat(25, 0.0), 0.0, False, prof=prof, cap=25.0)
    for k in range(8, 14):                                                   # then 48 Hz above it
        freqlimit.learn(st, t + 600.0 * k, 48.0, _heat(48, 0.0), 0.0, False, prof=prof, cap=25.0)
    assert not st.get("floor")
