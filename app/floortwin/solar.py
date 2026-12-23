"""Sun on roofs and windows over the year (0.104.0).

The model's sun term is ``gpv`` [kW room heat per kW PV].  The PV power says how much sun there is, but
not how much of it comes through the windows: in winter the sun stands low and shines straight into
them, in summer it stands high and favours the roof – also one facing away from the equator.  This module
gives the ratio from geometry alone:

* sun position from Home Assistant's latitude and longitude;
* irradiance on a tilted roof facing the equator, one facing away and vertical windows: beam by the
  angle, diffuse light by the visible share of the sky, :data:`DIFFUSE` = typical share over a month;
  :data:`SIDE_WINDOWS` of the windows look east and west (0.105.0) – they get their sun in summer;
* :func:`gpv_start`: windows of ``APERTURE_M2`` against the roofs' kWp;
* :func:`season` (0.105.0): the same ratio per time, for the yearly course of the sun heat
  (:mod:`floortwin.sunseason`).

"South" and "north" mean towards and away from the equator, so the southern hemisphere works too.
Checked against the owner's house with the stored PV of 5 kWp south and 5 kWp north (the plant before its
extension; see :mod:`floortwin.sunseason`): with the yearly course every one of 8 months is predicted better.
"""

from __future__ import annotations

from datetime import datetime, timezone
from functools import lru_cache
from typing import Any, Dict, Optional, Tuple

import numpy as np
import pandas as pd

from . import config, location

DIFFUSE = 0.5                # share of diffuse light in a month's sun (Central Europe)
TILT_DEG = 35.0              # usual roof tilt
PERFORMANCE = 0.85           # PV output against its rating at the same irradiance
SIDE_WINDOWS = 0.5           # share of the window area to the east and west, the rest towards the equator
APERTURE_M2 = 10.5           # window area × transmission of a house with many windows (owner's 8 months: 9.4–12.4)
GPV_MIN, GPV_MAX = 0.1, 5.0  # upper end = data.FIT_UB
MIN_SIN = 0.02               # sun lower than about 1°: no beam


def position(epoch_s: Any, lat: Optional[float] = None, lon: Optional[float] = None) -> Tuple[Any, Any]:
    """(sine of the sun's height, horizontal part of the sun's direction towards the equator); 0 at night."""
    lat = location.latitude() if lat is None else lat
    return _angles(np.radians(lat), *_sun(epoch_s, lon))


def _sun(epoch_s: Any, lon: Optional[float] = None) -> Tuple[Any, Any]:
    """(declination, hour angle) of the sun [rad]."""
    t = np.asarray(epoch_s, dtype=float)
    lon = location.longitude() if lon is None else lon
    doy = (t / 86400.0) % 365.2425 + 1.0
    decl = np.radians(23.45) * np.sin(2 * np.pi * (284.0 + doy) / 365.2425)
    b = 2 * np.pi * (doy - 81.0) / 364.0
    eot_h = (9.87 * np.sin(2 * b) - 7.53 * np.cos(b) - 1.5 * np.sin(b)) / 60.0
    return decl, np.radians(15.0 * ((t / 3600.0) % 24.0 + lon / 15.0 + eot_h - 12.0))


def _angles(la: float, decl: Any, hour: Any) -> Tuple[Any, Any]:
    height = np.sin(la) * np.sin(decl) + np.cos(la) * np.cos(decl) * np.cos(hour)
    south = np.sin(la) * np.cos(decl) * np.cos(hour) - np.cos(la) * np.sin(decl)
    up = height > 0.0
    return np.where(up, height, 0.0), np.where(up, south if la >= 0 else -south, 0.0)


def clear_sky(height: Any) -> Any:
    """Irradiance on the ground under a clear sky [kW/m²] (Haurwitz)."""
    h = np.maximum(np.asarray(height, dtype=float), 1e-3)
    return np.where(np.asarray(height) > 0.0, 1.098 * h * np.exp(-0.057 / h), 0.0)


def on_plane(height: Any, south: Any, ground: Any, diffuse: Any, tilt_deg: float, towards: float = 1.0) -> Any:
    """Irradiance [kW/m²] on a plane tilted by ``tilt_deg`` towards (1) or away from (−1) the equator.

    ``ground``: irradiance on the ground [kW/m²], ``diffuse``: its diffuse part [kW/m²]."""
    tilt = np.radians(tilt_deg)
    h = np.asarray(height, dtype=float)
    beam = np.where(h > MIN_SIN, (np.asarray(ground, dtype=float) - diffuse) / np.maximum(h, 0.08), 0.0)
    cos_i = h * np.cos(tilt) + towards * np.asarray(south, dtype=float) * np.sin(tilt)
    return beam * np.maximum(cos_i, 0.0) + diffuse * (1.0 + np.cos(tilt)) / 2.0


@lru_cache(maxsize=1024)
def _day(doy: int, lat: float) -> Tuple[float, float, float]:
    """kWh/m² of a typical day: (roof towards the equator, roof away from it, windows)."""
    decl = np.radians(23.45) * np.sin(2 * np.pi * (284.0 + doy) / 365.2425)
    hour = np.radians(np.arange(-180.0, 180.0, 2.5))
    height, south = _angles(np.radians(lat), decl, hour)
    ground = clear_sky(height)
    planes = ((TILT_DEG, 1.0), (TILT_DEG, -1.0), (90.0, 1.0))
    s, n, front = (float(np.sum(on_plane(height, south, ground, DIFFUSE * ground, *p)) * 2.5 / 15.0) for p in planes)
    east_west = float(np.sum(_sides(height, decl, hour, ground, DIFFUSE * ground)) * 2.5 / 15.0)
    return s, n, (1.0 - SIDE_WINDOWS) * front + SIDE_WINDOWS * east_west


def _sides(height: Any, decl: Any, hour: Any, ground: Any, diffuse: Any) -> Any:
    """Mean irradiance [kW/m²] on east and west windows: one of the two sees the sun."""
    side = np.abs(np.cos(decl) * np.sin(hour)) * (height > 0.0)
    return (on_plane(height, side, ground, diffuse, 90.0) + on_plane(height, -side, ground, diffuse, 90.0)) / 2.0


def on_windows(epoch_s: Any, ground: Any, diffuse: Any) -> Any:
    """Irradiance [kW/m²] on the house's windows at these times (0.106.0)."""
    decl, hour = _sun(epoch_s)
    height, south = _angles(np.radians(location.latitude()), decl, hour)
    return ((1.0 - SIDE_WINDOWS) * on_plane(height, south, ground, diffuse, 90.0)
            + SIDE_WINDOWS * _sides(height, decl, hour, ground, diffuse))


def roof_kw(epoch_s: Any, ground: Any, diffuse: Any, south_kwp: float, north_kwp: float) -> Any:
    """Output [same unit as ``ground``, per m² → per kWp] of the PV at these times (0.106.0)."""
    height, south = position(epoch_s)
    return PERFORMANCE * (south_kwp * on_plane(height, south, ground, diffuse, TILT_DEG)
                          + north_kwp * on_plane(height, south, ground, diffuse, TILT_DEG, -1.0))


def day_yield(doy: float, lat: Optional[float] = None) -> Dict[str, float]:
    """Sun of a typical day of the year [kWh/m²] on ``south`` and ``north`` roof and on the ``window``."""
    lat = round(location.latitude() if lat is None else lat, 1)
    s, n, w = _day(int(doy) % 366 or 366, lat)
    return {"south": s, "north": n, "window": w}


def window_per_pv(doy: float, south_kwp: float, north_kwp: float, lat: Optional[float] = None) -> Optional[float]:
    """kWh through 1 m² window per kWh PV on such a day; None without PV or without sun (polar night)."""
    y = day_yield(doy, lat)
    pv = PERFORMANCE * (max(0.0, south_kwp) * y["south"] + max(0.0, north_kwp) * y["north"])
    return y["window"] / pv if pv > 0.01 else None


def day_of_year(now: Optional[datetime] = None) -> int:
    return (now or datetime.now(timezone.utc)).timetuple().tm_yday


def gpv_start(glazing: float, south_kwp: float, north_kwp: float, doy: Optional[float] = None) -> Optional[float]:
    """First ``gpv`` of a house: ``glazing`` 0 … 1 of :data:`APERTURE_M2`, for the season of ``doy``."""
    ratio = window_per_pv(day_of_year() if doy is None else doy, south_kwp, north_kwp)
    return None if ratio is None else float(np.clip(glazing * APERTURE_M2 * ratio, GPV_MIN, GPV_MAX))


# ---------------------------------------------------------------------------
# Yearly course of the sun heat per kW PV (0.105.0, option ``sun_season``)
# ---------------------------------------------------------------------------
def sizes() -> Tuple[float, float]:
    """PV to the (south, north) in kWp from the options; (0, 0) = unknown."""
    return tuple(max(0.0, float(getattr(config, k, 0.0) or 0.0)) for k in ("PV_SOUTH_KWP", "PV_NORTH_KWP"))


def estimated() -> bool:
    """0.106.0: the sun heat comes from :mod:`floortwin.sunestimate`: switched on and no PV sensor."""
    return bool(getattr(config, "SUN_WITHOUT_PV", False)) and not str(config.PV_POWER_ENTITY or "").strip()


def enabled() -> bool:
    """The control uses the yearly course: switched on and the PV size known.

    Not with estimated sun: that already is the irradiance on the windows."""
    return bool(getattr(config, "SUN_SEASON", False)) and sum(sizes()) > 0.0 and not estimated()


@lru_cache(maxsize=16)
def _table(south_kwp: float, north_kwp: float, lat: float) -> Tuple[np.ndarray, np.ndarray]:
    """(window, PV) of a typical day for each day of the year [kWh per m² and kWh]."""
    days = np.array([_day(d, lat) for d in range(1, 367)])
    return days[:, 2], PERFORMANCE * (south_kwp * days[:, 0] + north_kwp * days[:, 1])


def _year() -> Tuple[np.ndarray, np.ndarray]:
    return _table(*sizes(), round(location.latitude(), 1))


def season(epoch_s: Any) -> Any:
    """Sun through 1 m² window per kWh PV at these times; 1 without a PV size.

    Only its course counts: :func:`floortwin.model.gains_kw` divides it by the set's ``sun_ref``."""
    t = np.asarray(epoch_s, dtype=float)
    if sum(sizes()) <= 0.0:
        return np.ones_like(t)
    window, pv = _year()
    doy = np.floor((t / 86400.0) % 365.2425).astype(int)
    return np.where(pv[doy] > 0.01, window[doy] / np.maximum(pv[doy], 0.01), 0.0)


def mean_season(start: Any, end: Any) -> float:
    """PV-weighted mean of :func:`season` from ``start`` to ``end``: what a value learned there stands for.

    0 when unknown (no PV size, no dates, no sun): then the learned value counts as it is."""
    if sum(sizes()) <= 0.0:
        return 0.0
    try:
        a, b = (pd.Timestamp(x).timestamp() for x in (start, end))
        days = np.floor((np.arange(a, max(b, a + 1.0), 86400.0) / 86400.0) % 365.2425).astype(int)
    except (TypeError, ValueError):
        return 0.0
    window, pv = _year()
    total = float(pv[days].sum())
    return float(window[days].sum()) / total if total > 0.01 else 0.0


def reference(start: Any, end: Any) -> float:
    """``sun_ref`` of a set learned from ``start`` to ``end``; 0 (no yearly course) while switched off."""
    return mean_season(start, end) if enabled() else 0.0
