"""0.105.0, under trial: yearly course of the sun heat per kW PV (``sun_season``)."""
import json
import pathlib
import re
from dataclasses import replace

import numpy as np
import pandas as pd
import pytest

from floortwin import config, cycle, development, fit, location, rooms, solar, sunseason
from floortwin import data as tdd
from floortwin import model as tn

from .fake_ha import BASE, FakeHA
from .test_fit import synthetic_grid

APP = pathlib.Path(config.__file__).parent
HOUSE = replace(tn.TwoNodeParams(), s0=-0.4, gfp=0.0, dpv=0.0, eta=0.8)


@pytest.fixture(autouse=True)
def place(monkeypatch, tmp_path):
    monkeypatch.setattr(fit, "data_dir", lambda: str(tmp_path / "data"))
    location.reset()
    location.apply({"latitude": 50.0, "longitude": 10.0}, save=False)
    for k, v in (("PV_SOUTH_KWP", 5.0), ("PV_NORTH_KWP", 5.0), ("SUN_SEASON", True)):
        monkeypatch.setattr(config, k, v)
    yield
    location.reset()


def _t(day):
    return pd.Timestamp(day, tz="UTC").timestamp()


def test_every_use_of_the_sun_heat_knows_the_season():
    for f in APP.rglob("*.py"):
        text = f.read_text()
        for m in re.finditer(r"tn\.gains_kw\(", text):
            depth, i = 1, m.end()
            while depth:
                depth += {"(": 1, ")": -1}.get(text[i], 0)
                i += 1
            assert "season=" in text[m.end():i], f"{f.name}: gains_kw without season"


def test_switched_off_nothing_changes(monkeypatch):
    fit._write_json(fit._path(fit.PARAMS_FILE), {"params": {k: getattr(HOUSE, k) for k in tdd.PARAM_KEYS},
                                                 "data_from": "2026-10-20", "data_to": "2026-12-19"})
    on = fit.load_set(fit.PARAMS_FILE)
    assert on.sun_ref > 0 and on.gpv == HOUSE.gpv
    for k, v in (("SUN_SEASON", False), ("PV_SOUTH_KWP", 0.0)):
        monkeypatch.setattr(config, k, v)
        monkeypatch.setattr(config, "PV_NORTH_KWP", 0.0)
        off = fit.load_set(fit.PARAMS_FILE)
        assert off.sun_ref == 0.0 and "sun_ref" not in off.as_dict()
        assert tn.gains_kw(off, 3.0, season=solar.season(_t("2026-06-20"))) == tn.gains_kw(off, 3.0)
        monkeypatch.setattr(config, "SUN_SEASON", True)


def test_the_learned_value_stands_for_its_own_season():
    p = replace(HOUSE, sun_ref=solar.reference("2026-10-20", "2026-12-19"))
    sun = {d: float(tn.gains_kw(p, 1.0, season=solar.season(_t(d)))) - p.q0 for d in
           ("2026-11-20", "2026-12-21", "2027-03-20", "2027-06-20")}
    assert sun["2026-11-20"] == pytest.approx(p.gpv, rel=0.08)              # no jump when switched on
    assert sun["2026-12-21"] > sun["2027-03-20"] > sun["2027-06-20"]
    assert 0.4 < sun["2027-06-20"] / p.gpv < 0.6
    # the same heat, told for another season
    q = p.with_sun_ref(solar.reference("2027-02-01", "2027-04-01"))
    assert q.gpv < p.gpv
    s = solar.season(_t("2027-03-20"))
    assert tn.gains_kw(q, 2.0, season=s) == pytest.approx(float(tn.gains_kw(p, 2.0, season=s)))
    assert HOUSE.with_sun_ref(0.1).gpv == HOUSE.gpv and p.with_sun_ref(0.0).gpv == p.gpv


def test_dates_that_are_missing_or_wrong_leave_the_value_alone():
    for a, b in ((None, None), ("x", "y"), ("2026-12-01", None)):
        assert solar.reference(a, b) == 0.0
    assert solar.reference("2026-12-01", "2026-12-01") > 0


def _year(days=150, end="2027-04-30T00:00Z"):
    """A house whose sun heat per kW PV follows the geometry."""
    base = synthetic_grid(HOUSE, days=days)
    idx = pd.date_range(end=pd.Timestamp(end), periods=len(base), freq="10min")
    g = base.set_axis(idx)
    s = solar.season(np.array([t.timestamp() for t in idx])) / solar.reference("2026-12-01", "2026-12-31")
    g["PV"] = g["PV"] / s                                                   # the same heat, more PV in spring
    return g


def test_monthly_check_prefers_the_yearly_course(monkeypatch):
    g = _year()
    monkeypatch.setattr(sunseason, "MONTHS", 3)
    r = sunseason.nightly(g, pd.Timestamp("2027-04-30T00:00Z").to_pydatetime())
    m = sunseason.months()
    assert r["status"] == "ok" and list(m) == ["2027-02", "2027-03", "2027-04"]
    assert m["2027-04"]["on"]["mae"] < 0.6 * m["2027-04"]["off"]["mae"]
    assert m["2027-04"]["off"]["bias"] > 0.02                               # learned in winter: too warm in spring
    assert m["2027-03"]["final"] and not m["2027-04"]["final"]
    calls = []
    monkeypatch.setattr(sunseason, "month_check", lambda *a: calls.append(a) or None)
    sunseason.nightly(g, pd.Timestamp("2027-04-30T00:00Z").to_pydatetime())
    assert len(calls) == 1                                                  # only the running month again
    res = development.season_results()
    assert len(res["rows"]) == len(sunseason.months()) + 1 and len(res["columns"]) == len(res["rows"][0])
    monkeypatch.setattr(config, "PV_SOUTH_KWP", 10.0)                       # another size: old months do not count
    assert sunseason.months() == {} and development.season_results() is None
    monkeypatch.setattr(config, "PV_SOUTH_KWP", 0.0)
    monkeypatch.setattr(config, "PV_NORTH_KWP", 0.0)
    assert development.season_results()["rows"] == [] and sunseason.nightly(g)["status"] == "skipped"


def test_nightly_fit_starts_from_the_set_of_another_season(monkeypatch):
    """Learned in December, fitted in April: the old value is told for April first, so it still fits."""
    monkeypatch.setattr(config, "TWO_NODE_FIT_VALIDATION_DAYS", 2)
    monkeypatch.setattr(config, "TWO_NODE_FIT_WINDOW_DAYS", 14)
    g = _year(days=14)
    monkeypatch.setattr(fit, "_now", lambda: g.index[-1].to_pydatetime())
    fit._write_json(fit._path(fit.PARAMS_FILE), {"params": {k: getattr(HOUSE, k) for k in tdd.PARAM_KEYS},
                                                 "data_from": "2026-12-01", "data_to": "2026-12-31"})
    r = fit.fit_once(g)
    assert r["params_current"]["gpv"] < 0.75 * HOUSE.gpv                    # 1 kW PV in April: less heat
    for k in ("cr", "u", "gpv"):
        assert r["params_raw"][k] == pytest.approx(r["params_current"][k], rel=0.05), k
    assert r["val_mae_current"]["4h"] < 0.03


def test_days_without_pv_reading_are_not_learned():
    g = synthetic_grid(HOUSE, days=6)
    day = g.index.normalize() == g.index[400].normalize()
    g.loc[day, "PV"] = 0.0
    ok = tdd.prepare(g, 0.1)["ok"]
    assert not ok[day & (g.index.hour >= 8) & (g.index.hour < 15)].any() and ok[~day].mean() > 0.9
    g["PV"] = 0.0                                                           # a house without PV
    assert tdd.prepare(g, 0.1)["ok"].all()


def test_rooms_follow_the_same_course():
    idx = pd.date_range("2026-11-01", periods=144 * 40, freq="10min", tz="UTC")
    h = pd.DataFrame({"PV": 2000.0, "P": 1.0, "AT": 5.0, "RT": 22.0}, index=idx)
    model = {"sun_window": [idx[0].isoformat(), idx[-1].isoformat()]}
    a, b = rooms.features(h)["pv"], rooms.features(h, model)["pv"]
    assert (a == 2.0).all() and b.mean() == pytest.approx(2.0, rel=0.02) and b.iloc[-1] > b.iloc[0]
    assert rooms.sun_share(_t("2027-06-20"), model) < 0.6 and rooms.sun_share(_t("2027-06-20"), {}) == 1.0


def test_switching_keeps_the_disturbance(monkeypatch, tmp_path):
    w = tmp_path / "data"
    monkeypatch.setattr(config, "DATA_DIR", str(w))
    monkeypatch.setattr(config, "TWO_NODE_PARAMS_SOURCE", "auto")
    monkeypatch.setattr(config, "TWO_NODE_FIT_ENABLED", False)
    monkeypatch.setattr(config, "SUN_SEASON", False)
    fit._write_json(fit._path(fit.PARAMS_FILE), {"params": {k: getattr(HOUSE, k) for k in tdd.PARAM_KEYS},
                                                 "data_from": "2026-10-20", "data_to": "2026-12-19"})
    ft = cycle.FloorTwin(FakeHA(dict(BASE, **{"sensor.pv": 2000.0})))
    t0 = _t("2027-03-20T10:00")
    for k in range(3):
        ft.run_cycle(t0 + 600 * k)
    ft.observer.state["x"][2] = 0.4
    monkeypatch.setattr(config, "SUN_SEASON", True)
    row = ft.run_cycle(t0 + 1800)
    assert "observer_rebased" not in row and row["observer_transfer"]["to"] == 0.4     # 0.108.1: the sun is no lasting part
    assert ft.state["params_used"]["sun_ref"] > 0
    json.dumps(ft.state, default=float)


def test_the_nightly_fit_knows_the_place(monkeypatch, tmp_path):
    """The fit is a process of its own: without the saved place it computed with the default."""
    monkeypatch.setattr(config, "DATA_DIR", str(tmp_path))
    monkeypatch.setattr(config, "load", lambda *a: None)
    location.apply({"latitude": 57.0, "longitude": -3.0})
    location.reset()
    monkeypatch.setattr(fit, "run", lambda **k: {"at": (location.latitude(), location.longitude())})
    seen = []
    monkeypatch.setattr(fit.LOGGER, "info", lambda *a, **k: seen.append((location.latitude(), location.longitude())))
    fit.main(["--no-ingest"])
    assert seen[-1] == (57.0, -3.0)
