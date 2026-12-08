"""0.52.0: heating-circuit history import (CSV) on the page Heizkreise → nights for the analysis."""

import os
from datetime import date, datetime, timedelta, timezone

import pytest

from floortwin import balance_import as bi
from floortwin import balance_job as bj
from floortwin import config
import importlib.util
_spec = importlib.util.spec_from_file_location("_tbj", os.path.join(os.path.dirname(__file__), "test_balance_job.py"))
_tbj = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_tbj)
VALUES, HistHA, _setup = _tbj.VALUES, _tbj.HistHA, _tbj._setup

CIRCUIT = {"sensor.a": 22.4, "sensor.b": 21.8, "sensor.ra": 25.0, "sensor.rb": 26.0, "sensor.vl": 28.0}
EXTRAS = {k: v for k, v in VALUES.items() if k not in CIRCUIT}       # HA has no circuit sensors


@pytest.fixture
def opts():
    config.set_option("dhw_status_entity", "binary_sensor.dhw")
    config.set_option("fireplace_status_entity", "binary_sensor.fire")
    config.set_option("outdoor_temp_entity", "sensor.outdoor")
    config.set_option("thermal_power_entity", "sensor.pth")
    config.set_option("target_indoor_temp_entity", "input_number.target")


def _csv(path, values, start, end, step=timedelta(minutes=30)):
    """HA history export (entity_id,state,last_changed)."""
    lines = ["entity_id,state,last_changed"]
    t = start
    while t <= end:
        for e, v in values.items():
            lines.append(f"{e},{v},{t.isoformat().replace('+00:00', 'Z')}")
        t += step
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        fh.write("\n".join(lines) + "\n")


def _store(since):
    data = bj.load()
    bj.save_setup(data, _setup(), since)
    bj.save(data)
    return bj.load()


START = datetime(2026, 11, 20, tzinfo=timezone.utc)
END = datetime(2026, 11, 28, 12, tzinfo=timezone.utc)


def _import(setup):
    _csv(os.path.join(bi.files_dir(), "kreise.csv"),
         dict(CIRCUIT, **{"sensor.fremd": 1.0}), START, END)
    res = bi.analyse(setup)
    by = {r["id"]: r for r in res["series"]}
    assert by["sensor.ra"]["suggested"] == "sensor.ra" and by["sensor.fremd"]["suggested"] is None
    mapping = bi.load_mapping(res)
    assert mapping["sensor.ra"] == {"use": True, "entity": "sensor.ra"}
    assert mapping["sensor.fremd"]["use"] is False
    return mapping


def test_targets_and_suggestions():
    setup = _setup()
    t = bi.targets(setup)
    assert list(t) == ["sensor.a", "sensor.b", "sensor.ra", "sensor.rb", "sensor.vl"]
    assert t["sensor.ra"] == "Rücklauf ca" and t["sensor.vl"] == "Vorlauf D" and t["sensor.a"] == "Raum A"
    ents = list(t)
    assert bi.suggest("sensor.ra.value", ents) == "sensor.ra"
    assert bi.suggest("RA", ents) == "sensor.ra"                       # object id, any case
    assert bi.suggest("sensor.rax", ents) is None


def test_overlay_serves_the_import_inside_its_time(opts):
    setup = _setup()
    mapping = _import(setup)
    mapping["sensor.b"] = {"use": False, "entity": "sensor.b"}           # not used: stays with HA
    man = bi.apply(mapping)
    assert set(man["entities"]) == {"sensor.a", "sensor.ra", "sensor.rb", "sensor.vl"}
    ha = HistHA(dict(EXTRAS, **{"sensor.b": 20.0}))
    ov = bi.wrap(ha)
    s, e = datetime(2026, 11, 22, 23, tzinfo=timezone.utc), datetime(2026, 11, 23, 5, tzinfo=timezone.utc)
    raw = ov.get_history_bulk(["sensor.a", "sensor.b", "sensor.outdoor"], s, e)
    by = {h[0]["entity_id"]: h for h in raw}
    assert float(by["sensor.a"][0]["state"]) == 22.4 and by["sensor.a"][0]["last_changed"] == s.isoformat()
    assert len(by["sensor.a"]) == 13                                     # 23:00 … 05:00 every 30 min
    assert by["sensor.b"][0]["state"] == "20.0" and "sensor.outdoor" in by
    assert bi.coverage() == (START.timestamp(), END.timestamp())
    bi.clear()
    assert not bi.active() and bi.wrap(ha) is ha


def test_imported_nights_appear_and_count_from_the_initial_state(opts):
    data = _store(datetime(2026, 12, 1, tzinfo=timezone.utc))
    setup = bj.setup_of(data)
    bi.apply(_import(setup))
    now = datetime(2026, 12, 2, 7, 0, tzinfo=timezone.utc)
    res = bj.run(HistHA(EXTRAS), now)
    data = bj.load()
    assert res["imported"] == 8 and res["import_left"] == 0            # nights 21.–28.11.
    n = data["nights"]["2026-11-23"]
    assert n["source"] == "import" and not n["valid"] and n["reason"] == bj.BEFORE_START
    assert n["revision"] is None
    # the owner: the valves were like this since 20.11.
    bj.set_initial_since(data, date(2026, 11, 20))
    assert "2026-11-23" not in data["nights"]
    bj.save(data)
    res = bj.run(HistHA(EXTRAS), now)
    data = bj.load()
    n = data["nights"]["2026-11-23"]
    assert n["valid"] and n["revision"] == 1 and n["source"] == "import"
    assert n["rooms"]["A"]["temp"] == pytest.approx(22.4)
    assert data["summary"]["nights"] >= 8 and data["recommendation"]
    # moved later again: the nights before it are listed, but do not count
    bj.set_initial_since(data, date(2026, 11, 25))
    assert data["nights"]["2026-11-23"]["reason"] == bj.BEFORE_START
    assert data["nights"]["2026-11-26"]["valid"]
    with pytest.raises(ValueError):
        bj.new_revision(data, {"ca": 0.45, "cb": 0.5}, ["cb"], now=datetime(2026, 12, 3, tzinfo=timezone.utc))
        bj.set_initial_since(data, date(2026, 12, 5))


def test_import_nights_are_limited_per_run(opts, monkeypatch):
    data = _store(datetime(2026, 11, 1, tzinfo=timezone.utc))
    bi.apply(_import(bj.setup_of(data)))
    monkeypatch.setattr(bj, "IMPORT_NIGHTS_PER_RUN", 3)
    now = datetime(2026, 12, 2, 7, 0, tzinfo=timezone.utc)
    res = bj.run(HistHA(EXTRAS), now)
    # 25.–27.11. already came with the last seven days, the import starts 20.11. 01:00 (after the
    # night start): 21.–24.11. are left, 3 now, 1 next cycle
    assert res["imported"] == 3 and res["import_left"] == 1
    res = bj.maybe_run(HistHA(EXTRAS), now.astimezone(timezone(timedelta(hours=1))) + timedelta(minutes=10))
    assert res and res["imported"] == 1 and res["import_left"] == 0
    assert bj.maybe_run(HistHA(EXTRAS), now.astimezone(timezone(timedelta(hours=1))) + timedelta(minutes=20)) is None


def test_page_assigns_series_and_applies(opts, tmp_path, monkeypatch):
    pytest.importorskip("streamlit")
    import json
    import sys

    from streamlit.testing.v1 import AppTest
    sys.path.insert(0, os.path.join(os.path.dirname(bj.__file__), "dashboard"))
    import balance_page as bp
    data = _store(datetime(2026, 12, 1, tzinfo=timezone.utc))
    _import(bj.setup_of(data))
    labels = bi.targets(bj.setup_of(data))
    df = bp.import_frame(bi.load_analysis(), bi.load_mapping(), labels)
    row = df[df["Serie"] == "sensor.ra"].iloc[0]
    assert row["verwenden"] and row["Sensor"] == "Rücklauf ca – sensor.ra"
    assert df[df["Serie"] == "sensor.fremd"].iloc[0]["Sensor"] == bp.NO_SENSOR
    df.loc[df["Serie"] == "sensor.fremd", ["verwenden", "Sensor"]] = [True, "Raum B – sensor.b"]  # owner's choice
    df.loc[df["Serie"] == "sensor.b", "verwenden"] = False
    m = bp.mapping_from_frame(df, labels)
    assert m["sensor.fremd"] == {"use": True, "entity": "sensor.b"} and m["sensor.b"]["use"] is False
    opts_file = tmp_path / "options.json"
    opts_file.write_text(json.dumps(config.OPTIONS))
    monkeypatch.setenv("FLOORTWIN_OPTIONS", str(opts_file))
    monkeypatch.setattr(config, "OPTIONS_FILE", str(opts_file))
    monkeypatch.delenv("SUPERVISOR_TOKEN", raising=False)
    at = AppTest.from_file(os.path.join(os.path.dirname(bj.__file__), "dashboard", "app.py"), default_timeout=120)
    at.session_state["page"] = "Heizkreise"
    at.run()
    assert not at.exception
    at.button(key="bal_imp_apply").click().run()
    assert not at.exception
    assert set((bi.load_manifest() or {}).get("entities", {})) == set(labels)
    assert os.path.exists(bj.flag_path())                           # the loop evaluates the nights
    at.session_state["bal_imp_since"] = date(2026, 11, 22)
    at.button(key="bal_imp_since_save").click().run()
    assert not at.exception
    assert bj.load()["revisions"][0]["since"].startswith("2026-11-21T23:00")


def test_files_of_the_data_import_folder_are_listed_and_can_be_deselected():
    """0.53.1: the data-import folder is read too; a deselected file is not read."""
    from floortwin import influx_import as ii
    _csv(os.path.join(bi.files_dir(), "kreise.csv"), {"sensor.ra": 25.0}, START, END)
    _csv(os.path.join(ii.files_dir(), "gross.csv"), {"sensor.rb": 26.0}, START, END)
    files = {f["key"]: f for f in bi.list_files()}
    assert set(files) == {"upload/kreise.csv", "import/gross.csv"}
    assert files["import/gross.csv"]["source"] == "import" and all(f["use"] for f in files.values())
    ids = {r["id"] for r in bi.analyse(_setup())["series"]}
    assert ids == {"sensor.ra", "sensor.rb"}
    bi.save_selection({"upload/kreise.csv": False})
    assert {f["key"]: f["use"] for f in bi.list_files()} == {"upload/kreise.csv": False, "import/gross.csv": True}
    res = bi.analyse(_setup())
    assert {r["id"] for r in res["series"]} == {"sensor.rb"} and res["files"] == ["import/gross.csv"]
    bi.remove_file("gross.csv")                       # never deletes from the data-import folder
    assert os.path.exists(os.path.join(ii.files_dir(), "gross.csv"))
