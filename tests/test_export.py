"""0.29.0: analysis export ZIP, status tiles and plan chart time axis in storage mode."""

import io
import json
import os
import zipfile

import pandas as pd

from floortwin import config, cycle
from floortwin import export
from floortwin import hpprofile as hp

PLAN = {"status": "ok", "heat_kw": [3.0, 0.0, 4.5], "room_end_of_hour": [22.55, 22.6, 22.7],
        "screed_end_of_hour": [24.6, 24.4, 25.0], "supply_expected": [27.0, None, 29.0],
        "baseline_room_end_of_hour": [22.4, 22.35, 22.3], "baseline_heat_kw": [2.0, 2.0, 2.0], "price": [0.3, 0.32, 0.28]}


def _row(ts, room=22.47, plan=True):
    c = {"source": "storage", "outlet": 32.1, "slab_target": 23.0, "slab_target_c": 23.0,
         "plan_room_end_of_hour": 22.55, "plan_screed_end_of_hour": 24.6, "power_kw": 3.0} if plan else \
        {"source": "C", "outlet": 30.0, "slab_target": 23.0}
    return {"type": "cycle", "ts": ts, "mode": "active", "status": 0, "meas": {"room": room, "inlet": 24.0},
            "state": {"screed": 24.9}, "target": 22.3, "target_eff": 22.3, "C": c,
            "storage": PLAN if plan else None}


def _write_log(rows):
    os.makedirs(config.DATA_DIR, exist_ok=True)
    with open(os.path.join(config.DATA_DIR, cycle.LOG_FILE), "w") as fh:
        for r in rows:
            fh.write(json.dumps(r) + "\n")


def test_export_zip_holds_state_tables_log_and_readme():
    now = pd.Timestamp.now(tz="UTC").floor("min")
    _write_log([_row((now - pd.Timedelta(days=10)).isoformat(), plan=False), _row(now.isoformat())])
    st = hp.empty()
    st["minutes"] = 5.0
    hp.save(st)
    from floortwin import stats
    stats._write(stats.STORE_FILE, dict(stats.empty(), hours={stats.hour_key(now): {"hh": 2.0, "hw": 0.0, "eh": 0.5,
                                                                                   "ew": 0.0, "es": 0.0, "ta": 1.0}}))
    stats._write(stats.PLAN_FILE, {"hours": {stats.hour_key(now): {"p": 0.3, "cr": 2.1}}})
    data = export.build_zip(days=7)
    zf = zipfile.ZipFile(io.BytesIO(data))
    names = set(zf.namelist())
    assert {"README.txt", "options.json", "log/cycles.jsonl", "log/cycles_flat.csv",
            "tables/storage_plan_current.csv", "state/hp_profile.json", "state/stats_hours.json",
            "state/stats_plan_hours.json", "tables/stats_days.csv"} <= names
    days = pd.read_csv(io.BytesIO(zf.read("tables/stats_days.csv")))
    assert days["heat_heating_kwh"].iloc[0] == 2.0 and days["c_heat_kwh"].iloc[0] == 2.1
    assert len(zf.read("log/cycles.jsonl").decode().strip().splitlines()) == 1   # 10-day-old row left out
    plan = pd.read_csv(io.BytesIO(zf.read("tables/storage_plan_current.csv")))
    assert list(plan["heat_kw"]) == [3.0, 0.0, 4.5] and "hour_end" in plan
    opts = json.loads(zf.read("options.json"))
    assert set(opts) == set(config.DEFAULTS)
    assert "hp_profile.json" in zf.read("README.txt").decode()
    assert export.file_name().startswith("floortwin_export_")
    all_rows = zipfile.ZipFile(io.BytesIO(export.build_zip(days=None))).read("log/cycles.jsonl")
    assert len(all_rows.decode().strip().splitlines()) == 2



def test_the_whole_log_row_by_row_gives_the_same_table():
    """0.133.2: before, all rows were in memory at once (400 MB for a full log)."""
    import tracemalloc
    t = pd.Timestamp("2026-12-01T00:00:00+00:00")
    rows = [{**_row((t + pd.Timedelta(minutes=10 * k)).isoformat(), plan=k % 3 == 0), "note": ["a,b", 'say "x"', "two\nlines", None][k % 4],
             "on": k % 2 == 0, "n": k, **({"late": {"x": 0.1 * k}} if k > 700 else {}), "list": [1.5] * 400} for k in range(1500)]
    _write_log(rows)
    tracemalloc.start()
    data = export.build_zip(days=None)
    peak = tracemalloc.get_traced_memory()[1]
    tracemalloc.stop()
    zf = zipfile.ZipFile(io.BytesIO(data))
    assert [json.loads(x) for x in zf.read("log/cycles.jsonl").splitlines()] == rows
    flat = pd.read_csv(io.BytesIO(zf.read("log/cycles_flat.csv")))
    whole = pd.read_csv(io.StringIO(pd.DataFrame([export._flatten(r) for r in rows]).to_csv(index=False)))
    pd.testing.assert_frame_equal(flat, whole)
    assert peak < 0.5 * os.path.getsize(os.path.join(config.DATA_DIR, cycle.LOG_FILE))


def test_without_a_cycle_in_the_period_there_is_no_log():
    for rows in ([], [_row("2020-01-01T00:00:00+00:00")]):
        _write_log(rows)
        zf = zipfile.ZipFile(io.BytesIO(export.build_zip(days=7)))
        assert not [n for n in zf.namelist() if n.startswith("log/")] and "tables/storage_plan_current.csv" not in zf.namelist()
        assert "log/cycles" not in zf.read("README.txt").decode()
