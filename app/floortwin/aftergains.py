"""Controller C heats again in time after fire and sun (0.145.0, option ``cascade_after_gains``, under trial).

While a fire or the sun heats the room controller C rests and the screed cools down.  The room then falls for hours, and its
lowest point comes about 14 h later, in the next early morning.  Two rules let the screed be warm again by then:

* **Aim:** while fire or sun heat the house and ``AFTER_H`` hours longer controller C aims ``AIM_K`` higher.
* **Pause:** the shortest pause (``storage_min_pause_hours``, held by :func:`controller.calm_pause`) ends as soon as the evenest heat
  for the forecast (:func:`foresight.course`) asks for ``SOON_SHARE`` of the smallest stage on average of the next ``SOON_H`` hours.

The storage plan keeps its own reserve and was in time in the replays; while it heats, nothing changes.
"""

from __future__ import annotations

from typing import Any, Dict, List, Optional

import numpy as np

from . import config
from . import model as tn

AIM_K = 0.05               # 0.08 K: no fewer cold hours after the sun, over an hour a day more too warm
AFTER_H = 12.0
SUN_H = 6.0                # the sun counts by its mean over this long ...
SUN_K = 3.0                # ... when it carries this much difference between room and outdoors (u · SUN_K, about 0.4 kW)
SOON_H = 4
SOON_SHARE = 0.8           # 1.0 never came into play, 0.6 was the same
STEP_S = tn.STEP_H * 3600.0
SAMPLE_S = 1800.0          # a measured value holds at most this long


def enabled() -> bool:
    return bool(getattr(config, "CASCADE_AFTER_GAINS", False))


def remember(st: Dict[str, Any], now: float, sun_kw: float, fire: bool) -> None:
    """Keep the sun's heat of the last ``SUN_H`` hours and when fire or sun last heated the house; also while off."""
    sun = [[t, kw] for t, kw in st.get("sun") or [] if now - SUN_H * 3600.0 - SAMPLE_S < t < now]
    st["sun"] = sun + [[float(now), round(max(0.0, float(sun_kw)), 3)]]
    if fire:
        st["fire_seen"] = float(now)


def _past(st: Dict[str, Any], now: float, n: int) -> np.ndarray:
    """The sun's heat of the ``n`` steps before now; 0 where nothing was measured."""
    rows = sorted(st.get("sun") or [])
    out = np.zeros(n)
    for k in range(n):
        t = now - (n - 1 - k) * STEP_S
        seen = [r for r in rows if 0.0 <= t - r[0] + 1.0 <= SAMPLE_S]
        out[k] = float(seen[-1][1]) if seen else 0.0
    return out


def lift(p: tn.TwoNodeParams, st: Dict[str, Any], now: float, sun_kw: Any = (), fire: Any = ()) -> np.ndarray:
    """How much higher controller C aims [K], now and for every step ahead for which sun (kW heat) and fire are given.

    Updates ``st["sun_seen"]`` for this moment."""
    sun, burn = np.atleast_1d(np.asarray(sun_kw, dtype=float)), np.atleast_1d(np.asarray(fire, dtype=float))
    n = max(1, len(sun))
    per = int(round(SUN_H / tn.STEP_H))
    row = np.concatenate([_past(st, now, per), np.maximum(sun[1:], 0.0)])
    mean = np.convolve(row, np.ones(per) / per, mode="valid")[:n]
    sunny = mean > float(p.u) * SUN_K
    if sunny[0]:
        st["sun_seen"] = float(now)
    seen = max(float(st.get("sun_seen") or -np.inf), float(st.get("fire_seen") or -np.inf))
    out = np.zeros(n)
    for k in range(n):
        t = now + k * STEP_S
        if sunny[k] or (k < len(burn) and burn[k] > 0.02):
            seen = max(seen, t)
        out[k] = AIM_K if 0.0 <= t - seen <= AFTER_H * 3600.0 else 0.0
    return out


def why(st: Dict[str, Any], now: float) -> Optional[str]:
    """``fire`` or ``sun``, whichever heated the house last, while the time after it runs."""
    seen = [(float(st[k]), name) for k, name in (("fire_seen", "fire"), ("sun_seen", "sun")) if st.get(k)]
    last = max(seen) if seen else None
    return last[1] if last and 0.0 <= now - last[0] <= AFTER_H * 3600.0 else None


def soon(heat_kw: Optional[List[float]], min_kw: float) -> bool:
    """The forecast's evenest heat asks for (nearly) the smallest stage in the next hours."""
    q = [float(v) for v in (heat_kw or [])[:SOON_H]]
    return bool(q) and sum(q) / len(q) >= SOON_SHARE * float(min_kw)
