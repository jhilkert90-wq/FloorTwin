"""0.37.1: plan and drive bound by the compressor's learned maximum (no wind-up at the GM floor)."""

import numpy as np
import pytest

from floortwin import config, hpdrive, storage
from floortwin import loadforecast as lf
from floortwin import model as tn

P = tn.TwoNodeParams()
T0 = 1_700_000_000.0


def test_plan_never_exceeds_the_compressor_maximum_even_when_c_wants_more():
    H = 12
    n = H * 6
    ta, gain = np.full(n, 0.0), np.full(n, P.q0)
    room, screed = 21.9, 22.5                               # cold house: C asks for a lot
    base = lf.simulate_heat(P, room, screed, ta, gain, 22.3)
    assert storage.hourly_means(base, H)[0] > 4.0
    r = storage.plan(P, room=room, screed=screed, ta=ta, gain=gain, target=22.3, prices=[0.9] * H,
                     pv_surplus_kw=[0.0] * H, cop=[3.5] * H, baseline_heat=base,
                     heat_limits={"min_kw": [1.5] * H, "max_kw": [3.0] * H})
    assert r["status"] in ("ok", "band_violated")
    assert max(r["heat_kw"]) <= 3.0 + 1e-6 and max(r["max_heat_kw_h"]) == 3.0
    assert max(r["baseline_heat_kw"]) <= 3.0 + 1e-6 and r["baseline_capped_kwh"] > 0


def _est(gm):
    return {"status": "running", "gm_now": gm, "gm_start": -200.0, "supply": 30.0}


def test_drive_caps_the_demand_and_does_not_wind_up_at_the_gm_floor():
    st = {"t": T0}
    out, info = hpdrive.drive(35.0, 8.6, False, supply=30.0, est=_est(-349.0), delivered_kw=6.6, st=st,
                              now=T0 + 600, max_heat_kw=6.8)
    assert info["demand_kw"] == 6.8 and info["demand_capped_from_kw"] == 8.6
    assert info.get("at_gm_floor") and st["corr"] == 0.0
    st = {"t": T0}
    out, info = hpdrive.drive(35.0, 8.6, False, supply=30.0, est=_est(-250.0), delivered_kw=4.0, st=st,
                              now=T0 + 600, max_heat_kw=6.8)
    assert st["corr"] > 0 and not info.get("at_gm_floor")        # not at the floor: still corrects


def test_at_the_gm_floor_a_wound_up_correction_unwinds_to_just_above_the_supply():
    st = {"t": T0, "corr": 4.1}                     # wound up before 0.37.1
    out, info = hpdrive.drive(31.5, 6.5, False, supply=31.6, est=_est(-349.0), delivered_kw=6.8, st=st,
                              now=T0 + 300, max_heat_kw=6.8)
    assert out == pytest.approx(33.6) and info["at_gm_floor"]
    assert st["corr"] == pytest.approx(33.6 - 31.5 + 0.7 * 0.3, abs=0.01)      # the P part stays outside
    st = {"t": T0, "corr": 4.1}
    out, _ = hpdrive.drive(31.5, 6.5, False, supply=31.6, est=_est(-250.0), delivered_kw=6.8, st=st,
                           now=T0 + 300, max_heat_kw=6.8)
    assert out > 34.0                                # not at the floor: the correction acts as before


def test_defrost_balance_follows_a_lower_demand():
    st = {"last_demand_kw": 8.67}
    hpdrive.defrost_update(st, T0, True, None, 0.0, "d")
    st["last_demand_kw"] = 6.5
    info = hpdrive.defrost_update(st, T0 + 600, False, {"heat_pos_kwh": 1.1, "heat_neg_kwh": 0.0,
                                                        "heat_known_hours": 1 / 6}, 1 / 6, "d")
    assert info.get("closed") == "repaid"                # with 8.67 kW wanted it would stay open
