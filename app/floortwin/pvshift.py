"""Time shift of the PV forecast (0.80.0).

On the owner's data (2,122 cycles, 01.–15.12.2026) the PV forecast fitted the measured PV best
45–60 min later than its timestamps (MAE 558 → 516 W): the forecast acts too early, so the plan
puts PV heat before the sun is there.  Here the shift is learned once a day from the cycle log
itself: each row holds the forecast for +1 … +6 h (``C.pv_forecast_w``) and the measured PV now
(``meas.pv_kw``).  For each lag the forecast for ``t + h`` is compared with the PV measured at
``t + h + lag``; the best lag is taken when it clearly beats no shift.

Option ``pv_forecast_shift_min``: ``auto`` (learned) or a fixed number of minutes.
"""

from __future__ import annotations

import json
import logging
import os
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Tuple

import numpy as np

from . import config

LOGGER = logging.getLogger(__name__)

STATE_FILE = "pv_forecast_shift.json"
LAGS_MIN = tuple(range(-60, 91, 15))
WINDOW_DAYS = 14
MIN_PAIRS = 300
MIN_DAYS = 5
MIN_GAIN = 0.03              # the best lag must beat no shift by 3 %
PV_MIN_W = 50.0              # pairs where forecast and measurement are both (almost) dark are skipped
MATCH_S = 600.0              # a measurement within 10 min of the target time
FIXED_MAX_MIN = 720.0        # a longer fixed shift is a typing error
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
        LOGGER.debug("PV forecast shift not saved", exc_info=True)


def fixed_min() -> Optional[float]:
    """The option's fixed shift, None for ``auto``."""
    v = str(getattr(config, "PV_FORECAST_SHIFT_MIN", "auto") or "auto").strip().lower()
    if v in ("", "auto"):
        return None
    try:
        x = float(v.replace(",", "."))
    except ValueError:
        return None
    return x if abs(x) <= FIXED_MAX_MIN else None          # 0.133.1: "nan", "inf" or a typing error: learned


def shift_min() -> float:
    """Minutes the forecast's timestamps are moved later (fixed option, else the learned lag)."""
    f = fixed_min()
    if f is not None:
        return f
    return float(state().get("lag_min") or 0.0)


def _rows(log_path: str, since: float) -> Tuple[List[Tuple[float, List[float]]], np.ndarray, np.ndarray]:
    fc: List[Tuple[float, List[float]]] = []
    meas: List[Tuple[float, float]] = []
    for path in (log_path + ".1", log_path):
        try:
            fh = open(path, encoding="utf-8", errors="replace")
        except OSError:
            continue
        with fh:
            for line in fh:
                try:
                    r = json.loads(line)
                    t = datetime.fromisoformat(str(r["ts"])).timestamp()
                except (ValueError, KeyError, TypeError):
                    continue
                if t < since:
                    continue
                m = r.get("meas") or {}
                pv = m.get("pv_kw")                        # 0.108.2: logged as 0 while the sensor is missing
                if isinstance(pv, (int, float)) and "pv" not in (m.get("missing") or []) \
                        and not (r.get("snow_pv") or {}).get("covered"):      # 0.141.0: snow, not the forecast's error
                    meas.append((t, float(pv) * 1000.0))
                c = r.get("C") or {}
                f = c.get("pv_forecast_raw_w")             # 0.96.0: before the hourly factors
                if not isinstance(f, list):
                    f = c.get("pv_forecast_w")
                if isinstance(f, list) and f:
                    # the row's forecast was already moved by ``pv_shift_min``: move it back, so the
                    # learned lag is always the one of the raw forecast (no feedback)
                    a = c.get("pv_shift_min")
                    t_raw = t - (float(a) * 60.0 if isinstance(a, (int, float)) else 0.0)
                    fc.append((t_raw, [float(v) if isinstance(v, (int, float)) else np.nan for v in f]))
    meas.sort()
    return fc, np.array([m[0] for m in meas]), np.array([m[1] for m in meas])


def evaluate(fc: List[Tuple[float, List[float]]], mt: np.ndarray, mv: np.ndarray) -> Dict[str, Any]:
    """MAE per lag and the chosen lag (0 unless the best one clearly wins)."""
    out: Dict[str, Any] = {"lags": {}, "lag_min": 0.0}
    if not len(mt) or not fc:
        out["reason"] = "no_data"
        return out
    for lag in LAGS_MIN:
        err, days = [], set()
        for t, vals in fc:
            for h, v in enumerate(vals, 1):
                target = t + h * 3600.0 + lag * 60.0
                i = int(np.searchsorted(mt, target))
                best = None
                for j in (i - 1, i):
                    if 0 <= j < len(mt) and abs(mt[j] - target) <= MATCH_S:
                        if best is None or abs(mt[j] - target) < abs(mt[best] - target):
                            best = j
                if best is None or not np.isfinite(v) or (v < PV_MIN_W and mv[best] < PV_MIN_W):
                    continue
                err.append(abs(v - mv[best]))
                days.add(int(target // 86400))
        out["lags"][lag] = {"mae_w": round(float(np.mean(err)), 1) if err else None, "n": len(err), "days": len(days)}
    base = out["lags"].get(0) or {}
    ok = {k: v for k, v in out["lags"].items() if v["mae_w"] is not None and v["n"] >= MIN_PAIRS
          and v["days"] >= MIN_DAYS}
    if 0 not in ok:
        out["reason"] = "too_little_data"
        return out
    lag = min(ok, key=lambda k: (ok[k]["mae_w"], abs(k)))
    out.update(mae0_w=base["mae_w"], mae_w=ok[lag]["mae_w"], n=ok[lag]["n"], days=ok[lag]["days"])
    if lag != 0 and ok[lag]["mae_w"] <= (1.0 - MIN_GAIN) * base["mae_w"]:
        out.update(lag_min=float(lag), reason="learned")
    else:
        out.update(mae_w=base["mae_w"], reason="no_clear_gain")
    return out


def maybe_learn(log_path: str, now: Optional[float] = None, force: bool = False) -> Optional[Dict[str, Any]]:
    """Learn the shift at most once a day (cheap otherwise)."""
    now_dt = datetime.fromtimestamp(now, tz=timezone.utc) if now is not None else datetime.now(timezone.utc)
    st = state()
    day = now_dt.strftime("%Y-%m-%d")
    if not force and st.get("day") == day:
        return None
    from . import pvforecast                             # 0.103.0: only rows of the current source
    fc, mt, mv = _rows(log_path, max(now_dt.timestamp() - WINDOW_DAYS * 86400.0, pvforecast.since()))
    res = evaluate(fc, mt, mv)
    res["lags"] = {str(k): v for k, v in res["lags"].items()}
    _CACHE.clear()
    _CACHE.update(res, day=day, updated_at=now_dt.isoformat())
    _save(_CACHE)
    LOGGER.info("PV forecast shift: %+.0f min (%s; MAE %s W, without shift %s W)", res["lag_min"],
                res.get("reason"), res.get("mae_w"), res.get("mae0_w"))
    return res


def restart() -> None:
    """0.103.0: another forecast source – drop what was learned; the next run learns it again."""
    _CACHE.clear()
    _CACHE.update(reason="new_source")
    _save(_CACHE)


def reset() -> None:
    """Tests: forget the learned shift."""
    _CACHE.clear()
