"""0.48.0: the log readers take an end (time ranges of the charts)."""

import json
from datetime import datetime, timezone

import pandas as pd

from floortwin import planeval
from floortwin import report as rep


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
    s, e = datetime(2026, 12, 5, 23, 0, tzinfo=timezone.utc), datetime(2026, 12, 7, 23, 0, tzinfo=timezone.utc)
    _, cyc = rep.load_log(path, pd.Timestamp(s), pd.Timestamp(e))
    assert list(cyc.room) == [22.0, 23.0]
    _, cyc = rep.load_log(path)
    assert len(cyc) == 4
    rows = planeval.read_rows(path, s, e)
    assert [r["meas"]["room"] for r in rows] == [22.0, 23.0]
    slim = planeval.read_rows(path, s, e, keys=("meas", "state"))                # 0.109.0: two weeks fit in memory
    assert [sorted(r) for r in slim] == [["_t", "meas"]] * 2 and slim[0]["_t"] == rows[0]["_t"]

