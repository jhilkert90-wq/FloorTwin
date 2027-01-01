"""Heating limit, cooling start and what to do now, for any heat pump (0.138.0, under trial, ``hvac_demand_enabled``).

Three neutral outputs; what the heat pump makes of them is up to the user:

* ``sensor.floortwin_heating_limit`` – below this mean outdoor temperature the house needs heat;
* ``sensor.floortwin_cooling_start`` – above this one it needs cooling;
* ``sensor.floortwin_hvac_demand`` – ``heat``, ``neutral`` or ``cool``.

Both limits come from the house model: at the outdoor temperature ``target − G / U`` the house holds the target without
any heating or cooling.  ``G`` is the mean gain: sun (PV), base gain, daily pattern, wind, and the unexplained heat
smoothed over four days.  Sunny days lower both limits, dull ones raise them.

Gains and outdoor temperature are each the mean of the last 24 h (measured) and the next 24 h (forecast).  Replayed over
May to November 2026 this pair changed the demand least often (68 times against 93 to 112 with only one of them) and met
the need of the next 24 h almost as well as a perfect forecast alone.  Without a forecast the last 24 h count alone, and
before 20 of them are measured the forecast alone.

Left out: fireplace and absence (neither lasts) and the room temperature of now.  Nothing here changes FloorTwin's own control.
"""

from __future__ import annotations

import logging
import math
from dataclasses import replace
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Tuple

from . import config, forecast, units
from . import model as tn
from .observer import num, rnd

LOGGER = logging.getLogger(__name__)
LIMIT_ENTITY = "sensor.floortwin_heating_limit"
COOL_ENTITY = "sensor.floortwin_cooling_start"
DEMAND_ENTITY = "sensor.floortwin_hvac_demand"
HEAT, NEUTRAL, COOL = "heat", "neutral", "cool"

MEAN_H = 24                     # hours behind and ahead
MIN_PAST_H = 20                 # measured hours that make a day
UNEXPLAINED_TAU_H = 96.0        # smoothing of the unexplained heat
GAP_K = 2.0                     # cooling start at least this far above the heating limit
HYSTERESIS_K = 0.3              # a limit is passed only when it is exceeded by this much
DWELL_S = 6 * 3600.0            # a demand lasts at least this long
HOLD_S = 6 * 3600.0             # without data the last answer holds this long
LOWEST_C = 0.0                  # of the heating limit (a house with huge gains)
CHANGES = 12                    # changes kept for the page
WRITE_STEP_K = 0.5              # the heat pump's own settings are written in these steps ...
WRITE_EVERY_S = 3600.0          # ... and at most this often
OUTPUTS = (("heating_limit_control_entity", "heating_limit"), ("cooling_start_control_entity", "cooling_start"))


# ---------------------------------------------------------------------------- the last 24 h
def remember(st: Dict[str, Any], now: float, outdoor: Optional[float], gain_kw: Optional[float]) -> None:
    """Hourly means of outdoor temperature and lasting gains, kept for a day."""
    hour = int(now // 3600)
    past = [b for b in st.get("past") or [] if hour - MEAN_H < b["h"] <= hour]      # also drops hours of a clock that ran ahead
    if outdoor is not None and gain_kw is not None and math.isfinite(outdoor) and math.isfinite(gain_kw):
        if not past or past[-1]["h"] != hour:
            past.append({"h": hour, "ta": 0.0, "g": 0.0, "n": 0})
        b = past[-1]
        b["ta"] = (b["ta"] * b["n"] + outdoor) / (b["n"] + 1)
        b["g"] = (b["g"] * b["n"] + gain_kw) / (b["n"] + 1)
        b["n"] += 1
    st["past"] = past


def smooth(st: Dict[str, Any], now: float, value: Optional[float], start: float = 0.0) -> float:
    """The unexplained heat [kW] over ``UNEXPLAINED_TAU_H``; None (airing, observer not ready) leaves it as it is."""
    old, last = num(st.get("unexplained_kw")), num(st.get("t"))
    if old is None:
        old = start
    if value is not None and math.isfinite(value) and last is not None and now > last:
        old += (1.0 - math.exp(-min(now - last, 3600.0) / 3600.0 / UNEXPLAINED_TAU_H)) * (value - old)
    st.update(unexplained_kw=old, t=float(now))
    return old


def past_means(st: Dict[str, Any]) -> Optional[Tuple[float, float]]:
    past = st.get("past") or []
    if len(past) < MIN_PAST_H:
        return None
    return sum(b["ta"] for b in past) / len(past), sum(b["g"] for b in past) / len(past)


# ---------------------------------------------------------------------------- the next 24 h
def next_means(p: tn.TwoNodeParams, m: Any, ha: Any, states: Dict[str, Any], now: float) -> Tuple[Optional[float], Optional[float]]:
    """(outdoor temperature, lasting gains) of the next 24 h; None where there is no forecast."""
    calm = replace(m, fireplace=0.0, fire_temp=None, presence_kw=None)
    at = datetime.fromtimestamp(now, tz=timezone.utc)
    ta, gain = forecast.horizon_inputs(p, calm, ha, states, MEAN_H, 0.0, at, 0.0, carry=False)
    ahead = forecast.weather_known(at)
    sun = m.sun_est_kw is not None or not config.PV_POWER_ENTITY or forecast.pv_known(states, at)
    return (float(ta.mean()) if ahead else None), (float(gain.mean()) if sun else None)


def _mean(a: Optional[float], b: Optional[float]) -> Optional[float]:
    known = [v for v in (a, b) if v is not None]
    return sum(known) / len(known) if known else None


# ---------------------------------------------------------------------------- limits and demand
def limits(p: tn.TwoNodeParams, target: float, target_cool: Optional[float], gain_kw: float) -> Tuple[float, float]:
    """(heating limit, cooling start) [°C outdoors]."""
    shift = gain_kw / max(float(p.u), 1e-3)
    heat = min(target, max(LOWEST_C, target - shift))
    cool = (target if target_cool is None else target_cool) + max(0.0, float(config.COOLING_COMFORT_BAND_K or 0.0)) - shift
    return heat, max(cool, heat + GAP_K)


def decide(st: Dict[str, Any], now: float, outdoor: float, heat: float, cool: float) -> str:
    """The demand with hysteresis and a shortest duration; never straight from heating to cooling or back."""
    old, since = st.get("demand"), num(st.get("since"))
    if old not in (HEAT, NEUTRAL, COOL) or since is None or since > now:
        new = HEAT if outdoor < heat else COOL if outdoor > cool else NEUTRAL
    else:
        if outdoor < heat + (HYSTERESIS_K if old == HEAT else -HYSTERESIS_K):
            new = HEAT
        elif outdoor > cool + (-HYSTERESIS_K if old == COOL else HYSTERESIS_K):
            new = COOL
        else:
            new = NEUTRAL
        if {old, new} == {HEAT, COOL}:
            new = NEUTRAL
        if new != old and now - since < DWELL_S:
            new = old
    if new != old or since is None or since > now:
        st.update(demand=new, since=float(now))
        st["changes"] = ((st.get("changes") or []) + [{"t": float(now), "to": new, "outdoor": rnd(outdoor, 1),
                                                       "limit": rnd(heat, 1), "start": rnd(cool, 1)}])[-CHANGES:]
    return new


def update(st: Dict[str, Any], now: float, p: tn.TwoNodeParams, m: Any, ha: Any, states: Dict[str, Any],
           target: Optional[float], target_cool: Optional[float], gain_kw: Optional[float],
           unexplained_kw: Optional[float], start_kw: float = 0.0) -> Dict[str, Any]:
    """One cycle: limits and demand for the log and the sensors (``st`` is kept in the control loop's state).

    ``gain_kw``: lasting gains now (sun, base gain, pattern, wind), without fire, absence and unexplained heat."""
    last = num(st.get("t"))
    if last is not None and not 0.0 <= now - last <= 86400.0:      # a day without FloorTwin, or the clock set back
        for key in ("demand", "since", "last"):
            st.pop(key, None)
    extra = smooth(st, now, unexplained_kw, start_kw)
    remember(st, now, m.outdoor, gain_kw)
    for key, value in (("target", target), ("target_cool", target_cool)):
        if value is not None:
            st[key] = float(value)
    if not (config.TARGET_INDOOR_TEMP_COOLING_ENTITY or ""):
        st.pop("target_cool", None)
    past = past_means(st)
    ta_next, g_next = next_means(p, m, ha, states, now)
    ta = _mean(past[0] if past else None, ta_next)
    gain = _mean(past[1] if past else None, g_next)
    if ta is None or gain is None or st.get("target") is None:
        old = st.get("last")
        if old and now - old["t"] <= HOLD_S:
            return dict(old["out"], held=True)
        return {"demand": None, "missing": "target" if st.get("target") is None else "outdoor" if ta is None else "sun"}
    heat, cool = limits(p, st["target"], st.get("target_cool"), gain + extra)
    demand = decide(st, now, ta, heat, cool)
    out = {"heating_limit": rnd(heat, 2), "cooling_start": rnd(cool, 2), "demand": demand, "since": st["since"],
           "outdoor_mean": rnd(ta, 2), "outdoor_last_24h": rnd(past[0], 2) if past else None, "outdoor_next_24h": rnd(ta_next, 2),
           "gains_kw": rnd(gain + extra, 3), "gains_last_24h_kw": rnd(past[1], 3) if past else None,
           "gains_next_24h_kw": rnd(g_next, 3), "unexplained_kw": rnd(extra, 3),
           "target": rnd(st["target"], 2), "target_cooling": rnd(st.get("target_cool"), 2), "changes": list(st.get("changes") or [])}
    st["last"] = {"t": float(now), "out": out}
    return out


def publish(pub: Any, st: Dict[str, Any], res: Dict[str, Any]) -> None:
    """The three sensors; after switching off once "unknown", so that no automation follows an old answer."""
    on = bool(config.HVAC_DEMAND_ENABLED)
    if not on and not st.get("published"):
        return
    st["published"] = on
    if not on:
        res = {}
    since = num(res.get("since"))
    attrs = {k: res.get(k) for k in ("outdoor_mean", "outdoor_last_24h", "outdoor_next_24h", "gains_kw", "gains_last_24h_kw",
                                     "gains_next_24h_kw", "unexplained_kw")}
    pub.own(LIMIT_ENTITY, res.get("heating_limit"), dict(attrs, target_indoor=res.get("target")), digits=1)
    pub.own(COOL_ENTITY, res.get("cooling_start"), dict(attrs, target_indoor=res.get("target_cooling") or res.get("target")), digits=1)
    pub.own(DEMAND_ENTITY, res.get("demand"), {
        "since": None if since is None else datetime.fromtimestamp(since, tz=timezone.utc).isoformat(timespec="seconds"),
        "heating_limit": res.get("heating_limit"), "cooling_start": res.get("cooling_start"), "outdoor_mean": res.get("outdoor_mean"),
        "held": bool(res.get("held"))}, digits=None)


# ---------------------------------------------------------------------------- the heat pump's own settings (optional)
def _fahrenheit(data: Dict[str, Any]) -> bool:
    return units._norm(units.unit_of(data)) in ("°f", "f", "fahrenheit")


def _settable(data: Dict[str, Any], value_c: float) -> Tuple[float, float, float]:
    """(value for the entity in its own unit, the same in °C, its step in K), within its limits."""
    a = data.get("attributes") or {}
    fahrenheit = _fahrenheit(data)
    v = round(value_c / WRITE_STEP_K) * WRITE_STEP_K
    v = v * 1.8 + 32.0 if fahrenheit else v
    lo, hi, step = num(a.get("min")), num(a.get("max")), num(a.get("step"))
    if step and step > 0:
        base = lo if lo is not None else 0.0
        v = base + round((v - base) / step) * step
    v = min(v, hi) if hi is not None else v
    v = round(max(v, lo) if lo is not None else v, 3)
    return v, (v - 32.0) / 1.8 if fahrenheit else v, max(WRITE_STEP_K, (step or 0.0) / (1.8 if fahrenheit else 1.0))


def _to_own_unit(data: Dict[str, Any], value_c: float) -> float:
    return round(value_c * 1.8 + 32.0, 1) if _fahrenheit(data) else value_c


def write(ha: Any, st: Dict[str, Any], states: Dict[str, Any], res: Dict[str, Any], now: float,
          sending: bool, allowed: bool = True) -> Dict[str, Any]:
    """Set ``heating_limit_control_entity`` / ``cooling_start_control_entity`` (number or input_number) to the limits.

    Only while FloorTwin sends (``sending``), only after a change of half a degree, at most once an hour.  Switched off, back in
    shadow mode or with another entity the value found before the first write is set again, once; a value changed by hand
    stays.  ``allowed`` False (legacy add-on active): nothing is written, not even that."""
    out: Dict[str, Any] = {}
    written = st.setdefault("written", {})
    for option, key in OUTPUTS:
        ent = str(getattr(config, option.upper()) or "")
        on = bool(config.HVAC_DEMAND_ENABLED) and bool(ent)
        last = written.get(option) or {}
        if last and allowed and (last["entity"] != ent or not on or not sending):
            old = (states or {}).get(last["entity"]) or {}
            cur = num(old.get("state"))
            if cur is None:
                continue                                   # unavailable: tried again in the next cycle
            if last.get("before") is not None and abs(cur - last["value"]) < 0.3 and abs(cur - last["before"]) >= 0.05:
                if not ha.set_number(last["entity"], _to_own_unit(old, last["before"])):
                    continue
                LOGGER.info("Limits: %s set back to %g °C", last["entity"], last["before"])
                out[option] = {"entity": last["entity"], "restored": last["before"]}
            written.pop(option, None)
            last = {}
        value = num(res.get(key))
        if not on or value is None:
            continue
        data = (states or {}).get(ent) or {}
        cur = num(data.get("state"))
        info = out.setdefault(option, {"entity": ent})
        info["state"] = cur
        target, target_c, step = _settable(data, value)
        if not sending or not allowed:
            info["skipped"] = f"not sending – would write {target:g}"
        elif cur is None:
            info["skipped"] = "unavailable"
        elif abs(cur - target_c) < 0.05:
            info["skipped"] = "unchanged"
        elif last and 0.0 <= now - last["at"] < WRITE_EVERY_S:
            info["skipped"] = "waiting"
        elif last and abs(value - last["value"]) < 0.6 * step and abs(cur - last["value"]) < 0.3:
            info["skipped"] = "unchanged"                  # no flicker between two steps
        elif ha.set_number(ent, int(target) if float(target).is_integer() else target):
            written[option] = {"entity": ent, "value": target_c, "at": float(now), "before": last.get("before", cur)}
            info["written"] = target
            LOGGER.info("Limits: %s set to %g", ent, target)
        else:
            info["skipped"] = "error"
    return out


def view(row: Optional[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    """The newest answer for the dashboard, or None."""
    res = (row or {}).get("hvac_demand")
    return res if isinstance(res, dict) else None


def changes(res: Dict[str, Any]) -> List[Dict[str, Any]]:
    return [c for c in reversed(res.get("changes") or []) if isinstance(c, dict) and num(c.get("t")) is not None]
