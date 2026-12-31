"""0.95.0 (review P2): household profile and home battery in the PV surplus of the storage plan.

Before, the PV surplus the plan may use for heat was ``PV forecast − household_power_offset_kw``
in every hour.  The household changes over the day, and a home battery charges from the same PV.

- **Household profile.** With ``household_power_entity`` (the house's electricity use, the heat
  pump included) each cycle learns the household without the heat pump
  (``house − power_consumption_entity``) per local hour of day, as an exponential mean with a
  memory of about ``MEMORY_DAYS``.  An hour with fewer than ``MIN_SAMPLES`` samples uses the
  fixed offset.
- **Home battery.** With ``battery_capacity_kwh`` > 0 and ``battery_soc_entity`` the battery is
  filled first from the hourly surplus (at most ``battery_charge_max_kw``), until full; only what
  is left goes to the heat pump.  This is the conservative reading: PV the heat pump takes while
  the battery is not full is missing in the battery later.
"""

from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional

from . import config, location

LOGGER = logging.getLogger(__name__)

MEMORY_DAYS = 14.0
SAMPLES_PER_HOUR = 6.0            # 10-min cycles
MIN_SAMPLES = 18                  # three days of an hour of day
MAX_KW = 30.0                     # 0.133.1: more is a sensor's spike; it would raise its hour for two weeks
STATE_KEY = "household_profile"


def configured() -> bool:
    return bool(str(getattr(config, "HOUSEHOLD_POWER_ENTITY", "") or "").strip())


def _local_hour(t: datetime) -> int:
    """Hour of day in Home Assistant's time zone (DST-aware; a naive time counts as UTC)."""
    if t.tzinfo is None:
        t = t.replace(tzinfo=timezone.utc)
    return t.astimezone(location.tz()).hour


def _alpha() -> float:
    return 1.0 / (MEMORY_DAYS * SAMPLES_PER_HOUR)


def without_heat_pump(house_w: Optional[float], hp_w: Optional[float]) -> Optional[float]:
    """0.108.2: the household [kW], None while the heat pump's power is configured but missing – its
    electricity would be learned as the household's."""
    if house_w is None or (hp_w is None and config.POWER_CONSUMPTION_ENTITY):
        return None
    return max(0.0, (float(house_w) - float(hp_w or 0.0)) / 1000.0)


def update(state: Dict[str, Any], now: datetime, house_kw: Optional[float]) -> Optional[Dict[str, Any]]:
    """Add one sample (kW, without the heat pump) for the local hour of ``now``."""
    if house_kw is None or house_kw != house_kw or house_kw > MAX_KW:
        return state.get(STATE_KEY)
    prof = state.get(STATE_KEY)
    if not isinstance(prof, dict) or len(prof.get("kw") or []) != 24 or len(prof.get("n") or []) != 24:
        prof = {"kw": [0.0] * 24, "n": [0] * 24}
    source = [str(getattr(config, "HOUSEHOLD_POWER_ENTITY", "") or ""), str(config.POWER_CONSUMPTION_ENTITY or "")]
    if prof.get("source") not in (None, source):          # 0.108.2: another sensor – learned again
        LOGGER.info("Household profile: other power sensors, learned again")
        prof = {"kw": [0.0] * 24, "n": [0] * 24}
    prof["source"] = source
    h = _local_hour(now)
    n = int(prof["n"][h])
    x = max(0.0, float(house_kw))
    # the plain mean until the memory is full, then the exponential mean
    a = max(_alpha(), 1.0 / (n + 1))
    prof["kw"][h] = round(float(prof["kw"][h]) + a * (x - float(prof["kw"][h])), 4)
    prof["n"][h] = n + 1
    state[STATE_KEY] = prof
    return prof


def hourly_kw(state: Optional[Dict[str, Any]], now: datetime, hours: int) -> List[float]:
    """Household [kW] per plan hour from ``now``: the learned hour of day, else the fixed offset."""
    fixed = max(0.0, float(getattr(config, "HOUSEHOLD_POWER_OFFSET_KW", 0.0) or 0.0))
    prof = (state or {}).get(STATE_KEY) if configured() else None
    out = []
    for k in range(hours):
        h = _local_hour(now + timedelta(hours=k))
        if isinstance(prof, dict) and int((prof.get("n") or [0] * 24)[h]) >= MIN_SAMPLES:
            out.append(float(prof["kw"][h]))
        else:
            out.append(fixed)
    return out


def battery_room_kwh(states: Dict[str, Any], ha: Any = None) -> Optional[float]:
    """Energy the home battery still takes [kWh], None without a battery."""
    cap = float(getattr(config, "BATTERY_CAPACITY_KWH", 0.0) or 0.0)
    entity = str(getattr(config, "BATTERY_SOC_ENTITY", "") or "").strip()
    if cap <= 0.0 or not entity:
        return None
    st = (states or {}).get(entity)
    try:
        soc = float((st or {}).get("state"))
    except (TypeError, ValueError):
        return None
    if soc != soc:
        return None
    soc = min(100.0, max(0.0, soc))
    return cap * (1.0 - soc / 100.0)


def after_battery(surplus_kw: List[float], room_kwh: Optional[float]) -> List[float]:
    """The hourly surplus after the battery took its share (hours of 1 h, so kW = kWh)."""
    if room_kwh is None or room_kwh <= 0.0:
        return list(surplus_kw)
    rate = float(getattr(config, "BATTERY_CHARGE_MAX_KW", 0.0) or 0.0)
    rate = rate if rate > 0.0 else float("inf")
    left = float(room_kwh)
    out = []
    for s in surplus_kw:
        c = min(max(0.0, s), rate, left)
        left -= c
        out.append(max(0.0, s - c))
    return out
