"""Energy and cost statistics per day, month and year (0.75.0).

Per UTC hour the store ``stats_hours.json`` (in the profiles' data folder) keeps what was measured:

* heat and electricity for heating and for hot water (kWh) – a minute with the hot-water entity on
  counts as hot water, the rest as heating; heat is signed, so the heat a defrost takes back from
  the screed counts against heating;
* the outdoor mean.

A second store ``stats_plan_hours.json`` keeps per hour what the control loop knew: the grid price
(from the Tibber cache, from now on, and once from the log's plan rows), the heat controller C would
have given without storage (the plan's ``baseline_heat_kw[0]``), the plan's COP and the room target.

:func:`summary` adds per day / month / year (local time) the costs: actual, without storage
(controller C, where known) and along the heating curve (no controller, no storage, no PV:
``storage.curve_heat`` ÷ the measured hourly COP at that outdoor temperature × the hour's price),
the savings and the performance factors (TAZ / MAZ / JAZ).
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
VERSION = 1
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


def load() -> Dict[str, Any]:
    st = _read(STORE_FILE)
    return st if st.get("version") == VERSION else empty()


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
         "outdoor": str(config.OUTDOOR_TEMP_ENTITY_ID or ""), "dhw": str(config.DHW_STATUS_ENTITY or "")}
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
    heat = d["power_w"] / 60000.0
    el = d["el_w"].clip(lower=0.0) / 60000.0
    frame = pd.DataFrame({"hh": heat.where(~dhw, 0.0), "hw": heat.where(dhw, 0.0),
                          "eh": el.where(~dhw, 0.0), "ew": el.where(dhw, 0.0),
                          "ta": d["outdoor"], "n": 1.0})
    g = frame.groupby(frame.index.floor("h"))
    sums = g[["hh", "hw", "eh", "ew", "n"]].sum()
    ta = g["ta"].mean()
    out: Dict[str, Dict[str, float]] = {}
    for t, r in sums.iterrows():
        if r["n"] < MIN_HOUR_MINUTES:
            continue
        scale = 60.0 / float(r["n"])                    # a few missing minutes: the hour's mean
        rec = {k: round(float(r[k]) * scale, 4) for k in ("hh", "hw", "eh", "ew")}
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
    """Every cycle: the log backfill once, the current hour and the cached prices."""
    if not load_plan().get("log_backfilled"):
        backfill_from_log(log_path)
    plan = load_plan()
    changed = record_row(plan, row)
    changed = record_prices(plan, price_entries) > 0 or changed
    if changed:
        _prune(plan["hours"], datetime.fromtimestamp(now, tz=timezone.utc))
        _write(PLAN_FILE, plan)


# ---------------------------------------------------------------------------
# Periods
# ---------------------------------------------------------------------------
def _period_key(key: str, period: str) -> str:
    t = datetime.strptime(key, "%Y-%m-%dT%H:00Z").replace(tzinfo=timezone.utc).astimezone()
    return {"day": t.strftime("%Y-%m-%d"), "month": t.strftime("%Y-%m"), "year": t.strftime("%Y")}[period]


def _ratio(a: float, b: float) -> Optional[float]:
    return round(a / b, 2) if b > 0.05 else None


def summary(period: str = "day", now: Optional[datetime] = None) -> Dict[str, Any]:
    """Aggregates per day / month / year (local time), newest first."""
    from . import loadforecast, storage
    from . import state as state_store
    from .observer import active_params
    period = period if period in PERIODS else "day"
    st, plan = load(), load_plan().get("hours") or {}
    p, _ = active_params()
    curve = loadforecast.cop_curve((state_store.load() or {}).get("load_forecast") or {}, now)
    tgs = [h["tg"] for h in plan.values() if h.get("tg") is not None]
    tg_default = float(np.median(tgs)) if tgs else DEFAULT_TARGET
    agg: Dict[str, Dict[str, float]] = {}
    for key, r in (st.get("hours") or {}).items():
        a = agg.setdefault(_period_key(key, period), {k: 0.0 for k in (
            "hours", "priced", "hh", "hw", "eh", "ew", "cost_h", "cost_w", "curve_heat", "curve_el", "curve_cost",
            "c_hours", "c_heat", "c_cost", "c_actual", "ta_sum", "ta_n")})
        pl = plan.get(key) or {}
        price = _num(pl.get("p"))
        a["hours"] += 1
        for k in ("hh", "hw", "eh", "ew"):
            a[k] += float(r.get(k) or 0.0)
        ta = _num(r.get("ta"))
        if ta is not None:
            a["ta_sum"] += ta
            a["ta_n"] += 1
        q = storage.curve_heat(p.u, p.q0, _num(pl.get("tg")) or tg_default, ta)
        cop = loadforecast.cop_at(curve, ta) if ta is not None else None
        e_curve = q / cop if q is not None and cop else 0.0
        a["curve_heat"] += q or 0.0
        a["curve_el"] += e_curve
        if price is None:
            continue
        a["priced"] += 1
        a["cost_h"] += float(r.get("eh") or 0.0) * price
        a["cost_w"] += float(r.get("ew") or 0.0) * price
        a["curve_cost"] += e_curve * price
        c, ccop = _num(pl.get("c")), _num(pl.get("cop"))
        if c is not None and ccop:
            a["c_hours"] += 1
            a["c_heat"] += c
            a["c_cost"] += c / ccop * price
            a["c_actual"] += float(r.get("eh") or 0.0) * price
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
            "heat_kwh": round(a["hh"] + a["hw"], 1), "el_kwh": round(a["eh"] + a["ew"], 1),
            "az_heating": _ratio(a["hh"], a["eh"]), "az_dhw": _ratio(a["hw"], a["ew"]),
            "az": _ratio(a["hh"] + a["hw"], a["eh"] + a["ew"]),
            "cost_heating_eur": eur(a["cost_h"]), "cost_dhw_eur": eur(a["cost_w"]),
            "cost_eur": eur(a["cost_h"] + a["cost_w"]),
            "curve_heat_kwh": round(a["curve_heat"], 1), "curve_el_kwh": round(a["curve_el"], 1),
            "curve_cost_eur": eur(a["curve_cost"]),
            "savings_vs_curve_eur": eur(a["curve_cost"] - a["cost_h"]),
            "c_cost_eur": eur(a["c_cost"], c_ok), "savings_vs_c_eur": eur(a["c_cost"] - a["c_actual"], c_ok),
            "avg_price_ct": round(100.0 * (a["cost_h"] + a["cost_w"]) / (a["eh"] + a["ew"]), 1)
            if costs and a["eh"] + a["ew"] > 0.05 else None,
        })
    return {"period": period, "rows": rows, "configured": configured(), "running": running(),
            "last_run": st.get("last_run"), "hours": len(st.get("hours") or {}),
            "priced_hours": sum(1 for h in plan.values() if h.get("p") is not None),
            "price_cover_min": PRICE_COVER}
