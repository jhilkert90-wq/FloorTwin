"""0.39.0: a changed sensor rebuilds the fit data from HA history; the next fit starts fresh."""

import json
import os
from dataclasses import replace

import pandas as pd
import pytest

from floortwin import config, fit
from floortwin import data as tdd

from .test_fit import END, TRUE, _write_auto, store_cfg, synthetic_grid  # noqa: F401


@pytest.fixture
def entities():
    config.set_option("indoor_temp_entity", "sensor.room_old")
    config.set_option("outdoor_temp_entity", "sensor.out")
    config.set_option("outlet_temp_entity", "sensor.vl")
    config.set_option("inlet_temp_entity", "sensor.rl")
    config.set_option("thermal_power_entity", "sensor.p")
    yield
    config.set_option("indoor_temp_entity", "sensor.room_old")


def _run(monkeypatch, store_before, status="rejected"):
    seen = {}

    def fake_ingest(ha, store, now=None):
        seen["rows_in"] = len(store)
        new = synthetic_grid(TRUE, days=1.0, seed=3)
        return fit.upsert(store, new), {"status": "ok"}

    monkeypatch.setattr(fit, "ingest", fake_ingest)
    monkeypatch.setattr(fit, "fit_once", lambda store, now=None, fresh=False: seen.update(fresh=fresh) or {"status": status})
    summary = fit.run(do_ingest=True, do_fit=True, ha_client=object())
    return seen, summary


def test_changed_room_sensor_rebuilds_the_store(store_cfg, entities, monkeypatch):  # noqa: F811
    old = synthetic_grid(TRUE, days=3.0)
    fit.save_store(old)                                     # meta now holds sensor.room_old
    seed_dir = os.path.join(fit.data_dir(), "seed", "imported")
    os.makedirs(seed_dir, exist_ok=True)
    old.to_csv(os.path.join(seed_dir, "old.csv.gz"), compression="gzip")
    config.set_option("indoor_temp_entity", "sensor.room_new")
    seen, summary = _run(monkeypatch, old)
    assert seen["rows_in"] == 0                             # nothing of the old sensor kept
    assert summary["sensor_change"] == {"room": ["sensor.room_old", "sensor.room_new"]}
    assert seen["fresh"] is True
    assert summary["seeds"] == []                           # old seeds are not re-imported
    meta = json.load(open(os.path.join(fit.data_dir(), fit.META_FILE)))
    assert meta["entities"]["room"] == "sensor.room_new" and meta["fresh_fit_pending"] is True
    # the next night (fit still not accepted): incremental again, but the fit stays fresh
    seen2, summary2 = _run(monkeypatch, None)
    assert seen2["rows_in"] > 0 and "sensor_change" not in summary2 and seen2["fresh"] is True


def test_fresh_mode_ends_after_an_s0_only_run(store_cfg, entities, monkeypatch):  # noqa: F811
    # 0.78.2: after a rebuild the first written run (here only s0) ends the lenient fresh mode
    fit.save_store(synthetic_grid(TRUE, days=3.0))
    config.set_option("indoor_temp_entity", "sensor.room_new")
    seen, _ = _run(monkeypatch, None, status="s0_updated")
    assert seen["fresh"] is True
    meta = json.load(open(os.path.join(fit.data_dir(), fit.META_FILE)))
    assert meta["fresh_fit_pending"] is False
    seen2, _ = _run(monkeypatch, None)
    assert seen2["fresh"] is False


def test_unchanged_sensors_keep_the_incremental_ingest(store_cfg, entities, monkeypatch):  # noqa: F811
    fit.save_store(synthetic_grid(TRUE, days=3.0))
    seen, summary = _run(monkeypatch, None)
    assert seen["rows_in"] > 0 and "sensor_change" not in summary and seen["fresh"] is False


def test_old_meta_without_entities_is_no_change():
    assert fit.sensor_changes({"version": tdd.DATA_RULES_VERSION}) == {}


def test_fresh_fit_skips_the_step_limit(store_cfg, monkeypatch):  # noqa: F811
    config.set_option("two_node_params_source", "auto")
    start = replace(TRUE, cr=TRUE.cr * 1.6, u=TRUE.u * 1.5, s0=1.0)
    _write_auto(start)
    monkeypatch.setattr(tdd, "fit", lambda *a, **k: TRUE)
    limited = fit.fit_once(synthetic_grid(TRUE))
    _write_auto(start)
    fresh = fit.fit_once(synthetic_grid(TRUE), fresh=True)
    assert fresh["fresh_after_sensor_change"] is True
    assert fresh["status"] == "accepted", fresh["reasons"]
    assert fresh["params_new"]["cr"] == pytest.approx(TRUE.cr, rel=1e-3)
    assert limited.get("clipped") or limited["status"] != "accepted"
