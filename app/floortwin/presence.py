"""Nobody at home (0.114.0, under trial): the heat that is missing while the house is empty.

People, cooking, lamps and devices heat the house.  The daily pattern (:mod:`floortwin.gains`) holds what is
usual at an hour; a day on which nobody is there differs from it.  ``presence_entities`` (switched on:
``zone.home``, whose state is the number of persons at home) says so at once:

* **heat** [kW]: ``-kw · (away − usual(hour))``.  Only the deviation from the usual share of that hour counts,
  because the usual share is already in the daily pattern and in the house's parameters.  Its mean is 0, so
  neither the parameters nor the lasting part of the unexplained heat move.
* **forecast**: nobody knows when they come back.  The deviation of now is carried on with its own learned
  persistence (how much of it was left 1, 2, 3 … hours later); after that the usual day counts.

``kw`` is learned every night from the fit's windows.  It is used only when the room forecast 8 h ahead, started
while nobody was there, was better on days it was not learned from, with nothing but the state of that moment
known – and no worse over all windows.  An unknown state (unavailable) counts as usual.

The record begins when the option is set (:func:`begin`), never earlier: what a zone counts can have changed
before (one phone only, then two), and "nobody" of then would teach the wrong heat.  Nothing is read or stored
while the option is empty.
"""

from __future__ import annotations

import logging
import os
from datetime import datetime
from typing import Any, Dict, List, Optional, Tuple

import numpy as np
import pandas as pd

from . import config, gains, location
from . import data as tdd
from . import model as tn

LOGGER = logging.getLogger(__name__)

FILE = "presence.json"               # what was learned
HISTORY = "presence_history.json"    # state changes per entity
UNKNOWN = ("", "unavailable", "unknown", "none")
MIN_DAYS = 14.0                      # known presence needed
MIN_ABSENCES, MIN_ABSENCE_H = 5, 2.0
FOLDS = 5
TRAIN_EVERY, TEST_EVERY = 6, 6       # a window every ... grid steps (10 min)
MIN_WINDOWS = 100
EPS_KW = 0.2                         # step for the sensitivity
MAX_KW = 2.0
MIN_GAIN = 0.02                      # 8 h ahead, nobody there: at least this share better ...
GAIN_Z = 1.6                         # ... and this many standard errors of the two-day blocks, ...
MIN_BLOCKS = 5                       # ... of which there must be so many
TOLERANCE = 1.02                     # all windows 8 h and 24 h ahead may be worse by this at most
PERSIST_H = 24
_CACHE: Dict[str, Any] = {}


def entities() -> List[str]:
    raw = str(getattr(config, "PRESENCE_ENTITIES", "") or "")
    return [e.strip() for e in raw.replace(";", ",").split(",") if e.strip()]


def configured() -> bool:
    return bool(entities())


def somebody(state: Any) -> Optional[float]:
    """1 = somebody there, 0 = nobody, None = unknown.  A zone counts persons; a person can be in another zone."""
    s = str("" if state is None else state).strip().lower()
    if s in UNKNOWN:
        return None
    try:
        v = float(s)
    except ValueError:
        return 1.0 if s in ("home", "on", "true") else 0.0
    return (1.0 if v > 0 else 0.0) if np.isfinite(v) else None


def _away(there: np.ndarray) -> np.ndarray:
    """Entities (axis 0) → 1 where all of them say nobody, 0 where one says somebody, else NaN."""
    known = np.isfinite(there)
    return np.where((np.nan_to_num(there) > 0).any(axis=0), 0.0, np.where(known.all(axis=0), 1.0, np.nan))


# ---------------------------------------------------------------------------
# History
# ---------------------------------------------------------------------------
def _file(name: str) -> str:
    from .fit import data_dir
    return os.path.join(data_dir(), name)


def begin(now: float) -> None:
    """Start the record when the option is new or names other entities (every cycle, cheap)."""
    ents = entities()
    if not ents or _CACHE.get("begun") == (_file(HISTORY), ents):
        return
    from . import fit
    if (fit._read_json(_file(HISTORY)) or {}).get("entities") != ents:
        fit._write_json(_file(HISTORY), {"entities": ents, "from": float(now), "to": float(now), "events": {}})
        LOGGER.info("Presence: record of %s begins", ", ".join(ents))
    _CACHE["begun"] = (_file(HISTORY), ents)


def ingest(ha: Any, now: datetime) -> Dict[str, Any]:
    """Collect the state changes since the last run."""
    from . import fit
    ents, end = entities(), pd.Timestamp(now)
    begin(end.timestamp())
    old = fit._read_json(_file(HISTORY)) or {}
    first = end - pd.Timedelta(days=fit.window_days(end))
    events = {e: list((old.get("events") or {}).get(e) or []) for e in ents}
    t = max(first, pd.Timestamp(float(old["to"]), unit="s", tz="UTC"))
    while t < end:
        t_end = min(end, t + pd.Timedelta(days=7))
        raw = ha.get_history_bulk(ents, t.to_pydatetime(), t_end.to_pydatetime(), timeout=300)
        if raw is None:
            return {"status": "error", "reason": f"history request failed at {t.isoformat()}"}
        for history in raw:
            ent = next((r.get("entity_id") for r in history if r.get("entity_id")), None)
            if ent not in events:
                continue
            for r in history:
                ts = r.get("last_changed") or r.get("last_updated")
                if ts is None:
                    continue
                # the state at the start is older than the record: it counts from the start on
                at, v = max(tdd.utc(ts).timestamp(), t.timestamp()), somebody(r.get("state"))
                if not events[ent] or (at > events[ent][-1][0] and v != events[ent][-1][1]):
                    events[ent].append([at, v])
        t = t_end
    keep = first.timestamp()
    for e, ev in events.items():                      # the last change before the window still holds at its start
        n = sum(1 for at, _v in ev if at < keep)
        events[e] = ev[max(0, n - 1):]
    fit._write_json(_file(HISTORY), {"entities": ents, "from": old.get("from"), "to": end.timestamp(), "events": events})
    return {"status": "ok", "changes": sum(len(ev) for ev in events.values())}


def away_share(index: pd.DatetimeIndex) -> np.ndarray:
    """Share of each 10-min row (interval end) nobody was there; NaN = not known."""
    from . import fit
    old = fit._read_json(_file(HISTORY)) or {}
    if not len(index) or old.get("entities") != entities():
        return np.full(len(index), np.nan)
    minutes = np.array([x.timestamp() for x in index])[:, None] - 600.0 + 60.0 * (np.arange(10) + 0.5)
    there = []
    for e in entities():
        ev = (old.get("events") or {}).get(e) or []
        if not ev:
            return np.full(len(index), np.nan)
        at = np.array([x[0] for x in ev])
        v = np.array([np.nan if x[1] is None else x[1] for x in ev], dtype=float)
        k = np.searchsorted(at, minutes, side="right") - 1
        there.append(np.where((k >= 0) & (minutes <= float(old["to"])), v[np.maximum(k, 0)], np.nan))
    return _away(np.stack(there)).mean(axis=1)


# ---------------------------------------------------------------------------
# Learning
# ---------------------------------------------------------------------------
def _hours(index: pd.DatetimeIndex) -> np.ndarray:
    """Local hour of day in the middle of each row."""
    return np.asarray((index - pd.Timedelta(minutes=5)).tz_convert(location.tz()).hour)


def usual_share(away: np.ndarray, hours: np.ndarray) -> np.ndarray:
    """Usual share nobody is there, per local hour."""
    ok = np.isfinite(away)
    mean = float(away[ok].mean()) if ok.any() else 0.0
    return np.array([away[ok & (hours == h)].mean() if (ok & (hours == h)).any() else mean for h in range(24)])


def persistence(dev: np.ndarray) -> np.ndarray:
    """What is left of a deviation from the usual day after 0 … ``PERSIST_H`` hours (1 at first, never rising)."""
    out = [1.0]
    for h in range(1, PERSIST_H + 1):
        a, b = dev[:-6 * h], dev[6 * h:]
        ok = np.isfinite(a) & np.isfinite(b)
        den = float((a[ok] ** 2).sum())
        out.append(float((a[ok] * b[ok]).sum()) / den if den > 0 else 0.0)
    return np.minimum.accumulate(np.clip(out, 0.0, 1.0))


def absences(away: np.ndarray) -> int:
    """How often nobody was there for ``MIN_ABSENCE_H`` or longer."""
    edge = np.diff(np.r_[0, (np.nan_to_num(away) > 0.5).astype(int), 0])
    return int(((np.flatnonzero(edge < 0) - np.flatnonzero(edge > 0)) >= MIN_ABSENCE_H * 6).sum())


def _rest(persist: np.ndarray, n: int) -> np.ndarray:
    """Persistence per 10-min step ahead (0 beyond ``PERSIST_H``)."""
    return np.interp((np.arange(n) + 0.5) * tn.STEP_H, np.arange(len(persist)), persist, right=0.0)


def _cut(x: np.ndarray, starts: np.ndarray, n: int) -> np.ndarray:
    return np.stack([x[i + 1:i + 1 + n] for i in starts]) if len(starts) else np.empty((0, n))


def _pattern(coef: Optional[np.ndarray], t0: np.ndarray, n: int) -> Any:
    return 0.0 if coef is None else gains.basis(gains.step_hours(t0, n)) @ coef


def fit_kw(p: tn.TwoNodeParams, w: "tdd.Windows", dev: np.ndarray, coef: Optional[np.ndarray]) -> float:
    """Heat [kW] missing while nobody is there: least squares of the windows' room errors."""
    known = _pattern(coef, w.t0, tdd.HORIZON)
    base = tdd.predict(p, w, known + np.zeros_like(w.ta))
    a = (tdd.predict(p, w, known - EPS_KW * _cut(dev, w.starts, tdd.HORIZON)) - base) / EPS_KW
    den = float((a ** 2).sum())
    return float((a * (w.obs - base)).sum()) / den if den > 0 else 0.0


def check(g: pd.DataFrame, p: tn.TwoNodeParams, away: np.ndarray) -> Optional[Dict[str, Any]]:
    """Room error with and without presence on days not learned from; the forecast knows only the state at its start.

    ``mae_8h`` counts the windows that start while nobody is there: the others change by the usual share only
    and would water the result down.  ``all_8h`` and ``mae_24h`` count all of them."""
    from . import heatbalance as hb
    hours = _hours(g.index)
    dev = np.nan_to_num(away - usual_share(away, hours)[hours])
    starts = tdd.window_starts(g, g.index[0], g.index[-1], every=TRAIN_EVERY)
    if len(starts) < MIN_WINDOWS:
        return None
    t = np.array([x.timestamp() for x in g.index])
    edges = np.linspace(t[0], t[-1] + 1.0, FOLDS + 1)
    reach = 3600.0 * tn.STEP_H
    e8: List[np.ndarray] = []
    e24: List[np.ndarray] = []
    at: List[np.ndarray] = []
    empty: List[np.ndarray] = []
    kws: List[float] = []
    for lo, hi in zip(edges, edges[1:]):
        s = t[starts]
        train = tdd.Windows(g, starts[(s + tdd.HORIZON * reach < lo) | (s - tdd.WARMUP * reach > hi)])
        test = tdd.Windows(g, starts[(s >= lo) & (s + tdd.HORIZON * reach <= hi)][::max(1, TEST_EVERY // TRAIN_EVERY)])
        if len(train) < MIN_WINDOWS // 2 or not len(test):
            continue
        out = (t < lo) | (t > hi)                     # the usual day and the persistence without this period too
        u = usual_share(np.where(out, away, np.nan), hours)
        d = np.nan_to_num(away - u[hours])
        rest = persistence(np.where(out, away - u[hours], np.nan))
        coef = gains.fit_coefficients(p, train) if gains.enabled() else None
        kw = float(np.clip(fit_kw(p, train, d, coef), -MAX_KW, MAX_KW))
        kws.append(kw)
        known = _pattern(coef, test.t0, tdd.HORIZON) + np.zeros_like(test.ta)
        ahead = -kw * d[test.starts][:, None] * _rest(rest, tdd.HORIZON)
        e8.append(np.stack([np.abs(test.obs - tdd.predict(p, test, x))[:, -1] for x in (known, known + ahead)], axis=1))
        at.append(test.t0)
        empty.append(np.nan_to_num(away[test.starts]) > 0.5)
        days = hb.DayWindows(g, pd.Timestamp(lo, unit="s", tz="UTC"), pd.Timestamp(hi, unit="s", tz="UTC"), 2 * TEST_EVERY)
        if len(days):
            known = _pattern(coef, t[days.starts], hb.DAY) + np.zeros_like(days.ta)
            ahead = -kw * d[days.starts][:, None] * _rest(rest, hb.DAY)
            e24.append(np.stack([np.abs(days.errors(p, x))[:, -1] for x in (known, known + ahead)], axis=1))
    if len(e8) < 2:
        return None
    every, nobody = np.concatenate(e8), np.concatenate(empty)
    a8 = every[nobody]
    d8, block = a8[:, 0] - a8[:, 1], np.floor(np.concatenate(at)[nobody] / (2 * 86400.0)).astype(int)
    if len(np.unique(block)) < MIN_BLOCKS:
        return None
    m = np.array([d8[block == k].mean() for k in np.unique(block)])
    a24 = np.concatenate(e24).mean(axis=0) if e24 else np.array([np.nan, np.nan])
    whole = tdd.Windows(g, starts)
    coef = gains.fit_coefficients(p, whole) if gains.enabled() else None
    usual = usual_share(away, hours)
    return {"kw": fit_kw(p, whole, dev, coef), "kw_folds": kws, "usual": usual,
            "persist": persistence(away - usual[hours]),
            "mae_8h": a8.mean(axis=0), "all_8h": every.mean(axis=0), "mae_24h": a24,
            "gain": float(d8.mean()), "se": float(m.std(ddof=1) / np.sqrt(len(m)))}


def _why(r: Dict[str, Any], used: bool) -> str:
    """``ok``, or what speaks against using it."""
    if r["kw"] <= 0.0 or min(r["kw_folds"]) <= 0.0 or r["kw"] >= MAX_KW:
        return "implausible"                          # an empty house cannot be the warmer one
    if used:
        return "ok" if r["gain"] > 0.0 else "worse"
    if r["gain"] < MIN_GAIN * r["mae_8h"][0]:
        return "small"
    if not r["gain"] >= GAIN_Z * r["se"]:
        return "noise"
    for k in ("all_8h", "mae_24h"):
        if np.isfinite(r[k][0]) and r[k][1] > r[k][0] * TOLERANCE:
            return "worse"
    return "ok"


def nightly(ha: Any, store: pd.DataFrame, now: Optional[datetime] = None) -> Dict[str, Any]:
    """Collect the presence, learn the missing heat and decide whether the forecasts use it."""
    from . import fit, observer
    if not configured():
        return {"status": "skipped", "reason": "no presence entity"}
    ts = pd.Timestamp(now or fit._now())
    info = ingest(ha, ts.to_pydatetime()) if ha is not None else {"status": "ok"}
    if info["status"] != "ok":
        return info
    before = record() or {}
    g = fit.window_grid(store, ts)[0] if len(store) else store
    away = away_share(g.index)
    known = np.isfinite(away)
    if known.any():                                   # from the first known row on
        k = int(np.argmax(known))
        g, away, known = g.iloc[k:], away[k:], known[k:]
    out: Dict[str, Any] = {"status": "few_data", "used": False, "entities": entities(), "at": ts.isoformat(),
                           "days": round(float(known.sum()) / 144.0, 1), "absences": absences(away),
                           "away_share": round(float(np.nanmean(away)), 3) if known.any() else None}
    if out["days"] >= MIN_DAYS and out["absences"] >= MIN_ABSENCES:
        p, _source = observer.active_params()
        r = check(g, p, away)
        if r is not None:
            why = _why(r, bool(before.get("used")))
            out.update(status="ok", used=why == "ok", why=why, kw=round(r["kw"], 3),
                       kw_folds=[round(v, 3) for v in r["kw_folds"]],
                       usual=[round(float(v), 3) for v in r["usual"]], persist=[round(float(v), 3) for v in r["persist"]],
                       mae_8h=[round(float(v), 4) for v in r["mae_8h"]],
                       all_8h=[round(float(v), 4) for v in r["all_8h"]],
                       mae_24h=[round(float(v), 4) if np.isfinite(v) else None for v in r["mae_24h"]],
                       gain_8h=round(r["gain"], 4), gain_8h_se=round(r["se"], 4))
    fit._write_json(_file(FILE), out)
    LOGGER.info("Presence: %s", {k: out.get(k) for k in ("status", "why", "kw", "days", "absences", "mae_8h")})
    return out


# ---------------------------------------------------------------------------
# Control
# ---------------------------------------------------------------------------
def record() -> Optional[Dict[str, Any]]:
    """What was learned from the present entities, None before the first night."""
    from . import fit
    path = _file(FILE)
    try:
        key: Tuple[Any, ...] = (path, os.stat(path).st_mtime_ns)
    except OSError:
        return None
    if _CACHE.get("key") != key:
        _CACHE.update(key=key, rec=fit._read_json(path))
    rec = _CACHE["rec"]
    return rec if isinstance(rec, dict) and rec.get("entities") == entities() else None


def away_now(states: Dict[str, Any]) -> Optional[float]:
    """1 = nobody there now, 0 = somebody, None = unknown or switched off."""
    if not configured():
        return None
    there = [somebody(((states or {}).get(e) or {}).get("state")) for e in entities()]
    v = float(_away(np.array([[np.nan if x is None else x] for x in there]))[0])
    return v if np.isfinite(v) else None


def heat_kw(away: Optional[float], now: float) -> Optional[float]:
    """Heat [kW] against a usual day at this hour; None while it is not used, 0 with an unknown state."""
    rec = record() if configured() else None
    if not rec or not rec.get("used"):
        return None
    if away is None:
        return 0.0
    hour = pd.Timestamp(now, unit="s", tz="UTC").tz_convert(location.tz()).hour
    return -float(rec["kw"]) * (float(away) - float(rec["usual"][hour]))


def expected_steps(n: int, kw_now: Optional[float]) -> np.ndarray:
    """The heat of :func:`heat_kw` per 10-min step ahead."""
    rec = record() if kw_now else None
    if n <= 0 or not rec or not rec.get("persist"):
        return np.zeros(max(0, n))
    return float(kw_now or 0.0) * _rest(np.asarray(rec["persist"], dtype=float), n)
