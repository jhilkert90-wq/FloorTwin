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
from typing import Any, Callable, Dict, Iterable, List, Optional, Tuple

import numpy as np
import pandas as pd

from . import config, ctune, firesave, history_overlay
from . import data as tdd

LOGGER = logging.getLogger(__name__)

STORE_FILE = "stats_hours.json"
PLAN_FILE = "stats_plan_hours.json"
VERSION = 5                         # 0.90.0: cooling apart (hc / ec)
REPLAY_VERSION = 3                  # 0.91.0: C replay sees the outdoor forecast it would have had
REPLAY_MAX_STORED_SHARE = 0.5       # |stored heat| above this share of the day's heat: implausible
REPLAY_OLD_MAX_DEV = 0.2            # an old replay whose real heat differs more from the measured
REPLAY_MAX_FF_ERR_K = 5.0           # forecast error the replayed feed-forward takes at most
COOL_MIN_TA = 15.0                  # without a cooling signal: negative heat at this outdoor mean or above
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
        return out if isinstance(out, dict) and isinstance(out.get("hours") or {}, dict) else {}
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
    cut, end = hour_key(now - timedelta(days=KEEP_DAYS)), hour_key(now + timedelta(days=3))
    for k in [k for k in hours if k < cut or k > end]:          # later than tomorrow's prices: the clock was ahead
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


def cooling_fallback(rec: Dict[str, Any]) -> Dict[str, Any]:
    """0.90.0: an hour with a net negative floor heat at an outdoor mean of ``COOL_MIN_TA`` or above
    is cooling (a defrost does not happen there): its heat and electricity move to ``hc`` / ``ec``."""
    hh, ta = float(rec.get("hh") or 0.0), _num(rec.get("ta"))
    if hh < 0 and ta is not None and ta >= COOL_MIN_TA:
        rec = dict(rec, hc=round(float(rec.get("hc") or 0.0) + hh, 4),
                   ec=round(float(rec.get("ec") or 0.0) + float(rec.get("eh") or 0.0), 4), hh=0.0, eh=0.0)
    return rec


def hour_records(df: pd.DataFrame) -> Dict[str, Dict[str, float]]:
    """Minute frame (``power_w``, ``el_w``, ``outdoor``, optional ``dhw``, ``cool``) → per hour kWh of
    heat and electricity for heating / hot water / cooling and the outdoor mean.  Minutes without
    heat or electricity are left out; an hour needs ``MIN_HOUR_MINUTES`` valid minutes."""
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
    # 0.90.0: minutes the heating control reports cooling are neither heating nor hot water
    cool = (d["cool"].fillna(0.0) > 0.5) if "cool" in d else pd.Series(False, index=d.index)
    dhw = dhw & ~cool
    floor = (~dhw | (heat < 0)) & ~cool                  # 0.77.0: a defrost during DHW takes floor heat
    frame = pd.DataFrame({"hh": heat.where(floor, 0.0), "hw": heat.where(~floor & ~cool, 0.0),
                          "eh": el.where(~dhw & on & ~cool, 0.0), "ew": el.where(dhw, 0.0),
                          "es": el.where(~dhw & ~on & ~cool, 0.0), "hc": heat.where(cool, 0.0),
                          "ec": el.where(cool, 0.0), "ta": d["outdoor"], "n": 1.0})
    # 0.79.0: PV surplus (PV − household, as the plan) in kWh; the heat pump's electricity is
    # covered by it first and priced at the feed-in tariff
    pv = d["pv_w"].fillna(0.0) / 1000.0 if "pv_w" in d else pd.Series(0.0, index=d.index)
    frame["sur"] = (pv - max(0.0, float(config.HOUSEHOLD_POWER_OFFSET_KW))).clip(lower=0.0) / 60.0
    g = frame.groupby(frame.index.floor("h"))
    sums = g[["hh", "hw", "eh", "ew", "es", "hc", "ec", "sur", "n"]].sum()
    ta = g["ta"].mean()
    out: Dict[str, Dict[str, float]] = {}
    for t, r in sums.iterrows():
        if r["n"] < MIN_HOUR_MINUTES:
            continue
        scale = 60.0 / float(r["n"])                    # a few missing minutes: the hour's mean
        rec = {k: round(float(r[k]) * scale, 4) for k in ("hh", "hw", "eh", "ew", "es", "hc", "ec", "sur")}
        v = ta.get(t)
        rec["ta"] = None if v is None or not np.isfinite(v) else round(float(v), 2)
        out[hour_key(t)] = cooling_fallback(rec)
    return out


def _mode_events(raw: Any, entity_id: str) -> List[Tuple[pd.Timestamp, Optional[float]]]:
    """0.90.0: the heating control entity's history as 1 (cooling) / 0 (else) / None (unavailable)."""
    out: List[Tuple[pd.Timestamp, Optional[float]]] = []
    for history in raw or []:
        if next((r.get("entity_id") for r in history if r.get("entity_id")), None) != entity_id:
            continue
        for rec in history:
            ts, s = rec.get("last_changed") or rec.get("last_updated"), rec.get("state")
            if ts is None:
                continue
            t = pd.Timestamp(ts)
            t = t.tz_convert("UTC") if t.tzinfo else t.tz_localize("UTC")
            bad = s is None or str(s).strip().lower() in ("unavailable", "unknown", "")
            out.append((t, None if bad else (1.0 if config.climate_mode(s) == "cooling" else 0.0)))
    return out


def start_of_history() -> Optional[pd.Timestamp]:
    """The applied history import's start, else None (then the fit window)."""
    from .fit import import_start
    return import_start("statistics")


@history_overlay.area("statistics")
def update(ha_client: Any, now: Optional[datetime] = None, since: Optional[datetime] = None,
           reset: bool = False) -> Dict[str, Any]:
    """Fetch the history since the last run (first run: the import start or the fit window) and
    store the measured hours."""
    if not configured():
        return {"status": "skipped", "reason": "thermal power, electricity and outdoor temperature needed"}
    from .fit import parse_history
    ents = entities()
    mode_ent = str(config.HEATING_CONTROL_ENTITY or "")
    ids = list(ents.values()) + ([mode_ent] if mode_ent and mode_ent not in ents.values() else [])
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
        raw = ha_client.get_history_bulk(ids, (t - pd.Timedelta(hours=1)).to_pydatetime(),
                                         t_end.to_pydatetime(), timeout=300)
        if raw is None:
            break
        ev = parse_history(raw, ents)
        cols = {k: tdd.events_to_minutes(ev.get(k) or [], t, t_end) for k in ents}
        if mode_ent:
            cols["cool"] = tdd.events_to_minutes(_mode_events(raw, mode_ent), t, t_end)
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


def forget_import(end: float) -> Dict[str, Any]:
    """0.108.0: drop the hours the import gave (until ``end``); Home Assistant's own hours stay."""
    st = load()
    first = import_first()
    lo, hi = hour_key(pd.Timestamp(first or 0.0, unit="s", tz="UTC")), hour_key(pd.Timestamp(end, unit="s", tz="UTC"))
    gone = [k for k in st["hours"] if lo <= k <= hi]
    for k in gone:
        del st["hours"][k]
    _write(STORE_FILE, st)
    return {"status": "ok", "hours_removed": len(gone)}


def import_first() -> Optional[float]:
    from . import influx_import
    return (influx_import.load_manifest() or {}).get("from")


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


def exclusive(fn: Callable[[], Any], wait_s: float = 600.0) -> Any:
    """0.108.0: run ``fn`` in this thread while the hourly update stays away (both rewrite the store)."""
    global _THREAD
    until = time.monotonic() + wait_s
    while True:
        with _LOCK:
            if not running():
                _THREAD = threading.current_thread()
                break
        if time.monotonic() > until:
            return {"status": "error", "reason": "statistics update still running"}
        time.sleep(0.5)
    try:
        return fn()
    finally:
        _THREAD = None


def maybe_update(ha_client: Any, now: Optional[float] = None) -> bool:
    """Start the update in the background at most hourly (at once when a relearn is asked)."""
    global _THREAD, _LAST
    if not configured() or running():
        return False
    now = time.time() if now is None else now
    flag = os.path.join(_dir(), RELEARN_FLAG)
    relearn = os.path.exists(flag)
    if not relearn and _LAST is not None and 0.0 <= now - _LAST < UPDATE_EVERY_S:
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
            try:                                         # 0.136.0: the fireplace's hours
                firesave.update(ha_client, reset=relearn)
            except Exception:                            # never fatal, tried again in an hour
                LOGGER.warning("Fireplace hours not updated", exc_info=True)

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


def ff_hours() -> int:
    """Hours of outdoor forecast controller C's feed-forward averages (2 × screed time)."""
    return max(1, int(round(2 * ctune.gains()[2])))


def record_row(plan: Dict[str, Any], row: Dict[str, Any]) -> bool:
    """Controller C heat, the plan's COP, the price and the target of the row's clock hour (the
    first plan row of the hour counts; a price already known from the cache is kept).
    0.91.0: also ``fo`` – the mean outdoor forecast over the feed-forward window –, ``sv`` – the
    plan's own expected saving per day – and ``mx`` – the most heat the heat pump could give."""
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
    fc = [v for v in (_num(x) for x in (sto.get("outdoor") or [])[:ff_hours()]) if v is not None]
    if fc and "fo" not in h:
        h["fo"] = round(sum(fc) / len(fc), 2)
        changed = True
    sv = _num(sto.get("savings_eur_per_day"))
    if sv is not None and "sv" not in h:
        h["sv"] = round(sv, 3)
        changed = True
    tg = _num(row.get("target"))
    if tg is not None and "tg" not in h:
        h["tg"] = round(tg, 2)
        changed = True
    mx = sto.get("max_heat_kw_h") or []
    v = _num(mx[0]) if mx else None
    if v is not None and "mx" not in h:
        h["mx"] = round(v, 3)
        changed = True
    if "p" not in h and h.get("pr") is not None:
        h["p"] = h["pr"]
    return changed


def record_valve(plan: Dict[str, Any], row: Dict[str, Any]) -> bool:
    """0.132.1: ``vo`` – the return valves' open share at the hour's first cycle, with every storage mode;
    :func:`floortwin.valves.save_hours` replaces it with the hour's mean at night."""
    v = _num((row.get("meas") or {}).get("valve"))
    if v is None or not row.get("ts"):
        return False
    h = plan["hours"].setdefault(hour_key(row["ts"]), {})
    if "vo" in h:
        return False
    h["vo"] = round(v, 3)
    return True


def _log_rows(path: str) -> Iterable[Dict[str, Any]]:
    try:
        with open(path, encoding="utf-8", errors="replace") as fh:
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
    changed = record_valve(plan, row) or changed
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
        with open(path, encoding="utf-8", errors="replace") as fh:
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


def replay_day(points: List[Tuple[float, float, float, float, float, Optional[float]]], p: Any,
               start: datetime, end: datetime,
               measured: Optional[Dict[str, float]] = None,
               forecast: Optional[Dict[str, float]] = None) -> Optional[Dict[str, Any]]:
    """Heat controller C would have given on one day without storage, per UTC hour.

    ``points``: log rows as :func:`_row_point` gives them, sorted, covering ``start``…``end`` (the
    first row after ``end`` closes the last interval).  On a 10-min grid: the logged room, screed and
    outdoor temperature, the measured heat (0.90.0: the hour's measured floor heat from
    ``measured`` – ``stats_hours.json`` ``hh`` by hour key – else the logged energies); the gain that makes the
    model's room equation hold (fire, sun, people, airing, model error – all real); C runs from the
    first state with that gain (:func:`loadforecast.simulate_heat`).  The real heat runs through the
    same model; the difference of the heat stored at the end (``cs·Δscreed + cr·Δroom``) is added
    to C, spread over its hours.  None when the log covers less than ``REPLAY_MIN_COVER``.
    ``forecast`` (0.91.0, hour key → mean outdoor forecast over the feed-forward window, ``fo``):
    C's feed-forward sees that forecast's error instead of the real future, like the live
    controller did; hours without one keep the real future (``ff_share`` says how many had one)."""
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
    if measured:                     # 0.90.0: the log's energy field can be missing (2.12.2026: until 21:00)
        for k in range(n):
            v = measured.get(hour_key(pd.Timestamp(grid[k], unit="s", tz="UTC")))
            if v is not None:
                q[k] = float(v)                                                 # kWh in the hour = mean kW
    flow = (screed[:-1] - room[:-1]) / p.r
    gain = p.cr * np.diff(room) / tn.STEP_H - flow + p.u * (room[:-1] - ta[:-1])
    tgs = [x[5] for x in inside if x[5] is not None]
    target = float(np.median(tgs)) if tgs else DEFAULT_TARGET
    keys = [hour_key(pd.Timestamp(grid[k], unit="s", tz="UTC")) for k in range(n)]
    offset, ff_n = forecast_offsets(keys, ta[:n], forecast or {})
    heat_c = loadforecast.simulate_heat(p, float(room[0]), float(screed[0]), ta[:n], gain, target, 0.0,
                                        (float(config.CLAMP_MIN_ABS), float(config.CLAMP_MAX_ABS)),
                                        ff_offset=offset if ff_n else None)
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
            hours[keys[k]] = hours.get(keys[k], 0.0) + float(kwh[k])
        return {k: round(v, 4) for k, v in hours.items()}, fair, total, float(stored)

    hours, fair, total, stored = fair_hours(heat_c)
    actual = float(np.sum(q) * tn.STEP_H)
    out = {"hours": hours, "c_kwh": round(fair, 2), "c_raw_kwh": round(total, 2), "stored_kwh": round(stored, 2),
           "actual_kwh": round(actual, 2), "target": round(target, 2), "covered_h": round(covered, 2),
           "version": REPLAY_VERSION, "ff_share": round(ff_n / n, 3) if n else 0.0,
           "ff_err_k": round(float(np.mean(offset)), 2) if ff_n else 0.0}
    if actual > 5.0 and abs(stored) > REPLAY_MAX_STORED_SHARE * actual:
        out["implausible"] = True                # the stored-heat correction would dominate the day
    return out


def forecast_offsets(keys: List[str], ta: np.ndarray, forecast: Dict[str, float]) -> Tuple[np.ndarray, int]:
    """Per 10-min step: forecast − real outdoor mean over the feed-forward window, taken at the
    start of each hour with a forecast (``fo``) and held over the hour; the real mean uses the
    steps of the day that are there (at least half the window, else the hour before's error
    holds).  Clipped to ±``REPLAY_MAX_FF_ERR_K``.  Returns (offsets, steps with a forecast)."""
    from . import model as tn
    n = len(keys)
    w = max(1, int(round(ff_hours() / tn.STEP_H)))
    out = np.zeros(n)
    have = 0
    err = None
    k = 0
    while k < n:
        j = k
        while j < n and keys[j] == keys[k]:
            j += 1
        fo = forecast.get(keys[k])
        if fo is not None:
            end = min(n, k + w)
            if end - k >= w / 2 or err is None:
                err = float(np.clip(float(fo) - float(np.mean(ta[k:end])), -REPLAY_MAX_FF_ERR_K, REPLAY_MAX_FF_ERR_K))
            out[k:j] = err
            have += j - k
        k = j
    return out, have


def _measured_by_day(hours_st: Dict[str, Any]) -> Dict[str, float]:
    out: Dict[str, float] = {}
    for key, r in hours_st.items():
        d = _period_key(key, "day")
        out[d] = out.get(d, 0.0) + float(r.get("hh") or 0.0)
    return out


def replay_pending(log_path: str, now: Optional[float] = None, force: bool = False) -> int:
    """Replay every finished local day of the log that has no replay of the current
    ``REPLAY_VERSION`` yet (cheap when nothing to do).  0.90.0: days replayed before are replayed
    again with the measured heat; an old day the log no longer covers keeps its replay only while
    its real heat matches the measured heat."""
    now = time.time() if now is None else now
    plan = load_plan()
    done = plan.setdefault("replay_days", {})
    redo = {d: done.pop(d) for d in [d for d, v in done.items()
                                     if (v or {}).get("status") == "ok" and (v or {}).get("version") != REPLAY_VERSION]}
    yesterday = _local_day(pd.Timestamp(now - 86400.0, unit="s", tz="UTC"))
    if not force and yesterday in done and not redo:
        return 0
    for h in plan["hours"].values():            # 0.90.0: the heating curve is no replay any more
        h.pop("cv", None)
    from .observer import active_params
    p, _ = active_params()
    hours_st = load().get("hours") or {}
    measured = {k: float(r["hh"]) for k, r in hours_st.items() if r.get("hh") is not None}
    for path in (log_path + ".1", log_path):    # 0.91.0: forecast and planned saving of older hours
        for row in _log_rows(path):
            record_row(plan, row)
    forecast = {k: float(h["fo"]) for k, h in plan["hours"].items() if h.get("fo") is not None}
    pts = []
    for path in (log_path + ".1", log_path):
        for r in _state_rows(path):
            x = _row_point(r)
            if x is not None:
                pts.append(x)
    pts.sort(key=lambda x: x[0])
    days = sorted({_local_day(pd.Timestamp(x[0], unit="s", tz="UTC")) for x in pts})

    def drop_hours(day: str) -> None:
        start, end = _day_bounds(day)
        for key in list(plan["hours"]):
            t = datetime.strptime(key, "%Y-%m-%dT%H:00Z").replace(tzinfo=timezone.utc)
            if start <= t < end:
                plan["hours"][key].pop("cr", None)

    n = 0
    for day in days:
        start, end = _day_bounds(day)
        if day in done or end.timestamp() > now - 600.0:
            continue
        res = replay_day(pts, p, start, end, measured, forecast)
        if res is None:
            if day in redo:
                continue                         # judged below like a day outside the log
            done[day] = {"status": "too_little_log"}
            continue
        drop_hours(day)
        if res.pop("implausible", False):
            res.pop("hours")
            done[day] = dict(res, status="implausible")
            continue
        for key, v in res.pop("hours").items():
            plan["hours"].setdefault(key, {})["cr"] = v
        done[day] = dict(res, status="ok")
        n += 1
    by_day = _measured_by_day(hours_st)
    for day, v in redo.items():                  # outside the log: kept while it matches the measurement
        if day in done:
            continue
        m = by_day.get(day)
        a = _num((v or {}).get("actual_kwh"))
        if m is not None and m > 5.0 and (a is None or abs(a - m) > REPLAY_OLD_MAX_DEV * m):
            drop_hours(day)
            done[day] = dict(v, status="implausible", measured_kwh=round(m, 2))
        else:
            done[day] = dict(v, version=REPLAY_VERSION)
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


class ElModel:
    """0.90.0: electricity of an hour's heat for any of the three variants (real house, controller
    C, heating curve) – one model for all, so they differ only by their own heat.

    In frost (``dfprofile.FROST_MAX_C`` and below) the measured net COP per frequency of the defrost
    profile (:func:`dfprofile.el_curve`: whole defrost cycles, so static defrost losses are in it,
    and more power costs more); it fades into the COP line over the last ``storage.FROST_BLEND_K``
    as in the plan.  Above that, or without a calibrated profile, the learned COP line."""

    def __init__(self, curve: Any):
        from . import dfprofile, hpprofile
        self.curve = curve
        self._cache: Dict[float, Any] = {}
        self._df = self._res = None
        try:
            if config.STORAGE_COP_FROM_DEFROST_PROFILE:
                st, res = dfprofile.load(), hpprofile.fit(hpprofile.load())
                if res.get("calibrated") and dfprofile.calibrated(st):
                    self._df, self._res = st, res
        except Exception:                                # noqa: BLE001 - the COP line then
            LOGGER.debug("Statistics: defrost profile not usable", exc_info=True)

    @property
    def source(self) -> str:
        return "defrost_profile" if self._df is not None else "cop_line"

    def _el_curve(self, ta: float) -> Any:
        from . import dfprofile, hpprofile
        key = round(float(ta) * 2.0) / 2.0
        if key not in self._cache:
            c = None
            if self._df is not None and key <= dfprofile.FROST_MAX_C:
                try:
                    lim = hpprofile.heat_limits([key])
                    if lim:
                        f_low = float(lim["f_min_hz"][0])
                        c = dfprofile.el_curve(key, None, f_low, max(float(lim["f_high_hz"]), f_low),
                                               self._df, self._res)
                except Exception:                        # noqa: BLE001
                    c = None
            self._cache[key] = c
        return self._cache[key]

    def el(self, q: Optional[float], ta: Optional[float]) -> Optional[float]:
        """kWh of electricity for ``q`` kWh of floor heat in an hour at outdoor ``ta`` (None: unknown)."""
        from . import dfprofile, loadforecast
        from .storage import FROST_BLEND_K
        if q is None or ta is None:
            return None
        if q <= 0:
            return 0.0
        cop = loadforecast.cop_at(self.curve, ta) if self.curve else None
        line = q / cop if cop else None
        c = self._el_curve(ta)
        if not c:
            return line
        e = dfprofile.el_of(q, c)
        lo = dfprofile.FROST_MAX_C - FROST_BLEND_K
        if line is not None and ta > lo:
            w = min(1.0, (float(ta) - lo) / FROST_BLEND_K)
            e = (1.0 - w) * e + w * line
        return e


def day_factors(st_hours: Dict[str, Any], model: ElModel) -> Dict[str, float]:
    """Per local day: measured heating electricity ÷ the model's electricity for the measured heat,
    clipped – the model is a long-term mean; the factor brings it onto the day (a humid frost day
    with many defrosts: 3.07 measured against 4.5 on the line on 12.12.2026).  C and the curve get
    the same factor."""
    acc: Dict[str, List[float]] = {}
    for key, r in st_hours.items():
        hh, eh = float(r.get("hh") or 0.0), float(r.get("eh") or 0.0)
        if hh <= 0.1 or eh <= 0.02:
            continue
        e = model.el(hh, _num(r.get("ta")))
        if not e:
            continue
        a = acc.setdefault(_period_key(key, "day"), [0.0, 0.0])
        a[0] += e                                           # electricity the model expects
        a[1] += eh                                          # electricity measured
    lo, hi = COP_SCALE_RANGE
    return {d: float(np.clip(a[1] / a[0], lo, hi)) for d, a in acc.items() if a[1] >= 0.5 and a[0] > 0}


def hour_price(price: float, feed_in: float, surplus_kwh: float, el_kwh: float) -> float:
    """0.79.0: price per kWh of an hour's heat-pump electricity: the share the PV surplus covers costs
    the feed-in tariff (the money not earned), the rest the grid price – as in the plan."""
    if el_kwh <= 1e-9 or surplus_kwh <= 0:
        return float(price)
    share = min(1.0, surplus_kwh / el_kwh)
    return float(price) * (1.0 - share) + float(feed_in) * share


def _possible_hours(key: str, period: str, now: datetime) -> int:
    """Hours of a local day / month / year, up to ``now`` for the running one."""
    if period == "day":
        start = datetime.strptime(key, "%Y-%m-%d")
        end = start + timedelta(days=1)
    elif period == "month":
        start = datetime.strptime(key, "%Y-%m")
        end = (start + timedelta(days=32)).replace(day=1)
    else:
        start = datetime.strptime(key, "%Y")
        end = start.replace(year=start.year + 1)
    start, end = start.astimezone(), end.astimezone()
    end = min(end, now.astimezone())
    return max(0, int(round((end - start).total_seconds() / 3600.0)))


def split_day(c_el: float, c_cost: float, a_el: float, a_cost: float) -> Tuple[float, float]:
    """0.91.0: a day's saving against controller C (``c_cost − a_cost``) as (timing, quantity):
    timing = the real electricity × (C's mean price − the real mean price) – heat moved into cheaper
    hours; quantity = (C's electricity − the real electricity) × C's mean price – negative when
    charging the screed costs more electricity (COP, defrosts, losses).  The two add up exactly."""
    if c_el <= 1e-9 or a_el <= 1e-9:
        return 0.0, c_cost - a_cost
    pc, pa = c_cost / c_el, a_cost / a_el
    return a_el * (pc - pa), (c_el - a_el) * pc


def shift_bound(hours: List[Tuple[float, float, Optional[float]]], az: float) -> float:
    """0.91.0: upper bound of a day's storage saving without any loss: controller C's heat is moved
    from the dearest hours into the cheapest ones, as far as the heat pump's headroom there (most heat
    − C's heat) allows – greedy, which is optimal without losses and without the order in time –,
    priced at the price difference with the day's real heating COP ``az``.  ``hours``: (price C would
    pay per kWh, C's heat kWh, most heat kWh or None)."""
    if len(hours) < 2 or az <= 0:
        return 0.0
    src = sorted(([h[0], h[1]] for h in hours if h[1] > 0), key=lambda x: -x[0])
    snk = sorted(([h[0], max(0.0, h[2] - h[1])] for h in hours if h[2] is not None and h[2] > h[1]),
                 key=lambda x: x[0])
    gain, i, j = 0.0, 0, 0
    while i < len(src) and j < len(snk) and src[i][0] > snk[j][0]:
        m = min(src[i][1], snk[j][1])
        gain += m * (src[i][0] - snk[j][0])
        src[i][1] -= m
        snk[j][1] -= m
        if src[i][1] <= 1e-9:
            i += 1
        if snk[j][1] <= 1e-9:
            j += 1
    return gain / az


def fixed_price() -> Optional[float]:
    v = _num(getattr(config, "FIXED_PRICE_EUR_KWH", 0.0))
    return v if v is not None and v > 0 else None


def summary(period: str = "day", now: Optional[datetime] = None) -> Dict[str, Any]:
    """Aggregates per day / month / year (local time), newest first.

    0.90.0 – the three variants, each priced with the hour's price (Tibber, price sensor or the
    fixed price) and the PV surplus share at the feed-in tariff:

    * actual: measured electricity;
    * controller C without storage: the day's replay (real weather and gains), finished days only;
    * heating curve: heat strictly by the outdoor temperature (:func:`storage.curve_heat`, the loss
      at the room target minus the base gain; no sun, fire or PV), every hour; 0.132.1: plus the heat
      of open return valves (``kv`` × the hour's measured open share), which the other two contain.

    C and the curve get their electricity from :class:`ElModel` × the day factor
    (:func:`day_factors`).  Each saving compares with the actual cost over the same hours.
    0.91.0: the saving against C split into timing and quantity (:func:`split_day`), its loss-free
    upper bound (:func:`shift_bound`) and the saving the plans expected on those days (mean of their
    ``savings_eur_per_day``)."""
    from . import loadforecast, storage, valves
    from . import state as state_store
    from .observer import active_params
    period = period if period in PERIODS else "day"
    now = now or datetime.now(timezone.utc)
    st, plan_store = load(), load_plan()
    plan = plan_store.get("hours") or {}
    p, _ = active_params()
    curve = loadforecast.cop_curve((state_store.load() or {}).get("load_forecast") or {}, now)
    model = ElModel(curve)
    tgs = [h["tg"] for h in plan.values() if h.get("tg") is not None]
    tg_default = float(np.median(tgs)) if tgs else DEFAULT_TARGET
    hours_st = {k: (cooling_fallback(r) if "hc" not in r else r) for k, r in (st.get("hours") or {}).items()}
    factor = day_factors(hours_st, model)
    kv = max(0.0, float(getattr(p, "kv", 0.0) or 0.0)) if valves.configured() else 0.0
    shares = valves.load_hours() if kv > 0.0 else {}
    feed = max(0.0, float(config.FEED_IN_TARIFF_EUR_KWH))
    fixed = fixed_price()
    agg: Dict[str, Dict[str, Any]] = {}
    known: Dict[str, Dict[str, Any]] = {}            # 0.136.0: what the fireplace's savings need per hour
    per_day: Dict[str, Dict[str, Any]] = {}          # 0.91.0: the saving against C, split per day
    fields = ("hours", "priced", "fixed", "hh", "hw", "eh", "ew", "es", "hc", "ec", "eh_p", "ew_p", "cost_h",
              "cost_w", "cost_s", "curve_heat", "curve_el", "curve_cost", "curve_actual", "curve_hours",
              "c_hours", "c_heat", "c_el", "c_cost", "c_actual", "ta_sum", "ta_n", "pv_el")
    for key, r in hours_st.items():
        day = _period_key(key, "day")
        a = agg.setdefault(_period_key(key, period), dict({k: 0.0 for k in fields}, c_days=set()))
        pl = plan.get(key) or {}
        price = _num(pl.get("p"))                       # recorded from Tibber / the price sensor
        if price is None and fixed is not None:
            price = fixed
            a["fixed"] += 1
        a["hours"] += 1
        for k in ("hh", "hw", "eh", "ew", "es", "hc", "ec"):
            a[k] += float(r.get(k) or 0.0)
        ta = _num(r.get("ta"))
        if ta is not None:
            a["ta_sum"] += ta
            a["ta_n"] += 1
        k_day = factor.get(day, 1.0)
        share = _num(shares.get(key, pl.get("vo")))
        q_curve = storage.curve_heat(p.u, p.q0, _num(pl.get("tg")) or tg_default, ta, kv * (share or 0.0))
        e_curve = model.el(q_curve, ta)
        e_curve = e_curve * k_day if e_curve is not None else None
        if e_curve is not None:
            a["curve_heat"] += q_curve or 0.0
            a["curve_el"] += e_curve
        el3 = [float(r.get(k) or 0.0) for k in ("eh", "ew", "es")]
        sur_h = float(r.get("sur") or 0.0)
        known[key] = {"ta": ta, "tg": _num(pl.get("tg")) or tg_default, "need": q_curve, "day": k_day, "price": price,
                      "sur": sur_h, "used": sum(el3), "ew": el3[1],
                      "pw": None if price is None else hour_price(price, feed, sur_h, sum(el3))}
        cr = _num(pl.get("cr"))
        e_c = model.el(cr, ta) if cr is not None else None
        e_c = e_c * k_day if e_c is not None else None
        if e_c is not None:
            a["c_heat"] += cr
            a["c_el"] += e_c
        if price is None:
            continue
        eh, ew, es = (float(r.get(k) or 0.0) for k in ("eh", "ew", "es"))
        sur = float(r.get("sur") or 0.0)
        a["priced"] += 1
        a["eh_p"] += eh
        a["ew_p"] += ew
        a["pv_el"] += min(sur, eh + ew + es)
        pr = hour_price(price, feed, sur, eh + ew + es)
        a["cost_h"] += eh * pr
        a["cost_w"] += ew * pr
        a["cost_s"] += es * pr
        if e_curve is not None:
            a["curve_hours"] += 1
            a["curve_cost"] += e_curve * hour_price(price, feed, sur, e_curve + ew + es)
            a["curve_actual"] += eh * pr
        if e_c is not None:
            a["c_hours"] += 1
            a["c_cost"] += e_c * hour_price(price, feed, sur, e_c + ew + es)
            a["c_actual"] += eh * pr
            a["c_days"].add(day)
            d = per_day.setdefault(day, {"c_el": 0.0, "c_cost": 0.0, "a_el": 0.0, "a_cost": 0.0, "hh": 0.0,
                                         "eh": 0.0, "hours": [], "sv": [], "period": _period_key(key, period)})
            d["c_el"] += e_c
            d["c_cost"] += e_c * hour_price(price, feed, sur, e_c + ew + es)
            d["a_el"] += eh
            d["a_cost"] += eh * pr
            d["hh"] += float(r.get("hh") or 0.0)
            d["eh"] += eh
            mx = _num(pl.get("mx"))
            d["hours"].append((hour_price(price, feed, sur, e_c + ew + es), cr, mx))
            sv = _num(pl.get("sv"))
            if sv is not None:
                d["sv"].append(sv)
    for d in per_day.values():
        a = agg[d["period"]]
        t, q = split_day(d["c_el"], d["c_cost"], d["a_el"], d["a_cost"])
        a["save_t"] = a.get("save_t", 0.0) + t
        a["save_q"] = a.get("save_q", 0.0) + q
        az = d["hh"] / d["eh"] if d["eh"] > 0.5 else 0.0
        a["save_b"] = a.get("save_b", 0.0) + shift_bound(d["hours"], az)
        if d["sv"]:
            a["sv"] = a.get("sv", 0.0) + float(np.mean(d["sv"]))
            a["sv_days"] = a.get("sv_days", 0) + 1
    fire = _fire_savings(known, p, model, feed)
    fire_on = fire is not None and firesave.enabled()
    fire_of: Dict[str, List[Dict[str, float]]] = {}
    if fire_on:
        for key, rec in fire["saved"].items():
            fire_of.setdefault(_period_key(key, period), []).append(rec)
    rows = []
    for k in sorted(agg, reverse=True)[:PERIODS[period]]:
        a = agg[k]
        cover = a["priced"] / a["hours"] if a["hours"] else 0.0
        costs = cover >= PRICE_COVER
        c_ok = a["c_hours"] > 0 and (period != "day" or a["c_hours"] >= PRICE_COVER * a["hours"])
        v_ok = a["curve_hours"] >= PRICE_COVER * a["hours"] if a["hours"] else False

        def eur(v: float, ok: bool = costs) -> Optional[float]:
            return round(v, 2) if ok else None
        rows.append({
            "key": k, "hours": int(a["hours"]), "hours_possible": _possible_hours(k, period, now),
            "price_share": round(cover, 3), "fixed_price_hours": int(a["fixed"]),
            "outdoor": round(a["ta_sum"] / a["ta_n"], 1) if a["ta_n"] else None,
            "heat_heating_kwh": round(a["hh"], 1), "heat_dhw_kwh": round(a["hw"], 1),
            "el_heating_kwh": round(a["eh"], 1), "el_dhw_kwh": round(a["ew"], 1),
            "heat_cooling_kwh": round(-a["hc"], 1) if a["hc"] < -0.05 else None,
            "el_cooling_kwh": round(a["ec"], 1) if a["hc"] < -0.05 else None,
            "standby_kwh": round(a["es"], 2), "pv_el_kwh": round(a["pv_el"], 1), "cost_standby_eur": eur(a["cost_s"]),
            "az_heating": _ratio(a["hh"], a["eh"]), "az_dhw": _ratio(a["hw"], a["ew"]),
            "cost_heating_eur": eur(a["cost_h"]), "cost_dhw_eur": eur(a["cost_w"]),
            "price_heating_ct": round(100.0 * a["cost_h"] / a["eh_p"], 1) if costs and a["eh_p"] > 0.05 else None,
            "price_dhw_ct": round(100.0 * a["cost_w"] / a["ew_p"], 1) if costs and a["ew_p"] > 0.05 else None,
            "curve_heat_kwh": round(a["curve_heat"], 1), "curve_el_kwh": round(a["curve_el"], 1),
            "curve_cost_eur": eur(a["curve_cost"], v_ok), "curve_actual_eur": eur(a["curve_actual"], v_ok),
            "savings_vs_curve_eur": eur(a["curve_cost"] - a["curve_actual"], v_ok),
            "c_heat_kwh": round(a["c_heat"], 1) if a["c_hours"] or a["c_heat"] else None,
            "c_el_kwh": round(a["c_el"], 1) if a["c_heat"] else None,
            "c_days": len(a["c_days"]),
            "c_cost_eur": eur(a["c_cost"], c_ok), "c_actual_eur": eur(a["c_actual"], c_ok),
            "savings_vs_c_eur": eur(a["c_cost"] - a["c_actual"], c_ok),
            "save_timing_eur": eur(a.get("save_t", 0.0), c_ok), "save_qty_eur": eur(a.get("save_q", 0.0), c_ok),
            "save_bound_eur": eur(a.get("save_b", 0.0), c_ok),
            "save_planned_eur": eur(a.get("sv", 0.0), c_ok and a.get("sv_days", 0) > 0),
            **(firesave.totals(fire_of.get(k, []), PRICE_COVER, firesave.jacket()) if fire_on else {}),
        })
    days = plan_store.get("replay_days") or {}
    return {"period": period, "rows": rows, "configured": configured(), "running": running(),
            "last_run": st.get("last_run"), "hours": len(hours_st),
            "priced_hours": sum(1 for h in plan.values() if h.get("p") is not None),
            "replayed_days": sum(1 for v in days.values() if (v or {}).get("status") == "ok"),
            "implausible_days": sorted(d for d, v in days.items() if (v or {}).get("status") == "implausible"),
            "el_model": model.source, "fixed_price_eur_kwh": fixed,
            "price_cover_min": PRICE_COVER, "fire": {"water": firesave.jacket()} if fire_on else None,
            "fires": firesave.fires(fire["saved"], fire["hours"]) if fire is not None else []}


def _fire_savings(known: Dict[str, Dict[str, Any]], p: Any, model: ElModel, feed: float) -> Optional[Dict[str, Any]]:
    """0.136.0: what the fireplace saved per hour (:mod:`firesave`), also while the features are off (their cards)."""
    from . import state as state_store
    if not firesave.configured():
        return None
    hours = firesave.load()["hours"]
    try:
        saved = firesave.savings(hours, known, float(p.gfp), float(p.u), model.el,
                                 (state_store.load() or {}).get("dhw") or {}, feed)
    except Exception:                                    # noqa: BLE001 - the other statistics stay
        LOGGER.warning("Fireplace savings not calculated", exc_info=True)
        return None
    return {"hours": hours, "saved": saved}
