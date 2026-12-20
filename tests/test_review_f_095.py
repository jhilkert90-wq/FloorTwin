"""0.95.1 (review package F): edge cases found in the module review – non-finite sensor states, a
defrost cycle without outdoor temperature, the hot-water window on a daylight-saving day, a charge
that ends during a gap, PV during the compressor preheat, import times without a zone."""

import time
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

import pandas as pd
import pytest

from floortwin import config, dfprofile as dp, dhw, influx_import, location
from floortwin.ha import HAClient

from .test_dfprofile import T0, defrost_events

UTC = timezone.utc
BERLIN = ZoneInfo("Europe/Berlin")


@pytest.fixture
def berlin(monkeypatch):
    """Process and Home Assistant time zone Europe/Berlin for one test."""
    monkeypatch.setenv("TZ", "Europe/Berlin")
    time.tzset()
    monkeypatch.setattr(location, "tz", lambda: BERLIN)
    yield
    monkeypatch.undo()
    time.tzset()


def test_non_finite_state_is_no_value():
    for raw in ("nan", "NaN", "inf", "-inf"):
        assert HAClient.get_state("sensor.room", {"sensor.room": {"state": raw}}) is None
    assert HAClient.get_state("sensor.room", {"sensor.room": {"state": "21.5"}}) == 21.5


def test_defrost_cycle_without_outdoor_is_skipped():
    """The outdoor sensor is away for a whole cycle: the other cycles are still learned (before,
    math.floor(nan) stopped the update and the same chunk failed again on every retry)."""
    ev, end = defrost_events([(50.0, -2.0, 40, 4)])
    lo, hi = T0 + pd.Timedelta(minutes=52), T0 + pd.Timedelta(minutes=104)     # the second cycle (52 min each)
    ev["outdoor"] = [(t, None if lo <= t < hi else v) for t, v in ev["outdoor"]]
    res = dp.cycles(dp.minute_frame(ev, T0, end), T0, end)
    assert any(c["at"] != c["at"] for c in res["cycles"])                      # a cycle without outdoor
    st = dp.empty()
    n = dp.add_cycles(st, res["cycles"])
    assert n == len(res["cycles"]) - 1 and n >= 1
    assert all("nan" not in k for k in st["bins"])


def test_hot_water_window_keeps_its_clock_time_on_the_change_day(berlin):
    config.set_option("dhw_window_start", "06:00")
    config.set_option("dhw_window_end", "18:00")
    evening = datetime(2026, 3, 28, 22, 30, tzinfo=BERLIN).timestamp()      # CET, the change is tonight
    d = dhw.demand({}, evening, 40.0, 45.0)
    assert d["day"] == "2026-03-29"
    assert d["window_start"].astimezone(BERLIN).hour == 6                     # 06:00 CEST, not 05:00
    assert d["window_start"].astimezone(UTC).hour == 4
    assert d["window_end"].astimezone(BERLIN).hour == 18


def test_charge_ending_during_a_gap_is_counted_not_learned():
    st = {}
    t0 = datetime(2026, 12, 3, 9, 0, tzinfo=UTC).timestamp()
    dhw.learn_drop(st, t0 - 600, 40.0, 48.0, False)
    assert dhw.track(st, t0, True, 40.0, 0.0) == "start"
    dhw.learn_drop(st, t0, 40.0, 48.0, True)
    assert dhw.track(st, t0 + 3 * 3600, False, 50.0, 0.0) == "end"           # FloorTwin was away 3 h
    assert not st.get("charges")
    assert st["days"]["2026-12-03"]["mandatory_done"] and st["days"]["2026-12-03"]["charges"] == 1
    t1 = t0 + 86400
    assert dhw.track(st, t1, True, 40.0, 0.0) == "start"
    dhw.learn_drop(st, t1 + 1800, 45.0, 48.0, True)
    assert dhw.track(st, t1 + 3600, False, 50.0, 0.0) == "end"                # cycles ran: learned
    assert len(st["charges"]) == 1


def test_pv_counts_only_while_the_tank_charges():
    """0.4 h compressor preheat, then 0.6 h charging at 2 kWh/h electricity, 1 kW PV surplus."""
    cand = {"start_h": 0.0, "preheat_h": 0.4, "charge_h": 0.6, "occ": [1.0], "heat_occ": [0.6],
            "el_kwh": [1.2]}
    by_quarter = dhw.candidate_cost(cand, [0.4], [1.0], 0.0, prices_q=[0.4] * 4)
    hourly = dhw.candidate_cost(cand, [0.4], [1.0], 0.0)
    assert by_quarter == pytest.approx(0.4 * (1.2 - 0.6))     # 0.6 kWh PV in the 0.6 h of charging
    assert hourly == pytest.approx(by_quarter)


def test_import_times_without_a_zone_are_local(monkeypatch):
    monkeypatch.setattr(location, "tz", lambda: BERLIN)
    winter = influx_import._to_epoch(["2026-12-01 10:00:00", "01.12.2026 11:00"])
    assert winter[0] == datetime(2026, 12, 1, 9, tzinfo=UTC).timestamp()
    summer = influx_import._to_epoch(["2026-07-01 10:00:00"])
    assert summer[0] == datetime(2026, 7, 1, 8, tzinfo=UTC).timestamp()
    assert influx_import._to_epoch(["2026-07-01T10:00:00Z"])[0] == datetime(2026, 7, 1, 10, tzinfo=UTC).timestamp()
    assert influx_import._to_epoch(["2026-07-01T10:00:00+02:00"])[0] == datetime(2026, 7, 1, 8, tzinfo=UTC).timestamp()
    autumn = influx_import._to_epoch(["2026-10-25 02:30:00", "2026-10-25 03:30:00"])
    assert autumn[0] != autumn[0] and autumn[1] == datetime(2026, 10, 25, 2, 30, tzinfo=UTC).timestamp()


def test_valve_course_follows_daylight_saving(monkeypatch):
    """Like the sun protection (0.95.0): the learned open share of 12:00 stays at 12:00 local time
    across the spring change."""
    from floortwin import model as tn
    from floortwin import valves
    monkeypatch.setattr(location, "tz", lambda: BERLIN)
    config.set_option("return_valve_entities", "binary_sensor.keller_ug_hkv")
    share = [0.0] * 24
    share[12] = 1.0
    monkeypatch.setattr(valves, "load_profile", lambda: {"hourly_share": share})
    now = datetime(2026, 3, 28, 20, 0, tzinfo=UTC)
    steps = valves.expected_steps(int(24 / tn.STEP_H), tn.STEP_H, 0.0, now)
    opened = [now.timestamp() + (k + 0.5) * tn.STEP_H * 3600 for k, v in enumerate(steps) if v == 1.0]
    config.set_option("return_valve_entities", "")
    assert opened and all(datetime.fromtimestamp(t, BERLIN).hour == 12 for t in opened)


def test_nan_state_counts_as_an_outage():
    from floortwin import health
    bad = health.failed_now({"sensor.room": {"state": "nan"}, "sensor.outdoor": {"state": "3.5"}},
                            [("sensor.room", "room"), ("sensor.outdoor", "outdoor")])
    assert bad == {"sensor.room": "nan"}
