"""0.89.0: outages – fast re-publish, status for a missing heating control, sensor health."""

import json
from datetime import datetime, timezone

import pytest

from floortwin import balance, balance_job, config, cycle, health, outputs

from .fake_ha import BASE, FakeHA

T0 = datetime(2026, 12, 19, 22, 0, tzinfo=timezone.utc).timestamp()


class HA(FakeHA):
    def __init__(self, values=None):
        super().__init__(dict(BASE, **(values or {})))
        self.services = []
        self.exists = {}

    def _service(self, domain, service, body, timeout=15.0):
        self.services.append((domain, service, body))

    def entity_exists(self, entity_id):
        return self.exists.get(entity_id, True)


def _check(ha, now, pub=True):
    return health.update(ha, ha.get_all_states(), now, outputs.Publisher(ha, False) if pub else None)


def test_inputs_cover_options_and_circuits_not_outputs():
    config.set_option("return_valve_entities", "binary_sensor.valve")
    data = balance_job.load()
    balance_job.save_setup(data, balance.Setup(
        rooms=[balance.Room("Bad", "sensor.bad")],
        circuits=[balance.Circuit(name="c1", room="Bad", return_entity="sensor.rl_c1")],
        distributors=[balance.Distributor(name="d1", supply_entity="sensor.vl_d1")]),
        since=datetime(2026, 10, 1, tzinfo=timezone.utc))
    balance_job.save(data)
    ents = dict(health.inputs())
    for e in ("sensor.room", "sensor.outdoor", "climate.hp", "binary_sensor.valve", "sensor.bad",
              "sensor.rl_c1", "sensor.vl_d1"):
        assert e in ents, e
    assert config.TARGET_OUTLET_TEMP_ENTITY not in ents and "sensor.floortwin_compressor_max_hz" not in ents
    assert ents["sensor.bad"] == "Raum Bad" and ents["sensor.rl_c1"] == "Rücklauf Kreis c1"
    assert ents["sensor.room"] == "Innenraumtemperatursensor"


def test_failure_confirmed_next_check_then_recovery_with_duration():
    config.set_option("notify_service", "notify.mobile_app_phone")
    ha = HA()
    _check(ha, T0)
    ha.values["sensor.room"] = "unavailable"
    r = _check(ha, T0 + 600)
    assert r["pending"] == ["sensor.room"] and not r["failed"] and not ha.services   # not yet reported
    r = _check(ha, T0 + 1200)
    assert r["failed"] == ["sensor.room"] and r["events"][0]["kind"] == "failed"
    value, attrs = ha.written[health.NOTIFY_ENTITY]
    assert value == 1 and attrs["failed"][0]["entity"] == "sensor.room" and attrs["event_id"] == 1
    assert "Ausgefallen: Innenraumtemperatursensor (sensor.room)" in attrs["message"]
    assert ha.services[-1] == ("notify", "mobile_app_phone",
                               {"title": "FloorTwin", "message": attrs["message"]})
    _check(ha, T0 + 1800)                                             # still failed: no new event
    assert len(ha.services) == 1
    ha.values["sensor.room"] = 22.4
    r = _check(ha, T0 + 2400)
    assert r["events"] == [{"kind": "recovered", "entity": "sensor.room", "minutes": 30.0}]
    value, attrs = ha.written[health.NOTIFY_ENTITY]
    assert value == 0 and attrs["event_id"] == 2 and "Wieder da nach 30 min" in attrs["message"]
    assert len(ha.services) == 2


def test_short_outage_only_counted_and_missing_entity_fails():
    ha = HA()
    ha.values["sensor.outdoor"] = "unknown"
    _check(ha, T0)
    ha.values["sensor.outdoor"] = 1.0
    r = _check(ha, T0 + 120)
    assert r["events"] == [{"kind": "short", "entity": "sensor.outdoor", "minutes": 2.0}]
    assert health.load()["counts"]["sensor.outdoor"]["n"] == 1
    assert "Kurz ausgefallen (höchstens 2 min)" in ha.written[health.NOTIFY_ENTITY][1]["message"]
    del ha.values["sensor.supply"]
    _check(ha, T0 + 600)
    r = _check(ha, T0 + 1200)
    assert r["failed"] == ["sensor.supply"]


def test_ha_unreachable_event_when_back():
    ha = HA()
    health.ha_unreachable(T0)
    health.ha_unreachable(T0 + 600)                                    # keeps the first time
    r = _check(ha, T0 + 1500)
    assert r["events"] == [{"kind": "ha_unreachable", "entity": "", "minutes": 25.0}]
    assert "Home Assistant war 25 min nicht erreichbar" in ha.written[health.NOTIFY_ENTITY][1]["message"]


def test_history_statistics_count_outages():
    start = T0 - 7 * 86400

    def iso(x):
        return datetime.fromtimestamp(x, tz=timezone.utc).isoformat()
    series = [{"entity_id": "sensor.room", "state": "22.1", "last_changed": iso(start - 50)},
              {"state": "unavailable", "last_changed": iso(T0 - 7200)},
              {"state": "22.0", "last_changed": iso(T0 - 6600)},
              {"state": "unknown", "last_changed": iso(T0 - 600)}]
    out = health.outages_from_history(series, start, T0)
    assert out["n"] == 2 and out["minutes"] == pytest.approx(20.0)

    class H(HA):
        def get_history_bulk(self, ids, start, end=None, timeout=120):
            return [series]
    stats = health.history_stats(H(), T0)
    assert stats["per"]["sensor.room"]["n"] == 2 and stats["per"]["sensor.outdoor"]["seen"] is False
    v = health.view()
    row = next(r for r in v["rows"] if r["entity"] == "sensor.room")
    assert row["outages_7d"] == 2 and row["minutes_7d"] == 20.0


def test_sensors_page(monkeypatch):
    from fastapi.testclient import TestClient
    from floortwin.web import server
    ha = HA()
    ha.values["sensor.room"] = "unavailable"
    _check(ha, T0)
    _check(ha, T0 + 600)
    j = TestClient(server.create_app()).get("/api/sensors").json()
    assert j["rows"][0]["entity"] == "sensor.room" and j["rows"][0]["failed_since"]
    assert j["entity"] == "sensor.floortwin_notification" and j["events"][0]["kind"] == "failed"


# ------------------------------------------------------------------ status and fast re-publish
def test_unavailable_heating_control_is_missing_sensor_not_off():
    ha = HA({"climate.hp": "unavailable"})
    ft = cycle.FloorTwin(ha)
    row = ft.run_cycle(T0)
    assert row["status"] == outputs.STATE_MISSING_SENSORS and not row.get("sent")
    assert ha.written["sensor.floortwin_status"][1]["missing"] == ["climate.hp"]
    ha.values["climate.hp"] = "off"
    assert ft.run_cycle(T0 + 600)["status"] == outputs.STATE_OFF


def test_rerun_after_network_failure_and_when_outputs_are_gone():
    ha = HA()
    ft = cycle.FloorTwin(ha)
    ha.fail = True
    assert ft.run_cycle(T0)["status"] == outputs.STATE_NETWORK
    assert not ft.needs_rerun(T0 + 30) and ft.needs_rerun(T0 + 61)
    ha.fail = False
    row = ft.run_cycle(T0 + 61)
    assert row.get("sent") and row["status"] == outputs.STATE_OK
    assert not ft.needs_rerun(T0 + 90)                                 # outlet still there
    assert not ft.needs_rerun(T0 + 125)
    ha.exists[config.TARGET_OUTLET_TEMP_ENTITY] = False               # HA restarted: REST states gone
    assert not ft.needs_rerun(T0 + 150)                                # probed at most once a minute
    assert ft.needs_rerun(T0 + 190)


def test_main_loop_breaks_for_rerun():
    from floortwin.__main__ import run_forever

    class FT:
        def __init__(self):
            self.cycles = []

        def run_cycle(self, now):
            self.cycles.append(now)
            return {"status": 3}

        def blocking_changed(self):
            return False

        def needs_rerun(self, now):
            return now - self.cycles[-1] >= 60

    t = {"now": 0.0}
    ft = FT()
    run_forever(ft, 600, max_cycles=2, clock=lambda: t["now"], sleep=lambda s: t.__setitem__("now", t["now"] + s))
    assert ft.cycles[1] - ft.cycles[0] <= 75
