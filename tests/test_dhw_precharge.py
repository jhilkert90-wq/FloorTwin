"""0.130.0: controller C's raise before hot water, in its forecast and by the steady demand (``dhw_precharge_steady``)."""
import json
import time
from datetime import datetime, timezone

import numpy as np
import pytest

from floortwin import cforecast, config, development, dhw, storage
from floortwin import model as tn

from .test_dhw import _ft, _t
from .test_dhw_gm import _fake_plan

P = tn.TwoNodeParams(kv=0.0)


@pytest.fixture(autouse=True)
def _plan_on():
    config.set_option("dhw_plan_enabled", True)
    config.set_option("dhw_status_entity", "binary_sensor.dhw")
    config.set_option("dhw_load_temp_entity", "sensor.bt6")
    config.set_option("dhw_top_temp_entity", "sensor.bt7")
    development._CHARGES.clear()
    yield
    development._CHARGES.clear()


def _forecast(precharge, **kw):
    ss = tn.steady_state(P, 22.3, 4.0, 0.3)
    a = dict(room=22.3, screed=ss["slab"], target=22.3, ta=np.full(144, 4.0), known=0.3, true=0.3, running=True,
             delivered=ss["power_kw"], supply=ss["outlet"], setpoint=ss["outlet"], precharge=precharge,
             blocked=cforecast.charge_steps(precharge, 144))
    a.update(kw)
    return cforecast.run(P, **a)


def test_the_forecast_contains_the_raise_before_the_charge():
    charge = {"start_h": 2.0, "duration_h": 1.0, "last_kw": 3.0}
    without, with_ = _forecast(None, blocked=cforecast.charge_steps(charge, 144)), _forecast(charge)
    assert sum(with_["heat_kw"][:2]) > sum(without["heat_kw"][:2]) + 0.5
    assert with_["screed_end_of_hour"][1] > without["screed_end_of_hour"][1]
    assert with_["heat_kw"][2] == without["heat_kw"][2] == 0.0
    far = {"start_h": 8.0, "duration_h": 1.0, "last_kw": 3.0}                  # not yet: the lead time is 3 h
    assert _forecast(far)["heat_kw"][:4] == _forecast(None, blocked=cforecast.charge_steps(far, 144))["heat_kw"][:4]


def test_the_raise_in_the_forecast_follows_the_option():
    charge = {"start_h": 2.0, "duration_h": 1.0, "last_kw": 6.0}
    old = _forecast(charge)
    config.set_option("dhw_precharge_steady", True)
    assert sum(_forecast(charge)["heat_kw"][:2]) < sum(old["heat_kw"][:2]) - 0.5


def test_the_charge_blocks_at_its_own_time():
    s = cforecast.charge_steps({"start_h": 1.26, "duration_h": 0.93}, 24)
    assert np.flatnonzero(s).tolist() == list(range(8, 14))
    assert cforecast.charge_steps(None, 6).sum() == cforecast.charge_steps({"source": None}, 6).sum() == 0
    assert cforecast.charge_steps({"start_h": 0.9, "duration_h": 3.0}, 6).tolist() == [0, 0, 0, 0, 0, 1]


@pytest.mark.parametrize("mode", ["off", "shadow", "active"])
@pytest.mark.parametrize("on", [False, True])
def test_the_control_in_every_mode(monkeypatch, mode, on):
    config.set_option("storage_mode", mode)
    config.set_option("dhw_precharge_steady", on)
    monkeypatch.setattr(storage, "plan", lambda *a, **k: _fake_plan([2.0] * 24))
    t0 = _t(4)                                                                  # window from 06:00: start in 2 h
    ha, ft = _ft(t0)
    ft.ctrl["power_kw_last"] = 6.0                                              # catching up after a pause
    row = ft.run_cycle(t0)
    c = row["C"]
    if mode == "active":
        assert c["source"] == "storage" and "dhw_precharge_k" not in c and "dhw_precharge" not in c
        return
    both = c["dhw_precharge"]
    assert c["source"] == "C" and both["last_kw"] == 6.0 and 0 < both["steady_k"] < both["last_k"]
    assert c["dhw_precharge_k"] == both["steady_k" if on else "last_k"]
    start = ft.dhw_choice["start_h"]                                            # the forecast pauses for the charge, plan or not
    assert start > 0 and min(row["c_forecast"]["heat_kw"][int(start):int(start) + 2]) < max(row["c_forecast"]["heat_kw"][:int(start)])


def test_no_raise_while_hot_water_runs_or_is_called():
    config.set_option("storage_mode", "off")
    t0 = _t(4)
    ha, ft = _ft(t0, {"binary_sensor.dhw": "on"})
    row = ft.run_cycle(t0)
    assert "dhw_precharge" not in (row.get("C") or {}) and "dhw_precharge_k" not in (row.get("C") or {})


def test_mild_weather_needs_no_raise():
    config.set_option("dhw_precharge_steady", True)
    assert dhw.precharge_k(1.0, 1.0, dhw.precharge_kw(3.0, -0.4), 6.0) == 0.0


def test_the_card_compares_every_charge(tmp_path):
    assert development.precharge_results()["rows"] == []
    development._CHARGES.clear()
    now = time.time()

    def line(age_h, last_k):
        return json.dumps({"ts": datetime.fromtimestamp(now - age_h * 3600.0, timezone.utc).isoformat(),
                           "C": {"dhw_precharge": {"last_kw": 3.1, "steady_kw": 2.3, "last_k": last_k, "steady_k": 0.34}}})
    import os
    os.makedirs(str(config.DATA_DIR), exist_ok=True)
    with open(os.path.join(str(config.DATA_DIR), "floortwin_log.jsonl"), "w", encoding="utf-8") as fh:
        fh.write("\n".join([line(24 * 20, 0.9), line(26, 0.5), line(25.8, 0.47), line(2, 0.46), '{"C": {"dhw_precharge": null}}']) + "\n")
    r = development.precharge_results()
    assert len(r["rows"]) == 2 and r["rows"][0][1:] == ["0,46 K (3,1 kW)", "0,34 K (2,3 kW)"]      # newest first, one row a charge
    assert r["rows"][1][1].startswith("0,47")
