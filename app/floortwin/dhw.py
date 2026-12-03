"""Hot water (DHW) in the plan (0.33.0).

FloorTwin plans one DHW charge per day inside a window (``dhw_window_start`` – ``dhw_window_end``)
at the cheapest time and announces it with a "go" output that the owner's own automation turns
into a start of the heat pump's hot water (relay, Node-RED, service call …).

* **Demand:** the first charge of a day is mandatory (it is planned in the window whatever it
  costs) as long as the tank needs at least ``MIN_HEAT_KWH``; an extra charge is allowed while
  fewer than ``dhw_max_charges_per_day`` ran and the top sensor is below
  ``dhw_extra_charge_below_c``.  Every charge longer than ``CHARGE_MIN_MINUTES`` counts, also one
  started by hand or by the heat pump itself.
* **Energy:** heat = volume × 1.163 Wh/(l·K) × (``dhw_target_c`` − load sensor).  Duration =
  heat ÷ learned mean heat rate (defrosts and tapping during the charge included), electricity =
  heat ÷ learned DHW COP; both per outdoor temperature.  The volume is learned as well
  (heat ÷ rise of the load sensor), starting from ``dhw_volume_l``.
* **Go:** on at the planned start, held for at least ``dhw_go_minutes``; a new plan never takes it
  back.  If DHW starts within that time, go stays on until DHW ends; otherwise it goes off and the
  charge counts as "no demand" (the heat pump did not need to charge; an extra charge may still
  follow).  Only when FloorTwin controls (``mode: active``, legacy add-on stopped).
* **Planning:** the storage plan (when it controls) chooses the start inside its MILP and moves the
  floor heat around it; otherwise the cheapest start is chosen here and controller C raises its
  screed target before the charge (``precharge_k``) so the floor rides through it.
"""

from __future__ import annotations

import logging
from datetime import date, datetime, timedelta, timezone
from typing import Any, Dict, List, Optional, Sequence

import numpy as np

from . import config

LOGGER = logging.getLogger(__name__)

WH_PER_L_K = 1.163
CHARGE_MIN_MINUTES = 5.0       # shorter DHW runs do not count as a charge
MIN_HEAT_KWH = 0.5             # below this the tank needs no charge
DEFAULT_RATE_KW = 5.0          # mean heat into the tank while charging (owner data: median 5.5 kW)
DEFAULT_COP = (2.9, 0.1)       # COP = a + b · outdoor (owner data: 3.2 median, 2.3–2.6 below 0 °C)
COP_RANGE = (1.5, 5.0)
RATE_RANGE = (1.0, 15.0)
DEFAULT_HEAT_KWH = 4.5         # without a load sensor and without learned charges
LEARN_KEEP = 40
LEARN_MIN = 3
NEAR_K = 4.0                   # charges within ±4 K outdoor are "similar"
MIN_RISE_K = 5.0               # volume is learned only from charges that raised the load sensor ≥ 5 K
DUR_RANGE_H = (0.1, 4.0)
PRECHARGE_LEAD_H = 3.0         # controller C pre-charges the screed in the hours before a charge
PRECHARGE_MAX_K = 1.0
KEEP_DAYS = 10
SETTLE_H = 1.0                 # the tank sensors settle this long after a charge (not used for cooling)
DROP_DAYS = 5.0                # online cooling: EWMA over about 5 days of the same hour
DROP_RANGE = (-1.0, 6.0)       # K/h

FORMATS = {"on_off": ("on", "off"), "true_false": ("true", "false"), "1_0": ("1", "0")}


def enabled() -> bool:
    return bool(config.DHW_PLAN_ENABLED) and bool(config.DHW_STATUS_ENTITY)


# -- learned values ----------------------------------------------------------------------
def _charges(st: Dict[str, Any]) -> List[Dict[str, Any]]:
    return [c for c in (st.get("charges") or []) if isinstance(c, dict)]


def _near(st: Dict[str, Any], ta: Optional[float], key) -> Optional[float]:
    vals = [(c.get("ta"), key(c)) for c in _charges(st)]
    vals = [(t, v) for t, v in vals if v is not None and np.isfinite(v)]
    if len(vals) < LEARN_MIN:
        return None
    if ta is not None:
        near = [v for t, v in vals if t is not None and abs(float(t) - float(ta)) <= NEAR_K]
        if len(near) >= LEARN_MIN:
            return float(np.median(near))
    return float(np.median([v for _, v in vals]))


def rate_at(st: Dict[str, Any], ta: Optional[float]) -> float:
    """Mean heat into the tank while charging [kW] (defrosts and tapping included)."""
    v = _near(st, ta, lambda c: c["heat_kwh"] / c["hours"] if c.get("heat_kwh") and c.get("hours") else None)
    return float(np.clip(v if v is not None else DEFAULT_RATE_KW, *RATE_RANGE))


def cop_at(st: Dict[str, Any], ta: Optional[float]) -> float:
    v = _near(st, ta, lambda c: c["heat_kwh"] / c["el_kwh"] if c.get("heat_kwh") and c.get("el_kwh") else None)
    if v is None:
        v = DEFAULT_COP[0] + DEFAULT_COP[1] * (float(ta) if ta is not None else 0.0)
    return float(np.clip(v, *COP_RANGE))


def volume_l(st: Dict[str, Any]) -> float:
    vals = []
    for c in _charges(st):
        rise = (c.get("load_end") or 0.0) - (c.get("load_start") or 0.0) if c.get("load_end") is not None \
            and c.get("load_start") is not None else 0.0
        if c.get("heat_kwh") and rise >= MIN_RISE_K:
            vals.append(c["heat_kwh"] * 1000.0 / (WH_PER_L_K * rise))
    if len(vals) >= LEARN_MIN:
        return float(np.clip(np.median(vals), 50.0, 2000.0))
    return float(config.DHW_VOLUME_L)


def heat_needed(st: Dict[str, Any], load_temp: Optional[float]) -> float:
    """Heat to bring the tank to the target [kWh]."""
    if load_temp is None:
        learned = [c["heat_kwh"] for c in _charges(st) if c.get("heat_kwh")]
        return float(np.median(learned)) if len(learned) >= LEARN_MIN else DEFAULT_HEAT_KWH
    return max(0.0, volume_l(st) * WH_PER_L_K * (float(config.DHW_TARGET_C) - float(load_temp)) / 1000.0)


def learned(st: Dict[str, Any], ta: Optional[float]) -> Dict[str, Any]:
    n = len(_charges(st))
    return {"charges_learned": n, "rate_kw": round(rate_at(st, ta), 2), "cop": round(cop_at(st, ta), 2),
            "volume_l": round(volume_l(st)), "from_data": n >= LEARN_MIN}


# -- cooling of the tank (0.34.0) ---------------------------------------------------------------
def learn_drop(st: Dict[str, Any], now: float, load: Optional[float], top: Optional[float], dhw_on: bool) -> None:
    """Online cooling per hour of the day [K/h] for the load and the top sensor (between charges)."""
    last = st.get("last_temps") or {}
    st["last_temps"] = {"t": now, "load": load, "top": top, "dhw": bool(dhw_on)}
    busy = float(st.get("busy_until") or 0.0)
    if dhw_on or last.get("dhw") or st.get("run") or not last.get("t") or float(last["t"]) < busy:
        return
    dt = (now - float(last["t"])) / 3600.0
    if not 1.0 / 30.0 <= dt <= 0.75:
        return
    h = _local(now - dt * 1800.0).hour
    a = min(1.0, dt / DROP_DAYS)
    drop = st.setdefault("drop", {})
    for key, v_now, v_last in (("load", load, last.get("load")), ("top", top, last.get("top"))):
        if v_now is None or v_last is None:
            continue
        rate = float(np.clip((float(v_last) - float(v_now)) / dt, *DROP_RANGE))
        prof = drop.get(key)
        if not isinstance(prof, list) or len(prof) != 24:
            prof = [None] * 24
        prof[h] = rate if prof[h] is None else (1.0 - a) * float(prof[h]) + a * rate
        drop[key] = prof


def _profile(st: Dict[str, Any], key: str) -> Optional[List[float]]:
    prof = (st.get("drop") or {}).get(key)
    if not isinstance(prof, list) or len(prof) != 24:
        return None
    known = [float(v) for v in prof if v is not None]
    if not known:
        return None
    fill = float(np.median(known))
    return [float(v) if v is not None else fill for v in prof]


def predict(st: Dict[str, Any], key: str, value: Optional[float], now: float, hours: float) -> Optional[float]:
    """Sensor value ``hours`` ahead from the learned cooling (unchanged without a profile)."""
    if value is None:
        return None
    prof = _profile(st, key)
    if prof is None or hours <= 0:
        return float(value)
    t, v, step = 0.0, float(value), 0.25
    while t < hours - 1e-9:
        d = min(step, hours - t)
        v -= max(0.0, prof[_local(now + t * 3600.0).hour]) * d
        t += d
    return v


def cross_h(st: Dict[str, Any], value: Optional[float], now: float, threshold: float,
            max_h: float) -> Optional[float]:
    """Hours until the top sensor falls below ``threshold`` (0 = already), None if not within ``max_h``."""
    if value is None:
        return None
    if float(value) < threshold:
        return 0.0
    t = 0.25
    while t <= max_h + 1e-9:
        v = predict(st, "top", value, now, t)
        if v is not None and v < threshold:
            return round(t, 2)
        t += 0.25
    return None


# -- days and window ---------------------------------------------------------------------
def _hm(spec: str, default: str):
    try:
        h, m = (int(x) for x in str(spec or default).strip().split(":")[:2])
        return min(23, max(0, h)), min(59, max(0, m))
    except (TypeError, ValueError):
        h, m = (int(x) for x in default.split(":"))
        return h, m


def window(day: date, tz) -> tuple:
    hs, ms = _hm(config.DHW_WINDOW_START, "06:00")
    he, me = _hm(config.DHW_WINDOW_END, "18:00")
    ws = datetime(day.year, day.month, day.day, hs, ms, tzinfo=tz)
    we = datetime(day.year, day.month, day.day, he, me, tzinfo=tz)
    if we <= ws:                                   # window over midnight
        we += timedelta(days=1)
    return ws, we


def _local(t: float) -> datetime:
    return datetime.fromtimestamp(t, tz=timezone.utc).astimezone()


def day_state(st: Dict[str, Any], day: str) -> Dict[str, Any]:
    days = st.setdefault("days", {})
    for k in sorted(days)[:-KEEP_DAYS]:
        days.pop(k, None)
    return days.setdefault(day, {"charges": 0, "mandatory_done": False, "extra_done": False})


def demand(st: Dict[str, Any], now: float, load_temp: Optional[float], top_temp: Optional[float]) -> Dict[str, Any]:
    """Which charge is due: ``kind`` mandatory / extra / None, with its window and heat."""
    local = _local(now)
    day = local.date()
    ws, we = window(day, local.tzinfo)
    if local >= we:                                # today's window is over: tomorrow's charge
        day = day + timedelta(days=1)
        ws, we = window(day, local.tzinfo)
    ds = day_state(st, day.isoformat())
    heat = heat_needed(st, load_temp)
    kind, reason, extra_from = None, "done", None
    if not ds["mandatory_done"]:
        kind, reason = ("mandatory", "mandatory_open") if heat >= MIN_HEAT_KWH else (None, "tank_warm")
    elif ds["charges"] < int(config.DHW_MAX_CHARGES_PER_DAY) and not ds["extra_done"] and day == local.date():
        # 0.34.0: the top sensor's learned cooling says when it falls below the threshold
        left_h = (we - local).total_seconds() / 3600.0
        extra_from = cross_h(st, top_temp, now, float(config.DHW_EXTRA_CHARGE_BELOW_C), left_h)
        if extra_from is not None:
            heat_then = heat_needed(st, predict(st, "load", load_temp, now, extra_from))
            if heat_then >= MIN_HEAT_KWH:
                kind = "extra"
                reason = "extra_top_low" if extra_from <= 0 else "extra_predicted"
    return {"kind": kind, "reason": reason, "day": day.isoformat(), "window_start": ws, "window_end": we,
            "heat_kwh": round(heat, 3), "extra_from_h": extra_from,
            "charges_today": int(day_state(st, local.date().isoformat())["charges"])}


# -- charges (start / end from the status sensor) -------------------------------------------
def track(st: Dict[str, Any], now: float, dhw_on: bool, load_temp: Optional[float], outdoor: Optional[float],
          ha: Any = None) -> Optional[str]:
    """Follow the DHW status; returns "start" / "end" on a change."""
    run = st.get("run")
    if dhw_on and not run:
        heat = heat_needed(st, load_temp)
        st["busy_until"] = None
        st["run"] = {"start": now, "load_start": load_temp, "ta": outdoor,
                     "planned": bool(st.get("go")), "expected_h": round(heat / rate_at(st, outdoor), 3)}
        LOGGER.info("DHW started (%s): load sensor %s °C, expected %.2f kWh, about %.0f min",
                    "go" if st["run"]["planned"] else "not planned", load_temp, heat,
                    60.0 * st["run"]["expected_h"])
        return "start"
    if not dhw_on and run:
        st["run"] = None
        st["busy_until"] = now + SETTLE_H * 3600.0
        minutes = (now - float(run["start"])) / 60.0
        if minutes < CHARGE_MIN_MINUTES:
            LOGGER.info("DHW ended after %.1f min – too short to count as a charge", minutes)
            return "end"
        day = _local(float(run["start"])).date().isoformat()
        ds = day_state(st, day)
        ds["charges"] += 1
        if ds["mandatory_done"]:
            ds["extra_done"] = ds["charges"] >= int(config.DHW_MAX_CHARGES_PER_DAY) or ds["extra_done"]
        ds["mandatory_done"] = True
        charge = {"start": float(run["start"]), "end": now, "hours": round(minutes / 60.0, 3),
                  "ta": run.get("ta"), "load_start": run.get("load_start"), "load_end": load_temp,
                  "planned": run.get("planned")}
        charge.update(measure(ha, float(run["start"]), now))
        st.setdefault("charges", []).append(charge)
        st["charges"] = st["charges"][-LEARN_KEEP:]
        LOGGER.info("DHW charge ended: %.0f min, heat %s kWh, electricity %s kWh, load sensor %s → %s °C",
                    minutes, charge.get("heat_kwh"), charge.get("el_kwh"), run.get("load_start"), load_temp)
        return "end"
    return None


def measure(ha: Any, start: float, end: float) -> Dict[str, Any]:
    """Heat and electricity of a charge from the HA history (thermal / electric power in W)."""
    out: Dict[str, Any] = {}
    ents = {k: e for k, e in (("heat_kwh", config.THERMAL_POWER_ENTITY),
                              ("el_kwh", config.POWER_CONSUMPTION_ENTITY)) if e}
    if ha is None or not ents or not hasattr(ha, "get_history_bulk"):
        return out
    try:
        raw = ha.get_history_bulk(list(ents.values()), datetime.fromtimestamp(start - 900, tz=timezone.utc),
                                  datetime.fromtimestamp(end, tz=timezone.utc), timeout=20) or []
    except Exception:
        LOGGER.debug("DHW history unavailable", exc_info=True)
        return out
    by_entity: Dict[str, list] = {}
    for series in raw:
        for row in series or []:
            eid = row.get("entity_id") or (series[0].get("entity_id") if series else None)
            try:
                t = datetime.fromisoformat(str(row.get("last_changed") or row.get("last_updated"))
                                           .replace("Z", "+00:00")).timestamp()
                by_entity.setdefault(eid, []).append((t, float(row.get("state"))))
            except (TypeError, ValueError):
                continue
    for key, eid in ents.items():
        kwh = integrate(by_entity.get(eid) or [], start, end)
        if kwh is not None and kwh > 0:
            out[key] = round(kwh, 3)
    return out


def integrate(points: Sequence[tuple], start: float, end: float) -> Optional[float]:
    """kWh of a power series in W held between changes, over [start, end)."""
    pts = sorted(points)
    if not pts or end <= start:
        return None
    total, cur = 0.0, None
    for t, v in pts:
        if t <= start:
            cur = v
    t_prev = start
    for t, v in pts:
        if t <= start:
            continue
        if t >= end:
            break
        if cur is not None:
            total += cur * (t - t_prev)
        cur, t_prev = v, t
    if cur is not None:
        total += cur * (end - t_prev)
    return total / 3.6e6


# -- planning ------------------------------------------------------------------------------
def occupancy(start_h: float, dur_h: float, H: int) -> List[float]:
    """Share of each plan hour (block h = [now+h, now+h+1)) taken by a charge."""
    out = []
    for h in range(H):
        out.append(round(max(0.0, min(h + 1.0, start_h + dur_h) - max(float(h), start_h)), 4))
    return out


def prepare(st: Dict[str, Any], now: float, dem: Dict[str, Any], ta_hourly: Sequence[float], H: int,
            dhw_on: bool, load_temp: Optional[float]) -> Dict[str, Any]:
    """Fixed DHW (running / go issued) and the start candidates of the due charge for the plan."""
    ta = [float(v) for v in ta_hourly] or [0.0]

    def t_at(h: float) -> float:
        return ta[min(len(ta) - 1, max(0, int(h)))]

    def el_of(occ: Sequence[float], rate: float) -> List[float]:
        return [round(o * rate / cop_at(st, t_at(k)), 4) if o > 0 else 0.0 for k, o in enumerate(occ)]

    out: Dict[str, Any] = {"fixed_occ": [0.0] * H, "fixed_el_kwh": [0.0] * H, "candidates": [],
                           "kind": dem.get("kind"), "reason": dem.get("reason")}
    run, go = st.get("run"), st.get("go")
    if dhw_on and run:
        elapsed = (now - float(run["start"])) / 3600.0
        if load_temp is not None and config.DHW_LOAD_TEMP_ENTITY:
            rest = heat_needed(st, load_temp) / rate_at(st, t_at(0))
        else:
            rest = float(run.get("expected_h") or 0.0) - elapsed
        rest = float(np.clip(rest, 5.0 / 60.0, DUR_RANGE_H[1]))
        occ = occupancy(0.0, rest, H)
        out.update(fixed_occ=occ, fixed_el_kwh=el_of(occ, rate_at(st, t_at(0))), running=True,
                   fixed_rate_kw=round(rate_at(st, t_at(0)), 3),
                   remaining_h=round(rest, 3))
        return out
    if go:                                          # go issued, the heat pump has not switched yet
        dur = float(np.clip(dem["heat_kwh"] / rate_at(st, t_at(0)), *DUR_RANGE_H))
        occ = occupancy(0.0, dur, H)
        out.update(fixed_occ=occ, fixed_el_kwh=el_of(occ, rate_at(st, t_at(0))), go=True,
                   fixed_rate_kw=round(rate_at(st, t_at(0)), 3),
                   duration_h=round(dur, 3))
        return out
    if not dem.get("kind"):
        return out
    now_dt = datetime.fromtimestamp(now, tz=timezone.utc)
    ws_h = (dem["window_start"] - now_dt).total_seconds() / 3600.0
    we_h = (dem["window_end"] - now_dt).total_seconds() / 3600.0
    first = max(0.0, ws_h)
    if dem.get("kind") == "extra" and dem.get("extra_from_h"):
        first = max(first, float(dem["extra_from_h"]))   # not before the top sensor is below the threshold
    if first >= H or first >= we_h:
        return out
    cands = []
    s = first
    while s < H:
        rate = rate_at(st, t_at(s))
        # 0.34.0: heat at the start, from the learned cooling of the load sensor
        heat = heat_needed(st, predict(st, "load", load_temp, now, s)) if load_temp is not None else dem["heat_kwh"]
        dur = float(np.clip(heat / rate, *DUR_RANGE_H))
        if s > first and s + dur > we_h + 1e-6:
            break
        occ = occupancy(s, dur, H)
        cands.append({"start_h": round(s, 4), "duration_h": round(dur, 3), "occ": occ,
                      "el_kwh": el_of(occ, rate), "heat_kwh": round(heat, 3)})
        if s + dur >= we_h - 1e-6:                  # no later start fits: this one is the last
            break
        s += 1.0
    out["candidates"] = cands
    return out


def candidate_cost(cand: Dict[str, Any], prices: Sequence[float], surplus: Sequence[float],
                   feed_in: float) -> float:
    """Electricity cost of a charge [€]; PV surplus of the occupied time counts at the feed-in tariff."""
    cost = 0.0
    for k, el in enumerate(cand["el_kwh"]):
        if el <= 0 or k >= len(prices):
            continue
        pv = min(el, max(0.0, float(surplus[k] if k < len(surplus) else 0.0)) * cand["occ"][k])
        cost += float(prices[k]) * (el - pv) + feed_in * pv
    return cost


def cheapest(prep: Dict[str, Any], prices: Sequence[Optional[float]], surplus: Sequence[float]) -> Optional[int]:
    cands = prep.get("candidates") or []
    if not cands:
        return None
    known = [float(p) for p in prices if p is not None]
    fill = float(np.mean(known)) if known else 0.30
    pr = [float(p) if p is not None else fill for p in prices]
    costs = [candidate_cost(c, pr, surplus, float(config.FEED_IN_TARIFF_EUR_KWH)) for c in cands]
    return int(np.argmin(costs))


def precharge_k(start_h: Optional[float], duration_h: float, power_kw: float, cs: float) -> float:
    """Screed target raise for controller C before a planned charge [K]."""
    if start_h is None or start_h <= 0 or start_h > PRECHARGE_LEAD_H or cs <= 0:
        return 0.0
    return float(min(PRECHARGE_MAX_K, max(0.0, duration_h * max(0.0, power_kw)) / cs))


# -- go output ------------------------------------------------------------------------------
def go_step(st: Dict[str, Any], now: float, dhw_on: bool, start_now: bool, dem: Dict[str, Any],
            allowed: bool) -> Optional[str]:
    """Advance the go output; returns an event ("go", "done", "no_demand") or None."""
    g = st.get("go")
    if g:
        if dhw_on:
            g["seen_on"] = True
        if g.get("seen_on") and not dhw_on:
            st["go"] = None
            return "done"
        if not g.get("seen_on") and now - float(g["since"]) >= float(config.DHW_GO_MINUTES) * 60.0:
            st["go"] = None
            ds = day_state(st, g.get("day") or _local(now).date().isoformat())
            ds["extra_done" if g.get("kind") == "extra" else "mandatory_done"] = True
            LOGGER.info("DHW go ended after %s min without a charge – no demand (%s)", config.DHW_GO_MINUTES,
                        g.get("kind"))
            return "no_demand"
        return None
    if start_now and allowed and not dhw_on and dem.get("kind"):
        st["go"] = {"since": now, "kind": dem["kind"], "day": dem["day"], "seen_on": False}
        LOGGER.info("DHW go: %s charge, %.2f kWh", dem["kind"], dem["heat_kwh"])
        return "go"
    return None


def go_value(on: bool) -> str:
    on_v, off_v = FORMATS.get(str(config.DHW_GO_FORMAT), FORMATS["on_off"])
    return on_v if on else off_v
