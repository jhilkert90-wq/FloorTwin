"""Yearly course of the sun heat per kW PV: the check against measured months (0.105.0).

``gpv`` says how much heat comes into the room with 1 kW of PV power.  Learned in winter it is too high
for spring and summer, because the sun then stands high: much of it on the roof, little of it in the
windows (:mod:`floortwin.solar`).  With ``sun_season`` the control uses::

    gpv(t) = gpv · season(t) / sun_ref          sun_ref = PV-weighted mean of season over the fit window

so the learned number keeps its size and its meaning, and switching needs no conversion.

This module compares both ways every night, also while the option is off: for each calendar month a
quick fit on the 60 days before it predicts the month.  Finished months are kept in ``sun_season.json``.
"""

from __future__ import annotations

import logging
from dataclasses import replace
from datetime import datetime
from typing import Any, Dict, List, Optional

import numpy as np
import pandas as pd

from . import data as tdd
from . import fit as tf
from . import location, solar

LOGGER = logging.getLogger(__name__)

FILE = "sun_season.json"
VERSION = 1
TRAIN_DAYS = 60
MONTHS = 13                   # calendar months looked back, the current one included
MAX_NEW = 4                   # finished months computed per night (a few seconds each on a slow device)
MIN_TRAIN, MIN_TEST, MIN_SUNNY = 150, 60, 10       # windows
SUNNY_KW = 1.0                # mean PV over the 8 h of a sunny window
FIXED = ["uw", "kv", "dpv"]   # not needed for the comparison


def _signature() -> List[Any]:
    return [VERSION, *solar.sizes(), round(location.latitude(), 1)]


def month_check(g: pd.DataFrame, start: pd.Timestamp, end: pd.Timestamp) -> Optional[Dict[str, Any]]:
    """Both ways on the windows from ``start`` to ``end``, learned on the 60 days before."""
    first = start - pd.Timedelta(days=TRAIN_DAYS)
    train_g, test_g = g[(g.index >= first) & (g.index < start)], g[(g.index >= start) & (g.index < end)]
    if min(len(train_g), len(test_g)) < tdd.HORIZON + tdd.WARMUP + 50:
        return None
    train = tdd.Windows(train_g, tdd.window_starts(train_g, train_g.index[0], train_g.index[-1], every=9))
    test = tdd.Windows(test_g, tdd.window_starts(test_g, test_g.index[0], test_g.index[-1], every=6))
    sunny = test.pv.mean(axis=1) > SUNNY_KW if len(test) else np.zeros(0, dtype=bool)
    if len(train) < MIN_TRAIN or len(test) < MIN_TEST or int(sunny.sum()) < MIN_SUNNY:
        return None
    base = (tf.load_set(tf.PARAMS_FILE) or tf.config_params()).with_sun_ref(0.0)
    out: Dict[str, Any] = {"windows": len(test), "sunny": int(sunny.sum())}
    for key, ref in (("off", 0.0), ("on", solar.mean_season(first, start))):
        prior = replace(base, sun_ref=ref)
        p = tdd.fit(train, prior, prior=prior, prior_weight=tf.PRIOR_WEIGHT, fixed=FIXED)
        err = (tdd.predict(p, test) - test.obs)[:, -1]
        out[key] = {"mae": round(float(np.abs(err[sunny]).mean()), 4), "bias": round(float(err[sunny].mean()), 4),
                    "mae_all": round(float(np.abs(err).mean()), 4), "gpv": round(p.gpv, 3)}
    return out


def nightly(store: pd.DataFrame, now: Optional[datetime] = None) -> Dict[str, Any]:
    """Check the running month and up to ``MAX_NEW`` finished ones that are missing."""
    if sum(solar.sizes()) <= 0.0 or solar.estimated():
        return {"status": "skipped", "reason": "no PV size or no PV sensor"}
    if not len(store):
        return {"status": "skipped", "reason": "no data"}
    ts = pd.Timestamp(now or tf._now()).tz_convert("UTC")
    old = tf._read_json(tf._path(FILE)) or {}
    months = dict(old.get("months") or {}) if old.get("signature") == _signature() else {}
    this = ts.normalize().replace(day=1)
    new = 0
    for k in range(MONTHS):
        start = this - pd.DateOffset(months=k)
        key = start.strftime("%Y-%m")
        done = months.get(key)
        if done is not None and done.get("final"):
            continue
        if k and new >= MAX_NEW:
            break
        end = start + pd.DateOffset(months=1)
        g = store[(store.index >= start - pd.Timedelta(days=TRAIN_DAYS)) & (store.index < end)]
        res = month_check(tf.prepare_fit_grid(g), start, min(end, ts)) if len(g) else None
        new += k > 0 and res is not None
        months[key] = dict(res or {}, final=bool(k))
    keep = {k: months[k] for k in sorted(months)[-MONTHS:]}
    tf._write_json(tf._path(FILE), {"signature": _signature(), "months": keep, "updated_at": ts.isoformat()})
    return {"status": "ok", "months": sum("on" in m for m in keep.values()), "computed": new}


def months() -> Dict[str, Dict[str, Any]]:
    """The checked months of the present PV size, newest last."""
    d = tf._read_json(tf._path(FILE)) or {}
    if d.get("signature") != _signature():
        return {}
    return {k: m for k, m in (d.get("months") or {}).items() if "on" in m}
