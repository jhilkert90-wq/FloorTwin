"""0.133.2: a hot-water or defrost status that hangs on "on".  After some hours the control goes on without it."""
from datetime import datetime, timedelta, timezone

import pandas as pd
import pytest
from fastapi.testclient import TestClient

from floortwin import blocking, config, dhw_calib, loadforecast, outputs
from floortwin import data as tdd
from floortwin.web import live, server, setup, why

from .test_both_modes import MODES, PAGES
from .test_review_cycle import Run

DHW, DEFROST = "binary_sensor.dhw", "binary_sensor.defrost"


def _step(r, n=1, **status):
    return r.step(n, **{f"binary_sensor__{k}": v for k, v in status.items()})


def _on_for(r, entity, hours):
    """As if the status had been on for so long at the last cycle."""
    seen = r.now - 600.0
    r.ft.state["status_on"][entity] = [seen - hours * 3600.0, seen]


def _hung(mode, entity=DHW, **options):
    """A run in which the status has just been given up."""
    r = Run(mode, **options)
    r.step()
    _step(r, **{entity.split(".")[1]: "on"})
    _on_for(r, entity, blocking.max_on_h(entity))
    r.step()
    assert list(r.rows[-1]["status_hangs"]) == [entity]
    return r


# ---------------------------------------------------------------- the control
@pytest.mark.parametrize("mode,entity", [(m, DEFROST) for m in MODES] + [("off", DHW)])
def test_the_control_comes_back(mode, entity, caplog):
    r = Run(mode)
    r.step(2)
    hours = blocking.max_on_h(entity)
    r.step(int(6 * hours), **{entity.replace(".", "__"): "on"})
    assert all(x["status"] == outputs.STATE_BLOCKING and x["blocking"] == [entity] and "status_hangs" not in x for x in r.rows[2:])
    r.step(4)
    for k, row in enumerate(r.rows[-4:]):
        assert row["status_hangs"] == {entity: pytest.approx(hours + k / 6.0, abs=0.06)}
        assert row["blocking"] is None and row["status"] in (outputs.STATE_OK, outputs.STATE_GRACE)
        assert row["C"]["source"] == ("storage" if mode == "active" else "C")
    assert float(r.ha.written["sensor.ml_vorlauftemperatur"][0]) == r.rows[-1]["C"]["outlet"]
    assert sum("longer than any charge or defrost" in m for m in caplog.messages) == 1


@pytest.mark.parametrize("mode", MODES)
@pytest.mark.parametrize("entity", [DHW, DEFROST])
def test_until_then_it_counts_and_after_a_real_off_again(mode, entity):
    r, name = Run(mode), entity.split(".")[1]
    r.step()
    _step(r, **{name: "on"})
    _on_for(r, entity, blocking.max_on_h(entity) - 0.25)
    r.step()                                                                 # five minutes to go
    assert r.rows[-1]["blocking"] == [entity] and "status_hangs" not in r.rows[-1]
    r.step()
    assert r.rows[-1]["blocking"] is None and list(r.rows[-1]["status_hangs"]) == [entity]
    _step(r, **{name: "unavailable"})                                        # still the same hanging status
    assert r.rows[-1]["blocking"] is None and list(r.rows[-1]["status_hangs"]) == [entity]
    _step(r, **{name: "off"})
    assert "status_hangs" not in r.rows[-1] and r.ft.state["status_hangs"] == []
    _step(r, **{name: "on"})
    assert r.rows[-1]["blocking"] == [entity] and r.rows[-1]["status"] == outputs.STATE_BLOCKING


@pytest.mark.parametrize("mode", MODES)
def test_no_cycle_after_the_other_while_it_hangs(mode):
    """The poll every 15 seconds asks whether hot water started or ended; the hanging status must not answer yes for good."""
    r = _hung(mode)
    assert r.ft.blocking_changed() is False
    r.ha.values[DHW] = "off"
    assert r.ft.blocking_changed() is True                                   # it works again: at once, not in ten minutes
    r.step()
    assert r.ft.blocking_changed() is False
    r.ha.values[DHW] = "on"
    assert r.ft.blocking_changed() is True


@pytest.mark.parametrize("mode", MODES)
def test_the_heat_counts_for_the_floor_and_the_charge_is_not_learned(mode):
    r = Run(mode)
    r.step(2)
    charges = len(r.ft.state["dhw"].get("charges") or [])
    _step(r, 2, dhw="on")                                                    # the observer works with the values of the cycle before
    assert r.rows[-1]["meas"]["dhw"] and r.rows[-1]["observer"]["power_kw"] == 0.0 and r.ft.state["dhw"]["run"]
    _on_for(r, DHW, 6.0)
    r.house.power = 3.0
    r.house._write()
    r.step(2)
    assert not r.rows[-1]["meas"]["dhw"] and r.rows[-1]["observer"]["power_kw"] == pytest.approx(3.0, abs=0.01)
    assert not r.ft.state["dhw"]["run"] and len(r.ft.state["dhw"].get("charges") or []) == charges


@pytest.mark.parametrize("mode", MODES)
def test_a_message_says_so_and_another_when_it_works_again(mode):
    r = _hung(mode, notify_service="notify.phone")

    def texts():
        return [text for _, text in r.pushed if DHW in text]
    r.step(3)
    assert len(texts()) == 1 and "Hängt seit Stunden auf „an“" in texts()[0]
    _step(r, 2, dhw="off")
    assert len(texts()) == 2 and "Wieder da" in texts()[1]


# ---------------------------------------------------------------- the hours
def _count(state, now, on=True, entity=DHW):
    return blocking.hanging(state, now, {entity: on})


def test_the_hours_are_counted_from_the_first_on():
    state = {}
    assert not any(_count(state, 600.0 * k) for k in range(36))
    assert _count(state, 600.0 * 36) == {DHW: 6.0}
    assert _count(dict(state), 600.0 * 37)                                   # a restart of the add-on keeps the count
    assert _count(state, 600.0 * 38, on=None) == {} == _count(state, 600.0 * 39)     # away and back: from the beginning


@pytest.mark.parametrize("last,now", [(6 * 3600, 6 * 3600 + 5500), (30 * 86400, 6 * 3600), (6 * 3600, 9 * 86400)])
def test_after_a_gap_or_a_jump_of_the_clock_from_the_beginning(last, now):
    assert _count({"status_on": {DHW: [0.0, last]}}, now) == {}


@pytest.mark.parametrize("value", [None, 5, "x", [], [1], ["a", "b"], [1, 2, 3], {}, [None, None], [9e9, 0]])
def test_a_damaged_count(value):
    for before in ({DHW: value}, value):
        state = {"status_on": before}
        assert _count(state, 1000.0) == {} and state["status_on"] == {DHW: [1000.0, 1000.0]}


def test_one_entity_for_hot_water_and_defrost_may_be_on_for_as_long_as_a_charge():
    assert (blocking.max_on_h(DHW), blocking.max_on_h(DEFROST)) == (6.0, 2.0)
    config.set_option("defrost_status_entity", DHW)
    assert blocking.max_on_h(DHW) == 6.0


@pytest.mark.parametrize("value", [None, 5, "binary_sensor.dhw", {"a": 1}, [None]])
def test_a_damaged_list_does_not_stop_the_control(value):
    r = Run("off")
    r.step()
    r.ft.state["status_hangs"] = value
    assert r.ft.blocking_changed() is False
    r.step()
    assert r.rows[-1]["status"] == outputs.STATE_OK and r.ft.state["status_hangs"] == []


# ---------------------------------------------------------------- learning
T = datetime(2026, 12, 1, tzinfo=timezone.utc)


def _history(entity, *rows):
    return [{"entity_id": entity, "state": str(v), "last_changed": (T + timedelta(minutes=m)).isoformat()} for m, v in rows]


def test_energies_without_the_hanging_status():
    class HA:
        def get_history_bulk(self, ids, start, end=None, timeout=0):
            return [h for h in (_history("sensor.pth", (0, 3000)), _history(DHW, (0, "on"))) if h[0]["entity_id"] in ids]
    a, b = T.timestamp(), T.timestamp() + 600.0
    assert loadforecast.interval_energies(HA(), a, b)["heat_mean_kw"] == 0.0
    assert loadforecast.interval_energies(HA(), a, b, no_dhw=True)["heat_mean_kw"] == pytest.approx(3.0)


@pytest.mark.parametrize("hours,known", [(5, True), (7, False)])
def test_the_nightly_fit_leaves_the_hours_out(hours, known):
    t, h = pd.Timestamp(T), pd.Timedelta(hours=1)
    ev = {"room": [(t, 22.0)], "outdoor": [(t, 3.0)], "outlet": [(t, 30.0)], "inlet": [(t, 26.0)], "power_w": [(t, 3000.0)],
          "pv_w": [(t, 0.0)], "dhw": [(t, 0.0), (t + 8 * h, 1.0), (t + (8 + hours) * h, 0.0)]}
    g = tdd.grid_from_events(ev, t, t + 24 * h)
    on = (g.index > t + 8 * h) & (g.index <= t + (8 + hours) * h)
    assert (g.P[~on] == 3.0).all() and g.ok[~on].all()
    assert (g.P[on] == 0.0).all() and g.ok[on].all() if known else g.P[on].isna().all() and not g.ok[on].any()


@pytest.mark.parametrize("hours,charges", [(5, 1), (7, 0)])
def test_the_hot_water_calibration_takes_it_for_no_charge(hours, charges):
    t = T.timestamp()
    ev = {"dhw": [(t, 0.0), (t + 3600.0, 1.0), (t + 3600.0 * (1 + hours), 0.0)], "heat_w": [(t, 4000.0)], "outdoor": [(t, 2.0)]}
    assert len(dhw_calib.evaluate(ev, t, t + 86400.0)["charges"]) == charges


# ---------------------------------------------------------------- the pages
@pytest.mark.parametrize("mode", MODES)
@pytest.mark.parametrize("entity", [DHW, DEFROST])
def test_the_pages_say_so(mode, entity, monkeypatch):
    r = _hung(mode, entity)
    r.step()
    text = {i["key"]: i["text"] for i in why.explain(r.rows[-1])}["Status hängt"]
    assert entity in text and ("seit 6 h" if entity == DHW else "seit 2 h") in text
    monkeypatch.setattr(setup, "live_states", lambda now=None: r.ha.get_all_states())
    row = live.row()
    assert row["blocking"] is None and not row["meas"]["dhw"]
    client = TestClient(server.create_app(), raise_server_exceptions=False)
    assert [p for p in PAGES if client.get(f"/api/{p}").status_code != 200] == []
    assert client.get("/api/now").json()["hp_state"] not in ("dhw", "defrost")
    sensors = {x["entity"]: x for x in client.get("/api/sensors").json()["rows"]}
    assert sensors[entity]["failed_since"] or sensors[entity]["pending_since"]
