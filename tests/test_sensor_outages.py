"""0.92.3 (review B2–B4): room sensor away, outdoor temperature away, a learned maximum of 0 kW."""

import pytest

from floortwin import config, cycle, outputs

from .fake_ha import BASE, FakeHA

T0 = 1_796_000_000.0


@pytest.fixture(autouse=True)
def _fallback_default():
    yield
    config.set_option("fallback_room_missing_min", 30)


def _running(ha=None):
    ha = ha or FakeHA(BASE)
    ft = cycle.FloorTwin(ha)
    assert ft.run_cycle(T0)["status"] == outputs.STATE_OK
    return ha, ft


def test_room_sensor_away_sends_the_heating_curve_after_30_min():
    ha, ft = _running()
    del ha.values["sensor.room"]
    row = ft.run_cycle(T0 + 600)                       # 0 min missing: as before, nothing is sent
    assert row["status"] == outputs.STATE_MISSING_SENSORS and "room_fallback" not in row
    ha.written.pop("sensor.ml_vorlauftemperatur", None)
    row = ft.run_cycle(T0 + 600 + 20 * 60)             # 20 min
    assert row["status"] == outputs.STATE_MISSING_SENSORS
    assert "sensor.ml_vorlauftemperatur" not in ha.written
    row = ft.run_cycle(T0 + 600 + 40 * 60)             # 40 min: the model heating curve goes out
    assert row["status"] == outputs.STATE_FALLBACK and row["C"]["source"] == "room_missing"
    assert row["room_fallback"]["missing_min"] == 40
    outlet = ha.written["sensor.ml_vorlauftemperatur"][0]
    assert config.CLAMP_MIN_ABS <= outlet <= config.CLAMP_MAX_ABS
    ha.values["sensor.room"] = 22.3                    # sensor back: controller C again
    row = ft.run_cycle(T0 + 600 + 50 * 60)
    assert row["status"] == outputs.STATE_OK and row["C"]["source"] in ("C", "storage")
    assert "room_missing_since" not in ft.state


def test_room_fallback_can_be_switched_off():
    config.set_option("fallback_room_missing_min", 0)
    ha, ft = _running()
    del ha.values["sensor.room"]
    ft.run_cycle(T0 + 600)
    row = ft.run_cycle(T0 + 600 + 120 * 60)
    assert row["status"] == outputs.STATE_MISSING_SENSORS


def test_room_fallback_needs_target_and_outdoor():
    ha = FakeHA(BASE)
    del ha.values["sensor.room"]
    del ha.values["input_number.target"]                # never seen: nothing to go on with
    ft = cycle.FloorTwin(ha)
    ft.run_cycle(T0 + 600)
    row = ft.run_cycle(T0 + 600 + 40 * 60)
    assert row["status"] == outputs.STATE_MISSING_SENSORS and "inputs_held" not in row


def test_outdoor_away_uses_the_last_value_and_after_six_hours_only_with_a_room():
    ha, ft = _running(FakeHA(dict(BASE, **{"sensor.outdoor": -3.0})))
    del ha.values["sensor.outdoor"]
    row = ft.run_cycle(T0 + 600)
    assert row["status"] == outputs.STATE_OK
    assert row["outdoor_held"] == {"value": -3.0, "age_min": 10}
    row = ft.run_cycle(T0 + 7 * 3600)                  # 0.133.1: the room corrects it, so the control goes on
    assert row["status"] != outputs.STATE_MISSING_SENSORS and row["outdoor_held"] == {"value": -3.0, "age_min": 420}
    del ha.values["sensor.room"]                       # neither of the two: nothing left to control with
    row = ft.run_cycle(T0 + 7 * 3600 + 600)
    assert row["status"] == outputs.STATE_MISSING_SENSORS and "outdoor_held" not in row


def test_a_learned_maximum_of_zero_caps_the_demand(monkeypatch):
    ha = FakeHA(dict(BASE, **{"sensor.room": 21.0}))
    ft = cycle.FloorTwin(ha)
    seen = []
    real = ft._freqlimit

    def spy(*a, **k):
        seen.append(k.get("demand_kw"))
        return real(*a, **k)
    monkeypatch.setattr(ft, "_max_heat_now", lambda *a, **k: 0.0)
    monkeypatch.setattr(ft, "_freqlimit", spy)
    ft.run_cycle(T0)
    assert seen and seen[0] == 0.0


def test_why_names_the_outages():
    from floortwin.web import why
    ha, ft = _running()
    del ha.values["sensor.room"]
    ft.run_cycle(T0 + 600)
    row = ft.run_cycle(T0 + 600 + 40 * 60)
    items = {i["key"]: i["text"] for i in why.explain(row)}
    assert "40 min" in items["Raumfühler fehlt"]
    row = dict(row, outdoor_held={"value": -3.0, "age_min": 20})
    items = {i["key"]: i["text"] for i in why.explain(row)}
    assert "-3,0" in items["Außentemperatur fehlt"] or "−3,0" in items["Außentemperatur fehlt"]
