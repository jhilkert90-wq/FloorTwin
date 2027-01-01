"""Room sensors that stand still (0.134.0, under trial: ``room_sensor_standstill``).

A sensor with an empty battery often does not become "unavailable": Home Assistant shows its last value for good.  The
control then holds a room that no longer exists (simulation of 24 h: 1.0 K too warm or 0.75 K too cold with controller C,
1.1 K too warm with the storage plan).

Watched are ``indoor_temp_entity`` and the room sensors of the balancing setup.  Home Assistant tells since when a sensor
has had its value (``last_changed``).  It stands still when that is longer than ``room_sensor_standstill_hours`` **and**
longer than ``FACTOR`` times its longest standstill of the last 7 days (:func:`longest_h`, hourly from the history by
:mod:`floortwin.health`), so a sensor with coarse steps gets the time it needs by itself.  A sensor that still reports,
only always the same value, may take ``REPORTING_FACTOR`` times as long: it is alive, or a hub repeats an old value for it.

Found once, it counts as missing until its value changes, also over a restart of Home Assistant (which renews
``last_changed``) and over an outage.  :mod:`floortwin.cycle` then does what it does without a room sensor (learned
heating curve), and a single room leaves the weighted mean.  :func:`without` keeps these hours out of the learning.
Everything is worked out while switched off, too, for the page *Entwicklung*; then it changes nothing.
"""

from __future__ import annotations

import logging
import statistics
import time
from datetime import datetime
from typing import Any, Dict, List, Optional

import numpy as np
import pandas as pd

from . import config

LOGGER = logging.getLogger(__name__)
STATE_KEY = "room_still"        # in the state: {"at": last check, "first": {entity: watched since}, "since": {entity: last new value}, "flags": {entity: …}, "log": [periods]}
FACTOR = 2.0
REPORTING_FACTOR = 4.0
STEP_K, STEP_FACTOR = 0.1, 2.0  # a standstill is normal when the step after it is a usual one: a new battery ends it with a jump
WATCH_S = 7200.0                # a new sensor is judged after this: by then its history of the last days is read
GAP_S = 3600.0                  # no check for so long: every sensor is new again (power failure: the clock may have jumped by the hours it lasted)
KEEP_DAYS, KEEP_N = 400, 100    # periods kept for the learning
SAME_K = 1e-6
END_S = 4.1e9                   # a stored time beyond the year 2099 is nonsense


def enabled() -> bool:
    return bool(config.ROOM_SENSOR_STANDSTILL)


def watched() -> Dict[str, str]:
    """{entity: name of its room, "" for the reference sensor}."""
    from . import rooms
    out: Dict[str, str] = {}
    for r in rooms.setup_rooms():
        out.setdefault(str(r.entity), str(r.name))
    ref = str(config.INDOOR_TEMP_ENTITY or "")
    return {ref: "", **{e: n for e, n in out.items() if e != ref}} if ref else out


def _num(v: Any) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool) and abs(v) < END_S         # nan and inf are not


def _kept(state: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    """What the stored state holds; anything broken is left out instead of ending the check for good."""
    st = (state or {}).get(STATE_KEY)
    st = st if isinstance(st, dict) else {}
    part = {k: st[k] if isinstance(st.get(k), dict) else {} for k in ("first", "since", "flags")}
    log = st.get("log") if isinstance(st.get("log"), list) else []
    return {"at": float(st["at"]) if _num(st.get("at")) else None, **{k: {e: float(t) for e, t in part[k].items() if _num(t)} for k in ("first", "since")},
            "flags": {e: dict(f) for e, f in part["flags"].items() if isinstance(f, dict) and _num(f.get("value")) and _num(f.get("since"))},
            "log": [p for p in log if isinstance(p, dict) and isinstance(p.get("entity"), str) and _num(p.get("since")) and _num(p.get("until"))]}


def _epoch(text: Any) -> Optional[float]:
    try:
        return datetime.fromisoformat(str(text).replace("Z", "+00:00")).timestamp()
    except ValueError:
        return None


def longest_h(series: List[Dict[str, Any]], start: float) -> Optional[float]:
    """The longest time [h] a sensor kept one value in its history and then went on as usual; None without a change.

    Outages in between do not end a standstill.  The one that is still going on does not count, nor one that ended with
    an unusually large step (an empty battery that was replaced)."""
    runs: List[List[float]] = []                 # [value, since]
    for rec in series:
        ts = _epoch(rec.get("last_changed") or rec.get("last_updated")) if isinstance(rec, dict) else None
        try:
            v = float(rec["state"])
        except (KeyError, TypeError, ValueError):
            continue
        if ts is None or not np.isfinite(v):
            continue
        if not runs or abs(v - runs[-1][0]) > SAME_K:
            runs.append([v, max(ts, start)])
    steps = [abs(b[0] - a[0]) for a, b in zip(runs, runs[1:])]
    if not steps:
        return None
    usual = max(STEP_K, STEP_FACTOR * statistics.median(steps)) + SAME_K
    return max((b[1] - a[1]) / 3600.0 for a, b, s in zip(runs, runs[1:], steps) if s <= usual)


def limit_h(hist: Optional[Dict[str, Any]]) -> float:
    """Hours without a new value from which on a sensor stands still; ``hist``: its entry of ``health.history_stats``."""
    longest = (hist or {}).get("still_h")
    return max(float(config.ROOM_SENSOR_STANDSTILL_HOURS), FACTOR * float(longest or 0.0))


def _reports(ha: Any, entity: str, st: Dict[str, Any], now: float, within_h: float) -> bool:
    """Whether the sensor sent anything lately, if only the same value again."""
    ask = getattr(ha, "last_reported", None)
    for at in (lambda: _epoch(st.get("last_updated")), lambda: ask(entity) if callable(ask) else None):
        t = at()
        if t is not None and 0.0 <= now - t < within_h * 3600.0:
            return True
    return False


def consequence(entity: str) -> Optional[str]:
    """What FloorTwin does without this sensor: ``curve`` (heating curve), ``value`` (reports it and goes on with the old
    value, because ``fallback_room_missing_min`` is 0 = never the curve), ``room`` (out of the mean); None = switched off."""
    if not enabled():
        return None
    if entity != str(config.INDOOR_TEMP_ENTITY or ""):
        return "room"
    return "curve" if float(config.FALLBACK_ROOM_MISSING_MIN or 0) > 0 else "value"


def update(state: Dict[str, Any], ha: Any, states: Dict[str, Any], now: float) -> Dict[str, Dict[str, Any]]:
    """{entity: {"since": …, "does": :func:`consequence`}} of the watched sensors that stand still now; keeps the
    periods in ``state``."""
    from . import health
    st = _kept(state)
    first, flags = st["first"], st["flags"]
    log = [p for p in st["log"] if now - float(p["until"]) < KEEP_DAYS * 86400.0]
    per = (health.load().get("history") or {}).get("per") or {}
    ents = watched()
    first = first if st["at"] is not None and 0.0 <= now - st["at"] <= GAP_S else {}
    first = {e: min(float(first.get(e, now)), now) for e in ents}
    seen = {e: _epoch((states.get(e) or {}).get("last_changed")) for e in ents}
    for e in ents:
        data = states.get(e) or {}
        v, limit = ha.get_state(e, states), limit_h(per.get(e))
        v = float(v) if isinstance(v, (int, float)) else None
        flag = flags.get(e)
        if flag is not None and v is not None and abs(v - float(flag["value"])) > SAME_K:
            log.append({"entity": e, "since": flag["since"], "until": float(now), "used": bool(flag.get("used"))})
            LOGGER.warning("%s has a new value again after %.1f h", e, (now - float(flag["since"])) / 3600.0)
            flags.pop(e)
            flag = None
        if flag is not None:
            if 0.0 <= (now - float(flag["since"])) / 3600.0 < limit:       # the hours were raised: a false alarm
                flags.pop(e)
            else:
                flag["used"] = bool(flag.get("used")) or enabled()
            continue
        since = seen[e]
        if v is None or since is None or now - first[e] < WATCH_S:
            continue
        hours = (now - since) / 3600.0
        if hours < limit or (hours < REPORTING_FACTOR * limit and _reports(ha, e, data, now, limit)):
            continue
        flags[e] = {"value": v, "since": since, "used": enabled()}
        LOGGER.warning("%s has shown %s for %.1f h without a change%s", e, data.get("state"), hours,
                       " – FloorTwin goes on without it" if enabled() else " (room_sensor_standstill is off: nothing changes)")
    flags = {e: f for e, f in flags.items() if e in ents}
    state[STATE_KEY] = {"at": float(now), "first": first, "since": seen, "flags": flags, "log": log[-KEEP_N:]}
    return {e: {"since": float(f["since"]), "does": consequence(e)} for e, f in flags.items()}


def view(live: Optional[Dict[str, Any]] = None, now: Optional[float] = None) -> Dict[str, Any]:
    """For the pages: every watched sensor with the hours since its last new value, and the standstills found so far.
    ``live``: the states of now; without them as of the last cycle."""
    from . import health, state as state_store
    now = time.time() if now is None else float(now)
    saved = state_store.load()
    st = _kept(saved)
    per = (health.load().get("history") or {}).get("per") or {}
    flags, seen, ents = st["flags"], st["since"], watched()
    out = []
    for e, room in ents.items():
        since = flags[e]["since"] if e in flags else _epoch((live.get(e) or {}).get("last_changed")) if live else seen.get(e)
        out.append({"entity": e, "room": room, "hours": None if since is None else max(0.0, (now - float(since)) / 3600.0),
                    "still": e in flags, "longest_h": (per.get(e) or {}).get("still_h"), "limit_h": limit_h(per.get(e))})
    found = [dict(p, room=ents[p["entity"]], hours=((now if p["until"] is None else float(p["until"])) - float(p["since"])) / 3600.0)
             for p in periods(saved) if p["entity"] in ents]
    return {"sensors": out, "periods": sorted(found, key=lambda p: -float(p["since"]))}


def left_out(row: Optional[Dict[str, Any]]) -> List[str]:
    """The sensors this logged cycle went on without."""
    found = (row or {}).get("standstill")
    return [e for e, f in found.items() if isinstance(f, dict) and f.get("does") in ("curve", "room")] if isinstance(found, dict) else []


# ---------------------------------------------------------------------------- learning
def periods(state: Optional[Dict[str, Any]] = None) -> List[Dict[str, Any]]:
    """The times a watched sensor stood still, the one still going on (``until`` None) included."""
    if state is None:
        from . import state as state_store
        state = state_store.load()
    st = _kept(state)
    return st["log"] + [dict(f, entity=e, until=None) for e, f in st["flags"].items()]


def _still(index: Any, entity: str, found: List[Dict[str, Any]], step: pd.Timedelta) -> np.ndarray:
    """Rows (each stands for the time from label − ``step`` to its label) in which ``entity`` stood still."""
    out = np.zeros(len(index), dtype=bool)
    for p in found:
        if p["entity"] == entity:
            hit = np.asarray(index > pd.Timestamp(float(p["since"]), unit="s", tz="UTC"))
            if p["until"] is not None:
                hit &= np.asarray(index - step < pd.Timestamp(float(p["until"]), unit="s", tz="UTC"))
            out |= hit
    return out


def without(store: pd.DataFrame) -> pd.DataFrame:
    """The 10-min grid for the learning, without the hours the reference sensor stood still (the stored grid keeps them)."""
    if not enabled() or not len(store):
        return store
    hit = _still(store.index, str(config.INDOOR_TEMP_ENTITY or ""), periods(), pd.Timedelta(minutes=10))
    if not hit.any():
        return store
    LOGGER.info("Learning without %.1f h in which the room sensor stood still", hit.sum() / 6.0)
    return store.assign(RT=store["RT"].where(~hit), ok=store["ok"].astype(bool) & ~hit)


def without_rooms(frame: pd.DataFrame, entities: Dict[str, str], step_min: float = 10.0) -> pd.DataFrame:
    """The same for columns with single sensors; ``entities``: {column: entity}."""
    found = periods() if enabled() and len(frame) else []
    hits = {c: _still(frame.index, e, found, pd.Timedelta(minutes=step_min)) for c, e in entities.items() if c in frame} if found else {}
    return frame.assign(**{c: frame[c].where(~h) for c, h in hits.items() if h.any()})
