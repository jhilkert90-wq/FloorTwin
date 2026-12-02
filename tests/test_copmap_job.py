"""COP map learned from the Home Assistant history (0.24.0)."""

import os
from datetime import datetime, timezone

import pandas as pd
import pytest

from floortwin import config, copmap_job as cj, loadforecast as lf

T0 = pd.Timestamp("2026-11-25T00:00:00Z")


def cop(out, sup):
    return 6.0 + 0.08 * out - 0.1 * sup


def history(hours=72):
    """Hourly blocks: supply 26..34 °C, outdoor −4..6 °C, DHW every 8th hour, every 5th hour off."""
    ev = {k: [] for k in ("power_w", "el_w", "outdoor", "supply", "dhw")}
    for h in range(hours):
        t = T0 + pd.Timedelta(hours=h)
        out, sup = -4.0 + (h % 6) * 2.0, 26.0 + (h % 5) * 2.0
        dhw = h % 8 == 7
        heat = 0.0 if h % 5 == 4 else 3.0
        el = 1.2 if dhw else (heat / cop(out, sup) if heat else 0.02)
        ev["power_w"].append((t, 0.0 if dhw else heat * 1000.0))
        ev["el_w"].append((t, el * 1000.0))
        ev["outdoor"].append((t, out))
        ev["supply"].append((t, sup))
        ev["dhw"].append((t, 1.0 if dhw else 0.0))
    return ev


def test_bins_from_events_reproduce_cop():
    res = cj.bins_from_events(history(), T0.timestamp(), (T0 + pd.Timedelta(hours=72)).timestamp())
    assert res["intervals"] > 200
    for b in res["bins"].values():
        el = b["electric_kwh"]
        out, sup = b["temp_energy_kwh"] / el, b["supply_energy_kwh"] / el
        assert b["heat_kwh"] / el == pytest.approx(cop(out, sup), rel=0.02)
    fit = lf.cop_supply_fit({"cop_map": res["bins"]}, now=datetime(2026, 11, 28, tzinfo=timezone.utc))
    assert fit["calibrated"] and fit["slope_supply"] == pytest.approx(-0.1, abs=0.01)


class HistoryHA:
    def __init__(self, ev, ids):
        self.ev, self.ids = ev, ids

    def get_history_bulk(self, entity_ids, start, end=None, timeout=120):
        s, e = pd.Timestamp(start), pd.Timestamp(end)
        return [[{"entity_id": eid, "state": str(v), "last_changed": t.isoformat()}
                 for t, v in self.ev[k] if s <= t <= e] for k, eid in self.ids.items() if eid in entity_ids]


def test_relearn_once_then_on_request_and_merge():
    config.set_option("power_consumption_entity", "sensor.pel")
    config.set_option("two_node_fit_window_days", 4)
    assert cj.configured()
    ids = {"power_w": "sensor.pth", "el_w": "sensor.pel", "outdoor": "sensor.outdoor",
           "supply": "sensor.supply", "dhw": "binary_sensor.dhw"}
    ha = HistoryHA(history(), ids)
    res = cj.relearn(ha, now=(T0 + pd.Timedelta(hours=80)).to_pydatetime())
    assert res["status"] == "ok" and res["intervals"] > 200
    lstate = {"cop_map": {"old": {"heat_kwh": 1.0, "electric_kwh": 1.0, "hours": 1.0,
                                  "temp_energy_kwh": 0.0, "supply_energy_kwh": 30.0, "updated_at": "x"}}}
    info = cj.merge(lstate)
    assert info["intervals"] == res["intervals"] and "old" not in lstate["cop_map"]
    assert cj.merge(lstate) is None                        # taken over once
    assert cj.maybe_start(ha, lstate) is False             # already filled from the history
    cj.request_relearn()
    assert os.path.exists(os.path.join(cj._dir(), cj.FLAG_FILE))
    assert cj.maybe_start(ha, lstate) is True              # dashboard asked: rebuild
    cj._THREAD.join(30)
    assert not os.path.exists(os.path.join(cj._dir(), cj.FLAG_FILE))
    assert cj.merge(lstate) is not None                    # rebuilt result taken over


def test_not_configured_without_electric_entity():
    assert not cj.configured()
    assert cj.maybe_start(object(), {}) is False
