"""0.145.0: controller C heats again in time after fire and sun (``cascade_after_gains``)."""
import json
import time
from datetime import datetime, timezone

import numpy as np
import pytest

from floortwin import aftergains, cforecast, config, controller, cycle, development
from floortwin import model as tn

from .fake_ha import FakeHA, House

P = tn.TwoNodeParams(kv=0.0)
SUNNY = 2.0 * P.u * aftergains.SUN_K
SLAB = tn.steady_state(P, 22.3, 2.0, 0.2)["slab"]
T0 = datetime(2026, 12, 3, 10, 0, tzinfo=timezone.utc).timestamp()


def _hours(st, kw, hours, start=T0):
    """``hours`` of sun heat in steps of 10 min; returns the time after it and the last lift."""
    k = 0.0
    now = start
    for i in range(int(hours * 6)):
        now = start + 600.0 * i
        aftergains.remember(st, now, kw, False)
        k = float(aftergains.lift(P, st, now, [kw])[0])
    return now, k


def test_the_sun_counts_by_its_mean_and_for_twelve_hours_after_it():
    st = {}
    now, k = _hours(st, SUNNY, 2.0)
    assert k == 0.0 and aftergains.why(st, now) is None              # two hours of this sun are not yet enough
    now, k = _hours(st, SUNNY, 2.0, now + 600.0)
    assert k == aftergains.AIM_K and aftergains.why(st, now) == "sun"
    _, k = _hours(st, 0.0, 12.0, now + 600.0)
    assert k == aftergains.AIM_K
    end, k = _hours(st, 0.0, 9.0, now + 600.0 * 73)
    assert k == 0.0 and aftergains.why(st, end) is None
    assert len(st["sun"]) <= 6 * 6 + 4                               # no endless list in the state


def test_a_weak_sun_and_a_gap_do_not_count():
    st = {}
    assert _hours(st, 0.5 * P.u * aftergains.SUN_K, 10.0)[1] == 0.0
    st = {}
    aftergains.remember(st, T0, 50.0 * SUNNY, False)                  # one value holds half an hour, not for the whole gap
    assert aftergains._past(st, T0 + 5 * 3600.0, 36).sum() == pytest.approx(3 * 50.0 * SUNNY, rel=0.01)


def test_the_fire_counts_at_once_and_ends():
    st = {}
    aftergains.remember(st, T0, 0.0, True)
    assert aftergains.lift(P, st, T0)[0] == aftergains.AIM_K and aftergains.why(st, T0) == "fire"
    assert aftergains.lift(P, st, T0 + 11.9 * 3600.0)[0] == aftergains.AIM_K
    assert aftergains.lift(P, st, T0 + 12.5 * 3600.0)[0] == 0.0
    ahead = aftergains.lift(P, dict(st), T0, np.zeros(144), np.r_[np.ones(12), np.zeros(132)])
    assert np.count_nonzero(ahead) == 12 + 72 and ahead[0] and not ahead[-1]


def test_sun_ahead_is_seen():
    sun = np.r_[np.zeros(36), np.full(36, SUNNY), np.zeros(72)]
    k = aftergains.lift(P, {}, T0, sun)
    assert k[40] == 0.0 and k[71] == aftergains.AIM_K and len(k) == 144


def test_the_held_pause_ends_when_heat_is_needed():
    config.set_option("cascade_calm", True)
    for needed in (False, True):
        state, c = {"pause_since": T0 - 1800.0}, {"off": False, "power_kw": 1.9, "outlet_raw": 27.0}
        controller.calm_pause(P, c, state, T0, 22.5, 22.3, SLAB, needed=needed)
        assert c["off"] is not needed and bool(c.get("pause_cut")) is needed and (state["pause_since"] is None) is needed
    c = {"off": True, "power_kw": 0.0, "outlet_raw": 20.0}            # no demand now: the pause simply goes on
    assert controller.calm_pause(P, c, {"pause_since": T0}, T0 + 600.0, 22.5, 22.3, SLAB, needed=True)["off"] and "pause_cut" not in c
    assert aftergains.soon([1.0, 1.6, 2.0, 2.0, 0.0], 2.0) and not aftergains.soon([1.0, 1.0, 1.0, 1.0], 2.0) and not aftergains.soon(None, 2.0)


@pytest.mark.parametrize("hours", [0, 3])
def test_no_shortest_pause_with_zero(hours):
    config.set_option("cascade_calm", True)
    config.set_option("storage_min_pause_hours", hours)
    c = controller.calm_pause(P, {"off": False, "power_kw": 1.9, "outlet_raw": 27.0}, {"pause_since": T0}, T0 + 600.0, 22.5, 22.3, SLAB)
    assert c["off"] is (hours > 0)


def _forecast(**kw):
    gain = np.full(144, 0.2)
    gain[:30] += 2.5
    return cforecast.run(P, room=22.4, screed=SLAB, target=22.3, ta=np.full(144, 2.0), known=gain, true=gain, running=True, delivered=2.0,
                         supply=SLAB + 2.0, setpoint=SLAB + 2.0, est={"gm_now": -210.0, "gm_start": -200.0, "gm_stop": 0.0},
                         state={"i": 0.0, "ti": 12.0}, **kw)


def test_the_forecast_follows_and_keeps_the_target():
    config.set_option("cascade_calm", True)
    before = _forecast()
    assert _forecast(lift=np.zeros(144)) == before
    config.set_option("cascade_after_gains", True)
    after = _forecast(lift=np.full(144, aftergains.AIM_K))
    assert after["target"] == before["target"]
    assert min(after["room_end_of_hour"]) > min(before["room_end_of_hour"]) + 0.02


@pytest.mark.parametrize("mode", ["active", "shadow", "off"])
def test_every_mode_after_a_fire(caplog, mode):
    """Controller C in charge aims higher, the plan does not; the error stays against the target; off, all is as before."""
    rows = {}
    for on in (False, True):
        config.set_option("storage_mode", mode)
        config.set_option("cascade_after_gains", on)
        ha = FakeHA()
        house = House(ha, room=22.3, outdoor=2.0)
        ft = cycle.FloorTwin(ha)
        ft.observer.state.update(t=T0 - 600, x=[house.tr, house.ts, 0.0], P=[[4e-4, 0, 0], [0, 0.05, 0], [0, 0, 1e-4]])
        ha.values["binary_sensor.fire"] = "on"
        ft.run_cycle(T0)
        ha.values["binary_sensor.fire"] = "off"
        rows[on] = ft.run_cycle(T0 + 600.0)
        g = rows[on]["C"]["after_gains"]
        assert g == {"used": on, "why": "fire", "aim_k": aftergains.AIM_K if on and mode != "active" else 0.0}
    assert not [r for r in caplog.records if r.exc_info]
    a, b = rows[False]["C"], rows[True]["C"]
    assert a["error"] == b["error"] and rows[False]["target_eff"] == rows[True]["target_eff"]
    if mode == "active":
        assert a["outlet"] == b["outlet"] and a["source"] == b["source"] == "storage"
    else:
        assert b["power_kw"] > a["power_kw"] + 0.05 and b["source"] == "C"
        assert rows[True]["c_forecast"]["target"] == rows[False]["c_forecast"]["target"]


def test_the_card_counts_only_the_time_after_fire_and_sun(tmp_path):
    development._GAINS.clear()
    assert "beginnt" in development.after_gains_results()["text"]
    now = time.time()
    rows = [{"ts": datetime.fromtimestamp(now - 600 * (40 - k), tz=timezone.utc).isoformat(),
             "C": {"source": "storage" if k < 10 else "C", "error": 0.2 if k >= 34 else 0.0, **({"pause_cut": True} if k == 35 else {}),
                   "after_gains": {"used": k >= 20, "why": None if 24 <= k < 30 else "sun", "aim_k": 0.05}}} for k in range(40)]
    (tmp_path / "floortwin").mkdir(exist_ok=True)
    (tmp_path / "floortwin" / "floortwin_log.jsonl").write_text("\n".join(json.dumps(r) for r in rows) + "\n")
    development._GAINS.clear()
    card = development.after_gains_results()
    assert [r[:2] for r in card["rows"]] == [["Regler C", "aus"], ["Regler C", "an"], ["Speicherplan", "aus"]]
    assert card["rows"][1][3:] == ["1,0 h", "−0,20 K", "1"] and card["rows"][0][3] == "0,0 h"
    development._GAINS.clear()
