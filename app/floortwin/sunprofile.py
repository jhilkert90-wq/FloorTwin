"""0.95.0 (review P1): the learned daily course of the sun protection for the forecasts.

The PV gain into the room is ``gpv · PV · (1 − bl · sun)`` (``model.gains_kw``).  Before, every
forecast took the sun protection's state of *now* for the whole horizon: blinds open in the
evening meant full PV room heat tomorrow at noon, although they close then, and the plan
pre-heated too little.  Now the current state holds for the first hour, then each hour of day
uses the share the protection was closed while the sun shone over the last ``PROFILE_DAYS``
days (weighted by the PV power, so a closed blind at night does not count).

Learned with the nightly fit from the fit store (columns ``sun`` and ``PV``) and stored in
``sun_profile.json``.  An hour with too little sun in the window keeps the state of now.
"""

from __future__ import annotations

import json
import logging
import os
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional

import numpy as np
import pandas as pd

from . import config, location
from . import model as tn

LOGGER = logging.getLogger(__name__)

PROFILE_DAYS = 28
PROFILE_FILE = "sun_profile.json"
MIN_PV_KWH = 1.0          # PV energy of an hour of day (over the window) needed for its share
HOLD_H = 1.0              # the state of now holds this long


def configured() -> bool:
    return bool(str(getattr(config, "SUN_PROTECTION_ENTITY", "") or "").strip())


def _path() -> str:
    from .fit import data_dir
    return os.path.join(data_dir(), PROFILE_FILE)


def hourly_share(store: pd.DataFrame, now: Optional[datetime] = None, days: int = PROFILE_DAYS,
                 tz: Any = None) -> List[Optional[float]]:
    """Per local hour of day the PV-weighted closed share of the last ``days`` (None: too little sun)."""
    if store is None or not len(store) or "sun" not in store or "PV" not in store:
        return [None] * 24
    now_ts = pd.Timestamp(now or datetime.now(timezone.utc))
    d = store.loc[store.index >= now_ts - pd.Timedelta(days=days), ["sun", "PV"]].dropna()
    if not len(d):
        return [None] * 24
    pv = d["PV"].clip(lower=0.0)
    hour = d.index.tz_convert(tz or location.tz()).hour                 # DST-aware local hour
    energy = pv.groupby(hour).sum() * tn.STEP_H / 1000.0                 # W per row → kWh
    closed = (pv * d["sun"].clip(0.0, 1.0)).groupby(hour).sum()
    out: List[Optional[float]] = []
    for h in range(24):
        e = float(energy.get(h, 0.0))
        out.append(round(float(closed.get(h, 0.0)) * tn.STEP_H / 1000.0 / e, 3) if e >= MIN_PV_KWH else None)
    return out


def learn_profile(store: pd.DataFrame, now: Optional[datetime] = None) -> Dict[str, Any]:
    """Learn and store the profile (nightly fit)."""
    if not configured():
        return {"status": "skipped", "reason": "no sun protection sensor"}
    share = hourly_share(store, now)
    if all(v is None for v in share):
        return {"status": "skipped", "reason": "too little sun in the window"}
    out = {"status": "ok", "hourly_share": share, "days": PROFILE_DAYS,
           "updated_at": pd.Timestamp(now or datetime.now(timezone.utc)).isoformat()}
    try:
        os.makedirs(os.path.dirname(_path()), exist_ok=True)
        with open(_path() + ".tmp", "w", encoding="utf-8") as fh:
            json.dump(out, fh)
        os.replace(_path() + ".tmp", _path())
    except OSError:  # pragma: no cover - logged, never fatal
        LOGGER.warning("Sun protection profile not saved", exc_info=True)
    return out


_CACHE: Dict[str, Any] = {}


def load_profile() -> Optional[Dict[str, Any]]:
    path = _path()
    try:
        mtime = os.path.getmtime(path)
    except OSError:
        return None
    if _CACHE.get("key") == (path, mtime):
        return _CACHE.get("prof")
    try:
        with open(path, encoding="utf-8") as fh:
            prof = json.load(fh)
    except (OSError, ValueError):
        return None
    _CACHE.update(key=(path, mtime), prof=prof)
    return prof


def expected_steps(n: int, step_h: float, sun_now: float, now: Optional[datetime] = None,
                   share: Optional[List[Optional[float]]] = None) -> np.ndarray:
    """Expected closed share per simulation step: the state of now for ``HOLD_H``, then the
    learned share of each hour of day (the state of now where nothing was learned)."""
    out = np.full(max(0, n), float(sun_now or 0.0))
    if n <= 0 or not configured():
        return out
    if share is None:
        share = (load_profile() or {}).get("hourly_share")
    if not share or len(share) != 24:
        return out
    start = now or datetime.now(timezone.utc)
    if start.tzinfo is None:
        start = start.replace(tzinfo=timezone.utc)
    zone = location.tz()
    for k in range(n):
        t_h = (k + 0.5) * step_h
        if t_h < HOLD_H:
            continue
        v = share[(start + timedelta(hours=t_h)).astimezone(zone).hour]   # DST-aware
        if v is not None:
            out[k] = float(v)
    return out
