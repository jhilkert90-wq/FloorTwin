"""How late the heat pump follows (0.131.0): from "heat wanted" to heat, and from "no heat wanted" to standstill.

* **start** – the degree minutes (GM) fall to the start value, then the compressor warms up (:func:`warm_up_min`,
  learned: GM at the start value until the first compressor frequency);
* **stop** – the GM rise to the stop value while the compressor runs on (:func:`runon_h`, computed from the GM and
  the supply, corrected by the measured stops).

Always learned and used for the forecast of controller C, which is display only.  The storage plan (:func:`for_plan`)
and the tuning of controller C count it with ``hp_delay_in_plan`` (under trial).  Pure functions on
``state["hp_delay"]``; :mod:`floortwin.cycle` calls them.
"""

from __future__ import annotations

import logging
from typing import Any, Dict, List, Optional

import numpy as np

from . import config

LOGGER = logging.getLogger(__name__)

WARM_UP_MIN = 10.0           # before anything is learned
RUN_ON_MIN = 45.0            # without degree minutes and without a measured stop
WARM_RANGE = (0.0, 45.0)
RUN_ON_RANGE = (0.0, 120.0)
RATIO_RANGE = (0.6, 1.6)     # measured against computed run-on
START_MAX_H = 2.0
LEARN_MIN = 3
KEEP = 40
NEWEST = 15                  # the median uses this many
MAX_GAP_S = 1500.0           # a longer gap between two looks (restart): the moment in between is unknown


def _median(rows: Any, key: str = "min") -> Optional[float]:
    v = [float(r[key]) for r in (rows or []) if isinstance(r, dict) and r.get(key) is not None][-NEWEST:]
    return float(np.median(v)) if len(v) >= LEARN_MIN else None


def warm_up_min(st: Optional[Dict[str, Any]]) -> float:
    """Minutes from the degree minutes' start value to the compressor's start."""
    v = _median((st or {}).get("warm"))
    return float(np.clip(WARM_UP_MIN if v is None else v, *WARM_RANGE))


def _sample(st: Dict[str, Any], key: str, now: float, **values: float) -> None:
    rows: List[Dict[str, float]] = st.setdefault(key, [])
    rows.append({"at": float(now), **{k: round(float(v), 1) for k, v in values.items()}})
    st[key] = rows[-KEEP:]


def _forget(st: Dict[str, Any]) -> None:
    st.update(cross_at=None, stop_at=None, calc_min=None)


def observe(st: Dict[str, Any], now: float, freq: Optional[float], est: Optional[Dict[str, Any]],
            blocked: bool = False) -> None:
    """One look at the compressor (every minute, else every cycle).  ``blocked``: hot water or a defrost."""
    last, st["seen"] = st.get("seen"), float(now)
    gm, start = ((est or {}).get(k) for k in ("gm_now", "gm_start"))
    gm_last, st["gm"] = st.get("gm"), gm
    if freq is None or blocked or last is None or not 0.0 < now - float(last) <= MAX_GAP_S:
        _forget(st)
        if blocked:
            st["pause_since"] = None                       # hot water ends the pause as well
        st["on"] = None if freq is None else freq > 0.5
        return
    on, was, st["on"] = freq > 0.5, st.get("on"), freq > 0.5
    if on and was is False and st.get("cross_at"):
        minutes = (now - float(st["cross_at"])) / 60.0
        if minutes <= 60.0:
            _sample(st, "warm", now, min=minutes)
            LOGGER.info("Compressor started %.0f min after the degree minutes reached the start value", minutes)
    elif not on and was and st.get("stop_at"):
        minutes = (now - float(st["stop_at"])) / 60.0
        if 0.0 < minutes <= 2.0 * RUN_ON_RANGE[1]:
            _sample(st, "runon", now, min=minutes, calc=float(st.get("calc_min") or 0.0))
            LOGGER.info("Compressor stopped %.0f min after the stop was decided (computed %.0f min)", minutes,
                        float(st.get("calc_min") or 0.0))
        st.update(stop_at=None, calc_min=None)
    if on or gm is None or start is None or gm > start:
        st["cross_at"] = None
    elif not st.get("cross_at"):
        at = float(now)
        if gm_last is not None and float(gm_last) > start and gm < gm_last:     # when between the two looks
            at = float(last) + (now - float(last)) * (float(gm_last) - start) / (float(gm_last) - gm)
        st["cross_at"] = at


def raw_run_on_min(est: Optional[Dict[str, Any]], supply: Optional[float], off_outlet: float) -> Optional[float]:
    """Minutes until the degree minutes reach the stop value with the "no heat" setpoint, None without them."""
    if not est or est.get("gm_now") is None or supply is None:
        return None
    rate = float(supply) - float(off_outlet)
    gap = float(est.get("gm_stop") or 0.0) - float(est["gm_now"])
    return None if rate < 0.5 else max(0.0, gap) / rate


def decided(st: Dict[str, Any], now: float, phase: Optional[str], raw_min: Optional[float]) -> None:
    """The drive's phase of this cycle: remembers when a stop and when a pause was decided."""
    if phase == "stopping":
        if not st.get("stop_at"):
            st.update(stop_at=float(now), calc_min=raw_min)
    else:
        st.update(stop_at=None if phase != "off" else st.get("stop_at"))
    if phase in ("stopping", "off"):
        st["pause_since"] = st.get("pause_since") or float(now)
    elif phase is not None:
        st["pause_since"] = None


def run_on_h(st: Optional[Dict[str, Any]], est: Optional[Dict[str, Any]], supply: Optional[float], off_outlet: float) -> float:
    """Hours the running compressor still heats after "no heat" from now on."""
    st = st or {}
    raw = raw_run_on_min(est, supply, off_outlet)
    if raw is None:
        got = _median(st.get("runon"))
        minutes = RUN_ON_MIN if got is None else got
    else:
        ratio = _median([{"min": r["min"] / r["calc"]} for r in (st.get("runon") or []) if r.get("calc")])
        minutes = raw * float(np.clip(1.0 if ratio is None else ratio, *RATIO_RANGE))
    return float(np.clip(minutes, *RUN_ON_RANGE)) / 60.0


def start_h(st: Optional[Dict[str, Any]], now: float, est: Optional[Dict[str, Any]], supply: Optional[float],
            setpoint: float, waited_min: float = 0.0) -> float:
    """Hours from "heat wanted" now to heat: degree minutes as the drive leads them, then the warm-up.

    ``setpoint``: the plain setpoint for the smallest heat, ``waited_min``: a start under way since then."""
    from .hpdrive import MIN_REMAINING_MIN
    st = st or {}
    warm = warm_up_min(st)
    left = max(MIN_REMAINING_MIN, float(config.HP_START_MAX_DELAY_MIN) - float(waited_min))
    if est and est.get("gm_now") is not None and est.get("gm_start") is not None:
        gap = float(est["gm_now"]) - float(est["gm_start"])
        if gap <= 0.0:
            since = (now - float(st["cross_at"])) / 60.0 if st.get("cross_at") else 0.0
            return max(2.0, warm - since) / 60.0
        if supply is not None:
            left = gap / max(gap / left, float(setpoint) - float(supply))
    return min(START_MAX_H, (left + warm) / 60.0)


def pause_left_h(st: Optional[Dict[str, Any]], now: float) -> float:
    """Hours the pause that was decided still lasts by ``storage_min_pause_hours``."""
    since = (st or {}).get("pause_since")
    if not since:
        return 0.0
    past = max(0.0, now - float(since))                    # 0.133.1: decided while the clock was ahead: from now on
    return max(0.0, float(config.STORAGE_MIN_PAUSE_HOURS) - past / 3600.0)


def for_plan(st: Optional[Dict[str, Any]], now: float, *, running: bool, est: Optional[Dict[str, Any]], supply: Optional[float],
             screed: float, setpoint: float, waited_min: float, dhw: bool) -> Dict[str, float]:
    """What the storage plan counts: ``start_delay_h``, ``runon_h`` (a stop now), ``runon_later_h`` (any later stop) and
    ``pause_left_h``; during hot water only the later stops."""
    later = round(run_on_h(st, None, None, 0.0), 3)
    if dhw:
        return {"start_delay_h": 0.0, "runon_h": 0.0, "runon_later_h": later, "pause_left_h": 0.0}
    off_outlet = max(float(config.CLAMP_MIN_ABS), float(screed) - float(config.OFF_MARGIN_K))
    return {"start_delay_h": 0.0 if running else round(start_h(st, now, est, supply, setpoint, waited_min), 3),
            "runon_h": round(run_on_h(st, est, supply, off_outlet), 3) if running else 0.0,
            "runon_later_h": later, "pause_left_h": round(pause_left_h(st, now), 3)}


def summary(st: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    """Learned values for the log and the page *Entwicklung*."""
    st = st or {}
    return {"warm_up_min": round(warm_up_min(st)), "warm_up_n": len(st.get("warm") or []),
            "runon_min": None if _median(st.get("runon")) is None else round(_median(st["runon"]) or 0.0),
            "runon_n": len(st.get("runon") or [])}
