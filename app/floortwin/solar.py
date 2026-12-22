"""Sun on roofs and windows over the year (0.104.0).

The model's sun term is ``gpv`` [kW room heat per kW PV].  The PV power says how much sun there is, but
not how much of it comes through the windows: in winter the sun stands low and shines straight into
them, in summer it stands high and favours the roof – also one facing away from the equator.  This module
gives the ratio from geometry alone:

* sun position from Home Assistant's latitude and longitude;
* irradiance on a tilted roof facing the equator, one facing away and a vertical window: beam by the
  angle, diffuse light by the visible share of the sky, :data:`DIFFUSE` = typical share over a month;
* :func:`gpv_start`: windows of ``APERTURE_M2`` against the roofs' kWp.

"South" and "north" mean towards and away from the equator, so the southern hemisphere works too.
Checked against the owner's house (10 kWp south, 5 kWp north): learned values 1.0–1.6 in winter,
0.4–0.7 in April and May; the geometry gives 1.3 and 0.4–0.6.
"""

from __future__ import annotations

from datetime import datetime, timezone
from functools import lru_cache
from typing import Any, Dict, Optional, Tuple

import numpy as np

from . import location

DIFFUSE = 0.5                # share of diffuse light in a month's sun (Central Europe)
TILT_DEG = 35.0              # usual roof tilt
PERFORMANCE = 0.85           # PV output against its rating at the same irradiance
APERTURE_M2 = 11.0           # window area × transmission of a house with many windows towards the sun
GPV_MIN, GPV_MAX = 0.1, 5.0  # upper end = data.FIT_UB
MIN_SIN = 0.02               # sun lower than about 1°: no beam


def position(epoch_s: Any, lat: Optional[float] = None, lon: Optional[float] = None) -> Tuple[Any, Any]:
    """(sine of the sun's height, horizontal part of the sun's direction towards the equator); 0 at night."""
    t = np.asarray(epoch_s, dtype=float)
    lat = location.latitude() if lat is None else lat
    lon = location.longitude() if lon is None else lon
    doy = (t / 86400.0) % 365.2425 + 1.0
    decl = np.radians(23.45) * np.sin(2 * np.pi * (284.0 + doy) / 365.2425)
    b = 2 * np.pi * (doy - 81.0) / 364.0
    eot_h = (9.87 * np.sin(2 * b) - 7.53 * np.cos(b) - 1.5 * np.sin(b)) / 60.0
    hour = np.radians(15.0 * ((t / 3600.0) % 24.0 + lon / 15.0 + eot_h - 12.0))
    return _angles(np.radians(lat), decl, hour)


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
    """kWh/m² of a typical day: (roof towards the equator, roof away from it, window)."""
    decl = np.radians(23.45) * np.sin(2 * np.pi * (284.0 + doy) / 365.2425)
    hour = np.radians(np.arange(-180.0, 180.0, 2.5))
    height, south = _angles(np.radians(lat), decl, hour)
    ground = clear_sky(height)
    planes = ((TILT_DEG, 1.0), (TILT_DEG, -1.0), (90.0, 1.0))
    return tuple(float(np.sum(on_plane(height, south, ground, DIFFUSE * ground, *p)) * 2.5 / 15.0) for p in planes)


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
