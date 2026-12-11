"""Web dashboard (0.63.0): API on synthetic cycle logs, the "Warum?" texts, the ingress guard
and the legacy proxy."""

import json
import os
from datetime import datetime, timedelta, timezone

import httpx
import pytest
from fastapi.testclient import TestClient

from floortwin import config
from floortwin.web import data, server, why

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _row(ts, room=22.1, heat=(3.9, 3.9, 0.0, 0.0, 2.5), **extra):
    row = {
        "type": "cycle", "ts": ts.isoformat(), "mode": "active", "status": 0, "sent": True,
        "target_eff": 22.3, "published_outlet": 30.6, "blocking": None,
        "meas": {"room": room, "outdoor": 5.5, "outlet": 30.1, "inlet": 25.4, "power_kw": 4.376, "pv_kw": 0.28,
                 "dhw": False},
        "observer": {"status": "ok", "airing": False, "innovation_room": 0.05},
        "state": {"room": 22.11, "screed": 24.42, "dist_kw": -1.03},
        "C": {"screed": 24.42, "slab_target": 24.86, "plan_net_kw": 3.948, "dist_kw": -1.03, "outlet": 30.6,
              "error": 0.15, "integral_kh": -0.05, "source": "storage", "steps": ["deadband"],
              "hp": {"phase": "running", "gm_now": -268.2, "gm_target": -280, "gm_start": -200.0, "gm_push_k": 0.59,
                     "demand_kw": 4.98, "defrost_today": {"count": 3}}},
        "freqlimit": {"hz": 49, "mode": "cap", "freq_now_hz": 43, "status": "limiting"},
        "storage": {"status": "ok", "savings_eur": 1.172, "plan_cost_eur": 11.929, "baseline_cost_eur": 13.101,
                    "heat_kw": list(heat), "baseline_heat_kw": [3.8] * len(heat), "price": [0.375] * len(heat),
                    "cop": [3.95] * len(heat), "room_end_of_hour": [22.1] * len(heat),
                    "baseline_room_end_of_hour": [22.1] * len(heat), "outdoor": [5.6] * len(heat),
                    "solver": "milp", "solve_ms": 3873.7, "prices_known_hours": 34},
        "dhw": {"status": "no_demand", "reason": "done", "top_temp": 47.1, "charges_today": 1},
    }
    row.update(extra)
    return row


def _write_log(rows, other=()):
    os.makedirs(str(config.DATA_DIR), exist_ok=True)
    with open(data.log_path(), "w", encoding="utf-8") as fh:
        for r in rows:
            fh.write(json.dumps(r) + "\n")
        for line in other:
            fh.write(line + "\n")


@pytest.fixture
def log():
    t0 = datetime(2026, 12, 10, 13, 0, tzinfo=timezone.utc)
    rows = [_row(t0 - timedelta(minutes=10 * i), room=22.0 + i / 1000) for i in range(30 * 6, -1, -1)]
    _write_log(rows, other=['{"type": "fit"}', "not json"])
    return rows


@pytest.fixture
def client():
    return TestClient(server.create_app())


# ------------------------------------------------------------------ readers
def test_last_cycle_and_recent_window(log, monkeypatch):
    monkeypatch.setattr(data, "CHUNK", 1000)            # force several backward chunks
    last = data.last_cycle()
    assert last["ts"] == log[-1]["ts"]
    rows = data.recent_cycles(24)
    assert rows[0]["ts"] >= (datetime.fromisoformat(log[-1]["ts"]) - timedelta(hours=24)).isoformat()
    assert rows[-1]["ts"] == log[-1]["ts"]
    assert len(rows) == 24 * 6 + 1                      # 10-min rows, both ends included
    assert all(rows[i]["ts"] < rows[i + 1]["ts"] for i in range(len(rows) - 1))


def test_last_cycle_need_skips_rows_without_plan(log):
    t = datetime.fromisoformat(log[-1]["ts"]) + timedelta(minutes=10)
    _write_log(log + [_row(t, storage={})])
    assert data.last_cycle()["storage"] == {}
    assert data.last_cycle("storage")["ts"] == log[-1]["ts"]


def test_no_log_gives_valid_empty_views():
    assert data.last_cycle() is None
    assert data.now_view(None) == {"available": False}
    assert data.loop_view(None) == {"available": False}
    tl = data.timeline(24)
    assert tl["history"] == [] and tl["plan"] == []


def test_plan_pauses():
    assert data.plan_pauses({"heat_kw": [3, 0, 0, 2, 0]}) == [{"from": 1, "to": 3}, {"from": 4, "to": 5}]
    assert data.plan_pauses({}) == []


# ------------------------------------------------------------------ API
def test_index_static_and_health(client):
    r = client.get("/")
    assert r.status_code == 200 and "FloorTwin" in r.text and "{{VERSION}}" not in r.text
    assert client.get("/static/app.js").status_code == 200
    assert client.get("/static/app.css").status_code == 200
    assert client.get("/static/vendor/echarts.min.js").status_code == 200
    assert client.get("/api/health").json()["ok"] is True


def test_api_now_timeline_loop_why(client, log):
    now = client.get("/api/now").json()
    assert now["available"] and now["room"] == log[-1]["meas"]["room"]
    assert now["hz"] == 43 and now["cap_hz"] == 49 and now["gm_target"] == -280
    assert now["pause"] == [{"from": 2, "to": 4}]
    tl = client.get("/api/timeline?hours=6").json()
    assert len(tl["history"]) == 6 * 6 + 1
    assert len(tl["plan"]) == 5 and tl["plan"][0]["price"] == 37.5
    assert tl["costs"]["savings_eur"] == 1.17
    loop = client.get("/api/loop").json()
    assert loop["gm"]["now"] == -268 and loop["plan"]["solver"] == "milp" and loop["controller"]["steps"] == ["deadband"]
    items = client.get("/api/why").json()["items"]
    assert [i["key"] for i in items][:3] == ["Speicherplan", "Wärmepumpe", "Raum"]


def test_api_on_fresh_install(client):
    assert client.get("/api/now").json() == {"available": False}
    assert client.get("/api/loop").json() == {"available": False}
    assert client.get("/api/timeline").json()["history"] == []
    assert client.get("/api/why").json()["items"][0]["key"] == "Noch keine Daten"


# ------------------------------------------------------------------ Warum?
T = datetime(2026, 12, 10, 13, 0, tzinfo=timezone.utc)


def test_why_storage_pause_and_lagging():
    items = {i["key"]: i["text"] for i in why.explain(_row(T))}
    assert items["Speicherplan"].startswith("heizt jetzt 3,9 kW")
    start, end = ((T + timedelta(hours=h)).astimezone().hour for h in (2, 4))
    assert f"Pause {start}–{end} Uhr" in items["Speicherplan"]
    assert "unter der Grenze 49 Hz" in items["Wärmepumpe"] and "+0,59 K" in items["Wärmepumpe"]
    assert "im Band" in items["Raum"]
    assert "1,17 €" in items["Ersparnis"]


def test_why_waiting_for_start_and_dhw():
    row = _row(T)
    row["C"]["hp"]["phase"] = "waiting_for_start"
    row["meas"]["dhw"] = True
    items = {i["key"]: i["text"] for i in why.explain(row)}
    assert "wartet auf den Start" in items["Wärmepumpe"]
    assert "Warmwasser" in items


def test_why_blocking_shadow_and_bad_plan():
    row = _row(T, blocking=["binary_sensor.defrost"], mode="shadow", sent=False)
    row["storage"]["status"] = "failed"
    items = {i["key"]: i["text"] for i in why.explain(row)}
    assert "binary_sensor.defrost" in items["Sperre"]
    assert "Schattenbetrieb" in items
    assert "nicht nutzbar" in items["Speicherplan"]
    assert "Ersparnis" not in items


def test_why_controller_c_only_and_empty():
    row = _row(T)
    row["C"]["source"] = "C"
    assert "Regler C regelt" in {i["key"]: i["text"] for i in why.explain(row)}["Speicherplan"]
    assert why.explain(None)[0]["key"] == "Noch keine Daten"
    assert why.explain({"type": "cycle"}) == []


# ------------------------------------------------------------------ ingress guard + legacy proxy
def test_from_ingress_needs_gateway_and_ingress_port(monkeypatch):
    monkeypatch.delenv("FLOORTWIN_INGRESS_HOSTS", raising=False)
    assert server.from_ingress("172.30.32.2", 3001)
    assert not server.from_ingress("172.30.32.2", 8099)     # direct port: never ingress
    assert not server.from_ingress("192.168.1.20", 3001)
    assert not server.from_ingress(None, 3001)


def _upstream():
    seen = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["path"] = request.url.path
        seen["query"] = request.url.query
        return httpx.Response(200, text="streamlit", headers={"content-type": "text/html", "x-up": "1"})

    return httpx.MockTransport(handler), seen


def test_legacy_proxy_refuses_direct_port(log):
    transport, seen = _upstream()
    c = TestClient(server.create_app(transport=transport))
    r = c.get("/legacy/")
    assert r.status_code == 403 and not seen
    assert c.get("/api/meta").json()["ingress"] is False


def test_legacy_proxy_passes_through_from_ingress(monkeypatch):
    monkeypatch.setenv("FLOORTWIN_INGRESS_HOSTS", "testclient")
    monkeypatch.setenv("FLOORTWIN_INGRESS_PORT", "80")    # TestClient's server port
    transport, seen = _upstream()
    c = TestClient(server.create_app(transport=transport))
    r = c.get("/legacy/_stcore/health?x=1")
    assert r.status_code == 200 and r.text == "streamlit" and r.headers["x-up"] == "1"
    assert seen == {"path": "/legacy/_stcore/health", "query": b"x=1"}
    assert c.get("/api/meta").json()["ingress"] is True


def test_legacy_proxy_upstream_down(monkeypatch):
    monkeypatch.setenv("FLOORTWIN_INGRESS_HOSTS", "testclient")
    monkeypatch.setenv("FLOORTWIN_INGRESS_PORT", "80")

    def down(request):
        raise httpx.ConnectError("refused")

    c = TestClient(server.create_app(transport=httpx.MockTransport(down)))
    assert c.get("/legacy/").status_code == 502


# ------------------------------------------------------------------ add-on wiring
def test_run_sh_and_addon_ports():
    run = open(os.path.join(ROOT, "app", "floortwin", "run.sh"), encoding="utf-8").read()
    assert "python3 -m floortwin.web" in run
    assert "--server.baseUrlPath=legacy" in run and "--server.port=3002" in run and "127.0.0.1" in run
    import yaml
    cfg = yaml.safe_load(open(os.path.join(ROOT, "floortwin", "config.yaml"), encoding="utf-8"))
    assert cfg["ingress_port"] == 3001 and cfg["ports"] == {"8099/tcp": 8099}
    assert "8099/tcp" in cfg["ports_description"]
    docker = open(os.path.join(ROOT, "Dockerfile"), encoding="utf-8").read()
    assert "EXPOSE 3001 8099" in docker
    req = open(os.path.join(ROOT, "requirements.txt"), encoding="utf-8").read()
    for pkg in ("fastapi", "uvicorn", "httpx", "websockets"):
        assert pkg in req


# ------------------------------------------------------------------ planned hot water (0.63.1)
def test_timeline_planned_dhw_from_storage_plan(log):
    t = datetime.fromisoformat(log[-1]["ts"]) + timedelta(minutes=10)
    row = _row(t)
    row["storage"].update(dhw_heat_kw=[0.0, 4.06, 1.74, 0.0, 0.0], dhw_occ=[0.0, 0.7, 0.3, 0.0, 0.0],
                          dhw_start_h=1.3, fire_kw=[0.0] * 5)
    _write_log(log + [row])
    tl = data.timeline(6)
    assert [p["dhw"] for p in tl["plan"]] == [0.0, 4.06, 1.74, 0.0, 0.0]
    assert tl["plan"][1]["dhw_occ"] == 0.7
    w = tl["dhw_window"]
    assert datetime.fromisoformat(w["start"]) == t + timedelta(hours=1.3)
    assert datetime.fromisoformat(w["end"]) == t + timedelta(hours=2.3)


def test_dhw_window_fallback_without_plan():
    t = datetime(2026, 12, 10, 13, 0, tzinfo=timezone.utc)
    newest = {"dhw": {"status": "planned", "planned_start": (t + timedelta(hours=2)).isoformat(), "duration_h": 0.75}}
    w = data.dhw_window(None, newest)
    assert datetime.fromisoformat(w["end"]) - datetime.fromisoformat(w["start"]) == timedelta(minutes=45)
    assert data.dhw_window(None, {"dhw": {"status": "no_demand", "planned_start": t.isoformat()}}) is None
    assert data.dhw_window(None, None) is None


def test_why_planned_dhw():
    row = _row(T)
    start = T + timedelta(hours=3)
    row["dhw"].update(status="planned", planned_start=start.isoformat(), source="storage_plan")
    items = {i["key"]: i["text"] for i in why.explain(row)}
    assert items["Warmwasser"] == f"geplant {start.astimezone():%H:%M} Uhr (Speicherplan)."


# ------------------------------------------------------------------ fireplace (0.63.2)
FIRE = {"temp": 182.0, "burning": True, "age_h": 2.0, "kw": 4.2, "remaining_kwh": 6.0, "remaining_h": 3.5, "share": 0.6}


def test_now_view_fire_block():
    n = data.now_view(_row(T, fire=dict(FIRE)))
    assert n["fire"]["burning"] and n["fire"]["active"] and n["fire"]["kw"] == 4.2
    assert n["fire"]["remaining_kwh"] == 6.0
    assert data.now_view(_row(T))["fire"] == {"configured": False}
    cold = data.now_view(_row(T, fire={"temp": 25.0, "burning": False, "kw": 0.0}))["fire"]
    assert cold["configured"] and not cold["active"]
    assert data.loop_view(_row(T, fire=dict(FIRE)))["input"]["fire_kw"] == 4.2


def test_timeline_fire_history_and_plan(log):
    t = datetime.fromisoformat(log[-1]["ts"]) + timedelta(minutes=10)
    row = _row(t, fire=dict(FIRE))
    row["storage"]["fire_kw"] = [3.8, 2.5, 1.0, 0.0, 0.0]
    _write_log(log + [row])
    tl = data.timeline(6)
    assert tl["history"][-1]["fire"] == 4.2 and tl["history"][0]["fire"] == 0.0
    assert [p["fire"] for p in tl["plan"]] == [3.8, 2.5, 1.0, 0.0, 0.0]


def test_why_fire():
    items = {i["key"]: i["text"] for i in why.explain(_row(T, fire=dict(FIRE)))}
    assert items["Kamin"] == ("brennt seit 2,0 h: 182 °C → 4,2 kW in den Raum, erwartet noch ≈ 6,0 kWh in 3,5 h "
                              "(im Plan berücksichtigt).")
    glow = {i["key"]: i["text"] for i in why.explain(_row(T, fire={"temp": 60, "burning": False, "kw": 0.6}))}
    assert glow["Kamin"] == "glüht nach: 0,6 kW in den Raum."
    assert "Kamin" not in {i["key"] for i in why.explain(_row(T))}
