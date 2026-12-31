"""Tibber price cache and expected heat pump power (taken over from the legacy add-on).

* :class:`PriceOptimizer` fetches prices via the ``tibber.get_prices`` HA
  service, merges 15-minute data to hours and returns the hourly grid prices
  ahead (``get_hourly_grid_prices``).  The offsets themselves are computed in
  :mod:`floortwin.pricing`.
* :class:`HPPowerTracker` keeps the rolling mean of the heat pump's electrical
  power while it heats (input for the PV share).
"""
import logging
import math
from collections import deque
from datetime import date, datetime, timedelta, timezone, tzinfo
from typing import Any, Dict, List, Optional, Tuple

from . import config

logger = logging.getLogger(__name__)


RETRY_MINUTES = 30          # tomorrow's prices still missing: ask Tibber at most this often
EMPTY_RETRY_MINUTES = 5     # empty cache / new day: retry this often
FAST_RETRY_MINUTES = 5      # 0.31.0: after 13:00 local without tomorrow's prices (auction just published)

class PriceOptimizer:
    """Hourly grid prices from Tibber (cached)."""

    def __init__(self) -> None:
        # Each entry is (start_time: datetime, price: float), sorted by time.
        self._price_entries: List[Tuple[datetime, float]] = []
        # 0.39.0: the entries as Tibber gives them (15-min where available), for block means
        self._raw_entries: List[Tuple[datetime, float]] = []
        self._last_attempt: Optional[datetime] = None
        self._cache_time: Optional[datetime] = None
        self._cache_date: Optional[date] = None
        self._has_tomorrow: bool = False
        # Timezone extracted from Tibber price timestamps (e.g. MESZ +02:00)
        self._price_tz: Optional[tzinfo] = None
        self._source: Optional[str] = None         # 0.108.2: price sensor the cache comes from ("" = Tibber)

    # ------------------------------------------------------------------
    # Tibber price cache
    # ------------------------------------------------------------------

    def refresh_prices_if_needed(self, ha_client: object) -> None:
        """Fetch prices from the ``tibber.get_prices`` service if stale.

        Refresh triggers:
        1. Cache is empty.
        2. Calendar day changed since last fetch.
        3. Cache older than ``PRICE_CACHE_REFRESH_MINUTES``.
        4. After 13:00 local time and tomorrow's prices not yet cached.

        Args:
            ha_client: An ``HAClient`` instance with
                :meth:`call_tibber_get_prices`.
        """
        source = str(getattr(config, "PRICE_ENTITY", "") or "")
        if self._source not in (None, source):      # another source: not the old one's prices until the next hour
            self.__init__()
        self._source = source
        now = datetime.now(timezone.utc)
        now_local = self._to_local(now)
        refresh_minutes = getattr(
            config, "PRICE_CACHE_REFRESH_MINUTES", 60
        )

        needs_refresh = False
        if not self._price_entries:
            needs_refresh = True
        elif self._cache_date != now_local.date():
            needs_refresh = True
        elif (
            self._cache_time is not None
            and (now - self._cache_time).total_seconds() > refresh_minutes * 60
        ):
            needs_refresh = True
        elif (
            now_local.hour >= 13
            and not self._has_tomorrow
        ):
            needs_refresh = True

        if not needs_refresh:
            return
        # Throttle (0.15.1): the storage planner and the price sensors both ask in every cycle.
        # After 13:00 local without tomorrow's prices ask every FAST_RETRY_MINUTES (0.31.0: the
        # plan switches from the forecast to Tibber soon after publication); otherwise (Tibber
        # failing) at most every RETRY_MINUTES; an empty cache or a new day after EMPTY_RETRY_MINUTES.
        if self._last_attempt is not None:
            since = (now - self._last_attempt).total_seconds() / 60.0
            urgent = not self._price_entries or self._cache_date != now_local.date()
            waiting = now_local.hour >= 13 and not self._has_tomorrow
            limit = EMPTY_RETRY_MINUTES if urgent else FAST_RETRY_MINUTES if waiting else RETRY_MINUTES
            if 0.0 <= since < limit:               # negative: the clock was set back
                return
        self._last_attempt = now

        # Request today 00:00 → day_after_tomorrow 00:00 (up to 48 h)
        today_start = now_local.replace(
            hour=0, minute=0, second=0, microsecond=0
        )
        end = today_start + timedelta(days=2)
        start_str = today_start.strftime("%Y-%m-%d %H:%M:%S")
        end_str = end.strftime("%Y-%m-%d %H:%M:%S")

        entity = str(getattr(config, "PRICE_ENTITY", "") or "")
        if entity:                       # 0.81.0: any HA price sensor instead of Tibber
            try:
                state = ha_client.get_entity(entity)
            except Exception as exc:
                logger.warning("Price sensor %s unreadable: %s", entity, exc)
                return
            raw_entries = parse_price_sensor(state)
            if not raw_entries:
                logger.warning("Price sensor %s has no hourly prices in its attributes", entity)
                return
            self._parse_price_entries(raw_entries, now_local)
            return
        try:
            raw_entries = ha_client.call_tibber_get_prices(start_str, end_str)
        except Exception as exc:
            logger.warning("Tibber price refresh failed: %s", exc)
            return

        if not raw_entries:
            logger.debug("Tibber returned no price entries")
            return

        self._parse_price_entries(raw_entries, now_local)

    def _parse_price_entries(
        self,
        raw_entries: List[Dict],
        now_local: datetime,
    ) -> None:
        """Parse raw Tibber entries into ``_price_entries`` and update cache
        metadata.

        Raw data finer than an hour (15 or 30 minutes) is automatically
        merged to 60-minute (hourly) entries by averaging the prices
        within each clock hour.
        """
        entries: List[Tuple[datetime, float]] = []
        for item in raw_entries:
            try:
                ts = datetime.fromisoformat(str(item["start_time"]))
                price = float(item["price"])
                if not math.isfinite(price):
                    raise ValueError("no price")
                entries.append((ts, price))
            except (KeyError, TypeError, ValueError) as exc:
                logger.debug("Skipping invalid price entry %s: %s", item, exc)

        if not entries:
            return

        entries.sort(key=lambda e: e[0])
        self._raw_entries = list(entries)
        entries = self._merge_to_hourly_if_needed(entries)
        self._price_entries = entries
        self._price_tz = entries[0][0].tzinfo

        now_utc = datetime.now(timezone.utc)
        self._cache_time = now_utc
        self._cache_date = now_local.date()

        tomorrow = now_local.date() + timedelta(days=1)
        self._has_tomorrow = any(
            self._to_local(ts).date() == tomorrow for ts, _ in entries
        )

        logger.info(
            "Price cache updated: %d entries, tomorrow=%s",
            len(entries),
            self._has_tomorrow,
        )

    # ------------------------------------------------------------------
    # 15-min → 60-min merge
    # ------------------------------------------------------------------

    @staticmethod
    def _merge_to_hourly_if_needed(
        entries: List[Tuple[datetime, float]],
    ) -> List[Tuple[datetime, float]]:
        """Merge price entries of less than an hour to hourly ones by averaging.

        Detection: any two entries less than an hour apart, so quarter-hour prices and (0.133.1) the
        half-hour prices of Octopus Energy; before, only a list that began with two quarters was
        merged.  Entries are grouped by their clock hour (truncated to HH:00) and the mean price of
        each group becomes the hourly price.  Hourly entries are returned unchanged.
        """
        if not any(timedelta(0) < b[0] - a[0] < timedelta(hours=1) for a, b in zip(entries, entries[1:])):
            return entries

        # Group by the start of each clock hour
        hourly: Dict[datetime, List[float]] = {}
        for ts, price in entries:
            hour_start = ts.replace(minute=0, second=0, microsecond=0)
            hourly.setdefault(hour_start, []).append(price)

        merged = [
            (hour_start, sum(prices) / len(prices))
            for hour_start, prices in sorted(hourly.items())
        ]
        logger.info(
            "Merged %d entries of less than an hour → %d hourly entries",
            len(entries),
            len(merged),
        )
        return merged

    # ------------------------------------------------------------------
    # Current price and today's prices from cache
    # ------------------------------------------------------------------

    def get_current_price(
        self, now: Optional[datetime] = None
    ) -> Optional[float]:
        """Return the price that is active at *now*.

        Finds the last entry whose ``start_time ≤ now``.
        """
        if not self._price_entries:
            return None
        if now is None:
            now = datetime.now(timezone.utc)
        # Ensure timezone-aware comparison
        if now.tzinfo is None:
            now = now.replace(tzinfo=timezone.utc)

        end = self.data_end()
        if end is not None and now >= end:
            return None  # beyond the published prices: unknown, not the last price
        best: Optional[float] = None
        for ts, price in self._price_entries:
            ts_cmp = ts if ts.tzinfo else ts.replace(tzinfo=timezone.utc)
            if ts_cmp <= now:
                best = price
            else:
                break  # entries are sorted
        return best

    def hourly_entries(self) -> List[Tuple[datetime, float]]:
        """Cached (start, price) entries, hourly after the quarter-hour merge."""
        return list(self._price_entries)

    def data_end(self) -> Optional[datetime]:
        """End of the cached price data: the last entry's start plus its interval."""
        if not self._price_entries:
            return None
        last = self._price_entries[-1][0]
        if last.tzinfo is None:
            last = last.replace(tzinfo=timezone.utc)
        step = timedelta(hours=1)
        if len(self._price_entries) >= 2:
            prev = self._price_entries[-2][0]
            if prev.tzinfo is None:
                prev = prev.replace(tzinfo=timezone.utc)
            if timedelta(0) < last - prev < step:
                step = last - prev
        return last + step

    @staticmethod
    def _aware(dt: datetime) -> datetime:
        return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)

    def raw_end(self) -> Optional[datetime]:
        """End of the raw (quarter-hour) data: last start plus its interval."""
        raw = self._raw_entries or self._price_entries
        if not raw:
            return None
        last = self._aware(raw[-1][0])
        step = timedelta(hours=1)
        if len(raw) >= 2:
            d = last - self._aware(raw[-2][0])
            if timedelta(0) < d < step:
                step = d
        return last + step

    def block_price(self, start: datetime, end: datetime) -> Optional[float]:
        """Mean price of a planning block; a block that runs past the published data takes the mean
        of its known part as long as its middle is known (as the clock-hour price at the middle did
        before 0.39.0)."""
        v = self.mean_price(start, end)
        if v is not None:
            return v
        start, end = self._aware(start), self._aware(end)
        data_end = self.raw_end()
        if data_end is None or start + (end - start) / 2 >= data_end:
            return None
        return self.mean_price(start, data_end)

    def mean_price(self, start: datetime, end: datetime) -> Optional[float]:
        """Time-weighted mean price over [start, end) from the raw entries (0.39.0).

        With 15-min data a planning block that does not start on a full hour gets the mean of the
        quarters it really covers.  None when any part lies outside the published prices."""
        raw = self._raw_entries or self._price_entries
        if not raw or end <= start:
            return None
        start, end = self._aware(start), self._aware(end)
        data_end = self.raw_end()
        if start < self._aware(raw[0][0]) or data_end is None or end > data_end:
            return None
        total, weight = 0.0, 0.0
        for i, (ts, price) in enumerate(raw):
            a = self._aware(ts)
            b = self._aware(raw[i + 1][0]) if i + 1 < len(raw) else data_end
            lo, hi = max(a, start), min(b, end)
            if hi > lo:
                w = (hi - lo).total_seconds()
                total += w * float(price)
                weight += w
        return total / weight if weight > 0 else None

    def quarter_prices(self, now: datetime, hours: int) -> List[Optional[float]]:
        """Mean price of each 15-min slot from ``now`` for ``hours`` hours (None where unknown)."""
        now = self._aware(now)
        return [self.mean_price(now + timedelta(minutes=15 * k), now + timedelta(minutes=15 * (k + 1)))
                for k in range(4 * max(0, int(hours)))]


    # ------------------------------------------------------------------
    # Cost-aware (PV / feed-in) target offset
    # ------------------------------------------------------------------

    def get_hourly_grid_prices(
        self, hours: int, now: Optional[datetime] = None
    ) -> List[float]:
        """Return grid prices for the next *hours* clock hours.

        Hour 0 is the current clock hour.  The list is truncated where the
        cached price data ends (e.g. tomorrow's prices not yet published).
        """
        if not self._price_entries or hours <= 0:
            return []
        if now is None:
            now = datetime.now(timezone.utc)
        if now.tzinfo is None:
            now = now.replace(tzinfo=timezone.utc)
        data_end = self.data_end()
        hour_start = self._to_local(now).replace(
            minute=0, second=0, microsecond=0
        )
        prices: List[float] = []
        for h in range(hours):
            at = hour_start + timedelta(hours=h)
            if at >= data_end:
                break
            price = self.get_current_price(at)
            if price is None:
                break
            prices.append(price)
        return prices

    # ------------------------------------------------------------------
    # Timezone helper
    # ------------------------------------------------------------------

    def _to_local(self, dt: datetime) -> datetime:
        """Convert *dt* to the price timezone (from Tibber entries).

        Falls back to system local time when no prices have been parsed yet.
        """
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        if self._price_tz is not None:
            return dt.astimezone(self._price_tz)
        return dt.astimezone()

    # ------------------------------------------------------------------
    # Core classification

# ------------------------------------------------------------------
# Expected heat pump electrical power (space heating/cooling only)
# ------------------------------------------------------------------


class HPPowerTracker:
    """Rolling mean of the heat pump's electrical power while it is
    actively heating (or cooling) the building.

    Samples are rejected while hot water (DHW, disinfection, boost heater)
    is running, during defrost until its energy balance is repaid (the cycle passes
    ``defrosting`` while the defrost event is open), and when the
    heat pump is not delivering thermal power in the active mode.
    """

    def __init__(self) -> None:
        self._samples: deque = deque()

    def dump(self) -> List[List[float]]:
        """Samples as [[epoch seconds, W], ...] for the persistent state."""
        return [[round(t.timestamp(), 1), round(float(w), 1)] for t, w in self._samples]

    def load(self, rows: Optional[List[List[float]]], now: Optional[datetime] = None) -> int:
        """Restore samples saved by :meth:`dump` (older than the window are dropped)."""
        self._samples.clear()
        for row in rows or []:
            try:
                self._samples.append((datetime.fromtimestamp(float(row[0]), tz=timezone.utc), float(row[1])))
            except (TypeError, ValueError, IndexError):
                continue
        self._prune(now or datetime.now(timezone.utc))
        return len(self._samples)

    def record(
        self,
        features: Dict[str, object],
        climate_mode: str = "heating",
        now: Optional[datetime] = None,
    ) -> bool:
        """Record a sample if it qualifies. Returns True if accepted."""
        try:
            power_w = float(features.get("power_consumption", 0.0) or 0.0)
            thermal_kw = float(features.get("thermal_power_kw", 0.0) or 0.0)
            if (
                features.get("dhw_heating")
                or features.get("dhw_disinfection")
                or features.get("dhw_boost_heater")
                or features.get("defrosting")
            ):
                logger.debug("HP power sample skipped: DHW/defrost active")
                return False
        except (TypeError, ValueError):
            return False

        if power_w < float(getattr(config, "HP_POWER_MIN_ON_W", 300.0)):
            return False
        if climate_mode == "cooling":
            if thermal_kw > float(config.COOLING_MIN_THERMAL_POWER_KW):
                return False
        elif thermal_kw < float(config.HEATING_MIN_THERMAL_POWER_KW):
            return False

        now = now or datetime.now(timezone.utc)
        self._samples.append((now, power_w))
        self._prune(now)
        return True

    @property
    def sample_count(self) -> int:
        return len(self._samples)

    def _prune(self, now: datetime) -> None:
        window = timedelta(
            hours=float(getattr(config, "HP_POWER_WINDOW_HOURS", 6.0))
        )
        while self._samples and now - self._samples[0][0] > window:
            self._samples.popleft()

    def expected_power_kw(self, now: Optional[datetime] = None) -> float:
        """Mean qualifying power [kW]; configured fallback without samples."""
        now = now or datetime.now(timezone.utc)
        self._prune(now)
        minimum = int(getattr(config, "HP_POWER_MIN_SAMPLES", 6))
        if len(self._samples) < max(1, minimum):
            return float(getattr(config, "HP_EXPECTED_POWER_FALLBACK_KW", 1.5))
        return sum(p for _, p in self._samples) / len(self._samples) / 1000.0


_hp_tracker: Optional[HPPowerTracker] = None


def get_hp_power_tracker() -> HPPowerTracker:
    """Return (or create) the module-level HPPowerTracker."""
    global _hp_tracker
    if _hp_tracker is None:
        _hp_tracker = HPPowerTracker()
    return _hp_tracker


# ------------------------------------------------------------------
# Module-level singleton (lazy)
# ------------------------------------------------------------------

_optimizer: Optional[PriceOptimizer] = None


# ---------------------------------------------------------------------------
# 0.81.0: prices from any HA price sensor
# ---------------------------------------------------------------------------
_LIST_KEYS = ("raw_today", "raw_tomorrow", "data", "rates", "prices", "forecast", "today", "tomorrow")
_START_KEYS = ("start", "start_time", "startsAt", "from", "valid_from", "period_start", "time")
_PRICE_KEYS = ("price_per_kwh", "price", "value_inc_vat", "value", "total", "price_ct_per_kwh")


def _price_factor(unit: Any, key: str) -> float:
    """To currency per kWh: ct/kWh ÷ 100, …/MWh ÷ 1000; ``price_ct_per_kwh`` is in cents."""
    u = str(unit or "").lower().replace(" ", "")
    if key == "price_ct_per_kwh" or u.startswith(("ct/", "c/", "cent", "p/", "øre/", "öre/", "gr/")):
        return 0.01
    if "/mwh" in u:
        return 0.001
    return 1.0


def parse_price_sensor(state: Any) -> List[Dict[str, Any]]:
    """``[{"start_time", "price"}]`` (currency/kWh) from a price sensor's attributes.

    Known shapes: Nordpool ``raw_today`` / ``raw_tomorrow`` ``[{start, end, value}]``, EPEX Spot
    ``data`` ``[{start_time, price_per_kwh}]``, Octopus Energy ``rates`` ``[{start, value_inc_vat}]`` and
    generic ``prices`` / ``forecast`` lists with a start and a price; the unit comes from
    ``unit_of_measurement`` (ct/kWh, €/MWh …).  15-minute entries are merged to hours later."""
    if not isinstance(state, dict):
        return []
    attrs = state.get("attributes") or {}
    unit = attrs.get("unit_of_measurement")
    out: Dict[str, float] = {}
    for lk in _LIST_KEYS:
        items = attrs.get(lk)
        if not isinstance(items, list):
            continue
        for it in items:
            if not isinstance(it, dict):
                continue
            start = next((it[k] for k in _START_KEYS if it.get(k) not in (None, "")), None)
            pk = next((k for k in _PRICE_KEYS if isinstance(it.get(k), (int, float, str)) and it.get(k) != ""), None)
            if start is None or pk is None:
                continue
            try:
                ts = datetime.fromisoformat(str(start).replace("Z", "+00:00"))
                price = float(it[pk]) * _price_factor(unit, pk)
            except (TypeError, ValueError):
                continue
            if ts.tzinfo is None:
                from . import location
                ts = ts.replace(tzinfo=location.tz())
            out[ts.isoformat()] = price
    return [{"start_time": k, "price": v} for k, v in sorted(out.items(), key=lambda kv: datetime.fromisoformat(kv[0]))]


def price_source() -> str:
    """``tibber`` or the configured price sensor (0.81.0)."""
    return str(getattr(config, "PRICE_ENTITY", "") or "") or "tibber"


def get_price_optimizer() -> PriceOptimizer:
    """Return (or create) the module-level PriceOptimizer."""
    global _optimizer
    if _optimizer is None:
        _optimizer = PriceOptimizer()
    return _optimizer
