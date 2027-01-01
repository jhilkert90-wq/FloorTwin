"""What the fireplace saves (0.136.0, under trial: ``fireplace_savings``, ``fireplace_water_jacket``).

Two parts, each in kWh of heat, kWh of electricity and money:

* **heating**: the learned heat into the room (:mod:`fireplace`, ``k`` · share of the fireplace temperature) takes the
  place of heat from the heat pump in the ``WINDOW_H`` hours after the fire.  Not all of it is saved: what made the room
  warmer than the target (and than it was at the start of the fire) was lost through the walls, and a house needs no more
  heat than it loses.  Both are taken off.  Electricity and price are the means over those hours, weighted with the need;
* **hot water** (water jacket): the tank sensor (BT6 or ``fireplace_water_temp_entity``) rises while no hot-water charge
  runs and the jacket is hotter than the tank.  Rise × litres = heat, ÷ the learned hot-water COP = electricity, at the
  price hot water really cost in the days around it (charges run in cheap hours, so not the mean price of the day).

Without a fire a cold tank rises too, up to 0.9 K/h over rises of 1 K and more (heat from its top sinks; the owner's data of
December 2026); with one it was 3 to 5 K/h.  So the jacket has to be hotter, and ``MIN_RISE_K`` / ``MIN_RATE_K_H`` count as well.

Only measurements are stored per hour (fire temperature, room, rise in K); k, t0, volume and COP are applied when read,
so better learned values correct the past as well.  It is collected with the features off too, for their cards.
"""

from __future__ import annotations

import logging
import threading
from datetime import datetime, timezone
from typing import Any, Callable, Dict, List, Optional, Tuple

import numpy as np
import pandas as pd

from . import config, history_overlay
from . import data as tdd

LOGGER = logging.getLogger(__name__)

STORE_FILE = "fire_hours.json"
VERSION = 1
WINDOW_H = 24                       # hours after a fire in which its heat replaces the heat pump's
GAP_H = 2                           # hours without heat that still belong to one fire
LEAD_H, REDO_H = 12, 6              # read again before the last run: a rise that began there is seen whole
STEP_S = 600
MIN_RISE_K = 1.0
MIN_RATE_K_H = 1.0
FALL_K = 0.3                        # a fall by more (hot water tapped) ends a rise
HOTTER_K = 2.0                      # the jacket is this much hotter than the tank
AFTER_CHARGE_MIN = 20               # the tank settles after a heat pump charge
AFTER_FIRE_MIN = 60                 # with the on/off entity only: the jacket is still hot this long
WARM_C = 28.0                       # fireplace temperatures below are not stored (= lowest t0)
PRICE_DAYS = 7                      # hot-water price: days before and after
_LOCK = threading.Lock()


def enabled() -> bool:
    return bool(config.FIREPLACE_SAVINGS)


def jacket() -> bool:
    return bool(config.FIREPLACE_WATER_JACKET)


def tank_entity() -> str:
    return str(config.FIREPLACE_WATER_TEMP_ENTITY or config.DHW_LOAD_TEMP_ENTITY or "")


def entities() -> Dict[str, str]:
    m = {"temp": config.FIREPLACE_TEMP_ENTITY, "on": config.FIREPLACE_STATUS_ENTITY_ID, "tank": tank_entity(),
         "dhw": config.DHW_STATUS_ENTITY, "room": config.INDOOR_TEMP_ENTITY_ID}
    return {k: str(v) for k, v in m.items() if v}


def configured() -> bool:
    return bool(config.FIREPLACE_TEMP_ENTITY or config.FIREPLACE_STATUS_ENTITY_ID)


def heats_tank(temp: Optional[float], burning: bool, tank: Optional[float]) -> bool:
    """With the water jacket switched on: whether the fire can heat the tank now (its cooling is not learned then)."""
    if not jacket() or tank is None:
        return False
    return burning if temp is None else float(temp) > float(tank) + HOTTER_K


# ---------------------------------------------------------------------------- measured hours
def load() -> Dict[str, Any]:
    from . import stats
    st = stats._read(STORE_FILE)
    st.setdefault("hours", {})
    return st


def rises(tank: np.ndarray, free: np.ndarray) -> np.ndarray:
    """K the fire added per step: each rise from a low to the following high while ``free`` (jacket hot, no charge)."""
    out = np.zeros(len(tank))
    start: Optional[int] = None
    low = high = 0

    def close() -> None:
        if start is None or high <= low:
            return
        rise, hours = float(tank[high] - tank[low]), (high - low) * STEP_S / 3600.0
        if rise >= MIN_RISE_K and rise / hours >= MIN_RATE_K_H:
            top = np.maximum.accumulate(tank[low:high + 1])
            out[low + 1:high + 1] += np.diff(top)
    for i, v in enumerate(tank):
        if not free[i] or not np.isfinite(v):
            close()
            start = None
        elif start is None or (high == low and v <= tank[low]):
            start, low, high = i, i, i
        elif v >= tank[high]:
            high = i
        elif v < tank[high] - FALL_K:
            close()
            start, low, high = i, i, i
    close()
    return out


def hour_records(df: pd.DataFrame) -> Dict[str, Dict[str, Any]]:
    """Minute frame (``temp``, ``on``, ``tank``, ``dhw``, ``room``; each may be missing) → per hour the fireplace
    temperatures (10-min means), the burning share, the room's mean and the tank's rise by the fire."""
    from . import stats
    if df.empty:
        return {}
    nan = pd.Series(np.nan, index=df.index)
    col = {k: df[k] if k in df else nan for k in ("temp", "on", "tank", "dhw", "room")}
    grid = {k: s.resample("10min").mean() for k, s in col.items()}
    temp, on, tank = grid["temp"], grid["on"], grid["tank"]
    charge = (col["dhw"].fillna(0.0) > 0.5).astype(float).resample("10min").max() > 0
    steps = lambda minutes: int(round(minutes * 60 / STEP_S)) + 1      # noqa: E731
    busy = charge.rolling(steps(AFTER_CHARGE_MIN), min_periods=1).max() > 0
    lit = on.fillna(0.0).rolling(steps(AFTER_FIRE_MIN), min_periods=1).max() > 0
    hot = (temp > tank + HOTTER_K).where(temp.notna(), lit).astype(bool)
    rise = pd.Series(rises(tank.to_numpy(float), (hot & ~busy).to_numpy()), index=tank.index)
    out: Dict[str, Dict[str, Any]] = {}
    for t, idx in temp.groupby(temp.index.floor("h")).groups.items():
        rec: Dict[str, Any] = {}
        ts = temp.loc[idx]
        if (ts >= WARM_C).any():
            rec["t"] = [None if not np.isfinite(v) else round(float(v), 1) for v in ts]
        burn = on.loc[idx].fillna(0.0).mean()
        if burn > 0 and not ts.notna().any():                     # only the backup of a missing temperature
            rec["on"] = round(float(burn), 3)
        w = float(rise.loc[idx].sum())
        if w > 0:
            rec["w"] = round(w, 2)
        room = grid["room"].loc[idx].mean()
        if np.isfinite(room):
            rec["rt"] = round(float(room), 3)
        out[stats.hour_key(t)] = rec
    return out


def _fire(rec: Dict[str, Any]) -> bool:
    return any(k in rec for k in ("t", "on", "w"))


def _thin(hours: Dict[str, Dict[str, Any]]) -> None:
    """Drop the hours that belong to no fire (the room temperature counts only in the hours after one)."""
    last = None
    for k in sorted(hours):
        ts = _ts(k)
        if _fire(hours[k]):
            last = ts
        elif last is None or ts - last > WINDOW_H * 3600.0:
            del hours[k]


@history_overlay.area("fireplace")
def update(ha_client: Any, now: Optional[datetime] = None, reset: bool = False) -> Dict[str, Any]:
    """Read the history since the last run; the first run reads the import or the fit window (as the statistics do)."""
    from . import stats
    from .fit import import_start, parse_history
    if not configured():
        return {"status": "skipped", "reason": "no fireplace sensor"}
    ents = entities()
    with _LOCK:
        st = load()
        if reset or st.get("version") != VERSION or st.get("entities") != ents:      # other sensors: read again
            st["last_ts"] = None
        end = tdd.utc(now or datetime.now(timezone.utc)).floor("h")
        if st.get("last_ts"):
            start = pd.Timestamp(st["last_ts"])
        else:
            first = import_start("fireplace")
            start = first if first is not None else end - pd.Timedelta(days=int(config.TWO_NODE_FIT_WINDOW_DAYS))
        t, added = start.floor("h"), 0
        while t < end:
            t_end = min(end, t + pd.Timedelta(days=1))
            lo = t - pd.Timedelta(hours=LEAD_H)
            raw = ha_client.get_history_bulk(list(ents.values()), lo.to_pydatetime(), t_end.to_pydatetime(), timeout=300)
            if raw is None:
                break
            ev = parse_history(raw, ents)
            recs = hour_records(pd.DataFrame({k: tdd.events_to_minutes(ev.get(k) or [], lo, t_end) for k in ents}))
            redo = stats.hour_key(t - pd.Timedelta(hours=REDO_H))
            for key, rec in recs.items():
                if key >= redo and (_fire(rec) or not _fire(st["hours"].get(key) or {})):   # no longer in the history: the old one stays
                    st["hours"][key] = rec
                    added += 1
            st["last_ts"] = t_end.isoformat()
            t = t_end
        _thin(st["hours"])
        stats._prune(st["hours"], end.to_pydatetime())
        st.update(version=VERSION, entities=ents)
        stats._write(STORE_FILE, st)
        return {"status": "ok" if t >= end else "error", "to": t.isoformat(), "hours_added": added}


def forget_import(end: float) -> Dict[str, Any]:
    """Drop the hours the history import gave (until ``end``) and read Home Assistant's own history again."""
    from . import stats
    with _LOCK:
        st = load()
        keep = {k: v for k, v in st["hours"].items() if _ts(k) > end}
        gone = len(st["hours"]) - len(keep)
        st.update(hours=keep, last_ts=None)
        stats._write(STORE_FILE, st)
    return {"status": "ok", "hours_removed": gone}


def _ts(key: str) -> float:
    return datetime.strptime(key, "%Y-%m-%dT%H:00Z").replace(tzinfo=timezone.utc).timestamp()


# ---------------------------------------------------------------------------- savings
def room_heat(hours: Dict[str, Dict[str, Any]], k_kw: float) -> Dict[float, float]:
    """kWh into the room per hour (its start as a timestamp)."""
    from . import fireplace
    t0, out = fireplace.t0_of(), {}
    for key, rec in hours.items():
        q = 0.0
        if rec.get("t"):
            temps = np.array([np.nan if v is None else v for v in rec["t"]], dtype=float)
            q = float(np.mean(fireplace.share(temps, t0))) * k_kw
        elif rec.get("on"):
            q = float(rec["on"]) * k_kw
        if q > 0.01:
            out[_ts(key)] = q
    return out


def groups(stamps: List[float]) -> List[Tuple[float, float]]:
    """(first hour, last hour) of each fire."""
    out: List[List[float]] = []
    for ts in sorted(stamps):
        if out and ts - out[-1][1] <= (GAP_H + 1) * 3600.0:
            out[-1][1] = ts
        else:
            out.append([ts, ts])
    return [(a, b) for a, b in out]


def volume_l(dhw_state: Dict[str, Any]) -> float:
    """Litres per K of the sensor: learned from the charges for the load sensor, else the tank's volume."""
    from . import dhw
    return float(config.DHW_VOLUME_L) if config.FIREPLACE_WATER_TEMP_ENTITY else dhw.volume_l(dhw_state)


def _price(r: Dict[str, Any], el: float, feed: float) -> Optional[float]:
    """Price of ``el`` kWh more in this hour: the surplus the heat pump left covers it first."""
    from .stats import hour_price
    if r.get("price") is None:
        return None
    return hour_price(r["price"], feed, max(0.0, r["sur"] - r["used"]), el)


def savings(hours: Dict[str, Dict[str, Any]], known: Dict[str, Dict[str, Any]], k_kw: float, u: float,
            el_of: Callable[[float, float], Optional[float]], dhw_state: Dict[str, Any], feed: float) -> Dict[str, Dict[str, float]]:
    """Per hour with fire heat what it saved: ``q``/``e``/``c`` for heating (``g``: heat given to the room),
    ``qw``/``ew``/``cw`` for hot water; ``c`` and ``cw`` are missing without a price.

    ``known``: per hour ``ta`` outdoor, ``tg`` target, ``need`` heat the house needs [kWh], ``day`` factor on the
    electricity, ``price``, ``sur`` PV surplus, ``used`` the heat pump's electricity, ``ew`` its hot water, ``pw`` price paid."""
    from . import dhw
    by_ts = {_ts(k): r for k, r in known.items()}
    rooms = {_ts(k): r["rt"] for k, r in hours.items() if r.get("rt") is not None}
    given = {t: q for t, q in room_heat(hours, k_kw).items() if t in by_ts}
    out: Dict[str, Dict[str, float]] = {}
    from .stats import hour_key

    def rec(ts: float) -> Dict[str, float]:
        return out.setdefault(hour_key(pd.Timestamp(ts, unit="s", tz="UTC")), {})
    runs = groups(list(given))
    for i, (first, last) in enumerate(runs):
        stop = last + WINDOW_H * 3600.0
        if i + 1 < len(runs):                                    # no hour saves for two fires
            stop = min(stop, runs[i + 1][0] - 3600.0)
        span = [first + 3600.0 * n for n in range(int((stop - first) / 3600.0) + 1)]
        win = [by_ts[t] for t in span if t in by_ts and by_ts[t].get("need") is not None]
        total = sum(given[t] for t in given if first <= t <= last)
        need = sum(r["need"] for r in win) * len(span) / len(win) if win else 0.0     # hours to come: as the known ones
        base = rooms.get(first)
        lost = sum(max(0.0, rooms[t] - max(by_ts[t]["tg"], base)) for t in span if t in rooms and t in by_ts) * u \
            if base is not None else 0.0
        share = float(np.clip(min(total - lost, need) / total, 0.0, 1.0))
        q = share * total
        el = cost = weight = 0.0
        known_need = sum(r["need"] for r in win)
        for r in win:
            if r["need"] <= 0 or r.get("ta") is None:
                continue
            part = q * r["need"] / known_need
            e = el_of(r["need"], r["ta"])
            if e is None:
                continue
            e *= r["day"] * part / r["need"]
            el += e
            p = _price(r, e, feed)
            if p is not None:
                cost += e * p
                weight += e
        for t in [t for t in given if first <= t <= last]:
            f = given[t] / total
            rec(t).update(g=given[t], q=q * f, e=el * f)
            if weight > 0.0 or q <= 0.0:
                rec(t)["c"] = (cost / weight * el * f) if weight > 0.0 else 0.0
    litres = volume_l(dhw_state)
    paid = [(t, r["ew"], r["pw"]) for t, r in by_ts.items() if r.get("ew", 0.0) > 0.05 and r.get("pw") is not None]
    for key, r in hours.items():
        ts = _ts(key)
        if not r.get("w") or ts not in by_ts:
            continue
        q = float(r["w"]) * litres * dhw.WH_PER_L_K / 1000.0
        e = q / dhw.cop_at(dhw_state, by_ts[ts].get("ta"))
        rec(ts).update(qw=q, ew=e)
        near = [(a, p) for t, a, p in paid if abs(t - ts) <= PRICE_DAYS * 86400.0]
        p = sum(a * b for a, b in near) / sum(a for a, _ in near) if near else \
            _mean([x for x in (_price(by_ts[t], e, feed) for t in (ts + 3600.0 * n for n in range(WINDOW_H)) if t in by_ts) if x is not None])
        if p is not None:
            rec(ts)["cw"] = e * p
    return out


def _mean(v: List[float]) -> Optional[float]:
    return sum(v) / len(v) if v else None


FIELDS = ("g", "q", "e", "c", "qw", "ew", "cw")


def totals(recs: List[Dict[str, float]], cover: float, water: bool) -> Dict[str, Optional[float]]:
    """One period's columns.  Money only when ``cover`` of the electricity has a price; the sum adds both parts
    (the owner asked for it on 2027-01-01; heat and electricity stay apart)."""
    s = {k: sum(r.get(k, 0.0) for r in recs) for k in FIELDS}

    def eur(money: str, el: str) -> Optional[float]:
        have = sum(r.get(el, 0.0) for r in recs if money in r)
        return round(s[money], 2) if have >= cover * s[el] else None
    heat, hot = eur("c", "e"), eur("cw", "ew") if water else None
    both = [heat, hot] if water else [heat]
    return {"fire_given_kwh": round(s["g"], 1), "fire_heat_kwh": round(s["q"], 1), "fire_el_kwh": round(s["e"], 1), "fire_heat_eur": heat,
            "fire_dhw_kwh": round(s["qw"], 1) if water else None, "fire_dhw_el_kwh": round(s["ew"], 1) if water else None,
            "fire_dhw_eur": hot, "fire_eur": None if None in both else round(sum(both), 2)}


def fires(saved: Dict[str, Dict[str, float]], hours: Dict[str, Dict[str, Any]]) -> List[Dict[str, Any]]:
    """The fires with both parts, oldest first (cards on the page "Entwicklung")."""
    out = []
    for a, b in groups([_ts(k) for k in saved]):
        keys = [k for k in saved if a <= _ts(k) <= b]
        out.append({"start": a, "rise": sum(hours.get(k, {}).get("w", 0.0) for k in keys),
                    **totals([saved[k] for k in keys], 0.9, True)})
    return out
