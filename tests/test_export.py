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
    data = export.build_zip(days=7)
    zf = zipfile.ZipFile(io.BytesIO(data))
    names = set(zf.namelist())
    assert {"README.txt", "options.json", "log/cycles.jsonl", "log/cycles_flat.csv",
            "tables/storage_plan_current.csv", "state/hp_profile.json"} <= names
    assert len(zf.read("log/cycles.jsonl").decode().strip().splitlines()) == 1   # 10-day-old row left out
    plan = pd.read_csv(io.BytesIO(zf.read("tables/storage_plan_current.csv")))
    assert list(plan["heat_kw"]) == [3.0, 0.0, 4.5] and "hour_end" in plan
    opts = json.loads(zf.read("options.json"))
    assert set(opts) == set(config.DEFAULTS)
    assert "hp_profile.json" in zf.read("README.txt").decode()
    assert export.file_name().startswith("floortwin_export_")
    all_rows = zipfile.ZipFile(io.BytesIO(export.build_zip(days=None))).read("log/cycles.jsonl")
    assert len(all_rows.decode().strip().splitlines()) == 2


def _figs():
    import importlib.util
    import sys
    path = os.path.join(os.path.dirname(cycle.__file__), "dashboard", "app.py")
    src = open(path, encoding="utf-8").read().replace("\nmain()\n", "\n")
    mod = type(sys)("ft_dash_test")
    mod.__file__ = path
    exec(compile(src, path, "exec"), mod.__dict__)
    return mod


def test_plan_curves_start_at_the_measurement_and_end_of_hour_is_shifted():
    dash = _figs()
    start = pd.Timestamp("2026-12-03T09:28:00+01:00")
    x = [start + pd.Timedelta(hours=h) for h in range(3)]
    fig, fig2, fig3, _ = dash._storage_figures(x, PLAN, None, 22.3, {"expensive_k": 0.2, "cheap_k": 0.2,
                                                                     "pv_k": 0.4}, sent=32.1, now=(22.47, 24.9))
    room = next(t for t in fig2.data if t.name == "Raum Plan")
    assert pd.Timestamp(room.x[0]) == start and room.y[0] == 22.47       # measured start in front
    assert pd.Timestamp(room.x[1]) == start + pd.Timedelta(hours=1) and room.y[1] == 22.55
    screed = next(t for t in fig3.data if t.name == "Estrich Plan")
    assert screed.y[0] == 24.9 and pd.Timestamp(screed.x[-1]) == start + pd.Timedelta(hours=3)
    supply = next(t for t in fig3.data if t.name == "Vorlauf Plan")
    assert pd.Timestamp(supply.x[0]) == start + pd.Timedelta(minutes=30)  # hourly mean in the middle
    bars = fig.data[0]
    assert pd.Timestamp(bars.x[0]) == start + pd.Timedelta(minutes=30)


def test_status_shows_plan_target_while_the_storage_plan_runs(tmp_path, monkeypatch):
    from streamlit.testing.v1 import AppTest
    now = pd.Timestamp.now(tz="UTC").floor("min")
    _write_log([_row(now.isoformat())])
    opts_file = tmp_path / "options.json"
    opts_file.write_text(json.dumps(config.OPTIONS))
    monkeypatch.setenv("FLOORTWIN_OPTIONS", str(opts_file))
    monkeypatch.setattr(config, "OPTIONS_FILE", str(opts_file))
    monkeypatch.delenv("SUPERVISOR_TOKEN", raising=False)
    at = AppTest.from_file(os.path.join(os.path.dirname(cycle.__file__), "dashboard", "app.py"), default_timeout=60)
    at.session_state["page"] = "Status"
    at.run()
    assert not at.exception
    m = {x.label: x for x in at.metric}
    assert m["Ziel (Plan in 1 h)"].value == "22,55 °C"
    assert "Sollwert HA 22,30" in m["Ziel (Plan in 1 h)"].delta
    assert "Plan in 1 h 24,6" in m["Estrich (Modell)"].delta
    assert "zum Plan" in m["Raum"].delta
    assert any(e.label == "Export für die Analyse" for e in at.expander)
    assert any("Speicherplan aktiv" in x.value for x in at.success)
