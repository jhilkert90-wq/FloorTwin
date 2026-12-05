"""InfluxDB history import (0.40.0): reading, analysis, cleaning, room combination, substitutes,
day classes, history overlay and the apply job."""

import gzip
import json
import os
from datetime import datetime, timedelta, timezone

import numpy as np
import pandas as pd
import pytest

from floortwin import config, fit, hpprofile, history_overlay, import_job
from floortwin import influx_import as ii

T0 = datetime(2026, 1, 10, tzinfo=timezone.utc)


@pytest.fixture(autouse=True)
def _utc(monkeypatch):
    monkeypatch.setenv("TZ", "UTC")
    import time
    time.tzset()
    history_overlay.reset_cache()
    yield
    history_overlay.reset_cache()


def ns(dt):
    return int(dt.timestamp()) * 10**9


def write(path, lines):
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return str(path)


def influx1(rows):
    """``name,tags,time,value`` as ``influx -format csv ... GROUP BY entity_id`` writes it."""
    out, last = [], None
    for unit, ent, dt, v in rows:
        if (unit, ent) != last:
            out.append("name,tags,time,value")      # the CLI repeats the header per series
            last = (unit, ent)
        out.append(f"{unit},entity_id={ent},{ns(dt)},{v}")
    return out


# -- reading ------------------------------------------------------------------------------------------
def test_influx1_with_tags_and_ns(tmp_path):
    p = write(tmp_path / "a.csv", influx1([("°C", "room_a", T0, 21.0), ("°C", "room_a", T0 + timedelta(minutes=5), 21.5),
                                           ("W", "pth", T0, 3000)]))
    series, layouts = ii.read_files([p])
    assert layouts["a.csv"] == "influx1"
    assert series["room_a"]["unit"] == "°C"
    assert series["room_a"]["t"][0] == T0.timestamp()
    assert list(series["room_a"]["v"]) == [21.0, 21.5]
    assert series["pth"]["unit"] == "W"


def test_influx1_two_fields_and_domain(tmp_path):
    p = write(tmp_path / "w.csv", ["name,time,domain,entity_id,humidity,value",
                                   f"°C,{ns(T0)},weather,home,80,3.5",
                                   f"°C,{ns(T0 + timedelta(hours=1))},weather,home,85,3.0"])
    series, _ = ii.read_files([p])
    assert list(series["weather.home"]["v"]) == [3.5, 3.0]
    assert list(series["weather.home.humidity"]["v"]) == [80.0, 85.0]


def test_influx2_annotated(tmp_path):
    p = write(tmp_path / "b.csv", ["#datatype,string,long,dateTime:RFC3339,double,string,string,string",
                                   ",result,table,_time,_value,_field,_measurement,entity_id",
                                   ",,0,2026-01-10T00:00:00Z,1.5,value,°C,outdoor",
                                   ",,0,2026-01-10T00:10:00Z,1.0,value,°C,outdoor"])
    series, layouts = ii.read_files([p])
    assert layouts["b.csv"] == "influx2"
    assert list(series["outdoor"]["v"]) == [1.5, 1.0]
    assert series["outdoor"]["unit"] == "°C"


def test_wide_and_on_off_and_gzip(tmp_path):
    raw = "time,Abtauung,PV\n2026-01-10 00:00:00,off,\"1,5\"\n2026-01-10 00:01:00,on,2\n"
    p = tmp_path / "c.csv.gz"
    with gzip.open(p, "wt", encoding="utf-8") as fh:
        fh.write(raw)
    series, layouts = ii.read_files([str(p)])
    assert layouts["c.csv.gz"] == "wide"
    assert list(series["Abtauung"]["v"]) == [0.0, 1.0]
    assert list(series["PV"]["v"]) == [1.5, 2.0]


def test_series_merge_across_files_without_duplicates(tmp_path):
    a = write(tmp_path / "a.csv", influx1([("°C", "room_a", T0, 21.0), ("°C", "room_a", T0 + timedelta(minutes=5), 21.2)]))
    b = write(tmp_path / "b.csv", influx1([("°C", "room_a", T0 + timedelta(minutes=5), 21.2),
                                           ("°C", "room_a", T0 + timedelta(minutes=10), 21.4)]))
    series, _ = ii.read_files([b, a])
    assert len(series["room_a"]["t"]) == 3
    assert np.all(np.diff(series["room_a"]["t"]) > 0)
    assert sorted(series["room_a"]["files"]) == ["a.csv", "b.csv"]


# -- gaps and outliers ------------------------------------------------------------------------------
def test_gaps_analog_binary_and_global():
    t = np.arange(0, 600 * 60, 60.0)
    t = np.concatenate([t, t[-1] + 3 * 3600 + np.arange(0, 600, 60.0)])
    assert len(ii.gaps(t, binary=False)) == 1
    assert ii.gaps(t, binary=True) == []                 # HA writes binaries only on change
    g = ii.global_gaps({"a": {"t": t}, "b": {"t": t + 30}})
    assert len(g) == 1 and g[0][1] - g[0][0] > 3 * 3600 - 120


def test_clean_marks_gap_as_unavailable():
    t = np.concatenate([np.arange(0, 3600, 60.0), 5 * 3600 + np.arange(0, 3600, 60.0)])
    v = np.full(len(t), 20.0)
    t2, v2, st = ii._clean(t, v, "temp", [])
    assert np.isnan(v2).sum() == 1 and st["gaps"] == 1
    i = int(np.where(np.isnan(v2))[0][0])
    assert t2[i] < 5 * 3600


def test_outliers_room_spike_removed_defrost_dip_kept():
    t = np.arange(0, 120 * 60, 60.0)
    v = 21.0 + 0.01 * np.arange(len(t))
    v[60] = 85.0
    assert ii.outliers(t, v, "room")[60]
    assert not ii.outliers(t, v, "temp")[60]             # heat pump temperatures jump for real (BT16, BT53)
    assert ii.outliers(t, v, "room").sum() == 1
    p = np.full(len(t), 3000.0)
    p[50:55] = -5000.0
    assert not ii.outliers(t, p, "power").any()


# -- rooms -------------------------------------------------------------------------------------------
def test_combine_rooms_mean_and_median_with_missing_room():
    t = np.arange(0, 4 * 3600, 60.0)
    a = (t, np.full(len(t), 20.0))
    b = (t, np.full(len(t), 21.0))
    c = (t[:30], np.full(30, 25.0))                     # this room stops after 30 minutes
    tm, vm = ii.combine_rooms([a, b, c], "mean")
    s = pd.Series(vm, index=tm)
    assert s.iloc[0] == pytest.approx(22.0)
    assert s.asof(3 * 3600) == pytest.approx(20.5)      # room c dropped out after its gap time
    _, vmed = ii.combine_rooms([a, b, c], "median")
    assert vmed[0] == pytest.approx(21.0)


# -- substitutes -------------------------------------------------------------------------------------
def _minutes(n, value):
    t = np.arange(n) * 60.0 + T0.timestamp()
    return t, np.asarray(value, dtype=float) if np.ndim(value) else np.full(n, float(value))


def test_defrost_from_negative_heat():
    heat = np.full(60, 4000.0)
    heat[20:26] = -3000.0
    heat[40] = -3000.0                                   # one minute is no defrost
    built = {"thermal_power_entity": _minutes(60, heat), "hp_compressor_frequency_entity": _minutes(60, 60.0)}
    d = ii.derive(built, {})["defrost_status_entity"]
    s = pd.Series(d["v"], index=d["t"])
    on = s[s == 1.0]
    assert len(on) == 1 and on.index[0] == T0.timestamp() + 20 * 60
    assert d["from"].startswith("Wärmeleistung")


def test_defrost_from_bt16_when_no_heat():
    bt16 = np.full(60, -6.0)
    bt16[10:18] = 9.0
    built = {"hp_evaporator_temperature_entity": _minutes(60, bt16),
             "hp_compressor_frequency_entity": _minutes(60, 50.0)}
    d = ii.derive(built, {})["defrost_status_entity"]
    s = pd.Series(d["v"], index=d["t"])
    assert s[s == 1.0].index[0] == T0.timestamp() + 10 * 60
    assert "BT16" in d["from"]


def test_fireplace_dhw_and_real_column_wins():
    temp = np.full(30, 30.0)
    temp[5:15] = 70.0
    dhw = np.zeros(30)
    dhw[20:25] = 2500.0
    built = {"fireplace_temp_entity": _minutes(30, temp), "helper:dhw_heat": _minutes(30, dhw),
             "defrost_status_entity": _minutes(30, 0.0), "thermal_power_entity": _minutes(30, -4000.0)}
    out = ii.derive(built, {})
    assert "defrost_status_entity" not in out            # the real column wins
    f = pd.Series(out["fireplace_status_entity"]["v"], index=out["fireplace_status_entity"]["t"])
    assert f[f == 1.0].index[0] == T0.timestamp() + 5 * 60
    w = pd.Series(out["dhw_status_entity"]["v"], index=out["dhw_status_entity"]["t"])
    assert w[w == 1.0].index[0] == T0.timestamp() + 20 * 60
    assert "fireplace_status_entity" not in ii.derive(dict(built), {"fireplace": False})


def test_hpprofile_skips_defrost_without_sensor():
    idx = pd.date_range(T0, periods=40, freq="1min")
    freq = [(t, 60.0) for t in idx[:1]]
    heat = [(idx[0], 4000.0), (idx[20], -3000.0), (idx[25], 4000.0)]
    df = hpprofile.minute_frame({"freq": freq, "power_w": heat, "source": [(idx[0], 0.0)]}, idx[0], idx[-1])
    assert df["defrost"].iloc[21] == 1.0 and df["defrost"].iloc[10] == 0.0


# -- end to end: files → analyse → mapping → build → overlay → job -------------------------------------
def _year_files(tmp_path):
    """Three rooms, outdoor, heat in two files; 3 winter days and 2 summer days."""
    rows_a, rows_b = [], []
    days = [T0 + timedelta(days=i) for i in range(3)] + [datetime(2026, 7, 1, tzinfo=timezone.utc) + timedelta(days=i)
                                                          for i in range(2)]
    for d in days:
        summer = d.month == 7
        for m in range(0, 24 * 60, 10):
            dt = d + timedelta(minutes=m)
            rows_a.append(("°C", "room_a", dt, 20.0 + (m % 20) / 100))
            rows_a.append(("°C", "room_b", dt, 21.0))
            rows_a.append(("°C", "room_c", dt, 24.0))
            rows_b.append(("°C", "outdoor", dt, 22.0 if summer else 0.0))
            rows_b.append(("kW", "pth", dt, 0.0 if summer else 3.0))
    rows_a.sort(key=lambda r: (r[1], r[2]))
    rows_b.sort(key=lambda r: (r[1], r[2]))
    os.makedirs(ii.files_dir(), exist_ok=True)
    write(tmp_path / "x", [])
    with open(os.path.join(ii.files_dir(), "rooms.csv"), "w") as fh:
        fh.write("\n".join(influx1(rows_a)))
    ii.save_upload("energy.csv", "\n".join(influx1(rows_b)).encode())


@pytest.fixture
def applied(tmp_path):
    config.set_option("outdoor_temp_entity", "sensor.outdoor")
    _year_files(tmp_path)
    analysis = ii.analyse()
    ids = {r["id"]: r for r in analysis["series"]}
    assert set(ids) == {"room_a", "room_b", "room_c", "outdoor", "pth"}
    assert ids["outdoor"]["suggested"] == "outdoor_temp_entity"
    assert ids["pth"]["suggested"] == "thermal_power_entity" and ids["pth"]["factor"] == 1000.0
    m = ii.load_mapping()
    for r in ("room_a", "room_b", "room_c"):
        m["assign"][r] = {"target": "indoor_temp_entity", "factor": 1.0}
    m["rt_method"] = "median"
    ii.save_mapping(m)
    res = ii.build()
    assert res["status"] == "ok"
    return res


def test_mapping_round_trip(applied):
    m = ii.load_mapping()
    assert m["rt_method"] == "median" and m["saved_at"]
    assert m["assign"]["room_c"]["target"] == "indoor_temp_entity"


def test_build_combines_rooms_and_leaves_summer_out(applied):
    man = ii.load_manifest()
    assert man["days_heating"] == 3 and man["days_neutral"] >= 2 and man["days_cooling"] == 0
    assert man["day_classes"]["2026-07-01"] == "neutral"
    assert man["targets"]["indoor_temp_entity"]["combined"] == "median"
    assert man["targets"]["indoor_temp_entity"]["entity"] == "sensor.room"
    assert "defrost_status_entity" in man["targets"]           # derived from the heat (no defrosts)
    rows = history_overlay.imported("indoor_temp_entity", T0.timestamp() + 3600, T0.timestamp() + 7200)
    assert rows and all(v == pytest.approx(21.0) for _, v in rows)   # median of 20.x, 21, 24
    summer = datetime(2026, 7, 1, 12, tzinfo=timezone.utc).timestamp()
    rows = history_overlay.imported("outdoor_temp_entity", summer, summer + 3600)
    assert rows and all(np.isnan(v) for _, v in rows)


class FakeHA:
    def __init__(self):
        self.calls = []

    def get_history_bulk(self, ids, start, end=None, timeout=120):
        self.calls.append(list(ids))
        before = (T0 - timedelta(hours=2)).isoformat()
        inside = (T0 + timedelta(hours=5)).isoformat()
        return [[{"entity_id": e, "state": "19.0", "last_changed": before},
                 {"entity_id": e, "state": "99.0", "last_changed": inside}] for e in ids]

    def get_attribute_history(self, entity_id, attribute, start, end=None, timeout=120):
        return [((T0 - timedelta(hours=1)).isoformat(), 70.0)]

    def get_all_states(self):
        return []


def test_overlay_replaces_inside_and_keeps_outside(applied):
    ha = FakeHA()
    ov = history_overlay.HistoryOverlay(ha)
    raw = ov.get_history_bulk(["sensor.room"], T0 - timedelta(hours=3), T0 + timedelta(hours=6))
    states = [r["state"] for r in raw[0]]
    assert "19.0" in states and "99.0" not in states
    assert ha.calls == [["sensor.room"]]
    parsed = fit.parse_history(raw, {"t_room": "sensor.room"})["t_room"]
    assert parsed[0][1] == 19.0 and parsed[-1][1] == pytest.approx(21.0)
    assert ov.get_all_states() == []                     # everything else is delegated


def test_overlay_skips_ha_when_inside_and_passes_other_entities(applied):
    ha = FakeHA()
    ov = history_overlay.HistoryOverlay(ha)
    raw = ov.get_history_bulk(["sensor.room", "sensor.outdoor"], T0 + timedelta(hours=1), T0 + timedelta(hours=2))
    assert ha.calls == [] and len(raw) == 2
    ov.get_history_bulk(["sensor.supply"], T0, T0 + timedelta(hours=1))
    assert ha.calls == [["sensor.supply"]]


def test_overlay_follows_renamed_entity(applied):
    config.set_option("indoor_temp_entity", "sensor.rt_mean")
    ha = FakeHA()
    raw = history_overlay.HistoryOverlay(ha).get_history_bulk(["sensor.rt_mean"], T0 + timedelta(hours=1),
                                                              T0 + timedelta(hours=2))
    assert ha.calls == [] and raw[0][0]["entity_id"] == "sensor.rt_mean"


def test_overlay_attribute_humidity(tmp_path):
    config.set_option("openweathermap_temp_entity", "weather.home")
    os.makedirs(ii.files_dir(), exist_ok=True)
    lines = ["name,time,domain,entity_id,humidity,value"]
    for m in range(0, 600, 10):
        lines.append(f"°C,{ns(T0 + timedelta(minutes=m))},weather,home,{80 + m % 3},1.0")
    ii.save_upload("w.csv", "\n".join(lines).encode())
    an = ii.analyse()
    row = next(r for r in an["series"] if r["id"] == "weather.home.humidity")
    assert row["suggested"] == "openweathermap_temp_entity#humidity"
    m = ii.load_mapping()
    m["heating_only"] = False
    assert ii.build(m)["status"] == "ok"
    out = history_overlay.HistoryOverlay(FakeHA()).get_attribute_history(
        "weather.home", "humidity", T0 - timedelta(hours=2), T0 + timedelta(hours=2))
    assert out[0][1] == 70.0 and 80.0 <= out[-1][1] <= 82.0


def test_no_import_passes_straight_through():
    ha = FakeHA()
    raw = history_overlay.HistoryOverlay(ha).get_history_bulk(["sensor.room"], T0, T0 + timedelta(hours=6))
    assert [r["state"] for r in raw[0]] == ["19.0", "99.0"]


def test_create_ha_client_is_wrapped(monkeypatch):
    from floortwin import ha
    monkeypatch.delenv("SUPERVISOR_TOKEN", raising=False)
    assert isinstance(ha.create_ha_client(), history_overlay.HistoryOverlay)


# -- the apply job ----------------------------------------------------------------------------------
def test_request_apply_and_maybe_start(applied, monkeypatch):
    seen = []
    monkeypatch.setattr(import_job, "run", lambda ha, action: seen.append(action))
    assert not import_job.maybe_start(FakeHA())
    import_job.request_apply("remove")
    assert import_job.load_status()["state"] == "requested"
    assert import_job.maybe_start(FakeHA())
    import_job._THREAD.join(5)
    assert seen == ["remove"] and not os.path.exists(import_job.flag_path())


def test_run_rebuilds_fit_and_relearns_from_import_start(applied, monkeypatch):
    from floortwin import copmap_job, dfprofile, dhw_calib, fireplace
    calls = {}
    monkeypatch.setattr(hpprofile, "update", lambda ha, since=None, reset=False: calls.setdefault("hp", (since, reset)))
    monkeypatch.setattr(dfprofile, "update", lambda ha, since=None, reset=False: calls.setdefault("df", (since, reset)))
    monkeypatch.setattr(copmap_job, "relearn", lambda ha, since=None: calls.setdefault("cop", since))
    monkeypatch.setattr(dhw_calib, "calibrate", lambda ha, since=None: {"status": "error", "reason": "x"})
    monkeypatch.setattr(fireplace, "fetch", lambda ha, reset=False: calls.setdefault("fire", reset))
    st = import_job.run(FakeHA(), "apply")
    assert st["state"] == "done" and not st["ok"]        # dhw_calib failed, the others ran
    assert [s["step"] for s in st["steps"]] == ["build", "hpprofile", "dfprofile", "copmap", "dhw_calib",
                                                 "fireplace", "fit"]
    assert calls["hp"] == (T0, True) and calls["cop"] == T0 and calls["fire"] is True
    meta = fit._read_json(fit._path(fit.META_FILE))
    assert meta["rebuild_requested"] and meta["compare_requested"]
    assert os.path.exists(fit.flag_file())
    st = import_job.run(FakeHA(), "remove")
    assert ii.load_manifest() is None and st["steps"][0]["step"] == "remove"
    assert calls["hp"] == (T0, True)                      # setdefault: first call kept


# -- dashboard ---------------------------------------------------------------------------------------
def test_labels_cover_all_targets():
    import sys
    sys.path.insert(0, os.path.join(os.path.dirname(ii.__file__), "dashboard"))
    import import_page
    assert set(import_page.LABELS) == set(ii.TARGETS)


def test_dashboard_import_page(applied, tmp_path, monkeypatch):
    from streamlit.testing.v1 import AppTest
    opts_file = tmp_path / "options.json"
    opts_file.write_text(json.dumps(config.OPTIONS))
    monkeypatch.setenv("FLOORTWIN_OPTIONS", str(opts_file))
    monkeypatch.setattr(config, "OPTIONS_FILE", str(opts_file))
    monkeypatch.delenv("SUPERVISOR_TOKEN", raising=False)
    at = AppTest.from_file(os.path.join(os.path.dirname(ii.__file__), "dashboard", "app.py"), default_timeout=60)
    at.session_state["page"] = "Datenimport"
    at.run()
    assert not at.exception
    assert any(h.value.startswith("Datenimport") for h in at.header)
    assert any(r.label.startswith("Raumtemperatur aus 3") for r in at.radio)
    next(b for b in at.button if b.label == "Speichern").click().run()
    assert not at.exception
    assert ii.load_mapping()["assign"]["room_a"]["target"] == "indoor_temp_entity"


def test_hpprofile_learns_whole_import_at_equal_weight():
    import sys
    sys.path.insert(0, os.path.dirname(__file__))
    from test_hpprofile import HistoryHA, build_events
    config.set_option("hp_compressor_frequency_entity", "sensor.cpr_hz")
    config.set_option("two_node_fit_window_days", 3)
    blocks = [(5, 0.0, -10.0, False, False), (600, ("s", 2), -10.0, False, False),
              (2 * 24 * 60, 0.0, -10.0, False, False),             # silence until the window starts
              (600, ("s", 2), 0.0, False, False), (2 * 24 * 60, 0.0, 0.0, False, False)]
    ev, end = build_events(blocks)
    ids = {"freq": "sensor.cpr_hz", "power_w": "sensor.pth", "source": "sensor.outdoor",
           "dhw": "binary_sensor.dhw", "defrost": "binary_sensor.defrost"}
    since = ev["freq"][0][0].to_pydatetime()
    info = hpprofile.update(HistoryHA(ev, ids), now=end.to_pydatetime(), since=since, reset=True)
    assert info["status"] == "ok"
    bins = hpprofile.load()["bins"]
    cold = sum(b["n"] for k, b in bins.items() if float(k.split("|")[1]) < -5)
    mild = sum(b["n"] for k, b in bins.items() if float(k.split("|")[1]) > -5)
    assert cold > 0 and mild > 0
    assert cold / mild == pytest.approx(1.0, rel=0.1)        # owner 0.41.0: all data count the same



# -- 0.41.0: the owner's real layout -----------------------------------------------------------------
def test_wide_like_sensordaten_with_empty_cells(tmp_path):
    p = write(tmp_path / "sensordaten.csv", [
        "time,AT,Pth,Pth_WW,Leer,RT_K1",
        "2026-09-01T00:01:40.141200Z,12.8,0.0,,,22.5",
        "2026-09-01T00:03:40.141151Z,12.6,\"1,5\",0.0,,",
        "2026-09-01T00:05:40.146507Z,,3000,-7601.0,,22.6"])
    series, layouts = ii.read_files([p])
    assert layouts["sensordaten.csv"] == "wide"
    assert "Leer" not in series                                    # an empty column is no series
    assert list(series["AT"]["v"]) == pytest.approx([12.8, 12.6])
    assert list(series["Pth"]["v"]) == pytest.approx([0.0, 1.5, 3000.0])
    assert len(series["RT_K1"]["t"]) == 2
    assert series["AT"]["t"][0] == pytest.approx(datetime(2026, 9, 1, 0, 1, 40, 141200, tzinfo=timezone.utc).timestamp())


def test_ha_history_csv(tmp_path):
    p = write(tmp_path / "history_pv.csv", ["entity_id,state,last_changed",
                                            "sensor.pv_leistung,0,2026-09-30T22:00:00.000Z",
                                            "sensor.pv_leistung,unavailable,2026-09-30T23:00:00.000Z",
                                            "sensor.pv_leistung,1200,2026-10-01T09:00:00.000Z",
                                            "binary_sensor.x,on,2026-10-01T09:00:00.000Z"])
    series, layouts = ii.read_files([p])
    assert layouts["history_pv.csv"] == "ha_history"
    assert list(series["sensor.pv_leistung"]["v"]) == [0.0, 1200.0]
    assert list(series["binary_sensor.x"]["v"]) == [1.0]


def test_suggestions_from_legacy_column_names():
    assert ii.suggest("AT") == "outdoor_temp_entity"
    assert ii.suggest("Pth_WW") == "helper:dhw_heat"                # helpers always
    assert ii.suggest("Pth_PC") == "helper:cooling_heat"
    assert ii.suggest("passiv_Pth") is None
    assert ii.suggest("RT") == "indoor_temp_entity"
    assert ii.suggest("RT_K1") is None                              # single rooms: the owner decides
    assert ii.suggest("Hz") is None                                 # frequency option not configured
    config.set_option("hp_compressor_frequency_entity", "sensor.cpr_hz")
    assert ii.suggest("Hz") == "hp_compressor_frequency_entity"
    assert ii.suggest("sensor.pv") == "pv_power_entity"             # the entity match first


def test_weighted_room_mean_and_median():
    t = np.arange(0, 3600, 60.0)
    rooms = [(t, np.full(len(t), 20.0)), (t, np.full(len(t), 22.0)), (t, np.full(len(t), 23.0))]
    _, vm = ii.combine_rooms(rooms, "mean", [2.0, 1.0, 1.0])
    assert vm[0] == pytest.approx((40 + 22 + 23) / 4)
    _, vmed = ii.combine_rooms(rooms, "median", [3.0, 1.0, 1.0])
    assert vmed[0] == pytest.approx(20.0)
    _, v0 = ii.combine_rooms(rooms, "mean", [0.0, 1.0, 1.0])       # weight 0 = left out
    assert v0[0] == pytest.approx(22.5)
    m = np.array([[1.0, np.nan, 3.0], [np.nan, np.nan, np.nan]])
    out = ii.weighted_median(m, np.array([1.0, 1.0, 1.0]))
    assert out[0] in (1.0, 3.0) and np.isnan(out[1])


def test_dhw_bridges_a_defrost_inside_the_charge():
    heat = np.zeros(120)
    heat[10:30] = 6000.0
    heat[30:38] = -7000.0                                           # defrost during the charge
    heat[38:60] = 6000.0
    out = ii.derive({"helper:dhw_heat": _minutes(120, heat)}, {})["dhw_status_entity"]
    s = pd.Series(out["v"], index=out["t"])
    assert (s == 1.0).sum() == 1 and (s == 0.0).sum() == 2          # one charge, not two
    assert s[s == 0.0].index[-1] == T0.timestamp() + 60 * 60


def test_cooling_days_stored_and_served_on_request(tmp_path):
    rows = []
    for d, out_c, heat_kw, cool_kw in ((T0, 0.0, 3.0, 0.0),
                                       (datetime(2025, 7, 1, tzinfo=timezone.utc), 24.0, 0.0, 1.5),
                                       (datetime(2025, 9, 20, tzinfo=timezone.utc), 17.0, 0.0, 0.0)):
        for m in range(0, 24 * 60, 10):
            ts = (d + timedelta(minutes=m)).strftime("%Y-%m-%dT%H:%M:%SZ")
            rows.append(f"{ts},{out_c},{(heat_kw - cool_kw) * 1000},{heat_kw * 1000},{cool_kw * 1000}")
    ii.save_upload("s.csv", ("time,AT,Pth,Pth_H,Pth_PC\n" + "\n".join(sorted(rows))).encode())
    an = ii.analyse()
    assert {r["id"]: r["suggested"] for r in an["series"]}["Pth_PC"] == "helper:cooling_heat"
    assert ii.build()["status"] == "ok"
    man = ii.load_manifest()
    assert man["day_classes"]["2025-07-01"] == "cooling" and man["day_classes"]["2025-09-20"] == "neutral"
    assert man["day_classes"][T0.date().isoformat()] == "heating"
    summer = datetime(2025, 7, 1, 12, tzinfo=timezone.utc).timestamp()
    assert all(np.isnan(v) for _, v in history_overlay.imported("outdoor_temp_entity", summer, summer + 3600))
    with history_overlay.day_classes({"cooling"}):
        rows = history_overlay.imported("outdoor_temp_entity", summer, summer + 3600)
        assert rows and all(v == pytest.approx(24.0) for _, v in rows)
    with history_overlay.day_classes(history_overlay.ALL_CLASSES):
        sep = datetime(2025, 9, 20, 12, tzinfo=timezone.utc).timestamp()
        assert history_overlay.imported("outdoor_temp_entity", sep, sep + 600)[0][1] == pytest.approx(17.0)


def test_dhw_calibration_sees_all_days(applied, monkeypatch):
    from floortwin import copmap_job, dfprofile, dhw_calib, fireplace
    seen = {}
    monkeypatch.setattr(hpprofile, "update", lambda ha, since=None, reset=False: {})
    monkeypatch.setattr(dfprofile, "update", lambda ha, since=None, reset=False: {})
    monkeypatch.setattr(copmap_job, "relearn", lambda ha, since=None: {})
    monkeypatch.setattr(fireplace, "fetch", lambda ha, reset=False: {})
    summer = datetime(2026, 7, 1, 12, tzinfo=timezone.utc).timestamp()

    def calib(ha, since=None):
        seen["rows"] = history_overlay.imported("outdoor_temp_entity", summer, summer + 3600)
        return {"status": "ok"}
    monkeypatch.setattr(dhw_calib, "calibrate", calib)
    import_job.run(FakeHA(), "apply")
    assert seen["rows"] and all(v == pytest.approx(22.0) for _, v in seen["rows"])


def test_store_and_fit_window_follow_the_import(applied, monkeypatch):
    now = datetime(2026, 12, 5, tzinfo=timezone.utc)
    monkeypatch.setattr(fit, "_now", lambda: now)
    assert fit.import_start() == pd.Timestamp(T0)
    assert fit.history_days(now) > 300
    assert fit.window_days(now) == 60
    config.set_option("two_node_fit_use_import", True)
    assert fit.window_days(now) == fit.history_days(now)
    assert fit.stride(60) == 3 and fit.stride(330) > 3


def test_save_upload_streams_file_like_to_disk(tmp_path, monkeypatch):
    """0.41.1: a large upload is copied in blocks, not held in memory a second time."""
    import io
    monkeypatch.setattr(config, "DATA_DIR", str(tmp_path))
    monkeypatch.setattr(ii, "UPLOAD_BLOCK", 7)
    data = ("time,AT\n" + "\n".join(f"2025-06-01T00:{m:02d}:00Z,{m}.5" for m in range(60))).encode()
    src = io.BytesIO(data)
    src.read(10)                                   # the uploader may have moved the position
    path = ii.save_upload("big.csv", src)
    with open(path, "rb") as fh:
        assert fh.read() == data
    assert [f["name"] for f in ii.list_files()] == ["big.csv"]
    assert not any(n.endswith(".part") for n in os.listdir(ii.files_dir()))


def test_dashboard_allows_large_uploads():
    """Streamlit's default limit is 200 MB; the owner's exports are larger."""
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    with open(os.path.join(root, "app", "floortwin", "run.sh"), encoding="utf-8") as fh:
        assert "--server.maxUploadSize=1024" in fh.read()


def test_touching_hidden_days_give_no_duplicate_times():
    """0.41.2: a cooling day next to a neutral day made two rows at the same time (one NaN), and the
    COP map step failed with "'<' not supported between NoneType and float"."""
    day = 86400.0
    st = {"manifest": {"heating_only": True},
          "intervals": {"cooling": np.array([[day, 2 * day]]), "neutral": np.array([[2 * day, 3 * day]])}}
    ex = history_overlay._excluded(st)
    assert ex.tolist() == [[day, 3 * day]]
    t = np.arange(0.0, 4 * day, 3600.0)
    v = np.arange(len(t), dtype=float)
    ts, vs = history_overlay._apply_excluded(t, v, ex)
    assert np.all(np.diff(ts) > 0)
    assert np.isnan(vs[ts == day][0]) and vs[ts == 3 * day][0] == 72.0
    # even unmerged touching intervals never give duplicate times
    ts, _ = history_overlay._apply_excluded(t, v, np.array([[day, 2 * day], [2 * day, 3 * day]]))
    assert np.all(np.diff(ts) > 0)


def test_energies_with_equal_times_and_unknown_value():
    from floortwin import loadforecast as lf
    t0 = T0.timestamp()
    ev = {"power_w": [(t0, None), (t0, 3000.0), (t0 + 300, 3000.0)],
          "el_w": [(t0, 1000.0), (t0, None), (t0 + 300, 1000.0)]}
    en = lf.energies_from_events(ev, t0, t0 + 600)
    assert en is not None and en["heat_kwh"] == pytest.approx(0.5)


def test_copmap_relearn_starts_at_the_import(tmp_path, monkeypatch):
    """The dashboard button relearns the COP map from the whole import, not only the fit window."""
    import pandas as pd
    from floortwin import copmap_job
    monkeypatch.setattr(config, "DATA_DIR", str(tmp_path))
    starts = []

    class HA:
        def get_history_bulk(self, ids, start, end=None, timeout=120):
            starts.append(start)
            return []
    now = datetime(2026, 12, 5, tzinfo=timezone.utc)
    monkeypatch.setattr(fit, "import_start", lambda: pd.Timestamp("2025-06-19", tz="UTC"))
    res = copmap_job.relearn(HA(), now=now)
    assert res["status"] == "ok" and res["from"].startswith("2025-06-19")
    assert min(starts) < datetime(2025, 6, 19, tzinfo=timezone.utc)


# ---------------------------------------------------------------------------
# 0.43.1: basement temperature as the return valve substitute
# ---------------------------------------------------------------------------
def _flag(temp):
    idx = pd.date_range(T0, periods=len(temp), freq="1min")
    return ii.valve_from_basement(pd.Series(np.asarray(temp, dtype=float), index=idx)).to_numpy()


def test_rt_keller_is_offered_only_with_a_return_valve():
    config.set_option("return_valve_entities", "binary_sensor.keller_ug_hkv")
    try:
        assert ii.suggest("RT_Keller") == "helper:basement_temp"
        assert ii.suggest("sensor.temperatur_keller") == "helper:basement_temp"
        assert ii.suggest("binary_sensor.keller_ug_hkv") == "return_valve_entities"
    finally:
        config.set_option("return_valve_entities", "")
    assert ii.suggest("RT_Keller") is None


def test_valve_opens_below_20_with_hysteresis():
    temp = np.concatenate([np.full(30, 20.5), np.linspace(20.5, 19.8, 180), np.linspace(19.8, 20.15, 60),
                           np.full(30, 20.4)])                # slow cooling: the thermostat, not airing
    f = _flag(temp)
    assert not f[:150].any()
    assert f[160:269].all()                               # still open between 20.0 and 20.2
    assert not f[272:].any()


def test_valve_opens_when_the_basement_is_aired_until_it_recovers():
    temp = np.full(300, 21.0)
    temp[100:120] = np.linspace(21.0, 20.2, 20)           # 0.8 K in 20 min: airing
    temp[120:200] = np.linspace(20.2, 21.0, 80)
    f = _flag(temp)
    assert not f[:99].any() and f[110:190].all() and not f[205:].any()


def test_slow_fall_does_not_open_and_airing_is_capped():
    slow = np.linspace(21.5, 21.0, 180)                   # 0.5 K over 3 h
    assert not _flag(slow).any()
    temp = np.concatenate([np.full(20, 21.5), np.full(600, 20.6)])
    f = _flag(temp)
    assert 200 <= f.sum() <= ii.VALVE_DEFAULTS["max_min"] + 1


def test_derive_valve_from_basement_real_column_wins_and_agreement():
    temp = np.full(240, 21.0)
    temp[60:70] = np.linspace(21.0, 20.3, 10)
    temp[70:150] = np.linspace(20.3, 21.0, 80)
    built = {"helper:basement_temp": _minutes(240, temp)}
    d = ii.derive(dict(built), {})["return_valve_entities"]
    assert "Kellertemperatur" in d["from"] and 0.2 < d["open_share"] < 0.5
    assert d["agreement"] is None
    assert "return_valve_entities" not in ii.derive(dict(built), {"valve": False})
    real_v = np.zeros(120)
    real_v[0:30] = 1.0                                     # real valve known for the last 2 h only
    t_r = T0.timestamp() + 120 * 60 + np.arange(120) * 60.0
    built["return_valve_entities"] = (t_r, real_v)
    d = ii.derive(dict(built), {})["return_valve_entities"]
    s = pd.Series(d["v"], index=d["t"])
    assert s.loc[:T0.timestamp() + 119 * 60].iloc[-1] == 1.0              # derived before (held)
    assert s.loc[T0.timestamp() + 125 * 60:T0.timestamp() + 149 * 60].min() == 1.0  # real after
    assert d["agreement"]["minutes"] >= 60 and d["from"].startswith("Ventil-Spalte")


def test_mapping_keeps_valve_limits(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DATA_DIR", str(tmp_path))
    m = ii.load_mapping()
    assert m["valve"] == ii.VALVE_DEFAULTS and m["derive"]["valve"] is True
    ii.save_mapping(dict(m, valve=dict(m["valve"], cold_c=19.0)))
    assert ii.load_mapping()["valve"]["cold_c"] == 19.0
