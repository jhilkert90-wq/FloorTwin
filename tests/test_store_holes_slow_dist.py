"""0.41.3: day-chunk holes in the fit store, lasting disturbance in forecasts."""

import numpy as np
import pandas as pd
import pytest

from floortwin import config, fit
from floortwin import data as tdd
from floortwin import model as tn
from floortwin.observer import Measurement, Observer, disturbance_series

NOW = pd.Timestamp("2026-12-05T10:31:16Z")


class StepHA:
    """Every sensor reports a new value every 7 minutes."""

    def get_history_bulk(self, ids, start, end=None, timeout=120):
        out = []
        for e in ids:
            t, rows = pd.Timestamp(start).ceil("7min"), []
            while t <= pd.Timestamp(end):
                rows.append({"entity_id": e, "state": "1500" if e == "sensor.p" else "21.0",
                             "last_changed": t.isoformat()})
                t += pd.Timedelta(minutes=7)
            out.append(rows)
        return out


@pytest.fixture
def sensors():
    old = {k: getattr(config, k.upper(), None) for k in ("pv_power_entity",)}
    for k, v in {"indoor_temp_entity": "sensor.room", "outdoor_temp_entity": "sensor.out",
                 "outlet_temp_entity": "sensor.vl", "inlet_temp_entity": "sensor.rl",
                 "thermal_power_entity": "sensor.p", "two_node_fit_window_days": 3}.items():
        config.set_option(k, v)
    yield
    config.set_option("two_node_fit_window_days", 60)


def test_rebuild_from_an_unaligned_start_has_no_holes(sensors, monkeypatch):
    monkeypatch.setattr(fit, "import_start", lambda *_a: None)
    store, info = fit.ingest(StepHA(), fit.empty_store(), now=NOW.to_pydatetime())
    assert info["status"] == "ok" and info["chunks"] >= 4
    gaps = store.index.to_series().diff().dropna()
    assert (gaps == pd.Timedelta(tdd.GRID)).all()


def _grid(days=2):
    idx = pd.date_range("2026-12-01", periods=days * 144, freq=tdd.GRID, tz="UTC")
    g = pd.DataFrame({"RT": 21.0 + np.arange(len(idx)) * 0.001, "AT": 0.0, "VLT": 28.0, "RLT": 25.0,
                      "P": 2.0, "PV": 0.0, "sun": 0.0, "fireplace": 0.0, "dhw": 0.0, "heating": 1.0,
                      "ok": True}, index=idx)
    g.index.name = "ts"
    return g


def test_single_missing_rows_are_filled_longer_gaps_stay():
    g = _grid()
    one = g.index[[50, 194]]                       # one row missing at two places
    long = g.index[100:104]                        # four rows missing
    h = g.drop(one).drop(long)
    f = fit.fill_single_holes(h)
    assert all(t in f.index for t in one) and not any(t in f.index for t in long)
    assert f.loc[one[0], "RT"] == pytest.approx(g.loc[one[0], "RT"]) and bool(f.loc[one[0], "ok"])
    assert f["ok"].dtype == bool and len(f) == len(g) - 4


def test_hole_next_to_invalid_row_is_not_filled():
    g = _grid()
    g.loc[g.index[51], ["RT", "ok"]] = [np.nan, False]
    h = g.drop(g.index[50])
    assert g.index[50] not in fit.fill_single_holes(h).index


def test_windows_come_back_after_filling():
    g = _grid(days=4)
    h = g.drop(g.index[62::144])                   # the 10:20 row of every day, as in the owner's store
    before = len(tdd.window_starts(h, h.index.min(), h.index.max(), every=1))
    after = len(tdd.window_starts(fit.fill_single_holes(h), h.index.min(), h.index.max(), every=1))
    assert after > 3 * before


def _meas(room=21.0):
    return Measurement(room=room, outdoor=0.0, outlet=None, inlet=None, power_kw=2.0, flow_lpm=None,
                       pv_kw=0.0, sun=0.0, fireplace=0.0, dhw=False)


def test_slow_mean_follows_a_lasting_disturbance():
    o = Observer()
    p = tn.TwoNodeParams()
    t = 0.0
    o.observe(t, _meas(), p, 2.0)
    for _ in range(12 * 24):                        # 24 h, 5-min cycles
        t += 300.0
        o.state["x"][2] = -0.9                       # the filter holds −0.9 kW
        o.observe(t, _meas(), p, 2.0)
    assert -0.95 < o.slow_dist < -0.6
    o.rebase("test")
    assert o.slow_dist == 0.0
    o.rebase("new set", -0.3)                       # 0.78.2: start from the expected disturbance
    assert o.slow_dist == pytest.approx(-0.3) and o.x[2] == pytest.approx(-0.3)
    assert o.state["rebased"]["start_kw"] == -0.3 and o.state["P"][2][2] == pytest.approx(0.09)


def test_restart_after_a_gap_keeps_the_slow_disturbance():
    # 0.79.0: a restart after more than MAX_GAP_S started from 0 kW, the plan then expected the
    # house warmer than it is
    from floortwin.observer import MAX_GAP_S
    o = Observer()
    p = tn.TwoNodeParams()
    o.observe(0.0, _meas(), p, 2.0)
    o.state["dist_slow"] = -0.3
    r = o.observe(MAX_GAP_S + 600.0, _meas(), p, 2.0)
    assert r["status"] == "restarted"
    assert o.x[2] == pytest.approx(-0.3) and o.slow_dist == pytest.approx(-0.3)
    fresh = Observer()
    fresh.reset(0.0, _meas(), p)
    assert fresh.x[2] == 0.0


def test_lasting_part_stays_over_the_horizon():
    n = 36
    fade = disturbance_series(-0.9, 0.0, n)
    keep = disturbance_series(-0.9, -0.8, n)
    assert fade[-1] > -0.15 and keep[-1] == pytest.approx(-0.8, abs=0.02)
    assert keep[0] == pytest.approx(fade[0], abs=0.1)
    assert disturbance_series(0.3, -0.8, n)[-1] > -0.01          # opposite sign: no slow part
    config.set_option("two_node_disturbance_slow_hours", 0.0)
    try:
        assert disturbance_series(-0.9, -0.8, n)[-1] > -0.15
    finally:
        config.set_option("two_node_disturbance_slow_hours", 12.0)


def test_room_forecast_lower_with_a_lasting_disturbance():
    p = tn.TwoNodeParams()
    n = 36
    ta = np.full(n, -2.5)

    def room_after(gain):
        tr, ts = 22.4, 24.9
        for k in range(n):
            tr, ts = tn.step(p, tr, ts, ta[k], gain[k], 0.0, tn.STEP_H)
        return tr

    old = room_after(disturbance_series(-0.9, 0.0, n))
    new = room_after(disturbance_series(-0.9, -0.85, n))
    assert new < old - 0.05


def test_dhw_calibration_starts_at_the_import_and_sees_all_days(monkeypatch, tmp_path):
    from floortwin import dhw_calib, history_overlay
    monkeypatch.setattr(config, "DATA_DIR", str(tmp_path))
    config.set_option("dhw_status_entity", "binary_sensor.ww")
    monkeypatch.setattr(fit, "import_start", lambda *_a: pd.Timestamp("2026-11-01", tz="UTC"))
    seen = []

    class HA:
        def get_history_bulk(self, ids, start, end=None, timeout=120):
            seen.append((start, getattr(history_overlay._CTX, "classes", None)))
            return []
    dhw_calib.calibrate(HA(), now=NOW.to_pydatetime())
    assert seen and min(s for s, _ in seen) < pd.Timestamp("2026-11-01T00:00Z").to_pydatetime()
    assert seen[0][1] == history_overlay.ALL_CLASSES
    assert getattr(history_overlay._CTX, "classes", None) is None      # context left again


def test_fireplace_reads_the_whole_import(monkeypatch, tmp_path):
    from floortwin import fireplace
    monkeypatch.setattr(config, "DATA_DIR", str(tmp_path))
    config.set_option("fireplace_temp_entity", "sensor.bt53")
    monkeypatch.setattr(fit, "import_start", lambda *_a: pd.Timestamp("2025-06-19", tz="UTC"))
    starts = []

    class HA:
        def get_history_bulk(self, ids, start, end=None, timeout=120):
            starts.append(start)
            return []
    try:
        fireplace.fetch(HA(), now=NOW.to_pydatetime(), reset=True)
    finally:
        config.set_option("fireplace_temp_entity", "")
    assert min(starts) < pd.Timestamp("2025-06-20", tz="UTC").to_pydatetime()
