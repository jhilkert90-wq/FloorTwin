"""Location from Home Assistant (0.79.0): time zone, longitude and currency.

Before 0.79.0 the add-on assumed Germany: ``Europe/Berlin`` for local days and hours, solar noon at
11:30 UTC (10 °E) for the afternoon PV term, and €.  Home Assistant's ``GET /api/config`` knows all
three.  The values are taken whenever the configuration is read (with the language, see
``i18n``), saved in ``location.json`` for the next start, and the process time zone is set so that
every ``astimezone()`` gives Home Assistant's local time.
"""

from __future__ import annotations

import json
import logging
import os
import threading
import time
from typing import Any, Dict, Optional
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

LOGGER = logging.getLogger(__name__)

STATE_FILE = "location.json"
DEFAULT_TZ = "Europe/Berlin"
DEFAULT_LATITUDE = 50.0             # Central Europe (0.104.0)
DEFAULT_LONGITUDE = 7.5             # solar noon 11:30 UTC, the value before 0.79.0
SYMBOLS = {"EUR": "€", "CHF": "CHF", "GBP": "£", "USD": "$", "DKK": "kr", "SEK": "kr", "NOK": "kr",
           "PLN": "zł", "CZK": "Kč", "HUF": "Ft"}

_LOCK = threading.Lock()
_LOC: Dict[str, Any] = {}


def _state_path() -> Optional[str]:
    try:
        from . import config
        return os.path.join(str(config.DATA_DIR), STATE_FILE)
    except Exception:                                    # noqa: BLE001
        return None


def _valid_tz(name: Any) -> Optional[str]:
    try:
        return str(ZoneInfo(str(name))) if name else None
    except (ZoneInfoNotFoundError, ValueError, TypeError):
        return None


def _set_process_tz(name: str) -> None:
    if os.environ.get("TZ") == name:
        return
    os.environ["TZ"] = name
    if hasattr(time, "tzset"):
        time.tzset()


def apply(cfg: Any, save: bool = True) -> Dict[str, Any]:
    """Take ``time_zone``, ``longitude``, ``latitude`` and ``currency`` from Home Assistant's config."""
    if not isinstance(cfg, dict):
        return dict(_LOC)
    new: Dict[str, Any] = {}
    tz = _valid_tz(cfg.get("time_zone"))
    if tz:
        new["time_zone"] = tz
    for key, limit in (("longitude", 180.0), ("latitude", 90.0)):
        try:
            v = float(cfg.get(key))
        except (TypeError, ValueError):
            continue
        if -limit <= v <= limit:
            new[key] = v
    cur = str(cfg.get("currency") or "").strip().upper()
    if cur:
        new["currency"] = cur
    with _LOCK:
        changed = any(_LOC.get(k) != v for k, v in new.items())
        _LOC.update(new)
        loc = dict(_LOC)
    if "time_zone" in loc and not os.environ.get("FLOORTWIN_KEEP_TZ"):
        _set_process_tz(loc["time_zone"])
    if changed:
        LOGGER.info("Location from Home Assistant: %s", {k: v for k, v in loc.items() if k not in ("latitude", "longitude")})
        if save:
            _save(loc)
    return loc


def _save(loc: Dict[str, Any]) -> None:
    path = _state_path()
    if not path:
        return
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as fh:
            json.dump(loc, fh)
    except OSError:
        pass


def load_saved() -> Dict[str, Any]:
    """Values from the last start (before Home Assistant answers)."""
    path = _state_path()
    try:
        with open(path, encoding="utf-8") as fh:        # type: ignore[arg-type]
            return apply(json.load(fh), save=False)
    except (OSError, ValueError, TypeError):
        return dict(_LOC)


def time_zone() -> str:
    """Home Assistant's time zone name (else the container's ``TZ``, else Europe/Berlin)."""
    return _LOC.get("time_zone") or _valid_tz(os.environ.get("TZ")) or DEFAULT_TZ


def tz() -> ZoneInfo:
    return ZoneInfo(time_zone())


def longitude() -> float:
    return float(_LOC.get("longitude", DEFAULT_LONGITUDE))


def latitude() -> float:
    return float(_LOC.get("latitude", DEFAULT_LATITUDE))


def solar_noon_utc_h() -> float:
    """Mean solar noon in UTC hours: 12 − longitude / 15 (the equation of time, ±16 min, is ignored)."""
    return (12.0 - longitude() / 15.0) % 24.0


def currency() -> str:
    return str(_LOC.get("currency") or "EUR")


def currency_symbol() -> str:
    return SYMBOLS.get(currency(), currency())


def reset() -> None:
    """Tests: forget the location."""
    with _LOCK:
        _LOC.clear()
