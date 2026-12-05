"""Compressor power profile from frequency, source temperature and heat (0.24.0)."""

import pandas as pd
import pytest

from floortwin import config, hpprofile as hp

T0 = pd.Timestamp("2026-11-27T00:00:00Z")


def true_heat(f, t):
    return 0.2 + 0.085 * f + 0.004 * f * t


def stage_freq(stage, t):
    """Stage frequencies rise with a falling source temperature (owner's NIBE, 2026-12-02)."""
    return {1: 25.0, 2: 48.0, 3: 74.0}[stage] - 0.6 * t


def build_events(blocks, temps=None):
    """``blocks``: list of (minutes, freq or stage tuple, temp, dhw, defrost)."""
    freq, power, src, dhw, dfr = [], [], [], [], []
    t = T0
    for minutes, f, temp, d, df in blocks:
        for k in range(minutes):
            fk = stage_freq(f[1], temp) if isinstance(f, tuple) else f
            freq.append((t, fk))
            power.append((t, 1000.0 * (true_heat(fk, temp) if fk > 5 and not d else 0.0)))
            src.append((t, temp))
            dhw.append((t, 1.0 if d else 0.0))
            dfr.append((t, 1.0 if df else 0.0))
            t += pd.Timedelta(minutes=1)
    return {"freq": freq, "power_w": power, "source": src, "dhw": dhw, "defrost": dfr}, t


def test_steady_filter_skips_start_dhw_and_defrost_recovery():
    """NIBE pattern (owner, 2026-12-02): ~5 min at 40 Hz after a start and after a defrost, a ramp
    up to 60 Hz before the defrost – none of it may count as a stage."""
    ev, end = build_events([(30, 0.0, 0.0, False, False),
                            (5, 40.0, 0.0, False, False),           # start at 40 Hz
                            (55, 24.0, 0.0, False, False),          # stage: 15 more start min, 41 steady
                            (20, 24.0, 0.0, True, False),           # DHW
                            (20, 24.0, 0.0, False, False),          # 15 steady, the rest is before the defrost
                            (5, 60.0, 0.0, False, False),           # ramp into the defrost (inside the 10)
                            (10, 60.0, 0.0, False, True),           # defrost
                            (7, 40.0, 0.0, False, False),           # recovery at 40 Hz
                            (40, 24.0, 0.0, False, False)])         # 13 recovery min, then 27 steady
    s = hp.steady(hp.minute_frame(ev, T0, end))
    assert (s["freq"] == 24.0).all()
    assert 41 + 15 + 27 - 2 <= len(s) <= 41 + 15 + 27


def test_fit_recovers_stages_and_temperature():
    blocks = [(5, 0.0, 0.0, False, False)]
    for temp in (-6.0, -2.0, 2.0, 6.0):
        for stage in (1, 2, 3):
            blocks.append((70, ("s", stage), temp, False, False))
            blocks.append((5, 0.0, temp, False, False))
    ev, end = build_events(blocks)
    st = hp.empty()
    hp.add_samples(st, hp.steady(hp.minute_frame(ev, T0, end)))
    res = hp.fit(st)
    assert res["calibrated"] and res["uses_temperature"]
    for f, t in ((25.0, 0.0), (60.0, -5.0), (75.0, 5.0)):
        assert hp.heat_kw(res, f, t) == pytest.approx(true_heat(f, t), abs=0.15)
    s = hp.summary(st)
    assert s["kind"]["kind"] == "stepped"
    cold = min(s["per_temp"], key=lambda r: r["temp_c"])
    warm = max(s["per_temp"], key=lambda r: r["temp_c"])
    assert len(cold["peaks_hz"]) == 3 and cold["peaks_hz"][0] > warm["peaks_hz"][0]   # rises when colder
    assert hp.min_heat_hint(s, 2.5) == pytest.approx(true_heat(stage_freq(1, 2.0), 3.0), abs=0.25)


def test_kind_modulating_and_fixed_speed():
    mod = [(5, 0.0, 0.0, False, False)] + [(25, float(f), 0.0, False, False) for f in range(20, 80, 3)]
    ev, end = build_events(mod)
    st = hp.empty()
    hp.add_samples(st, hp.steady(hp.minute_frame(ev, T0, end)))
    assert hp.kind(st)["kind"] == "modulating"
    ev, end = build_events([(5, 0.0, 0.0, False, False), (200, 50.0, 0.0, False, False)])
    st = hp.empty()
    hp.add_samples(st, hp.steady(hp.minute_frame(ev, T0, end)))
    assert hp.kind(st)["kind"] == "fixed_speed"


def test_fade_halves_weight():
    config.set_option("profile_half_life_days", 45.0)
    st = hp.empty()
    st["bins"]["40|0"] = {"n": 100.0, "f": 4000.0, "q": 400.0, "t": 0.0, "qq": 1600.0}
    hp.fade(st, 45.0)
    assert st["bins"]["40|0"]["n"] == pytest.approx(50.0)
    assert hp.bin_means(st)[0]["heat_kw"] == pytest.approx(4.0)


def test_no_fading_by_default():
    """0.41.0, owner: heat pump and house unchanged – all data count the same."""
    assert config.PROFILE_HALF_LIFE_DAYS == 0.0
    st = hp.empty()
    st["bins"]["40|0"] = {"n": 100.0, "f": 4000.0, "q": 400.0, "t": 0.0, "qq": 1600.0}
    hp.fade(st, 365.0)
    assert st["bins"]["40|0"]["n"] == pytest.approx(100.0)
    from floortwin import loadforecast
    assert loadforecast.cop_decay(1000.0) < 1.0           # cop_half_life_days 45 by default
    config.set_option("cop_half_life_days", 0.0)
    assert loadforecast.cop_decay(1000.0) == 1.0


class HistoryHA:
    def __init__(self, ev, ids):
        self.ev, self.ids, self.calls = ev, ids, 0

    def get_history_bulk(self, entity_ids, start, end=None, timeout=120):
        self.calls += 1
        s, e = pd.Timestamp(start), pd.Timestamp(end)
        out = []
        for key, eid in self.ids.items():
            if eid in entity_ids:
                out.append([{"entity_id": eid, "state": str(v), "last_changed": t.isoformat()}
                            for t, v in self.ev[key] if s <= t <= e])
        return out


def test_update_learns_history_once_then_incrementally():
    config.set_option("hp_compressor_frequency_entity", "sensor.cpr_hz")
    config.set_option("two_node_fit_window_days", 3)
    assert hp.configured()
    blocks = [(5, 0.0, 0.0, False, False)]
    for stage in (1, 2, 3, 1, 2):
        blocks.append((300, ("s", stage), 0.0, False, False))
    ev, end = build_events(blocks)
    ids = {"freq": "sensor.cpr_hz", "power_w": "sensor.pth", "source": "sensor.outdoor",
           "dhw": "binary_sensor.dhw", "defrost": "binary_sensor.defrost"}
    ha = HistoryHA(ev, ids)
    info = hp.update(ha, now=end.to_pydatetime())
    assert info["status"] == "ok" and info["steady_minutes_added"] > 1000 and ha.calls >= 3
    first = hp.load()["minutes"]
    info2 = hp.update(ha, now=(end + pd.Timedelta(minutes=30)).to_pydatetime())
    assert info2["steady_minutes_added"] < 60                  # only the new half hour
    assert hp.load()["minutes"] <= first + 60
    assert hp.summary()["fit"]["calibrated"]


def test_not_configured_is_skipped():
    assert not hp.configured()
    assert hp.update(object())["status"] == "skipped"
    assert hp.maybe_backfill(object()) is False


def test_dashboard_page_renders_profile(tmp_path, monkeypatch):
    import json
    import os
    from streamlit.testing.v1 import AppTest
    config.set_option("hp_compressor_frequency_entity", "sensor.cpr_hz")
    blocks = [(5, 0.0, 0.0, False, False)]
    for temp in (-4.0, 2.0):
        for stage in (1, 2, 3):
            blocks += [(60, ("s", stage), temp, False, False), (5, 0.0, temp, False, False)]
    ev, end = build_events(blocks)
    st = hp.empty()
    hp.add_samples(st, hp.steady(hp.minute_frame(ev, T0, end)))
    st["last_ts"] = end.isoformat()
    hp.save(st)
    opts_file = tmp_path / "options.json"
    opts_file.write_text(json.dumps(config.OPTIONS))
    monkeypatch.setenv("FLOORTWIN_OPTIONS", str(opts_file))
    monkeypatch.setattr(config, "OPTIONS_FILE", str(opts_file))
    monkeypatch.delenv("SUPERVISOR_TOKEN", raising=False)
    at = AppTest.from_file(os.path.join(os.path.dirname(hp.__file__), "dashboard", "app.py"), default_timeout=60)
    at.session_state["page"] = "Wärmepumpe"
    at.run()
    assert not at.exception
    assert [m.value for m in at.metric][0] == "Stufen"
    assert any("Wärme [kW]" in s.value for s in at.success)
    cols = list(at.dataframe[0].value.columns)                  # P90 is labelled as such (0.26.5)
    assert "übliche Frequenz Hz (P90)" in cols and "Planer max. brutto kW" in cols


def test_heat_limits_follow_the_temperature():
    blocks = [(5, 0.0, 0.0, False, False)]
    for temp in (-6.0, -2.0, 2.0, 6.0):
        for stage in (1, 2, 3):
            blocks += [(80, ("s", stage), temp, False, False), (5, 0.0, temp, False, False)]
    ev, end = build_events(blocks)
    st = hp.empty()
    hp.add_samples(st, hp.steady(hp.minute_frame(ev, T0, end)))
    lim = hp.heat_limits([-10.0, -5.0, 0.0, 5.0, 10.0], st)
    assert lim is not None
    # smallest stage frequency rises when colder; heat at that frequency follows the fit
    f_cold, f_warm = stage_freq(1, -5.0), stage_freq(1, 7.0)
    assert lim["min_kw"][1] == pytest.approx(true_heat(f_cold, -5.0), abs=0.4)
    assert lim["min_kw"][4] == pytest.approx(true_heat(f_warm, 10.0), abs=0.5)
    assert all(hi > lo + 2.0 for lo, hi in zip(lim["min_kw"], lim["max_kw"]))
    assert lim["max_kw"][0] < lim["max_kw"][4]                     # less heat at the same Hz when cold
    assert hp.heat_limits([0.0], hp.empty()) is None


def test_cycle_plans_with_the_profile_limits():
    from datetime import datetime, timezone

    from floortwin import cycle

    from .fake_ha import BASE, FakeHA
    config.set_option("storage_mode", "shadow")
    config.set_option("hp_compressor_frequency_entity", "sensor.cpr_hz")
    blocks = [(5, 0.0, 0.0, False, False)]
    for temp in (-6.0, -2.0, 2.0, 6.0):
        for stage in (1, 2, 3):
            blocks += [(80, ("s", stage), temp, False, False), (5, 0.0, temp, False, False)]
    ev, end = build_events(blocks)
    st = hp.empty()
    hp.add_samples(st, hp.steady(hp.minute_frame(ev, T0, end)))
    st["last_ts"] = end.isoformat()
    hp.save(st)
    t0 = datetime(2026, 12, 1, 9, 0, tzinfo=timezone.utc).timestamp()
    ft = cycle.FloorTwin(FakeHA(BASE))
    ft.run_cycle(t0)
    row = ft.run_cycle(t0 + 600)
    assert row["storage"]["heat_limits_source"] == "profile"
    hp_info = row["C"].get("hp") or {}
    if hp_info.get("phase") == "waiting_for_start":
        assert hp_info["min_heat_kw"] != config.HP_MIN_HEAT_KW               # C's start delay from the profile
    assert ft._min_heat_now(0.0, {}) == pytest.approx(hp.heat_limits([0.0])["min_kw"][0])
    assert len(row["storage"]["min_heat_kw_h"]) == 24 and row["storage"]["min_heat_kw_h"][0] > 1.5
    config.set_option("storage_heat_limits_from_profile", False)
    row = ft.run_cycle(t0 + 1200)
    assert row["storage"]["heat_limits_source"] == "option"
