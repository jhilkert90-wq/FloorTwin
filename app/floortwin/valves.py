"""Switched circuits (0.42.0, universal since 0.53.0): return valves and room thermostats.

Owner 2026-12-05: the basement heating valve (``binary_sensor.keller_ug_hkv``) opens now and then
so the basement heats along.  Owner 2026-12-08: its cold return lowers the heat pump's whole
return and so the water of all other rooms; the screed measurement must go on; and it must work
for anyone with several room thermostats.  Every listed entity (on = its circuit flows) gets its
own learned effects, no role to set:

- ``kv`` [kW]: heat the circuit takes out of the modelled rooms while it flows – the mean extra
  heat-pump heat while it flows, at the same outdoor and supply temperature (:func:`matched_effect`;
  the room-temperature fit alone cannot tell it from ``q0``, 0.53.0 diagnosis);
- ``ret`` [K]: shift of the measured (mixed) return while it flows.

The fit grid keeps ``valve`` (any open) and, with several entities, ``valve_<i>`` per entity; the
model works with the *effective* share Σ kv_i·v_i / Σ kv_i (:func:`effective`) and ``p.kv`` = Σ kv_i,
so one entity is exactly the 0.42.0 model.  The observer uses the return the whole time, shifted
by Σ ret_i·v_i and with a wider error while a circuit switches (:func:`return_shift`).  The
forecasts take the effective open share per hour of day of the last ``PROFILE_DAYS`` days
(``two_node_data/valve_profile.json``).
"""

from __future__ import annotations

import json
import logging
import os
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional

import numpy as np
import pandas as pd

from . import config, history_overlay, location

LOGGER = logging.getLogger(__name__)

HOLD_S = 1800.0           # the return is less certain for this long after a circuit switched
PROFILE_DAYS = 14
STEADY_H = 48.0              # 0.121.0: a valve that has not moved for this long is expected to stay so
SAME_SHARE = 0.02            # ... and this much of the effective share is no movement
GLITCH_ROWS = 7              # 0.121.1: rows of 10 min for the median that hides short gaps in the history
PROFILE_FILE = "valve_profile.json"
HOURS_FILE = "valve_hours.json"  # 0.132.1: effective open share per past hour, for the statistics
HOURS_KEEP_DAYS = 4 * 366
# 0.53.0: direct estimate per entity (heating rows, no DHW / fireplace, the other circuits shut)
MIN_OPEN_HOURS = 20.0     # open hours needed for an estimate (as MIN_VALVE_HOURS of the fit)
MIN_BINS = 5              # outdoor × supply bins with both states
BIN_MIN_ROWS = 3          # rows per state in a bin
AT_BIN_K = 1.0
VL_BIN_K = 0.5
KV_RANGE = (0.0, 4.0)
RET_RANGE = (-2.0, 2.0)
NO_EFFECT_KW = 0.05       # below these the circuit has no measurable effect
NO_EFFECT_K = 0.1
VALVE_SIGMA_FACTOR = 2.0  # the return's error while a circuit switches


def entities() -> List[str]:
    raw = str(getattr(config, "RETURN_VALVE_ENTITIES", "") or "")
    return [e.strip() for e in raw.replace(";", ",").split(",") if e.strip()]


def configured() -> bool:
    return bool(entities())


def open_states(ha: Any, states: Dict[str, Any]) -> List[float]:
    """1.0 / 0.0 per listed entity (a missing entity counts as shut)."""
    out = []
    for ent in entities():
        try:
            out.append(1.0 if ha.get_state(ent, states, is_binary=True) else 0.0)
        except Exception:  # pragma: no cover - a missing entity counts as closed
            out.append(0.0)
    return out


def columns(store: pd.DataFrame) -> List[pd.Series]:
    """Open share per entity from the grid: ``valve_<i>`` with several entities, else ``valve``."""
    n = len(entities())
    if store is None or not len(store):
        return []
    if n > 1 and all(f"valve_{i}" in store for i in range(n)):
        return [store[f"valve_{i}"] for i in range(n)]
    return [store["valve"] if "valve" in store else pd.Series(0.0, index=store.index)]


def known_from() -> Optional[pd.Timestamp]:
    """Start of the real valve history: the data import may have derived the first entity from the
    basement temperature before the valve column begins (0.43.1); those rows teach nothing."""
    try:
        from . import influx_import
        if "house" in history_overlay.separated():        # 0.108.0: the store holds Home Assistant alone
            return None
        man = influx_import.load_manifest() or {}
    except Exception:  # pragma: no cover - never fatal
        return None
    tg = (man.get("targets") or {}).get("return_valve_entities") or {}
    if not tg.get("derived_from"):
        return None
    t = tg.get("real_from") or tg.get("to")
    return pd.Timestamp(float(t), unit="s", tz="UTC") if t is not None else None


def matched_effect(store: pd.DataFrame, i: int = 0) -> Dict[str, Any]:
    """Effect of entity ``i`` while it flows, against all circuits shut, at the same outdoor and
    supply temperature: ``kv`` = extra heat-pump heat [kW], ``ret`` = return shift [K]."""
    cols = columns(store)
    out: Dict[str, Any] = {"kv": 0.0, "ret": 0.0, "open_h": 0.0, "bins": 0, "status": "too_little"}
    if i >= len(cols):
        return out
    g = store
    need = [c for c in ("P", "RLT", "VLT", "AT") if c in g]
    if len(need) < 4:
        return out
    mask = g[need].notna().all(axis=1)
    for col, cond in (("heating", lambda x: x > 0.5), ("dhw", lambda x: x < 0.5), ("fireplace", lambda x: x < 0.5)):
        if col in g:
            mask &= cond(g[col].fillna(0.0 if col != "heating" else 1.0))
    start = known_from() if i == 0 else None
    if start is not None:
        mask &= g.index >= start
    v = cols[i].astype(float)
    mask &= v.notna() & ((v < 0.05) | (v > 0.95))
    for j, c in enumerate(cols):
        if j != i:
            mask &= c.fillna(0.0) < 0.05                       # the other circuits shut
    h = g[mask]
    op = v[mask] > 0.5
    out["open_h"] = round(float(op.sum()) / 6.0, 1)
    if out["open_h"] < MIN_OPEN_HOURS:
        return out
    b = pd.DataFrame({"at": (h["AT"] // AT_BIN_K), "vl": (h["VLT"] // VL_BIN_K), "op": op.to_numpy(),
                      "P": h["P"], "R": h["RLT"]})
    m = b.groupby(["at", "vl", "op"]).agg(P=("P", "mean"), R=("R", "mean"), n=("P", "size")).unstack("op")
    if ("n", True) not in m or ("n", False) not in m:
        return out
    m = m.dropna()
    m = m[(m[("n", True)] >= BIN_MIN_ROWS) & (m[("n", False)] >= BIN_MIN_ROWS)]
    out["bins"] = int(len(m))
    if len(m) < MIN_BINS:
        return out
    w = np.minimum(m[("n", True)], m[("n", False)]).astype(float)
    dp = float(((m[("P", True)] - m[("P", False)]) * w).sum() / w.sum())
    dr = float(((m[("R", True)] - m[("R", False)]) * w).sum() / w.sum())
    out.update(kv=round(float(np.clip(dp, *KV_RANGE)), 3), ret=round(float(np.clip(dr, *RET_RANGE)), 3),
               kv_raw=round(dp, 3), status="ok")
    return out


def _weights(per: List[Dict[str, Any]]) -> List[float]:
    kvs = [max(0.0, float(e.get("kv") or 0.0)) for e in per]
    tot = sum(kvs)
    return [k / tot for k in kvs] if tot > 0 else []


def effective(store: pd.DataFrame, prof: Optional[Dict[str, Any]] = None) -> pd.Series:
    """Effective open share per grid row: Σ kv_i·v_i / Σ kv_i (the model's ``valve``); any open
    while nothing is learned or with one entity."""
    cols = columns(store)
    prof = prof if prof is not None else (load_profile() or {})
    w = _weights(prof.get("entities") or [])
    if len(cols) <= 1 or len(w) != len(cols):
        return store["valve"].fillna(0.0) if "valve" in store else pd.Series(0.0, index=store.index)
    return sum(wi * c.fillna(0.0) for wi, c in zip(w, cols)).clip(0.0, 1.0)


def effective_now(open_list: List[float], prof: Optional[Dict[str, Any]] = None) -> float:
    if not open_list:
        return 0.0
    prof = prof if prof is not None else (load_profile() or {})
    w = _weights(prof.get("entities") or [])
    if len(open_list) == 1 or len(w) != len(open_list):
        return 1.0 if max(open_list) >= 0.5 else 0.0
    return float(min(1.0, sum(wi * o for wi, o in zip(w, open_list))))


def kv_total(prof: Optional[Dict[str, Any]] = None) -> Optional[float]:
    """Σ kv_i of the direct estimates (None before any estimate)."""
    prof = prof if prof is not None else (load_profile() or {})
    ents = prof.get("entities") or []
    if not ents or not any(e.get("status") == "ok" for e in ents):
        return None
    return round(sum(max(0.0, float(e.get("kv") or 0.0)) for e in ents), 3)


def return_shift(open_list: Optional[List[float]] = None, share: float = 0.0,
                 prof: Optional[Dict[str, Any]] = None) -> float:
    """Shift of the measured return [K] now: Σ ret_i·open_i; from an effective ``share`` alone
    (the fit's replay) the kv-weighted mean shift × share."""
    prof = prof if prof is not None else (load_profile() or {})
    ents = prof.get("entities") or []
    rets = [float(e.get("ret") or 0.0) for e in ents]
    if open_list is not None and len(open_list) == len(rets):
        return float(sum(r * o for r, o in zip(rets, open_list)))
    if not rets:
        return 0.0
    w = _weights(ents)
    ret = sum(wi * r for wi, r in zip(w, rets)) if w else rets[0] if len(rets) == 1 else max(rets, key=abs)
    return float(ret * share)


def _path() -> str:
    from .fit import data_dir
    return os.path.join(data_dir(), PROFILE_FILE)


def _steady(g: pd.Series) -> Dict[str, float]:
    """The present effective share and for how many hours it has not changed (0.121.0).

    0.121.1: a restart of Home Assistant leaves a minute without a value, which the grid counts as shut (0.9 in one
    row).  A median over an hour hides that, and a movement of up to half an hour with it."""
    g = g.rolling(GLITCH_ROWS, center=True, min_periods=1).median()
    value = float(g.iloc[-1])
    other = np.flatnonzero((g - value).abs().to_numpy() >= SAME_SHARE)
    since = g.index[int(other[-1]) + 1 if len(other) else 0]
    return {"value": round(value, 4), "hours": round((g.index[-1] - since).total_seconds() / 3600.0, 1)}


def learn_profile(store: pd.DataFrame, now: Optional[datetime] = None) -> Dict[str, Any]:
    """Per entity the direct estimates (:func:`matched_effect`) and the open share of the last
    ``PROFILE_DAYS`` days; the effective open share per hour of day (local time) for the forecasts."""
    if not configured() or store is None or not len(store) or "valve" not in store:
        return {"status": "skipped"}
    now_ts = pd.Timestamp(now or datetime.now(timezone.utc))
    recent = store[store.index >= now_ts - pd.Timedelta(days=PROFILE_DAYS)]
    cols = columns(store)
    ents = []
    for i, ent in enumerate(entities()):
        e = dict(matched_effect(store, i), entity=ent)
        if i < len(cols):
            c = cols[i][cols[i].index >= now_ts - pd.Timedelta(days=PROFILE_DAYS)].dropna()
            e["share"] = round(float(c.mean()), 4) if len(c) else None
        e["no_effect"] = bool(e["status"] == "ok" and e["kv"] < NO_EFFECT_KW and abs(e["ret"]) < NO_EFFECT_K)
        ents.append(e)
    prof = {"entities": ents}
    g = effective(recent, prof).dropna()
    if not len(g):
        return {"status": "skipped", "reason": "no valve data", "entities": ents}
    local = g.index.tz_convert(location.tz())           # 0.95.1: DST-aware (was the offset of now)
    by_hour = g.groupby(local.hour).mean()
    share = [round(float(by_hour.get(h, 0.0)), 4) for h in range(24)]
    out = {"status": "ok", "hourly_share": share, "mean_share": round(float(g.mean()), 4),
           "days": PROFILE_DAYS, "updated_at": now_ts.isoformat(), "entities": ents,
           "kv_total": kv_total(prof), "steady": _steady(g)}
    try:
        os.makedirs(os.path.dirname(_path()), exist_ok=True)
        with open(_path() + ".tmp", "w", encoding="utf-8") as fh:
            json.dump(out, fh)
        os.replace(_path() + ".tmp", _path())
    except OSError:  # pragma: no cover - logged, never fatal
        LOGGER.warning("Valve profile not saved", exc_info=True)
    return out


def save_hours(store: pd.DataFrame) -> int:
    """0.132.1: the measured effective open share of every clock hour of the grid, kept beyond the grid's
    range (``valve_hours.json``, {hour: share}).  Rows before the real valve history are left out."""
    if not configured() or store is None or not len(store) or "valve" not in store:
        return 0
    g = effective(store)[store["valve"].notna()]
    start = known_from()
    if start is not None:
        g = g[g.index >= start]
    if not len(g):
        return 0
    by_hour = g.groupby(g.index.tz_convert("UTC").floor("h")).mean()
    hours = load_hours()
    hours.update({t.strftime("%Y-%m-%dT%H:00Z"): round(float(v), 3) for t, v in by_hour.items()})
    cut = (by_hour.index[-1] - pd.Timedelta(days=HOURS_KEEP_DAYS)).strftime("%Y-%m-%dT%H:00Z")
    hours = {k: v for k, v in hours.items() if k >= cut}
    path = os.path.join(os.path.dirname(_path()), HOURS_FILE)
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path + ".tmp", "w", encoding="utf-8") as fh:
            json.dump(hours, fh)
        os.replace(path + ".tmp", path)
    except OSError:  # pragma: no cover - logged, never fatal
        LOGGER.warning("Valve hours not saved", exc_info=True)
    return len(by_hour)


def load_hours() -> Dict[str, float]:
    try:
        with open(os.path.join(os.path.dirname(_path()), HOURS_FILE), encoding="utf-8") as fh:
            out = json.load(fh)
        return out if isinstance(out, dict) else {}
    except (OSError, ValueError):
        return {}


_CACHE: Dict[str, Any] = {}


def load_profile() -> Optional[Dict[str, Any]]:
    """The stored profile (cached until the file changes – the fit's observer replay asks per row)."""
    path = _path()
    try:
        mtime = os.path.getmtime(path)
    except OSError:
        return None
    if _CACHE.get("key") == (path, mtime):
        return _CACHE.get("prof")
    try:
        with open(path, encoding="utf-8") as fh:
            prof = json.load(fh)
    except (OSError, ValueError):
        return None
    _CACHE.update(key=(path, mtime), prof=prof)
    return prof


def expected_steps(n: int, step_h: float, open_now: float, now: Optional[datetime] = None,
                   steady: bool = False) -> np.ndarray:
    """Expected open share per simulation step: the current state for the first hour, then the
    learned share of each hour of day (0 without a profile).

    ``steady`` (0.121.0): valves that have not moved for ``STEADY_H`` hours and still stand so are expected to
    stay.  The mean of 14 days took a valve open for eight days as 57 % open (owner's plan of 28.12.2026)."""
    out = np.zeros(n)
    if not configured() or n <= 0:
        return out
    learned = load_profile() or {}
    held = learned.get("steady") or {}
    if steady and float(held.get("hours") or 0.0) >= STEADY_H and abs(float(held["value"]) - open_now) < SAME_SHARE:
        return np.full(n, float(open_now))
    prof = learned.get("hourly_share") or [0.0] * 24
    start = now or datetime.now(timezone.utc)
    start = start if start.tzinfo else start.replace(tzinfo=timezone.utc)
    zone = location.tz()
    for k in range(n):
        t_h = (k + 0.5) * step_h
        out[k] = open_now if t_h < 1.0 else float(prof[(start + timedelta(hours=t_h)).astimezone(zone).hour])
    return out
