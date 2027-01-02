"""0.108.0: the history import per area – kept, or separated: Home Assistant alone within the fit window."""

from __future__ import annotations

import json
import os
import shutil
from datetime import datetime, timedelta, timezone

import pandas as pd
import pytest

from floortwin import (config, copmap_job, dfprofile, dhw_calib, export, fireplace, fit, history_overlay,
                       hpprofile, import_areas, import_job, stats, valves)
from floortwin import influx_import as ii
from floortwin.web import model, settings

NOW = datetime.now(timezone.utc).replace(minute=0, second=0, microsecond=0)
T0 = NOW - timedelta(days=75)                      # the import: from here ...
HA0 = NOW - timedelta(days=12)                     # ... Home Assistant's own values from here on
WINDOW = timedelta(days=60)
SENSORS = {"indoor_temp_entity": "sensor.room", "outdoor_temp_entity": "sensor.outdoor",
           "outlet_temp_entity": "sensor.supply", "inlet_temp_entity": "sensor.return",
           "thermal_power_entity": "sensor.pth", "power_consumption_entity": "sensor.pel",
           "hp_compressor_frequency_entity": "sensor.hz", "pv_power_entity": "sensor.pv",
           "dhw_status_entity": "binary_sensor.dhw", "fireplace_temp_entity": "sensor.fire_t",
           "fireplace_status_entity": "binary_sensor.fire"}


def value(entity, t, own):
    """Plausible readings; ``own``: Home Assistant's room is 4 K warmer than the import's."""
    h = t.hour
    fire = t.day % 3 == 0 and 17 <= h < 21
    return {"sensor.room": 25.0 if own else 21.0, "sensor.outdoor": 3.0 + h % 5, "sensor.supply": 32.0,
            "sensor.return": 28.0, "sensor.pth": 4000.0, "sensor.pel": 1000.0, "sensor.hz": 40.0,
            "sensor.pv": 2000.0 if 10 <= h < 14 else 0.0, "binary_sensor.dhw": int(h == 3 and t.minute < 30),
            "sensor.fire_t": 90.0 if fire else 21.0, "binary_sensor.fire": int(fire)}[entity]


class HA:
    def __init__(self):
        self.silent = False

    def get_history_bulk(self, ids, start, end=None, timeout=120):
        if self.silent:
            return None
        end = min(end or NOW, NOW + timedelta(hours=2))
        k = max(0, -(-(start - HA0) // timedelta(minutes=10)))
        out = {e: [] for e in ids if e in SENSORS.values()}
        t = HA0 + k * timedelta(minutes=10)
        while t < end:
            for e in out:
                v = value(e, t, True)
                out[e].append({"entity_id": e, "last_changed": t.isoformat(),
                               "state": ("on" if v else "off") if e.startswith("binary") else str(v)})
            t += timedelta(minutes=10)
        return [r for r in out.values() if r]

    def get_attribute_history(self, *a, **k):
        return []

    def get_all_states(self):
        return []


@pytest.fixture(scope="module")
def csv():
    cols = list(SENSORS.values())
    lines = ["time," + ",".join(c.split(".")[1] if c != "binary_sensor.fire" else "fire_on" for c in cols)]
    t = T0
    while t <= HA0 + timedelta(days=4):
        lines.append(t.isoformat() + "," + ",".join(str(value(c, t, False)) for c in cols))
        t += timedelta(minutes=10)
    return "\n".join(lines).encode()


def sensors():
    for k, v in SENSORS.items():
        config.set_option(k, v)
    config.set_option("import_areas", True)


@pytest.fixture(scope="module")
def applied(csv, tmp_path_factory):
    """The data folder after "Übernehmen" (built once, copied for every test)."""
    folder = tmp_path_factory.mktemp("applied") / "floortwin"
    config.apply({"data_dir": str(folder)})
    sensors()
    ii.save_upload("wide.csv", csv)
    ii.analyse()
    m = ii.load_mapping()
    m["heating_only"] = False
    names = {(e.split(".")[1] if e != "binary_sensor.fire" else "fire_on"): k for k, e in SENSORS.items()}
    m["assign"] = {c: {"target": names[c], "factor": 1.0} for c in m["assign"]}
    ii.save_mapping(m)
    client = history_overlay.HistoryOverlay(HA())
    assert import_job.run(client, "apply")["ok"]
    stats.update(client)
    return folder


@pytest.fixture
def ha(applied, floortwin_config, monkeypatch):
    sensors()
    for m in (import_job, stats):
        monkeypatch.setattr(m, "_THREAD", None)
    monkeypatch.setattr(import_job, "_LAST_TRY", None)
    shutil.copytree(applied, str(config.DATA_DIR), dirs_exist_ok=True)
    history_overlay.reset_cache()
    return history_overlay.HistoryOverlay(HA())


def choose(ha, *off):
    """The owner's click and what the control loop makes of it."""
    res = settings.import_areas_save({"keep": [a for a in ii.AREAS if a not in off]})
    assert res["ok"]
    return import_job.run(ha, "areas") if os.path.exists(import_job.flag_path()) else None


def text(name):
    for d in (fit.data_dir(), str(config.DATA_DIR)):
        if os.path.exists(os.path.join(d, name)):
            return open(os.path.join(d, name), encoding="utf-8").read()
    raise AssertionError(name)


def store(ha):
    return fit.ingest(ha, fit.empty_store(), NOW)[0]


def test_each_area_sees_what_the_owner_chose(ha):
    start, end = T0 + timedelta(days=5), T0 + timedelta(days=6)
    assert ii.load_manifest()["separated"] == []
    for area in [a for a in ii.AREAS if a != "pv"]:
        ii.update_manifest(separated=[area])
        for other in ii.AREAS:
            with history_overlay.area(other):
                assert bool(ha.get_history_bulk(["sensor.pth"], start, end)) == (other != area)
    ii.update_manifest(separated=["pv"])                 # one sensor, wherever it is read
    for other in [a for a in ii.AREAS if a != "pv"]:
        with history_overlay.area(other):
            assert not ha.get_history_bulk(["sensor.pv"], start, end) and ha.get_history_bulk(["sensor.pth"], start, end)
    ii.update_manifest(separated=["house"])              # reads without an area belong to the house
    assert not ha.get_history_bulk(["sensor.room"], start, end)


def test_owner_keeps_only_the_heat_pump(ha):
    """The owner's case: nothing older than Home Assistant's own values anywhere but in the heat pump."""
    before = {n: text(n) for n in ("hp_profile.json", "defrost_profile.json", copmap_job.RESULT_FILE)}
    fires = [dict(f) for f in fireplace.fires(fireplace.load_temps(), 48.0)]
    st = fireplace.load()
    st["fires"] = fires
    fireplace.save(st)
    assert len(fires) > 20 and store(ha).RT.min() == pytest.approx(21.0)
    res = choose(ha, "house", "pv", "dhw", "fireplace", "statistics")
    assert res["ok"] and [s["step"] for s in res["steps"]] == ["dhw_calib", "fireplace", "stats", "fit"]
    assert {n: text(n) for n in before} == before                       # not even read again
    g = store(ha)
    assert g.index.min() >= HA0 and set(g.RT.dropna().round(3)) == {25.0} and g.PV.max() == pytest.approx(2000.0)
    assert fit.history_days() == 60 and fit._read_json(fit._path(fit.META_FILE))["rebuild_requested"]
    temps = fireplace.load_temps()
    assert temps.index.min() >= HA0
    assert all(f["start"] >= HA0.isoformat() for f in fireplace.load()["fires"])
    dhw = json.loads(text(dhw_calib.RESULT_FILE))
    assert dhw["charges"] and min(c["start"] for c in dhw["charges"]) >= HA0.timestamp()
    assert datetime.fromisoformat(dhw["from"]) >= datetime.now(timezone.utc) - WINDOW - timedelta(minutes=5)
    assert min(stats.load()["hours"]) >= stats.hour_key(HA0)
    assert not import_job.areas_open()


def test_separated_heat_pump_relearns_within_the_window(ha, monkeypatch):
    long = hpprofile.load()["minutes"]
    real, starts = ha.get_history_bulk, []
    monkeypatch.setattr(ha, "get_history_bulk", lambda ids, s, e=None, timeout=0: (starts.append(s), real(ids, s, e))[1])
    res = choose(ha, "heat_pump")
    assert [s["step"] for s in res["steps"]] == ["hpprofile", "dfprofile", "copmap"] and res["ok"]
    assert 0 < hpprofile.load()["minutes"] < long / 5
    assert min(starts) >= datetime.now(timezone.utc) - WINDOW - timedelta(days=1)
    assert json.loads(text(copmap_job.RESULT_FILE))["intervals"] > 0
    assert dfprofile.relearn_since({}) is None and dfprofile.relearn_since({"events": [{"t": HA0.isoformat()}]}) == HA0
    assert store(ha).RT.min() == pytest.approx(21.0)                    # the house still uses the import


def test_back_to_keep_gives_the_same_again(ha):
    hours, minutes = dict(stats.load()["hours"]), hpprofile.load()["minutes"]
    rows, temps = len(store(ha)), len(fireplace.load_temps())
    choose(ha, *ii.AREAS)
    assert hpprofile.load()["minutes"] < minutes and len(stats.load()["hours"]) < len(hours)
    assert choose(ha)["ok"]
    assert hpprofile.load()["minutes"] == pytest.approx(minutes, rel=0.01)
    assert set(hours) <= set(stats.load()["hours"])
    assert len(store(ha)) == rows and len(fireplace.load_temps()) >= temps
    meta = fit._read_json(fit._path(fit.META_FILE))
    assert meta["compare_requested"] and model.compare_view()["available"]


def test_failed_step_stays_open_and_is_tried_again(ha, monkeypatch):
    ha._client.silent = True
    res = choose(ha, "heat_pump", "house")
    assert not res["ok"] and ii.load_manifest()["pending"] == ["heat_pump"]
    assert not import_job.areas_open()                                  # not every cycle ...
    monkeypatch.setattr(import_job, "_LAST_TRY", import_job.time.time() - import_job.RETRY_S - 1)
    assert import_job.areas_open()                                      # ... but later again
    ha._client.silent = False
    res = import_job.run(ha, "areas")
    assert res["ok"] and [s["step"] for s in res["steps"]] == ["hpprofile", "dfprofile", "copmap"]
    assert ii.load_manifest()["pending"] == []


def test_option_off_gives_the_import_back_by_itself(ha, monkeypatch):
    choose(ha, "house")
    config.set_option("import_areas", False)
    assert ii.wanted_separated() == [] and import_job.areas_open()
    seen = []
    monkeypatch.setattr(import_job, "run", lambda h, action: seen.append(action))
    assert import_job.maybe_start(ha)
    import_job._THREAD.join(5)
    assert seen == ["areas"]
    assert not settings.import_areas_save({"keep": []})["ok"]           # and no choice while it is off
    assert settings.import_view()["manifest"]["areas"] is None


def test_nothing_happens_without_a_choice(ha):
    assert config.DEFAULTS["import_areas"] is True and ii.wanted_separated() == []         # released in 0.142.0: on, all areas kept
    assert not import_job.areas_open() and all(r["keep"] for r in import_areas.view()["rows"])
    config.set_option("import_areas", False)
    assert not import_job.areas_open() and not import_job.maybe_start(ha)
    config.set_option("import_areas", True)
    assert not import_job.areas_open() and choose(ha) is None


def test_job_and_fit_do_not_overlap(ha, monkeypatch):
    import_job.request_apply("areas")
    monkeypatch.setattr(fit, "running", lambda: True)
    assert not import_job.maybe_start(ha) and os.path.exists(import_job.flag_path())
    monkeypatch.setattr(import_job, "running", lambda: True)
    config.set_option("two_node_fit_enabled", True)
    fit.request_run()
    assert fit.maybe_start() is None and os.path.exists(fit.flag_file())


def test_apply_keeps_the_choice(ha):
    choose(ha, "fireplace", "statistics")
    m = settings.mapping_from_body({"assign": ii.load_mapping()["assign"], "heating_only": False})
    assert m is not None and settings.import_save({"assign": m["assign"], "heating_only": False, "confirm": True}, apply=True)["ok"]
    os.remove(import_job.flag_path())
    assert import_job.run(ha, "apply")["ok"]
    assert ii.load_manifest()["separated"] == ["fireplace", "statistics"]
    assert fireplace.load_temps().index.min() >= HA0 and min(stats.load()["hours"]) >= stats.hour_key(HA0)
    assert hpprofile.load()["minutes"] > 0 and store(ha).RT.min() == pytest.approx(21.0)


def test_removing_the_import_forgets_its_fires(ha):
    st = fireplace.load()
    st["fires"] = [{"start": (T0 + timedelta(days=9)).isoformat(), "complete": True},
                   {"start": (HA0 + timedelta(days=1)).isoformat(), "complete": True}]
    fireplace.save(st)
    import_job.run(ha, "remove")
    assert [f["start"] for f in fireplace.load()["fires"]] == [(HA0 + timedelta(days=1)).isoformat()]


def test_old_seeds_do_not_come_back_into_a_separated_house(ha):
    seeds = os.path.join(fit.data_dir(), "seed", "imported")
    os.makedirs(seeds, exist_ok=True)
    g = store(ha)
    g[g.index < pd.Timestamp(HA0)].rename_axis("ts").to_csv(os.path.join(seeds, "old.csv"))
    for off, expected in (((), ["old.csv"]), (("house",), [])):
        ii.update_manifest(separated=list(off))
        fit._write_json(fit._path(fit.META_FILE), {"version": "older", "entities": fit.entity_map()})
        assert fit.run(do_ingest=False, do_fit=False)["seeds"] == expected
        for f in os.listdir(seeds):
            assert f == "old.csv"


def test_derived_valve_only_matters_while_the_house_uses_the_import(ha):
    man = ii.load_manifest()
    man["targets"]["return_valve_entities"] = {"derived_from": "x", "to": HA0.timestamp(), "file": "none.npz"}
    ii.update_manifest(targets=man["targets"])
    assert valves.known_from() is not None
    ii.update_manifest(separated=["house"])
    assert valves.known_from() is None


def test_checklist_and_card(ha):
    choose(ha, "house", "fireplace")
    v = settings.import_view()["manifest"]["areas"]
    rows = {r["key"]: r for r in v["rows"]}
    assert [r["key"] for r in v["rows"]] == list(ii.AREAS) and not v["open"]
    assert not rows["house"]["keep"] and rows["heat_pump"]["keep"]
    assert rows["house"]["source"] == f"nur Home Assistant, ab {HA0.astimezone().strftime('%d.%m.%Y')}"
    assert rows["heat_pump"]["source"].startswith("CSV ab ") and "Home Assistant ab" in rows["heat_pump"]["source"]
    assert "Betriebsstunden" in rows["heat_pump"]["amount"] and "Tage" in rows["statistics"]["amount"]
    assert export._import_part("manifest.json")["separated"] == ["house", "fireplace"]
    assert not model.compare_view()["available"]
    assert not settings.import_areas_save({"keep": ["garage"]})["ok"] and not settings.import_areas_save(None)["ok"]
    ii.remove_applied()
    assert import_areas.view() is None
    assert not settings.import_areas_save({"keep": []})["ok"]


def test_statistics_start_with_the_import(ha):
    """The import's start is in seconds; read as nanoseconds the first run began in 1970."""
    assert abs(stats.start_of_history() - pd.Timestamp(T0)) < pd.Timedelta(hours=1)
