"""Hydraulic balancing: store, daily job, revisions and the dashboard page."""

import json
import os
from datetime import datetime, timedelta, timezone

import pytest

from floortwin import balance as b
from floortwin import balance_job as bj
from floortwin import config

FIX = os.path.join(os.path.dirname(__file__), "fixtures", "balance_owner_nights.json")


def _setup():
    return b.Setup(rooms=[b.Room("A", "sensor.a", "regulate", 10), b.Room("B", "sensor.b", "regulate", 10)],
                   circuits=[b.Circuit("ca", "A", "D", "sensor.ra", 60, 0.5),
                             b.Circuit("cb", "B", "D", "sensor.rb", 60, 0.5, fully_open=True)],
                   distributors=[b.Distributor("D", "sensor.vl")])


class HistHA:
    """History: constant values per entity, A warmer than B; DHW on for the night of day 2."""

    def __init__(self, values, dhw_day=None):
        self.values, self.dhw_day, self.calls = values, dhw_day, 0

    def get_all_states(self):
        return {"input_number.target": {"state": "22.0"}}

    @staticmethod
    def get_state(entity, states, is_binary=False):
        return (states.get(entity) or {}).get("state")

    def get_history_bulk(self, ids, start, end=None, timeout=0):
        self.calls += 1
        out = []
        for e in ids:
            if e not in self.values:
                continue
            rows = [{"entity_id": e, "state": str(self.values[e]), "last_changed": start.isoformat()}]
            if e == "binary_sensor.dhw" and self.dhw_day and end.date() == self.dhw_day:
                rows.append({"entity_id": e, "state": "on",
                             "last_changed": (end - timedelta(hours=5)).isoformat()})
            out.append(rows)
        return out


VALUES = {"sensor.vl": 28.0, "sensor.ra": 25.0, "sensor.rb": 26.0, "sensor.a": 22.4, "sensor.b": 21.8,
          "sensor.outdoor": 0.0, "sensor.pth": 450.0, "binary_sensor.dhw": "off", "binary_sensor.fire": "off",
          "input_number.target": 22.0}


@pytest.fixture
def opts():
    config.set_option("dhw_status_entity", "binary_sensor.dhw")
    config.set_option("fireplace_status_entity", "binary_sensor.fire")
    config.set_option("outdoor_temp_entity", "sensor.outdoor")
    config.set_option("thermal_power_entity", "sensor.pth")
    config.set_option("target_indoor_temp_entity", "input_number.target")


def test_store_roundtrip_and_first_revision(opts):
    data = bj.load()
    assert bj.phase(data)["phase"] == "setup"
    since = datetime(2026, 11, 27, 8, 30, tzinfo=timezone.utc)
    bj.save_setup(data, _setup(), since)
    bj.save(data)
    data = bj.load()
    rev = bj.current_revision(data)
    assert rev["id"] == 1 and rev["flows"] == {"ca": 0.5, "cb": 0.5} and rev["fully_open"] == ["cb"]
    assert rev["settle_until"] == since.isoformat()           # the start state needs no settling


def test_daily_job_evaluates_nights_and_recommends(opts):
    data = bj.load()
    bj.save_setup(data, _setup(), datetime(2026, 11, 25, tzinfo=timezone.utc))
    bj.save(data)
    now = datetime(2026, 12, 2, 7, 0, tzinfo=timezone.utc)
    ha = HistHA(VALUES, dhw_day=datetime(2026, 11, 30).date())
    res = bj.run(ha, now)
    data = bj.load()
    assert res["status"] == "ok" and res["nights"] >= 5
    nights = data["nights"]
    assert nights["2026-12-01"]["valid"] and nights["2026-12-01"]["target"] == 22.0
    assert not nights["2026-11-30"]["valid"]                  # DHW most of the night
    assert data["summary"]["rooms"]["A"]["bias_rel"] == pytest.approx(0.3)
    rec = data["recommendation"]
    assert rec and rec["revision"] == 1
    by = {c["circuit"]: c for c in rec["circuits"]}
    assert by["ca"]["delta"] < 0 and by["cb"]["new"] <= 0.5   # B is fully open: only A goes down
    assert bj.phase(data, now)["phase"] == "recommendation"
    # second run the same day: nothing new to fetch
    calls = ha.calls
    assert bj.run(ha, now)["nights"] == 0 and ha.calls == calls


def test_new_revision_settles_and_assigns_nights(opts):
    data = bj.load()
    bj.save_setup(data, _setup(), datetime(2026, 11, 25, tzinfo=timezone.utc))
    now = datetime(2026, 12, 2, 7, 0, tzinfo=timezone.utc)
    data["recommendation"] = {"revision": 1, "rooms": {}, "spread_after": 0.1, "supply_change": 0.2}
    rev = bj.new_revision(data, {"ca": 0.4, "cb": 0.5}, ["cb"], now=now, note="Test")
    assert rev["id"] == 2 and rev["prediction"]["spread_after"] == 0.1
    assert data["recommendation"] is None
    assert bj.phase(data, now + timedelta(hours=1))["phase"] == "settling"
    assert bj.revision_for(data, now + timedelta(hours=11)) is None          # settling (12 h, 0.53.3)
    assert bj.revision_for(data, now + timedelta(hours=13)) == 2
    assert bj.revision_for(data, now - timedelta(days=2)) == 1
    assert bj.setup_with_revision(data).circuits[0].flow_lpm == 0.4


def test_maybe_run_once_a_day_and_flag(opts):
    data = bj.load()
    bj.save_setup(data, _setup(), datetime(2026, 11, 25, tzinfo=timezone.utc))
    bj.save(data)
    ha = HistHA(VALUES)
    tz = timezone(timedelta(hours=1))
    assert bj.maybe_run(ha, datetime(2026, 12, 2, 6, 5, tzinfo=tz)) is None       # before 06:15
    assert bj.maybe_run(ha, datetime(2026, 12, 2, 6, 20, tzinfo=tz))["status"] == "ok"
    assert bj.maybe_run(ha, datetime(2026, 12, 2, 9, 0, tzinfo=tz)) is None       # done today
    bj.request_run()
    assert bj.maybe_run(ha, datetime(2026, 12, 2, 9, 10, tzinfo=tz))["status"] == "ok"
    assert not os.path.exists(bj.flag_path())


def test_build_frame_holds_and_breaks_on_unavailable():
    import pandas as pd
    raw = [[{"entity_id": "sensor.x", "state": "1.0", "last_changed": "2026-12-01T23:00:00+00:00"},
            {"entity_id": "sensor.x", "state": "unavailable", "last_changed": "2026-12-02T00:00:00+00:00"},
            {"entity_id": "sensor.x", "state": "2.0", "last_changed": "2026-12-02T01:00:00+00:00"}]]
    f = bj.build_frame(raw, pd.Timestamp("2026-12-01T23:30:00+00:00"), pd.Timestamp("2026-12-02T01:30:00+00:00"))
    s = f["sensor.x"]
    assert s.iloc[0] == 1.0 and s.isna().sum() == 12 and s.iloc[-1] == 2.0


def test_dashboard_page_with_owner_data(tmp_path, monkeypatch):
    pytest.importorskip("streamlit")
    from streamlit.testing.v1 import AppTest
    with open(FIX, encoding="utf-8") as fh:
        fx = json.load(fh)
    data = bj.load()
    bj.save_setup(data, b.Setup.from_dict(fx["setup"]), datetime(2026, 11, 27, 8, 30, tzinfo=timezone.utc))
    for n in fx["nights"]:
        n = dict(n, revision=1, target=fx["target"])
        data["nights"][n["date"]] = n
    bj.refresh_recommendation(data)
    data["last_run"] = datetime.now(timezone.utc).isoformat()
    bj.save(data)
    opts_file = tmp_path / "options.json"
    opts_file.write_text(json.dumps(config.OPTIONS))
    monkeypatch.setenv("FLOORTWIN_OPTIONS", str(opts_file))
    monkeypatch.setattr(config, "OPTIONS_FILE", str(opts_file))
    monkeypatch.delenv("SUPERVISOR_TOKEN", raising=False)
    path = os.path.join(os.path.dirname(bj.__file__), "dashboard", "app.py")
    at = AppTest.from_file(path, default_timeout=120)
    at.session_state["page"] = "Heizkreise"
    at.run()
    assert not at.exception
    assert any("Empfehlung bereit" in i.value for i in at.info)
    assert any(b_.label == "Heizkreis-Daten exportieren (ZIP)" for b_ in at.get("download_button"))
    at.session_state["bal_goal"] = "equal"                        # 0.49.0: goal switch recomputes
    at.run()
    assert not at.exception and bj.load()["goal"] == "equal"
    assert bj.load()["recommendation"]["goal"] == "equal"
    at.session_state["bal_goal"] = "open"
    at.run()
    assert bj.load()["recommendation"]["goal"] == "open"
    at.button(key="bal_adopt").click().run()
    assert not at.exception
    data = bj.load()
    assert len(data["revisions"]) == 2 and data["recommendation"] is None
    assert data["revisions"][1]["flows"]["kueche_1"] == pytest.approx(0.5)    # the recommended value ("open")
    assert set(data["revisions"][1]["fully_open"]) == {"k1", "k2", "bad_allg", "bad_dusche", "bad_wc"}
    assert "kueche_1" in data["revisions"][1]["adjusted"] and "k1" not in data["revisions"][1]["adjusted"]
    assert data["revisions"][1]["all_read"] is False                  # 0.50.0: the box was not ticked


def test_page_without_setup_and_csv_import(tmp_path, monkeypatch):
    pytest.importorskip("streamlit")
    import sys
    sys.path.insert(0, os.path.join(os.path.dirname(bj.__file__), "dashboard"))
    import balance_page as bp
    df = bp.parse_setup_csv("Heizkreis;Etage;Raum;Länge geschätzt [m];Durchfluss [l/min];voll offen\n"
                                "K1;OG;Kind 1;110;1,2;ja\nAZ;EG;AZ;108;0,65;\n".encode())["circuits"]
    assert list(df["Kreis"]) == ["K1", "AZ"] and list(df["Durchfluss l/min"]) == [1.2, 0.65]
    assert list(df["voll offen"]) == [True, False] and list(df["Verteiler"]) == ["OG", "EG"]
    setup = bp.setup_from_frames(bp.rooms_frame(None), df, bp.dists_frame(None), {})
    assert setup.circuits[0].fully_open and setup.circuits[0].length_m == 110
    from streamlit.testing.v1 import AppTest
    opts_file = tmp_path / "options.json"
    opts_file.write_text(json.dumps(config.OPTIONS))
    monkeypatch.setenv("FLOORTWIN_OPTIONS", str(opts_file))
    monkeypatch.setattr(config, "OPTIONS_FILE", str(opts_file))
    monkeypatch.delenv("SUPERVISOR_TOKEN", raising=False)
    at = AppTest.from_file(os.path.join(os.path.dirname(bj.__file__), "dashboard", "app.py"), default_timeout=60)
    at.session_state["page"] = "Heizkreise"
    at.run()
    assert not at.exception
    assert any("Trage Räume" in i.value for i in at.info)


def _page_module():
    import sys
    sys.path.insert(0, os.path.join(os.path.dirname(bj.__file__), "dashboard"))
    import balance_page as bp
    return bp


SETUP_CSV = os.path.join(os.path.dirname(__file__), "fixtures", "balance_owner_setup.csv")


def test_full_setup_csv_roundtrip():
    pytest.importorskip("streamlit")
    bp = _page_module()
    with open(SETUP_CSV, "rb") as fh:
        imp = bp.parse_setup_csv(fh.read())
    assert len(imp["rooms"]) == 12 and len(imp["dists"]) == 2 and len(imp["circuits"]) == 18
    assert imp["settings"]["since"].isoformat() == "2026-11-27"
    extra = {k: v for k, v in imp["settings"].items() if k != "since"}
    setup = bp.setup_from_frames(imp["rooms"], imp["circuits"], imp["dists"], extra)
    assert setup.validate() == []
    assert setup.room("Ankleide/WF").role == "low_priority" and setup.room("Ankleide/WF").weight == 0.1
    assert setup.room("Flur EG").role == "passive" and setup.room("SZ").role == "ignore"
    assert {c.name for c in setup.circuits if c.fully_open} == {"k1", "k2", "bad_allg", "bad_dusche", "bad_wc"}
    assert setup.pump_speed_pct == 90 and setup.pump_speed_max_pct == 100 and sum(c.flow_lpm for c in setup.circuits) == pytest.approx(12.75)
    with open(FIX, encoding="utf-8") as fh:
        owner = b.Setup.from_dict(json.load(fh)["setup"])
    assert setup.to_dict()["circuits"] == owner.to_dict()["circuits"]
    again = bp.parse_setup_csv(bp.setup_to_csv(setup, imp["settings"]["since"]).encode())
    assert bp.setup_from_frames(again["rooms"], again["circuits"], again["dists"], extra).to_dict() == setup.to_dict()


def test_setup_csv_spreadsheet_padding_and_english_names():
    pytest.importorskip("streamlit")
    bp = _page_module()
    raw = ("[Rooms];;;;\nname;entity;role;area_m2;target_offset_k;weight\nA;sensor.a;regulate;10;;\n"
           "Hall;;passive;5;;\n;;;;\n[Distributors];;;;\nname;supply_entity;;;\nD;sensor.vl;;;\n"
           "[Circuits];;;;\ncircuit;room;distributor;return_entity;length_m;flow_lpm;fully_open\n"
           "ca;A;D;sensor.ra;60;0,5;x\n[Settings];;\nnight_start;23:30;\nPumpe jetzt %;85;\n").encode("utf-8-sig")
    imp = bp.parse_setup_csv(raw)
    setup = bp.setup_from_frames(imp["rooms"], imp["circuits"], imp["dists"], imp["settings"])
    assert [r.role for r in setup.rooms] == ["regulate", "passive"] and setup.rooms[0].weight == 1.0
    assert setup.circuits[0].fully_open and setup.circuits[0].min_flow_lpm == 0.3
    assert setup.night_start == "23:30" and setup.pump_speed_pct == 85 and setup.validate() == []


def test_page_csv_import_survives_save(tmp_path, monkeypatch):
    """Regression: imported tables were lost on the rerun triggered by "Einrichtung speichern"."""
    pytest.importorskip("streamlit")
    from streamlit.testing.v1 import AppTest
    opts_file = tmp_path / "options.json"
    opts_file.write_text(json.dumps(config.OPTIONS))
    monkeypatch.setenv("FLOORTWIN_OPTIONS", str(opts_file))
    monkeypatch.setattr(config, "OPTIONS_FILE", str(opts_file))
    monkeypatch.delenv("SUPERVISOR_TOKEN", raising=False)
    at = AppTest.from_file(os.path.join(os.path.dirname(bj.__file__), "dashboard", "app.py"), default_timeout=60)
    at.session_state["page"] = "Heizkreise"
    at.run()
    with open(SETUP_CSV, "rb") as fh:
        at.session_state["bal_pending_csv"] = fh.read()   # what "CSV übernehmen" stores
    at.run()
    assert not at.exception
    assert any("12 Räume, 2 Verteiler, 18 Heizkreise" in s.value for s in at.success)
    assert not at.warning                                  # complete and valid
    at.run()                                               # any other interaction keeps the tables
    at.button(key="bal_save").click().run()
    assert not at.exception
    data = bj.load()
    setup = bj.setup_of(data)
    assert len(setup.rooms) == 12 and len(setup.circuits) == 18 and setup.pump_speed_pct == 90
    assert data["revisions"][0]["since"].startswith("2026-11-2")   # local midnight of 27.11. in UTC
    assert data["revisions"][0]["flows"]["k1"] == pytest.approx(1.2)


def test_locked_nights_do_not_count_and_survive_a_reevaluation(opts):
    """0.49.0, owner: lock nights that do not fit (e.g. 15 guests in the living room)."""
    data = bj.load()
    bj.save_setup(data, _setup(), datetime(2026, 11, 25, tzinfo=timezone.utc))
    bj.save(data)
    now = datetime(2026, 12, 2, 7, 0, tzinfo=timezone.utc)
    ha = HistHA(VALUES)
    bj.run(ha, now)
    data = bj.load()
    valid = [k for k, n in data["nights"].items() if n["valid"]]
    assert len(valid) >= 5 and data["summary"]["nights"] == len(valid)
    for k in valid[:len(valid) - 2]:
        bj.set_excluded(data, k, True, "Besuch")
    bj.refresh_recommendation(data)
    assert data["summary"]["nights"] == 2 and data["recommendation"] is None    # fewer than MIN_NIGHTS
    assert bj.phase(data, now)["text"].endswith("2/3 gültige Nächte")
    bj.save(data)
    bj.run(ha, now, redo=True)                                     # re-evaluation keeps the locks
    data = bj.load()
    assert data["excluded_nights"][valid[0]] == "Besuch" and data["summary"]["nights"] == 2
    bj.set_excluded(data, valid[0], False)
    bj.refresh_recommendation(data)
    assert data["summary"]["nights"] == 3 and data["recommendation"]
    assert len(bj.nights_of(data, 1, with_excluded=True)) > len(bj.nights_of(data, 1))


def test_goal_is_stored_and_used(opts):
    with open(FIX, encoding="utf-8") as fh:
        fx = json.load(fh)
    data = bj.load()
    assert data["goal"] == "open"
    bj.save_setup(data, b.Setup.from_dict(fx["setup"]), datetime(2026, 11, 27, 8, 30, tzinfo=timezone.utc))
    for n in fx["nights"]:
        data["nights"][n["date"]] = dict(n, revision=1, target=fx["target"])
    open_rec = bj.refresh_recommendation(data)
    data["goal"] = "equal"
    eq = bj.refresh_recommendation(data)
    assert open_rec["goal"] == "open" and eq["goal"] == "equal" and eq["throttled"] > open_rec["throttled"]


def test_export_tables_and_raw_nights(opts):
    import io
    import zipfile

    data = bj.load()
    bj.save_setup(data, _setup(), datetime(2026, 11, 25, tzinfo=timezone.utc))
    bj.save(data)
    ha = HistHA(VALUES)
    bj.run(ha, datetime(2026, 12, 2, 7, 0, tzinfo=timezone.utc))
    data = bj.load()
    key = sorted(k for k, n in data["nights"].items() if n["valid"])[0]
    bj.set_excluded(data, key, True, "15 Personen im WZ")
    files = bj.export_tables(data)
    for name in ("balance.json", "setup_rooms.csv", "setup_circuits.csv", "revisions.csv", "nights.csv",
                 "nights_rooms.csv", "nights_circuits.csv", "summary_rooms.csv", "README.txt"):
        assert name in files, name
    assert "15 Personen im WZ" in files["nights.csv"] and "slope_rel_last" in files["nights_rooms.csv"]
    assert "heat_w" in files["nights_circuits.csv"] and "sensor.ra" in files["setup_circuits.csv"]
    raw = bj.raw_nights(ha, data, [key])
    f = raw[key]
    assert {"sensor.ra", "sensor.vl", "sensor.a", "window", "outdoor"} <= set(f.columns) and f["window"].any()
    from floortwin.dashboard import balance_page
    z = zipfile.ZipFile(io.BytesIO(balance_page.export_zip(data, raw)))
    assert f"raw/{key}.csv" in z.namelist() and "nights.csv" in z.namelist()


def test_pressure_coupling_is_learned_from_the_readings(opts):
    data = bj.load()
    bj.save_setup(data, _setup(), datetime(2026, 11, 25, tzinfo=timezone.utc))
    now = datetime(2026, 12, 2, 7, 0, tzinfo=timezone.utc)
    assert bj.learn_pressure(data) == {"D": 0.0}
    # ca opened 0.5 → 1.0, cb untouched but read 0.47: the pressure fell
    bj.new_revision(data, {"ca": 1.0, "cb": 0.47}, ["cb"], now=now, adjusted=["ca"], all_read=False)
    assert bj.learn_pressure(data) == {"D": 0.0}                       # not all meters read: nothing
    data["revisions"][-1]["all_read"] = True
    eps = bj.learn_pressure(data)["D"]
    assert -0.2 < eps < -0.08 and data["pressure"]["D"]["samples"][0]["circuits"] == 1
    # a tiny change of the total teaches nothing; the learned value goes into the recommendation
    bj.new_revision(data, {"ca": 1.01, "cb": 0.47}, ["cb"], now=now + timedelta(days=3), adjusted=["ca"], all_read=True)
    bj.learn_pressure(data)
    assert len(data["pressure"]["D"]["samples"]) == 1
    files = bj.export_tables(data)
    assert "pressure_samples.csv" in files and "adjusted" in files["revisions.csv"]


def test_a_stored_36_hour_settling_is_shortened_on_load(opts):
    """0.53.3: owner 2026-12-09 – 12 h settling; a revision stored with 36 h counts after 12 h."""
    data = bj.load()
    bj.save_setup(data, _setup(), datetime(2026, 11, 25, tzinfo=timezone.utc))
    now = datetime(2026, 12, 8, 9, 0, tzinfo=timezone.utc)
    rev = bj.new_revision(data, {"ca": 0.4, "cb": 0.5}, ["cb"], now=now)
    rev["settle_until"] = (now + timedelta(hours=36)).isoformat()        # as stored before 0.53.3
    bj.save(data)
    data = bj.load()
    assert data["revisions"][1]["settle_until"] == (now + timedelta(hours=12)).isoformat()
    assert data["revisions"][0]["settle_until"] == data["revisions"][0]["since"]
    assert bj.revision_for(data, datetime(2026, 12, 8, 21, 0, tzinfo=timezone.utc)) == 2   # the same night


def test_an_early_run_does_not_block_the_daily_run(opts):
    # 0.61.1, owner 2026-12-10: a run at 06:10 (night not over) set last_run, the 06:15 run never came
    data = bj.load()
    bj.save_setup(data, _setup(), datetime(2026, 11, 25, tzinfo=timezone.utc))
    bj.save(data)
    ha = HistHA(VALUES)
    tz = timezone(timedelta(hours=1))
    bj.request_run()
    assert bj.maybe_run(ha, datetime(2026, 12, 2, 6, 10, tzinfo=tz))["status"] == "ok"   # forced, too early
    assert "2026-12-02" not in bj.load()["nights"]
    assert bj.maybe_run(ha, datetime(2026, 12, 2, 6, 20, tzinfo=tz))["status"] == "ok"
    assert "2026-12-02" in bj.load()["nights"]
    assert bj.maybe_run(ha, datetime(2026, 12, 2, 7, 30, tzinfo=tz)) is None              # done, stored


def test_a_missing_night_is_retried_at_most_hourly(opts):
    data = bj.load()
    bj.save_setup(data, _setup(), datetime(2026, 11, 25, tzinfo=timezone.utc))
    bj.save(data)
    tz = timezone(timedelta(hours=1))
    empty = HistHA({})                                                                     # no history yet
    assert bj.maybe_run(empty, datetime(2026, 12, 2, 6, 20, tzinfo=tz))["status"] == "ok"
    assert "2026-12-02" not in bj.load()["nights"]
    assert bj.maybe_run(empty, datetime(2026, 12, 2, 6, 50, tzinfo=tz)) is None            # within the hour
    assert bj.maybe_run(HistHA(VALUES), datetime(2026, 12, 2, 7, 25, tzinfo=tz))["status"] == "ok"
    assert "2026-12-02" in bj.load()["nights"]
