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


def test_unreadable_bytes_in_the_log(caplog):
    """0.133.2: after a power failure a log may hold bytes that are no text.  One such line kept the evaluation from opening and the
    unexplained heat from being recomputed until the log had been replaced, which takes weeks."""
    from fastapi.testclient import TestClient

    from floortwin import development, loosefix, lowering, missingheat, pvshift, report
    from floortwin.web import server

    from .test_both_modes import PAGES, _run
    _run("active", {f.option for f in development.FEATURES}, cycles=3)
    path = os.path.join(str(config.DATA_DIR), "floortwin_log.jsonl")
    with open(path, "rb") as fh:
        rows = fh.read().splitlines()
    assert len(rows) >= 3
    with open(path, "wb") as fh:
        fh.write(b"\n".join([rows[0], b"\x00" * 200, b'{"type": "cycle", "ts": "\xff\xfe\x80', rows[1], b"\xc3", rows[2][:500] + b"\xe2\x82", *rows[2:]]) + b"\n")
    for read in (planeval.read_rows, loosefix.read_rows, export.read_cycles, lambda p: lowering.read_log(p, 0.0), lambda p: pvshift._rows(p, 0.0),
                 lambda p: missingheat.read_rows(p, 0.0), lambda p: list(stats._log_rows(p)), lambda p: list(stats._state_rows(p)), report.load_log):
        read(None if read is export.read_cycles else path)
    assert len(planeval.read_rows(path)) == len(export.read_cycles(None)) == len(rows)
    client = TestClient(server.create_app(), raise_server_exceptions=False)
    assert [p for p in PAGES + ("evaluation?days=0", "storage/planeval?days=0") if client.get(f"/api/{p}").status_code != 200] == []
    assert [r.getMessage() for r in caplog.records if r.exc_info] == []


def test_every_reader_of_lines_takes_unreadable_bytes():
    """The next reader of a log, too."""
    import glob
    import re
    seen, bad = 0, []
    for name in glob.glob(os.path.join(os.path.dirname(planeval.__file__), "**", "*.py"), recursive=True):
        with open(name, encoding="utf-8") as fh:
            lines = fh.read().split("\n")
        for i, line in enumerate(lines):
            if re.search(r"for \w+ in fh:|fh\.readlines\(\)", line):
                opened = next(x for x in reversed(lines[:i]) if "open(" in x)
                seen += 1
                if "errors=" not in opened:
                    bad.append(f"{os.path.basename(name)}:{i + 1}")
    assert seen >= 15 and bad == []
