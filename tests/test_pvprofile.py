"""0.96.0: the PV forecast is corrected per local clock hour, learned from the cycle log."""

import json
import math
from datetime import datetime, timedelta, timezone

import pytest

from floortwin import config, forecast, pvprofile, pvshift

T0 = datetime(2026, 12, 1, tzinfo=timezone.utc)


def _sun_w(t: datetime) -> float:
    h = t.hour + t.minute / 60.0
    return max(0.0, 3000.0 * math.sin(math.pi * (h - 7.5) / 8.0)) if 7.5 <= h <= 15.5 else 0.0


def _real(t: datetime) -> float:
    """Measured PV: only half of the forecast before 10:00 UTC (11 h local), all of it later."""
    return _sun_w(t) * (0.5 if t.hour < 10 else 1.0)


def _log(path, days=8, raw_key="pv_forecast_raw_w"):
    rows, t = [], T0
    while t < T0 + timedelta(days=days):
        fc = [round(_sun_w(t + timedelta(hours=h))) for h in range(1, 7)]
        rows.append({"ts": t.isoformat(), "meas": {"pv_kw": _real(t) / 1000.0},
                     "C": {raw_key: fc, "pv_forecast_w": [v * 3 for v in fc]} if raw_key != "pv_forecast_w"
                     else {"pv_forecast_w": fc}})
        t += timedelta(minutes=10)
    path.write_text("\n".join(json.dumps(r) for r in rows) + "\n")


@pytest.fixture(autouse=True)
def clean(monkeypatch, tmp_path):
    from floortwin import fit, location
    monkeypatch.setattr(fit, "data_dir", lambda: str(tmp_path))
    monkeypatch.setattr(config, "PV_FORECAST_PROFILE", "auto")
    monkeypatch.setattr(config, "PV_FORECAST_SHIFT_MIN", "0")
    monkeypatch.setattr(location, "time_zone", lambda: "Europe/Berlin")
    pvprofile.reset()
    pvshift.reset()
    yield
    pvprofile.reset()
    pvshift.reset()


def test_morning_factor_is_learned_from_the_raw_forecast(tmp_path):
    log = tmp_path / "log.jsonl"
    _log(log)                         # pv_forecast_w (already corrected, ×3) must be ignored
    res = pvprofile.maybe_learn(str(log), (T0 + timedelta(days=8)).timestamp())
    f = res["factors"]
    assert res["reason"] == "learned"
    assert 0.45 <= f[9] <= 0.6                          # 9 h local = 8 h UTC: half arrives
    assert 0.95 <= f[13] <= 1.05                        # 13 h local: forecast fits
    assert f[2] == 1.0                                  # night: no pairs
    assert pvprofile.maybe_learn(str(log), (T0 + timedelta(days=8)).timestamp()) is None   # once a day
    pvprofile.reset()
    assert pvprofile.factors()[9] == f[9]               # saved


def test_old_rows_use_the_plain_forecast(tmp_path):
    log = tmp_path / "log.jsonl"
    _log(log, raw_key="pv_forecast_w")
    f = pvprofile.maybe_learn(str(log), (T0 + timedelta(days=8)).timestamp())["factors"]
    assert 0.45 <= f[9] <= 0.6


def test_too_little_data_keeps_one(tmp_path):
    log = tmp_path / "log.jsonl"
    _log(log, days=3)
    res = pvprofile.maybe_learn(str(log), (T0 + timedelta(days=3)).timestamp())
    assert res["reason"] == "too_little_data" and set(res["factors"]) == {1.0}


def test_factors_are_limited():
    fc = [(T0.timestamp() + d * 86400 + 6 * 3600 + k * 600, [1000.0]) for d in range(15) for k in range(6)]
    mt = [t + 3600 for t, _ in fc]
    import numpy as np
    res = pvprofile.evaluate(fc, np.array(mt), np.array([5000.0] * len(mt)))
    assert max(res["factors"]) == pvprofile.F_MAX
    res = pvprofile.evaluate(fc, np.array(mt), np.array([60.0] * len(mt)))
    assert min(res["factors"]) == pvprofile.F_MIN


def test_series_is_scaled_unless_raw_or_off(tmp_path, monkeypatch):
    log = tmp_path / "log.jsonl"
    _log(log)
    pvprofile.maybe_learn(str(log), (T0 + timedelta(days=8)).timestamp())
    monkeypatch.setattr(config, "PV_FORECAST_ENTITY", "sensor.pvfc")
    states = {"sensor.pvfc": {"state": "1", "attributes": {"watts": {"2026-12-09T08:00:00+00:00": 1000}}}}
    v = list(forecast._pv_series(states).values())[0]
    assert 450 <= v <= 600
    assert list(forecast._pv_series(states, raw=True).values()) == [1000.0]
    monkeypatch.setattr(config, "PV_FORECAST_PROFILE", "off")
    assert list(forecast._pv_series(states).values()) == [1000.0]


def test_pvshift_prefers_the_raw_forecast(tmp_path):
    log = tmp_path / "log.jsonl"
    rows = [{"ts": T0.isoformat(), "meas": {"pv_kw": 1.0}, "C": {"pv_forecast_raw_w": [1, 2], "pv_forecast_w": [7, 8]}}]
    log.write_text(json.dumps(rows[0]) + "\n")
    fc, _, _ = pvshift._rows(str(log), 0.0)
    assert fc[0][1] == [1.0, 2.0]


def test_fit_page_line(tmp_path, monkeypatch):
    from floortwin.web import model as wm
    assert wm.pv_profile_view() is None
    log = tmp_path / "log.jsonl"
    _log(log)
    pvprofile.maybe_learn(str(log), (T0 + timedelta(days=8)).timestamp())
    text = wm.pv_profile_view()["text"]
    assert "9 Uhr" in text and "13 Uhr" not in text
    monkeypatch.setattr(config, "PV_FORECAST_PROFILE", "off")
    assert "aus" in wm.pv_profile_view()["text"]
