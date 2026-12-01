"""Expected heat pump power and the current price information.

Since 0.13.0 the price/PV offsets never shift the room target: they are only the
comfort band of the storage planner (``storage.py``).  This module keeps what the
sensors still need:

* the expected heat pump + household power (rolling mean while heating), the
  basis of ``sensor.floortwin_hp_expected_power``;
* the grid price now, the effective price (grid price blended with the feed-in
  tariff by the PV coverage now) and the statistics of the next
  ``price_window_hours`` for the price sensors.

Tibber prices are only fetched with ``electricity_price_enabled`` and a
``storage_mode`` other than ``off`` (0.13.0: prices only through the storage).
"""

from __future__ import annotations

import logging
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

from . import config
from .price import get_hp_power_tracker, get_price_optimizer

LOGGER = logging.getLogger(__name__)
LEVEL_BAND = 0.10        # price level: below/above the window mean by 10 % of the window range


def expected_power(power_w: Optional[float], thermal_kw: Optional[float], climate_mode: str,
                   dhw: bool, defrost: bool, now: datetime) -> Dict[str, Any]:
    """Expected heat pump + household electrical power [kW] (rolling mean while heating)."""
    tracker = get_hp_power_tracker()
    tracker.record({"power_consumption": power_w or 0.0, "thermal_power_kw": thermal_kw or 0.0,
                    "dhw_heating": dhw, "defrosting": defrost}, climate_mode, now=now)
    hp_kw = tracker.expected_power_kw(now=now)
    household = max(0.0, float(config.HOUSEHOLD_POWER_OFFSET_KW))
    return {"total_kw": hp_kw + household, "hp_kw": hp_kw, "household_kw": household,
            "samples": tracker.sample_count,
            "source": "measured" if tracker.sample_count >= max(1, int(config.HP_POWER_MIN_SAMPLES)) else "fallback"}


def prices_enabled() -> bool:
    return bool(config.ELECTRICITY_PRICE_ENABLED) and str(config.STORAGE_MODE) != "off"


def price_summary(grid: List[float], pv_share_now: float) -> Dict[str, Any]:
    """Price now, effective price now and the window statistics (no offsets)."""
    feed_in = float(config.FEED_IN_TARIFF_EUR_KWH)
    share = min(1.0, max(0.0, pv_share_now))
    g_now = grid[0]
    eff = [(1.0 - share) * g_now + share * min(g_now, feed_in)] + list(grid[1:])
    g_mean, g_min, g_max = sum(grid) / len(grid), min(grid), max(grid)
    level = "normal"
    if g_max - g_min > 1e-9:
        rel = (g_now - g_mean) / (g_max - g_min)
        level = "cheap" if rel < -LEVEL_BAND else ("expensive" if rel > LEVEL_BAND else "normal")
    return {"prices": True, "hours": len(grid), "p_grid_now": g_now, "p_eff_now": eff[0],
            "p_eff_mean": sum(eff) / len(eff), "p_eff_min": min(eff), "p_eff_max": max(eff),
            "price_level": level, "pv_share_now": share}


def current_info(ha: Any, climate_mode: str, *, power_w: Optional[float], thermal_kw: Optional[float],
                 pv_now_w: float, dhw: bool = False, defrost: bool = False,
                 now: Optional[datetime] = None) -> Dict[str, Any]:
    """Expected power (``info["power"]``) and, with prices enabled, the price summary."""
    now = now or datetime.now(timezone.utc)
    power = expected_power(power_w, thermal_kw, climate_mode, dhw, defrost, now)
    info: Dict[str, Any] = {"power": power, "prices": False}
    if not prices_enabled():
        return info
    grid = None
    try:
        opt = get_price_optimizer()
        opt.refresh_prices_if_needed(ha)
        grid = opt.get_hourly_grid_prices(max(1, int(config.PRICE_WINDOW_HOURS)), now) or None
    except Exception:
        LOGGER.debug("Price refresh failed", exc_info=True)
    if not grid:
        info["price_status"] = "no_prices"
        return info
    share = max(0.0, float(pv_now_w)) / max(1.0, power["total_kw"] * 1000.0)
    info.update(price_summary(grid, share))
    return info
