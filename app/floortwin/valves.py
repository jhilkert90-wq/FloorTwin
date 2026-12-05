"""Return valves (0.42.0): valves that take heat from the floor loop and lower the return.

Owner 2026-12-05: the basement heating valve (``binary_sensor.keller_ug_hkv``) opens now and then
so the basement heats along; the return temperature and the room mean then drop.  FloorTwin

- stores the valves' open share in the fit grid (column ``valve``) and learns ``kv`` [kW], the
  heat that leaves the screed while a valve is open (:mod:`floortwin.data`, :mod:`floortwin.fit`);
- lets the observer ignore the return while a valve is open and for ``HOLD_S`` after it closed
  (the return is then basement water, not the screed), and books ``kv`` as a screed loss;
- adds the expected loss to the forecasts: the valve state now for the first hour, then the open
  share per hour of day of the last ``PROFILE_DAYS`` days (``two_node_data/valve_profile.json``).
"""

from __future__ import annotations

import json
import logging
import os
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

import numpy as np
import pandas as pd

from . import config

LOGGER = logging.getLogger(__name__)

HOLD_S = 1800.0           # the return is not the screed for this long after a valve closed
PROFILE_DAYS = 14
PROFILE_FILE = "valve_profile.json"


def entities() -> List[str]:
    raw = str(getattr(config, "RETURN_VALVE_ENTITIES", "") or "")
    return [e.strip() for e in raw.replace(";", ",").split(",") if e.strip()]


def configured() -> bool:
    return bool(entities())


def open_share(ha: Any, states: Dict[str, Any]) -> float:
    """1.0 when any listed valve is open now, else 0.0."""
    for ent in entities():
        try:
            if ha.get_state(ent, states, is_binary=True):
                return 1.0
        except Exception:  # pragma: no cover - a missing entity counts as closed
            continue
    return 0.0


def _path() -> str:
    from .fit import data_dir
    return os.path.join(data_dir(), PROFILE_FILE)


def learn_profile(store: pd.DataFrame, now: Optional[datetime] = None) -> Dict[str, Any]:
    """Open share per hour of day (local time) from the last ``PROFILE_DAYS`` days of the grid."""
    if not configured() or store is None or not len(store) or "valve" not in store:
        return {"status": "skipped"}
    now_ts = pd.Timestamp(now or datetime.now(timezone.utc))
    g = store[store.index >= now_ts - pd.Timedelta(days=PROFILE_DAYS)]["valve"].dropna()
    if not len(g):
        return {"status": "skipped", "reason": "no valve data"}
    local = g.index.tz_convert(datetime.now().astimezone().tzinfo)
    by_hour = g.groupby(local.hour).mean()
    share = [round(float(by_hour.get(h, 0.0)), 4) for h in range(24)]
    out = {"status": "ok", "hourly_share": share, "mean_share": round(float(g.mean()), 4),
           "days": PROFILE_DAYS, "updated_at": now_ts.isoformat()}
    try:
        os.makedirs(os.path.dirname(_path()), exist_ok=True)
        with open(_path() + ".tmp", "w", encoding="utf-8") as fh:
            json.dump(out, fh)
        os.replace(_path() + ".tmp", _path())
    except OSError:  # pragma: no cover - logged, never fatal
        LOGGER.warning("Valve profile not saved", exc_info=True)
    return out


def load_profile() -> Optional[Dict[str, Any]]:
    try:
        with open(_path(), encoding="utf-8") as fh:
            return json.load(fh)
    except (OSError, ValueError):
        return None


def expected_steps(n: int, step_h: float, open_now: float, now: Optional[datetime] = None) -> np.ndarray:
    """Expected open share per simulation step: the current state for the first hour, then the
    learned share of each hour of day (0 without a profile)."""
    out = np.zeros(n)
    if not configured() or n <= 0:
        return out
    prof = (load_profile() or {}).get("hourly_share") or [0.0] * 24
    local = (now or datetime.now(timezone.utc)).astimezone()
    for k in range(n):
        t_h = (k + 0.5) * step_h
        out[k] = open_now if t_h < 1.0 else float(prof[int(local.hour + local.minute / 60.0 + t_h) % 24])
    return out
