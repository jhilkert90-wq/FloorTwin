"""0.41.0: fit window comparison – 60 days against all heating days, the owner decides."""

import numpy as np
import pandas as pd
import pytest

from floortwin import config, fit
from floortwin import data as tdd

from .test_fit import END, TRUE, store_cfg, synthetic_grid  # noqa: F401


def test_compare_holds_out_newest_and_coldest_days(store_cfg, monkeypatch):  # noqa: F811
    config.set_option("two_node_fit_window_days", 10)
    g = synthetic_grid(TRUE, days=30)
    cold_day = (END - pd.Timedelta(days=20)).floor("D")
    g.loc[g.index.floor("D") == cold_day, "AT"] -= 15.0          # one clearly colder day
    trains = {}

    def fake_fit(train, base, fire=None, **kw):
        trains[len(trains)] = train
        return TRUE
    monkeypatch.setattr(tdd, "fit", fake_fit)
    res = fit.compare_windows(g)
    assert res["status"] == "ok", res
    assert cold_day.date().isoformat() in res["cold_days"]
    val_from = g.index.max() - pd.Timedelta(days=2)
    for train in trains.values():
        times = g.index[train.starts]
        assert not (times.floor("D") == cold_day).any()
        assert (times < val_from).all()
    v = res["variants"]
    assert v["short"]["days"] == 10 and v["long"]["days"] >= 29
    assert v["long"]["n_train"] > v["short"]["n_train"]
    assert v["short"]["mae_new"] is not None and v["long"]["mae_cold"] is not None
    assert res["better"] in ("short", "long")
    assert fit.load_compare()["status"] == "ok"


def test_request_compare_runs_with_the_next_fit(store_cfg, monkeypatch):  # noqa: F811
    fit.save_store(synthetic_grid(TRUE, days=3))
    fit.request_compare()
    called = {}
    monkeypatch.setattr(fit, "compare_windows", lambda store, now=None: called.setdefault("n", len(store)) and {"status": "ok"})
    monkeypatch.setattr(fit, "fit_once", lambda store, now=None, fresh=False: {"status": "rejected"})
    summary = fit.run(do_ingest=False)
    assert called["n"] > 0 and summary["window_compare"]["status"] == "ok"
    assert not (fit._read_json(fit._path(fit.META_FILE)) or {}).get("compare_requested")

