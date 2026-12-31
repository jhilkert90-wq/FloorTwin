"""The heat pump's smallest frequency over the outdoor temperature (``hp_freq_limit_floor_line``, under trial).

Below the lowest settable limit (25 Hz) the heat pump sets its frequency itself, and how low it goes rises
smoothly towards the cold: one house ran 20 Hz from 3 °C up, 22 Hz at 1 °C, 25 Hz at −1 °C and 33 Hz at −7 °C.
A set threshold (``hp_freq_limit_low_zone_above_c``) with a set minimum above it cannot follow that.

The line comes from the frequency distribution of the compressor profile (:mod:`floortwin.hpprofile`: steady
heating minutes per 2 K and 1 Hz, relearned nightly from the history), so it is there from the first day, with
the storage plan and with controller C alike:

* per 2-K step the lowest frequencies the heat pump held (:func:`_lowest`), their median;
* never rising towards warmer temperatures (pool adjacent violators, weighted by the time);
* interpolated between the steps; up to ``NEAR_K`` beyond the last one its value is held, further out there is
  no line and the set threshold counts.

The temperature from which the heat pump runs below the lowest limit is where the line crosses it.
"""

from __future__ import annotations

from typing import Any, Dict, List, Optional, Tuple

import numpy as np

from . import config, heatcorr, hpprofile

START_SHARE = 0.02          # the lowest frequencies begin where this share of a step's time is reached (below: ramps)
SPAN_HZ = 5                 # ... and reach this far up (2 K outdoors move the smallest frequency by up to 5 Hz)
MIN_MINUTES = 60.0          # a step needs this much time at its lowest frequencies
MIN_STEPS = 2               # ... and the line this many steps
NEAR_K = 3.0

Point = Tuple[float, float, float]                                         # outdoor °C, Hz, minutes

_CACHE: Dict[str, Any] = {}


def enabled() -> bool:
    return bool(config.HP_FREQ_LIMIT_FLOOR_LINE)


def _lowest(hist: Dict[str, float]) -> Optional[Tuple[float, float]]:
    """(median, minutes) of the lowest frequencies of one 2-K step; None with too little time there."""
    h = sorted((int(k), float(v)) for k, v in hist.items() if float(v) > 0.0)
    total, cum, start = sum(v for _, v in h), 0.0, None
    for f, v in h:
        cum += v
        if cum >= START_SHARE * total:
            start = f
            break
    if start is None:
        return None
    low = [(f, v) for f, v in h if start <= f <= start + SPAN_HZ]
    minutes, cum = sum(v for _, v in low), 0.0
    if minutes < MIN_MINUTES:
        return None
    for f, v in low:
        cum += v
        if cum >= 0.5 * minutes:
            return float(f), minutes
    return None


def _falling(pts: List[Point]) -> List[Point]:
    """``pts`` (by temperature) with frequencies that never rise towards warmer temperatures."""
    blocks: List[List[float]] = []                                         # mean Hz, minutes, number of steps
    for _, f, w in pts:
        blocks.append([f, w, 1])
        while len(blocks) > 1 and blocks[-1][0] > blocks[-2][0]:
            b, a = blocks.pop(), blocks.pop()
            blocks.append([(a[0] * a[1] + b[0] * b[1]) / (a[1] + b[1]), a[1] + b[1], a[2] + b[2]])
    hz = [b[0] for b in blocks for _ in range(int(b[2]))]
    return [(t, round(f, 1), w) for (t, _, w), f in zip(pts, hz)]


def points(prof: Optional[Dict[str, Any]] = None) -> List[Point]:
    """The learned steps (outdoor °C, Hz, minutes), coldest first; empty while there are too few."""
    prof = prof if prof is not None else hpprofile.load()
    hist = prof.get("hist") or {}
    key = f"{heatcorr.stamp(prof)}|{prof.get('freq_reset_at')}|{sum(len(h) for h in hist.values())}"
    if _CACHE.get("key") != key:
        found = []
        for tk, h in hist.items():
            low = _lowest(h)
            if low:
                found.append((float(tk) + hpprofile.TEMP_BIN_K / 2.0, low[0], low[1]))
        _CACHE.update(key=key, points=_falling(sorted(found)) if len(found) >= MIN_STEPS else [])
    return list(_CACHE["points"])


def hz_at(temp: Optional[float], prof: Optional[Dict[str, Any]] = None) -> Optional[float]:
    """The smallest frequency at ``temp``, also while the option is off; None where nothing was learned."""
    pts = points(prof) if temp is not None else []
    if not pts or not pts[0][0] - NEAR_K <= float(temp) <= pts[-1][0] + NEAR_K:
        return None
    return float(np.interp(float(temp), [p[0] for p in pts], [p[1] for p in pts]))


def crossing(limit_hz: float, prof: Optional[Dict[str, Any]] = None) -> Optional[float]:
    """The outdoor temperature from which the heat pump runs below ``limit_hz``; None if the line does not cross it."""
    pts = points(prof)
    for (t0, f0, _), (t1, f1, _) in zip(pts, pts[1:]):
        if f0 >= limit_hz > f1:
            return round(t0 + (f0 - limit_hz) / (f0 - f1) * (t1 - t0), 1)
    return None
