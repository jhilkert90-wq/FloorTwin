"""When to cool (0.139.0, under trial, ``cooling_plan_enabled``): the latest good start for a long run.

Underfloor cooling is slow and weak: the compressor cools at its smallest stage, and the heat pump stops by itself as
soon as the supply reaches its lower limit (17 or 18 °C).  So the start has to come before the room is too warm, and the
screed must be warm enough for a long run.

* **Need:** the room forecast without cooling (weather, sun, daily pattern, unexplained heat) passes target + band
  within ``NEED_H``.
* **Start:** every full hour of the next day is tried.  The latest one that costs (nearly) no more hours above the band
  than the best one wins: the forecast of a later hour is better, and a run that is not needed is not made.
* **Warm screed:** a start needs a return of limit + spread + ``cooling_start_reserve_k``.  Replayed over June to August
  2026 this reserve decides between long runs and cycling.
* **Run:** the forecast ends it, not the room of now: as soon as the cold that is stored already keeps the room below the
  band for ``NEED_H``.  ``cooling_precool_k`` below the target is only a guard (looking ``COMFORT_H`` ahead, the screed
  goes on cooling).
* **Certainty:** start and end use the forecast plus what it may be off, so that the room stays below the band with
  ``cooling_certainty_pct``.  The error is learned (:func:`learn_error`).  Replay of June to August 2026 with an error of
  0.3 K after a day: 12 % of the time above the band with 80 %, 18 % with 50 %.
* **Supply limit:** the larger of ``cooling_clamp_min_abs`` and dew point + ``cooling_dew_point_reserve_k``.
* **Outdoor temperature** (``cooling_min_outdoor_c``): most heat pumps cool only above a certain one.  The forecast counts no
  cooling below it, so a hot day after a cool night is prepared for on the day before or in the morning.  A run that goes
  on below it is not stopped: the heat pump decides that itself.
* **Battery** (``cooling_battery_enabled``): cooling needs PV that is left over, or a battery above
  ``cooling_battery_min_soc``.  The state of charge is carried through the forecast (PV, household, the cooling itself),
  so a battery that will be empty in the night moves the start to the evening before or to the sun of the next day.  A
  room that gets ``HOT_K`` warmer than the band is cooled all the same.

Cooling power, spread and electricity of the smallest stage are learned from the heat pump's own runs (:func:`learn`).
This module only computes; :mod:`floortwin.cooldrive` turns the answer into a supply setpoint.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from datetime import datetime
from statistics import NormalDist
from typing import Any, Dict, Optional

import numpy as np

from . import config
from . import model as tn
from .observer import num, rnd

HORIZON_H = 36                  # looked at
START_H = 24                    # starts tried within
NEED_H = 24                     # a room too warm within this asks for cooling
COMFORT_H = 6                   # how far a run looks ahead for a room that gets too cold
MIN_PAUSE_H = 1.0               # between two runs of the forecast
HOT_K = 0.3                     # above the band by this much: cool also with a cold screed or an empty battery
TOL_KH = 0.1                    # this many K·h above the band are no reason for an earlier start
RESTART_K = 0.05                # room this far above the lower end before a start
START_BATTERY_H = 2.0           # a start from the battery needs this many hours of cooling above its lower limit
LEARN_AFTER_MIN = 30.0          # a run counts for learning from then on (the start runs at a higher stage)
LEARN_TAU_H = 12.0              # memory in hours of cooling
DEFAULT_EER = 5.0               # until the electricity is learned
DEW_HOLD_S = 3 * 3600.0         # a missing dew point sensor: its last value holds this long
ROOM_HOLD_S = 3 * 3600.0        # ... and so does the room temperature
HVAC_HOLD_S = 6 * 3600.0        # the demand for cooling counts this long without a new one
RUNNING_KW = 0.3                # cold into the floor above this = the heat pump cools
WARM_C = 10.0                   # outside the cooling mode: below it, cold from the floor is a defrost
ERROR_K = 0.3                   # the forecast after 24 h is off by this much (one sigma) until it is learned
ERROR_PRIOR_H, ERROR_MEMORY_H = 48.0, 336.0      # weight of ERROR_K and memory, in hourly forecasts
ERROR_MAX_K = 1.0               # of one forecast: guests, a fire or an open window are not the forecast's error
K_DEW, K_ROOM = "dew", "room"


@dataclass
class Plant:
    """The heat pump at its smallest cooling stage."""
    kw: float                   # cold into the floor
    spread: float               # return − supply
    el_kw: float
    offset: float = 0.0         # measured supply − model supply
    learned_h: float = 0.0


@dataclass
class Battery:
    """Electricity of the house over the horizon, per step."""
    kwh: float                  # in the battery now
    capacity: float
    reserve: float              # kWh that stay for the house
    net_kw: np.ndarray = field(default_factory=lambda: np.zeros(0))      # PV − household without the heat pump
    charge_max: float = float("inf")


def state(root: Dict[str, Any]) -> Dict[str, Any]:
    """This function's part of the stored state; damaged pieces begin anew."""
    st = root.get("cooling")
    if not isinstance(st, dict):
        st = root["cooling"] = {}
    for key, needed in (("plant", ("h",)), (K_DEW, ("v", "t")), (K_ROOM, ("v", "t")), ("run", ("since", "t")), ("drive", ()), ("error", ("k", "n", "t"))):
        part = st.get(key)
        if key in st and not (isinstance(part, dict) and all(num(part.get(k)) is not None for k in needed)):
            del st[key]
    log = (st.get("drive") or {}).get("log")
    if log is not None and not (isinstance(log, list) and all(isinstance(e, dict) and num(e.get("t")) is not None for e in log)):
        st["drive"].pop("log")
    waiting = (st.get("error") or {}).get("open")
    if waiting is not None and not (isinstance(waiting, list) and all(isinstance(e, list) and len(e) == 4 and all(num(v) is not None for v in e) for e in waiting)):
        st["error"].pop("open")
    return st


# ---------------------------------------------------------------------------- the heat pump's smallest stage
def plant(st: Dict[str, Any], p: tn.TwoNodeParams) -> Plant:
    got = st.get("plant") or {}
    kw = num(got.get("kw")) or max(0.1, float(config.COOLING_MIN_POWER_KW))
    return Plant(kw=kw, spread=num(got.get("spread")) or (kw / p.kw if p.kw > 0 else 2.5),
                 el_kw=num(got.get("el_kw")) or kw / DEFAULT_EER, offset=num(got.get("offset")) or 0.0,
                 learned_h=float(num(got.get("h")) or 0.0))


def learn(st: Dict[str, Any], now: float, p: tn.TwoNodeParams, m: Any, screed: Optional[float], el_kw: Optional[float],
          cooling: bool) -> None:
    """Power, spread and electricity while the floor is cooled, and how far the model's supply is off."""
    run = st.get("run")
    if not cooling:
        st["run"] = None
        return
    if not run or not 0.0 <= now - run["t"] <= 1800.0:
        st["run"] = {"since": now, "t": now}
        return
    dt_h, run["t"] = (now - run["t"]) / 3600.0, now
    if now - run["since"] < LEARN_AFTER_MIN * 60.0 or screed is None:
        return
    spread, kw = m.inlet - m.outlet, -float(m.power_kw)
    got = st.setdefault("plant", {"h": 0.0})
    a = max(1.0 - math.exp(-dt_h / LEARN_TAU_H), dt_h / (float(got["h"]) + dt_h))      # plain mean first, then a fading one
    for key, v, low, high in (("kw", kw, 0.3, 30.0), ("spread", spread, 0.3, 15.0), ("el_kw", el_kw, 0.05, 15.0),
                              ("offset", m.outlet - (screed - kw / p.kw) if p.kw > 0 else None, -5.0, 5.0)):
        if v is not None and low <= v <= high:                   # a sensor's spike is not learned
            old = num(got.get(key))
            got[key] = round(v if old is None else old + a * (v - old), 4)
    got["h"] = round(float(got["h"]) + dt_h, 3)


def signed_kw(st: Dict[str, Any], m: Any, hz: Optional[float]) -> Optional[float]:
    """Heat into the floor in cooling mode, cold negative.  Some heat pumps report the cold as a positive number or as 0."""
    kw = m.power_kw
    if m.dhw or m.outlet is None or m.inlet is None or m.outlet - m.inlet > -0.5:
        return kw
    if kw is not None and abs(kw) >= RUNNING_KW:
        st["unsigned"] = kw > 0.0
        return -abs(kw)
    if hz is not None and hz <= 5.0 or m.outlet - m.inlet > -1.0:
        return kw
    flow = m.flow_lpm if m.flow_lpm and m.flow_lpm > 0.5 else float(config.TWO_NODE_FLOW_LPM)
    st["unsigned"] = True
    return flow * tn.kj_per_l_k() / 60.0 * (m.outlet - m.inlet)


def wanted(mode: str, raw: Any, hvac: Dict[str, Any], st: Dict[str, Any], now: float, m: Any) -> bool:
    """FloorTwin decides itself that it is time to cool.

    Only when ``heating_control_entity`` is a sensor: it tells what the heat pump does now ("off" or still "heat" in a
    pause), not what it shall do.  A thermostat or a switch of the owner is an order and is never overruled.  Cooling
    lasts while the demand (:mod:`floortwin.hvacdemand`) is ``cool`` and until a run is over.  Heat into the floor is heating."""
    if mode == "cooling" or raw is None or not str(config.HEATING_CONTROL_ENTITY).startswith("sensor."):
        return False
    if not m.dhw and m.power_kw is not None and m.power_kw >= RUNNING_KW and (m.outlet is None or m.inlet is None or m.outlet > m.inlet):
        return False
    last = num(hvac.get("t"))
    fresh = last is not None and 0.0 <= now - last <= HVAC_HOLD_S
    return (fresh and hvac.get("demand") == "cool") or bool((st.get("drive") or {}).get("on"))


# ---------------------------------------------------------------------------- how far the forecast is off
def learn_error(st: Dict[str, Any], now: float, p: tn.TwoNodeParams, kw: Optional[float], room: Optional[float], passive_24h: float) -> float:
    """Sigma of the room forecast after 24 h [K].

    Once an hour the forecast without cooling is kept.  The cold (or heat) that really came is carried along with the same
    house model, so that after a day only the error of house and weather is left.  ``room`` None: do not judge now (airing);
    ``kw`` None: the heat is not known, the open forecasts are worthless."""
    got = st.setdefault("error", {"k": ERROR_K, "n": 0.0, "t": float(now)})
    gap, got["t"] = now - got["t"], float(now)
    waiting = got.get("open") or []
    if kw is None or not 0.0 <= gap <= 1800.0:
        waiting = []
    a, b = _step_matrix(p)
    keep = []
    for made, goal, x0, x1 in waiting:
        x = np.array([x0, x1])
        for _ in range(3):                                       # a cycle is not always 10 minutes
            f = gap / 3600.0 / tn.STEP_H / 3.0
            x = x + f * (a @ x - x)
            x[1] += f * b * float(kw)
        if now - made < 24 * 3600.0:
            keep.append([made, goal, round(float(x[0]), 5), round(float(x[1]), 5)])
        elif room is not None:
            off = max(-ERROR_MAX_K, min(ERROR_MAX_K, room - goal - float(x[0])))
            n = min(float(got["n"]), ERROR_MEMORY_H)
            got["k"] = round(math.sqrt(((n + ERROR_PRIOR_H) * got["k"] ** 2 + off ** 2) / (n + ERROR_PRIOR_H + 1.0)), 4)
            got["n"] = round(n + 1.0, 1)
    if kw is not None and room is not None and (not keep or now - keep[-1][0] >= 3600.0 - 60.0):
        keep.append([float(now), round(float(passive_24h), 4), 0.0, 0.0])
    got["open"] = keep
    return float(got["k"])


def spare_k(error_k: float, n: int) -> np.ndarray:
    """What is added to the forecast per step so that it holds with ``cooling_certainty_pct``; grows with the root of time."""
    share = max(50.0, min(99.0, float(config.COOLING_CERTAINTY_PCT))) / 100.0
    ahead = np.minimum(np.arange(1, n + 1) * tn.STEP_H / 24.0, 1.0)
    return NormalDist().inv_cdf(share) * max(0.0, error_k) * np.sqrt(ahead)


# ---------------------------------------------------------------------------- the supply limit
def supply_limit(st: Dict[str, Any], now: float, dew: Optional[float]) -> Dict[str, Any]:
    """{"limit", "dew", "by", "missing"}: what the supply must stay above.  ``missing``: no dew point for too long."""
    low = float(config.COOLING_CLAMP_MIN_ABS)
    if not str(config.COOLING_DEW_POINT_ENTITY or "").strip():
        st.pop(K_DEW, None)
        return {"limit": low, "dew": None, "by": "heat_pump", "missing": False}
    last = st.get(K_DEW) or {}
    if dew is not None and -20.0 <= dew <= 35.0:
        st[K_DEW] = last = {"v": float(dew), "t": float(now)}
    if not last or not 0.0 <= now - last["t"] <= DEW_HOLD_S:
        return {"limit": low, "dew": None, "by": "dew_point", "missing": True}
    wet = last["v"] + float(config.COOLING_DEW_POINT_RESERVE_K)
    return {"limit": max(low, wet), "dew": last["v"], "by": "dew_point" if wet > low else "heat_pump", "missing": False}


def room_now(st: Dict[str, Any], now: float, room: Optional[float]) -> Optional[float]:
    """The measured room, for a while its last value."""
    if room is not None:
        st[K_ROOM] = {"v": float(room), "t": float(now)}
        return float(room)
    last = st.get(K_ROOM) or {}
    return last["v"] if last and 0.0 <= now - last["t"] <= ROOM_HOLD_S else None


def battery(states: Dict[str, Any], state: Dict[str, Any], now: datetime, pv_now_kw: float) -> Optional[Battery]:
    """PV, household and state of charge over the horizon; None without a battery or its state of charge."""
    from . import household, storage
    room = household.battery_room_kwh(states)
    if room is None:
        return None
    cap = float(config.BATTERY_CAPACITY_KWH)
    pv = storage.hourly_pv_kw(states, now, HORIZON_H, pv_now_kw)
    house = household.hourly_kw(state, now, HORIZON_H)
    rate = float(config.BATTERY_CHARGE_MAX_KW or 0.0)
    per_h = int(round(1.0 / tn.STEP_H))
    return Battery(kwh=cap - room, capacity=cap, reserve=cap * float(config.COOLING_BATTERY_MIN_SOC) / 100.0,
                   net_kw=np.repeat(np.array(pv) - np.array(house), per_h), charge_max=rate if rate > 0.0 else float("inf"))


# ---------------------------------------------------------------------------- the forecast with cooling
def _step_matrix(p: tn.TwoNodeParams):
    h = tn.STEP_H
    a = np.array([[1.0 - h * (1.0 / p.r + p.u) / p.cr, h / p.r / p.cr], [h / p.r / p.cs, 1.0 - h / p.r / p.cs]])
    return a, h / p.cs


def passive(p: tn.TwoNodeParams, room: float, screed: float, ta: np.ndarray, gain: np.ndarray, valve: Any = None):
    """Room and screed without cooling, the values of now first."""
    tr, ts = tn.simulate(p, room, screed, ta, gain, power=np.zeros(len(ta)), valve=valve)
    return np.concatenate([[room], tr]), np.concatenate([[screed], ts])


def courses(p: tn.TwoNodeParams, rooms: np.ndarray, screeds: np.ndarray, starts: np.ndarray, pl: Plant, limit: float,
            lower: float, upper: float, running: bool = False, bat: Optional[Battery] = None,
            spare: Optional[np.ndarray] = None, able: Optional[np.ndarray] = None) -> Dict[str, np.ndarray]:
    """Simulate one course per start step: the model is linear, so the cold is added to the passive forecast."""
    ad, bd = _step_matrix(p)
    n, s = len(rooms) - 1, len(starts)
    per_h = int(round(1.0 / tn.STEP_H))
    ahead = np.empty((NEED_H * per_h, 2))                       # what the cold of now still does to the room later
    row = np.array([1.0, 0.0])
    for j in range(len(ahead)):
        row = row @ ad
        ahead[j] = row
    x = np.zeros((2, s))
    run = np.full(s, bool(running))
    stopped = np.full(s, -10 ** 6)
    first = np.where(run, 0, -1)
    end, why = np.full(s, -1), np.zeros(s, dtype=int)           # of the first run, see WHY
    kwh = np.full(s, bat.kwh if bat else 0.0)
    room, ran, soc = np.empty((n, s)), np.zeros((n, s), dtype=bool), np.full((n, s), np.nan)
    begun = np.zeros(s, dtype=int)
    reserve = float(config.COOLING_START_RESERVE_K)
    able = np.ones(n, dtype=bool) if able is None else able      # warm enough outside for the heat pump
    spare = np.zeros(n) if spare is None else spare             # what the forecast may be off, per hour ahead
    for i in range(n):
        tr, ts = rooms[i] + x[0], screeds[i] + x[1]
        supply = ts - pl.kw / p.kw + pl.offset
        fut = rooms[i + 1:i + 1 + len(ahead), None] + ahead[:n - i] @ x
        coldest = np.minimum(tr, fut[:COMFORT_H * per_h].min(axis=0))
        hot = tr > upper + HOT_K
        powered = np.ones(s, dtype=bool)
        if bat:
            net = float(bat.net_kw[i])
            left = kwh - bat.reserve
            powered = (net >= pl.el_kw) | (left > np.where(run, 0.0, pl.el_kw * START_BATTERY_H)) | hot
        peak = (fut + spare[i:i + len(fut), None]).max(axis=0)   # with the cold that is stored already
        # a run ends ...
        stop = np.select([run & (supply <= limit) & (i > 0 or not running), run & (peak <= upper), run & ~powered,
                          run & (coldest < lower), run & (i > 0) & ~able[i]], [1, 2, 3, 4, 5], 0)
        ends = stop > 0
        new = ends & (end < 0)
        end[new], why[new] = i, stop[new]
        run &= ~ends
        stopped[ends] = i
        # ... and begins
        warm = (supply >= limit + reserve) | (hot & (supply > limit + 0.3))
        go = (~run & ~ends & able[i] & (i >= starts) & warm & powered & (coldest >= lower + RESTART_K)
              & (i - stopped >= MIN_PAUSE_H * per_h) & (peak > upper))
        run |= go
        begun += go
        first[go & (first < 0)] = i
        ran[i] = run
        if bat:
            flow = np.minimum(net - pl.el_kw * run, bat.charge_max)
            kwh = np.clip(kwh + flow * tn.STEP_H, 0.0, bat.capacity)
            soc[i] = 100.0 * kwh / bat.capacity
        x = ad @ x
        x[1] -= bd * pl.kw * run
        room[i] = rooms[i + 1] + x[0]
    over = np.clip(room + spare[:, None] - upper, 0.0, None).sum(axis=0) * tn.STEP_H
    return {"room": room, "ran": ran, "over": over, "first": first, "end": end, "why": why, "soc": soc, "starts": begun}


WHY = {0: None, 1: "supply_limit", 2: "cool_enough", 3: "battery", 4: "lowest_room", 5: "outdoor"}


def choose(p: tn.TwoNodeParams, rooms: np.ndarray, screeds: np.ndarray, pl: Plant, limit: float, target: float,
           running: bool = False, bat: Optional[Battery] = None, error_k: float = 0.0,
           ta: Optional[np.ndarray] = None) -> Dict[str, Any]:
    """The plan from a passive forecast, ``ta``: outdoor temperature per step.  ``action``: none | wait | start | run | stop."""
    upper, lower = target + float(config.COOLING_COMFORT_BAND_K), target - float(config.COOLING_PRECOOL_K)
    per_h = int(round(1.0 / tn.STEP_H))
    n = len(rooms) - 1
    peak = int(rooms[1:].argmax())
    spare = spare_k(error_k, n)
    out: Dict[str, Any] = {
        "need": bool((rooms[1:] + spare)[:NEED_H * per_h].max() > upper), "peak_passive": rnd(rooms[1 + peak], 2), "peak_passive_h": rnd((peak + 1) * tn.STEP_H, 1),
        "upper": rnd(upper, 2), "spare_k": rnd(spare[min(n, 24 * per_h) - 1], 2), "lower": rnd(lower, 2), "start_in_h": None, "run_h": None, "peak_planned": rnd(rooms[1:].max(), 2)}
    if not running and not out["need"]:
        return dict(out, action="none")
    starts = np.zeros(1, dtype=int) if running else np.arange(0, min(START_H * per_h, n), per_h)
    able = None if ta is None else np.asarray(ta[:n], dtype=float) >= float(config.COOLING_MIN_OUTDOOR_C)
    c = courses(p, rooms, screeds, starts, pl, limit, lower, upper, running, bat, spare, able)
    ok = np.flatnonzero((c["over"] <= c["over"].min() + TOL_KH) & (c["first"] >= 0))
    if not ok.size:                                             # no start possible: screed too cold or no electricity
        return dict(out, action="wait", blocked=True, cold_outside=bool(able is not None and not able.any()), over_kh=rnd(c["over"].min(), 1))
    k = int(ok[-1])
    first, end = int(c["first"][k]), int(c["end"][k])
    out.update(start_in_h=rnd(first * tn.STEP_H, 1), run_h=rnd(((end if end >= 0 else n) - first) * tn.STEP_H, 1),
               ends_by=WHY[int(c["why"][k])], peak_planned=rnd(c["room"][:, k].max(), 2), over_kh=rnd(c["over"][k], 1),
               over_now_kh=rnd(c["over"][0], 1), starts=int(c["starts"][k]) + int(running),
               earliest_in_h=rnd(int(c["first"][0]) * tn.STEP_H, 1) if c["first"][0] >= 0 else None,
               cooling_h=rnd(c["ran"][:, k].sum() * tn.STEP_H, 1),
               room_path=[rnd(v, 2) for v in c["room"][per_h - 1::per_h, k]],
               cool_path=[rnd(v, 2) for v in c["ran"][:n // per_h * per_h, k].reshape(-1, per_h).mean(axis=1)])
    if bat:
        out["soc_path"] = [rnd(v, 0) for v in c["soc"][per_h - 1::per_h, k]]
        out["soc_start"], out["soc_earliest"] = (rnd(100.0 * bat.kwh / bat.capacity if i <= 0 else float(c["soc"][i - 1, j]), 0)
                                                 for i, j in ((first, k), (int(c["first"][0]), 0)))
        out["soc_lowest"] = rnd(float(c["soc"][:, k].min()), 0)
    if running:
        out["action"] = "stop" if end == 0 else "run"
    else:
        out["action"] = "start" if first == 0 else "wait"
    return out
