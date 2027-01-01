"""Web dashboard (0.63.0): API on synthetic cycle logs, the "Warum?" texts, the ingress guard
and the ingress guard."""

import json
import os
from datetime import datetime, timedelta, timezone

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


def _after(log, rows):
    """The log with ``rows`` after it, ten minutes apart: (status, source, minutes) each, without a storage plan."""
    t, out = datetime.fromisoformat(log[-1]["ts"]), []
    for status, source, minutes in rows:
        for _ in range(minutes // 10):
            t += timedelta(minutes=10)
            row = _row(t, status=status, C={"source": source} if source else None)
            row.pop("storage")
            out.append(row)
    _write_log(log + out)
    return out


@pytest.mark.parametrize("mode", ["active", "shadow"])
@pytest.mark.parametrize("rows, words", [
    ([(4, None, 20), (8, "room_missing", 10)], "gelernte Heizkurve"),               # room sensor missing, then the heating curve
    ([(8, "fallback", 10)], "gelernte Heizkurve"),                                  # the observer is not ready
    ([(8, "room_missing", 30), (2, None, 20)], "gelernte Heizkurve"),               # hot water in the meantime
    ([(6, None, 10)], "Heizung ist aus"), ([(9, None, 10)], "Kühlbetrieb"),
    ([(4, None, 70)], "Fühler fehlt"),                                              # fallback_room_missing_min = 0
    ([(7, None, 70)], None)])                                                       # errors: the plan is just too old
def test_an_old_plan_is_not_what_comes(client, log, mode, rows, words):
    """0.134.0: once the heating curve has taken over, the heating is off or the plan is an hour old, no page shows the
    last storage plan as the hours to come."""
    config.set_option("storage_mode", mode)
    for r in log[-3:]:
        r["c_forecast"] = {"heat_kw": [2.0] * 24, "target": [22.3] * 24}
        r["storage"].update(dhw_start_h=3.0, dhw_occ=[0, 0, 0, 1.0, 0])
        r["C"]["source"] = "storage" if mode == "active" else "C"
    _after(log, rows)
    tl = client.get("/api/timeline").json()
    assert tl["plan"] == [] and not tl["has_plan"] and tl["costs"] == {} and tl["dhw_window"] is None
    assert words in tl["no_plan"] if words else tl["no_plan"] is None
    assert tl["controls"] is None if words else tl["controls"] == ("storage" if mode == "active" else "C")
    now = client.get("/api/now").json()
    assert now["savings_eur"] is None and now["plan_cost_eur"] is None and now["cop"] is None and now["slab_target"] == 24.9
    plan = client.get("/api/loop").json()["plan"]
    assert plan["on"] and plan["status"] is None and plan["heat_kw"] is None
    assert data.cop_context(data.last_cycle()) is None
    page = client.get("/api/storage").json()                                        # the page names the plan's time
    assert page["available"] and page["over"] and page["ts"] == log[-1]["ts"] and page["no_plan"] == tl["no_plan"]
    # the next plan counts again
    last = datetime.fromisoformat(data.last_cycle()["ts"]) + timedelta(minutes=10)
    with open(data.log_path(), "a", encoding="utf-8") as fh:
        fh.write(json.dumps(_row(last)) + "\n")
    tl = client.get("/api/timeline").json()
    assert tl["plan"][0]["t"] == last.isoformat() and tl["no_plan"] is None and tl["has_plan"]
    assert not client.get("/api/storage").json()["over"] and client.get("/api/now").json()["savings_eur"] == 1.17


def test_the_charts_without_a_plan():
    """0.134.0: the reason in place of the plan, and no bar without a neighbour, which would stretch the time axis."""
    with open(os.path.join(ROOT, "app/floortwin/web/static/app.js"), encoding="utf-8") as fh:
        js = fh.read()
    for needle in ("noPlan() || noteC()", "if (!plan.length) return noPlan() ||", "bars.length > 1 ? share : 8", 'barWidth: barW(plan, "60%")'):
        assert needle in js
    assert js.count("barWidth: barW(plan)") == 4 and 'barWidth: "70%"' not in js


@pytest.mark.parametrize("rows", [[(4, None, 20)], [(3, None, 50)], [(7, None, 30), (2, None, 20)]])
def test_a_short_interruption_keeps_the_plan(client, log, rows):
    config.set_option("storage_mode", "active")
    _after(log, rows)
    tl = client.get("/api/timeline").json()
    assert tl["plan_ts"] == log[-1]["ts"] and len(tl["plan"]) == 5 and tl["controls"] == "storage" and tl["no_plan"] is None
    assert client.get("/api/now").json()["savings_eur"] == 1.17 and not client.get("/api/storage").json()["over"]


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
    said = {i["key"]: i["text"] for i in why.explain(row)}
    assert "steuert nicht" in said["Speicherplan"]       # 0.125.0
    assert why.explain(None)[0]["key"] == "Noch keine Daten"
    assert why.explain({"type": "cycle"}) == []


# ------------------------------------------------------------------ ingress guard
def test_from_ingress_needs_gateway_and_ingress_port(monkeypatch):
    monkeypatch.delenv("FLOORTWIN_INGRESS_HOSTS", raising=False)
    assert server.from_ingress("172.30.32.2", 3001)
    assert not server.from_ingress("172.30.32.2", 8099)     # direct port: never ingress
    assert not server.from_ingress("192.168.1.20", 3001)
    assert not server.from_ingress(None, 3001)


# ------------------------------------------------------------------ add-on wiring
def test_run_sh_and_addon_ports():
    run = open(os.path.join(ROOT, "app", "floortwin", "run.sh"), encoding="utf-8").read()
    assert "python3 -m floortwin.web" in run
    assert "streamlit" not in run and "legacy" not in run              # 0.71.0: the old dashboard is gone
    import yaml
    cfg = yaml.safe_load(open(os.path.join(ROOT, "floortwin", "config.yaml"), encoding="utf-8"))
    assert cfg["ingress_port"] == 3001 and cfg["ports"] == {"8099/tcp": None}   # 0.101.0: off by default
    assert "8099/tcp" in cfg["ports_description"]
    docker = open(os.path.join(ROOT, "Dockerfile"), encoding="utf-8").read()
    assert "EXPOSE 3001 8099" in docker
    req = open(os.path.join(ROOT, "requirements.txt"), encoding="utf-8").read()
    for pkg in ("fastapi", "uvicorn"):
        assert pkg in req
    for pkg in ("streamlit", "plotly", "websockets"):
        assert pkg not in req
    assert not os.path.exists(os.path.join(ROOT, "app", "floortwin", "dashboard"))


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


def test_now_view_gives_the_hours_of_the_savings():
    """0.106.2: costs and savings cover the first 24 h of a longer plan."""
    row = _row(T)
    for n, hours in ((48, 24), (24, 24), (12, 12)):
        row["storage"] = dict(row.get("storage") or {}, heat_kw=[1.0] * n)
        assert data.now_view(row)["plan_hours"] == hours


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


def test_fire_saving_in_plan_costs(log):
    """0.73.1: the planned fireplace heat is free – heat ÷ COP × price, shown, not taken off again."""
    from floortwin import storage as sto_mod
    r = sto_mod.fire_saving({"fire_kw": [4.0, 2.0, 0.0, None], "cop": [4.0, 5.0, 4.0, 4.0],
                             "price": [0.30, 0.20, 0.30, 0.30]})
    assert r == {"fire_heat_kwh": 6.0, "fire_el_kwh": 1.4, "fire_saving_eur": 0.38}
    assert sto_mod.fire_saving({"fire_kw": [0.0]}) == {}
    t = datetime.fromisoformat(log[-1]["ts"]) + timedelta(minutes=10)
    row = _row(t, fire=dict(FIRE))
    row["storage"].update(fire_kw=[4.0, 2.0, 0.0, 0.0, 0.0], cop=[4.0, 5.0, 4.0, 4.0, 4.0],
                          price=[0.30, 0.20, 0.30, 0.30, 0.30])
    _write_log(log + [row])
    assert data.timeline(6)["costs"]["fire_saving_eur"] == 0.38
    assert data.now_view(row)["fire_saving_eur"] == 0.38
    row["storage"].update(fire_heat_kwh=1.0, fire_el_kwh=0.25, fire_saving_eur=0.07)     # logged: used as is
    assert data.fire_saving(row["storage"])["fire_saving_eur"] == 0.07
    js = open(os.path.join(ROOT, "app/floortwin/web/static/app.js"), encoding="utf-8").read()
    assert "Kamin spart" in js and "Spart im Plan" in js and "nicht noch einmal abgezogen" in js


def test_timeline_rate_in_hot_water_hours(log):
    """0.73.1: in a hot-water hour the heat is a mean given in the minutes without hot water."""
    t = datetime.fromisoformat(log[-1]["ts"]) + timedelta(minutes=10)
    row = _row(t)
    row["storage"].update(heat_kw=[1.956, 2.0, 0.0, 0.0, 0.0], dhw_heat_kw=[2.83, 0.0, 0.0, 0.0, 0.0],
                          dhw_occ=[0.571, 0.0, 0.0, 0.0, 0.0], fire_kw=[0.0] * 5)
    _write_log(log + [row])
    plan = data.timeline(6)["plan"]
    assert plan[0]["rate"] == pytest.approx(4.56, abs=0.01) and plan[1]["rate"] is None
    js = open(os.path.join(ROOT, "app/floortwin/web/static/app.js"), encoding="utf-8").read()
    assert "min ohne Warmwasser" in js and "rateSeries(" in js and 'barGap: "-100%", z: 1' in js


def test_why_fire():
    items = {i["key"]: i["text"] for i in why.explain(_row(T, fire=dict(FIRE)))}
    assert items["Kamin"] == ("brennt seit 2,0 h: 182 °C → 4,2 kW in den Raum, erwartet noch ≈ 6,0 kWh in 3,5 h "
                              "(im Plan berücksichtigt).")
    glow = {i["key"]: i["text"] for i in why.explain(_row(T, fire={"temp": 60, "burning": False, "kw": 0.6}))}
    assert glow["Kamin"] == "glüht nach: 0,6 kW in den Raum."
    assert "Kamin" not in {i["key"] for i in why.explain(_row(T))}


# ------------------------------------------------------------------ Verlauf + Wärmepumpe (0.64.0)
from floortwin import dfprofile, hpprofile  # noqa: E402
from floortwin import state as state_store  # noqa: E402
from floortwin.web import hp  # noqa: E402


def test_history_plan_shift_slab_target_and_stats(log):
    t = datetime.fromisoformat(log[-1]["ts"]) + timedelta(minutes=10)
    planned = _row(t)
    planned["C"] = dict(planned["C"], plan_room_end_of_hour=22.2, plan_screed_end_of_hour=24.6)
    _write_log(log + [planned])
    h = hp.history(24)
    assert h["available"] and h["hours"] == 24
    last = h["points"][-1]
    assert last["plan_room"] == 22.2 and last["slab_target"] is None          # plan running: no C target
    assert h["points"][0]["slab_target"] == 24.86 and h["points"][0]["screed"] == 24.42
    assert h["plan"] == [{"t": (t + timedelta(hours=1)).isoformat(), "room": 22.2, "screed": 24.6}]
    st = h["stats"]
    assert st["room_min"] <= st["room_mean"] <= st["room_max"]
    assert st["heat_kwh"] == pytest.approx(4.376 * 24, rel=0.02)             # 10-min rows over 24 h
    assert st["heat_dhw_kwh"] == 0.0


def test_history_stats_keep_dhw_heat_apart(log):
    rows = [dict(r, meas=dict(r["meas"], dhw=True)) if i % 2 else r for i, r in enumerate(log)]
    _write_log(rows)
    st = hp.history(24)["stats"]
    assert st["heat_kwh"] == pytest.approx(4.376 * 12, rel=0.05)
    assert st["heat_dhw_kwh"] == pytest.approx(4.376 * 12, rel=0.05)


def test_history_downsampling_and_clamp(log):
    h = hp.history(24, max_points=50)
    assert 25 <= len(h["points"]) <= 50
    assert hp.clamp_hours(1000) == 168 and hp.clamp_hours(0) == 1 and hp.clamp_hours("x") == 24
    assert hp.history(24)["available"] is True


def test_api_history_on_fresh_install(client):
    body = client.get("/api/history?hours=6").json()
    assert body["available"] is False and body["points"] == []


def test_freqlimit_masking_and_state(log, monkeypatch, client):
    monkeypatch.setattr(config, "HP_FREQ_LIMIT_ENABLED", True)
    monkeypatch.setattr(config, "HP_COMPRESSOR_FREQUENCY_ENTITY", "sensor.freq")
    t = datetime.fromisoformat(log[-1]["ts"])
    rows = [_row(t + timedelta(minutes=10), freqlimit={"hz": 40, "freq_now_hz": 38, "status": "defrost",
                                                        "predicted_kw": 3.0, "delivered_kw": -1.0, "gap_k": 7.0}),
            _row(t + timedelta(minutes=20), freqlimit={"hz": 42, "freq_now_hz": 41, "status": "limiting",
                                                        "predicted_kw": 3.2, "delivered_kw": -0.5, "wanted_kw": 3.3}),
            _row(t + timedelta(minutes=30), freqlimit={"hz": 42, "freq_now_hz": 42, "status": "limiting",
                                                        "predicted_kw": 3.2, "delivered_kw": 3.1, "gap_k": 5.0, "gap_ref_k": 6.0})]
    _write_log(log + rows)
    state_store.save({"freqlimit": {"ice": {"a": 0.031, "samples": [[0, 1.5, -0.05]] * 6},
                                    "offset": {"-2": -0.2, "0": 0.05}, "floor": {"-5": 31.0, "-2": 28.0},
                                    "last_status": "limiting",
                                    "log": [{"kind": "heat", "predicted_kw": 3.2, "measured_kw": 3.1, "changed": True,
                                             "at": t.timestamp(), "freq_hz": 42, "temp_c": 1.0}]}})
    v = client.get("/api/freqlimit?hours=24").json()
    assert v["enabled"] is True
    s = v["series"]
    assert s[-3]["predicted"] is None and s[-3]["delivered"] is None and s[-3]["gap"] is None   # defrost
    assert s[-2]["predicted"] == 3.2 and s[-2]["delivered"] is None                          # negative
    assert s[-1]["delivered"] == 3.1 and s[-1]["gap_ref"] == 6.0
    assert v["ice_slope_pct"] == 3.1 and v["ice_learned"] is True and len(v["ice_samples"]) == 6
    assert [o["from_c"] for o in v["offset"]] == [-2.0, 0.0]
    assert v["floor"] == [{"temp_c": -5, "hz": 31.0}, {"temp_c": -2, "hz": 28.0}]
    assert v["checks_total"] == 1 and v["checks_changed"] == 1 and len(v["checks"]) == 1


def test_freqlimit_disabled(client, monkeypatch):
    monkeypatch.setattr(config, "HP_FREQ_LIMIT_ENABLED", False)
    assert client.get("/api/freqlimit").json() == {"enabled": False}


def _hp_state():
    st = hpprofile.empty()
    for f in (25, 35, 45, 55):
        for t in (-5.0, 5.0):
            q, n = 0.3 + 0.08 * f + 0.01 * t, 60.0
            st["bins"][hpprofile._bin_key(f, t)] = {"f": f * n, "t": t * n, "q": q * n, "qq": q * q * n, "n": n}
            tk = str(int(t // 2 * 2))
            st["hist"].setdefault(tk, {})[str(f)] = n
    st["minutes"] = 480.0
    return st


def test_hp_view_profile_curves_and_hint(log, monkeypatch, client):
    monkeypatch.setattr(config, "HP_COMPRESSOR_FREQUENCY_ENTITY", "sensor.freq")
    monkeypatch.setattr(config, "HP_SOURCE_TEMPERATURE_ENTITY", "")
    hpprofile.save(_hp_state())
    v = client.get("/api/hp").json()
    assert v["configured"] and v["available"] and v["calibrated"] and v["uses_temperature"]
    assert v["coef"]["b"] == pytest.approx(0.08, abs=1e-3)
    assert len(v["points"]) == 8
    assert len(v["curves"]) == len(hpprofile.REPORT_TEMPS) and len(v["curves"][0]["points"]) == 21
    assert {h["temp_c"] for h in v["hist"]} == {-5.0, 5.0}
    assert v["per_temp"] and "plan_max_gross_kw" in v["per_temp"][0]
    assert v["min_heat"]["outdoor"] == 5.5 and v["min_heat"]["hint_kw"] is not None


def test_hp_and_defrost_not_configured(client, monkeypatch):
    monkeypatch.setattr(config, "HP_COMPRESSOR_FREQUENCY_ENTITY", "")
    assert client.get("/api/hp").json() == {"configured": False}
    assert client.get("/api/defrost").json() == {"configured": False}
    monkeypatch.setattr(config, "HP_COMPRESSOR_FREQUENCY_ENTITY", "sensor.freq")
    assert client.get("/api/hp").json()["available"] is False                # no profile yet


def test_defrost_view(log, monkeypatch, client):
    monkeypatch.setattr(config, "HP_COMPRESSOR_FREQUENCY_ENTITY", "sensor.freq")
    monkeypatch.setattr(config, "HP_SOURCE_TEMPERATURE_ENTITY", "sensor.brine")
    assert client.get("/api/defrost").json() == {"configured": True, "ground": True}
    monkeypatch.setattr(config, "HP_SOURCE_TEMPERATURE_ENTITY", "")
    row = {"freq_hz": 40, "temp_c": -2, "humidity": "na", "cycles": 12.0, "run_min": 70, "defrost_min": 8.0,
           "net_kw": 3.0, "steady_kw": 3.8, "net_factor": 0.79, "net_cop": 3.1}
    monkeypatch.setattr(dfprofile, "summary", lambda st=None: {"rows": [row], "cycles": 12.0, "calibrated": True,
                                                              "thresholds": {"defrosts": 14}, "updated_at": None})
    t = datetime.fromisoformat(log[-1]["ts"]) + timedelta(minutes=10)
    _write_log(log + [_row(t, defrost_live={"evaporator_c": -4.0, "countdown_running": True, "minutes_to_defrost": 22})])
    v = client.get("/api/defrost").json()
    assert v["available"] and v["rows"] == [row] and v["thresholds"]["defrosts"] == 14
    assert v["live"]["minutes_to_defrost"] == 22


def test_static_pages_wired():
    js = open(os.path.join(ROOT, "app", "floortwin", "web", "static", "app.js"), encoding="utf-8").read()
    for name in ("renderHistory", "renderHeatPump", "./api/history?hours=", "./api/freqlimit?hours=", "./api/hp",
                 "./api/defrost"):
        assert name in js


# ------------------------------------------------------------------ Heizkreise + Warmwasser, actions (0.65.0)
from floortwin import balance, balance_job, dhw as dhw_mod, dhw_calib  # noqa: E402
from floortwin.web import circuits, hotwater  # noqa: E402


def test_why_pump_standing_and_pause_now_with_fire():
    t = datetime(2026, 12, 11, 11, 0, tzinfo=timezone.utc)
    row = _row(t, heat=(0.0, 0.0, 0.3, 2.0))
    row["meas"]["power_kw"] = 0.0
    row["freqlimit"] = {"hz": 80, "mode": "cap", "freq_now_hz": 0, "status": "limiting"}
    row["C"]["hp"] = {"phase": "running", "gm_now": 99, "gm_start": -60}
    row["fire"] = {"burning": True, "temp": 58, "kw": 2.4, "age_h": 2.7}
    items = {i["key"]: i["text"] for i in why.explain(row)}
    assert items["Wärmepumpe"] == "steht (GM 99, Start bei −60)."
    end = (t.astimezone() + timedelta(hours=2)).hour
    assert items["Speicherplan"].startswith(f"pausiert bis {end} Uhr – der Kamin heizt")
    row["fire"] = {}
    row["storage"]["heat_kw"] = [0.0] * 4                 # pause to the end of the plan: no end time
    assert {i["key"]: i["text"] for i in why.explain(row)}["Speicherplan"].startswith("pausiert gerade.")


def _win(now):
    return {"window_start": (now - timedelta(hours=2)).isoformat(), "window_end": (now + timedelta(hours=2)).isoformat()}


def test_dhw_manual_state_moved():
    now = datetime(2026, 12, 11, 10, 0, tzinfo=timezone.utc)
    assert dhw_mod.manual_state(dict(_win(now), mandatory_done=True, status="no_demand"), now)["can"]
    assert not dhw_mod.manual_state(dict(_win(now), mandatory_done=False), now)["can"]
    assert "Warmwasserfenster" in dhw_mod.manual_state(dict(_win(now), mandatory_done=True), now + timedelta(hours=3))["why"]


def test_actions_need_ingress_and_json(monkeypatch):
    c = TestClient(server.create_app())
    assert c.post("/api/action/balance_run", json={}).status_code == 403          # direct port
    monkeypatch.setattr(server, "is_ingress", lambda conn: True)
    c = TestClient(server.create_app())
    assert c.post("/api/action/balance_run", content="x", headers={"Content-Type": "text/plain"}).status_code == 415
    assert c.post("/api/action/nope", json={}).status_code == 404
    r = c.post("/api/action/balance_run", json={})
    assert r.status_code == 200 and r.json()["ok"] and os.path.exists(balance_job.flag_path())
    assert c.post("/api/action/dhw_calibrate", json={}).json()["ok"] and dhw_calib.requested()
    assert c.post("/api/action/dhw_manual_cancel", json={}).json()["ok"]


def test_action_dhw_manual_checks_the_window(monkeypatch):
    monkeypatch.setattr(server, "is_ingress", lambda conn: True)
    c = TestClient(server.create_app())
    now = datetime.now(timezone.utc)
    _write_log([_row(now, dhw=dict(_win(now), mandatory_done=False, status="no_demand"))])
    r = c.post("/api/action/dhw_manual", json={}).json()
    assert not r["ok"] and "Pflichtladung" in r["message"] and not dhw_mod.manual_requested()
    _write_log([_row(now, dhw=dict(_win(now), mandatory_done=True, status="no_demand"))])
    assert c.post("/api/action/dhw_manual", json={}).json()["ok"] and dhw_mod.manual_requested()


def test_dhw_view(log, monkeypatch, client):
    assert client.get("/api/dhw").json() == {"enabled": False}
    monkeypatch.setattr(config, "DHW_PLAN_ENABLED", True)
    t = datetime.fromisoformat(log[-1]["ts"])
    rows = [_row(t + timedelta(minutes=10 * i), dhw=dict(_win(t), top_temp=40 + i, load_temp=35 + i, status="running",
                                                          mandatory_done=False, cooling_k_per_h={"top": [0.2] * 24}),
                 meas=dict(log[-1]["meas"], dhw=True)) for i in range(1, 4)]
    _write_log(log + rows)
    v = client.get("/api/dhw?hours=48").json()
    assert v["enabled"] and v["available"]
    assert v["dhw"]["top_temp"] == 43 and v["history"][-1] == {"t": rows[-1]["ts"], "top": 43.0, "load": 38.0,
                                                                "charging": True, "go": False}
    assert v["manual_state"]["can"] is False and v["dhw"]["cooling_k_per_h"]["top"][0] == 0.2


def _balance_data():
    setup = balance.Setup(rooms=[balance.Room("A", area_m2=20), balance.Room("B", area_m2=10)],
                          circuits=[balance.Circuit("a1", "A", "EG", length_m=80, flow_lpm=1.0),
                                    balance.Circuit("b1", "B", "EG", length_m=50, flow_lpm=0.6)],
                          distributors=[balance.Distributor("EG")])
    data = balance_job.load()
    balance_job.save_setup(data, setup, since=datetime(2026, 12, 1, tzinfo=timezone.utc))
    for i, (ta, tb) in enumerate(((22.4, 21.8), (22.3, 21.9), (22.35, 21.85))):
        day = f"2026-12-0{i + 2}"
        data["nights"][day] = {"date": day, "revision": 1, "valid": True, "target": 22.0, "coverage": 0.9,
                               "rooms": {"A": {"temp": ta}, "B": {"temp": tb}}}
    data["summary"] = {"nights": 3, "spread": 0.5, "mean_bias": 0.1, "energy_ratio": 1.02,
                       "rooms": {"A": {"temp": 22.35, "bias": 0.35, "bias_rel": 0.25, "trend": "waagrecht", "heat_w": 400},
                                 "B": {"temp": 21.85, "bias": -0.15, "bias_rel": -0.25, "trend": "steigt", "heat_w": 200}},
                       "circuits": {"a1": {"return": 24.0, "heat_w": 400}, "b1": {"return": 23.5, "heat_w": 200}}}
    data["recommendation"] = {"revision": 1, "balanced": False, "goal": "balanced", "spread_now": 0.5, "spread_after": 0.2,
                              "supply_change": 0.1, "total_now": 1.6, "total_after": 1.5, "throttled": 1, "opened": 1,
                              "circuits": [{"circuit": "a1", "room": "A", "now": 1.0, "new": 0.8, "delta": -0.2, "note": ""},
                                           {"circuit": "b1", "room": "B", "now": 0.6, "new": 0.6, "delta": 0, "note": ""}],
                              "order": ["a1", "b1"], "rooms": {"A": {"now": 22.35, "predicted": 22.2}}, "pump": {}}
    balance_job.save(data)


def test_circuits_view(client):
    fresh = client.get("/api/circuits").json()
    assert fresh["configured"] is False and fresh["edit"]["first"] and fresh["edit"]["rooms"] == []
    _balance_data()
    v = client.get("/api/circuits").json()
    assert v["configured"] and v["revision"] == 1 and v["summary"]["energy_pct"] == 102
    assert [r["name"] for r in v["rooms"]] == ["A", "B"] and v["rooms"][0]["w_m2"] == 20.0
    assert v["rooms"][0]["floor_w_m2k"] == pytest.approx(400 / (24.0 - 22.35) / 20, abs=0.05)
    assert v["distributors"][0]["circuits"][0]["w_per_m"] == 5.0
    assert len(v["nights"]) == 3 and v["nights"][0]["night"] == "2026-12-04"
    assert [s["room"] for s in v["trend"]["series"]] == ["A", "B"] and v["trend"]["series"][0]["values"][0] == 0.3
    rec = v["recommendation"]
    assert [c["circuit"] for c in rec["circuits"]] == ["a1"] and rec["order"] == ["a1", "b1"]
    assert v["room_source"] == {"option": "nights", "used": "nights", "note": None}


def test_static_pages_wired_065():
    js = open(os.path.join(ROOT, "app", "floortwin", "web", "static", "app.js"), encoding="utf-8").read()
    for name in ("renderDhw", "renderCircuits", "./api/action/", "\"Content-Type\": \"application/json\""):
        assert name in js


# ---------------------------------------------------------------------------- 0.66.0 Modell & Fit
def _fit_files():
    from floortwin import fit as tf
    os.makedirs(tf.data_dir(), exist_ok=True)
    fitres = {"status": "rejected", "reason_codes": [{"code": "no_gain", "new": 0.093, "old": 0.092, "min_gain": 0.005}],
              "val_mae_current": {"4h": 0.092}, "val_mae_new": {"4h": 0.093}, "val_mae_all_new": {"4h": 0.093},
              "params_current": {"cr": 28.0, "u": 0.2}, "params_new": {"cr": 26.0, "u": 0.2},
              "params_raw": {"cr": 26.0, "cs": 6.2}, "valve_hours": 148.0, "valve_share": 0.11,
              "fixed": ["kv"], "weak_kept": ["kv"],
              "s0_weather": {"days": 3, "n": 4, "clear": False, "s0_mean": -0.3, "s0_std": 0.31,
                             "points": [{"from": "2026-11-27T00:00:00+00:00", "at": a, "p": 1.8, "s0": s}
                                        for a, s in ((-3.3, -0.29), (-2.1, -0.53), (1.0, -0.32), (6.0, 0.18))],
                             "at": {"slope": 0.028, "intercept": -0.33, "r": 0.32, "rest_std": 0.31}}}
    status = {"finished_at": "2026-12-10T05:10:00+00:00", "store_from": "2025-06-18T00:00:00+00:00",
              "store_to": "2026-12-10T00:00:00+00:00", "fit": fitres}
    tf._write_json(os.path.join(tf.data_dir(), tf.STATUS_FILE), status)
    tf._write_json(os.path.join(tf.data_dir(), tf.PARAMS_FILE), {"params": {"cr": 28.25, "cs": 6.215}})
    with open(os.path.join(tf.data_dir(), tf.HISTORY_FILE), "w", encoding="utf-8") as fh:
        for _ in range(3):
            fh.write(json.dumps(status) + "\n")
    tf._write_json(os.path.join(tf.data_dir(), tf.COMPARE_FILE), {
        "status": "ok", "better": "long", "cold_days": ["2026-01-08"], "cold_at": -6.2, "ts": "2026-12-09T05:00:00",
        "variants": {"short": {"days": 60, "n_train": 900, "at_min": -1.0, "at_max": 9.0, "mae_new": 0.09, "mae_cold": 0.2},
                     "long": {"days": 540, "n_train": 3000, "at_min": -12.0, "at_max": 20.0, "mae_new": 0.095, "mae_cold": 0.12}},
        "current": {"mae_new": 0.092, "mae_cold": 0.15}})


def test_fit_view_fresh_install(client):
    d = client.get("/api/fit").json()
    assert d["level"] == "info" and "noch nicht gelaufen" in d["text"]
    assert d["params"] is None and d["history"]["rows"] == [] and d["data_days"] is None
    assert d["compare"]["available"] is False


def test_fit_view_with_status_history_and_compare(client):
    from floortwin.web import model
    _fit_files()
    d = client.get("/api/fit").json()
    assert d["level"] == "warning" and "nicht spürbar besser" in d["text"]
    assert "nicht sicher von null zu unterscheiden" in d["text"] and "noch zu wenig" not in d["text"]
    assert d["data_days"] == 540 and d["has_fitted"] is True
    rows = model.rows_of(d["params"])
    cr = next(r for r in rows if r["Größe"].startswith("Wärmespeicher Raum"))
    assert cr["gefittet"] == 28.25 and cr["Vorschlag letzter Lauf"] == 26.0
    assert any("sinkt" in c for c in d["changes"])
    assert len(d["history"]["rows"]) == 3 and "Ergebnis" in d["history"]["columns"]
    cmp = d["compare"]
    assert cmp["available"] and cmp["better_label"] == "ganzer Zeitraum"
    assert [r["key"] for r in cmp["rows"]] == ["short", "long", "current"]
    assert "s0_weather" not in d         # 0.87.4: the card is gone; an old stored key is ignored


def test_valve_note_names_the_real_reason():
    from floortwin import report
    base = {"valve_hours": 148.0, "valve_share": 0.11, "fixed": ["kv"]}
    assert "noch zu wenig" not in report.valve_note(base)
    assert "noch zu wenig" in report.valve_note(dict(base, valve_hours=8.0))
    assert "von null" in report.valve_note(dict(base, weak_kept=["kv"]))


def test_evaluation_reads_the_log_and_caches(client, log):
    from floortwin.web import model
    model.clear_cache()
    d = client.get("/api/evaluation?days=0").json()
    assert d["available"] and d["days"] == 0 and any("Zeitraum" in x for x in d["lines"])
    _write_log([])                       # the cache keeps the result for 5 minutes
    assert client.get("/api/evaluation?days=0").json()["lines"] == d["lines"]
    assert model.clamp_days(5) == 7 and model.clamp_days("x") == 7
    model.clear_cache()


def test_export_only_through_ingress(monkeypatch, log):
    import io
    import zipfile
    c = TestClient(server.create_app())
    assert c.get("/api/export?days=1").status_code == 403
    monkeypatch.setattr(server, "is_ingress", lambda conn: True)
    c = TestClient(server.create_app())
    r = c.get("/api/export?days=1")
    assert r.status_code == 200 and r.headers["content-type"] == "application/zip"
    assert "attachment" in r.headers["content-disposition"]
    assert "README.txt" in zipfile.ZipFile(io.BytesIO(r.content)).namelist()


def test_fit_actions(monkeypatch):
    from floortwin import fit as tf
    from floortwin import supervisor
    sent = []
    monkeypatch.setattr(supervisor, "save_options", lambda ch: (sent.append(ch) or (True, "gespeichert")))
    monkeypatch.setattr(server, "is_ingress", lambda conn: True)
    c = TestClient(server.create_app())
    post = lambda n: c.post(f"/api/action/{n}", json={}).json()      # noqa: E731
    assert post("fit_now")["ok"] and os.path.exists(tf.flag_file())
    os.remove(tf.flag_file())
    assert post("compare_run")["ok"] and os.path.exists(tf.flag_file())
    assert (tf._read_json(os.path.join(tf.data_dir(), tf.META_FILE)) or {}).get("compare_requested") is True
    assert c.get("/api/fit").json()["compare_requested"] is True
    assert post("fit_window_long") == {"ok": True, "message": "gespeichert"}
    assert post("fit_window_short")["ok"]
    assert sent == [{"two_node_fit_use_import": True}, {"two_node_fit_use_import": False}]


def test_model_page_is_wired():
    with open(os.path.join(ROOT, "app/floortwin/web/static/app.js"), encoding="utf-8") as fh:
        js = fh.read()
    for needle in ('fit: "./api/fit"', "./api/evaluation?days=", "./api/export?days=", '"fit_now"', '"compare_run"',
                   '"fit_window_long"', '"fit_window_short"'):
        assert needle in js


# ---------------------------------------------------------------------------- 0.67.0 Einstellungen
@pytest.fixture
def ing(monkeypatch):
    monkeypatch.setattr(server, "is_ingress", lambda conn: True)
    return TestClient(server.create_app())


def _act(c, name, body=None):
    return c.post(f"/api/action/{name}", json={} if body is None else body).json()


def test_action_body_must_be_an_object(ing):
    assert ing.post("/api/action/balance_run", content=b"[1]", headers={"Content-Type": "application/json"}).status_code == 400
    assert ing.post("/api/action/balance_run", content=b"", headers={"Content-Type": "application/json"}).status_code == 400


def test_wizard_preview_matches_the_estimate(client):
    from floortwin import wizard
    form = client.get("/api/settings").json()["wizard"]
    assert [f["key"] for f in form["fields"]] == list(wizard.house_defaults())
    p = client.post("/api/wizard/preview", json={"house": {}}).json()
    est = wizard.estimate(wizard.HouseData())
    assert {r["key"]: r["new"] for r in p["params"]} == {k: est[k] for k in {r["key"] for r in p["params"]}}
    assert len(p["checks"]) == 5 and len(p["curve"]["outdoor"]) == len(p["curve"]["supply_new"]) == 31
    q = client.post("/api/wizard/preview", json={"house": {"heat_load_kw": 99, "covering": "Teppich", "x": 1,
                                                           "nat_c": "abc"}}).json()
    assert q["house"]["heat_load_kw"] == 40.0 and q["house"]["covering"] == "Teppich" and q["house"]["nat_c"] == -12.0


def test_wizard_apply_sends_the_options(ing, monkeypatch):
    from floortwin import supervisor, wizard
    sent = []
    monkeypatch.setattr(supervisor, "save_options", lambda ch: (sent.append(ch) or (True, "ok")))
    assert _act(ing, "wizard_apply", {"house": {"heat_load_kw": 5}})["ok"]
    est = wizard.estimate(wizard.HouseData(heat_load_kw=5))
    assert sent == [dict(wizard.to_options(est), two_node_params_source="auto", pv_south_kwp=0.0, pv_north_kwp=0.0)]


def test_upload_list_delete_and_ingress(monkeypatch):
    from floortwin import influx_import as ii
    direct = TestClient(server.create_app())
    hdr = {"Content-Type": "application/octet-stream"}
    assert direct.post("/api/upload/import?name=a.csv", content=b"x", headers=hdr).status_code == 403
    assert direct.post("/api/balance/parse-csv", content=b"x").status_code == 403
    monkeypatch.setattr(server, "is_ingress", lambda conn: True)
    c = TestClient(server.create_app())
    assert c.post("/api/upload/import?name=a.csv", content=b"x", headers={"Content-Type": "text/plain"}).status_code == 415
    assert c.post("/api/upload/import?name=a.exe", content=b"x", headers=hdr).status_code == 400
    assert c.post("/api/upload/nope?name=a.csv", content=b"x", headers=hdr).status_code == 400
    csv = b"name,time,value\nsensor.t,1733000000000000000,21.5\nsensor.t,1733000600000000000,21.6\n"
    r = c.post("/api/upload/import?name=../../evil.csv", content=csv, headers=hdr).json()
    assert r["ok"] and [f["name"] for f in ii.list_files()] == ["evil.csv"]
    assert c.post("/api/upload/seed?name=two_node_seed.csv.gz", content=b"gz", headers=hdr).json()["ok"]
    assert [f["name"] for f in c.get("/api/settings").json()["import"]["seed_files"]] == ["two_node_seed.csv.gz"]
    monkeypatch.setattr(server.settings, "UPLOAD_MAX_BYTES", 10)
    assert c.post("/api/upload/import?name=big.csv", content=b"y" * 50, headers=hdr).status_code == 413
    assert not os.path.exists(os.path.join(ii.files_dir(), "big.csv"))
    assert not _act(c, "import_delete_file", {"name": "nope.csv"})["ok"]
    assert _act(c, "import_delete_file", {"name": "evil.csv"})["ok"] and ii.list_files() == []


def test_import_mapping_is_validated_and_stored(ing, monkeypatch):
    from floortwin import import_job
    from floortwin import influx_import as ii
    assert not _act(ing, "import_analyse")["ok"]
    ii._write_json(os.path.join(ii.import_dir(), "analysis.json"),
                   {"series": [{"id": "sensor.t", "file": "x.npz", "unit": "°C", "from": 1, "to": 2, "points": 2,
                                "gaps": 0, "outliers": 0, "suggested": None, "factor": 1.0}], "layouts": {}})
    v = ing.get("/api/settings").json()["import"]
    assert v["series"][0]["id"] == "sensor.t" and any(t["key"] == "indoor_temp_entity" for t in v["targets"])
    bad = {"assign": {"sensor.t": {"target": "nonsense"}}}
    assert not _act(ing, "import_save", bad)["ok"]
    good = {"assign": {"sensor.t": {"target": "indoor_temp_entity", "factor": 1, "weight": 2}}, "rt_method": "median",
            "derive": {"defrost": False}, "valve": {"cold_c": 18}}
    assert _act(ing, "import_save", good)["ok"]
    m = ii.load_mapping()
    assert m["assign"]["sensor.t"] == {"target": "indoor_temp_entity", "factor": 1.0, "weight": 2.0}
    assert m["rt_method"] == "median" and m["derive"]["defrost"] is False and m["valve"]["cold_c"] == 18.0
    assert not _act(ing, "import_apply", good)["ok"]              # needs the confirmation tick
    assert _act(ing, "import_apply", dict(good, confirm=True))["ok"] and os.path.exists(import_job.flag_path())
    assert not _act(ing, "import_remove")["ok"]                   # nothing applied yet


def test_balance_edits(ing, monkeypatch):
    _balance_data()
    monkeypatch.setattr(balance_job, "refresh_recommendation", lambda data: None)   # synthetic nights are partial
    edit = ing.get("/api/circuits").json()["edit"]
    assert [r["Kreis"] for r in edit["reading"]] == ["a1", "b1"] and edit["reading"][0]["abgelesen"] == 0.8
    assert edit["reading"][0]["verstellt"] is True and edit["goal"] == "open"
    assert not _act(ing, "balance_goal", {"goal": "max"})["ok"]
    assert _act(ing, "balance_goal", {"goal": "equal"})["ok"] and balance_job.load()["goal"] == "equal"
    assert not _act(ing, "balance_lock", {"locks": [{"night": "1999-01-01", "locked": True}]})["ok"]
    assert _act(ing, "balance_lock", {"locks": [{"night": "2026-12-02", "locked": True, "note": "Besuch"}]})["ok"]
    assert balance_job.load()["excluded_nights"] == {"2026-12-02": "Besuch"}
    rows = [dict(r, abgelesen=0.9) for r in edit["reading"]]
    assert not _act(ing, "balance_reading", {"rows": rows[:1]})["ok"]
    assert not _act(ing, "balance_reading", {"rows": [dict(rows[0], abgelesen=0), rows[1]]})["ok"]
    assert _act(ing, "balance_reading", {"rows": rows, "all_read": True, "note": "neu"})["ok"]
    rev = balance_job.current_revision(balance_job.load())
    assert rev["id"] == 2 and rev["flows"] == {"a1": 0.9, "b1": 0.9} and rev["adjusted"] == ["a1"] and rev["all_read"]


def test_balance_setup_from_tables_and_csv(ing):
    bad = {"rooms": [{"Raum": "A", "Fühler": "sensor.a", "Rolle": "regeln", "Fläche m²": 20}],
           "circuits": [{"Kreis": "a1", "Raum": "X", "Verteiler": "EG", "Rücklauffühler": "sensor.r",
                         "Länge m": 80, "Durchfluss l/min": 1.0}], "dists": [{"Verteiler": "EG", "Vorlauffühler": "sensor.v"}]}
    r = _act(ing, "balance_setup", bad)
    assert not r["ok"] and "Raum 'X'" in r["message"]
    assert not _act(ing, "balance_setup", {"rooms": "x"})["ok"]
    good = dict(bad, circuits=[dict(bad["circuits"][0], Raum="A")], since="2026-11-20",
                settings={"night_start": "1:00", "pump_speed_pct": "60"})
    assert _act(ing, "balance_setup", good)["ok"]
    data = balance_job.load()
    s = balance_job.setup_of(data)
    assert s.night_start == "01:00" and s.pump_speed_pct == 60.0 and data["revisions"][0]["since"][:10] in ("2026-11-19", "2026-11-20")
    text = ing.get("/api/balance/setup.csv").content.decode("utf-8-sig")
    assert "[Heizkreise]" in text and "a1;A;EG" in text
    p = ing.post("/api/balance/parse-csv", content=text.encode()).json()
    assert p["ok"] and p["circuits"][0]["Kreis"] == "a1" and p["settings"]["night_start"] == "01:00"


def test_forget_off(ing, monkeypatch):
    from floortwin import supervisor
    sent = []
    monkeypatch.setattr(supervisor, "save_options", lambda ch: (sent.append(ch) or (True, "ok")))
    assert _act(ing, "forget_off")["ok"] and sent == [{"cop_half_life_days": 0.0}]


def test_settings_page_is_wired():
    with open(os.path.join(ROOT, "app/floortwin/web/static/app.js"), encoding="utf-8") as fh:
        js = fh.read()
    for needle in ('render: renderSettings', './api/settings', './api/wizard/preview', './api/upload/${kind}',
                   './api/balance/parse-csv', './api/balance/setup.csv', '"application/octet-stream"', "busy()"):
        assert needle in js
    for name in server.ACTIONS:
        if name.startswith(("wizard_", "import_", "seed_", "balance_", "forget_")) and name != "balance_run":
            assert f'"{name}"' in js or f"COLLECT.{name}" in js, name


# ---------------------------------------------------------------------------- 0.68.0 Speicher
from floortwin import storage as storage_mod  # noqa: E402
from floortwin.web import storage as web_storage  # noqa: E402


def _inputs():
    H = 12
    N = H * storage_mod.STEPS_PER_H
    return dict(params=storage_mod.tn.TwoNodeParams().as_dict(), room=22.2, screed=24.5, ta=[5.0] * N,
                gain=[0.0] * N, target=22.3, prices=[0.30] * 6 + [0.40] * 6, pv_surplus_kw=[0.0] * H,
                cop=[4.0] * H, baseline_heat=[3.0] * N)


def test_storage_view_off_no_plan_and_plan(client, monkeypatch):
    d = client.get("/api/storage").json()
    assert d["mode"] == "off" and not d["available"] and "storage_mode: shadow" in d["mode_text"]
    config.set_option("storage_mode", "shadow")
    d = client.get("/api/storage").json()
    assert not d["available"] and d["no_plan"].startswith("Noch kein Plan")
    t0 = datetime(2026, 12, 10, 13, 0, tzinfo=timezone.utc)
    row = _row(t0)
    row["storage"].update(savings_eur_per_day=0.586, plan_starts=1, plan_longest_run_h=28, plan_change_kwh=0.51,
                          plan_change_eur_per_kwh=0.03, price_source=["tibber", "tibber", "forecast", "forecast", "pattern"],
                          price_fit={"method": "linear", "factor": 1.0, "offset": -0.06, "pairs": 200},
                          heat_limits_source="profile+defrost+freqlimit", start_withdrawn=True,
                          screed_end_of_hour=[24.6] * 5, dhw_occ=[0, 0, 0.5, 0.5, 0])
    _write_log([_row(t0 - timedelta(minutes=10)), row])
    d = client.get("/api/storage").json()
    assert d["available"] and d["kpis"]["savings_day"] == 0.59 and d["kpis"]["solver_label"] == "Ein/Aus-Plan"
    assert d["withdrawn_24h"] == 1 and d["change_median_kwh"] == 0.5
    assert "Börsenprognose" in d["price_text"] and "netto nach Abtauen" in d["limits_text"]
    s = d["series"]
    assert len(s["t"]) == 5 and s["price"][0] == 37.5 and s["screed"][0] == 24.6
    assert s["dhw_window"] == {"start_h": 2.0, "hours": 1.0}
    assert set(d["band"]) == {"expensive_k", "cheap_k", "pv_k", "tolerance_pct", "ramp_kw", "min_run_hours"}
    assert [f["key"] for f in d["fields"] if not f["advanced"]] == ["expensive_k", "cheap_k", "pv_k", "tolerance_pct"]
    tol = next(f for f in d["fields"] if f["key"] == "tolerance_pct")      # 0.82.0: the calm profiles
    assert [(p["label"], p["value"]) for p in tol["profiles"]] == [("Sparsam", 0.0), ("Ausgewogen", 3.0), ("Ruhig", 8.0)]
    assert d["inputs"] is False
    config.set_option("storage_mode", "active")
    assert client.get("/api/storage").json()["mode_text"].startswith("Aktiv")


def test_band_clamped():
    b = web_storage.band_from_body({"band": {"expensive_k": 9, "tolerance_pct": 30, "ramp_kw": -1,
                                             "min_run_hours": 2.6, "cheap_k": "x"}})
    assert b["expensive_k"] == 2.0 and b["tolerance_pct"] == 20.0 and b["ramp_kw"] == 0.0
    assert b["min_run_hours"] == 3 and isinstance(b["min_run_hours"], int) and b["cheap_k"] == 0.0
    assert b["pv_k"] == pytest.approx(float(config.PV_OFFSET_K))      # missing = configured
    assert web_storage.band_from_body(None)["tolerance_pct"] == pytest.approx(float(config.STORAGE_COST_TOLERANCE_PCT))


def test_simulate_ingress_only_and_on_saved_inputs(monkeypatch, log):
    c = TestClient(server.create_app())
    assert c.post("/api/storage/simulate", json={"band": {}}).status_code == 403
    monkeypatch.setattr(server, "is_ingress", lambda conn: True)
    c = TestClient(server.create_app())
    assert c.post("/api/storage/simulate", content=b"{}").status_code == 415
    assert c.post("/api/storage/simulate", json=[1]).status_code == 400
    r = c.post("/api/storage/simulate", json={"band": {}}).json()
    assert not r["ok"] and "Planeingaben" in r["message"]
    storage_mod.save_inputs(_inputs())
    r = c.post("/api/storage/simulate", json={"band": {"expensive_k": 0.3, "cheap_k": 5}}).json()
    want = storage_mod.simulate(_inputs(), web_storage.band_from_body({"band": {"expensive_k": 0.3, "cheap_k": 5}}))
    assert r["ok"] and r["band"]["cheap_k"] == 2.0 and len(r["series"]["heat"]) == 12
    assert r["series"]["heat"] == [round(v, 2) for v in want["heat_kw"]]
    assert r["room_min"] is not None and r["kpis"]["status"] in ("ok", "band_violated")


def test_storage_apply_writes_the_band_options(monkeypatch):
    from floortwin import supervisor
    sent = []
    monkeypatch.setattr(supervisor, "save_options", lambda ch: (sent.append(ch) or (True, "Übernommen")))
    monkeypatch.setattr(server, "is_ingress", lambda conn: True)
    c = TestClient(server.create_app())
    r = c.post("/api/action/storage_apply", json={"band": {"expensive_k": 0.6, "min_run_hours": 4}}).json()
    assert r == {"ok": True, "message": "Übernommen"}
    assert len(sent[0]) == 6 and sent[0]["price_expensive_offset_k"] == 0.6 and sent[0]["storage_min_run_hours"] == 4


def test_savings_chart_per_day(client, log):
    """0.106.2: rows of a 48-h plan logged before cover two days, new rows the first 24 h."""
    web_storage.clear_cache()
    for r in log:
        r["storage"].update(savings_eur=2.0, savings_eur_per_day=1.0, savings_vs_curve_eur=4.4)
    log[-1]["storage"].update(savings_eur=1.0, stored_diff_eur=0.1, stored_diff_kwh=1.4)
    log[-2]["storage"].update(savings_eur=0.01, savings_eur_per_day=0.005)     # too small to tell: as listed
    _write_log(log)
    pts = client.get("/api/storage/savings?days=1").json()["points"]
    n = len(log[-1]["storage"]["heat_kw"])
    assert pts[0]["curve"] == 2.2 and pts[0]["v"] == 1.0
    assert pts[-1]["curve"] == pytest.approx(4.4 * 24 / n, abs=1e-3) and pts[-2]["curve"] == pts[-1]["curve"]
    now = data.timeline(6)["costs"]
    assert now["stored_diff_eur"] == 0.1 and now["hours"] == min(24, n)
    web_storage.clear_cache()


def test_savings_copmap_and_relearn(client, log, monkeypatch):
    web_storage.clear_cache()
    rows = log
    for r in rows:
        r["storage"]["savings_eur_per_day"] = 0.4
    _write_log(rows)
    d = client.get("/api/storage/savings?days=1").json()
    assert d["days"] == 1 and len(d["points"]) == 6 * 24 + 1 and d["points"][-1]["v"] == 0.4
    assert web_storage.clamp_days(5) == 3
    web_storage.clear_cache()
    cm = client.get("/api/storage/copmap").json()
    assert cm["level"] == "info" and "Noch nicht kalibriert" in cm["text"] and cm["bins"] == []
    st = state_store.load() or {}
    st["load_forecast"] = {"cop_map": {"0:30": {"electric_kwh": 2.0, "heat_kwh": 9.0, "temp_energy_kwh": 1.0,
                                                "supply_energy_kwh": 60.0, "hours": 3.0}},
                           "cop_map_history": {"intervals": 120, "from": "2026-01-01T00:00", "until": "2026-02-01T00:00"}}
    state_store.save(st)
    cm = client.get("/api/storage/copmap").json()
    assert cm["bins"] == [{"outdoor": 0.5, "supply": 30.0, "cop": 4.5, "hours": 3.0}] and "120 Heizintervalle" in cm["history"]
    from floortwin import copmap_job
    monkeypatch.setattr(server, "is_ingress", lambda conn: True)
    c = TestClient(server.create_app())
    monkeypatch.setattr(copmap_job, "configured", lambda: False)
    assert not c.post("/api/action/cop_relearn", json={}).json()["ok"]
    monkeypatch.setattr(copmap_job, "configured", lambda: True)
    assert c.post("/api/action/cop_relearn", json={}).json()["ok"]
    assert c.get("/api/storage/copmap").json()["pending"] is True


def test_planeval_and_replay(client, log, monkeypatch):
    web_storage.clear_cache()
    d = client.get("/api/storage/planeval?days=1").json()
    assert d["days"] == 1 and d["plans"] > 100 and "1h" in d["room"] and d["room_series"]
    assert d["table"]["columns"][0] == "Tag" and d["table"]["rows"]
    from floortwin import planeval
    seen = []

    def fake(rows, p, progress=None):
        seen.append(len(rows))
        progress(0.5)
        return {"hours": 24, "storage": {"cost_eur_per_day": 1.0}, "without_storage": {"cost_eur_per_day": 1.2},
                "saving_eur_per_day": 0.2}
    monkeypatch.setattr(planeval, "replay", fake)
    monkeypatch.setattr(server, "is_ingress", lambda conn: True)
    c = TestClient(server.create_app())
    assert c.post("/api/action/storage_replay", json={"days": 1}).json()["ok"]
    for _ in range(100):
        st = c.get("/api/storage/replay").json()
        if not st["running"]:
            break
        import time as _t
        _t.sleep(0.05)
    assert st["result"]["saving_eur_per_day"] == 0.2 and st["days"] == 1 and st["error"] is None and seen[0] > 100
    monkeypatch.setattr(planeval, "replay", lambda rows, p, progress=None: None)
    web_storage._replay_run(1)
    assert "fehlen Daten" in web_storage.replay_state()["error"]


def test_recommend_takes_the_knee_of_cost_and_calm():
    """0.82.0: the largest tolerance whose step still saves ≥ 1 start per 0.50 € a day."""
    rows = [{"tolerance_pct": 0.0, "cost_eur_per_day": 7.27, "starts_per_day": 0.93, "mean_run_h": 23.0},
            {"tolerance_pct": 2.0, "cost_eur_per_day": 7.33, "starts_per_day": 0.5, "mean_run_h": 45.0},
            {"tolerance_pct": 5.0, "cost_eur_per_day": 7.40, "starts_per_day": 0.43, "mean_run_h": 52.0},
            {"tolerance_pct": 10.0, "cost_eur_per_day": 7.52, "starts_per_day": 0.36, "mean_run_h": 64.0}]
    rec = web_storage.recommend(rows)
    assert rec["tolerance_pct"] == 2.0 and "Starts pro Tag 0,50 statt 0,93" in rec["why"]
    rows[2]["starts_per_day"] = 0.2                      # a big gain for 0.07 €: worth it
    assert web_storage.recommend(rows)["tolerance_pct"] == 5.0
    assert web_storage.recommend([]) is None


def test_recommend_looks_past_a_step_that_saves_nothing():
    """0.82.1: the owner's 14 days – 2 % saves no start, 5 % brings 0.71 down to 0.5 a day."""
    rows = [{"tolerance_pct": 0.0, "cost_eur_per_day": 7.466, "starts_per_day": 0.71, "mean_run_h": 30.0},
            {"tolerance_pct": 2.0, "cost_eur_per_day": 7.49, "starts_per_day": 0.71, "mean_run_h": 30.9},
            {"tolerance_pct": 5.0, "cost_eur_per_day": 7.507, "starts_per_day": 0.5, "mean_run_h": 44.9},
            {"tolerance_pct": 10.0, "cost_eur_per_day": 7.545, "starts_per_day": 0.5, "mean_run_h": 45.3}]
    rec = web_storage.recommend(rows, {"cost_eur_per_day": 8.437, "starts_per_day": 0.5})
    assert rec["tolerance_pct"] == 5.0 and "Starts pro Tag 0,50 statt 0,71" in rec["why"] and "0,04 €" in rec["why"]


def test_recommend_says_plainly_when_no_step_saves_a_start():
    """0.82.1: the owner's 3 days – 1 start a day at every step, 0.67 without the store."""
    rows = [{"tolerance_pct": 0.0, "cost_eur_per_day": 3.84, "starts_per_day": 1.0, "mean_run_h": 14.8},
            {"tolerance_pct": 2.0, "cost_eur_per_day": 3.87, "starts_per_day": 1.0, "mean_run_h": 15.0},
            {"tolerance_pct": 5.0, "cost_eur_per_day": 3.90, "starts_per_day": 1.0, "mean_run_h": 15.5},
            {"tolerance_pct": 10.0, "cost_eur_per_day": 3.90, "starts_per_day": 1.0, "mean_run_h": 15.5}]
    base = {"cost_eur_per_day": 4.19, "starts_per_day": 0.67}
    rec = web_storage.recommend(rows, base)
    assert rec["tolerance_pct"] == 0.0
    assert rec["why"].startswith("Keine Stufe spart in diesem Zeitraum einen Start")
    assert "15,5 h statt 14,8 h" in rec["why"] and "0,06 €" in rec["why"]
    assert "1,00 statt 0,67 pro Tag" in rec["why"] and "0,35 € pro Tag" in rec["why"]
    assert "Starts pro Tag statt" not in rec["why"]


def test_autotune_has_its_own_range():
    started = []
    web_storage._REPLAY.update(running=False)
    import threading as _th
    orig = _th.Thread

    class Fake:
        def __init__(self, target=None, args=(), **kw):
            started.append(args)

        def start(self):
            pass
    _th.Thread = Fake
    try:
        assert web_storage.start_autotune({})["ok"] and web_storage.replay_state()["days"] == 14
        web_storage._REPLAY.update(running=False)
        web_storage.start_autotune({"days": 31})
        assert web_storage.replay_state()["days"] == 31
        web_storage._REPLAY.update(running=False)
        web_storage.start_autotune({"days": 3})                 # not a tune range: the default
        assert web_storage.replay_state()["days"] == 14
        web_storage._REPLAY.update(running=False)
        web_storage.start_replay({"days": 3})                   # the replay keeps its own ranges
        assert web_storage.replay_state()["days"] == 3
    finally:
        _th.Thread = orig
        web_storage._REPLAY.update(running=False)


def test_autotune_replays_each_tolerance_and_applies_the_recommendation(client, log, monkeypatch):
    from floortwin import planeval, supervisor
    calls, etas = [], []

    def fake(rows, p, progress=None, band=None, runs=("storage", "without_storage")):
        calls.append((tuple(runs), dict(band or {})))
        progress(1.0)
        etas.append(web_storage._REPLAY.get("eta_s"))              # 0.82.1: the remaining time
        tol = float((band or {}).get("tolerance_pct", 0.0))
        run = {"cost_eur_per_day": 7.0 + 0.01 * tol, "starts_per_day": max(0.2, 1.0 - 0.2 * tol),
               "mean_run_h": 20.0 + tol, "first_hour_max_kw": 1.9, "room_min": 22.1}
        return {"hours": 24, "start": 0.0, "note": "x", "coverage": {"days": 1.0}, **{name: run for name in runs}}
    monkeypatch.setattr(planeval, "replay", fake)
    web_storage._REPLAY.update(running=False)
    web_storage._replay_run(1, tune=True)
    st = web_storage.replay_state()
    assert st["error"] is None and calls[0][0] == ("without_storage",)
    assert [c[1]["tolerance_pct"] for c in calls[1:]] == list(web_storage.TUNE_TOLERANCES)
    res = st["result"]
    assert [r["tolerance_pct"] for r in res["rows"]] == [0.0, 2.0, 5.0, 10.0]
    assert res["short"] and res["coverage"]["days"] == 1.0 and st["eta_s"] is None
    assert all(isinstance(e, int) and e >= 0 for e in etas)
    assert res["rows"][0]["saving_eur_per_day"] == 0.0 and res["rows"][1]["saving_eur_per_day"] == -0.02
    assert res["recommended"]["tolerance_pct"] == 5.0          # 10 %: no start saved any more
    saved = {}
    monkeypatch.setattr(supervisor, "save_options", lambda ch: (saved.update(ch) or True, ""))
    assert web_storage.apply_tolerance({})["ok"] and saved["storage_cost_tolerance_pct"] == 5.0
    assert web_storage.apply_tolerance({"tolerance_pct": 99})["ok"] and saved["storage_cost_tolerance_pct"] == 20.0
    web_storage._REPLAY.update(result=None)
    assert not web_storage.apply_tolerance({})["ok"]


def test_storage_page_is_wired():
    with open(os.path.join(ROOT, "app/floortwin/web/static/app.js"), encoding="utf-8") as fh:
        js = fh.read()
    for needle in ("combo(renderPlan, renderStorage)", '"./api/storage"', "./api/storage/savings?days=", "./api/storage/copmap",
                   "./api/storage/planeval?days=", "./api/storage/replay", "./api/storage/simulate", "!!S.stoSim"):
        assert needle in js
    for name in ("storage_apply", "cop_relearn", "storage_replay"):
        assert name in server.ACTIONS and f'"{name}"' in js


def test_meta_features_and_new_pages(client, monkeypatch):
    from floortwin import config
    monkeypatch.setattr(config, "FIREPLACE_TEMP_ENTITY", "", raising=False)
    monkeypatch.setattr(config, "PRICE_ENTITY", "sensor.nordpool", raising=False)
    f = client.get("/api/meta").json()["features"]
    assert f["fireplace"] is False and f["price_sensor"] is True
    js = open(os.path.join(ROOT, "app/floortwin/web/static/app.js"), encoding="utf-8").read()
    for needle in ('feature: "fireplace"', 'ROUTES = { speicher: "plan", warmwasser: "waermepumpe" }', 'class="diag',
                   'hasFeature("dhw")'):
        assert needle in js


def test_price_source_text_moved():
    from floortwin.storage_texts import price_source_text
    assert "2 h Börsenprognose" in price_source_text(["tibber", "forecast", "forecast"], {"method": "offset", "offset": 0.01, "pairs": 5})


# ---------------------------------------------------------------------------- 0.69.0 status extras
from floortwin.web import status as web_status  # noqa: E402


def test_why_legacy_lock_and_plan_not_executed():
    t0 = datetime(2026, 12, 10, 13, 0, tzinfo=timezone.utc)
    items = why.explain(_row(t0, legacy_lock=True, storage_fallback="fallback"), 15)
    assert items[0]["key"] == "Legacy-Add-on aktiv" and "15 Minuten lang" in items[0]["text"]
    assert items[1]["key"] == "Speicherplan nicht ausgeführt" and "Beobachter nicht bereit" in items[1]["text"]
    assert "eine Weile" in why.explain(_row(t0, legacy_lock=True))[0]["text"]
    assert "solver: infeasible" in why.explain(_row(t0, storage_fallback="solver: infeasible"))[0]["text"]
    assert "hält Regler C das Ziel" in why.explain(_row(t0, storage_fallback="solver: infeasible", C={"source": "C"}))[0]["text"]
    for source in ("fallback", "curve_outside_hours"):                 # 0.134.0: the heating curve heats then, not controller C
        item = why.explain(_row(t0, storage_fallback="observer not ready", C={"source": source}))[0]
        assert item["key"] == "Speicherplan nicht ausgeführt" and item["text"] == "(Beobachter nicht bereit). In diesem Zyklus gilt die gelernte Heizkurve."
    items = why.explain(_row(t0, storage_fallback="indoor temperature missing", C={"source": "room_missing"}, room_fallback={"missing_min": 40}))
    assert items[0]["key"] == "Raumfühler fehlt" and "Speicherplan nicht ausgeführt" not in [i["key"] for i in items]
    assert all(i["key"] not in ("Legacy-Add-on aktiv", "Speicherplan nicht ausgeführt") for i in why.explain(_row(t0)))


def test_status_extras_not_configured(client, log):
    d = client.get("/api/status_extras").json()
    assert d["valves"] == {"configured": False} and d["fire"] == {"configured": False}
    assert d["gains"]["airing"] is False and len(d["glossary"]) == 7 and d["glossary"][0].startswith("**Zwei-Knoten")


def test_status_extras_valves_gains_fire(client, monkeypatch):
    from floortwin import fireplace, gains, valves
    t0 = datetime(2026, 12, 10, 13, 0, tzinfo=timezone.utc)
    row = _row(t0)
    row["meas"].update(valve_open=[1.0], fire_temp=23.0)
    row["observer"]["airing"] = True
    _write_log([row])
    config.set_option("return_valve_entities", "binary_sensor.keller_ug_hkv")
    config.set_option("fireplace_temp_entity", "sensor.kamin")
    monkeypatch.setattr(valves, "load_profile", lambda: {"days": 14, "kv_total": 0.2, "hourly_share": [0.25] * 24,
                                                         "entities": [{"entity": "binary_sensor.keller_ug_hkv", "status": "ok",
                                                                       "kv": 0.21, "ret": -0.2, "open_h": 703, "share": 0.29}]})
    monkeypatch.setattr(gains, "load_profile", lambda: {"active": True, "range_kw": 0.4, "val_mae_4h_without": 0.12,
                                                        "val_mae_4h": 0.1, "hourly_kw": [0.1] * 24})
    monkeypatch.setattr(fireplace, "load", lambda: {"k": 4.0, "learned_at": "2026-12-09T03:20:00+00:00", "fires_learned": 0})
    d = client.get("/api/status_extras").json()
    v, g, f = d["valves"], d["gains"], d["fire"]
    assert v["configured"] and "**offen**" in v["lines"][0] and "0,21 kW" in v["lines"][0] and v["hourly_pct"] == [25.0] * 24
    assert g["airing"] and g["active"] and "gelüftet" in g["lines"][0] and "0,40 kW" in g["lines"][1] and len(g["hourly_kw"]) == 24
    assert f["configured"] and f["lines"][0] == "Kamin aus (23,0 °C)." and f["curve"] and f["curve"][0][0] == 0.0
    assert "Zuletzt gelernt: 2026-12-09 03:20 UTC" in f["note"] and f["requested"] is False


def test_fire_relearn_action(monkeypatch):
    from floortwin import fit as tf
    monkeypatch.setattr(server, "is_ingress", lambda conn: True)
    c = TestClient(server.create_app())
    r = c.post("/api/action/fire_relearn", json={}).json()
    assert r["ok"] and "nächsten Zyklus" in r["message"] and os.path.exists(tf.flag_file())
    assert web_status.status_extras({})["fire"] == {"configured": False}
    os.remove(tf.flag_file())


def test_status_extras_are_wired():
    with open(os.path.join(ROOT, "app/floortwin/web/static/app.js"), encoding="utf-8") as fh:
        js = fh.read()
    for needle in ('extras: "./api/status_extras"', '"fire_relearn"', "Gerade gelüftet", "Gelernte Einflüsse",
                   "Was bedeuten die Begriffe?", 'href="#/einstellungen"'):
        assert needle in js
    assert "vorerst im alten Dashboard, Seite „Modell &amp; Fit“" not in js


# ---------------------------------------------------------------------------- 0.70.0 buttons, import/export
from floortwin.web import jobs  # noqa: E402


def _wait_job(name, timeout=5.0):
    import time
    end = time.time() + timeout
    while jobs.state(name)["running"] and time.time() < end:
        time.sleep(0.02)
    return jobs.state(name)


@pytest.fixture
def clean_jobs():
    jobs.clear()
    yield
    jobs.clear()


def test_jobs_one_per_name_and_payload(clean_jobs):
    import threading
    gate = threading.Event()
    r = jobs.start("t", lambda: (gate.wait(5), (True, "fertig", b"zip"))[1], "läuft")
    assert r == {"ok": True, "message": "läuft"} and jobs.state("t")["running"]
    assert jobs.start("t", lambda: (True, "x"), "läuft")["ok"] is False      # one per name
    gate.set()
    s = _wait_job("t")
    assert s["ok"] and s["message"] == "fertig" and s["finished"] and jobs.payload("t") == b"zip"
    jobs.start("u", lambda: 1 / 0, "läuft")
    s = _wait_job("u")
    assert s["ok"] is False and s["message"].startswith("Fehlgeschlagen:")
    assert set(jobs.states()) == {"t", "u"}


def test_hp_learn_jobs_and_buttons(ing, monkeypatch, clean_jobs):
    from floortwin import ha
    assert not _act(ing, "hp_learn")["ok"] and not _act(ing, "hp_freq_reset")["ok"]   # no frequency entity
    monkeypatch.setattr(config, "HP_COMPRESSOR_FREQUENCY_ENTITY", "sensor.freq")
    monkeypatch.setattr(ha, "create_ha_client", lambda: object())
    monkeypatch.setattr(hpprofile, "update", lambda client: {"status": "ok", "steady_minutes_added": 42, "chunks": 3})
    monkeypatch.setattr(dfprofile, "update", lambda client: {"status": "skipped", "reason": "kein Abtausensor"})
    assert _act(ing, "hp_learn")["ok"]
    assert _wait_job("hp_learn")["message"] == "42 stationäre Minuten neu gelernt (3 Tage abgefragt)."
    assert _act(ing, "defrost_learn")["ok"]
    s = _wait_job("defrost_learn")
    assert s["ok"] is False and s["message"] == "kein Abtausensor"
    assert set(ing.get("/api/jobs").json()) == {"hp_learn", "defrost_learn"}
    monkeypatch.setattr(config, "HP_SOURCE_TEMPERATURE_ENTITY", "sensor.brine")
    assert not _act(ing, "defrost_learn")["ok"]                   # ground source: no defrost profile
    called = []
    monkeypatch.setattr(hpprofile, "reset_frequencies", lambda: called.append(1))
    assert _act(ing, "hp_freq_reset")["ok"] and called == [1]


def test_hp_min_heat_apply_takes_the_server_hint(ing, monkeypatch):
    from floortwin import supervisor
    sent = []
    monkeypatch.setattr(supervisor, "save_options", lambda ch: (sent.append(ch) or (True, "gespeichert")))
    monkeypatch.setattr(hp, "hp_view", lambda: {"min_heat": {"hint_kw": None}})
    assert not _act(ing, "hp_min_heat_apply", {"value": 9})["ok"] and sent == []
    monkeypatch.setattr(hp, "hp_view", lambda: {"min_heat": {"hint_kw": 1.234}})
    r = _act(ing, "hp_min_heat_apply", {"value": 9})
    assert r["ok"] and sent == [{"hp_min_heat_kw": 1.2}] and "1,2 kW" in r["message"]


def _balance_with_sensors():
    setup = balance.Setup(rooms=[balance.Room("A", area_m2=20, entity="sensor.ta"),
                                 balance.Room("B", area_m2=10, entity="sensor.tb")],
                          circuits=[balance.Circuit("a1", "A", "EG", length_m=80, flow_lpm=1.0, return_entity="sensor.ra")],
                          distributors=[balance.Distributor("EG")])
    data = balance_job.load()
    balance_job.save_setup(data, setup, since=datetime(2026, 12, 1, tzinfo=timezone.utc))
    balance_job.save(data)


def test_balance_import_flow(ing, monkeypatch):
    from floortwin import balance_import as bi
    hdr = {"Content-Type": "application/octet-stream"}
    assert not _act(ing, "balimp_analyse")["ok"]                 # no setup yet
    _balance_with_sensors()
    csv = "entity_id,state,last_changed\n" + "".join(
        f"sensor.ta,{21 + i / 10},2026-12-0{1 + i // 4}T0{i % 4}:00:07Z\nsensor.xx,{5 + i},2026-12-0{1 + i // 4}T0{i % 4}:00:07Z\n"
        for i in range(8))
    r = ing.post("/api/upload/balance?name=verlauf.csv", content=csv.encode(), headers=hdr).json()
    assert r["ok"] and "Dateien einlesen" in r["message"]
    T = ing.get("/api/circuits").json()["transfer"]
    assert [f["name"] for f in T["files"]] == ["verlauf.csv"] and T["files"][0]["use"]
    assert ["sensor.ta", "Raum A"] in T["targets"] and T["since"] == "2026-12-01" and T["manifest"] is None
    assert _act(ing, "balimp_select", {"key": "upload/verlauf.csv", "use": False})["ok"]
    assert not _act(ing, "balimp_analyse")["ok"]                 # nothing selected
    assert not _act(ing, "balimp_select", {"key": "upload/nope.csv", "use": True})["ok"]
    _act(ing, "balimp_select", {"key": "upload/verlauf.csv", "use": True})
    assert not _act(ing, "balimp_apply", {"mapping": {}})["ok"]  # not analysed yet
    assert _act(ing, "balimp_analyse")["ok"]
    T = ing.get("/api/circuits").json()["transfer"]
    by = {s["id"]: s for s in T["series"]}
    assert by["sensor.ta"]["entity"] == "sensor.ta" and by["sensor.ta"]["use"] and by["sensor.xx"]["entity"] == ""
    assert not _act(ing, "balimp_apply", {"mapping": {"sensor.xx": {"use": True, "entity": "sensor.evil"}}})["ok"]
    assert not _act(ing, "balimp_apply", {"mapping": "x"})["ok"]
    monkeypatch.setattr(balance_job, "request_run", lambda: None)
    r = _act(ing, "balimp_apply", {"mapping": {"sensor.ta": {"use": True, "entity": "sensor.ta"},
                                               "sensor.xx": {"use": True, "entity": ""}}})
    assert r["ok"] and r["message"].startswith("1 Fühler übernommen")
    M = ing.get("/api/circuits").json()["transfer"]["manifest"]
    assert M["count"] == 1 and M["of"] == 3 and M["from"] == "01.12.2026" and len(M["missing"]) == 2
    assert _act(ing, "balimp_clear")["ok"] and bi.load_manifest() is None
    assert not _act(ing, "balimp_delete", {"name": "nope.csv"})["ok"]
    assert _act(ing, "balimp_delete", {"name": "verlauf.csv"})["ok"] and bi.list_files() == []


def test_balance_since(ing, monkeypatch):
    _balance_with_sensors()
    monkeypatch.setattr(balance_job, "request_run", lambda: None)
    assert not _act(ing, "balance_since", {"since": "gestern"})["ok"]
    assert _act(ing, "balance_since", {"since": "2026-11-20"})["ok"]
    assert ing.get("/api/circuits").json()["transfer"]["since"] == "2026-11-20"


def test_balance_export_and_raw_job(monkeypatch, clean_jobs):
    import io
    import zipfile
    from floortwin import ha
    _balance_data()
    direct = TestClient(server.create_app())
    assert direct.get("/api/balance/export.zip").status_code == 403
    monkeypatch.setattr(server, "is_ingress", lambda conn: True)
    c = TestClient(server.create_app())
    r = c.get("/api/balance/export.zip")
    assert r.status_code == 200 and "README.txt" in zipfile.ZipFile(io.BytesIO(r.content)).namelist()
    assert c.get("/api/balance/export_raw.zip").status_code == 404
    monkeypatch.setattr(ha, "create_ha_client", lambda: object())
    monkeypatch.setattr(balance_job, "raw_nights", lambda client, data: {})
    assert _act(c, "balance_raw_export")["ok"]
    s = _wait_job("balance_raw")
    assert s["ok"] and "0 Nächte" in s["message"]
    assert c.get("/api/circuits").json()["transfer"]["raw"]["ready"]
    assert c.get("/api/balance/export_raw.zip").status_code == 200
    monkeypatch.setattr(server, "is_ingress", lambda conn: False)
    assert c.get("/api/balance/export_raw.zip").status_code == 403


def test_buttons_and_transfer_are_wired():
    with open(os.path.join(ROOT, "app/floortwin/web/static/app.js"), encoding="utf-8") as fh:
        js = fh.read()
    for needle in ('jobs: "./api/jobs"', '"hp_learn"', '"defrost_learn"', '"hp_min_heat_apply"', '"hp_freq_reset"',
                   "Frequenzkurve der Wärmepumpe geändert?", "./api/balance/export.zip", "./api/balance/export_raw.zip",
                   'uploadFiles("balance"', 'action/balimp_select', '"balimp_delete"', '"balimp_analyse"', '"balimp_apply"',
                   '"balimp_clear"', '"balance_since"', '"balance_raw_export"', "Ausgangsstand gilt seit",
                   "PV-Überschuss (kW el)", "<th>PV kW</th>"):
        assert needle in js, needle
    assert "vorerst im alten Dashboard" not in js


# ---------------------------------------------------------------------------- 0.71.0 old dashboard removed
def test_legacy_routes_are_gone(monkeypatch):
    monkeypatch.setattr(server, "is_ingress", lambda conn: True)
    c = TestClient(server.create_app())
    assert c.get("/legacy/").status_code == 404
    js = open(os.path.join(ROOT, "app/floortwin/web/static/app.js"), encoding="utf-8").read()
    html = open(os.path.join(ROOT, "app/floortwin/web/static/index.html"), encoding="utf-8").read()
    for text in (js, html):
        assert "legacy" not in text and "alten Dashboard" not in text and "Altes Dashboard" not in text
    assert 'href="#/einstellungen"' in js and "F.now" in js


def test_freqlimit_view_has_the_status_paragraphs(log, monkeypatch):
    monkeypatch.setattr(config, "HP_FREQ_LIMIT_ENABLED", True)
    monkeypatch.setattr(config, "HP_COMPRESSOR_FREQUENCY_ENTITY", "sensor.freq")
    fl = {"enabled": True, "hz": 53, "mode": "cap", "status": "limiting", "wanted_kw": 4.2, "predicted_kw": 4.3,
          "gap_k": 6.8, "gap_ref_k": 5.7, "ice_factor": 0.96, "ice_extra_hz": 3, "tick": {"phase": "settled"}}
    monkeypatch.setattr(hp.live, "row", lambda: {"freqlimit": fl})
    now = hp.freqlimit_view(24)["now"]
    assert now[0].startswith("**Verdichtergrenze**: 53 Hz") and any(p.startswith("**Vereisung:**") for p in now)
    assert "**Minutenregler:** eingeschwungen." in now
    monkeypatch.setattr(hp.live, "row", lambda: None)
    assert hp.freqlimit_view(24)["now"] == []


# ---------------------------------------------------------------------------- 0.72.0 plan frequency
def test_plan_frequency_in_timeline_storage_and_freqlimit(monkeypatch):
    from floortwin import freqlimit
    calls = []

    def fake(heat, temps, hum=None, st=None, prof=None, off_kw=0.05, occ=None):
        calls.append(len(heat))
        return [None if q < off_kw else int(20 + 5 * q) for q in heat]
    monkeypatch.setattr(freqlimit, "plan_freqs", fake)
    t0 = datetime(2026, 12, 10, 13, 0, tzinfo=timezone.utc)
    old = _row(t0 - timedelta(minutes=10), heat=(3.9, 0.0, 2.0))                     # before 0.72.0
    new = _row(t0, heat=(3.9, 0.0, 2.0))
    new["storage"]["freq_hz"] = [41, None, 30]
    _write_log([old, new])
    plan = data.timeline(24)["plan"]
    assert [p["hz"] for p in plan] == [41, None, 30] and calls == []               # logged value wins
    _write_log([old])
    assert [p["hz"] for p in data.timeline(24)["plan"]] == [39, None, 30] and calls == [3]   # computed
    assert web_storage.series(new["storage"], t0)["hz"] == [41, None, 30]
    assert "hz" not in web_storage.series(dict(new["storage"], freq_hz=None, heat_kw=[0.0]), t0)
    monkeypatch.setattr(config, "HP_FREQ_LIMIT_ENABLED", True)
    monkeypatch.setattr(config, "HP_COMPRESSOR_FREQUENCY_ENTITY", "sensor.freq")
    _write_log([old, new])
    ser = hp.freqlimit_series(24 * 400)
    assert [r["plan_hz"] for r in ser] == [None, 41]


def test_simulation_carries_the_frequency(monkeypatch, log):
    from floortwin import freqlimit
    monkeypatch.setattr(freqlimit, "plan_freqs", lambda heat, temps, hum=None, st=None, prof=None, off_kw=0.05, occ=None:
                        [None if q < off_kw else 33 for q in heat])
    monkeypatch.setattr(server, "is_ingress", lambda conn: True)
    storage_mod.save_inputs(_inputs())
    r = TestClient(server.create_app()).post("/api/storage/simulate", json={"band": {}}).json()
    assert r["ok"] and len(r["series"]["hz"]) == len(r["series"]["heat"])
    assert all((f is None) == (q < 0.05) for f, q in zip(r["series"]["hz"], r["series"]["heat"]))


def test_plan_frequency_is_wired():
    js = open(os.path.join(ROOT, "app/floortwin/web/static/app.js"), encoding="utf-8").read()
    for needle in ("Verdichter Hz (Plan)", '"<th>Hz</th>"', "Plan-Hz", '${tr("Verdichter Hz")} ${lbl}', "· ${p.hz} Hz"):
        assert needle in js, needle


def test_defrost_lock_shows_defrost_and_values_from_before(client, monkeypatch):
    """0.73.0, owner screenshot 2026-12-11 20:03: "Wärmepumpe aus", "Estrich – °C", "Ziel –" during a defrost."""
    monkeypatch.setattr(config, "DEFROST_STATUS_ENTITY", "binary_sensor.defrost_wp")
    t0 = datetime(2026, 12, 11, 19, 50, tzinfo=timezone.utc)
    ok = _row(t0)
    lock = {"type": "cycle", "ts": (t0 + timedelta(minutes=10)).isoformat(), "mode": "active", "status": 3,
            "sent": True, "blocking": ["binary_sensor.defrost_wp"],
            "meas": {"room": 22.51, "outdoor": 0.7, "outlet": 25.5, "power_kw": -5.0, "dhw": False},
            "state": {"room": 22.5, "screed": 24.3, "dist_kw": -1.0},
            "freqlimit": {"hz": 49, "status": "held", "reason": "defrost", "freq_now_hz": 60},
            "blocking_setpoint": {"phase": "hold_defrost"}}
    _write_log([ok, lock])
    n = client.get("/api/now").json()
    assert n["hp_state"] == "defrost" and n["blocking"]
    assert n["screed"] == 24.3                                  # observer, from this cycle
    assert n["slab_target"] == 24.9 and n["target"] == 22.3 and n["gm"] == -268      # from before the lock
    assert set(n["stale"]) == {"slab_target", "target", "gm", "gm_start", "gm_target"} and n["stale_from"] == ok["ts"]
    assert n["cop"] == 3.95
    items = client.get("/api/why").json()["items"]
    assert [i["text"] for i in items if i["key"] == "Sperre"][0].startswith("Abtauung (binary_sensor.defrost_wp)")
    hp_txt = [i["text"] for i in items if i["key"] == "Wärmepumpe"][0]
    assert hp_txt.startswith("taut ab – holt 5,0 kW aus dem Estrich zurück") and "49 Hz" in hp_txt
    L = client.get("/api/loop").json()
    assert L["hp"]["state"] == "defrost" and L["hz_chain"][0].startswith("**Abtauung:**")
    assert data.hp_state(ok) == "running" and data.hp_state(dict(ok, meas=dict(ok["meas"], dhw=True))) == "dhw"


def test_hz_chain_names_plan_limit_and_measurement_apart():
    """0.82.2: limit 27, plan 30, measured 33 – each number with its basis (owner, 16.12. 00:23)."""
    from floortwin.freqlimit_texts import hz_chain
    t0 = datetime(2026, 12, 16, 0, 20, tzinfo=timezone.utc)
    r = _row(t0)
    r["C"].update(source="storage", plan_net_kw=2.21, power_kw=2.77, defrost_factor=0.80)
    r["storage"].update(freq_hz=[30, 30], heat_kw=[2.45, 2.5], outdoor=[0.4, 0.2])
    r["freqlimit"].update(status="limiting", mode="cap", hz=27, freq_now_hz=33, delivered_kw=3.26, wanted_kw=2.77,
                          base_hz=28, ice_extra_hz=-1, ice_full_hz=-1, want_hz=27, kept=False,
                          last_event="dhw", last_event_min=12, above_min=10)
    text = " ".join(hz_chain(r))
    assert "Sie liegt noch 6 Hz über der Grenze von 27 Hz: nach dem Warmwasser vor 12 min" in text
    assert "mit 30 Hz für 2,45 kW im Stundenmittel bei 0,4 °C laut Vorhersage" in text
    assert "die Grenze (27 Hz) gilt für die Wärme dieses Zyklus, daher 3 Hz Unterschied" in text
    r["freqlimit"].update(last_event="start", last_event_min=90, above_min=45)
    assert "seit 45 min 6 Hz über der Grenze" in " ".join(hz_chain(r))
    r["freqlimit"].update(freq_now_hz=28)
    assert "über der Grenze" not in " ".join(hz_chain(r))


def test_loop_explains_how_the_frequency_arises(client):
    t0 = datetime(2026, 12, 11, 19, 50, tzinfo=timezone.utc)
    r = _row(t0)
    r["C"].update(power_kw=4.9, defrost_factor=0.81)
    r["storage"]["freq_hz"] = [44, 44, None, None, 30]
    r["freqlimit"].update(wanted_kw=4.9, base_hz=45, base_kw=4.95, ice_full_hz=6, ice_extra_hz=4, want_hz=49,
                          kept=False, gap_k=9.0, gap_ref_k=6.5, ice_factor=0.92, offset_kw=-0.1, trim_kw=0.0)
    _write_log([r])
    chain = client.get("/api/loop").json()["hz_chain"]
    text = " ".join(chain)
    assert chain[0].startswith("**1. Wärme:**") and "3,95 kW netto" in text and "81 %" in text
    assert "45 Hz" in text and "−0,10 kW" in text
    assert "8 % weniger" in text and "+6 Hz" in text and "höchstens 2 Hz je Regelzyklus" in text and "→ 49 Hz" in text
    assert "**5. Grenze:** 49 Hz" in text and "mit 44 Hz" in text and "daher 5 Hz Unterschied" in text
    old = dict(r["freqlimit"])
    for k in ("base_hz", "base_kw", "ice_full_hz", "want_hz", "kept"):
        old.pop(k)
    from floortwin.freqlimit_texts import hz_chain
    assert any("45 Hz" in x for x in hz_chain(dict(r, freqlimit=old)))      # rows before 0.73.0
    js = open(os.path.join(ROOT, "app/floortwin/web/static/app.js"), encoding="utf-8").read()
    assert "So entsteht die Frequenz" in js and "L.hz_chain" in js


def test_cop_sentence():
    br = {"steady_cop": 4.9, "cycle_cop": 3.7, "heat_factor": 0.8, "el_factor": 1.06, "cycle_min": 52.0,
          "defrost_min": 6.0, "defrost_heat_kwh": -0.45, "defrost_el_kwh": 0.12, "frost": True}
    s = why.cop_sentence({"plan_cop": 3.3, "outdoor": 0.7, "hz": 40, "br": br})
    assert s["key"] == "COP" and s["text"].startswith("3,30 im Plan statt 4,9 im reinen Heizbetrieb (0,7 °C, 40 Hz)")
    assert "0,45 kWh aus dem Estrich" in s["text"] and "4,9 × 0,80 ÷ 1,06 = 3,7" in s["text"]
    assert "Anläufe, Teillast" in s["text"]
    assert "lernt das Abtau-Profil" in why.cop_sentence({"plan_cop": 3.3, "outdoor": 0.7, "br": None})["text"]
    warm = why.cop_sentence({"plan_cop": 4.4, "outdoor": 9.0, "br": dict(br, frost=False, steady_cop=4.9)})
    assert "keine Abtauung" in warm["text"]
    assert why.cop_sentence(None) is None


def test_cop_sentence_shows_the_defrost_per_hour():
    """0.77.0: the owner's case (21 Hz, 5.2 °C) – one defrost in six hours is +13 % at 0.45 kW."""
    br = {"steady_cop": 4.95, "cycle_cop": 4.34, "heat_factor": 0.932, "el_factor": 1.064, "cycle_min": 359.0,
          "defrost_min": 16.0, "defrost_heat_kwh": -0.48, "defrost_el_kwh": 0.26, "heat_kw": 2.23, "frost": True}
    text = why.cop_sentence({"plan_cop": 4.34, "outdoor": 5.2, "hz": 21, "br": br})["text"]
    assert "eine Abtauung kostet 0,36 kWh Strom (0,26 fürs Abtauen + 0,10, um die Wärme" in text
    assert "über Ø 359 min verteilt 0,06 kW zusätzlich zu 0,45 kW Heizstrom (+13 %)" in text
    assert "Pro Stunde" not in why.cop_sentence({"plan_cop": 4.34, "outdoor": 5.2, "hz": 21,
                                                 "br": dict(br, defrost_el_kwh=None)})["text"]


def test_why_has_the_cop_sentence(client, log):
    items = client.get("/api/why").json()["items"]
    assert any(i["key"] == "COP" and i["text"].startswith("3,95 im Plan") for i in items)


def test_fireplace_has_its_own_page():
    js = open(os.path.join(ROOT, "app/floortwin/web/static/app.js"), encoding="utf-8").read()
    assert 'id: "kamin", label: tr("Kamin"), render: renderFire' in js
    assert "${fireHTML(X.fire)}" not in js and 'c("Kamin"' not in js          # gone from Übersicht
    assert "Kein Kamin eingestellt" in js and 'href="#/kamin"' in js
    assert 'BLOCK_DE = { defrost: tr("Abtauung")' in js and 'tr(" zurück")' in js


# ------------------------------------------------------------------ 0.75.0: heating curve and statistics
def test_heating_curve_cost_everywhere(log):
    from floortwin.web import storage as wsto
    t = datetime.fromisoformat(log[-1]["ts"]) + timedelta(minutes=10)
    row = _row(t)
    row["storage"].update(curve_heat_kwh=40.0, curve_el_kwh=10.0, curve_cost_eur=3.75, savings_vs_curve_eur=2.58,
                          curve_heat_kw=[8.0] * 5)
    _write_log(log + [row])
    assert data.now_view(row)["curve_cost_eur"] == 3.75
    assert data.timeline(6)["costs"]["savings_vs_curve_eur"] == 2.58
    assert wsto.kpis(row["storage"])["curve_cost_eur"] == 3.75
    assert wsto.series(row["storage"], t)["curve"] == [8.0] * 5
    assert data.loop_view(row)["plan"]["curve_cost_eur"] == 3.75
    row["storage"]["unexplained_kwh"] = -11.3                   # 0.108.1: the reason for a "dearer" plan
    assert data.timeline(6)["costs"].get("unexplained_kwh") is None and wsto.kpis(row["storage"])["unexplained_kwh"] == -11.3
    assert data.now_view(row)["unexplained_kwh"] == -11.3
    assert "gegenüber reiner Heizkurve" in {i["key"]: i["text"] for i in why.explain(row)}["Ersparnis"]
    old = _row(t, target=22.0)                                   # older row: computed with the active parameters
    cc = data.curve_cost(old["storage"], old["target"])
    assert cc["curve_heat_kwh"] > 0 and cc["curve_cost_eur"] > 0
    assert data.curve_cost(_row(t)["storage"]) == {}            # no target: nothing
    js = open(os.path.join(ROOT, "app/floortwin/web/static/app.js"), encoding="utf-8").read()
    # 0.81.0: one headline number against normal control; the curve comparison in "Details"
    for s in ("nur Heizkurve", "curveDetails(k)", "curveDetails(costs", "unexplainedNote(o)", "Ersparnis gegenüber normaler Regelung", '"Nur Heizkurve"'):
        assert s in js
    assert "curveTxt(" not in js


def test_stats_page_and_api(client, monkeypatch):
    from floortwin import stats
    monkeypatch.setattr(stats, "summary", lambda period="day", now=None: {"period": period, "rows": [], "configured": True})
    from floortwin.web import statsview
    statsview._CACHE.clear()
    assert client.get("/api/stats?period=month").json()["period"] == "month"
    assert client.get("/api/stats?period=bogus").json()["period"] == "day"
    js = open(os.path.join(ROOT, "app/floortwin/web/static/app.js"), encoding="utf-8").read()
    assert 'id: "statistik", label: tr("Statistik"), render: renderStats' in js
    for s in ("TAZ", "MAZ", "JAZ", "Statistik neu berechnen", "stats_relearn", 'tr("{0} Heizen", [az])', 'tr("{0} Warmwasser", [az])'):
        assert s in js
    assert statsview.relearn()["ok"] is False                   # no electricity entity in the test options


def test_pv_and_wind_in_history_and_plan(log):
    """0.76.1: measured PV and the gross PV forecast are shown even when no surplus is left."""
    t = datetime.fromisoformat(log[-1]["ts"]) + timedelta(minutes=10)
    row = _row(t)
    row["meas"]["wind"] = 4.8
    row["storage"].update(pv_kw=[0.3, 1.2, 0.8, 0.0, 0.0], pv_surplus_kw=[0.0, 0.2, 0.0, 0.0, 0.0])
    _write_log(log + [row])
    tl = data.timeline(6)
    assert tl["history"][-1]["pv"] == 0.28
    assert [p["pv_fc"] for p in tl["plan"]] == [0.3, 1.2, 0.8, 0.0, 0.0]
    assert tl["plan"][1]["pv"] == 0.2
    pts = hp.history(24, max_points=10000)["points"]
    assert pts[-1]["pv"] == 0.28 and pts[-1]["wind"] == 4.8 and pts[0]["wind"] is None
    js = open(os.path.join(ROOT, "app/floortwin/web/static/app.js"), encoding="utf-8").read()
    assert 'name: tr("PV-Prognose")' in js and "PV-Prognose (kW el)" in js and 'tr("Wind m/s")' in js
    assert "PV (kW el, gestrichelt: Prognose)" in js


def test_wind_note_explains_the_fit():
    from floortwin import report
    assert report.wind_note({}) is None
    base = {"wind_share": 0.966, "wind_mean_ms": 2.91, "fixed": ["gfp", "kv", "uw"]}
    assert "am Rand 0" in report.wind_note(dict(base, bound_fixed=["uw"]))
    assert "97 %" in report.wind_note(dict(base, bound_fixed=["uw"]))
    assert "zu wenig Messwerte" in report.wind_note(dict(base, wind_share=0.2))
    assert "zu wenig Wind" in report.wind_note(dict(base, wind_mean_ms=0.3))
    assert "von null" in report.wind_note(dict(base, fixed=[], weak_kept=["uw"]))
    assert "0,0026" in report.wind_note({"wind_share": 0.9, "wind_mean_ms": 2.0, "fixed": [],
                                         "params_new": {"uw": 0.0026}})
    level, text = report.fit_headline({"fit": dict(base, status="accepted", bound_fixed=["uw"]),
                                       "finished_at": "2026-12-13T06:43:22+00:00"})
    assert level == "success" and "Wind im Training" in text


def test_settings_section_error_keeps_the_page(client, monkeypatch):
    # 0.83.1: owner saw "./api/settings: 500" – one failing section must not take the page down
    from floortwin.web import settings as web_settings

    def boom():
        raise KeyError("months")
    monkeypatch.setattr(web_settings, "import_view", boom)
    r = client.get("/api/settings")
    assert r.status_code == 200
    d = r.json()
    assert d["import"]["error"] == "KeyError: 'months'"
    assert d["wizard"]["fields"] and d["expert"]["groups"]
    monkeypatch.setattr(web_settings, "expert_view", lambda: {"x": float("nan")})
    assert "error" in client.get("/api/settings").json()["expert"]       # NaN would break the JSON


def test_band_variants_compare_recommend_and_apply(monkeypatch):
    """0.92.0: today's offsets, pre-heat only, lower only and the compromise against C; the cheapest
    variant that keeps the room below target − 0.1 K in at most 2 % of the hours is recommended."""
    from floortwin import planeval, supervisor
    config.set_option("price_cheap_offset_k", 0.2)
    config.set_option("price_expensive_offset_k", 0.2)
    vs = web_storage.band_variants()
    assert [(v["id"], v["cheap_k"], v["expensive_k"]) for v in vs] == [
        ("now", 0.2, 0.2), ("preheat", 0.2, 0.0), ("lower", 0.0, 0.2), ("mix", 0.3, 0.1)]
    calls = []
    cost = {(0.2, 0.2): 6.0, (0.2, 0.0): 6.6, (0.0, 0.2): 6.2, (0.3, 0.1): 6.4}
    below = {(0.2, 0.2): 0.2, (0.2, 0.0): 0.0, (0.0, 0.2): 0.25, (0.3, 0.1): 0.01}

    def fake(rows, p, progress=None, band=None, runs=("storage", "without_storage")):
        calls.append(dict(band or {}))
        progress(1.0)
        key = (band or {}).get("cheap_k"), (band or {}).get("expensive_k")
        run = {"cost_eur_per_day": cost.get(key, 7.0), "below_share": below.get(key, 0.0), "hours_below": 5,
               "room_mean_dev_k": 0.0, "room_min_dev_k": -0.1, "hours_above": 3}
        return {"hours": 240, "start": 0.0, "note": "x", "coverage": {"days": 10.0}, **{name: run for name in runs}}
    monkeypatch.setattr(planeval, "replay", fake)
    web_storage._REPLAY.update(running=False)
    web_storage._replay_run(10, bands=True)
    st = web_storage.replay_state()
    res = st["result"]
    assert st["error"] is None and res["kind"] == "bands" and len(res["bands"]) == 4 and len(calls) == 5
    assert res["bands"][0]["saving_eur_per_day"] == 1.0
    rec = res["recommended"]
    assert rec["id"] == "mix" and rec["cheap_k"] == 0.3                              # cheapest calm one
    assert web_storage.apply_tolerance({})["ok"] is False                           # not a tolerance result
    saved = {}
    monkeypatch.setattr(supervisor, "save_options", lambda ch: (saved.update(ch) or True, ""))
    assert web_storage.apply_band_variant({})["ok"]
    assert saved == {"price_cheap_offset_k": 0.3, "price_expensive_offset_k": 0.1}
    assert web_storage.apply_band_variant({"cheap_k": 5, "expensive_k": -1})["ok"]
    assert saved == {"price_cheap_offset_k": 2.0, "price_expensive_offset_k": 0.0}
    web_storage._REPLAY.update(result=None)
    assert not web_storage.apply_band_variant({})["ok"]
    config.set_option("price_expensive_offset_k", 0.0)               # duplicates are left out
    assert [v["id"] for v in web_storage.band_variants()] == ["now", "lower", "mix"]
    assert web_storage.start_bandtune({"days": 3})["ok"] and web_storage.replay_state()["days"] == 14
    web_storage._REPLAY.update(running=False)


def test_status_extras_comfort_in_the_band(client):
    # 0.93.0: the overview judges the room by the comfort band of the options, not ± 0.2 K
    from floortwin.web import storage as web_storage
    t0 = datetime(2026, 12, 10, 13, 0, tzinfo=timezone.utc)
    rows = [_row(t0 - timedelta(minutes=10 * i), room=22.3 + (0.4 if i < 12 else -0.3 if i < 18 else 0.0),
                 target=22.3, climate="heating") for i in range(36, -1, -1)]
    _write_log(rows)
    config.set_option("storage_mode", "active")
    web_storage.clear_cache()
    c = client.get("/api/status_extras").json()["comfort"]
    assert c["source"] == "storage" and c["band_lower_k"] == 0.2 and c["band_upper_k"] == 0.5
    assert c["hours_below"] == pytest.approx(1.0) and c["hours_above"] == 0.0 and c["days"] == 7
    config.set_option("storage_mode", "off")
    for r in rows:                                       # 0.125.0: the band of whoever was in charge then
        r["C"] = dict(r["C"], source="C")
    _write_log(rows)
    web_storage.clear_cache()
    c = client.get("/api/status_extras").json()["comfort"]
    assert c["source"] == "C" and c["hours_above"] == pytest.approx(2.0) and c["hours_below"] == pytest.approx(1.0)
    config.set_option("storage_mode", config.DEFAULTS["storage_mode"])


def test_standard_expert_toggle_is_wired():
    with open(os.path.join(ROOT, "app/floortwin/web/static/index.html"), encoding="utf-8") as fh:
        html = fh.read()
    with open(os.path.join(ROOT, "app/floortwin/web/static/app.js"), encoding="utf-8") as fh:
        js = fh.read()
    assert 'id="st-level"' in html
    assert 'try { return localStorage.getItem(LEVEL_KEY) === "expert" ? "expert" : "standard"; } catch (e) { return "standard"; }' in js
    assert "try { localStorage.setItem(LEVEL_KEY, S.level); } catch (e)" in js
    assert "isExpert() || active.diag" in js                 # the Diagnose menu only for experts
    assert 'expertNeeds: ["stoCop", "stoPe", "stoReplay"]' in js
    for fn in ("renderStorage", "renderHeatPump", "renderSettings"):
        body = js[js.index(f"function {fn}("):]
        assert "isExpert()" in body[:body.index("\nfunction ")], fn


def _app_js():
    with open(os.path.join(ROOT, "app/floortwin/web/static/app.js"), encoding="utf-8") as fh:
        return fh.read()


def test_room_tile_shows_set_target_next_to_shifted_target(client):
    """0.95.2, owner screenshot 2026-12-20 17:36: "Ziel 22,5" while input_number.soll_rt is 22.3 (room shift +0.2 K)."""
    t0 = datetime(2026, 12, 20, 16, 30, tzinfo=timezone.utc)
    _write_log([_row(t0, room=22.77, target=22.3, target_eff=22.5)])
    n = client.get("/api/now").json()
    assert n["target"] == 22.5 and n["target_set"] == 22.3
    _write_log([_row(t0, target=22.3)])
    n = client.get("/api/now").json()
    assert n["target"] == n["target_set"] == 22.3                # no shift: the tile stays "Ziel 22,3"
    js = _app_js()
    assert "targetText(n, narrow)" in js and "targetText(n, false)" in js and 'tr("Ziel {0} (Soll {1} {2} K Räume)"' in js
    assert 'tr("{0} K zum Ziel für den Referenzfühler"' in js and "Übersetzt das Raumziel auf den Referenzfühler" in js


def test_legend_shows_the_line_pattern():
    """0.95.4, owner 2026-12-20: solid and dashed lines looked alike in every legend."""
    import shutil
    import subprocess
    js = _app_js()
    assert "itemWidth: 22" in js and "set(legendIcons(opt), ...rest)" in js
    assert 'tr("Raum (gestrichelt = Plan)")' not in js and '<i class="dash"' in js
    node = shutil.which("node")
    if not node:
        pytest.skip("node not installed")
    start = js.index("const LEGEND_DASH")
    end = js.index("\n}\n", js.index("function legendIcons")) + 3
    probe = js[start:end] + """
const o = legendIcons({ legend: {}, series: [
  { name: "a", type: "line", lineStyle: { width: 2 } }, { name: "b", type: "line", lineStyle: { type: "dashed" } },
  { name: "c", type: "line", lineStyle: { type: [6, 4] } }, { name: "d", type: "line", lineStyle: { type: [3, 3] } },
  { name: "e", type: "bar" }, { name: "b", type: "line" }, { type: "line" }] });
console.log(JSON.stringify(o.legend.data.map((x) => [x.name, x.icon === "rect" ? "rect" : x.icon === LEGEND_DASH ? "dash" : "dot"])));
console.log(JSON.stringify(legendIcons({ legend: { data: ["x"] }, series: [] }).legend.data));
"""
    out = subprocess.run([node, "-e", probe], capture_output=True, text=True, timeout=30).stdout.splitlines()
    assert json.loads(out[0]) == [["a", "rect"], ["b", "dash"], ["c", "dash"], ["d", "dot"], ["e", "rect"]]
    assert json.loads(out[1]) == ["x"]                               # an explicit legend stays as it is


def test_timeline_plan_carries_the_target_per_hour(client):
    """0.95.5: the comfort band of the plan chart follows the shifted target hour by hour."""
    t0 = datetime(2026, 12, 21, 9, 50, tzinfo=timezone.utc)
    row = _row(t0, target=22.3, target_eff=22.5)
    row["storage"]["target_shift_k"] = [0.2, 0.1, 0.0, -0.1, 0.05]
    _write_log([row])
    plan = client.get("/api/timeline").json()["plan"]
    assert [p["target"] for p in plan] == [22.5, 22.4, 22.3, 22.2, 22.35]
    js = _app_js()
    assert "data: bandAreas(hist, plan, target," in js


def test_timeline_pv_band_inputs(client, monkeypatch):
    """0.95.6, owner 2026-12-21: the PV band should be drawn and follow the target like the price band."""
    monkeypatch.setattr(config, "STORAGE_MODE", "active")
    t0 = datetime(2026, 12, 21, 11, 0, tzinfo=timezone.utc)
    row = _row(t0, target=22.3, target_eff=22.5)
    row["storage"]["pv_surplus_kw"] = [1.2, 0.0, 0.0, 0.0, 0.0]
    row["storage"]["target_shift_k"] = [0.2, 0.1, 0.0, 0.0, 0.0]
    _write_log([row])
    tl = client.get("/api/timeline").json()
    assert tl["history"][-1]["pv_sur"] == 1.2 and "pv_k" in tl["band"]
    assert client.get("/api/storage").json()["series"]["shift"][:2] == [0.2, 0.1]
    js = _app_js()
    assert "data: pvBandAreas(hist, plan," in js and 'tr("Vorheizen mit PV bis")' in js
    assert js.count('tr("Komfortband (−{0} / +{1} K)"') == 2             # 0.111.3: legend of both room charts


def test_no_function_name_twice():
    """0.128.1: a second ``compareHTML`` silently replaced the first one and "Modell & Fit" no longer opened."""
    import re
    from collections import Counter
    with open(os.path.join(ROOT, "app/floortwin/web/static/app.js"), encoding="utf-8") as fh:
        names = re.findall(r"^(?:async )?function (\w+)", fh.read(), re.M)
    assert len(names) > 100 and [n for n, k in Counter(names).items() if k > 1] == []
