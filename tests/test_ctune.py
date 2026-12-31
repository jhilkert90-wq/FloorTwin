"""0.124.0: controller C tunes itself, and the switch between storage plan and controller C."""

import json
from dataclasses import replace

import numpy as np
import pandas as pd
import pytest

from floortwin import config, controller, ctune, development, fit, hpsim, loadforecast, stats
from floortwin import model as tn
from floortwin.web import server, settings

P = tn.TwoNodeParams(kv=0.0)


@pytest.fixture(autouse=True)
def folder(monkeypatch, tmp_path):
    path = tmp_path / "options.json"
    monkeypatch.setattr(config, "OPTIONS_FILE", str(path))
    monkeypatch.delenv("SUPERVISOR_TOKEN", raising=False)
    path.write_text(json.dumps({"data_dir": str(tmp_path)}))
    config.load(str(path))
    yield path
    config.load(str(tmp_path / "missing.json"))


def _store(days=30, heating=1.0):
    """A house heated around 22 °C in changing weather."""
    n = days * 144
    idx = pd.date_range("2026-12-01", periods=n, freq="10min", tz="UTC")
    h = np.arange(n) / 6.0
    ta = 2.0 + 4.0 * np.sin(2 * np.pi * h / 24.0) + 4.0 * np.sin(2 * np.pi * h / 130.0)
    pv = np.maximum(0.0, np.sin(2 * np.pi * (h - 7.0) / 24.0)) * 2.0
    gain = np.asarray(tn.gains_kw(P, pv), dtype=float) + 0.3 * np.sin(2 * np.pi * h / 31.0)
    power = np.clip(P.u * (22.0 - ta) - gain, 0.0, 6.0)
    room, screed = tn.simulate(P, 22.0, 24.0, ta, gain, power=power)
    return pd.DataFrame({"RT": room, "AT": ta, "VLT": screed + power, "RLT": screed - P.s0, "P": power, "PV": pv * 1000.0,
                         "sun": 0.0, "fireplace": 0.0, "dhw": 0.0, "heating": heating, "ok": True, "valve": 0.0,
                         "wind": np.nan}, index=idx)


def _write(values, options=None):
    path = fit._path(ctune.FILE)
    import os
    os.makedirs(os.path.dirname(path), exist_ok=True)
    fit._write_json(path, {"status": "ok", "values": values, "options": options or [2.0, 12.0, 2.5]})


# ------------------------------------------------------------------ values in force
def test_the_tuned_values_count_only_with_the_option_and_for_their_options():
    _write([3.0, 24.0, 4.0])
    assert ctune.gains() == (2.0, 12.0, 2.5) and stats.ff_hours() == 5
    config.set_option("cascade_autotune", True)
    assert ctune.gains() == (3.0, 24.0, 4.0) and stats.ff_hours() == 8
    config.set_option("cascade_kp", 1.5)                           # changed by hand: the old result is void
    assert ctune.gains() == (1.5, 12.0, 2.5)


def test_the_control_and_the_forecast_use_them():
    def heat():
        c = controller.cascade(P, {}, 0.0, 21.9, 22.0, 24.0, 0.0, 0.0)
        return c["power_kw"], loadforecast.simulate_heat(P, 21.9, 24.0, np.zeros(30), np.zeros(30), 22.0).sum()
    before = heat()
    _write([4.0, 24.0, 1.5])
    assert heat() == before
    config.set_option("cascade_autotune", True)
    after = heat()
    assert after[0] > before[0] and after[1] != before[1]


def test_another_integral_time_keeps_the_integral_part():
    st = {}
    for k in range(20):
        c = controller.cascade(P, st, k * 600.0, 21.95, 22.0, 25.5, 0.0, 0.0, values=(2.0, 12.0, 2.5))
    later = controller.cascade(P, st, 19 * 600.0, 21.95, 22.0, 25.5, 0.0, 0.0, values=(2.0, 24.0, 2.5))
    assert c["i_part"] > 0 and later["i_part"] == pytest.approx(c["i_part"], abs=0.002)


# ------------------------------------------------------------------ the emulator
def test_the_heat_pump_starts_and_stops_with_the_degree_minutes():
    hp = hpsim.HeatPump(25.0, running=False)
    assert hp.minutes(10, 30.0, 25.0, 1.0, 2.0, 6.0, 6.0) == 0.0 and not hp.running     # −5 a minute: 40 minutes
    hp.minutes(40, 30.0, 25.0, 1.0, 2.0, 6.0, 6.0)
    assert hp.running and hp.starts == 1
    q = hp.minutes(60, hp.supply + 5.0, 25.0, 1.0, 2.0, 6.0, 3.0)
    assert 2.0 <= q <= 3.0                                                              # the frequency limit
    gm = hp.gm
    assert hp.minutes(10, 20.0, 25.0, 1.0, 2.0, 6.0, 6.0, blocked=True) == 0.0 and hp.gm == gm    # hot water
    hp.minutes(120, 18.0, 25.0, 1.0, 2.0, 6.0, 0.0)
    assert not hp.running and hp.starts == 1


# ------------------------------------------------------------------ the replay and the choice
def test_the_replay_holds_the_target_and_a_nervous_setting_costs_more():
    d = ctune.prepare(_store(10), P)
    good, nervous = (ctune.simulate(d, P, v) for v in ((2.0, 12.0, 2.5), (8.0, 0.0, 0.5)))
    assert np.abs(good["room"][288:] - d.target).mean() < 0.2
    assert np.nanmean(ctune.costs(d, [good])["cost"]) < np.nanmean(ctune.costs(d, [nervous])["cost"])


def test_unexplained_heat_reaches_the_room_but_not_the_controller():
    s = _store(6)
    d = ctune.prepare(s, P)
    assert np.std(d.true - d.known) > 0.1 and len(d.ta) == len(s)
    s.iloc[300:400, s.columns.get_loc("fireplace")] = 1.0
    s.iloc[500:520, s.columns.get_loc("RT")] = np.nan
    d = ctune.prepare(s, P)
    assert not d.count[300:400].any() and not d.count[500:520].any() and np.isfinite(d.true).all()


@pytest.fixture
def small(monkeypatch):
    monkeypatch.setattr(ctune, "KPS", (2.0,))
    monkeypatch.setattr(ctune, "TIS", (12.0,))
    monkeypatch.setattr(ctune, "SLABS", (2.5, 4.0))
    monkeypatch.setattr(ctune, "PLANTS", (1.0,))
    monkeypatch.setattr(fit, "load_auto_params", lambda: P)


def _night(store, days=0):
    return ctune.nightly(store, now=store.index[-1] + pd.Timedelta(days=days))


def test_bad_values_are_replaced_and_good_ones_stay(small):
    store = _store()
    for k, v in (("cascade_kp", 8.0), ("cascade_ti_hours", 0.0), ("cascade_slab_hours", 0.5)):
        config.set_option(k, v)
    first = _night(store)
    assert first["why"] == "ok" and first["values"] in ([2.0, 12.0, 2.5], [2.0, 12.0, 4.0])
    assert ctune.gains() == (8.0, 0.0, 0.5)                         # still off
    assert "Vorschlag" in development.ctune_results()["text"]
    config.set_option("cascade_autotune", True)
    assert list(ctune.gains()) == first["values"]
    assert "übernommen" in development.ctune_results()["text"]
    again = _night(store, days=1)                                   # within the week: nothing computed
    assert again["at"] == first["at"]
    config.set_option("cascade_kp", 2.0)
    config.set_option("cascade_ti_hours", 12.0)
    config.set_option("cascade_slab_hours", first["values"][2])     # by hand: computed at once, nothing better
    second = _night(store, days=1)
    assert second["why"] == "same" and second["values"] is None and ctune.gains()[0] == 2.0


def test_the_tuned_values_stay_when_nothing_better_is_found(small, monkeypatch):
    store = _store()
    _write([2.0, 12.0, 4.0])
    monkeypatch.setattr(ctune, "choose", lambda d, p, cur, cop=None: {"status": "ok", "why": "small", "best": {"values": [9, 9, 9]}, "seen": cur})
    out = _night(store)
    assert out["seen"] == (2.0, 12.0, 4.0) and out["values"] == [2.0, 12.0, 4.0]


def test_too_few_heating_days_decide_nothing(small):
    assert _night(_store(5))["status"] == "few_data"
    assert _night(_store(30, heating=0.0))["status"] == "few_data"
    assert "7" in development.ctune_results()["text"]


def test_a_week_is_enough_for_the_first_result(small):
    assert _night(_store(9))["status"] == "ok"


def test_switching_on_tunes_at_once(small, monkeypatch, tmp_path):
    """0.126.0 (owner): not only in the next night, and only once per setting."""
    from datetime import datetime
    started = []

    class Done:
        def poll(self):
            return 0
    monkeypatch.setattr(fit, "_spawn", lambda *a: started.append(a) or Done())
    monkeypatch.setattr(fit, "_CTUNE_TRIED", None)
    monkeypatch.setattr(fit, "_PROC", None)
    config.set_option("two_node_fit_enabled", True)
    before_night = datetime(2026, 12, 30, 1, 0).astimezone()
    assert fit.maybe_start(before_night) is None and started == []       # still off
    config.set_option("cascade_autotune", True)
    assert "erste Auswertung" in development.ctune_results()["text"]
    assert fit.maybe_start(before_night) == "controller_c" and fit.maybe_start(before_night) is None
    assert started == [("--controller-c",)]
    config.set_option("cascade_kp", 3.0)                                 # another start value: again
    assert fit.maybe_start(before_night) == "controller_c"
    store = _store()
    monkeypatch.setattr(fit, "load_store", lambda: store)
    monkeypatch.setattr(config, "load", lambda *a, **k: None)
    monkeypatch.setattr(fit, "_now", lambda *a: store.index[-1].to_pydatetime())
    assert fit.main(["--controller-c"]) == 0 and ctune.record()["options"][0] == 3.0 and not ctune.wanted()


def test_the_gain_needs_more_than_scatter():
    a = np.ones(28)
    gain, se = ctune._gain(a, a - 0.1)
    assert gain == pytest.approx(0.1) and se == pytest.approx(0.0, abs=1e-9)
    wild = a - np.random.default_rng(2).normal(0.02, 0.5, 28)
    gain, se = ctune._gain(a, wild)
    assert gain < ctune.GAIN_Z * se


def test_limits_and_season_are_optional():
    d = ctune.prepare(_store(3), replace(P, lag_h=8.0, uw=0.001))
    assert d is not None and (d.q_max > d.q_min).all()


# ------------------------------------------------------------------ who controls the heating
def test_switch_between_plan_and_controller_c(folder):
    v = settings.control_view()
    assert v["mode"] == "off" and [m["key"] for m in v["modes"]] == ["active", "shadow", "off"] and not v["sending"]
    assert "2,0" in v["values"]
    for mode in ("active", "shadow", "off"):
        assert settings.set_control({"mode": mode})["ok"]
        assert config.STORAGE_MODE == mode and settings.control_view()["mode"] == mode
        assert json.loads(folder.read_text())["storage_mode"] == mode
    for body in (None, {}, {"mode": "x"}, {"mode": ["off"]}):
        assert not settings.set_control(body)["ok"]
    _write([3.0, 24.0, 4.0])
    config.set_option("cascade_autotune", True)
    assert "3,0" in settings.control_view()["values"] and "selbst" in settings.control_view()["values"]


def test_the_page_has_the_switch():
    from fastapi.testclient import TestClient
    client = TestClient(server.create_app())
    assert client.get("/api/settings?lang=en").json()["control"]["modes"][0]["label"] == "Storage plan"
    assert client.post("/api/action/control_mode", json={"mode": "active"}).status_code == 403     # Home Assistant only


# ------------------------------------------------------------------ 0.133.0: with the electricity (cascade_cop)
CURVE = [(2.0, 0.2), (4.0, 0.3), (6.0, 0.5)]                       # up to kW net, kWh electricity per kWh more


@pytest.fixture
def curves(monkeypatch):
    """A net COP that falls from 5 to 3 with the heat, learned below 7 °C only."""
    from floortwin import planeval
    monkeypatch.setattr(planeval, "_limits", lambda temps: {"el_curve": [CURVE if t < 7.0 else None for t in temps]})


def test_electricity_follows_the_curve_and_the_stored_heat(curves):
    store = _store(12)
    d = ctune.prepare(store, P)
    assert d.curves is not None and all(d.curves)                    # warmer than learned: the nearest one
    n = len(d.ta)
    r = {"heat": np.full(n, 4.0), "room": np.full(n, 22.0), "screed": np.full(n, 24.0), "end": (22.0, 24.0)}
    assert ctune.electricity(d, P, r) == pytest.approx(24.0)
    warmer = dict(r, screed=np.linspace(24.0, 25.0, n), end=(22.0, 25.0))
    assert ctune.electricity(d, P, warmer).mean() < 24.0             # heat that stays in the screed is not wasted


def test_with_the_cop_the_values_save_electricity_and_take_precedence(small, curves):
    store = _store()
    first = _night(store)
    cop = first["cop"]
    assert cop["best"]["el_kwh"] <= cop["current"]["el_kwh"] and cop["best"]["off_k"] <= first["best"]["off_k"] + ctune.MAX_OFF_K + 1e-6
    rec = dict(ctune.record(), values=[3.0, 24.0, 4.0], cop=dict(cop, why="ok", values=[4.0, 24.0, 6.0]))
    fit._write_json(fit._path(ctune.FILE), rec)
    assert ctune.gains() == (2.0, 12.0, 2.5)                         # both off
    config.set_option("cascade_autotune", True)
    assert ctune.gains() == (3.0, 24.0, 4.0)
    assert "Vorschlag" in development.cop_results()["text"] and development.cop_results()["rows"][0][0] == "Strom am Tag"
    config.set_option("cascade_cop", True)
    assert ctune.gains() == (4.0, 24.0, 6.0) and "Strom" in settings.control_view()["values"]
    assert "übernommen" in development.cop_results()["text"]
    config.set_option("cascade_kp", 1.5)                             # by hand: both results are void
    assert ctune.gains() == (1.5, 12.0, 2.5) and ctune.wanted()


def test_without_a_learned_cop_the_usual_result_counts(small, monkeypatch):
    from floortwin import planeval
    monkeypatch.setattr(planeval, "_limits", lambda temps: {})
    config.set_option("cascade_cop", True)
    assert ctune.wanted()
    out = _night(_store())
    assert out["status"] == "ok" and out["cop"] is None and not ctune.wanted() and ctune.gains() == (2.0, 12.0, 2.5)
    assert "Noch keine" in development.cop_results()["text"]


def test_a_result_from_before_is_computed_again_when_the_cop_is_switched_on():
    _write([3.0, 24.0, 4.0])                                         # a record of 0.132: without "cop"
    config.set_option("cascade_autotune", True)
    assert not ctune.wanted()
    config.set_option("cascade_cop", True)
    assert ctune.wanted() and ctune.gains() == (3.0, 24.0, 4.0)
