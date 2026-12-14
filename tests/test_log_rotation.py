"""0.77.1: views and export read the rotated log part (``floortwin_log.jsonl.1``) as well."""

import json
import os
from datetime import datetime, timedelta, timezone

from floortwin import config, export, planeval, stats
from floortwin.web import data as wd


def _write(path, times):
    with open(path, "w", encoding="utf-8") as fh:
        for t in times:
            fh.write(json.dumps({"type": "cycle", "ts": t.isoformat()}) + "\n")


def test_rotated_part_is_read_everywhere():
    os.makedirs(str(config.DATA_DIR), exist_ok=True)
    path = os.path.join(str(config.DATA_DIR), "floortwin_log.jsonl")
    now = datetime.now(timezone.utc).replace(microsecond=0)
    old = [now - timedelta(hours=h) for h in (30, 20, 10)]
    new = [now - timedelta(hours=h) for h in (3, 2, 1)]
    _write(path + ".1", old)
    _write(path, new)
    want = [t.isoformat() for t in old + new]
    assert [r["ts"] for r in wd.recent_cycles(72.0)] == want
    assert [r["ts"] for r in wd.recent_cycles(15.0)] == want[2:]           # stops inside the old part
    assert wd.last_cycle()["ts"] == new[-1].isoformat()
    assert [r["ts"] for r in planeval.read_rows(path, now - timedelta(days=3))] == want
    assert [r["ts"] for r in export.read_cycles(3)] == want


def test_a_rules_change_keeps_hours_the_history_no_longer_has():
    d = stats._dir()
    os.makedirs(d, exist_ok=True)
    rec = {"hh": 1.0, "hw": 0.0, "eh": 0.3, "ew": 0.0, "es": 0.0, "ta": 2.0}
    with open(os.path.join(d, stats.STORE_FILE), "w", encoding="utf-8") as fh:
        json.dump({"version": stats.VERSION - 1, "last_ts": "2026-12-10T00:00:00+00:00",
                   "hours": {"2025-07-15T23:00Z": rec, "2025-07-16T00:00Z": {"hh": 1.0}}}, fh)
    st = stats.load()
    assert st["version"] == stats.VERSION and st["last_ts"] is None
    assert st["hours"] == {"2025-07-15T23:00Z": dict(rec, old=1)}
