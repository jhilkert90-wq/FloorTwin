"""Isolated FloorTwin configuration for every test."""

import pytest

from floortwin import config, forecast, price


@pytest.fixture(autouse=True)
def floortwin_config(tmp_path, monkeypatch):
    opts = {
        "data_dir": str(tmp_path / "floortwin"),
        "mode": "active",
        "two_node_fit_enabled": False,
        "heating_control_entity": "climate.hp",
        "target_indoor_temp_entity": "input_number.target",
        "indoor_temp_entity": "sensor.room",
        "outdoor_temp_entity": "sensor.outdoor",
        "outlet_temp_entity": "sensor.supply",
        "inlet_temp_entity": "sensor.return",
        "thermal_power_entity": "sensor.pth",
        "dhw_status_entity": "binary_sensor.dhw",
        "defrost_status_entity": "binary_sensor.defrost",
        "fireplace_status_entity": "binary_sensor.fire",
        "pv_power_entity": "sensor.pv",
        "target_outlet_temp_entity": "sensor.ml_vorlauftemperatur",
        "openweathermap_temp_entity": "",
    }
    config.apply(opts)
    from floortwin import i18n                     # 0.78.0: the existing tests read German texts
    i18n.reset()
    i18n.set_system_language("de")
    forecast._WEATHER_CACHE.update(t=0.0, values=[], points=[], humidity=[])
    forecast._BIAS.clear()
    forecast.FIRE_STATE.clear()
    from floortwin.web import storage as web_storage      # no page of the test before (kept for some seconds)
    web_storage.clear_cache()
    price._optimizer = None
    price._hp_tracker = None
    from floortwin import mqtt                     # 0.88.0: no broker unless a test sets one
    monkeypatch.delenv("SUPERVISOR_TOKEN", raising=False)
    monkeypatch.setenv("FLOORTWIN_BACKUP_DIR", str(tmp_path / "share" / "floortwin"))      # never the real /share
    mqtt.reset()
    mqtt.CLIENT_FACTORY = None
    yield opts
    mqtt.reset()
    config.apply({})
