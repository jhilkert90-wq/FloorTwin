"""Storage phase 6: COP vs supply temperature (0.22.0)."""

from datetime import datetime, timedelta, timezone

import numpy as np
import pytest

from floortwin import config, loadforecast as lf, model as tn, storage

NOW = datetime(2026, 12, 2, 12, 0, tzinfo=timezone.utc)


def _true_cop(t, s):
    return 6.5 + 0.12 * t - 0.15 * s                     # −0.15 COP per K of supply


def _fill(state, supplies, outdoors=(-4.0, 0.0, 4.0, 8.0)):
    for t in outdoors:
        for s in supplies:
            for k in range(18):                          # 3 h per bin
                el = 0.5
                lf.add_cop_map_observation(state, outdoor_c=t + 0.5, supply_c=s + 0.5,
                                           heat_kwh=el * _true_cop(t + 0.5, s + 0.5), electric_kwh=el,
                                           elapsed_hours=1 / 6, timestamp=NOW - timedelta(minutes=10 * k))


def test_fit_recovers_the_supply_slope():
    st = {}
    _fill(st, supplies=(25.0, 27.0, 29.0, 31.0))
    fit = lf.cop_supply_fit(st, NOW)
    assert fit["calibrated"] and fit["slope_supply"] == pytest.approx(-0.15, abs=0.01)
    assert fit["slope_outdoor"] == pytest.approx(0.12, abs=0.01)
    cop = _true_cop(2.0, 28.0)
    assert lf.supply_loss_per_k(fit, cop) == pytest.approx(0.15 / cop, rel=0.05)


def test_narrow_supply_range_is_not_calibrated():
    st = {}
    _fill(st, supplies=(27.0, 28.0))                     # 1 K apart only
    fit = lf.cop_supply_fit(st, NOW)
    assert not fit["calibrated"] and lf.supply_loss_per_k(fit, 4.5) is None


def test_learn_books_running_intervals_with_the_supply():
    st = {}
    energies = {"heat_kwh": 0.5, "el_heat_kwh": 0.11, "el_dhw_kwh": 0.0, "el_idle_kwh": 0.0, "el_kwh": 0.11,
                "heat_hours": 1 / 6, "hours": 1 / 6, "el_known_hours": 1 / 6}
    t0 = NOW.timestamp()
    lf.learn(st, t0 - 600, t0, energies, 2.0, "heating", supply_c=27.3)
    assert list(st["cop_map"]) == ["1|27"]
    lf.learn(st, t0, t0 + 600, dict(energies, heat_hours=0.0), 2.0, "heating", supply_c=27.3)
    assert st["cop_map"]["1|27"]["hours"] == pytest.approx(1 / 6)          # not running: not booked


def test_planner_uses_the_learned_loss():
    for k, v in (("price_cheap_offset_k", 0.1), ("price_expensive_offset_k", 0.1), ("pv_offset_k", 0.5)):
        config.set_option(k, v)
    P, H = tn.TwoNodeParams(), 24
    n = H * 6
    ss = tn.steady_state(P, 22.3, 0.0, P.q0)
    base = lf.simulate_heat(P, 22.3, ss["slab"], np.zeros(n), np.full(n, P.q0), 22.3)
    kw = dict(room=22.3, screed=ss["slab"], ta=np.zeros(n), gain=np.full(n, P.q0), target=22.3,
              prices=[0.30] * 6 + [0.50] * 6 + [0.40] * 12, pv_surplus_kw=[0.0] * H, cop=[4.6] * H,
              baseline_heat=base, band={"start_cost": 0.0, "min_run_hours": 0})
    cheap = storage.plan(P, cop_per_k=[0.005] * H, **kw)
    dear = storage.plan(P, cop_per_k=[0.08] * H, **kw)
    assert cheap["cop_loss_source"] == "learned" and cheap["cop_loss_per_k"][0] == pytest.approx(0.005)
    assert max(dear["screed_end_of_hour"]) <= max(cheap["screed_end_of_hour"]) + 1e-6   # charges less
    assert dear["savings_eur"] <= cheap["savings_eur"] + 1e-6
    fixed = storage.plan(P, **kw)
    assert fixed["cop_loss_source"] == "option" and fixed["cop_loss_per_k"][0] == pytest.approx(config.STORAGE_COP_PER_K)


def test_load_forecast_takes_the_plan_electricity():
    P = tn.TwoNodeParams()
    ss = tn.steady_state(P, 22.3, 0.0, P.q0)
    common = dict(p=P, room=22.3, screed=ss["slab"], ta=np.zeros(288), gain=np.full(288, P.q0), target=22.3,
                  integral_kh=0.0, climate_mode="heating", outdoor_hourly=[0.0] * 48)
    now = datetime(2026, 12, 2, 12, 0, tzinfo=timezone.utc)
    _, a = lf.build({}, now, heat_plan_kw=[4.0, 4.0, 0.0], el_plan_kwh=[1.2, 1.3, 0.0], **common)
    assert a["electricity_source"] == "storage_plan"
    assert a["forecast_heat_el_kwh"][:3] == pytest.approx([1.2, 1.3, 0.0], abs=1e-3)
    _, b = lf.build({}, now, heat_plan_kw=[4.0, 4.0, 0.0], **common)
    assert b["electricity_source"] == "cop_line" and b["forecast_heat_el_kwh"][0] != pytest.approx(1.2, abs=1e-3)
