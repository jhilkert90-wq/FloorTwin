"""Prices for the planning hours that Tibber does not cover yet (0.31.0).

Tibber publishes tomorrow's prices only after the day-ahead auction (about 13:00 local).  Until
then the storage plan used to fill the missing hours with the mean of the known prices, so the
cheap night looked as expensive as the day.  This module fills each missing hour, in this order:

1. **Exchange price forecast** – the Energy Price Forecast EU integration (``price_forecast_entity``):
   its ``raw_today`` / ``raw_tomorrow`` (published day-ahead prices) and ``raw_forecast`` slots
   (``{start, end, value}``, quarter hours, UTC).  The block mean over the planning hour is
   converted to the Tibber price with a learned line ``tibber = factor · forecast + offset``.
2. **Pattern** – the Tibber price 24 h earlier (yesterday's or today's profile), as EOS Connect does.
3. The mean of the known prices (the old fill; ``storage.plan`` does it for ``None``).

The line is fitted on hours where both a published forecast-integration price and the Tibber price
exist (the last ``FIT_DAYS`` days, kept in the controller state).  Plausibility as in EOS Connect:
at least ``FIT_MIN_PAIRS`` hours, factor ``FIT_FACTOR_RANGE``, |offset| ≤ ``FIT_MAX_OFFSET``;
otherwise only an offset, otherwise the forecast is used as it is.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional, Sequence, Tuple

import numpy as np

from . import config

FIT_DAYS = 7
FIT_MIN_PAIRS = 6
FIT_FACTOR_RANGE = (0.5, 5.0)
FIT_MAX_OFFSET = 0.5          # €/kWh
MIN_COVERAGE = 0.5            # share of a planning hour the forecast has to cover

SOURCE_TIBBER = "tibber"
SOURCE_FORECAST = "forecast"
SOURCE_PATTERN = "pattern"
SOURCE_MEAN = "mean"

Slot = Tuple[datetime, datetime, float, bool]   # start, end (UTC), value, published


def _ts(value: Any) -> Optional[datetime]:
    try:
        ts = value if isinstance(value, datetime) else datetime.fromisoformat(str(value))
    except (TypeError, ValueError):
        return None
    if ts.tzinfo is None:
        ts = ts.replace(tzinfo=timezone.utc)
    return ts.astimezone(timezone.utc)


def forecast_slots(states: Optional[Dict[str, Any]], entity: Optional[str] = None) -> List[Slot]:
    """Slots of the forecast entity; a published price wins over a forecast for the same start."""
    entity = config.PRICE_FORECAST_ENTITY if entity is None else entity
    st = (states or {}).get(entity) if entity else None
    attrs = (st or {}).get("attributes") or {}
    by_start: Dict[datetime, Slot] = {}
    for key, published in (("raw_forecast", False), ("raw_today", True), ("raw_tomorrow", True)):
        for entry in attrs.get(key) or []:
            if not isinstance(entry, dict):
                continue
            start, end = _ts(entry.get("start")), _ts(entry.get("end"))
            try:
                value = float(entry.get("value"))
            except (TypeError, ValueError):
                continue
            if start is None or not np.isfinite(value):
                continue
            if end is None or end <= start:
                end = start + timedelta(minutes=15)
            if published or start not in by_start:
                by_start[start] = (start, end, value, published)
    return [by_start[k] for k in sorted(by_start)]


def block_mean(slots: Sequence[Slot], a: datetime, b: datetime,
               published_only: bool = False) -> Optional[float]:
    """Time-weighted mean of the slots over [a, b); None below ``MIN_COVERAGE``."""
    total = weight = 0.0
    for start, end, value, published in slots:
        if published_only and not published:
            continue
        overlap = (min(end, b) - max(start, a)).total_seconds()
        if overlap > 0:
            total += value * overlap
            weight += overlap
    span = (b - a).total_seconds()
    if span <= 0 or weight < MIN_COVERAGE * span:
        return None
    return total / weight


# -- learned line forecast → Tibber -----------------------------------------------------
def update_pairs(pairs: Optional[Dict[str, List[float]]], slots: Sequence[Slot],
                 tibber_hours: Sequence[Tuple[datetime, float]], now: datetime) -> Dict[str, List[float]]:
    """Add (published forecast price, Tibber price) per clock hour; drop pairs older than FIT_DAYS."""
    out = dict(pairs or {})
    for start, price in tibber_hours:
        start = _ts(start)
        if start is None:
            continue
        f = block_mean(slots, start, start + timedelta(hours=1), published_only=True)
        if f is not None:
            out[start.isoformat(timespec="minutes")] = [round(f, 5), round(float(price), 5)]
    cut = now - timedelta(days=FIT_DAYS)
    return {k: v for k, v in sorted(out.items()) if (_ts(k) or cut) > cut}


def fit(pairs: Optional[Dict[str, List[float]]]) -> Dict[str, Any]:
    """Line ``tibber = factor · forecast + offset`` with EOS Connect's plausibility checks."""
    rows = [(float(f), float(t)) for f, t in (pairs or {}).values()]
    n = len(rows)
    if n < FIT_MIN_PAIRS:
        return {"method": "none", "factor": 1.0, "offset": 0.0, "pairs": n}
    f = np.array([r[0] for r in rows])
    t = np.array([r[1] for r in rows])
    if float(np.ptp(f)) > 1e-6:
        factor, offset = (float(v) for v in np.polyfit(f, t, 1))
        if FIT_FACTOR_RANGE[0] <= factor <= FIT_FACTOR_RANGE[1] and abs(offset) <= FIT_MAX_OFFSET:
            resid = t - (factor * f + offset)
            return {"method": "linear", "factor": round(factor, 4), "offset": round(offset, 4), "pairs": n,
                    "mae": round(float(np.mean(np.abs(resid))), 4)}
    offset = float(np.mean(t - f))
    if abs(offset) <= FIT_MAX_OFFSET:
        return {"method": "offset", "factor": 1.0, "offset": round(offset, 4), "pairs": n,
                "mae": round(float(np.mean(np.abs(t - f - offset))), 4)}
    return {"method": "none", "factor": 1.0, "offset": 0.0, "pairs": n}


# -- filling the planning hours ------------------------------------------------------------
def fill(prices: Sequence[Optional[float]], now: datetime, *, slots: Sequence[Slot] = (),
         line: Optional[Dict[str, Any]] = None,
         tibber_at=None) -> Tuple[List[Optional[float]], List[str]]:
    """Fill the ``None`` hours of ``prices`` (block h = [now+h, now+h+1)).

    ``tibber_at(t)`` returns the Tibber price active at ``t`` or None (for the pattern).
    Returns the prices and the source per hour; hours nothing can fill stay ``None``.
    """
    line = line or {"factor": 1.0, "offset": 0.0}
    factor, offset = float(line.get("factor", 1.0)), float(line.get("offset", 0.0))
    out: List[Optional[float]] = []
    src: List[str] = []
    for h, p in enumerate(prices):
        if p is not None:
            out.append(float(p))
            src.append(SOURCE_TIBBER)
            continue
        a = now + timedelta(hours=h)
        f = block_mean(slots, a, a + timedelta(hours=1)) if slots else None
        if f is not None:
            out.append(round(max(0.0, factor * f + offset), 5))
            src.append(SOURCE_FORECAST)
            continue
        q = None
        if tibber_at is not None:
            mid = a + timedelta(minutes=30)
            for days in (1, 2):
                try:
                    q = tibber_at(mid - timedelta(days=days))
                except Exception:
                    q = None
                if q is not None:
                    break
        if q is not None:
            out.append(float(q))
            src.append(SOURCE_PATTERN)
        else:
            out.append(None)
            src.append(SOURCE_MEAN)
    return out, src


def plan_prices(now: datetime, hours: int, states: Optional[Dict[str, Any]],
                store: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """Prices of the planning hours with their source; updates the fit pairs in ``store``.

    Returns ``{"prices", "source", "line", "tibber_hours"}``.  Without ``price_forecast_entity`` the
    forecast step is skipped (pattern and mean remain).
    """
    from . import storage
    from .price import get_price_optimizer

    raw = storage.hourly_prices(now, hours)
    opt = get_price_optimizer()
    slots = forecast_slots(states) if config.PRICE_FORECAST_ENTITY else []
    line: Dict[str, Any] = {"method": "none", "factor": 1.0, "offset": 0.0, "pairs": 0}
    if slots:
        pairs = (store or {}).get("price_fit_pairs")
        source = [str(getattr(config, "PRICE_ENTITY", "") or ""), str(config.PRICE_FORECAST_ENTITY)]
        if store is not None:                    # 0.108.2: pairs of another source do not fit the line
            if store.get("price_fit_source") not in (None, source):
                pairs = None
            store["price_fit_source"] = source
        try:
            pairs = update_pairs(pairs, slots, opt.hourly_entries(), now)
        except Exception:
            pass
        if store is not None:
            store["price_fit_pairs"] = pairs
        line = fit(pairs)
    prices, source = fill(raw, now, slots=slots, line=line, tibber_at=opt.get_current_price)
    return {"prices": prices, "source": source, "line": line,
            "tibber_hours": sum(1 for p in raw if p is not None)}
