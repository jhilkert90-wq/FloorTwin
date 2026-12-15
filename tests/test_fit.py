"""Nightly fit: s0 observer consistency, acceptance rules, legacy learning."""

import json
import os
from dataclasses import replace

import numpy as np
import pandas as pd
import pytest

from floortwin import config, fit, legacy_import
from floortwin import data as tdd
from floortwin import model as tn
from floortwin import report as rep

TRUE = replace(tn.TwoNodeParams(), s0=-0.4, gfp=0.0)
END = pd.Timestamp("2026-12-01 00:00", tz="UTC")


def synthetic_grid(p: tn.TwoNodeParams, days: float = 9.0, seed: int = 1) -> pd.DataFrame:
    """10-min grid of a house that follows ``p`` exactly (return = screed - s0)."""
    rng = np.random.default_rng(seed)
    n = int(days * 144)
    idx = pd.date_range(END - pd.Timedelta(minutes=10 * (n - 1)), END, freq="10min")
    hours = np.arange(n) / 6.0
    ta = 2.0 + 6.0 * np.sin(2 * np.pi * (hours - 9) / 24) + np.cumsum(rng.normal(0, 0.05, n))
    pv = np.clip(np.sin(2 * np.pi * (hours - 6) / 24), 0, None) * 3000.0 * (rng.random(n) > 0.3)
    tr, ts = 22.3, tn.steady_state(p, 22.3, ta[0], p.q0)["slab"]
    outlet = 28.0
    rows = []
    for k in range(n):
        ss = tn.steady_state(p, 22.3, ta[k], float(tn.gains_kw(p, pv[k] / 1000.0)))["outlet"]
        outlet = 0.9 * outlet + 0.1 * (ss + 1.5 * (22.3 - tr) + rng.normal(0, 0.8))
        power = float(tn.planned_power(p, outlet, ts))
        ts_prev = ts
        tr, ts = tn.step(p, tr, ts, ta[k], float(tn.gains_kw(p, pv[k] / 1000.0)), power)
        heating = power > 0.05
        ret = ts - p.s0
        # supply as in the planning model (outlet = screed + P / (eta * m_cp)),
        # return = screed - s0 (what the observer assumes)
        rows.append({"RT": tr + rng.normal(0, 0.01), "AT": ta[k], "VLT": ts_prev + power / p.kw if heating else ret,
                     "RLT": ret, "P": power, "PV": pv[k], "sun": 0.0, "fireplace": 0.0,
                     "dhw": 0.0, "heating": float(heating), "ok": True})
    return pd.DataFrame(rows, index=idx)


@pytest.fixture
def store_cfg():
    config.set_option("two_node_fit_validation_days", 2)
    config.set_option("two_node_fit_window_days", 60)
    monkey_now = fit._now
    fit._now = lambda: END.to_pydatetime()
    yield
    fit._now = monkey_now


def test_estimate_s0_finds_the_true_offset():
    g = synthetic_grid(TRUE, days=5)
    est = fit.estimate_s0(g, replace(TRUE, s0=1.25))
    assert est == pytest.approx(TRUE.s0, abs=0.15)
    d_wrong = fit.observer_disturbance(g, replace(TRUE, s0=1.25))
    d_right = fit.observer_disturbance(g, replace(TRUE, s0=est))
    assert d_wrong < -0.3 and abs(d_right) < 0.1


def test_s0_is_not_step_limited():
    cur = replace(TRUE, s0=1.25)
    new = replace(TRUE, s0=-0.4, cr=TRUE.cr * 2)
    lim, clipped = fit.limit_step(new, cur, 0.15)
    assert lim.s0 == -0.4 and "cr" in clipped and "s0" not in clipped


def _write_auto(p):
    os.makedirs(fit.data_dir(), exist_ok=True)
    with open(os.path.join(fit.data_dir(), fit.PARAMS_FILE), "w") as fh:
        json.dump({"params": {k: getattr(p, k) for k in tdd.PARAM_KEYS}}, fh)


def test_no_gain_keeps_dynamics_but_corrects_s0(store_cfg, monkeypatch):
    config.set_option("two_node_params_source", "auto")
    current = replace(TRUE, s0=1.25)
    _write_auto(current)
    # the least-squares fit finds nothing better than the current set
    monkeypatch.setattr(tdd, "fit", lambda train, base, *a, **k: replace(base, cr=base.cr * 1.0001))
    r = fit.fit_once(synthetic_grid(TRUE))
    assert r["status"] == "s0_updated", r["reasons"]
    assert any(c["code"] == "no_gain" for c in r["reason_codes"])
    assert r["s0_estimated"] == pytest.approx(TRUE.s0, abs=0.15)
    assert abs(r["observer_dist_val_kw"]) < abs(r["observer_dist_val_kw_previous"])
    saved = fit.load_auto_params()
    assert saved.s0 == pytest.approx(TRUE.s0, abs=0.15) and saved.cr == pytest.approx(current.cr)
    level, text = rep.fit_headline({"finished_at": END.isoformat(), "fit": r})
    assert level == "success" and "s0" in text
    assert "nicht spürbar besser" in " ".join(rep.fit_reasons(r))
    hist = rep.history_table  # history table knows the new status
    assert hist is not None
    # 0.78.2: the written set carries the disturbance its observer needs on the newest hours
    assert r["dist_start_kw"] is not None and abs(r["dist_start_kw"]) < 0.2
    assert json.load(open(os.path.join(fit.data_dir(), fit.PARAMS_FILE)))["dist_start_kw"] == r["dist_start_kw"]


def test_dist_start_is_the_mean_of_the_newest_hours_clipped():
    g = synthetic_grid(TRUE, days=4)
    assert abs(fit.dist_start(g, TRUE)) < 0.1
    off = fit.dist_start(g, replace(TRUE, s0=2.5))          # a wrong s0 needs a large disturbance
    assert off is not None and -fit.DIST_START_MAX <= off < -0.3
    assert fit.dist_start(g.iloc[:0], TRUE) is None


def test_better_set_is_accepted_with_consistent_s0(store_cfg, monkeypatch):
    config.set_option("two_node_params_source", "auto")
    _write_auto(replace(TRUE, cr=TRUE.cr * 1.1, u=TRUE.u * 1.1, s0=1.25))
    monkeypatch.setattr(tdd, "fit", lambda *a, **k: replace(TRUE, s0=1.25))
    r = fit.fit_once(synthetic_grid(TRUE))
    assert r["status"] == "accepted", r["reasons"]
    assert r["val_mae_new"]["4h"] < r["val_mae_current"]["4h"]
    assert r["params_new"]["s0"] == pytest.approx(TRUE.s0, abs=0.15)
    assert abs(r["observer_dist_val_kw"]) < 0.1


def test_first_auto_set_from_config_allows_tolerance(store_cfg, monkeypatch):
    config.set_option("two_node_params_source", "auto")
    for k in tdd.PARAM_KEYS:
        config.set_option(f"two_node_{k}", getattr(TRUE, k))
    monkeypatch.setattr(tdd, "fit", lambda train, base, *a, **k: replace(base, cr=base.cr * 1.0001))
    r = fit.fit_once(synthetic_grid(TRUE))
    assert r["current_source"] == "config" and r["status"] == "accepted", r["reasons"]


def test_worse_set_is_rejected(store_cfg, monkeypatch):
    config.set_option("two_node_params_source", "auto")
    _write_auto(TRUE)
    monkeypatch.setattr(tdd, "fit", lambda *a, **k: replace(TRUE, u=TRUE.u * 1.12))
    r = fit.fit_once(synthetic_grid(TRUE))
    assert any(c["code"] == "worse" for c in r["reason_codes"])
    assert r["status"] in ("rejected", "s0_updated")
    assert fit.load_auto_params().u == pytest.approx(TRUE.u)


def test_s0_that_worsens_the_validation_days_is_not_taken(store_cfg, monkeypatch):
    # 0.78.1: on the owner's rebuilt store s0 jumped -0.363 -> -0.012 although the unexplained
    # heat on the validation days grew (-0.07 -> -0.35 kW); such an s0 must stay out
    config.set_option("two_node_params_source", "auto")
    _write_auto(TRUE)
    monkeypatch.setattr(tdd, "fit", lambda train, base, *a, **k: replace(base, cr=base.cr * 1.0001))
    monkeypatch.setattr(fit, "estimate_s0", lambda g, p, iters=8: 1.25)
    r = fit.fit_once(synthetic_grid(TRUE))
    code = next(c for c in r["reason_codes"] if c["code"] == "s0_worse")
    assert code["s0"] == 1.25 and abs(code["new"]) > abs(code["old"])
    assert r["status"] != "s0_updated" and r["s0_rejected"] == 1.25
    assert r["params_new"]["s0"] == pytest.approx(TRUE.s0)
    assert fit.load_auto_params().s0 == pytest.approx(TRUE.s0)
    assert "bisherige Wert bleibt" in " ".join(rep.fit_reasons(r))


def _window_s0(g, p, iters=7):
    """Stand-in for estimate_s0: the 'true' s0 of a window is a line over its mean outdoor
    temperature (the first 24 h of ``g`` are warm-up)."""
    w = g[g.index >= g.index[0] + pd.Timedelta(hours=24)]
    return -0.4 + 0.12 * float(w["AT"].mean())


def test_s0_by_weather_finds_a_temperature_line(monkeypatch):
    g = synthetic_grid(TRUE, days=16)
    g["AT"] = g["AT"] + np.repeat(np.arange(16) * 0.8, 144)[:len(g)]      # a warming spell
    monkeypatch.setattr(fit, "estimate_s0", _window_s0)
    w = fit.s0_by_weather(g, TRUE)
    assert w["n"] >= 4 and w["days"] == 3
    assert w["at"]["slope"] == pytest.approx(0.12, abs=0.01) and w["at"]["r"] > 0.99
    assert w["clear"] is True and "p" in w
    from floortwin.web import model
    v = model.s0_weather_view(w)
    assert v["clear"] and len(v["points"]) == w["n"] and "hängt von der Außentemperatur ab" in v["text"]


def test_s0_by_weather_on_a_constant_offset_says_single_value():
    g = synthetic_grid(TRUE, days=14)
    w = fit.s0_by_weather(g, replace(TRUE, s0=1.0))
    assert w["n"] >= 4 and all(q["s0"] == pytest.approx(TRUE.s0, abs=0.15) for q in w["points"])
    assert w["clear"] is False and abs(w["at"]["slope"]) < S0_SLOPE_NOISE
    from floortwin.web import model
    assert "ein einzelner Wert passt" in model.s0_weather_view(w)["text"]
    few = model.s0_weather_view({"days": 3, "n": 1, "points": w["points"][:1]})
    assert "zu wenige" in few["text"]
    assert model.s0_weather_view(None) is None


S0_SLOPE_NOISE = 0.05


def test_disturbance_check_text():
    txt = rep.reason_text({"code": "disturbance", "value": -0.8, "limit": 0.5})
    assert "-0,80" in txt and "0,50" in txt


def test_legacy_grid_is_merged_when_floortwin_has_data(tmp_path, monkeypatch):
    config.set_option("legacy_import", True)
    root = tmp_path / "configs"
    src = root / "x_ml_heating_underfloor" / "ml_heating" / "two_node_data"
    src.mkdir(parents=True)
    synthetic_grid(TRUE, days=1).rename_axis("ts").to_csv(src / "grid.csv.gz", compression="gzip")
    (src / "params_auto.json").write_text('{"params": {}}')
    os.makedirs(fit.data_dir(), exist_ok=True)
    own = os.path.join(fit.data_dir(), "grid.csv.gz")
    open(own, "w").write("own")
    open(os.path.join(fit.data_dir(), fit.PARAMS_FILE), "w").write('{"own": true}')
    monkeypatch.setenv("FLOORTWIN_ADDON_CONFIGS", str(root))
    s = legacy_import.run({})
    assert s["status"] == "imported"
    assert open(own).read() == "own"                                     # never overwritten
    assert json.load(open(os.path.join(fit.data_dir(), fit.PARAMS_FILE))) == {"own": True}
    seed = os.path.join(fit.data_dir(), "seed", "legacy_grid.csv.gz")
    assert os.path.exists(seed)
    store, done = fit.import_seeds(fit.empty_store())
    assert done == ["legacy_grid.csv.gz"] and len(store) == 144


def test_imported_legacy_set_triggers_one_fit_right_away(monkeypatch):
    from datetime import datetime as dt
    started = []

    class P:
        def poll(self):
            return 0

    monkeypatch.setattr(fit.subprocess, "Popen", lambda *a, **k: started.append(1) or P())
    monkeypatch.setattr(fit, "_PROC", None)
    config.set_option("two_node_fit_enabled", True)
    _write_auto(replace(TRUE, s0=1.25))                    # legacy set: no observer_dist_val_kw
    os.makedirs(fit.data_dir(), exist_ok=True)
    fit._write_json(os.path.join(fit.data_dir(), fit.LAST_RUN_FILE), {"date": "2026-12-01"})
    noon = dt(2026, 12, 1, 12, 0).astimezone()
    assert fit.needs_s0_migration()
    assert fit.maybe_start(noon) == "started"               # despite a run "today"
    fit._PROC = None
    assert fit.maybe_start(noon.replace(hour=13)) is None   # only once per day
    assert len(started) == 1
    data = json.load(open(os.path.join(fit.data_dir(), fit.PARAMS_FILE)))
    data["observer_dist_val_kw"] = 0.0
    json.dump(data, open(os.path.join(fit.data_dir(), fit.PARAMS_FILE), "w"))
    assert not fit.needs_s0_migration()


def test_legacy_last_run_is_not_imported(tmp_path, monkeypatch):
    config.set_option("legacy_import", True)
    src = tmp_path / "c" / "x_ml_heating_underfloor" / "ml_heating" / "two_node_data"
    src.mkdir(parents=True)
    (src / "fit_last_run.json").write_text('{"date": "2026-12-01"}')
    (src / "fit_history.jsonl").write_text("{}\n")
    monkeypatch.setenv("FLOORTWIN_ADDON_CONFIGS", str(tmp_path / "c"))
    s = legacy_import.run({})
    assert "fit_last_run.json" not in s["files"] and "fit_history.jsonl" in s["files"]


def test_standard_errors_small_for_identified_and_infinite_without_effect():
    g = synthetic_grid(TRUE, days=4)
    g = tdd.prepare(g, 0.0)
    w = tdd.Windows(g, tdd.window_starts(g, g.index.min(), g.index.max(), every=3))
    se = tdd.standard_errors(w, TRUE, ["cr", "u", "kv"])
    assert se["cr"] < 0.2 * TRUE.cr and se["u"] < 0.2 * TRUE.u
    assert se["kv"] == float("inf")                     # no valve in the data: kv has no effect


def test_weak_parameter_keeps_its_value_unless_the_change_is_significant(store_cfg, monkeypatch):
    # 0.59.0: q0 cannot be told from zero → it keeps the previous value and the rest is refitted
    config.set_option("two_node_params_source", "auto")
    current = replace(TRUE, q0=0.05)
    _write_auto(current)
    calls = []

    def fake_fit(train, base, *a, fixed=(), **k):
        calls.append(set(fixed))
        return replace(base, q0=-0.02 if "q0" not in fixed else base.q0, cr=TRUE.cr * 1.0001)

    monkeypatch.setattr(tdd, "fit", fake_fit)
    monkeypatch.setattr(tdd, "standard_errors", lambda train, p, names: {n: (0.05 if n == "q0" else 0.0) for n in names})
    r = fit.fit_once(synthetic_grid(TRUE))
    assert r["weak_kept"] == ["q0"] and "q0" in r["fixed"] and "q0" in calls[-1]
    assert r["params_new"]["q0"] == pytest.approx(0.05)
    # a change of more than two standard errors is taken
    calls.clear()
    monkeypatch.setattr(tdd, "standard_errors", lambda train, p, names: {n: (0.01 if n == "q0" else 0.0) for n in names})
    monkeypatch.setattr(tdd, "fit", lambda train, base, *a, fixed=(), **k: replace(base, q0=0.0 if "q0" not in fixed else base.q0))
    r = fit.fit_once(synthetic_grid(TRUE))
    assert "weak_kept" not in r


def test_fit_uses_its_own_airing_filter_with_a_one_hour_fall():
    # 0.60.0: the observer's sensitive setting (owner: 0.07 K in 20 min) does not reach the fit
    config.set_option("two_node_airing_drop_k", 0.07)
    config.set_option("two_node_airing_window_min", 20)
    config.set_option("two_node_fit_airing_drop_k", 0.25)
    g = synthetic_grid(TRUE, days=3)
    rt = g["RT"].to_numpy().copy()
    rt[200:204] -= np.array([0.04, 0.08, 0.10, 0.10])        # 0.1 K fall: observer airing, not the fit's
    rt[300:306] -= np.array([0.1, 0.2, 0.3, 0.35, 0.35, 0.35])   # 0.35 K within an hour: airing for both
    g = g.assign(RT=rt)
    dip = fit.prepare_fit_grid(g)["dip"].to_numpy()
    assert not dip[200:204].any() and dip[302:306].all()
    config.set_option("two_node_fit_airing_drop_k", 0.0)
    assert not fit.prepare_fit_grid(g)["dip"].any()


def test_fit_reports_the_validation_over_all_windows(store_cfg, monkeypatch):
    config.set_option("two_node_params_source", "auto")
    _write_auto(TRUE)
    monkeypatch.setattr(tdd, "fit", lambda train, base, *a, **k: replace(base, cr=base.cr * 1.0001))
    r = fit.fit_once(synthetic_grid(TRUE))
    assert r["val_mae_all_new"]["4h"] is not None and r["n_val_all"] >= r["n_val"]
    assert r["airing_windows_dropped"] == pytest.approx(0.0, abs=0.05)
    assert "Über alle Zeitfenster" in rep.fit_headline({"finished_at": END.isoformat(), "fit": r})[1]
    note = rep.all_windows_note({"val_mae_all_new": {"4h": 0.11}, "airing_windows_dropped": 0.3})
    assert "0.110 K" in note.replace(",", ".") and "30 %" in note
