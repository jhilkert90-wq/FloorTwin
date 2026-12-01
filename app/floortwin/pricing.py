"""Target offset from electricity prices and PV surplus – three clear offsets.

* ``price_cheap_offset_k``     (+K) cheap grid price now, or a price rise ahead
                               (charge the screed before it gets expensive);
* ``price_expensive_offset_k`` (−K) expensive effective price now, or a price
                               drop ahead (wait for the cheaper hours);
* ``pv_offset_k``              (+K) PV covers the heat pump + household load.

The PV offset works without electricity prices.  Cheap/expensive need Tibber
prices (``electricity_price_enabled``).  The price offset combines its positive
parts with max and its negative parts with min (they never add up); a positive
price offset wins over a negative one.  PV is **blended** in, so the offset never
jumps when the PV coverage moves around a threshold:

    offset = (1 − s) · price offset + s · pv_offset_k

with s = 0 up to ``pv_offset_start_share`` of coverage (default 50 %) and s = 1 at
full coverage (PV ≥ expected heat pump + household power), linear in between.
Whatever the price state (cheap, normal or expensive), the target moves smoothly
to the PV band.  In cooling mode the sign flips (cheap/PV → cool more).

Scaling (same as the legacy cost mode):

* PV share per hour = PV / (expected heat pump power + household offset),
  averaged over now + ``pv_lookahead_hours``; the blend weight s starts at
  ``pv_offset_start_share`` coverage and reaches 1 at full coverage.
* cheap: (mean grid price − now) / (mean − min) of the next ``price_window_hours``
  when the window spread is at least ``price_min_spread_eur_kwh``.
* expensive: (now − mean) / (max − mean) of the grid price, times the share of
  the power still bought from the grid (1 − PV coverage now), so hours with own
  PV are not treated as expensive and the offset fades without a jump.
* look-ahead: weighted mean of the next ``price_lookahead_hours`` against now.
"""

from __future__ import annotations

import logging
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Tuple

from . import config
from .forecast import pv_hour_means_w
from .price import get_hp_power_tracker, get_price_optimizer

LOGGER = logging.getLogger(__name__)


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


def _pv_shares(pv_hourly_w: List[float], demand_kw: float) -> List[float]:
    demand_w = max(1.0, demand_kw * 1000.0)
    return [min(1.0, max(0.0, float(w)) / demand_w) for w in pv_hourly_w]


def compute(pv_hourly_w: List[float], demand_kw: float, grid: Optional[List[float]]) -> Dict[str, Any]:
    """Offset components [K] (heating sign) from PV per hour and grid prices per hour."""
    shares = _pv_shares(pv_hourly_w, demand_kw) or [0.0]
    window = max(1, int(config.PV_LOOKAHEAD_HOURS))
    share_avg = sum(shares[:window]) / len(shares[:window])
    start = min(0.95, max(0.0, float(config.PV_OFFSET_START_SHARE)))
    pv_scale = min(1.0, max(0.0, (share_avg - start) / (1.0 - start)))
    out: Dict[str, Any] = {
        "pv_offset": max(0.0, float(config.PV_OFFSET_K)) * pv_scale, "pv_scale": pv_scale,
        "pv_share_now": shares[0], "pv_share_avg": share_avg,
        "cheap_offset": 0.0, "expensive_offset": 0.0, "lookahead_up_offset": 0.0, "lookahead_down_offset": 0.0,
        "cheap_scale": 0.0, "prices": bool(grid),
    }
    up = max(0.0, float(config.PRICE_CHEAP_OFFSET_K))
    down = max(0.0, float(config.PRICE_EXPENSIVE_OFFSET_K))
    if grid:
        feed_in = float(config.FEED_IN_TARIFF_EUR_KWH)
        min_spread = max(1e-9, float(config.PRICE_MIN_SPREAD_EUR_KWH))
        eff = []
        for h, g in enumerate(grid):
            s = shares[h] if h < len(shares) else 0.0
            eff.append((1.0 - s) * g + s * min(g, feed_in))
        g_now, g_ref, g_min, g_max = grid[0], sum(grid) / len(grid), min(grid), max(grid)
        p_now, p_ref, p_max = eff[0], sum(eff) / len(eff), max(eff)
        if g_max - g_min >= min_spread and g_now < g_ref and g_ref - g_min > 1e-9:
            out["cheap_scale"] = min(1.0, max(0.0, (g_ref - g_now) / (g_ref - g_min)))
            out["cheap_offset"] = up * out["cheap_scale"]
        # expensive: how expensive the grid is now, times the share still bought from the grid.
        # Fades smoothly as PV covers more (the effective-price formula jumped to 0 when the
        # PV pushed "now" below the min spread or below the other hours).
        if g_max - g_min >= min_spread and g_now > g_ref and g_max - g_ref > 1e-9:
            grid_share = 1.0 - (shares[0] if shares else 0.0)
            out["expensive_offset"] = -down * (g_now - g_ref) / (g_max - g_ref) * grid_share
        near = grid[1:1 + max(0, int(config.PRICE_LOOKAHEAD_HOURS))]
        if near and g_max - g_min >= min_spread:
            w = list(range(len(near), 0, -1))
            delta = sum(a * b for a, b in zip(w, near)) / sum(w) - g_now
            scale = min(1.0, abs(delta) / (g_max - g_min))
            if delta >= min_spread:
                out["lookahead_up_offset"] = up * scale
            elif delta <= -min_spread:
                out["lookahead_down_offset"] = -down * scale
        out.update(p_grid_now=g_now, p_eff_now=p_now, p_eff_mean=p_ref, p_eff_min=min(eff), p_eff_max=p_max,
                   hours=len(grid))
    positive = max(out["cheap_offset"], out["lookahead_up_offset"])
    negative = min(out["expensive_offset"], out["lookahead_down_offset"])
    price_offset = positive if positive > 0.0 else negative
    if positive > 0.0:
        price_source = "cheap" if out["cheap_offset"] >= out["lookahead_up_offset"] else "price_rise_ahead"
    elif negative < 0.0:
        price_source = "expensive" if out["expensive_offset"] <= out["lookahead_down_offset"] else "price_drop_ahead"
    else:
        price_source = "neutral"
    pv_k = max(0.0, float(config.PV_OFFSET_K))
    out["price_offset"] = price_offset
    out["price_source"] = price_source
    out["pv_blend"] = pv_scale
    out["offset"] = (1.0 - pv_scale) * price_offset + pv_scale * pv_k
    if pv_scale <= 0.0 or pv_k <= 0.0:
        out["source"] = price_source
    elif pv_scale >= 1.0 or price_source == "neutral":
        out["source"] = "pv"
    else:
        out["source"] = f"pv+{price_source}"
    out["price_level"] = "cheap" if out["offset"] > 0 else ("expensive" if out["offset"] < 0 else "normal")
    return out


def target_offset(ha: Any, states: Dict[str, Any], climate_mode: str, *,
                  power_w: Optional[float], thermal_kw: Optional[float], pv_now_w: float,
                  dhw: bool = False, defrost: bool = False,
                  now: Optional[datetime] = None) -> Tuple[float, Dict[str, Any]]:
    """(offset [K], info).  ``info["power"]`` holds the expected heat pump power."""
    now = now or datetime.now(timezone.utc)
    power = expected_power(power_w, thermal_kw, climate_mode, dhw, defrost, now)
    info: Dict[str, Any] = {"power": power}
    # prices are only used through the storage planner (0.13.0): no storage, no price fetch
    price_on = bool(config.ELECTRICITY_PRICE_ENABLED) and str(config.STORAGE_MODE) != "off"
    if not price_on and float(config.PV_OFFSET_K) <= 0.0:
        return 0.0, info
    grid = None
    opt = get_price_optimizer()
    if price_on:
        try:
            opt.refresh_prices_if_needed(ha)
            grid = opt.get_hourly_grid_prices(max(1, int(config.PRICE_WINDOW_HOURS)), now) or None
        except Exception:
            LOGGER.debug("Price refresh failed", exc_info=True)
        if not grid:
            info["price_status"] = "no_prices"
    n = max(int(config.PRICE_WINDOW_HOURS), int(config.PV_LOOKAHEAD_HOURS) + 1)
    start = opt._to_local(now).replace(minute=0, second=0, microsecond=0)
    pv = [float(pv_now_w)] + pv_hour_means_w(states, n - 1, start)
    if grid:
        pv = pv[:len(grid)]
    parts = compute(pv, power["total_kw"], grid)
    sign = -1.0 if climate_mode == "cooling" else 1.0
    info.update(parts)
    info["offset"] = parts["offset"] * sign
    return info["offset"], info
