"""0.80.0: the PV forecast's time shift is learned from the cycle log."""

import json
import math
from datetime import datetime, timedelta, timezone

import pytest

from floortwin import config, forecast, pvshift

T0 = datetime(2026, 12, 1, tzinfo=timezone.utc)


def _sun_w(t: datetime) -> float:
    h = t.hour + t.minute / 60.0
    return max(0.0, 3000.0 * math.sin(math.pi * (h - 7.5) / 8.0)) if 7.5 <= h <= 15.5 else 0.0


def _log(path, early_min=45, days=8, noise=0.0, applied=None):
    rows = []
    t = T0
    k = 0
    while t < T0 + timedelta(days=days):
        fc = [round(_sun_w(t + timedelta(hours=h, minutes=early_min)) + noise * ((k * 7 + h) % 5 - 2))
              for h in range(1, 7)]
        c = {"pv_forecast_w": fc}
        if applied is not None:
            c["pv_shift_min"] = applied
        rows.append({"ts": t.isoformat(), "meas": {"pv_kw": _sun_w(t) / 1000.0}, "C": c})
        t += timedelta(minutes=10)
        k += 1
    path.write_text("\n".join(json.dumps(r) for r in rows) + "\n")


@pytest.fixture(autouse=True)
def clean(monkeypatch, tmp_path):
    from floortwin import fit
    monkeypatch.setattr(fit, "data_dir", lambda: str(tmp_path))
    monkeypatch.setattr(config, "PV_FORECAST_SHIFT_MIN", "auto")
    pvshift.reset()
    yield
    pvshift.reset()


def test_an_early_forecast_is_shifted_later(tmp_path):
    log = tmp_path / "log.jsonl"
    _log(log, early_min=45)
    now = (T0 + timedelta(days=8)).timestamp()
    res = pvshift.maybe_learn(str(log), now)
    assert res["lag_min"] == 45 and res["reason"] == "learned" and res["mae_w"] < res["mae0_w"]
    assert pvshift.shift_min() == 45
    assert pvshift.maybe_learn(str(log), now) is None                 # once a day
    pvshift.reset()
    assert pvshift.shift_min() == 45                                   # saved


def test_a_good_forecast_and_too_little_data_keep_zero(tmp_path):
    log = tmp_path / "log.jsonl"
    _log(log, early_min=0)
    assert pvshift.maybe_learn(str(log), (T0 + timedelta(days=8)).timestamp())["lag_min"] == 0
    _log(log, early_min=45, days=2)
    res = pvshift.maybe_learn(str(log), (T0 + timedelta(days=3)).timestamp(), force=True)
    assert res["lag_min"] == 0 and res["reason"] == "too_little_data"


def test_fixed_option_wins_and_moves_the_series(monkeypatch):
    monkeypatch.setattr(config, "PV_FORECAST_SHIFT_MIN", "30")
    monkeypatch.setattr(config, "PV_FORECAST_ENTITY", "sensor.pvfc")
    assert pvshift.shift_min() == 30
    states = {"sensor.pvfc": {"state": "1", "attributes": {"watts": {"2026-12-01T11:00:00+00:00": 1000}}}}
    assert list(forecast._pv_series(states)) == [datetime(2026, 12, 1, 11, 30, tzinfo=timezone.utc)]
    monkeypatch.setattr(config, "PV_FORECAST_SHIFT_MIN", "0")
    assert list(forecast._pv_series(states)) == [datetime(2026, 12, 1, 11, 0, tzinfo=timezone.utc)]


def test_an_applied_shift_is_taken_out_before_learning(tmp_path):
    """The log holds the already shifted forecast; the lag of the raw forecast stays 45 (no feedback)."""
    log = tmp_path / "log.jsonl"
    _log(log, early_min=0, applied=45)                 # raw 45 min early, logged after moving it 45 min
    assert pvshift.maybe_learn(str(log), (T0 + timedelta(days=8)).timestamp())["lag_min"] == 45


def test_fit_page_line(tmp_path):
    from floortwin.web import model as wm
    assert wm.pv_shift_view() is None
    log = tmp_path / "log.jsonl"
    _log(log, early_min=45)
    pvshift.maybe_learn(str(log), (T0 + timedelta(days=8)).timestamp())
    assert "+45" in wm.pv_shift_view()["text"]
