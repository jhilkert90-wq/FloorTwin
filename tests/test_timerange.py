"""0.48.0: one time range (preset or date / date range) for all time charts of the dashboard."""

import json
from datetime import date, datetime, timedelta, timezone

import pandas as pd

from floortwin import planeval
from floortwin import report as rep
from floortwin.dashboard import timerange

NOW = datetime(2026, 12, 8, 9, 0, tzinfo=timezone.utc)          # 10:00 in Berlin


def test_presets_end_now():
    s, e, label = timerange.resolve("24 h", now=NOW)
    assert e == NOW and s == NOW - timedelta(hours=24) and label == "24 h"
    s, e, _ = timerange.resolve("7 Tage", now=NOW)
    assert s == NOW - timedelta(days=7)
    s, e, label = timerange.resolve(timerange.ALL, now=NOW)
    assert s is None and e == NOW and label == "alles"
    assert timerange.resolve("unbekannt", now=NOW)[2] == "24 h"


def test_dates_cover_whole_local_days_and_stop_now():
    s, e, label = timerange.resolve(timerange.DATE, date(2026, 12, 7), now=NOW)
    assert s == datetime(2026, 12, 6, 23, 0, tzinfo=timezone.utc)      # 00:00 Berlin (CET)
    assert e == datetime(2026, 12, 7, 23, 0, tzinfo=timezone.utc) and label == "07.12.2026"
    s, e, label = timerange.resolve(timerange.DATE, (date(2026, 12, 8), date(2026, 12, 5)), now=NOW)
    assert s == datetime(2026, 12, 4, 23, 0, tzinfo=timezone.utc) and e == NOW      # turned round, clipped
    assert label == "05.12.2026–08.12.2026"
    s, e, label = timerange.resolve(timerange.DATE, (date(2026, 12, 6),), now=NOW)  # range still being picked
    assert label == "06.12.2026" and e - s == timedelta(days=1)
    s, e, _ = timerange.resolve(timerange.DATE, None, now=NOW)                     # nothing picked: today
    assert s == datetime(2026, 12, 7, 23, 0, tzinfo=timezone.utc) and e == NOW


def test_summer_time_day_has_23_hours():
    s, e, _ = timerange.resolve(timerange.DATE, date(2026, 3, 29), now=NOW)
    assert e - s == timedelta(hours=23) and s == datetime(2026, 3, 28, 23, 0, tzinfo=timezone.utc)


def _log(tmp_path):
    path = tmp_path / "floortwin_log.jsonl"
    rows = []
    for d in range(4):
        ts = datetime(2026, 12, 5 + d, 12, 0, tzinfo=timezone.utc)
        rows.append({"type": "cycle", "ts": ts.isoformat(), "meas": {"room": 21.0 + d}, "target": 21.5,
                     "freqlimit": {"status": "limiting", "mode": "cap", "hz": 40 + d, "freq_now_hz": 41 + d}})
    path.write_text("\n".join(json.dumps(r) for r in rows) + "\n", encoding="utf-8")
    return str(path)


def test_readers_take_an_end(tmp_path):
    path = _log(tmp_path)
    s, e, _ = timerange.resolve(timerange.DATE, (date(2026, 12, 6), date(2026, 12, 7)), now=NOW)
    _, cyc = rep.load_log(path, pd.Timestamp(s), pd.Timestamp(e))
    assert list(cyc.room) == [22.0, 23.0]
    _, cyc = rep.load_log(path)
    assert len(cyc) == 4
    rows = planeval.read_rows(path, s, e)
    assert [r["meas"]["room"] for r in rows] == [22.0, 23.0]


def test_freqlimit_series_follows_the_range(tmp_path, monkeypatch):
    from floortwin.dashboard import app
    path = _log(tmp_path)
    monkeypatch.setattr(app, "_log_path", lambda: path)
    s, e, _ = timerange.resolve(timerange.DATE, date(2026, 12, 7), now=NOW)
    df = app._freqlimit_series(s, e)
    assert list(df["hz"]) == [42]
    assert len(app._freqlimit_series(datetime(2000, 1, 1, tzinfo=timezone.utc), NOW)) == 3     # 08.12. 12:00 is later


def test_every_page_with_a_time_chart_runs_with_presets_and_dates(tmp_path, monkeypatch):
    import os

    from streamlit.testing.v1 import AppTest

    from floortwin import config, cycle
    os.makedirs(str(config.DATA_DIR), exist_ok=True)
    path = os.path.join(str(config.DATA_DIR), cycle.LOG_FILE)
    now = datetime.now(timezone.utc)
    with open(path, "w", encoding="utf-8") as fh:
        for k in range(30):
            fh.write(json.dumps({"type": "cycle", "ts": (now - timedelta(hours=k)).isoformat(), "meas": {"room": 21.0},
                                 "target": 21.5, "storage_savings_day": 0.3,
                                 "freqlimit": {"status": "limiting", "mode": "cap", "hz": 40, "freq_now_hz": 41}}) + "\n")
    config.set_option("hp_freq_limit_enabled", True)
    config.set_option("hp_compressor_frequency_entity", "sensor.cpr_hz")
    opts_file = tmp_path / "options.json"
    opts_file.write_text(json.dumps(config.OPTIONS))
    monkeypatch.setenv("FLOORTWIN_OPTIONS", str(opts_file))
    monkeypatch.setattr(config, "OPTIONS_FILE", str(opts_file))
    monkeypatch.delenv("SUPERVISOR_TOKEN", raising=False)
    try:
        for page, key in (("Verlauf", "trend"), ("Wärmepumpe", "freqlimit"), ("Speicher", "savings"),
                          ("Log-Auswertung", "eval")):
            for choice in ("24 h", "7 Tage", timerange.DATE):
                at = AppTest.from_file(os.path.join(os.path.dirname(cycle.__file__), "dashboard", "app.py"),
                                       default_timeout=60)
                at.session_state["page"] = page
                at.session_state[f"tr_{key}"] = choice
                at.run()
                assert not at.exception, (page, choice, at.exception)
                if choice == timerange.DATE and page != "Speicher":
                    assert any(d.label == "Tag oder Zeitraum" for d in at.date_input), page
    finally:
        config.set_option("hp_freq_limit_enabled", False)
        config.set_option("hp_compressor_frequency_entity", "")
