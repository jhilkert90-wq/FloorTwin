"""0.118.0: profile correction per frequency (``hp_freq_limit_correction_by_hz``, under trial) and the error left."""

import copy
import json

import pytest

from floortwin import config, development, freqctl, freqlimit, heatcorr, heatwindow as hw
from floortwin.web import hp as web_hp

from .test_freqctl import _ctx, _run
from .test_freqlimit import _heat, _profile
from .test_heatwindow import T0, window


@pytest.fixture(autouse=True)
def _option():
    new = {"thermal_power_entity": "sensor.heat", "hp_compressor_frequency_entity": "sensor.hz", "hp_freq_limit_enabled": True,
           "hp_freq_limit_min_hz": 20, "hp_freq_limit_max_hz": 120, "hp_freq_limit_correction_by_hz": True}
    old = {k: getattr(config, k.upper()) for k in new}
    for k, v in new.items():
        config.set_option(k, v)
    yield
    for k, v in old.items():
        config.set_option(k, v)


def teach(st, prof, dev, n=20, temp=3.0, freqs=(20, 65)):
    for _ in range(n):
        for f in freqs:
            true = freqlimit.profile_heat(f, temp, prof) + dev(f)
            freqlimit.learn_offset(st, f, temp, true - freqlimit.heat_at(f, temp, st, prof), 0.1, 0.15, prof)


def test_low_and_high_frequency_get_their_own_correction():
    prof, st = _profile(), {}
    teach(st, prof, lambda f: -0.3 if f < 30 else 0.3)
    assert freqlimit.offset_kw(st, 3.0, 20, prof) == pytest.approx(-0.3, abs=0.04)
    assert freqlimit.offset_kw(st, 3.0, 65, prof) == pytest.approx(0.3, abs=0.04)
    assert abs(freqlimit.offset_kw(st, 3.0, 42, prof)) < 0.05               # nothing learned there: the profile
    assert abs(freqlimit.offset_kw(st, -6.0, 20, prof)) < 0.05
    assert abs(heatcorr.left(st, "hz", "low")["mean"]) < 0.06
    assert heatcorr.left(st, "bin", "low")["abs"] > 0.15                     # one value for both cannot fit
    # cap and plan use the same correction
    want = freqlimit.heat_at(20, 3.0, st, prof)
    assert freqlimit.hz_for_heat(want, 3.0, st, prof)["hz"] == 20
    assert freqlimit.hz_for_heat(want + 0.15, 3.0, st, prof)["hz"] == \
        freqlimit.plan_freqs([want + 0.15], [3.0], None, st, prof)[0]


def test_relearned_profile_converts_the_correction():
    prof, st = _profile(), {}
    teach(st, prof, lambda f: -0.2)
    before = freqlimit.heat_at(20, 3.0, st, prof)
    new = copy.deepcopy(prof)
    for b in new["bins"].values():                                          # the profile learned 0.5 kW more
        b["q"] += 0.5 * b["n"]
    new["updated_at"] = "2026-12-28T02:00:00+00:00"
    assert freqlimit.offset_kw(st, 3.0, 20, new) == pytest.approx(-0.7, abs=0.08)
    assert freqlimit.heat_at(20, 3.0, st, new) == pytest.approx(before, abs=0.07)
    assert st["by_hz"]["stamp"] == heatcorr.stamp(new)
    config.set_option("hp_freq_limit_correction_by_hz", False)               # the usual way keeps the old value
    assert freqlimit.offset_kw(st, 3.0, 20, new) == st["offset"]["2"]


def test_off_nothing_changes_but_it_learns():
    config.set_option("hp_freq_limit_correction_by_hz", False)
    prof, st, plain = _profile(), {}, 0.0
    for dev in (-0.4, -0.4, 0.3, -0.1, 0.5):
        err = dev - plain
        changed, off = freqlimit.learn_offset(st, 25, 3.0, err, 0.1, 0.15, prof)
        assert changed is (abs(err) > 0.15)
        plain += 0.1 * err if changed else 0.0
        assert off == pytest.approx(plain, abs=1e-3)
    assert freqlimit.heat_at(25, 3.0, st, prof) == pytest.approx(_heat(25, 3.0) + plain, abs=0.02)
    assert freqlimit.offset_kw(st, 3.0, 25) == freqlimit.offset_kw(st, 3.0)
    assert heatcorr.cells(st) and heatcorr.left(st, "hz", "mid")["n"] == 5


def test_minute_loop_feeds_both():
    st = {}
    _run(st, _profile(), _ctx(), 40, 30.0, _heat(30, -5.0) - 0.5)
    assert st["offset"] and heatcorr.cells(st)
    assert st["log"][-1]["offset_now_kw"] == pytest.approx(freqlimit.offset_kw(st, -5.0, 30, _profile()), abs=0.02)
    assert freqctl.OFFSET_DEADBAND_KW == heatcorr.OK_KW                      # green = nothing to correct


def test_first_start_learns_from_the_kept_comparisons():
    prof = _profile()
    log = [{"kind": "heat", "freq_hz": 20, "temp_c": 3.0, "measured_kw": (_heat(20, 3.0) - 0.3) * 0.9, "ice_factor": 0.9, "error_kw": -0.2}
           for _ in range(15)] + [{"kind": "heat", "freq_hz": 20}, {"kind": "floor"}, "broken"]
    st = {"log": log}
    freqlimit.fit_correction(st, prof)
    assert freqlimit.offset_kw(st, 3.0, 20, prof) == pytest.approx(-0.3, abs=0.05)
    assert heatcorr.left(st, "bin", "2") == {"n": 15, "mean": -0.2, "abs": 0.2}
    n = heatcorr.cells(st)[0]["n"]
    freqlimit.fit_correction(st, prof)                                       # only once
    assert heatcorr.cells(st)[0]["n"] == n
    json.dumps(st)


def test_without_a_profile():
    st = {}
    empty = freqlimit.hpprofile.empty()
    assert freqlimit.profile_heat(30, 0.0, empty) is None and freqlimit.heat_at(30, 0.0, st, empty) is None
    assert freqlimit.hz_for_heat(3.0, 0.0, st, empty) is None
    assert freqlimit.offset_kw(st, 0.0, 30, empty) == 0.0


def test_chart_rows_and_card(monkeypatch):
    from floortwin import state
    prof, st = _profile(), {"offset": {"-6": -0.2}}
    teach(st, prof, lambda f: -0.3 if f < 30 else 0.3)
    row, = heatcorr.per_temperature(st)
    assert row["from_c"] == 2.0 and row["low_kw"] < -0.2 and row["high_kw"] > 0.2 and abs(row["left"]) < 0.1 and row["kw"] is None
    config.set_option("hp_freq_limit_correction_by_hz", False)
    old, new = heatcorr.per_temperature(st)
    assert old["from_c"] == -6.0 and old["left"] is None and old["kw"] == -0.2      # not compared yet
    assert new["n"] == 40 and new["low_kw"] is None
    monkeypatch.setattr(state, "load", lambda: {"freqlimit": st})
    r = development.correction_results()
    assert len(r["columns"]) == 3 and len(r["rows"]) == 2 and "40" in r["text"]
    monkeypatch.setattr(state, "load", lambda: {})
    assert development.correction_results()["rows"] == []


def test_windows_view_shows_every_window_and_the_running_one():
    st = {}
    assert web_hp.windows_view(st) == []
    t = window(st, T0, minutes=30, defrost=False)
    row, = web_hp.windows_view(st)                                           # the first bar comes at once
    assert row["ended_by"] is None and row["minutes"] == pytest.approx(30, abs=2)
    before = json.dumps(st)
    web_hp.windows_view(st)
    assert json.dumps(st) == before                                          # looking does not close it
    hw.minute(st, t + 60, phase="settled", freq=50, power_kw=0.0, net_kw=2.5, dhw=True)
    window(st, t + 3600, minutes=20, defrost=False)
    assert [r["ended_by"] for r in web_hp.windows_view(st)] == ["dhw", None]
