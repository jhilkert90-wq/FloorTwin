"""Energy and cost statistics per day, month and year (0.75.0).

Per UTC hour the store ``stats_hours.json`` (in the profiles' data folder) keeps what was measured:

* heat and electricity for heating and for hot water (kWh) – a minute with the hot-water entity on
  counts as hot water, the rest as heating; heat is signed, so the heat a defrost takes back from
  the screed counts against heating – 0.77.0: also a defrost during a hot-water charge (its
  negative heat is heating, its electricity hot water); heating electricity counts only while the
  compressor runs (``hp_power_min_on_w``), the rest is standby (0.75.2);
* the outdoor mean.

A second store ``stats_plan_hours.json`` keeps per hour what the control loop knew: the grid price
(from the Tibber cache, from now on, and once from the log's plan rows), the plan's COP and the room
target, and (0.75.2) the heat controller C would have given without storage: :func:`replay_day`
lets C control the house from the day's first state, with the day's real outdoor temperature and
real gains (fire, sun, disturbances – backed out of the room equation), and adds the difference of
the heat stored at the day's end.  (Until 0.75.1 the first plan row of each hour gave
``baseline_heat_kw[0]``; each plan starts C from the house the storage had already charged, so
those hours did not add up to anything C would have done.)

:func:`summary` adds per day / month / year (local time) the costs: actual, without storage
(the C replay) and along the heating curve (no controller, no storage, no PV), the savings and the
performance factors (TAZ / MAZ / JAZ).  C and the curve get their electricity from the learned COP
line at the hour's outdoor temperature, scaled per day to the measured heating COP of that day.
"""

from __future__ import annotations

import json
import logging
import os
import threading
import time
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, Iterable, List, Optional, Tuple

import numpy as np
import pandas as pd

from . import config
from . import data as tdd

LOGGER = logging.getLogger(__name__)

STORE_FILE = "stats_hours.json"
PLAN_FILE = "stats_plan_hours.json"
VERSION = 4                         # 0.79.0: PV surplus per hour (sur)
REPLAY_MIN_COVER = 0.8              # a day is replayed with at least this share of logged time
REPLAY_MAX_GAP_H = 1.0              # … and no gap in the log longer than this
COP_SCALE_RANGE = (0.4, 1.6)        # day factor on the COP line (measured ÷ line)
KEEP_DAYS = 4 * 366                 # hours older than this are dropped
MIN_HOUR_MINUTES = 30               # an hour with fewer valid minutes is not counted
PRICE_COVER = 0.9                   # costs of a period are shown from this share of priced hours
DEFAULT_TARGET = 22.0
PERIODS = {"day": 31, "month": 13, "year": 5}
UPDATE_EVERY_S = 3600.0


# ---------------------------------------------------------------------------
# Stores
# ---------------------------------------------------------------------------
def _dir() -> str:
    from . import fit
    return fit.data_dir()


def _read(name: str) -> Dict[str, Any]:
    try:
        with open(os.path.join(_dir(), name), encoding="utf-8") as fh:
            out = json.load(fh) or {}
        return out if isinstance(out, dict) else {}
    except (OSError, ValueError):
        return {}


def _write(name: str, obj: Dict[str, Any]) -> None:
    path = os.path.join(_dir(), name)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path + ".tmp", "w", encoding="utf-8") as fh:
        json.dump(obj, fh, separators=(",", ":"), default=float)
    os.replace(path + ".tmp", path)


def empty() -> Dict[str, Any]:
    return {"version": VERSION, "last_ts": None, "hours": {}}


HOUR_KEYS = ("hh", "hw", "eh", "ew", "es")


def load() -> Dict[str, Any]:
    """The store; after a rules change (``VERSION``) a fresh one that keeps the old hours, marked
    ``old`` (0.77.1): the next update re-reads – and replaces – every hour the history still has,
    hours the history no longer reaches (an import removed, the recorder's limit) stay."""
    st = _read(STORE_FILE)
    if st.get("version") == VERSION:
        return st
    out = empty()
    for k, rec in (st.get("hours") or {}).items():
        if isinstance(rec, dict) and all(x in rec for x in HOUR_KEYS):
            out["hours"][k] = dict(rec, old=1)
    return out


def load_plan() -> Dict[str, Any]:
    st = _read(PLAN_FILE)
    st.setdefault("hours", {})
    return st


def hour_key(t: Any) -> str:
    ts = pd.Timestamp(t)
    ts = ts.tz_localize("UTC") if ts.tzinfo is None else ts.tz_convert("UTC")
    return ts.floor("h").strftime("%Y-%m-%dT%H:00Z")


def _prune(hours: Dict[str, Any], now: datetime) -> None:
    cut = hour_key(now - timedelta(days=KEEP_DAYS))
    for k in [k for k in hours if k < cut]:
        del hours[k]


# ---------------------------------------------------------------------------
# Measured hours
# ---------------------------------------------------------------------------
def entities() -> Dict[str, str]:
    m = {"power_w": str(config.THERMAL_POWER_ENTITY_ID or ""), "el_w": str(config.POWER_CONSUMPTION_ENTITY or ""),
         "outdoor": str(config.OUTDOOR_TEMP_ENTITY_ID or ""), "dhw": str(config.DHW_STATUS_ENTITY or ""),
         "pv_w": str(config.PV_POWER_ENTITY_ID or "")}
    return {k: v for k, v in m.items() if v}


def configured() -> bool:
    """Thermal power, electricity and outdoor temperature are needed."""
    e = entities()
    return all(k in e for k in ("power_w", "el_w", "outdoor"))


def hour_records(df: pd.DataFrame) -> Dict[str, Dict[str, float]]:
    """Minute frame (``power_w``, ``el_w``, ``outdoor``, optional ``dhw``) → per hour kWh of heat and
    electricity for heating / hot water and the outdoor mean.  Minutes without heat or electricity
    are left out; an hour needs ``MIN_HOUR_MINUTES`` valid minutes."""
    if df.empty:
        return {}
    ok = df["power_w"].notna() & df["el_w"].notna()
    d = df[ok]
    if d.empty:
        return {}
    dhw = (d["dhw"].fillna(0.0) > 0.5) if "dhw" in d else pd.Series(False, index=d.index)
    on = d["el_w"] >= float(config.HP_POWER_MIN_ON_W)    # compressor runs: as interval_energies
    heat = d["power_w"] / 60000.0
    el = d["el_w"].clip(lower=0.0) / 60000.0
    floor = ~dhw | (heat < 0)                            # 0.77.0: a defrost during DHW takes floor heat
    frame = pd.DataFrame({"hh": heat.where(floor, 0.0), "hw": heat.where(~floor, 0.0),
                          "eh": el.where(~dhw & on, 0.0), "ew": el.where(dhw, 0.0),
                          "es": el.where(~dhw & ~on, 0.0), "ta": d["outdoor"], "n": 1.0})
    # 0.79.0: PV surplus (PV − household, as the plan) in kWh; the heat pump's electricity is
    # covered by it first and priced at the feed-in tariff
    pv = d["pv_w"].fillna(0.0) / 1000.0 if "pv_w" in d else pd.Series(0.0, index=d.index)
    frame["sur"] = (pv - max(0.0, float(config.HOUSEHOLD_POWER_OFFSET_KW))).clip(lower=0.0) / 60.0
    g = frame.groupby(frame.index.floor("h"))
    sums = g[["hh", "hw", "eh", "ew", "es", "sur", "n"]].sum()
    ta = g["ta"].mean()
    out: Dict[str, Dict[str, float]] = {}
    for t, r in sums.iterrows():
        if r["n"] < MIN_HOUR_MINUTES:
            continue
        scale = 60.0 / float(r["n"])                    # a few missing minutes: the hour's mean
        rec = {k: round(float(r[k]) * scale, 4) for k in ("hh", "hw", "eh", "ew", "es", "sur")}
        v = ta.get(t)
        rec["ta"] = None if v is None or not np.isfinite(v) else round(float(v), 2)
        out[hour_key(t)] = rec
    return out


def start_of_history() -> Optional[pd.Timestamp]:
    """The applied history import's start, else None (then the fit window)."""
    try:
        from . import influx_import
        v = (influx_import.load_manifest() or {}).get("from")
        return pd.Timestamp(v).tz_convert("UTC") if v and pd.Timestamp(v).tzinfo else (
            pd.Timestamp(v, tz="UTC") if v else None)
    except Exception:                                    # noqa: BLE001
        return None


def update(ha_client: Any, now: Optional[datetime] = None, since: Optional[datetime] = None,
           reset: bool = False) -> Dict[str, Any]:
    """Fetch the history since the last run (first run: the import start or the fit window) and
    store the measured hours."""
    if not configured():
        return {"status": "skipped", "reason": "thermal power, electricity and outdoor temperature needed"}
    from .fit import parse_history
    ents = entities()
    now = now or datetime.now(timezone.utc)
    st = empty() if reset else load()
    end = pd.Timestamp(now).tz_convert("UTC") if pd.Timestamp(now).tzinfo else pd.Timestamp(now, tz="UTC")
    end = end.floor("h")
    if st.get("last_ts"):
        start = pd.Timestamp(st["last_ts"])
    else:
        first = start_of_history()
        start = first if first is not None else end - pd.Timedelta(days=int(config.TWO_NODE_FIT_WINDOW_DAYS))
    if since is not None:
        s = pd.Timestamp(since)
        start = min(start, s.tz_convert("UTC") if s.tzinfo else s.tz_localize("UTC"))
    start = start.floor("h")
    t, chunks, added = start, 0, 0
    while t < end:
        t_end = min(end, t + pd.Timedelta(days=1))
        raw = ha_client.get_history_bulk(list(ents.values()), (t - pd.Timedelta(hours=1)).to_pydatetime(),
                                         t_end.to_pydatetime(), timeout=300)
        if raw is None:
            break
        ev = parse_history(raw, ents)
        cols = {k: tdd.events_to_minutes(ev.get(k) or [], t, t_end) for k in ents}
        recs = hour_records(pd.DataFrame(cols))
        st["hours"].update(recs)
        added += len(recs)
        chunks += 1
        st["last_ts"] = t_end.isoformat()
        t = t_end
    _prune(st["hours"], now)
    info = {"status": "ok" if t >= end else "error", "from": start.isoformat(), "to": t.isoformat(),
            "chunks": chunks, "hours_added": added}
    st["last_run"] = info
    st["updated_at"] = datetime.now(timezone.utc).isoformat()
    _write(STORE_FILE, st)
    LOGGER.info("Statistics: %s", info)
    return info


_LOCK = threading.Lock()
_THREAD: Optional[threading.Thread] = None
_LAST: Optional[float] = None
RELEARN_FLAG = "stats_relearn"


def request_relearn() -> None:
    path = os.path.join(_dir(), RELEARN_FLAG)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(datetime.now(timezone.utc).isoformat())


def running() -> bool:
    return _THREAD is not None and _THREAD.is_alive()


def maybe_update(ha_client: Any, now: Optional[float] = None) -> bool:
    """Start the update in the background at most hourly (at once when a relearn is asked)."""
    global _THREAD, _LAST
    if not configured() or running():
        return False
    now = time.time() if now is None else now
    flag = os.path.join(_dir(), RELEARN_FLAG)
    relearn = os.path.exists(flag)
    if not relearn and _LAST is not None and now - _LAST < UPDATE_EVERY_S:
        return False
    with _LOCK:
        if running():
            return False
        _LAST = now
        if relearn:
            try:
                os.remove(flag)
            except OSError:
                pass

        def _run():
            try:
                update(ha_client, reset=relearn)
            except Exception:                            # pragma: no cover - logged, never fatal
                LOGGER.exception("Statistics update failed")

        _THREAD = threading.Thread(target=_run, name="stats-update", daemon=True)
        _THREAD.start()
    return True


# ---------------------------------------------------------------------------
# What the control loop knew per hour (price, controller C, COP, target)
# ---------------------------------------------------------------------------
def _num(v: Any) -> Optional[float]:
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    return f if np.isfinite(f) else None


def record_prices(plan: Dict[str, Any], entries: Iterable[Tuple[Any, Any]]) -> int:
    """Grid prices per clock hour (€/kWh) from the price cache; known hours are overwritten."""
    n = 0
    for t, p in entries or []:
        v = _num(p)
        if t is None or v is None:
            continue
        plan["hours"].setdefault(hour_key(t), {})["p"] = round(v, 5)
        n += 1
    return n


def record_row(plan: Dict[str, Any], row: Dict[str, Any]) -> bool:
    """Controller C heat, the plan's COP, the price and the target of the row's clock hour (the
    first plan row of the hour counts; a price already known from the cache is kept)."""
    sto = row.get("storage") or {}
    ts = row.get("ts")
    if not ts or not sto.get("heat_kw"):
        return False
    h = plan["hours"].setdefault(hour_key(ts), {})
    changed = False
    for key, src in (("c", "baseline_heat_kw"), ("cop", "cop"), ("pr", "price")):
        vals = sto.get(src) or []
        v = _num(vals[0]) if vals else None
        if v is not None and key not in h:
            h[key] = round(v, 4)
            changed = True
    tg = _num(row.get("target"))
    if tg is not None and "tg" not in h:
        h["tg"] = round(tg, 2)
        changed = True
    if "p" not in h and h.get("pr") is not None:
        h["p"] = h["pr"]
    return changed


def _log_rows(path: str) -> Iterable[Dict[str, Any]]:
    try:
        with open(path, encoding="utf-8") as fh:
            for line in fh:
                if '"storage"' not in line or '"heat_kw"' not in line:
                    continue
                try:
                    yield json.loads(line)
                except ValueError:
                    continue
    except OSError:
        return


def backfill_from_log(log_path: str) -> int:
    """Once: price, controller C heat, COP and target of past hours from the log's plan rows."""
    plan = load_plan()
    if plan.get("log_backfilled"):
        return 0
    n = 0
    for path in (log_path + ".1", log_path):
        for row in _log_rows(path):
            n += int(record_row(plan, row))
    plan["log_backfilled"] = datetime.now(timezone.utc).isoformat()
    _write(PLAN_FILE, plan)
    LOGGER.info("Statistics: %d past hours taken from the log", n)
    return n


def on_cycle(row: Dict[str, Any], now: float, price_entries: Iterable[Tuple[Any, Any]], log_path: str) -> None:
    """Every cycle: the log backfill once, the current hour, the cached prices and the controller-C
    replay of finished days."""
    if not load_plan().get("log_backfilled"):
        backfill_from_log(log_path)
    plan = load_plan()
    changed = record_row(plan, row)
    changed = record_prices(plan, price_entries) > 0 or changed
    if changed:
        _prune(plan["hours"], datetime.fromtimestamp(now, tz=timezone.utc))
        _write(PLAN_FILE, plan)
    replay_pending(log_path, now)


# ---------------------------------------------------------------------------
# Controller C without storage: replay of a finished day (0.75.2)
# ---------------------------------------------------------------------------
def _local_day(ts: Any) -> str:
    return pd.Timestamp(ts).floor("s").to_pydatetime().astimezone().strftime("%Y-%m-%d")


def _day_bounds(day: str) -> Tuple[datetime, datetime]:
    start = datetime.strptime(day, "%Y-%m-%d").astimezone()           # local midnight
    end = (start + timedelta(hours=26)).replace(hour=0)                 # next local midnight (DST safe)
    end = datetime(end.year, end.month, end.day).astimezone()
    return start.astimezone(timezone.utc), end.astimezone(timezone.utc)


def _state_rows(path: str) -> Iterable[Dict[str, Any]]:
    try:
        with open(path, encoding="utf-8") as fh:
            for line in fh:
                if '"state"' not in line or '"ts"' not in line:
                    continue
                try:
                    yield json.loads(line)
                except ValueError:
                    continue
    except OSError:
        return


def _row_point(r: Dict[str, Any]) -> Optional[Tuple[float, float, float, float, float, Optional[float]]]:
    """(epoch, room, screed, outdoor, heat since the last row kWh, target) of a log row."""
    s, m = r.get("state") or {}, r.get("meas") or {}
    room, screed, ta = _num(s.get("room")), _num(s.get("screed")), _num(m.get("outdoor"))
    if room is None or screed is None or ta is None or not r.get("ts"):
        return None
    try:
        t = pd.Timestamp(r["ts"]).timestamp()
    except (TypeError, ValueError):
        return None
    q = _num((r.get("energy") or {}).get("heat_kwh")) or 0.0
    return t, room, screed, ta, q, _num(r.get("target_eff", r.get("target")))


def simulate_curve(p: Any, room: float, screed: float, ta: np.ndarray, gain: np.ndarray, target: float,
                   bounds: Tuple[float, float]) -> np.ndarray:
    """0.79.0: heat per 10-min step of a heating curve – the supply temperature depends on the
    outdoor temperature alone (tuned so that the model house holds ``target`` with its base gain
    ``q0``) and meets the real day's gains: on a sunny or fire day the room and screed get warmer
    and the floor takes less heat, as a real curve-controlled floor does."""
    from . import model as tn
    tr, ts = float(room), float(screed)
    heat = np.zeros(len(ta))
    for k in range(len(ta)):
        q_ss = max(0.0, float(p.u) * (float(target) - float(ta[k])) - float(p.q0))
        outlet = float(target) + float(p.r) * q_ss + (q_ss / float(p.kw) if p.kw > 0 else 0.0)
        outlet = float(np.clip(outlet, bounds[0], bounds[1])) if q_ss > 0 else bounds[0]
        heat[k] = float(tn.planned_power(p, outlet, ts)) if q_ss > 0 else 0.0
        tr, ts = tn.step(p, tr, ts, ta[k], gain[k], heat[k])
    return heat


def replay_day(points: List[Tuple[float, float, float, float, float, Optional[float]]], p: Any,
               start: datetime, end: datetime) -> Optional[Dict[str, Any]]:
    """Heat controller C would have given on one day without storage, per UTC hour.

    ``points``: log rows as :func:`_row_point` gives them, sorted, covering ``start``…``end`` (the
    first row after ``end`` closes the last interval).  On a 10-min grid: the logged room, screed and
    outdoor temperature, the measured heat (from the logged energies); the gain that makes the
    model's room equation hold (fire, sun, people, airing, model error – all real); C runs from the
    first state with that gain (:func:`loadforecast.simulate_heat`).  The real heat runs through the
    same model; the difference of the heat stored at the end (``cs·Δscreed + cr·Δroom``) is added
    to C, spread over its hours.  None when the log covers less than ``REPLAY_MIN_COVER``."""
    from . import loadforecast
    from . import model as tn
    t0, t1 = start.timestamp(), end.timestamp()
    pts = [x for x in points if t0 - 1800.0 <= x[0] <= t1 + 1800.0]
    inside = [x for x in pts if t0 <= x[0] <= t1]
    if len(inside) < 3:
        return None
    ts_ = np.array([x[0] for x in pts])
    gaps = np.diff(ts_) / 3600.0
    covered = float(np.sum(np.clip(np.minimum(ts_[1:], t1) - np.maximum(ts_[:-1], t0), 0.0, None)
                           * (gaps <= REPLAY_MAX_GAP_H))) / 3600.0
    total_h = (t1 - t0) / 3600.0
    if covered < REPLAY_MIN_COVER * total_h or ts_[0] > t0 + 1800.0 or ts_[-1] < t1 - 1800.0:
        return None
    step_s = tn.STEP_H * 3600.0
    grid = np.arange(max(t0, ts_[0]), min(t1, ts_[-1]) + 1.0, step_s)
    if len(grid) < 4:
        return None
    room = np.interp(grid, ts_, [x[1] for x in pts])
    screed = np.interp(grid, ts_, [x[2] for x in pts])
    ta = np.interp(grid, ts_, [x[3] for x in pts])
    cum = np.interp(grid, ts_, np.cumsum([0.0] + [x[4] for x in pts[1:]]))     # heat logged since the 1st row
    n = len(grid) - 1
    q = np.diff(cum) / tn.STEP_H                                                # real heat per step [kW]
    flow = (screed[:-1] - room[:-1]) / p.r
    gain = p.cr * np.diff(room) / tn.STEP_H - flow + p.u * (room[:-1] - ta[:-1])
    tgs = [x[5] for x in inside if x[5] is not None]
    target = float(np.median(tgs)) if tgs else DEFAULT_TARGET
    heat_c = loadforecast.simulate_heat(p, float(room[0]), float(screed[0]), ta[:n], gain, target, 0.0,
                                        (float(config.CLAMP_MIN_ABS), float(config.CLAMP_MAX_ABS)))
    bounds = (float(config.CLAMP_MIN_ABS), float(config.CLAMP_MAX_ABS))
    heat_v = simulate_curve(p, float(room[0]), float(screed[0]), ta[:n], gain, target, bounds)
    a_r, a_s = float(room[0]), float(screed[0])
    for k in range(n):
        a_r, a_s = tn.step(p, a_r, a_s, ta[k], gain[k], q[k])

    def fair_hours(heat: np.ndarray) -> Tuple[Dict[str, float], float, float, float]:
        """Hourly kWh of a replayed heat series; the heat the real house holds more at the end
        (``cs·Δscreed + cr·Δroom``) is added, spread over the hours."""
        c_r, c_s = float(room[0]), float(screed[0])
        for k in range(n):
            c_r, c_s = tn.step(p, c_r, c_s, ta[k], gain[k], heat[k])
        stored = p.cs * (a_s - c_s) + p.cr * (a_r - c_r)        # > 0: the real house ends up warmer
        kwh = heat * tn.STEP_H
        total = float(np.sum(kwh))
        fair = max(0.0, total + stored)
        kwh = kwh * (fair / total) if total > 1e-6 else np.full(n, fair / n)
        hours: Dict[str, float] = {}
        for k in range(n):
            key = hour_key(pd.Timestamp(grid[k], unit="s", tz="UTC"))
            hours[key] = hours.get(key, 0.0) + float(kwh[k])
        return {k: round(v, 4) for k, v in hours.items()}, fair, total, float(stored)

    hours, fair, total, stored = fair_hours(heat_c)
    curve_hours, curve_fair, _, _ = fair_hours(heat_v)
    return {"hours": hours, "curve_hours": curve_hours, "c_kwh": round(fair, 2),
            "curve_kwh": round(curve_fair, 2),
            "c_raw_kwh": round(total, 2), "stored_kwh": round(stored, 2),
            "actual_kwh": round(float(np.sum(q) * tn.STEP_H), 2), "target": round(target, 2),
            "covered_h": round(covered, 2)}


def replay_pending(log_path: str, now: Optional[float] = None, force: bool = False) -> int:
    """Replay every finished local day of the log that has no replay yet (cheap when nothing to do)."""
    now = time.time() if now is None else now
    plan = load_plan()
    done = plan.setdefault("replay_days", {})
    redo = {d: done.pop(d) for d in [d for d, v in done.items()     # 0.79.0: again with the heating curve
                                     if (v or {}).get("status") == "ok" and "curve_kwh" not in v]}
    yesterday = _local_day(pd.Timestamp(now - 86400.0, unit="s", tz="UTC"))
    if not force and yesterday in done and not redo:
        return 0
    from .observer import active_params
    p, _ = active_params()
    pts = []
    for path in (log_path + ".1", log_path):
        for r in _state_rows(path):
            x = _row_point(r)
            if x is not None:
                pts.append(x)
    pts.sort(key=lambda x: x[0])
    days = sorted({_local_day(pd.Timestamp(x[0], unit="s", tz="UTC")) for x in pts})
    n = 0
    for day in days:
        start, end = _day_bounds(day)
        if day in done or end.timestamp() > now - 600.0:
            continue
        res = replay_day(pts, p, start, end)
        if res is None:
            done[day] = dict(redo[day], curve_kwh=None) if day in redo else {"status": "too_little_log"}
        else:
            for key, v in res.pop("hours").items():
                plan["hours"].setdefault(key, {})["cr"] = v
            for key, v in res.pop("curve_hours").items():
                plan["hours"].setdefault(key, {})["cv"] = v          # 0.79.0: heating-curve replay
            done[day] = dict(res, status="ok")
            n += 1
    for day, v in redo.items():
        done.setdefault(day, dict(v, curve_kwh=None))    # outside the log: kept, not tried again
    if yesterday not in done and _day_bounds(yesterday)[1].timestamp() <= now - 600.0:
        done[yesterday] = {"status": "no_log"}
    _write(PLAN_FILE, plan)
    if n:
        LOGGER.info("Statistics: controller C replayed for %d day(s)", n)
    return n


# ---------------------------------------------------------------------------
# Periods
# ---------------------------------------------------------------------------
def _period_key(key: str, period: str) -> str:
    t = datetime.strptime(key, "%Y-%m-%dT%H:00Z").replace(tzinfo=timezone.utc).astimezone()
    return {"day": t.strftime("%Y-%m-%d"), "month": t.strftime("%Y-%m"), "year": t.strftime("%Y")}[period]


def _ratio(a: float, b: float) -> Optional[float]:
    return round(a / b, 2) if b > 0.05 else None


def _day_cop_scale(st_hours: Dict[str, Any], curve: Any) -> Dict[str, float]:
    """Per local day: measured heating COP ÷ the COP line (heat-weighted), clipped – the line is a
    long-term mean; a humid frost day with many defrosts runs well below it (12.12.2026: 3.07
    measured against 4.5 on the line)."""
    from . import loadforecast
    acc: Dict[str, List[float]] = {}
    for key, r in st_hours.items():
        hh, eh, ta = float(r.get("hh") or 0.0), float(r.get("eh") or 0.0), _num(r.get("ta"))
        if hh <= 0.1 or eh <= 0.02 or ta is None:
            continue
        cop = loadforecast.cop_at(curve, ta)
        if not cop:
            continue
        a = acc.setdefault(_period_key(key, "day"), [0.0, 0.0])
        a[0] += hh / cop                                    # electricity the line expects
        a[1] += eh                                          # electricity measured
    lo, hi = COP_SCALE_RANGE
    return {d: float(np.clip(a[0] / a[1], lo, hi)) for d, a in acc.items() if a[1] >= 0.5}


def hour_price(price: float, feed_in: float, surplus_kwh: float, el_kwh: float) -> float:
    """0.79.0: price per kWh of an hour's heat-pump electricity: the share the PV surplus covers costs
    the feed-in tariff (the money not earned), the rest the grid price – as in the plan."""
    if el_kwh <= 1e-9 or surplus_kwh <= 0:
        return float(price)
    share = min(1.0, surplus_kwh / el_kwh)
    return float(price) * (1.0 - share) + float(feed_in) * share


def summary(period: str = "day", now: Optional[datetime] = None) -> Dict[str, Any]:
    """Aggregates per day / month / year (local time), newest first."""
    from . import loadforecast, storage
    from . import state as state_store
    from .observer import active_params
    period = period if period in PERIODS else "day"
    st, plan_store = load(), load_plan()
    plan = plan_store.get("hours") or {}
    p, _ = active_params()
    curve = loadforecast.cop_curve((state_store.load() or {}).get("load_forecast") or {}, now)
    tgs = [h["tg"] for h in plan.values() if h.get("tg") is not None]
    tg_default = float(np.median(tgs)) if tgs else DEFAULT_TARGET
    hours_st = st.get("hours") or {}
    scale = _day_cop_scale(hours_st, curve)
    feed = max(0.0, float(config.FEED_IN_TARIFF_EUR_KWH))
    agg: Dict[str, Dict[str, float]] = {}
    for key, r in hours_st.items():
        a = agg.setdefault(_period_key(key, period), {k: 0.0 for k in (
            "hours", "priced", "hh", "hw", "eh", "ew", "es", "cost_h", "cost_w", "cost_s", "curve_heat",
            "curve_el", "curve_cost", "c_hours", "c_heat", "c_el", "c_cost", "c_actual", "ta_sum", "ta_n", "pv_el")})
        pl = plan.get(key) or {}
        price = _num(pl.get("p"))
        a["hours"] += 1
        for k in ("hh", "hw", "eh", "ew", "es"):
            a[k] += float(r.get(k) or 0.0)
        ta = _num(r.get("ta"))
        if ta is not None:
            a["ta_sum"] += ta
            a["ta_n"] += 1
        cop = loadforecast.cop_at(curve, ta) if ta is not None else None
        cop = cop * scale.get(_period_key(key, "day"), 1.0) if cop else None
        cv = _num(pl.get("cv"))                          # 0.79.0: heating-curve replay of the day
        q = cv if cv is not None else storage.curve_heat(p.u, p.q0, _num(pl.get("tg")) or tg_default, ta)
        e_curve = q / cop if q is not None and cop else 0.0
        a["curve_heat"] += q or 0.0
        a["curve_el"] += e_curve
        cr = _num(pl.get("cr"))
        e_c = cr / cop if cr is not None and cop else None
        if cr is not None:
            a["c_heat"] += cr
            a["c_el"] += e_c or 0.0
        if price is None:
            continue
        eh, ew, es = (float(r.get(k) or 0.0) for k in ("eh", "ew", "es"))
        sur = float(r.get("sur") or 0.0)
        a["priced"] += 1
        a["pv_el"] += min(sur, eh + ew + es)
        pr = hour_price(price, feed, sur, eh + ew + es)
        a["cost_h"] += eh * pr
        a["cost_w"] += ew * pr
        a["cost_s"] += es * pr
        a["curve_cost"] += e_curve * hour_price(price, feed, sur, e_curve + ew + es)
        if e_c is not None:
            a["c_hours"] += 1
            a["c_cost"] += e_c * hour_price(price, feed, sur, e_c + ew + es)
            a["c_actual"] += eh * pr
    rows = []
    for k in sorted(agg, reverse=True)[:PERIODS[period]]:
        a = agg[k]
        cover = a["priced"] / a["hours"] if a["hours"] else 0.0
        costs = cover >= PRICE_COVER
        c_ok = costs and a["c_hours"] >= PRICE_COVER * a["hours"]

        def eur(v: float, ok: bool = costs) -> Optional[float]:
            return round(v, 2) if ok else None
        rows.append({
            "key": k, "hours": int(a["hours"]), "price_share": round(cover, 3),
            "outdoor": round(a["ta_sum"] / a["ta_n"], 1) if a["ta_n"] else None,
            "heat_heating_kwh": round(a["hh"], 1), "heat_dhw_kwh": round(a["hw"], 1),
            "el_heating_kwh": round(a["eh"], 1), "el_dhw_kwh": round(a["ew"], 1),
            "standby_kwh": round(a["es"], 2), "pv_el_kwh": round(a["pv_el"], 1), "cost_standby_eur": eur(a["cost_s"]),
            "az_heating": _ratio(a["hh"], a["eh"]), "az_dhw": _ratio(a["hw"], a["ew"]),
            "cost_heating_eur": eur(a["cost_h"]), "cost_dhw_eur": eur(a["cost_w"]),
            "price_heating_ct": round(100.0 * a["cost_h"] / a["eh"], 1) if costs and a["eh"] > 0.05 else None,
            "price_dhw_ct": round(100.0 * a["cost_w"] / a["ew"], 1) if costs and a["ew"] > 0.05 else None,
            "curve_heat_kwh": round(a["curve_heat"], 1), "curve_el_kwh": round(a["curve_el"], 1),
            "curve_cost_eur": eur(a["curve_cost"]),
            "savings_vs_curve_eur": eur(a["curve_cost"] - a["cost_h"]),
            "c_heat_kwh": round(a["c_heat"], 1) if a["c_hours"] or a["c_heat"] else None,
            "c_el_kwh": round(a["c_el"], 1) if a["c_heat"] else None,
            "c_cost_eur": eur(a["c_cost"], c_ok), "savings_vs_c_eur": eur(a["c_cost"] - a["c_actual"], c_ok),
        })
    days = plan_store.get("replay_days") or {}
    return {"period": period, "rows": rows, "configured": configured(), "running": running(),
            "last_run": st.get("last_run"), "hours": len(hours_st),
            "priced_hours": sum(1 for h in plan.values() if h.get("p") is not None),
            "replayed_days": sum(1 for v in days.values() if (v or {}).get("status") == "ok"),
            "price_cover_min": PRICE_COVER}
