"""0.55.0: the storage plan prices frost heat with the measured net COP per frequency."""

import numpy as np
import pytest

from floortwin import config, dfprofile, hpprofile, storage
from floortwin import model as tn

P = tn.TwoNodeParams()

# owner's NIBE at −1 °C (export 2026-12-09): net heat and net COP per frequency
NET = {25: 1.73, 40: 2.52, 55: 3.41, 60: 3.32, 70: 3.87, 80: 4.53}
COP = {25: 3.24, 40: 3.14, 55: 3.07, 60: 2.52, 70: 2.60, 80: 2.56}


def _interp(table, f):
    xs = sorted(table)
    return float(np.interp(f, xs, [table[x] for x in xs]))


@pytest.fixture
def profile(monkeypatch):
    monkeypatch.setattr(hpprofile, "heat_kw", lambda res, f, t: _interp(NET, f))
    monkeypatch.setattr(dfprofile, "net_factor", lambda f, t, rh=None, st=None, res=None: 1.0)
    monkeypatch.setattr(dfprofile, "net_cop", lambda f, t, rh=None, st=None: _interp(COP, f))
    monkeypatch.setattr(dfprofile, "calibrated", lambda st=None: True)
    return {"calibrated": True}


def test_el_curve_is_convex_cheap_below_and_expensive_at_the_top(profile):
    c = dfprofile.el_curve(-1.0, 96.0, 25.0, 80.0, st={}, res=profile)
    slopes = [m for _, m in c]
    assert slopes == sorted(slopes)
    assert c[0] == [pytest.approx(1.73, abs=1e-3), pytest.approx(1 / 3.24, abs=1e-3)]
    assert c[-1][0] == pytest.approx(4.53, abs=1e-3)
    assert slopes[-1] > 1 / 2.0                           # the top: marginal COP below 2
    assert dfprofile.el_of(3.41, c) / 3.41 < 1 / 2.9      # up to ~3.4 kW about COP 3
    assert dfprofile.el_of(5.0, c) > dfprofile.el_of(4.53, c)


def test_no_curve_above_frost_or_without_data(profile, monkeypatch):
    assert dfprofile.el_curve(9.0, 96.0, 25.0, 80.0, st={}, res=profile) is None
    monkeypatch.setattr(dfprofile, "calibrated", lambda st=None: False)
    assert dfprofile.el_curve(-1.0, 96.0, 25.0, 80.0, st={}, res=profile) is None


def _plan(curve, prices, cop=4.2):
    H = 12
    n = H * 6
    ta, gain = np.full(n, -1.0), np.full(n, P.q0)
    lim = {"min_kw": [1.7] * H, "max_kw": [4.5] * H, "el_curve": [curve] * H}
    return storage.plan(P, room=22.3, screed=24.0, ta=ta, gain=gain, target=22.3, prices=prices,
                        pv_surplus_kw=[0.0] * H, cop=[cop] * H, baseline_heat=np.full(n, 2.5),
                        heat_limits=lim, running_now=True)


CURVE = [[1.73, 0.309], [3.41, 0.33], [4.53, 0.59]]
PRICES = [0.31] * 4 + [0.43] * 8


def test_plan_uses_the_curve_costs_more_and_peaks_lower():
    config.set_option("storage_deviation_cost_eur_per_kwh", 0.0)   # the curve alone (0.58.0 damps both)
    with_curve = _plan(CURVE, PRICES)
    line = _plan(None, PRICES)
    assert with_curve["cop_source"] == "defrost_profile" and with_curve["el_curve_hours"] == 12
    assert line["cop_source"] == "cop_line"
    assert with_curve["plan_cost_eur"] > 1.2 * line["plan_cost_eur"]       # COP ≈ 3 instead of 4.2
    assert max(with_curve["heat_kw"]) <= max(line["heat_kw"]) + 1e-6
    assert with_curve["cop"][0] == pytest.approx(2.5 / dfprofile.el_of(2.5, CURVE), abs=0.01)


def test_option_off_gives_the_cop_line(monkeypatch):
    monkeypatch.setattr(config, "STORAGE_COP_FROM_DEFROST_PROFILE", False)
    off = _plan(CURVE, PRICES)
    monkeypatch.setattr(config, "STORAGE_COP_FROM_DEFROST_PROFILE", True)
    assert off["cop_source"] == "cop_line"
    assert off["plan_cost_eur"] == pytest.approx(_plan(None, PRICES)["plan_cost_eur"], abs=1e-6)


def test_storage_page_allows_the_calm_defaults():
    from floortwin import storage_texts
    lim = storage_texts.BAND_LIMITS                  # 0.82.0: the form's knobs hold their defaults
    assert lim["tolerance_pct"][1] >= config.DEFAULTS["storage_cost_tolerance_pct"]
    assert lim["ramp_kw"][1] >= config.DEFAULTS["storage_ramp_kw_per_h"]


def test_curve_fades_into_the_cop_line_below_the_frost_limit():
    """0.62.0: over the last FROST_BLEND_K below FROST_MAX_C the profile COP blends into the line."""
    H, n = 12, 72
    lim = {"min_kw": [1.7] * H, "max_kw": [4.5] * H, "el_curve": [CURVE] * H}
    prof = 2.5 / dfprofile.el_of(2.5, CURVE)
    out = {}
    for t in (dfprofile.FROST_MAX_C - 2.0, dfprofile.FROST_MAX_C - 0.5, dfprofile.FROST_MAX_C):
        r = storage.plan(P, room=22.3, screed=24.0, ta=np.full(n, t), gain=np.full(n, P.q0), target=22.3,
                         prices=PRICES, pv_surplus_kw=[0.0] * H, cop=[5.5] * H, baseline_heat=np.full(n, 2.5),
                         heat_limits=lim, running_now=True)
        out[t] = r["cop"][0]
    lo, mid, hi = out.values()
    assert lo == pytest.approx(prof, abs=0.02)
    assert mid == pytest.approx((prof + 5.5) / 2, abs=0.05)
    assert hi == pytest.approx(5.5, abs=0.02)
