"""0.114.0: heat missing while nobody is at home (``presence_entities``, under trial)."""

from datetime import timedelta
from types import SimpleNamespace

import numpy as np
import pandas as pd
import pytest

from floortwin import config, development, fit, forecast, gains, observer, presence
from floortwin import model as tn

P = tn.TwoNodeParams(cr=25.0, cs=6.5, r=1.0, u=0.125, gpv=1.0, q0=0.0, s0=0.0)
END = pd.Timestamp("2026-12-20T02:00:00Z")


@pytest.fixture(autouse=True)
def folder(tmp_path, monkeypatch):
    monkeypatch.setattr(fit, "data_dir", lambda: str(tmp_path))
    monkeypatch.setattr(observer, "active_params", lambda: (P, "auto"))
    monkeypatch.setattr(gains, "enabled", lambda: False)
    presence._CACHE.clear()
    config.set_option("presence_entities", "zone.home")
    yield tmp_path
    config.set_option("presence_entities", "")
    presence._CACHE.clear()


def _absences(days, seed=3):
    """1 per 10 min while nobody is there: on two of three days for 4 to 9 h, never at the same time."""
    rng = np.random.default_rng(seed)
    away = np.zeros(days * 144)
    for d in range(days):
        if rng.random() < 0.67:
            a = d * 144 + int(rng.integers(6 * 6, 14 * 6))
            away[a:a + int(rng.integers(4 * 6, 9 * 6))] = 1.0
    return away


def _house(away, kw, seed=1):
    """10-min grid of a house that follows ``P`` and lacks ``kw`` while nobody is there."""
    rng, n = np.random.default_rng(seed), len(away)
    idx = pd.date_range(end=END, periods=n, freq="10min")
    ta = 3.0 + 2.0 * np.sin(2 * np.pi * np.arange(n) / 144 / 5) + 1.5 * np.sin(2 * np.pi * np.arange(n) / 144)
    power = np.repeat(rng.uniform(1.6, 3.2, n // 24 + 1), 24)[:n]
    other = np.repeat(rng.normal(0.0, 0.1, n // 18 + 1), 18)[:n]
    tr, ts, rows = 22.3, 24.5, []
    for k in range(n):
        q = max(0.0, power[k] + 2.0 * (22.3 - tr))
        before = ts
        tr, ts = tn.step(P, tr, ts, ta[k], float(other[k] - kw * away[k]), q)
        rows.append({"RT": round(tr + rng.normal(0, 0.006), 2), "AT": ta[k], "VLT": before + q / P.kw, "RLT": ts, "P": q,
                     "PV": 0.0, "sun": 0.0, "fireplace": 0.0, "dhw": 0.0, "heating": 1.0, "ok": True})
    return pd.DataFrame(rows, index=idx)


def _record(away, index):
    """The history file as :func:`presence.ingest` writes it (rows are interval ends)."""
    t = np.array([x.timestamp() for x in index]) - 600.0
    ev = [[t[0], 1.0 - away[0]]] + [[t[k], 1.0 - away[k]] for k in range(1, len(t)) if away[k] != away[k - 1]]
    fit._write_json(presence._file(presence.HISTORY),
                    {"entities": ["zone.home"], "from": t[0], "to": t[-1] + 600.0, "events": {"zone.home": ev}})


def _nightly(kw, days=40, monkeypatch=None):
    away = _absences(days)
    g = _house(away, kw)
    _record(away, g.index)
    monkeypatch.setattr(fit, "window_grid", lambda store, ts: (store, None))
    return presence.nightly(None, g, END.to_pydatetime()), away, g


# ------------------------------------------------------------------ states
def test_states_of_zones_persons_and_switches():
    assert [presence.somebody(s) for s in ("2", "0", "home", "not_home", "on", "off", "Arbeit")] == [1, 0, 1, 0, 1, 0, 0]
    assert [presence.somebody(s) for s in (None, "unavailable", "unknown", "nan")] == [None] * 4


def test_nobody_only_when_all_are_away():
    config.set_option("presence_entities", "person.a, person.b")

    def now(a, b):
        return presence.away_now({"person.a": {"state": a}, "person.b": {"state": b}})

    assert now("home", "not_home") == 0.0 and now("not_home", "not_home") == 1.0
    assert now("not_home", "unavailable") is None and now("home", "unavailable") == 0.0


# ------------------------------------------------------------------ record
class _HA:
    def __init__(self, changes):
        self.changes, self.asked = changes, []

    def get_history_bulk(self, ents, start, end, timeout=0):
        self.asked.append(start)
        before = [c for c in self.changes if c[0] <= start][-1:]
        rows = before + [c for c in self.changes if start < c[0] <= end]
        return [[{"entity_id": ents[0], "state": s, "last_changed": at.isoformat()} for at, s in rows]]


def test_the_record_begins_when_switched_on():
    t0 = END.to_pydatetime()
    ha = _HA([(t0 - timedelta(days=5), "0"), (t0 + timedelta(hours=3), "2"), (t0 + timedelta(hours=9), "0")])
    presence.begin(t0.timestamp())
    presence.begin(t0.timestamp() + 600.0)                        # every cycle: the start stays
    presence.ingest(ha, t0 + timedelta(hours=12))
    assert min(ha.asked) == t0                                    # nothing from before
    idx = pd.date_range(END - pd.Timedelta(hours=2), END + pd.Timedelta(hours=14), freq="10min")
    share = pd.Series(presence.away_share(idx), index=idx)
    assert np.isnan(share[END]) and np.isnan(share[END + pd.Timedelta(hours=13)])
    assert [share[END + pd.Timedelta(hours=h)] for h in (1, 4, 10)] == [1.0, 0.0, 1.0]
    presence.ingest(ha, t0 + timedelta(hours=20))
    assert ha.asked[-1] == t0 + timedelta(hours=12)               # goes on where it stopped


def test_other_entities_start_a_new_record():
    presence.begin(1000.0)
    config.set_option("presence_entities", "person.a")
    presence.begin(5000.0)
    h = fit._read_json(presence._file(presence.HISTORY))
    assert h["entities"] == ["person.a"] and h["from"] == 5000.0


# ------------------------------------------------------------------ learning
def test_missing_heat_is_found_and_used(monkeypatch):
    r, away, g = _nightly(0.8, monkeypatch=monkeypatch)
    assert r["status"] == "ok" and r["used"] and r["why"] == "ok"
    assert r["kw"] == pytest.approx(0.8, abs=0.2) and r["mae_8h"][1] < r["mae_8h"][0]
    now = g.index[-1].timestamp()
    empty, full = presence.heat_kw(1.0, now), presence.heat_kw(0.0, now)
    assert full - empty == pytest.approx(r["kw"], abs=1e-6) and empty < 0 <= full
    assert presence.heat_kw(None, now) == 0.0                     # unknown: a usual day
    ahead = presence.expected_steps(180, empty)
    assert empty <= ahead[0] < ahead[60] <= 0.0 and ahead[-1] == 0.0
    res = development.presence_results()
    assert len(res["rows"]) == 4 and "kW" in res["rows"][0][2]


def test_a_house_without_the_effect_does_not_use_it(monkeypatch):
    r, _away, g = _nightly(0.0, monkeypatch=monkeypatch)
    assert r["status"] == "ok" and not r["used"] and abs(r["kw"]) < 0.2
    assert presence.heat_kw(1.0, g.index[-1].timestamp()) is None


def test_too_few_days(monkeypatch):
    r, _away, _g = _nightly(0.8, days=10, monkeypatch=monkeypatch)
    assert r["status"] == "few_data" and not r["used"]
    res = development.presence_results()
    assert res["rows"] == [] and "10" in res["text"]


# ------------------------------------------------------------------ control
def _measurement(**kw):
    return observer.Measurement(room=22.3, outdoor=3.0, outlet=27.0, inlet=25.0, power_kw=2.0, flow_lpm=None, pv_kw=0.0,
                                sun=0.0, fireplace=0.0, dhw=False, **kw)


def test_the_observer_takes_it_as_known_heat():
    ends = []
    for kw in (None, -1.0):
        ob = observer.Observer()
        m = _measurement(presence_kw=kw)
        ob.observe(0.0 + 1e9, m, P)
        ob.observe(600.0 + 1e9, _measurement(presence_kw=kw), P)
        ends.append(ob.x[2])
    assert ends[1] > ends[0]                                      # the same room with less known heat
    assert "presence_kw" not in _measurement().as_log() and _measurement(away=1.0, presence_kw=-0.5).as_log()["away"] == 1.0


def test_the_forecast_carries_it_and_off_changes_nothing(monkeypatch):
    fit._write_json(presence._file(presence.FILE), {"entities": ["zone.home"], "used": True, "kw": 0.8, "usual": [0.0] * 24,
                                                    "persist": [1.0, 0.8, 0.6, 0.4, 0.2] + [0.0] * 20})
    monkeypatch.setattr(forecast, "outdoor_hourly", lambda *a, **k: [3.0] * 24)
    monkeypatch.setattr(forecast, "sun_steps", lambda *a, **k: np.zeros(144))
    ha = SimpleNamespace(get_state=lambda *a, **k: None)
    plain = forecast.horizon_inputs(P, _measurement(), ha, {}, 24)[1]
    gain = forecast.horizon_inputs(P, _measurement(presence_kw=presence.heat_kw(1.0, 1e9)), ha, {}, 24)[1]
    assert (gain - plain)[0] == pytest.approx(-0.8, abs=0.05) and (gain - plain)[-1] == 0.0
    config.set_option("presence_entities", "")
    assert presence.away_now({"zone.home": {"state": "0"}}) is None and presence.heat_kw(1.0, 1e9) is None
    assert development.presence_results() is None
