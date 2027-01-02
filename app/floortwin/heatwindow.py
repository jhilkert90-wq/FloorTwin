"""Calm control per heating window (``hp_freq_limit_window``, 0.115.0, under trial).

In frost the heat pump heats in *windows* from one defrost to the next.  Right after a defrost it gives
more heat at the same frequency than just before the next one, and the defrost takes heat back.  The
usual limit follows all of that with a new frequency every few minutes.  This module looks at the whole
window instead (owner's idea, 2026-12-27):

* **one frequency per window** – the one whose mean heat over the expected window covers the planned
  net heat, the loss of the next defrost and what the last window left over (:func:`plan`);
* **an account** (:func:`minute`) – planned minus measured heat, minute by minute, defrost included.  The
  frequency changes only when more than ``hp_freq_limit_window_budget_kwh`` would be missing (or too much) at the end;
* **carry over** – the rest goes to the next window, once: a rest that was carried in and is still there
  is dropped, because the storage plan knows the delivered heat too and corrects the remainder.  With
  ``hp_freq_limit_window_carry_all`` (0.143.0, under trial) missing heat goes on whole until it was delivered;
* **with and without a defrost** (0.126.0) – the loss counts by the share of similar windows that ended with a
  defrost, in full once the heat pump's countdown runs; a window without one still says how long it can last;
* **learning per situation** (:func:`expect`) – every finished window is kept with outdoor temperature,
  humidity and frequency: how long it lasted, how much heat came compared with the compressor profile
  and what the defrost cost.  The next similar window starts with the frequency that would have fitted.

With ``hp_freq_limit_window_adapt`` (0.144.0, under trial) the expected length also follows the last windows and how the
window began (:func:`length_factor`), and the rest is planned down to the defrost the heat pump counts down to.

A window that lasts longer than expected is planned on for ``MIN_REST_MIN`` minutes again and again.
The account and the learning also run while the option is off, so that both ways can be compared.

Pure functions on ``state["freqlimit"]["window"]``; :mod:`floortwin.cycle` calls them.
"""

from __future__ import annotations

import math
from datetime import datetime
from typing import Any, Callable, Dict, List, Optional, Tuple

import numpy as np

from . import config

BUDGET_RANGE = (0.1, 1.0)   # below: less than one Hz; above: more than CARRY_MAX_KWH takes to the next window
MIN_REST_MIN = 30.0         # plan at least this far ahead, also in a window longer than expected
MAX_REST_MIN = 180.0        # ... and at most this far
MILD_REST_MIN = 60.0        # above FROST_C there are no defrosts: a rolling hour
FROST_C = 7.0               # = dfprofile.FROST_MAX_C
CARRY_MAX_KWH = 1.0         # carried to the next window at most
CARRY_ALL_MAX_KWH = 10.0    # 0.143.0, ``hp_freq_limit_window_carry_all``: only a guard against a sensor that fails
PARK_MAX_H = 3.0            # ... and through hot water it waits at most this long
# 0.144.0, ``hp_freq_limit_window_adapt``: the length follows what the last windows did (log of real / learned length)
TREND_HALF_H, TREND_MAX_H, TREND_PRIOR, TREND_MAX = 4.0, 12.0, 2.0, 0.5      # the last windows, e.g. in snow
BEGAN_PRIOR, BEGAN_MAX = 1.0, 1.2                                            # windows after hot water or a pause
SURE_REST_MIN = 15.0        # the heat pump's countdown runs: the rest is planned down to this
RAISE_ADAPT_KW = 2.3        # ... and may be caught up with this much above the planned heat (else RAISE_MAX_KW)
CORRECT_MAX_KWH = 1.5       # corrected at most (on top of the expected loss)
RAISE_MAX_KW = 1.6          # the window's mean is at most this much above the planned heat ...
LOWER_MIN_SHARE = 0.6       # ... and at least this share of it
DEFAULT_MINUTES = 75.0      # before anything is learned (NIBE: the usual timer)
DEFAULT_LOST_MIN = 20.0     # defrost and recovery ...
DEFAULT_LOST_HEAT = 0.3     # ... and the heat that arrives meanwhile (the recovery pays most of it back)
KEEP = 300                  # windows kept
HALF_LIFE_D = 45.0
NEAR_K, NEAR_RH, NEAR_HZ = 1.5, 4.0, 8.0      # a similar window: distance that counts 1/e
COUNTDOWN_AHEAD_MIN = 45.0  # no countdown yet: the defrost is at least this far away (start value of the countdown at most)
LOOSE_LEARN_MIN = 10.0      # a window with more minutes above the limit teaches no length
PRIOR_WEIGHT = 0.5          # weight of the start value: one similar window already counts double
FACTOR_RANGE = (0.8, 1.2)
MIN_LEARN_MIN = 10.0        # shorter windows teach nothing
FACTOR_MIN = 15.0           # heating minutes the heat factor needs
FACTOR_PRIOR_MIN = 30.0     # in the window: the learned factor counts as this many minutes
MAX_GAP_MIN = 5.0           # minutes without a tick (restart): not counted
MIN_LOST_MIN = 5.0          # 0.121.0: a shorter defrost was not seen whole and teaches no loss
PART_SETTLE_MIN = 5.0       # 0.122.0: the compressor follows a new limit; these minutes say nothing about its frequency
PARTS_MAX = 12              # parts kept per window, the rest counts to the last one
UNSEEN_MIN = 15.0           # 0.133.1: a longer time without a tick can hide a whole defrost: the window's length is unknown
NET_PRIOR = 3.0             # 0.131.0: the defrost profile counts as this many windows in :func:`net_kw`
HISTORY_WEIGHT = 2.0        # the defrost history (no humidity) counts at most as this many windows


def budget_kwh() -> float:
    """Change the frequency only for more than this at the end of the window (0.5 kWh are about 0.015 K)."""
    return float(np.clip(config.HP_FREQ_LIMIT_WINDOW_BUDGET_KWH, *BUDGET_RANGE))


def enabled() -> bool:
    """Switched on and the sensors it needs are configured."""
    return bool(config.HP_FREQ_LIMIT_WINDOW and measured())


def carry_all() -> bool:
    """0.143.0 (``hp_freq_limit_window_carry_all``): missing heat stays in the account until it was delivered."""
    return bool(config.HP_FREQ_LIMIT_WINDOW_CARRY_ALL and enabled())


def adaptive() -> bool:
    """0.144.0 (``hp_freq_limit_window_adapt``): the expected length follows the last windows and how the window began."""
    return bool(config.HP_FREQ_LIMIT_WINDOW_ADAPT and enabled())


def measured() -> bool:
    return bool(config.THERMAL_POWER_ENTITY and config.HP_COMPRESSOR_FREQUENCY_ENTITY)


def _store(st: Dict[str, Any]) -> Dict[str, Any]:
    return st.setdefault("window", {})


def windows(st: Dict[str, Any]) -> List[Dict[str, Any]]:
    """The finished windows, oldest first."""
    return [r for r in ((st or {}).get("window") or {}).get("log") or [] if isinstance(r, dict)]


# ---------------------------------------------------------------------------
# Learning: what a similar window did
# ---------------------------------------------------------------------------
def _weight(r: Dict[str, Any], temp: float, rh: Optional[float], hz: float, now: float) -> float:
    d = abs(float(r["temp"]) - temp) / NEAR_K + abs(float(r["hz"]) - hz) / NEAR_HZ
    if rh is not None and r.get("rh") is not None:
        d += abs(float(r["rh"]) - rh) / NEAR_RH
    return math.exp(-d) * 0.5 ** (max(0.0, now - float(r["end"])) / 86400.0 / HALF_LIFE_D)


def history_minutes(events: List[Dict[str, Any]]) -> List[Tuple[float, float, float]]:
    """(outdoor, frequency, minutes) of the windows in the defrost history (``dfprofile`` events)."""
    out, prev_end = [], None
    for e in events or []:
        try:
            at = datetime.fromisoformat(str(e["t"])).timestamp()
            if prev_end is not None and e.get("at") is not None and e.get("f"):
                m = (at - prev_end) / 60.0
                if 15.0 <= m <= 240.0:                      # longer: a pause lies in between
                    out.append((float(e["at"]), float(e["f"]), m))
            prev_end = at + 60.0 * float(e["dur_min"])
        except (KeyError, TypeError, ValueError):
            prev_end = None
    return out


def _wmedian(pairs: List[Tuple[float, float]]) -> float:
    pairs = sorted(pairs)
    half, acc = sum(w for _, w in pairs) / 2.0, 0.0
    for v, w in pairs:
        acc += w
        if acc >= half:
            return v
    return pairs[-1][0]


def _median_length(rows: List[Tuple[float, float, bool]]) -> float:
    """The length half of the windows reach, from (minutes, weight, ended by a defrost).  A window that ended without
    one (or began with old ice) lasted *at least* that long (0.126.0): it counts until then, not as a short window."""
    left, share = sum(w for _, w, _ in rows), 1.0
    last = 0.0
    for m, w, defrost in sorted(rows, key=lambda r: (r[0], not r[2])):
        if defrost:
            share *= 1.0 - w / left
            last = m
            if share <= 0.5 + 1e-9:
                return m
        left -= w
        if left <= 1e-9:
            break
    longer = [(m, w) for m, w, _ in rows if m > last]        # most of them never saw a defrost
    return _wmedian(longer) if longer else last


def expect(st: Dict[str, Any], now: float, temp: float, rh: Optional[float], hz: float,
           history: Optional[List[Tuple[float, float, float]]] = None) -> Dict[str, float]:
    """What a window at this outdoor temperature, humidity and frequency is expected to do:
    ``minutes``, ``factor`` (heat / compressor profile), ``lost_min`` and ``lost_heat`` (defrost and
    recovery), ``defrost`` (0.126.0: share of the windows that ended with a defrost, the others ended with a pause or
    hot water and lost nothing) and ``similar`` (weight of the similar windows it rests on)."""
    rows = [(r, _weight(r, temp, rh, hz, now)) for r in windows(st)]
    rows = [(r, w) for r, w in rows if w > 0.02]

    def mean(key: str, prior: float) -> float:
        p = [(float(r[key]), w) for r, w in rows if r.get(key) is not None
             and (key == "factor" or float(r.get("lost_min") or 0.0) >= MIN_LOST_MIN)]
        return (prior * PRIOR_WEIGHT + sum(v * w for v, w in p)) / (PRIOR_WEIGHT + sum(w for _, w in p))

    length = [(float(r["minutes"]), w, bool(r.get("full"))) for r, w in rows
              if float(r.get("loose_min") or 0.0) < LOOSE_LEARN_MIN]
    old = [(m, math.exp(-abs(t - temp) / NEAR_K - abs(f - hz) / NEAR_HZ)) for t, f, m in history or []]
    old = [(m, w) for m, w in old if w > 0.05]
    total = sum(w for _, w in old)
    if total > 0:
        length += [(m, w * min(1.0, HISTORY_WEIGHT / total), True) for m, w in old]
    if not any(defrost for _, _, defrost in length):
        length.append((DEFAULT_MINUTES, PRIOR_WEIGHT, True))
    paid = sum(w for r, w in rows if r.get("ended_by") == "defrost")
    return {"minutes": _median_length(length), "defrost": (PRIOR_WEIGHT + paid) / (PRIOR_WEIGHT + sum(w for _, w in rows)), "factor": float(np.clip(mean("factor", 1.0), *FACTOR_RANGE)),
            "lost_min": mean("lost_min", DEFAULT_LOST_MIN), "lost_heat": mean("lost_heat", DEFAULT_LOST_HEAT),
            "similar": round(sum(w for _, w in rows), 1)}


def _began(st: Dict[str, Any]) -> List[Tuple[Dict[str, Any], str]]:
    """The finished windows with what came before each: a defrost, hot water or a pause (older records: from the one before)."""
    out, last = [], "pause"
    for r in windows(st):
        out.append((r, "defrost" if r.get("full") else str(r.get("began") or last)))
        last = str(r.get("ended_by") or "pause")
    return out


def _deviation(r: Dict[str, Any], limit: float) -> Optional[float]:
    """log(real / learned length) of a window; None when it says nothing.  One without a defrost lasted *at least* that long."""
    learned = r.get("learned_min") or r.get("expected_min")
    if not learned or float(r.get("minutes") or 0.0) <= 0 or float(r.get("loose_min") or 0.0) >= LOOSE_LEARN_MIN or float(r["temp"]) > FROST_C:
        return None
    d = math.log(float(r["minutes"]) / float(learned))
    return None if r.get("ended_by") != "defrost" and d <= 0 else float(np.clip(d, -limit, limit))


def length_factor(st: Dict[str, Any], now: float, temp: float, began: str) -> Dict[str, float]:
    """How much longer or shorter than learned the window is expected to be (0.144.0): ``trend`` of the last hours, from
    windows between two defrosts, and ``start`` of windows after hot water or a pause, which begin with old ice:
    they are never expected longer for that reason."""
    tw = ts = bw = bs = 0.0
    for r, kind in _began(st):
        if kind == "defrost":
            age = (now - float(r["end"])) / 3600.0
            d = _deviation(r, 10.0) if 0.0 <= age <= TREND_MAX_H else None
            if d is not None:
                w = 0.5 ** (age / TREND_HALF_H) * math.exp(-abs(float(r["temp"]) - temp) / NEAR_K)
                tw, ts = tw + w, ts + w * d
        elif kind == began:
            d = _deviation(r, BEGAN_MAX)
            if d is not None:
                w = 0.5 ** (max(0.0, now - float(r["end"])) / 86400.0 / HALF_LIFE_D) * math.exp(-abs(float(r["temp"]) - temp) / NEAR_K)
                bw, bs = bw + w, bs + w * d
    return {"trend": math.exp(float(np.clip(ts / (tw + TREND_PRIOR), -TREND_MAX, TREND_MAX))), "start": math.exp(min(0.0, bs / (bw + BEGAN_PRIOR)))}


def net_kw(st: Dict[str, Any], now: float, temp: float, hz: float, gross_kw: float, usual_kw: float) -> float:
    """What ``gross_kw`` while running leaves with the defrosts of similar windows (0.131.0, for forecasts).

    ``usual_kw``: the defrost profile's value.  It comes from full defrost cycles only and is too low where many windows
    end without a defrost; it counts as ``NET_PRIOR`` windows."""
    if temp > FROST_C:
        return float(gross_kw)
    e = expect(st, now, temp, None, hz)
    own = (gross_kw * e["minutes"] + 60.0 * e["defrost"] * e["lost_heat"]) / (e["minutes"] + e["defrost"] * e["lost_min"])
    w = e["similar"] / (e["similar"] + NET_PRIOR)
    return float(np.clip(w * own + (1.0 - w) * usual_kw, min(usual_kw, gross_kw), gross_kw))


# ---------------------------------------------------------------------------
# The account, minute by minute
# ---------------------------------------------------------------------------
def _carry(cur: Dict[str, Any]) -> float:
    """What goes to the next window: the rest, without what was carried in and is still there.

    0.143.0, with :func:`carry_all`: missing heat goes on whole.  Too much heat is carried as before."""
    rest, came = float(cur["miss"]), float(cur.get("carry") or 0.0)
    if rest > 0 and carry_all():
        return min(rest, CARRY_ALL_MAX_KWH)
    if rest * came > 0:
        rest = math.copysign(max(0.0, abs(rest) - abs(came)), rest)
    return float(np.clip(rest, -CARRY_MAX_KWH, CARRY_MAX_KWH))


def _parked(w: Dict[str, Any], now: float) -> float:
    """0.143.0: missing heat of a window that hot water or the heat pump itself ended, waiting for the next one."""
    rest = w.get("rest") or {}
    fresh = 0.0 <= now - float(rest.get("at") or 0.0) <= PARK_MAX_H * 3600.0
    return float(rest.get("kwh") or 0.0) if fresh and carry_all() else 0.0


def running(st: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """The window that is still open, like a finished one (``ended_by`` None); None in its first minutes."""
    w = (st or {}).get("window") or {}
    copy = {"cur": dict(w["cur"])} if w.get("cur") else {}
    _finish(copy, float(w.get("t") or 0.0), "")
    return dict(copy["log"][0], ended_by=None) if copy.get("log") else None


def _open(w: Dict[str, Any], start: float, carry: float, full: bool) -> Dict[str, Any]:
    w["cur"] = {"start": float(start), "carry": round(carry, 3), "miss": carry, "full": full, "net": 0.0, "heat": 0.0,
                "min": 0.0, "sf": 0.0, "st": 0.0, "srh": 0.0, "nrh": 0.0, "ctl_heat": 0.0, "ctl_base": 0.0,
                "ctl_min": 0.0, "lost_min": 0.0, "lost_heat": 0.0, "loose_min": 0.0, "changes": 0, "hz": None, "sp_changes": 0, "sp": None, "losing": False}
    return w["cur"]


def _finish(w: Dict[str, Any], now: float, end: str) -> None:
    """Close the running window: kept for the learning and the chart."""
    cur = w.get("cur")
    w["cur"] = None
    w["ended"] = end
    if not cur or cur["min"] < MIN_LEARN_MIN:
        return
    m, loose = cur["min"], float(cur.get("loose_min") or 0.0)
    last = min(float(cur.get("heat_end") or now), float(now))
    unseen = bool(cur.get("unseen") or cur["start"] > last)      # 0.133.1: it lasted at least the minutes that were booked
    start = min(cur["start"], last - 60.0 * m) if unseen else cur["start"]
    r: Dict[str, Any] = {
        "start": round(start), "end": round(last), "ended_by": end,
        "minutes": round(m if unseen else (last - start) / 60.0, 1),
        "full": bool(cur["full"] and end == "defrost" and not unseen), "temp": round(cur["st"] / m, 1),
        "rh": round(cur["srh"] / cur["nrh"]) if cur["nrh"] else None, "hz": round(cur["sf"] / (m - loose), 1) if m - loose >= 1.0 else float(cur["hz"] or 0.0),
        "net_kwh": round(cur["net"], 2), "heat_kwh": round(cur["heat"], 2), "carry_kwh": round(cur["carry"], 2),
        "miss_kwh": round(cur["miss"], 2), "changes": int(cur["changes"]), "sp_changes": int(cur["sp_changes"]), "expected_min": cur.get("expected_min"),
        "used": bool(cur.get("used"))}
    if end == "defrost":                                   # 0.143.0: what of the rest the next window takes over
        r["passed_kwh"] = round(_carry(cur), 2)
    if carry_all():
        r["carry_all"] = True
    if adaptive():
        r["adapt"] = True
    r["began"] = "defrost" if cur["full"] else str(cur.get("began") or "pause")
    if cur.get("learned_min"):
        r["learned_min"] = cur["learned_min"]
    if loose:
        r["loose_min"] = round(loose, 1)
    if cur.get("runon"):
        r.update(runon_kwh=round(cur["runon"], 2), runon_min=round(cur["runon_min"]))
    if cur.get("parts"):
        r["parts"] = _parts(cur)
    if cur["ctl_min"] >= FACTOR_MIN and cur["ctl_base"] > 0:
        r["factor"] = round(float(np.clip(cur["ctl_heat"] / cur["ctl_base"], *FACTOR_RANGE)), 3)
    if end == "defrost" and not cur.get("gap") and cur["lost_min"] >= MIN_LOST_MIN:
        r.update(lost_min=round(cur["lost_min"], 1), lost_heat=round(cur["lost_heat"], 2))
    w["log"] = (list(w.get("log") or []) + [r])[-KEEP:]


def minute(st: Dict[str, Any], now: float, *, phase: str, freq: Optional[float], power_kw: Optional[float],
           net_kw: Optional[float], base_kw: Optional[float] = None, temp: Optional[float] = None,
           rh: Optional[float] = None, hz: Optional[float] = None, dhw: bool = False, used: bool = False,
           setpoint: Optional[float] = None, loose: bool = False) -> None:
    """Book one tick of the minute loop.  ``phase``: the phase of :func:`floortwin.freqctl.tick`,
    ``net_kw``: the planned net heat, ``base_kw``: the compressor profile at the measured frequency,
    ``loose`` (0.119.0): the heat pump does not keep to the limit – the heat counts, the minute teaches nothing."""
    w = _store(st)
    last = w.get("t")
    w["t"] = float(now)
    dt = 0.0 if last is None else (float(now) - float(last)) / 60.0
    gap = dt < 0 or dt > MAX_GAP_MIN
    if gap:
        dt = 0.0
    cur = w.get("cur")
    if gap and cur and (cur["losing"] or phase in ("defrost", "after_defrost")):
        cur["gap"] = True                                  # 0.121.0: a restart in the defrost: its loss is unknown
    if cur and last is not None and abs(float(now) - float(last)) > UNSEEN_MIN * 60.0:
        cur["unseen"] = True                               # 0.133.1: a defrost may lie in there, or the clock was changed
    idle = net_kw is None or net_kw <= 0.0                 # the plan wants no heat ...
    if dhw or phase == "off" or (idle and not cur):
        if cur:
            if dhw or not idle:                            # a pause the plan wants needs no heat afterwards
                w["rest"] = {"kwh": round(max(0.0, _carry(cur)), 3), "at": float(now)} if carry_all() else None
            _finish(w, now, "dhw" if dhw else "defrost" if cur["losing"] else "pause")
        w.update(defrost_at=None, held=None)
        return
    if phase in ("defrost", "after_defrost"):
        if phase == "defrost":
            w["defrost_at"] = float(now)
        if not cur:
            return                                         # the recovery after hot water belongs to no window
        if not cur["losing"]:
            cur.update(losing=True, heat_end=float(now))
        cur["lost_min"] += dt
        if power_kw is not None:
            cur["lost_heat"] += power_kw * dt / 60.0
            if not idle:
                cur["miss"] += (net_kw - power_kw) * dt / 60.0
        return
    if idle and cur["losing"]:
        _finish(w, now, "defrost")
        w.update(defrost_at=None, held=None)
        return
    if idle:                                               # ... 0.121.0: the compressor still runs, perhaps the plan
        if power_kw is not None and power_kw > 0:          # takes the stop back; not in the account, it teaches nothing
            cur["runon"] = float(cur.get("runon") or 0.0) + power_kw * dt / 60.0      # 0.131.0: shown apart
            cur["runon_min"] = float(cur.get("runon_min") or 0.0) + dt
        return
    if cur and cur["losing"]:                              # the defrost is over and paid for: the next window
        carry = _carry(cur)
        _finish(w, now, "defrost")
        cur = _open(w, w.get("defrost_at") or now, carry, True)
    elif not cur:
        began = "dhw" if w.get("ended") == "dhw" else "pause"
        cur = _open(w, now, _parked(w, now), False)
        cur["began"] = began
        w["rest"] = None
    cur["used"] = used
    cur.pop("runon", None), cur.pop("runon_min", None)     # the stop was taken back
    if hz is not None:
        if cur["hz"] is not None and int(hz) != int(cur["hz"]):
            cur["changes"] += 1
        cur["hz"] = int(hz)
    if setpoint is not None:
        if cur["sp"] is not None and abs(setpoint - cur["sp"]) >= 0.05:
            cur["sp_changes"] += 1
        cur["sp"] = float(setpoint)
    if (w.get("held") or {}).get("minutes"):
        cur.setdefault("expected_min", w["held"]["minutes"])
        cur.setdefault("learned_min", w["held"].get("learned_min"))
    if temp is None or freq is None or power_kw is None or dt <= 0:
        return
    _part(cur, hz, float(freq), dt, loose)
    cur["min"] += dt
    if loose:
        cur["loose_min"] = float(cur.get("loose_min") or 0.0) + dt
    else:
        cur["sf"] += freq * dt
    cur["st"] += temp * dt
    if rh is not None:
        cur["srh"] += rh * dt
        cur["nrh"] += dt
    cur["net"] += net_kw * dt / 60.0
    cur["heat"] += power_kw * dt / 60.0
    cur["miss"] += (net_kw - power_kw) * dt / 60.0
    if phase == "settled" and base_kw and not loose:
        cur["ctl_min"] += dt
        cur["ctl_heat"] += power_kw * dt
        cur["ctl_base"] += base_kw * dt


# ---------------------------------------------------------------------------
# The parts of a window: which frequency for how long (0.122.0, for the chart only)
# ---------------------------------------------------------------------------
def _part(cur: Dict[str, Any], hz: Optional[float], freq: float, dt: float, loose: bool) -> None:
    """Book a minute to the part with the limit ``hz``; a new limit starts a new part.  The account, the
    learning and the control use the whole window as before."""
    parts = cur.get("parts")
    if parts is None:                                      # a window opened by an older version: its mean so far
        done = float(cur["min"]) - float(cur.get("loose_min") or 0.0)
        parts = cur["parts"] = [{"lim": None, "min": cur["min"], "sf": cur["sf"], "n": done, "all": cur["sf"], "m": done}] \
            if cur["min"] > 0 else []
    lim = None if hz is None else int(hz)
    if not parts or (parts[-1]["lim"] != lim and len(parts) < PARTS_MAX):
        parts.append({"lim": lim, "min": 0.0, "sf": 0.0, "n": 0.0, "all": 0.0, "m": 0.0})
    p = parts[-1]
    p["min"] += dt
    if loose:
        return
    p["all"] += freq * dt
    p["m"] += dt
    if p["min"] > PART_SETTLE_MIN or len(parts) == 1:
        p["sf"] += freq * dt
        p["n"] += dt


def _parts(cur: Dict[str, Any]) -> List[List[int]]:
    """``[frequency, minutes]`` of the parts; neighbours with the same measured frequency are one."""
    out: List[List[float]] = []
    for p in cur.get("parts") or []:
        hz = p["sf"] / p["n"] if p["n"] >= 1.0 else p["all"] / p["m"] if p["m"] > 0 else p["lim"]
        if hz is None:
            continue
        if out and round(out[-1][0]) == round(hz):
            out[-1][1] += p["min"]
        else:
            out.append([hz, p["min"]])
    return [[int(round(h)), int(round(m))] for h, m in out if m >= 0.5]


# ---------------------------------------------------------------------------
# The decision, once per cycle
# ---------------------------------------------------------------------------
def plan(st: Dict[str, Any], now: float, *, net_kw: float, temp: float, rh: Optional[float],
         hz_for: Callable[[float], float], max_kw: Optional[float] = None, held_kw: Optional[float] = None,
         history: Optional[List[Tuple[float, float, float]]] = None,
         countdown: Optional[Dict[str, Any]] = None, by_plan: bool = True) -> Dict[str, Any]:
    """The mean heat the compressor has to give for the rest of the window.

    ``hz_for``: frequency for a heat [kW] of the compressor profile, ``held_kw``: the profile's heat at
    the limit in force.  ``countdown`` (0.119.0): the heat pump's own countdown to the defrost, ``minutes`` (None =
    not running) and ``start`` (its usual start value).  ``by_plan`` (0.126.0): False while controller C asks for the heat.  It
    asks anew every cycle from the measured room and screed, so heat that came too much or too little is in its demand already;
    the account then only levels out the defrost.  Returns ``kw`` (heat wanted), ``profile_kw`` (what the profile must show for it),
    ``hold`` (the limit in force still fits) and the parts for the dashboard."""
    w = _store(st)
    cur = w.get("cur")
    if cur and cur["losing"]:                              # just after a defrost, the recovery still runs
        start, miss, ratio = float(w.get("defrost_at") or now), _carry(cur), None
    elif cur:
        start, miss, ratio = float(cur["start"]), float(cur["miss"]), cur
    else:
        start, miss, ratio = float(w.get("start") or now) if w.get("held") else float(now), _parked(w, now), None
    held = w.get("held") if w.get("start") is not None and abs(float(w["start"]) - start) < 90.0 else None
    # the frequency the learning is asked for: the one in force, else the one the plain heat needs
    hz = float(held["hz"]) if held else float(hz_for(net_kw))
    for _ in range(1 if held else 2):
        e = expect(st, now, temp, rh, hz, history)
        frost = temp <= FROST_C
        elapsed = max(0.0, now - start) / 60.0
        learned = e["minutes"]
        if adaptive() and frost:
            began = "defrost" if cur and (cur["losing"] or cur["full"]) else str(cur.get("began") or "pause") if cur \
                else "dhw" if w.get("ended") == "dhw" else "pause"
            f = length_factor(st, now, temp, began)
            e["minutes"] = learned * f["trend"] * f["start"]
        left = e["minutes"] - elapsed
        if countdown is not None and not (cur and cur["losing"]):
            if countdown.get("minutes") is not None:                    # the heat pump knows it
                left = float(countdown["minutes"])
            else:                                                       # it would have started otherwise
                left = max(left, min(COUNTDOWN_AHEAD_MIN, float(countdown.get("start") or COUNTDOWN_AHEAD_MIN)))
        runs = countdown is not None and countdown.get("minutes") is not None and not (cur and cur["losing"])
        rest = float(np.clip(left, SURE_REST_MIN if runs and adaptive() else MIN_REST_MIN, MAX_REST_MIN)) if frost else MILD_REST_MIN
        loss = max(0.0, net_kw * e["lost_min"] / 60.0 - e["lost_heat"]) if frost else 0.0
        sure = bool(countdown and countdown.get("minutes") is not None)
        loss *= 1.0 if sure else e["defrost"]              # 0.126.0: many windows end without a defrost
        factor = e["factor"]
        if ratio and ratio["ctl_base"] > 0:                # this window's own measurement joins in
            n = ratio["ctl_min"]
            factor = (factor * FACTOR_PRIOR_MIN + ratio["ctl_heat"] / ratio["ctl_base"] * n) / (FACTOR_PRIOR_MIN + n)
        factor = float(np.clip(factor, *FACTOR_RANGE))
        extra = CORRECT_MAX_KWH if by_plan else 0.0
        up = max(0.0, miss) if carry_all() else extra if by_plan else loss      # RAISE_MAX_KW still limits the heat
        fix = float(np.clip(miss, -extra - loss, up))
        need = net_kw * rest / 60.0 + loss + fix
        kw = float(np.clip(need * 60.0 / rest, LOWER_MIN_SHARE * net_kw, net_kw + (RAISE_ADAPT_KW if adaptive() else RAISE_MAX_KW)))
        if max_kw is not None and max_kw > 0:
            kw = min(kw, float(max_kw))
        if not held:
            hz = float(hz_for(kw / factor))
    end_miss = None
    if held:
        got = float(held_kw if held_kw is not None else held["profile_kw"]) * factor
        end_miss = (kw - got) * rest / 60.0
    hold = end_miss is not None and abs(end_miss) <= budget_kwh()
    if not hold:
        w["held"] = {"profile_kw": kw / factor, "kw": kw, "hz": float(hz_for(kw / factor)), "at": float(now),
                     "minutes": round(e["minutes"]) if frost else None, "learned_min": round(learned) if frost else None}
        w["start"] = start
    h = w["held"]
    return {"kw": round(h["kw"], 3), "profile_kw": h["profile_kw"], "factor": round(factor, 3), "hold": hold,
            "net_kw": round(net_kw, 3), "loss_kwh": round(loss, 2), "defrost_share": 1.0 if sure else round(e["defrost"], 2), "miss_kwh": round(miss, 2),
            "end_miss_kwh": None if end_miss is None else round(end_miss, 2),
            "budget_kwh": budget_kwh(), "need_kw": round(kw, 3), "countdown": bool(frost and countdown and countdown.get("minutes") is not None),
            "minutes": round(elapsed + max(left, 0.0)) if frost else None, "elapsed_min": round(elapsed),
            "rest_min": round(rest), "similar": e["similar"], "carry_kwh": round(float(cur["carry"]), 2) if cur and not cur["losing"]
            else round(miss, 2), "since": h["at"]}


def rate_before_dhw(mean_kw: float, rate_kw: float, plan_kw: List[Optional[float]]) -> float:
    """The heat before a hot-water charge: the plan's level of the next hours instead of the whole hour's
    heat pressed into the minutes that are left (up to 69 Hz before 10 of 16 charges, owner 2026-12-27)."""
    level = [float(v) for v in plan_kw[:4] if v]
    return min(rate_kw, max([mean_kw] + level))


# ---------------------------------------------------------------------------
# Setpoint: stays while the degree minutes fit
# ---------------------------------------------------------------------------
GM_UP, GM_DOWN = 20.0, 15.0     # above / below the target the setpoint may stay
GM_SHALLOW = 10.0               # ... in the ranges with shallow degree minutes, both ways
GM_AHEAD_MIN = 10.0             # they are looked at this far ahead (one cycle)


def keep_setpoint(setpoint: Optional[float], supply: float, gm_now: float, target: float, mode: Optional[str]) -> bool:
    """The setpoint in force keeps the degree minutes near their target until the next cycle."""
    if setpoint is None:
        return False
    up, down = (GM_UP, GM_DOWN) if mode == "cap" else (GM_SHALLOW, GM_SHALLOW)
    ahead = gm_now - GM_AHEAD_MIN * (setpoint - supply)
    return all(target - down <= g <= target + up for g in (gm_now, ahead))
