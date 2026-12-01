"""Price / PV target offset (same policy as the legacy add-on).

The offset shifts the room target of controller C: cheap grid or PV
surplus -> higher target (the screed is charged), expensive hours -> lower.
Percentile mode (``price_target_offset``) or cost mode
(``price_cost_mode_enabled``: effective price incl. PV share, PV offset,
look-ahead) – both from :mod:`floortwin.price`, unchanged.
"""

from __future__ import annotations

import logging
from datetime import datetime, timezone
from typing import Any, Dict, Optional, Tuple

from . import config
from .forecast import pv_hour_means_w
from .price import get_hp_power_tracker, get_price_optimizer

LOGGER = logging.getLogger(__name__)


def target_offset(ha: Any, states: Dict[str, Any], climate_mode: str, *,
                  power_w: Optional[float], thermal_kw: Optional[float], pv_now_w: float,
                  blocking: bool, now: Optional[datetime] = None) -> Tuple[float, Dict[str, Any]]:
    """(offset [K], info) – (0, {}) when prices are disabled or unavailable."""
    if not config.ELECTRICITY_PRICE_ENABLED:
        return 0.0, {}
    now = now or datetime.now(timezone.utc)
    sign = -1.0 if climate_mode == "cooling" else 1.0
    opt = get_price_optimizer()
    try:
        opt.refresh_prices_if_needed(ha)
    except Exception:
        LOGGER.debug("Price refresh failed", exc_info=True)
    data = opt.get_price_data_for_features()
    if data is None:
        return 0.0, {"status": "no_prices"}
    level = opt.classify_price(data["current_price"], data["today"])
    info: Dict[str, Any] = dict(opt.get_price_info())
    info["grid_price_level"] = level.value
    offset = opt.get_target_offset(level)
    if config.PRICE_COST_MODE_ENABLED:
        tracker = get_hp_power_tracker()
        tracker.record({"power_consumption": power_w or 0.0, "thermal_power_kw": thermal_kw or 0.0,
                        "dhw_heating": blocking}, climate_mode, now=now)
        hp_kw = tracker.expected_power_kw(now=now)
        household = max(0.0, float(config.PRICE_COST_HOUSEHOLD_POWER_OFFSET_KW))
        n_hours = int(config.PRICE_COST_LOOKAHEAD_HOURS)
        start = opt._to_local(now).replace(minute=0, second=0, microsecond=0)
        pv = [float(pv_now_w)] + pv_hour_means_w(states, n_hours - 1, start)
        cost = opt.compute_cost_target_offset(pv, hp_kw + household, now=now)
        if cost is not None:
            cost["hp_power_base_kw"] = hp_kw
            cost["household_power_offset_kw"] = household
            cost["hp_samples"] = tracker.sample_count
            offset = float(cost["offset"])
            info["cost"] = cost
            info["price_level"] = "cheap" if offset > 0 else ("expensive" if offset < 0 else "normal")
    info["price_target_offset"] = offset * sign
    return offset * sign, info
