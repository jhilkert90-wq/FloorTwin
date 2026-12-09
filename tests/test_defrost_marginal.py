"""0.38.0: the top of the power range costs its defrosts in the plan (marginal cost from the profile)."""

import numpy as np
import pytest

from floortwin import config, dfprofile, hpprofile, storage
from floortwin import model as tn

P = tn.TwoNodeParams()

# owner's NIBE, wet weather around 0 °C (export 2026-12-04): steady heat and net factor per frequency
STEADY = {20: 2.26, 30: 2.97, 40: 4.03, 50: 4.68, 60: 5.42, 70: 6.32}
FACTOR = {20: 0.80, 30: 0.77, 40: 0.70, 50: 0.73, 60: 0.73, 70: 0.64}


def _interp(table, f):
    xs = sorted(table)
    return float(np.interp(f, xs, [table[x] for x in xs]))


@pytest.fixture
def profile(monkeypatch):
    monkeypatch.setattr(hpprofile, "heat_kw", lambda res, f, t: _interp(STEADY, f))
    monkeypatch.setattr(dfprofile, "net_factor", lambda f, t, rh=None, st=None, res=None: _interp(FACTOR, f))
    monkeypatch.setattr(dfprofile, "calibrated", lambda st=None: True)
    return {"calibrated": True}


def test_marginal_factors_are_convex_and_high_at_the_top(profile):
    m = dfprofile.marginal_factors(0.0, 97.0, 20.0, 70.0, st={}, res=profile)
    assert m[0] == [pytest.approx(2.26 * 0.80, abs=1e-3), 1.0]
    factors = [f for _, f in m]
    assert factors == sorted(factors)                       # convex: never cheaper further up
    assert m[-1][0] == pytest.approx(6.32 * 0.64, abs=1e-3)  # ends at the net maximum
    # 60 → 70 Hz: +0.13 kW net for +0.9 kW steady → several times the cost of the bottom
    assert m[-1][1] > 3.0
    # up to 60 Hz (≈ 3.96 kW net) the pieces stay cheap
    assert all(f < 1.3 for q, f in m if q <= 3.97)


def test_no_marginal_cost_above_frost_or_without_data(profile, monkeypatch):
    assert dfprofile.marginal_factors(9.0, 97.0, 20.0, 70.0, st={}, res=profile) is None
    monkeypatch.setattr(dfprofile, "calibrated", lambda st=None: False)
    assert dfprofile.marginal_factors(0.0, 97.0, 20.0, 70.0, st={}, res=profile) is None


def test_segments_carry_the_factor_and_stay_convex():
    marg = [[1.8, 1.0], [3.9, 1.2], [4.05, 4.0]]
    plain = storage._segments(2.0, 3.0, 0.5, 4.05, 0.02)
    seg = storage._segments(2.0, 3.0, 0.5, 4.05, 0.02, marg)
    assert sum(w for w, _ in seg) == pytest.approx(4.05)
    ms = [m for _, m in seg]
    assert ms == sorted(ms)
    assert storage._electricity(4.05, seg) > storage._electricity(4.05, plain)
    assert storage._electricity(1.8, seg) == pytest.approx(storage._electricity(1.8, plain))
    assert storage._segments(2.0, 3.0, 0.5, 4.05, 0.02, None) == plain


def _plan(marginal, prices):
    H = 12
    n = H * 6
    ta, gain = np.full(n, 0.0), np.full(n, P.q0)
    base = np.full(n, 2.5)
    lim = {"min_kw": [1.8] * H, "max_kw": [4.05] * H, "marginal": [marginal] * H}
    return storage.plan(P, room=22.3, screed=24.0, ta=ta, gain=gain, target=22.3, prices=prices,
                        pv_surplus_kw=[0.0] * H, cop=[3.0] * H, baseline_heat=base, heat_limits=lim,
                        running_now=True)


MARG = [[1.8, 1.0], [3.9, 1.1], [4.05, 4.0]]


def test_flat_prices_keep_the_plan_below_the_expensive_top():
    r = _plan(MARG, [0.30] * 12)
    assert r["defrost_marginal_source"] == "defrost_profile"
    assert max(r["heat_kw"]) <= 3.9 + 0.02
    assert r["defrost_marginal_max_h"][0] == 4.0


def test_a_large_price_spread_still_uses_the_top():
    config.set_option("storage_deviation_cost_eur_per_kwh", 0.0)   # the marginal cost alone (0.58.0 off)
    prices = [0.05] * 4 + [0.80] * 8
    r = _plan(MARG, prices)
    assert max(r["heat_kw"][:4]) > 3.95


def test_option_off_ignores_the_marginal_cost(monkeypatch):
    monkeypatch.setattr(config, "STORAGE_DEFROST_MARGINAL_COST", False)
    r = _plan(MARG, [0.30] * 12)
    assert r["defrost_marginal_source"] == "off"
    assert r["defrost_marginal_max_h"][0] is None
    monkeypatch.setattr(config, "STORAGE_DEFROST_MARGINAL_COST", True)
    on = _plan(None, [0.30] * 12)
    assert on["defrost_marginal_source"] == "none"
    assert on["plan_cost_eur"] == pytest.approx(r["plan_cost_eur"], abs=1e-6)


def test_net_maximum_can_lie_below_the_highest_frequency(profile, monkeypatch):
    # 10-Hz bins of the owner's NIBE at −1 °C, wet: 60–69 Hz factor 0.75, 70–79 Hz 0.60
    monkeypatch.setattr(dfprofile, "net_factor",
                        lambda f, t, rh=None, st=None, res=None: 0.75 if f < 70 else 0.60)
    monkeypatch.setattr(dfprofile, "load", lambda: {})
    monkeypatch.setattr(hpprofile, "fit", lambda st: profile)
    monkeypatch.setattr(hpprofile, "load", lambda: {})
    steady = lambda f: 1.77 + (f - 20) * 0.082                  # ≈ 5.8 kW at 69 Hz, 6.5 kW at 77 Hz
    monkeypatch.setattr(hpprofile, "heat_kw", lambda res, f, t: steady(f))
    gross = {"min_kw": [steady(24.0)], "max_kw": [steady(77.0)], "f_high_hz": 77.0, "f_min_hz": [24.0]}
    lim = dfprofile.net_limits([-1.2], [96.0], gross)
    assert lim["max_kw"][0] == pytest.approx(steady(69.0) * 0.75, abs=0.01)   # not 77 Hz × 0.60
    assert lim["max_kw"][0] > steady(77.0) * 0.60 + 0.4
    monkeypatch.setattr(config, "STORAGE_DEFROST_MARGINAL_COST", False)
    assert dfprofile.net_limits([-1.2], [96.0], gross)["max_kw"][0] == pytest.approx(steady(77.0) * 0.60, abs=0.01)
