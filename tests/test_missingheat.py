"""0.97.0: option to leave the disturbance out of the plan; missing heat is only logged."""

import json
from datetime import datetime, timedelta, timezone

import numpy as np
import pytest

from floortwin import config, controller, cycle, forecast, missingheat, storage
from floortwin import model as tn
from floortwin.observer import Measurement, Observer, active_params, disturbance_series

from .fake_ha import BASE, FakeHA

T0 = datetime(2026, 12, 16, 6, 0, tzinfo=timezone.utc).timestamp()
START = datetime(2026, 12, 1, tzinfo=timezone.utc)
M = Measurement(room=22.0, outdoor=0.0, outlet=30.0, inlet=27.0, power_kw=2.0, flow_lpm=15.0,
                pv_kw=0.0, sun=0.0, fireplace=0.0, dhw=False)


@pytest.fixture(autouse=True)
def clean(monkeypatch, tmp_path):
    from floortwin import fit
    monkeypatch.setattr(fit, "data_dir", lambda: str(tmp_path / "data"))
    missingheat.reset()
    yield
    missingheat.reset()


# ------------------------------------------------------------------ disturbance in the plan
def test_the_disturbance_is_left_out_only_without_carry():
    p, now = tn.TwoNodeParams(), START
    _, base = forecast.horizon_inputs(p, M, None, {}, 6, now=now)
    _, off = forecast.horizon_inputs(p, M, None, {}, 6, disturbance_kw=-0.8, disturbance_slow_kw=-0.5, now=now,
                                     carry=False)
    _, on = forecast.horizon_inputs(p, M, None, {}, 6, disturbance_kw=-0.8, disturbance_slow_kw=-0.5, now=now)
    assert off == pytest.approx(base)
    assert on - base == pytest.approx(disturbance_series(-0.8, -0.5, len(on)))       # unchanged since 0.41.3


def _gains(monkeypatch, mode):
    """The gains the plan, controller C and the comfort start get with a disturbance of −0.8 kW."""
    seen = {}
    config.set_option("disturbance_forecast", mode)
    config.set_option("storage_mode", "active")
    plan, casc, start = storage.plan, controller.cascade, cycle.FloorTwin._comfort_start

    def spy_plan(*a, **k):
        seen.setdefault("plan", np.array(k["gain"]))
        return plan(*a, **k)

    def spy_c(p, st, now, room, target, screed, ta_ff, gain_ff, **k):
        seen["C"] = gain_ff
        return casc(p, st, now, room, target, screed, ta_ff, gain_ff, **k)

    def spy_start(self, now, p, m, x, ta, gain, *a):
        seen["start"] = np.array(gain)
        return start(self, now, p, m, x, ta, gain, *a)
    monkeypatch.setattr(storage, "plan", spy_plan)
    monkeypatch.setattr(controller, "cascade", spy_c)
    monkeypatch.setattr(cycle.FloorTwin, "_comfort_start", spy_start)
    monkeypatch.setattr(cycle.FloorTwin, "_heat_path", lambda self, n, source, expected=None: np.full(n, 2.5))
    ft = cycle.FloorTwin(FakeHA(dict(BASE, **{"sensor.room": 22.3, "input_number.target": 22.3})))
    ft.observer.state.update(t=T0 - 600, x=[22.3, 24.5, -0.8], P=[[4e-4, 0, 0], [0, 0.05, 0], [0, 0, 1e-6]],
                             dist_slow=-0.8)
    ft.state["params_signature"] = None
    monkeypatch.setattr(ft.observer, "rebase", lambda *a, **k: False)        # keep the disturbance
    row = ft.run_cycle(T0)
    monkeypatch.setattr(storage, "plan", plan)
    monkeypatch.setattr(controller, "cascade", casc)
    monkeypatch.setattr(cycle.FloorTwin, "_comfort_start", start)
    return seen, row


def test_the_default_keeps_the_disturbance_in_the_plan():
    assert config.DEFAULTS["disturbance_forecast"] == "fade" and forecast.carry_in_plan()
    config.set_option("disturbance_forecast", "off")
    assert not forecast.carry_in_plan()


def test_with_off_only_the_plan_forgets_the_disturbance(monkeypatch):
    off, row_off = _gains(monkeypatch, "off")
    fade, row_fade = _gains(monkeypatch, "fade")
    diff = off["plan"] - fade["plan"]
    assert diff.min() > 0.5                                     # the plan no longer counts the loss
    assert off["C"] == pytest.approx(fade["C"])                  # controller C still does
    assert off["start"] == pytest.approx(fade["start"])          # and so does the safety net
    assert fade["start"] == pytest.approx(fade["plan"])
    assert row_off["state"]["dist_kw"] == pytest.approx(row_fade["state"]["dist_kw"])
    # with the same heat path, the prediction along the plan leaves the loss out as well
    assert row_off["C"]["source"] == row_fade["C"]["source"] == "storage"
    assert row_off["pred"]["8"] > row_fade["pred"]["8"] + 0.1


# ------------------------------------------------------------------ missing heat (logged only)
def _house_log(path, days=9, lack_kw=0.3, known_kw=None, with_missing=True):
    """The observer's log of a house whose screed gets ``lack_kw`` more than the heat meter shows."""
    p = active_params()[0]
    o = Observer()
    ss = tn.steady_state(p, 22.0, 0.0, p.q0)
    tr, ts, t, rows = 22.0, float(ss["slab"]), START, []
    while t < START + timedelta(days=days):
        ta = 2.0 * np.sin(2 * np.pi * t.hour / 24.0)
        power = max(0.5, float(p.u * (tr - ta) - p.q0 - lack_kw + 1.0 * (22.0 - tr)))
        m = Measurement(room=round(tr, 2), outdoor=ta, outlet=ts - p.s0 + 3.0, inlet=ts - p.s0, power_kw=power,
                        flow_lpm=15.0, pv_kw=0.0, sun=0.0, fireplace=0.0, dhw=False)
        prev = rows[-1]["_power"] if rows else None
        info = o.observe(t.timestamp(), m, p, prev)
        x = o.x
        row = {"ts": t.isoformat(), "meas": m.as_log(), "observer": info, "_power": power,
               "energy": {"heat_kwh": (prev or 0.0) / 6.0, "hours": 1 / 6} if prev is not None else {},
               "state": {"room": x[0], "screed": x[1], "dist_kw": x[2], "dist_slow_kw": o.slow_dist}}
        if with_missing and t >= START + timedelta(days=2):
            row["missing_heat_kw"] = known_kw
        rows.append(row)
        tr, ts = (float(v) for v in tn.step(p, tr, ts, ta, p.q0, power + lack_kw))
        t += timedelta(minutes=10)
    path.write_text("\n".join(json.dumps(r) for r in rows) + "\n")
    return t.timestamp()


def test_missing_heat_is_learned_and_checked_with_measured_inputs(tmp_path):
    log = tmp_path / "cycles.jsonl"
    now = _house_log(log, known_kw=0.3)
    res = missingheat.maybe_learn(str(log), now)
    assert res["kw"] == pytest.approx(0.3, abs=0.08)
    far = res["eval"]["leads"]["24"]
    assert far["mae_corr"] < 0.5 * far["mae"] and far["bias"] > 0.05            # without it: room warmer than expected
    assert far["best_share"] == pytest.approx(1.0, abs=0.2)
    assert res["better"] is True
    assert missingheat.maybe_learn(str(log), now) is None                       # once a day
    missingheat.reset()
    assert missingheat.current_kw() == res["kw"]                                # saved


def test_a_wrong_correction_is_called_not_better(tmp_path):
    log = tmp_path / "cycles.jsonl"
    now = _house_log(log, lack_kw=0.0, known_kw=0.5)
    res = missingheat.maybe_learn(str(log), now)
    assert abs(res["kw"]) < 0.05 and res["better"] is False


def test_too_little_data(tmp_path):
    log = tmp_path / "cycles.jsonl"
    now = _house_log(log, days=1, known_kw=None)
    res = missingheat.maybe_learn(str(log), now)
    assert res["kw"] is None and res["better"] is None and missingheat.current_kw() is None
    assert missingheat.maybe_learn(str(tmp_path / "none.jsonl"), now, force=True)["kw"] is None


def test_no_corrections_right_after_a_restart_or_new_parameters():
    p, o = tn.TwoNodeParams(), Observer()
    t = START.timestamp()
    o.observe(t, M, p)
    assert o.observe(t + 600, M, p, 2.0)["corr_screed_kw"] is None
    for k in range(2, 21):
        info = o.observe(t + 600 * k, M, p, 2.0)
    assert info["corr_screed_kw"] is not None and info["corr_h"] == pytest.approx(1 / 6, abs=1e-3)
    o.rebase("parameter set changed")
    assert o.observe(t + 600 * 21, M, p, 2.0)["corr_screed_kw"] is None


def test_the_learned_value_changes_nothing_but_the_log(monkeypatch, tmp_path):
    def run(kw):
        missingheat._CACHE.clear()
        missingheat._CACHE.update(kw=kw, day="2099-01-01")
        monkeypatch.setattr(missingheat, "maybe_learn", lambda *a, **k: None)
        config.set_option("storage_mode", "active")
        config.set_option("data_dir", str(tmp_path / str(kw)))                   # no state of the other run
        ft = cycle.FloorTwin(FakeHA(dict(BASE)))
        ft.run_cycle(T0)
        return ft.run_cycle(T0 + 600)
    a, b = run(None), run(0.5)
    assert a.pop("missing_heat_kw") is None and b.pop("missing_heat_kw") == 0.5
    for r in (a, b):
        r["storage"].pop("solve_ms")
    assert a["C"] == b["C"] and a["storage"] == b["storage"] and a.get("pred") == b.get("pred")
    assert a["load_forecast"] == b["load_forecast"] and a["state"] == b["state"]


def test_the_fit_page_line():
    from floortwin.web import model as wm
    assert wm.missing_heat_view() is None
    missingheat._CACHE.update(day="2026-12-22", kw=None, hours=20.0)
    assert "zu wenig Daten" in wm.missing_heat_view()["text"]
    missingheat._CACHE.update(kw=0.248, better=None, eval={"leads": {}})
    text = wm.missing_heat_view()["text"]
    assert "+0,25 kW" in text and "5 Tagen" in text
    lead = {"mae": 0.13, "mae_corr": 0.11}
    missingheat._CACHE.update(better=True, eval={"leads": {"12": lead, "24": lead}})
    assert "0,13 / 0,13 K" in wm.missing_heat_view()["text"] and "genauer" in wm.missing_heat_view()["text"]
    missingheat._CACHE.update(better=False)
    assert "öfter deutlich kälter" in wm.missing_heat_view()["text"]          # smaller error, colder worst cases
    lead["mae_corr"] = 0.14
    assert "nicht zuverlässig" in wm.missing_heat_view()["text"]


# ------------------------------------------------------------------ in the plan (0.121.0, under trial)
def _learned(on=True, kw=0.5, **state):
    config.set_option("two_node_missing_heat", on)
    missingheat._CACHE.clear()
    missingheat._CACHE.update(kw=kw, day="2099-01-01", hours=150.0, **state)


def test_the_plan_counts_the_missing_heat_only_when_it_may():
    _learned(on=False)
    assert missingheat.in_plan() is None                          # off by default
    _learned()
    assert missingheat.in_plan() == 0.5                           # the daily check has not judged yet
    _learned(better=False)
    assert missingheat.in_plan() is None
    _learned(kw=None)
    assert missingheat.in_plan() is None
    _learned()
    config.set_option("disturbance_forecast", "off")
    assert missingheat.in_plan() is None


def test_missing_heat_arrives_like_heat_in_the_screed():
    p, n = tn.TwoNodeParams(), 144
    ta, none = np.zeros(n), np.zeros(n)
    screed = tn.simulate(p, 22.0, 24.0, ta, none, power=np.full(n, 2.5))[0]
    room = tn.simulate(p, 22.0, 24.0, ta, missingheat.room_steps(p, 0.5, n), power=np.full(n, 2.0))[0]
    assert np.abs(screed - room).max() < 0.03 and room[-1] > 22.0 - 5.0


def test_with_the_option_only_the_plan_changes(monkeypatch):
    monkeypatch.setattr(missingheat, "maybe_learn", lambda *a, **k: None)
    _learned(on=False)
    before, row0 = _gains(monkeypatch, "fade")
    _learned()
    after, row1 = _gains(monkeypatch, "fade")
    p = active_params()[0]
    n = len(before["plan"])
    expected = before["plan"] - disturbance_series(-0.8, -0.8, n) + missingheat.room_steps(p, 0.5, n)
    assert after["plan"] == pytest.approx(expected, abs=0.02)
    assert after["C"] == pytest.approx(before["C"]) and after["start"] == pytest.approx(before["start"])
    assert row0["storage"]["missing_heat_kw"] is None and row1["storage"]["missing_heat_kw"] == 0.5
    assert row1["storage"]["unexplained_kwh"] > 0 > row0["storage"]["unexplained_kwh"]
    assert row1["pred"]["8"] > row0["pred"]["8"] + 0.1             # the prediction along the plan as well


def test_results_on_the_trial_page():
    from floortwin import development
    from floortwin.web import model as wm
    missingheat._CACHE.clear()
    assert development.missing_results() is None
    lead = {"mae": 0.16, "mae_corr": 0.14}
    _learned(eval={"leads": {"6": lead, "12": lead, "24": lead}, "days": 3})
    r = development.missing_results()
    assert "+0,50 kW" in r["text"] and "rechnet damit" in r["text"] and "3 von 5" in r["text"]
    assert r["rows"][2] == ["nach 24 h", "0,16 K", "0,14 K"] and wm.missing_heat_view()["used"]
    _learned(better=False)
    assert "nutzt den Wert nicht" in development.missing_results()["text"] and not wm.missing_heat_view()["used"]
