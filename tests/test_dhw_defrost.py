"""0.77.0: a defrost during a hot-water charge – electricity to hot water, heat from the floor."""

from datetime import datetime, timezone

import numpy as np
import pandas as pd

from floortwin import data as tdd
from floortwin import dhw, dhw_calib, stats
from floortwin import loadforecast as lf


def _charge(ta, cop, heat=4.0, **kw):
    return dict({"ta": ta, "heat_kwh": heat, "el_kwh": heat / cop, "hours": 1.0}, **kw)


def test_cop_line_makes_a_colder_hour_dearer():
    # the owner's pattern: around 0 °C a few charges with a high COP, so the ±4 K median of the
    # coldest hours came out above the one at 2 °C
    st = {"charges": [_charge(-5, 3.0), _charge(-5, 2.95), _charge(-4, 3.0), _charge(-2, 2.9), _charge(0, 2.9),
                      _charge(2, 2.9), _charge(2, 2.85), _charge(5, 3.4), _charge(8, 3.6)]}
    cops = [dhw.cop_at(st, t) for t in (-10, -5, -2, 0, 2, 5, 10)]
    assert all(b > a for a, b in zip(cops, cops[1:]))
    line = dhw.cop_line(st)
    assert line["from_data"] and dhw.COP_SLOPE_RANGE[0] <= line["b"] <= dhw.COP_SLOPE_RANGE[1]


def test_cop_line_keeps_a_minimum_slope_and_skips_short_charges():
    st = {"charges": [_charge(t, 3.0) for t in (-6, -3, 0, 3, 6)]
          + [_charge(0, -2.8, heat=-0.39), _charge(0, 3.9, heat=0.4)]}       # a few minutes, a defrost
    line = dhw.cop_line(st)
    assert line["n"] == 5 and abs(line["b"] - dhw.COP_SLOPE_RANGE[0]) < 1e-9
    assert dhw.cop_at(st, -5) < dhw.cop_at(st, 5)
    assert dhw.cop_line({"charges": []})["from_data"] is False


def test_integrate_splits_tank_and_floor_heat():
    pts = [(0.0, 6000.0), (1800.0, -3000.0), (2400.0, 6000.0)]               # 10 min of defrost
    assert abs(dhw.integrate(pts, 0.0, 3600.0, part="pos") - 5.0) < 1e-9
    assert abs(dhw.integrate(pts, 0.0, 3600.0, part="neg") + 0.5) < 1e-9
    assert abs(dhw.integrate(pts, 0.0, 3600.0) - 4.5) < 1e-9


def test_calibration_books_the_defrost_heat_as_floor_heat():
    t0 = 1_797_000_000.0
    ev = {"dhw": [(t0, 1.0), (t0 + 3600.0, 0.0)],
          "heat_w": [(t0, 6000.0), (t0 + 1800.0, -3000.0), (t0 + 2400.0, 6000.0)],
          "el_w": [(t0, 1500.0)], "outdoor": [(t0, -2.0)]}
    c = dhw_calib.evaluate(ev, t0 - 60.0, t0 + 7200.0)["charges"][0]
    assert c["heat_kwh"] == 5.0 and c["floor_kwh"] == -0.5 and c["el_kwh"] == 1.5


def test_floor_draw_and_its_cost_in_the_candidates():
    st = {"charges": [_charge(-2, 3.0, floor_kwh=-0.6), _charge(-1, 3.0, floor_kwh=0.0),
                      _charge(-3, 3.0, floor_kwh=-0.3), _charge(10, 3.5)]}
    assert abs(dhw.floor_draw_kw(st, -2.0) - 0.3) < 1e-9                      # mean, not median
    assert dhw.floor_draw_kw(st, 10.0) == 0.0                                 # not learned there
    cand = {"start_h": 0.0, "occ": [1.0, 0.0], "el_kwh": [1.0, 0.0], "floor_el_kwh": [0.1, 0.0]}
    assert abs(dhw.candidate_cost(cand, [0.30, 0.30], [0.0, 0.0], 0.08) - 0.33) < 1e-9
    assert abs(dhw.candidate_cost(dict(cand, floor_el_kwh=None), [0.30, 0.30], [0.0, 0.0], 0.08) - 0.30) < 1e-9


def test_minutes_of_a_defrost_during_hot_water_count_for_heating():
    idx = pd.date_range("2026-12-13 03:00", periods=60, freq="1min", tz="UTC")
    power = np.full(60, 6000.0)
    power[20:30] = -3000.0                                                    # defrost inside the charge
    df = pd.DataFrame({"power_w": power, "el_w": 1500.0, "outdoor": -2.0, "dhw": 1.0}, index=idx)
    rec = next(iter(stats.hour_records(df).values()))
    assert abs(rec["hw"] - 5.0) < 1e-3 and abs(rec["hh"] + 0.5) < 1e-3 and abs(rec["ew"] - 1.5) < 1e-3


def test_interval_energies_and_grid_keep_the_floor_heat_of_a_defrost():
    t0 = datetime(2026, 12, 13, 3, tzinfo=timezone.utc).timestamp()
    ev = {"power_w": [(t0, 6000.0), (t0 + 1200.0, -3000.0), (t0 + 1800.0, 6000.0)],
          "dhw": [(t0, 1.0)], "el_w": [(t0, 1500.0)]}
    e = lf.energies_from_events(ev, t0, t0 + 3600.0)
    assert abs(e["heat_kwh"] + 0.5) < 1e-6 and abs(e["heat_neg_kwh"] + 0.5) < 1e-6
    ts = lambda s: pd.Timestamp(t0 + s, unit="s", tz="UTC")                   # noqa: E731
    events = {"room": [(ts(0), 21.0)], "outdoor": [(ts(0), -2.0)], "outlet": [(ts(0), 50.0)],
              "inlet": [(ts(0), 40.0)], "power_w": [(ts(k - t0), v) for k, v in ev["power_w"]],
              "dhw": [(ts(0), 1.0)]}
    g = tdd.grid_from_events(events, ts(0), ts(3600))
    assert g["P"].min() < -1.0 and g["P"].max() <= 1e-9
