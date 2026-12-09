"""0.43.2: kv at its bound no longer blocks the fit, plan text/chart net vs gross, longer histories."""

from dataclasses import replace

import numpy as np
import pytest

from floortwin import config, dhw, fireplace, fit, report
from floortwin import data as tdd
from floortwin import model as tn

from .test_fit import END, TRUE, synthetic_grid


def test_valve_open_most_of_the_time_fixes_kv():
    g = synthetic_grid(TRUE, days=6.0).assign(valve=1.0)
    w = tdd.Windows(g, tdd.window_starts(g, g.index.min(), g.index.max(), every=3))
    fixed, info = fit.fixed_params(g, w, False)
    assert "kv" in fixed and info["valve_share"] == 1.0 and info["valve_hours"] > 20


def test_kv_at_zero_is_no_bound_hit_kv_at_the_top_is():
    g = synthetic_grid(TRUE, days=4.0)
    w = tdd.Windows(g, tdd.window_starts(g, g.index.min(), g.index.max(), with_fireplace=True))
    names = [n for n in tdd.FIT_NAMES]
    assert "kv" not in fit.bound_hits(replace(TRUE, kv=0.0), names, w, set())
    assert "kv" in fit.bound_hits(replace(TRUE, kv=tdd.FIT_UB["kv"]), names, w, set())


def test_kv_at_its_bound_is_kept_and_the_fit_judged_as_usual(monkeypatch):
    g = synthetic_grid(TRUE, days=12.0)
    v = np.zeros(len(g))
    v[::10] = 1.0                                        # ~24 open hours, 10 % of the time
    g = g.assign(valve=v)
    real_fit = tdd.fit
    calls = []

    def fake_fit(train, base, fire=None, **kw):
        calls.append(set(kw.get("fixed") or ()))
        p = real_fit(train, base, fire, **kw)
        return p if "kv" in calls[-1] else replace(p, kv=tdd.FIT_UB["kv"])
    monkeypatch.setattr(tdd, "fit", fake_fit)
    monkeypatch.setattr(fit, "_now", lambda: END.to_pydatetime())
    config.set_option("two_node_fit_validation_days", 2)
    try:
        res = fit.fit_once(g, now=END)
    finally:
        config.set_option("two_node_fit_validation_days", 4)
    assert len(calls) >= 2 and "kv" in calls[1]          # 0.59.0: a third fit may keep weak ones
    assert res.get("bound_fixed") == ["kv"]
    assert not any(c["code"] == "bounds" for c in res["reason_codes"])
    assert "nicht bestimmbar" in report.valve_note(res)


def test_dhw_keeps_the_whole_history_and_uses_the_newest_near_charges():
    st = {"charges": [{"ta": 0.0, "heat_kwh": 5.0 if i < 100 else 8.0, "hours": 1.0} for i in range(160)]}
    assert dhw.learned(st, 0.0)["charges_learned"] == 160
    assert dhw.rate_at(st, 0.0) == pytest.approx(8.0)     # the newest 60 (all 8 kW), not the median of 160
    assert dhw.LEARN_KEEP >= 2000
    cold = {"charges": [{"ta": 2.0, "cold": True, "preheat_h": 0.5, "hours": 1.0} for _ in range(50)]}
    assert dhw.learned(cold, 2.0)["preheat_learned_from"] == 50


def test_fireplace_keeps_more_than_60_fires():
    assert fireplace.KEEP_FIRES >= 1000


def test_gross_supply_line_from_the_defrost_allowance():
    from floortwin.cycle import FloorTwin

    class Stub:
        _plan_for_drive = FloorTwin._plan_for_drive
        _add_gross_supply = FloorTwin._add_gross_supply

        def __init__(self, plan):
            self.plan_now = plan

        @staticmethod
        def _defrost_net():
            return True

        def _gross(self, q, h):
            return {"gross_kw": q * 1.25, "factor": 1.25}
    plan = {"heat_kw": [2.8, 0.0], "supply_expected": [28.4, None]}
    s = Stub(plan)
    s._add_gross_supply(plan, TRUE)
    assert plan["supply_gross_expected"][0] == pytest.approx(28.4 + 0.7 / TRUE.kw, abs=0.06)
    assert plan["supply_gross_expected"][1] is None
