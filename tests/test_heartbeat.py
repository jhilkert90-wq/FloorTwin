"""0.98.0: /api/health tells the Supervisor's watchdog when the control loop hangs."""

import pathlib
import re

import yaml
from fastapi.testclient import TestClient

from floortwin import __main__ as loop
from floortwin import config, heartbeat, i18n
from floortwin.web import server

ROOT = pathlib.Path(__file__).resolve().parents[1]


def test_silent_loop_is_reported_and_a_beat_clears_it():
    w = heartbeat.Watch(now=0.0)
    assert w.check(now=60.0)["ok"]                                   # start: no file yet
    heartbeat.beat()
    assert w.check(now=600.0) == {"ok": True, "loop_silent_s": 0, "limit_s": 2700}
    assert w.check(now=600.0 + 2700.0)["ok"]
    assert not w.check(now=600.0 + 2701.0)["ok"]
    heartbeat.beat()
    assert w.check(now=3400.0)["ok"]


def test_old_file_after_a_restart_is_no_alarm():
    heartbeat.beat()
    w = heartbeat.Watch(now=1.0e6)
    assert w.check(now=1.0e6 + 120.0)["ok"]


def test_limit_follows_a_long_cycle_interval():
    config.set_option("cycle_interval_minutes", 30)
    assert heartbeat.limit_s() == 4 * 30 * 60


def test_loop_beats_even_when_the_cycle_fails(monkeypatch):
    beats = []
    monkeypatch.setattr(heartbeat, "beat", lambda: beats.append(1))

    class Broken:
        def run_cycle(self, now):
            raise RuntimeError("Home Assistant not reachable")

    loop.run_forever(Broken(), 600, max_cycles=1)
    assert len(beats) == 2


def test_health_endpoint(monkeypatch):
    app = server.create_app()
    # the watchdog must get its answer while Home Assistant is away
    monkeypatch.setattr(i18n, "system_language", lambda *a, **k: (_ for _ in ()).throw(AssertionError("asked HA")))
    client = TestClient(app)
    r = client.get("/api/health")
    assert r.status_code == 200 and r.json()["ok"] is True and r.json()["version"]
    monkeypatch.setattr(heartbeat, "limit_s", lambda: -1.0)
    r = client.get("/api/health")
    assert r.status_code == 503 and r.json()["ok"] is False


def test_watchdog_url_is_valid_for_the_supervisor():
    doc = yaml.safe_load((ROOT / "floortwin" / "config.yaml").read_text())
    assert re.match(r"^(?:https?|\[PROTO:\w+\]|tcp):\/\/\[HOST\]:(\[PORT:\d+\]|\d+).*$", doc["watchdog"])
    assert f"[PORT:{doc['ingress_port']}]" in doc["watchdog"] and doc["watchdog"].endswith("/api/health")
