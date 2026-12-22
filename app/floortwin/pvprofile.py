"""Hourly correction of the PV forecast (0.96.0).

On 21./22.12.2026 the owner's PV forecast was about twice the measured PV in the morning hours
(8 h: 1.1 kW forecast, 0.57 kW measured; 9 h: 2.9 vs 1.5 kW) but close in the afternoon.  A time
shift (:mod:`floortwin.pvshift`) cannot express "×0.5 in the morning, ×1 in the afternoon", so the
storage plan counted on PV heat that came later and weaker.

Here a factor per local clock hour is learned once a day from the cycle log: each row holds the
forecast for +1 … +6 h (``C.pv_forecast_raw_w``: after the time shift, before this profile; older
rows ``C.pv_forecast_w``) and the measured PV now (``meas.pv_kw``).  Per hour::

    f_h = (Σ measured + k·mean forecast) / (Σ forecast + k·mean forecast)

– the ratio of the sums, pulled towards 1 by ``k`` pseudo-pairs – limited to
[``F_MIN``, ``F_MAX``] (never raised), and 1 for hours with fewer than ``MIN_PAIRS`` pairs or ``MIN_DAYS`` days.

Option ``pv_forecast_profile``: ``auto`` (learned, default) or ``off``.
"""

from __future__ import annotations

import json
import logging
import os
from collections import defaultdict
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Tuple

import numpy as np

from . import config

LOGGER = logging.getLogger(__name__)

STATE_FILE = "pv_forecast_profile.json"
WINDOW_DAYS = 21
MIN_DAYS = 5
MIN_PAIRS = 30               # per hour
PRIOR_PAIRS = 20.0           # pseudo-pairs at factor 1
# 0.96.0: only lowered – on the owner's 14 days (08.–22.12.2026) factors above 1 (9–10 h, dusk)
# did not hold out of sample, while 8 h (×0.4–0.6) did; a forecast too low only costs savings,
# one too high makes the plan wait for PV heat that does not come
F_MIN, F_MAX = 0.3, 1.0
PV_MIN_W = 50.0              # pairs where forecast and measurement are both (almost) dark are skipped
MATCH_S = 600.0              # a measurement within 10 min of the target time
_CACHE: Dict[str, Any] = {}


def _path() -> str:
    from . import fit
    return os.path.join(fit.data_dir(), STATE_FILE)


def state() -> Dict[str, Any]:
    if not _CACHE:
        try:
            with open(_path(), encoding="utf-8") as fh:
                _CACHE.update(json.load(fh))
        except (OSError, ValueError):
            pass
    return _CACHE


def _save(st: Dict[str, Any]) -> None:
    try:
        os.makedirs(os.path.dirname(_path()), exist_ok=True)
        with open(_path() + ".tmp", "w", encoding="utf-8") as fh:
            json.dump(st, fh)
        os.replace(_path() + ".tmp", _path())
    except OSError:
        LOGGER.debug("PV forecast profile not saved", exc_info=True)


def enabled() -> bool:
    return str(getattr(config, "PV_FORECAST_PROFILE", "auto") or "auto").strip().lower() != "off"


def _tz():
    from . import location
    return location.tz()


def factors() -> List[float]:
    """24 factors by local clock hour (all 1 when off or not learned)."""
    f = state().get("factors") if enabled() else None
    if not isinstance(f, list) or len(f) != 24:
        return [1.0] * 24
    return [float(v) if isinstance(v, (int, float)) else 1.0 for v in f]


def factor_at(ts: datetime) -> float:
    """The factor of the local clock hour of ``ts`` (aware datetime)."""
    if not enabled():
        return 1.0
    return factors()[ts.astimezone(_tz()).hour]


def _rows(log_path: str, since: float):
    """Forecast rows at the raw forecast's times (the applied shift taken out, raw column preferred)
    and the measured PV – the same pairs the time shift learns from."""
    from . import pvshift
    return pvshift._rows(log_path, since)


def evaluate(fc: List[Tuple[float, List[float]]], mt: np.ndarray, mv: np.ndarray,
             min_days: int = MIN_DAYS, min_pairs: int = MIN_PAIRS, lag_min: float = 0.0) -> Dict[str, Any]:
    """Factor per local hour from forecast/measurement pairs; the forecast at raw time t + h is
    compared with the PV measured at t + h + ``lag_min`` (the shift in use), whose hour it gets."""
    sf, sm = defaultdict(float), defaultdict(float)
    n, days = defaultdict(int), defaultdict(set)
    tz = _tz()
    for t, vals in fc:
        for h, v in enumerate(vals, 1):
            target = t + h * 3600.0 + lag_min * 60.0
            i = int(np.searchsorted(mt, target)) if len(mt) else 0
            best = None
            for j in (i - 1, i):
                if 0 <= j < len(mt) and abs(mt[j] - target) <= MATCH_S:
                    if best is None or abs(mt[j] - target) < abs(mt[best] - target):
                        best = j
            if best is None or not np.isfinite(v) or (v < PV_MIN_W and mv[best] < PV_MIN_W):
                continue
            dt = datetime.fromtimestamp(target, tz=timezone.utc).astimezone(tz)
            sf[dt.hour] += v
            sm[dt.hour] += float(mv[best])
            n[dt.hour] += 1
            days[dt.hour].add(dt.date())
    out_f, hours = [], {}
    for hh in range(24):
        f = 1.0
        if n[hh] >= min_pairs and len(days[hh]) >= min_days and sf[hh] > 0:
            prior = PRIOR_PAIRS * sf[hh] / n[hh]
            f = float(np.clip((sm[hh] + prior) / (sf[hh] + prior), F_MIN, F_MAX))
        out_f.append(round(f, 3))
        if n[hh]:
            hours[str(hh)] = {"n": n[hh], "days": len(days[hh]), "forecast_w": round(sf[hh] / n[hh]),
                              "measured_w": round(sm[hh] / n[hh]),
                              "ratio": round(sm[hh] / sf[hh], 3) if sf[hh] > 0 else None}
    learned = any(abs(f - 1.0) > 1e-9 for f in out_f)
    return {"factors": out_f, "hours": hours, "reason": "learned" if learned else
            ("too_little_data" if not any(n[hh] >= min_pairs and len(days[hh]) >= min_days for hh in range(24))
             else "fits")}


def maybe_learn(log_path: str, now: Optional[float] = None, force: bool = False) -> Optional[Dict[str, Any]]:
    """Learn the profile at most once a day (cheap otherwise)."""
    now_dt = datetime.fromtimestamp(now, tz=timezone.utc) if now is not None else datetime.now(timezone.utc)
    st = state()
    day = now_dt.strftime("%Y-%m-%d")
    if not force and st.get("day") == day:
        return None
    from . import pvshift
    from . import pvforecast                             # 0.103.0: only rows of the current source
    fc, mt, mv = _rows(log_path, max(now_dt.timestamp() - WINDOW_DAYS * 86400.0, pvforecast.since()))
    res = evaluate(fc, mt, mv, lag_min=pvshift.shift_min())
    days = max((v["days"] for v in res["hours"].values()), default=0)
    _CACHE.clear()
    _CACHE.update(res, days=days, day=day, updated_at=now_dt.isoformat())
    _save(_CACHE)
    LOGGER.info("PV forecast profile (%s, %d days): %s", res["reason"], days,
                ", ".join(f"{h} h ×{f:.2f}" for h, f in enumerate(res["factors"]) if abs(f - 1.0) >= 0.05) or "all ×1")
    return res


def restart() -> None:
    """0.103.0: another forecast source – drop what was learned; the next run learns it again."""
    _CACHE.clear()
    _CACHE.update(reason="new_source")
    _save(_CACHE)


def reset() -> None:
    """Tests: forget the learned profile."""
    _CACHE.clear()
