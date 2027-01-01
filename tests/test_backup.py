"""0.137.0: backups (``backup.py``) – what is in them, when they are made, which stay, and restoring them."""
import ast
import json
import os
import pathlib
import re
import time
import zipfile
from datetime import datetime, timedelta

import pytest
from fastapi.testclient import TestClient

from floortwin import __main__ as main_mod
from floortwin import __version__, backup, config, cycle, fit, import_job, state, supervisor
from floortwin.web import backups, server

from .test_both_modes import MODES, T0, _check, _run

ROOT = pathlib.Path(__file__).resolve().parents[1]
DAY = 86400.0
NOON = datetime(2026, 12, 13, 12, 0).astimezone()           # a Sunday


@pytest.fixture(autouse=True)
def clean(monkeypatch, tmp_path):
    monkeypatch.setattr(backup, "_THREAD", None)
    monkeypatch.setitem(backup._LAST_TRY, "t", 0.0)
    path = tmp_path / "options.json"
    path.write_text(json.dumps({**config._GIVEN, "mqtt_password": "secret"}))
    monkeypatch.setattr(config, "OPTIONS_FILE", str(path))
    yield path
    config._OPTIONS_MTIME.pop(str(path), None)
    config._LOADED.pop(str(path), None)


def _put(rel, text="{}"):
    path = pathlib.Path(config.DATA_DIR, rel)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)
    return path


def _get(rel):
    path = pathlib.Path(config.DATA_DIR, rel)
    return path.read_text() if path.exists() else None


def _house():
    for rel, text in {"floortwin_state.json": json.dumps({"version": 1, "load_forecast": {"cop_bins": 1}, "last_sent": 30.0, "plan_prev": {"t": 1},
                                                          "dhw": {"drop": {"k": 1}, "go": {"since": 1}}}),
                      "two_node_data/params_auto.json": '{"cr": 1}', "balance.json": '{"setup": 1}', "stats_hours.json": '{"hours": 1}',
                      "floortwin_log.jsonl": '{"type": "cycle"}\n', "import/applied/room.npz": "x"}.items():
        _put(rel, text)


def _names(name):
    with zipfile.ZipFile(backup.path_of(name)) as zf:
        return set(zf.namelist())


# ---------------------------------------------------------------------------- what is in it
def test_every_data_file_of_the_code_is_in_a_backup_or_left_out_on_purpose():
    """A new data file is in the backup by itself; whoever wants it left out says so in ``backup.SKIP_FILES``."""
    found = set()
    for path in (ROOT / "app" / "floortwin").rglob("*.py"):
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if isinstance(node, ast.Assign) and any(re.search(r"FILE|STORE|HISTORY|META|STATUS", getattr(x, "id", "")) for x in ast.walk(node.targets[0])):
                found |= {c.value for c in ast.walk(node.value) if isinstance(c, ast.Constant) and isinstance(c.value, str)
                          and re.fullmatch(r"\w+\.(json|jsonl|csv|csv\.gz)", c.value)}
    assert {"floortwin_state.json", "sun_profile.json", "valve_profile.json", "pv_forecast_profile.json", "fire_hours.json"} <= found
    left_out = {f for f in found if backup.part_of(f) is None}
    assert left_out <= backup.SKIP_FILES and "floortwin_state.json" not in left_out
    for rel in ("fit_flag", "heartbeat", "web.log", "floortwin_state.json.bak", "import/files/big.csv", "import/apply.flag", ".restore/a.json", "backups/x.zip"):
        assert backup.part_of(rel) is None, rel
    for rel in backup.SETTINGS_FILES | backup.HISTORY_FILES:
        assert rel.rsplit("/", 1)[-1] in found | {"mapping.json", "selection.json"}, f"{rel} is written nowhere"


def test_a_backup_holds_settings_model_and_statistics_but_no_password():
    _house()
    _put("live.json")
    _put("dhw_manual", "x")
    e = backup.create("manual")
    assert e["ok"] and e["log"] and e["version"] == __version__
    names = _names(e["name"])
    assert {"backup.json", "options.json", "data/floortwin_state.json", "data/two_node_data/params_auto.json", "data/balance.json",
            "data/stats_hours.json", "data/floortwin_log.jsonl", "data/import/applied/room.npz"} == names
    with zipfile.ZipFile(backup.path_of(e["name"])) as zf:
        assert "secret" not in "".join(zf.read(n).decode("utf-8", "ignore") for n in names)
        assert json.loads(zf.read("options.json"))["indoor_temp_entity"] == "sensor.room"
    assert "data/floortwin_log.jsonl" not in _names(backup.create("auto", log=False)["name"])


def test_a_file_that_is_too_large_is_left_out_and_survives_a_restore(monkeypatch):
    _house()
    _put("import/applied/big.npz", "x" * 500)
    monkeypatch.setattr(backup, "MAX_FILE", 400)
    e = backup.create("manual")
    assert "data/import/applied/big.npz" not in _names(e["name"])
    backup.request_restore(e["name"])
    assert backup.at_start()["ok"] and len(_get("import/applied/big.npz")) == 500


# ---------------------------------------------------------------------------- when, and which stay
def _days(monkeypatch, n, start=NOON):
    config.set_option("backup_enabled", True)
    _house()
    for i in range(n):
        now = (start + timedelta(days=i)).timestamp()
        todo = backup.due(now)
        assert todo is not None
        backup._automatic(None, todo["log"], now)
        assert backup.due(now + 60.0) is None                     # once a day
    return backup.entries()


def test_a_backup_a_day_and_which_ones_stay(monkeypatch):
    monkeypatch.setattr(backup, "check", lambda path: {})         # the time; checked in the other tests
    kept = _days(monkeypatch, 420)
    assert all(e["kind"] == "auto" for e in kept)
    ages = [(kept[0]["t"] - e["t"]) / DAY for e in kept]
    assert [round(a) for a in ages[:7]] == list(range(7))
    assert sum(e["log"] for e in kept) >= 4 and len(kept) <= 7 + 4 + 12
    months = {datetime.fromtimestamp(e["t"]).astimezone().strftime("%Y-%m") for e in kept}
    assert len(months) == 12
    logs = [e["t"] for e in kept if e["log"]][:4]
    assert all(6.5 <= (a - b) / DAY <= 7.5 for a, b in zip(logs, logs[1:]))


def test_backups_made_by_hand_stay_and_the_others_are_limited():
    _house()
    now = NOON.timestamp()
    for kind in ("manual", "update", "restore", "import"):
        for i in range(5):
            backup.create(kind, now=now + i)
    count = {k: sum(e["kind"] == k for e in backup.entries()) for k in ("manual", "update", "restore", "import")}
    assert count["manual"] == 5 and count["update"] == 3 and count["restore"] + count["import"] == 3


def test_broken_data_never_push_out_older_backups():
    _house()
    old = [backup.create("update", now=NOON.timestamp() + i)["name"] for i in range(3)]
    _put("floortwin_state.json", '{"version": 1, "obs')
    e = backup.create("update", now=NOON.timestamp() + 9)
    assert e["unreadable"] == ["floortwin_state.json"] and {x["name"] for x in backup.entries()} == {*old, e["name"]}


@pytest.mark.parametrize("hour,minute,is_due", [(4, 29, False), (4, 30, True), (23, 0, True)])
def test_only_after_the_nightly_fit_and_later_when_it_was_off(hour, minute, is_due):
    now = NOON.replace(hour=hour, minute=minute).timestamp()
    assert backup.due(now) is None                                # switched off
    config.set_option("backup_enabled", True)
    assert (backup.due(now) is not None) == is_due


def test_not_while_the_fit_writes(monkeypatch):
    config.set_option("backup_enabled", True)
    monkeypatch.setattr(fit, "running", lambda: True)
    assert backup.maybe_start(None, NOON.timestamp()) is False
    monkeypatch.setattr(fit, "running", lambda: False)
    assert backup.maybe_start(None, NOON.timestamp()) is True
    backup._THREAD.join(20)
    assert [e["kind"] for e in backup.entries()] == ["auto"]


def test_a_message_after_two_days_without_a_backup(monkeypatch, tmp_path):
    from .fake_ha import FakeHA
    ha, sent = FakeHA({}), []
    ha.call_service = lambda domain, name, data: sent.append(data["message"])
    config.set_option("backup_enabled", True)
    config.set_option("notify_service", "notify.phone")
    _house()
    (tmp_path / "blocked").write_text("a file, no folder")
    monkeypatch.setenv("FLOORTWIN_BACKUP_DIR", str(tmp_path / "blocked"))
    for day in range(4):
        backup._automatic(ha, False, NOON.timestamp() + day * DAY)
        assert len(sent) == (1 if day >= 2 else 0)
    assert backups.view()["error"].startswith("Sicherung nicht geschrieben")
    monkeypatch.setenv("FLOORTWIN_BACKUP_DIR", str(tmp_path / "free"))
    backup._automatic(ha, False, NOON.timestamp() + 5 * DAY)
    assert backups.view()["error"] == "" and not backup.status().get("told")


def test_before_another_version_runs(monkeypatch):
    _house()
    config.set_option("backup_enabled", True)
    backup.at_start()                                             # the first start with backups: nothing to compare with
    assert backup.entries() == []
    backup._note(version="0.1.0")
    backup.at_start()
    (e,) = backup.entries()
    assert e["kind"] == "update" and e["version"] == "0.1.0"     # the data are those of the old version
    backup.at_start()
    assert len(backup.entries()) == 1
    config.set_option("backup_enabled", False)
    backup._note(version="0.1.0")
    backup.at_start()
    assert len(backup.entries()) == 1


def test_before_a_history_import(monkeypatch):
    _house()
    monkeypatch.setattr(import_job, "run", lambda *a: None)
    for on, n in ((False, 0), (True, 1)):
        config.set_option("backup_enabled", on)
        import_job.request_apply("apply")
        assert import_job.maybe_start(None)
        import_job._THREAD.join(20)
        assert [e["kind"] for e in backup.entries()] == ["import"] * n


# ---------------------------------------------------------------------------- restoring
def _change():
    """Other data and options after the backup."""
    _put("two_node_data/params_auto.json", '{"cr": 2}')
    _put("two_node_data/params_weather.json", '{"new": 1}')
    _put("balance.json", '{"setup": 2}')
    _put("stats_hours.json", '{"hours": 2}')
    opts = supervisor.read_options()
    pathlib.Path(config.OPTIONS_FILE).write_text(json.dumps({**opts, "cascade_kp": 9.0}))


@pytest.mark.parametrize("part,cr,setup,hours,kp,extra", [("all", 1, 1, 1, None, False), ("settings", 2, 1, 2, None, True), ("learned", 1, 2, 2, 9.0, False)])
def test_restore_everything_or_a_part(part, cr, setup, hours, kp, extra):
    _house()
    e = backup.create("manual")
    _change()
    backup.request_restore(e["name"], part)
    assert backup.ready()
    r = backup.at_start()
    assert r["ok"] and not backup.requested()
    assert json.loads(_get("two_node_data/params_auto.json"))["cr"] == cr
    assert json.loads(_get("balance.json"))["setup"] == setup and json.loads(_get("stats_hours.json"))["hours"] == hours
    saved = supervisor.read_options()
    assert saved.get("cascade_kp") == kp and saved["mqtt_password"] == "secret" and config.MODE == "active"
    assert (_get("two_node_data/params_weather.json") is not None) == extra
    backup.request_restore(r["before"])                           # and back again
    assert backup.at_start()["ok"] and json.loads(_get("two_node_data/params_auto.json"))["cr"] == 2
    assert supervisor.read_options()["cascade_kp"] == 9.0 and _get("two_node_data/params_weather.json")
    assert not os.path.exists(os.path.join(config.DATA_DIR, ".restore"))


def test_what_the_heating_did_at_that_moment_is_forgotten():
    _house()
    e = backup.create("manual")
    backup.request_restore(e["name"])
    backup.at_start()
    st = state.load()
    assert st["load_forecast"] == {"cop_bins": 1} and st["dhw"] == {"drop": {"k": 1}}
    assert "last_sent" not in st and "plan_prev" not in st


def _new_installation(tmp_path, monkeypatch, name="new"):
    """The add-on as it is after the installation: empty data folder, the options Home Assistant starts with."""
    opts = {k: config.DEFAULTS[k] for k in config.BASIC}
    path = tmp_path / f"{name}.json"
    path.write_text(json.dumps({**opts, "data_dir": str(tmp_path / name)}))
    monkeypatch.setattr(config, "OPTIONS_FILE", str(path))
    config.load(str(path))


def test_new_installation_finds_the_backup_and_sends_nothing_at_first(monkeypatch, tmp_path):
    _house()
    e = backup.create("manual")
    _new_installation(tmp_path, monkeypatch)
    assert backups.view()["fresh"] and [x["name"] for x in backups.view()["list"]] == [e["name"]]
    assert backups.restore({"name": e["name"], "part": "all"})["ok"]
    r = backup.at_start()
    assert r["ok"] and r["shadow"] and config.MODE == "shadow" and config.INDOOR_TEMP_ENTITY == "sensor.room"
    assert config.DATA_DIR == str(tmp_path / "new") and json.loads(_get("balance.json")) == {"setup": 1}
    monkeypatch.setattr("floortwin.web.setup.live_states", lambda: {"sensor.room": {}})
    v = backups.view()
    assert not v["fresh"] and "shadow" in v["restored"]["text"]
    assert any(m.startswith("sensor.outdoor") for m in v["restored"]["missing"]) and not any(m.startswith("sensor.room ") for m in v["restored"]["missing"])


@pytest.mark.parametrize("mode", MODES)
def test_the_control_goes_on_with_a_restored_backup(mode, monkeypatch, tmp_path, caplog):
    """Owner's rule: storage plan and controller C.  Backed up while heating, restored into a new installation."""
    ha, rows = _run(mode, {"backup_enabled"})
    _check(mode, ha, rows, caplog)
    if backup._THREAD:
        backup._THREAD.join(20)
    before = state.load()
    pathlib.Path(config.OPTIONS_FILE).write_text(json.dumps(config._GIVEN))
    e = backup.create("manual")
    _new_installation(tmp_path, monkeypatch)
    backup.request_restore(e["name"])
    assert backup.at_start()["ok"] and config.STORAGE_MODE == mode
    config.set_option("mode", "active")
    for later in (T0 + 3600.0, T0 + 30 * DAY):                     # right away, and with a backup a month old
        ft = cycle.FloorTwin(ha)
        row = ft.run_cycle(later)
        assert row["C"]["source"] == ("storage" if mode == "active" else "C"), row.get("storage")
        assert config.CLAMP_MIN_ABS <= row["C"]["outlet"] <= config.CLAMP_MAX_ABS
    if backup._THREAD:
        backup._THREAD.join(20)
    assert before["load_forecast"].get("cop_bins") == ft.state["load_forecast"].get("cop_bins")
    assert [r.getMessage() for r in caplog.records if r.exc_info] == []


@pytest.mark.parametrize("mode", MODES)
def test_switched_on_the_control_is_the_same(mode, caplog):
    got = {}
    for on in (False, True):
        ha, rows = _run(mode, {"backup_enabled"} if on else set())
        if backup._THREAD:
            backup._THREAD.join(20)
        got[on] = [(r["status"], r["C"]["outlet"]) for r in rows]
        assert ("sensor.floortwin_backup" in ha.written) == on
        for f in pathlib.Path(config.DATA_DIR).glob("*.json*"):
            f.unlink()
    assert got[True] == got[False]


# ---------------------------------------------------------------------------- what can go wrong
def _rewrite(name, change):
    path = backup.path_of(name)
    with zipfile.ZipFile(path) as zf:
        files = {n: zf.read(n) for n in zf.namelist()}
    change(files)
    with zipfile.ZipFile(path, "w") as zf:
        for n, data in files.items():
            zf.writestr(n, data)


def _with_file(name):
    import hashlib

    def change(files):
        m = json.loads(files["backup.json"])
        files[name] = b"x"
        m["files"][name] = {"size": 1, "sha256": hashlib.sha256(b"x").hexdigest()}
        files["backup.json"] = json.dumps(m).encode()
    return change


def _newer(files):
    files["backup.json"] = json.dumps({**json.loads(files["backup.json"]), "version": "99.0.0"}).encode()


@pytest.mark.parametrize("change", [lambda f: f.update({"data/balance.json": b"{}"}), lambda f: f.pop("data/balance.json"), lambda f: f.pop("backup.json"),
                                    lambda f: f.update({"data/extra.json": b"{}"}), lambda f: f.update({"backup.json": b"[1]"}), _newer,
                                    _with_file("data/../../evil.json"), _with_file("data//etc/evil.json"), _with_file("other/evil.json"), _with_file("data/fit_flag")])
def test_a_damaged_foreign_or_newer_file_changes_nothing(change):
    _house()
    e = backup.create("manual")
    _rewrite(e["name"], change)
    _change()
    with pytest.raises(backup.BackupError):
        backup.request_restore(e["name"])
    backup._write_json(backup._data(backup.REQUEST_FILE), {"name": e["name"], "part": "all"})      # damaged after the request
    r = backup.at_start()
    assert not r["ok"] and json.loads(_get("balance.json"))["setup"] == 2 and not backup.requested()
    assert "nicht gelungen" in backups.view()["restored"]["text"]


def test_options_the_supervisor_refuses_leave_everything_as_it_was(monkeypatch):
    _house()
    e = backup.create("manual")
    _change()
    backup.request_restore(e["name"])
    monkeypatch.setattr(supervisor, "replace_options", lambda o: (False, "not in the schema"))
    r = backup.at_start()
    assert not r["ok"] and "not in the schema" in r["error"]["args"]["e"]
    assert json.loads(_get("two_node_data/params_auto.json"))["cr"] == 2 and _get("two_node_data/params_weather.json")


def test_a_restore_cut_off_in_the_middle_runs_again(monkeypatch):
    _house()
    e = backup.create("manual")
    _change()
    backup.request_restore(e["name"])

    def power_cut(*a):
        raise KeyboardInterrupt
    with monkeypatch.context() as m:
        m.setattr(backup, "_put_back", power_cut)
        with pytest.raises(KeyboardInterrupt):
            backup.at_start()
    assert backup.requested()
    r = backup.at_start()
    assert r["ok"] and sum(x["kind"] == "restore" for x in backup.entries()) == 1       # the state before, not the half one
    backup._write_json(backup._data(backup.REQUEST_FILE), {"name": e["name"], "part": "all", "tries": backup.MAX_TRIES})
    assert not backup.at_start()["ok"] and not backup.requested()


def test_the_oldest_backup_before_a_restore_can_be_restored():
    _house()
    names = [backup.create("restore", now=NOON.timestamp() + i)["name"] for i in range(3)]
    backup.request_restore(names[0])
    assert backup.at_start()["ok"]


def test_the_main_loop_ends_for_a_restore_but_waits_for_the_fit(monkeypatch):
    _house()
    backup.request_restore(backup.create("manual")["name"])
    now = [0.0]

    class Loop:
        cycles = 0

        def run_cycle(self, t):
            Loop.cycles += 1
            return {}

        def blocking_changed(self):
            return False
    monkeypatch.setattr(fit, "running", lambda: Loop.cycles < 2)
    done = main_mod.run_forever(Loop(), 60.0, max_cycles=50, clock=lambda: now[0], sleep=lambda s: now.__setitem__(0, now[0] + s))
    assert done == 2


def test_the_program_starts_itself_again(monkeypatch):
    calls = []
    monkeypatch.setattr(main_mod, "create_ha_client", lambda: object())
    monkeypatch.setattr(main_mod, "FloorTwin", lambda ha: None)
    monkeypatch.setattr(main_mod.location, "load_saved", lambda: None)
    monkeypatch.setattr(main_mod.location, "apply", lambda c: None)
    monkeypatch.setattr(main_mod.config, "load", lambda: None)
    monkeypatch.setattr(main_mod.logging, "basicConfig", lambda **k: None)
    monkeypatch.setattr(main_mod.logging, "shutdown", lambda: None)
    monkeypatch.setattr(main_mod.os, "execv", lambda exe, args: calls.append(args[1:]))
    monkeypatch.setattr(main_mod, "run_forever", lambda ft, s: 0)
    main_mod.main()
    assert calls == []
    _house()
    name = backup.create("manual")["name"]
    monkeypatch.setattr(main_mod, "run_forever", lambda ft, s: backup.request_restore(name))
    main_mod.main()
    assert calls == [["-m", "floortwin"]]


# ---------------------------------------------------------------------------- older formats and names
def test_a_state_of_an_older_format_is_converted_and_kept(monkeypatch):
    _put("floortwin_state.json", '{"version": 1, "a": 1}')
    monkeypatch.setattr(state, "VERSION", 3)
    monkeypatch.setattr(state, "UPGRADES", {1: lambda d: {"b": d["a"]}, 2: lambda d: {"c": d["b"]}})
    assert state.load() == {"version": 3, "c": 1}
    assert _get("floortwin_state.json.v1") == '{"version": 1, "a": 1}'


def test_a_state_of_an_unknown_format_is_kept_aside():
    _put("floortwin_state.json", '{"version": 7, "a": 1}')
    assert state.load() == state.fresh()
    state.save({"b": 1})
    assert _get("floortwin_state.json.v7") == '{"version": 7, "a": 1}'


def test_a_renamed_option_keeps_its_value(monkeypatch, clean):
    monkeypatch.setattr(config, "RENAMED", {"old_kp": "cascade_kp"})
    _house()
    clean.write_text(json.dumps({"data_dir": config.DATA_DIR, "old_kp": 4.0, "gone": 1, "indoor_temp_entity": "sensor.room", "mode": "active"}))
    config.load(str(clean))
    assert config.CASCADE_KP == 4.0
    backup.request_restore(backup.create("manual")["name"], "settings")
    r = backup.at_start()
    assert r["ok"] and r["unknown"] == ["gone"] and supervisor.read_options()["cascade_kp"] == 4.0
    config.apply({"old_kp": 4.0, "cascade_kp": 5.0})
    assert config.CASCADE_KP == 5.0


# ---------------------------------------------------------------------------- dashboard
def test_the_card_backs_up_downloads_uploads_restores_and_deletes(monkeypatch):
    _house()
    plain = TestClient(server.create_app())
    assert plain.get("/api/backup").json() == {"ingress": False}
    for call in (lambda: plain.get("/api/backup/file?name=x"), lambda: plain.post("/api/action/backup_now", json={}),
                 lambda: plain.post("/api/upload/backup?name=x.zip", content=b"x", headers={"Content-Type": "application/octet-stream"})):
        assert call().status_code == 403
    monkeypatch.setenv("FLOORTWIN_INGRESS_HOSTS", "testclient")
    monkeypatch.setattr(server, "_server_port", lambda scope: None)
    c = TestClient(server.create_app())

    def act(action, **body):
        return c.post(f"/api/action/{action}", json=body).json()

    def up(data):
        return c.post("/api/upload/backup?name=mine.zip", content=data, headers={"Content-Type": "application/octet-stream"})
    assert act("backup_now")["ok"]
    (e,) = c.get("/api/backup").json()["list"]
    raw = c.get(f"/api/backup/file?name={e['name']}")
    assert raw.status_code == 200 and raw.content[:2] == b"PK"
    assert c.get("/api/backup/file?name=../options.json").status_code == 404
    assert act("backup_delete", name=e["name"])["ok"] and not act("backup_delete", name="../options.json")["ok"]
    assert up(raw.content).status_code == 200 and up(b"no zip").status_code == 400
    (e,) = c.get("/api/backup?lang=en").json()["list"]
    assert e["kind"] == "uploaded" and os.listdir(backup.folder()) == [e["name"]]       # nothing left of the refused file
    assert not act("backup_restore", name=e["name"], part="half")["ok"] and not act("backup_restore")["ok"]
    assert act("backup_restore", name=e["name"], part="all")["ok"] and c.get("/api/backup").json()["pending"]
    assert backup.at_start()["ok"]


def test_the_dashboard_shows_restored_options_without_a_restart(clean):
    c = TestClient(server.create_app())
    before = config.BACKUP_ENABLED
    c.get("/api/backup")                                                  # the file is known from here on
    clean.write_text(json.dumps({**json.loads(clean.read_text()), "backup_enabled": not before}))
    os.utime(clean, (1, 1))                                               # another process wrote it
    c.get("/api/backup")
    assert config.BACKUP_ENABLED != before


def test_the_folder_outside_of_the_add_on(monkeypatch, tmp_path):
    monkeypatch.delenv("FLOORTWIN_BACKUP_DIR")
    monkeypatch.setattr(backup, "SHARE", str(tmp_path / "none"))
    assert backup.folder() == os.path.join(config.DATA_DIR, "backups") and backups.view()["own_folder"]
    _house()
    a, b = backup.create("manual", now=time.time() - 5), backup.create("manual")
    assert not any("backups/" in n for n in _names(b["name"])) and a["name"] != b["name"]
    monkeypatch.setattr(backup, "SHARE", str(tmp_path))
    assert backup.folder() == str(tmp_path / "floortwin")
