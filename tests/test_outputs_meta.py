"""0.56.0: every own output is a fully described Home Assistant sensor."""

import math

import pytest

from floortwin import config, cycle, outputs
from floortwin.ha import HAClient

from .fake_ha import BASE, FakeHA

T0 = 1_796_000_000.0
# Home Assistant: device classes and the state classes they allow (None = no state_class)
ALLOWED = {"temperature": {"measurement"}, "power": {"measurement"}, "frequency": {"measurement"},
           "duration": {"measurement", "total", "total_increasing"},
           "energy": {None, "total", "total_increasing"}, "timestamp": {None}}


@pytest.mark.parametrize("entity", sorted(outputs.OWN))
def test_own_metadata_is_complete(entity):
    meta = outputs.OWN[entity]
    for key in ("unique_id", "friendly_name", "icon"):
        assert meta.get(key), (entity, key)
    dc = meta.get("device_class")
    if dc:
        assert bool(meta.get("unit_of_measurement")) == (dc != "timestamp"), entity       # a time has no unit
        assert meta.get("state_class") in ALLOWED[dc], entity
    if meta.get("state_class"):
        assert meta.get("unit_of_measurement"), entity


def test_unique_ids_are_unique():
    ids = [m["unique_id"] for m in outputs.OWN.values()] + [m["unique_id"] for m in outputs.shared_meta().values()]
    assert len(ids) == len(set(ids))


def test_cycle_writes_only_described_sensors():
    config.set_option("storage_mode", "shadow")
    ha = FakeHA(BASE)
    ft = cycle.FloorTwin(ha)
    for i in range(3):
        ft.run_cycle(T0 + 600 * i)
    for entity, (_, attrs) in ha.written.items():
        assert attrs.get("unique_id") and attrs.get("friendly_name"), entity


def test_renamed_outputs_keep_their_metadata():
    config.set_option("hp_freq_limit_entity", "sensor.my_cap")
    config.set_option("dhw_go_entity", "sensor.my_dhw_go")
    cap, go = outputs.own_meta("sensor.my_cap"), outputs.own_meta("sensor.my_dhw_go")
    assert cap["device_class"] == "frequency" and cap["unique_id"] == "my_cap"
    assert go["icon"] and go["unique_id"] == "my_dhw_go"
    assert outputs.own_meta("sensor.something_else") == {}


@pytest.mark.parametrize("value", [math.nan, math.inf, None])
def test_set_state_writes_unknown_for_missing_numbers(monkeypatch, value):
    sent = {}

    class Resp:
        def raise_for_status(self):
            return None

    def post(url, headers=None, json=None, timeout=None):
        sent.update(json)
        return Resp()

    import floortwin.ha as ha_mod
    monkeypatch.setattr(ha_mod.requests, "post", post)
    client = HAClient.__new__(HAClient)
    client.url, client.headers, client.timeout = "http://ha", {}, 1
    assert client.set_state("sensor.floortwin_outlet", value, {}, round_digits=1)
    assert sent["state"] == "unknown"


def test_legacy_lock_also_on_the_off_and_blocking_paths():
    for extra in ({"climate.hp": "off"}, {"binary_sensor.dhw": "on"}):
        ha = FakeHA(dict(BASE, **{"sensor.ml_heating_state": 0}, **extra))
        row = cycle.FloorTwin(ha).run_cycle()
        assert row["legacy_lock"], extra
        assert "sensor.ml_vorlauftemperatur" not in ha.written, extra
        assert "producer" not in ha.written.get("sensor.ml_heating_state", (None, {}))[1], extra
