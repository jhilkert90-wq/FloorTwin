"""Defrost profile: net heat and net COP of whole defrost cycles (0.28.0).

An air source heat pump in frost weather does not deliver what its compressor profile says:
every defrost takes heat back from the floor and stops the heating for 10–25 minutes, and the
higher the compressor frequency, the faster the evaporator ices up (owner's NIBE,
2026-11-14…12-03: ~75 min between defrosts up to ~65 Hz, 30–40 min above; at 75 Hz and −2 °C
4.0–4.5 kW net instead of 6.4 kW).

A **defrost cycle** runs from the end of one defrost to the end of the next, with the compressor
running throughout and no hot water in between.  Per cycle: minutes, heat and electricity
(net, defrost included), the mean frequency, outdoor temperature and humidity (weather entity),
and the steady heat the compressor profile would have given at those frequencies.  The cycles
are collected in bins (``FREQ_BIN_HZ`` × ``TEMP_BIN_K`` × humidity class) and fade with
``profile_half_life_days`` (0 = never).  This gives per frequency, outdoor temperature and humidity

* ``net_factor`` = net heat / steady heat of the profile (1.0 above ``FROST_MAX_C``),
* ``net_cop`` = heat / electricity of the whole cycle.

The storage plan multiplies its per-hour min/max heat with the factor at the smallest and the
largest frequency (``storage_defrost_net_heat``); the drive turns the planned net heat into the
heat the compressor has to deliver while it runs (:func:`gross_for_net`).

Optional sensors (any brand that has them): the evaporator temperature
(``hp_evaporator_temperature_entity``) and the time to the next defrost
(``hp_time_to_defrost_entity``).  From them the profile learns, without brand rules, below which
evaporator temperature the countdown runs, how fast it counts, the start values, and at which
evaporator temperature defrosts start early (countdown not yet expired).  Without a defrost
sensor, defrosts are recognised by negative thermal power.
"""

from __future__ import annotations

import json
import logging
import math
import os
import threading
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Sequence

import numpy as np
import pandas as pd

from . import config, history_overlay
from . import data as tdd
from . import hpprofile
from . import units

LOGGER = logging.getLogger(__name__)

PROFILE_FILE = "defrost_profile.json"
VERSION = 4                 # 0.62.0: new humidity classes; 0.73.0: cycle parts; 0.73.1: relearn from the import
FREQ_BIN_HZ = 10.0
TEMP_BIN_K = 2.0
RH_CLASSES = ((90.0, "dry"), (96.0, "humid"), (101.0, "wet"))      # upper bounds [%] (0.62.0: was 85 / 93)
RH_CENTRES = ((85.0, "dry"), (93.0, "humid"), (98.0, "wet"))      # 0.62.0: blended between these
MAX_CYCLE_H = 12.0          # longer gaps between defrosts are no cycle
MIN_CYCLE_MIN = 15.0
MAX_DEFROST_MIN = 45.0      # a longer "defrost" is a stuck sensor or a gap in the data
FROST_MAX_C = 7.0           # above this outdoor temperature no defrost loss is assumed
NEG_KW = hpprofile.DEFROST_NEG_KW      # without a defrost sensor: heat below this ...
NEG_MIN = hpprofile.DEFROST_NEG_MIN    # ... for this many minutes while the compressor runs = defrost
COUNTDOWN_IDLE = 10000.0    # time-to-defrost values above this mean "not counting" (NIBE: 65535)
EARLY_CD_MIN = 5.0          # countdown still ≥ this at the defrost start = early (safety) defrost
FACTOR_RANGE = (0.3, 1.1)
MIN_BIN_WEIGHT = 1.5        # cycles (faded) a bin needs to count on its own
POOL_WEIGHT = 12.0          # 0.55.1: a thinner humidity-class bin is topped up with all classes
MAX_PER_CLASS = 200         # 0.111.2 (owner): stored defrosts per 10 Hz × 2 °C, the newest (was 400 in all)
MAX_UNCLASSED = 400         # ... of those without a frequency or temperature
LOOKBACK_H = MAX_CYCLE_H + 1.0


# ---------------------------------------------------------------------------
# Store
# ---------------------------------------------------------------------------
def _path() -> str:
    from . import fit
    return os.path.join(fit.data_dir(), PROFILE_FILE)


def empty() -> Dict[str, Any]:
    return {"version": VERSION, "last_ts": None, "bins": {}, "events": [], "cd_starts": [],
            "defrosts": 0, "events_full": True, "cycles": 0.0, "updated_at": None}


def load() -> Dict[str, Any]:
    try:
        with open(_path(), encoding="utf-8") as fh:
            st = json.load(fh)
    except (OSError, ValueError):
        return empty()
    if not isinstance(st, dict):
        return empty()
    if st.get("version") == 1:
        st = migrate_v1(st)
    if st.get("version") == 2:
        return migrate_v2(st)
    if st.get("version") == 3:
        return migrate_v3(st)
    return st if st.get("version") == VERSION else empty()


def migrate_v1(st: Dict[str, Any]) -> Dict[str, Any]:
    """0.62.0: the humidity classes changed (85 / 93 → 90 / 96 %).  The old class bins are added to
    the "na" bin of the same frequency and temperature – their data stays, the new classes are
    learned afresh."""
    bins: Dict[str, Any] = {}
    for key, b in (st.get("bins") or {}).items():
        try:
            kf, kt, _ = key.split("|")
        except ValueError:
            continue
        tgt = bins.setdefault(f"{kf}|{kt}|na", {k: 0.0 for k in SUMS})
        for k in SUMS:
            tgt[k] = float(tgt.get(k, 0.0)) + float(b.get(k, 0.0))
    out = dict(st, bins=bins, version=2)
    return out


def migrate_v2(st: Dict[str, Any]) -> Dict[str, Any]:
    """0.73.0: the bins also sum the parts of a cycle (heating phase, defrost).  The old bins stay
    in use with those sums at 0; ``relearn`` makes :func:`maybe_backfill` learn the whole window
    afresh once (the old file is replaced only when the new one is saved)."""
    bins = {key: {k: float(b.get(k, 0.0)) for k in SUMS} for key, b in (st.get("bins") or {}).items()}
    return dict(st, bins=bins, version=VERSION, relearn=True)


def migrate_v3(st: Dict[str, Any]) -> Dict[str, Any]:
    """0.73.1: the 0.73.0 relearn only read the fit window and dropped the imported history; learn
    once more from its start (:func:`relearn_since`)."""
    return dict(st, version=VERSION, relearn=True)


def relearn_since(st: Dict[str, Any]) -> Optional[datetime]:
    """0.73.1: where a relearn starts – the earliest of the applied history import's start, the
    oldest event and the oldest run start of the store it replaces (None: the fit window)."""
    found: List[pd.Timestamp] = []

    def add(v: Any) -> None:
        try:
            ts = pd.Timestamp(v)
        except (TypeError, ValueError):
            return
        if pd.isna(ts):
            return
        found.append(ts.tz_localize("UTC") if ts.tzinfo is None else ts.tz_convert("UTC"))

    try:
        from .fit import import_start
        add(import_start("heat_pump"))
    except Exception:                                    # noqa: BLE001 – no import: the store alone
        LOGGER.debug("No import manifest", exc_info=True)
    ev = st.get("events") or []
    if ev:
        add(ev[0].get("t"))
    add((st.get("last_run") or {}).get("from"))
    return min(found).to_pydatetime() if found else None


def save(st: Dict[str, Any]) -> None:
    path = _path()
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path + ".tmp", "w", encoding="utf-8") as fh:
        json.dump(st, fh, indent=1, default=float)
    os.replace(path + ".tmp", path)


def keep_per_class(rows: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """0.111.2: the newest ``MAX_PER_CLASS`` rows per frequency and outdoor temperature class, in
    order of time – a cold, busy week no longer pushes out the rare classes."""
    count: Dict[Any, int] = {}
    out = []
    for r in reversed(rows):
        f, at = r.get("f"), r.get("at")
        key = None if f is None or at is None else (_fbin(float(f)), _tbin(float(at)))
        count[key] = count.get(key, 0) + 1
        if count[key] <= (MAX_UNCLASSED if key is None else MAX_PER_CLASS):
            out.append(r)
    return out[::-1]


def entities() -> Dict[str, str]:
    m = {"freq": str(config.HP_COMPRESSOR_FREQUENCY_ENTITY or ""),
         "power_w": str(config.THERMAL_POWER_ENTITY_ID or ""),
         "el_w": str(config.POWER_CONSUMPTION_ENTITY or ""),
         "outdoor": str(config.OUTDOOR_TEMP_ENTITY_ID or ""),
         "dhw": str(config.DHW_STATUS_ENTITY or ""),
         "defrost": str(config.DEFROST_STATUS_ENTITY or ""),
         "bt16": str(config.HP_EVAPORATOR_TEMPERATURE_ENTITY or ""),
         "cd": str(config.HP_TIME_TO_DEFROST_ENTITY or "")}
    return {k: v for k, v in m.items() if v}


def configured() -> bool:
    """Air source heat pump with frequency, thermal power and outdoor temperature."""
    e = entities()
    return all(k in e for k in ("freq", "power_w", "outdoor")) and not config.HP_SOURCE_TEMPERATURE_ENTITY


def rh_class(rh: Optional[float]) -> str:
    if rh is None or not math.isfinite(rh):
        return "na"
    for hi, name in RH_CLASSES:
        if rh < hi:
            return name
    return "wet"


def _fbin(f: float) -> int:
    return int(math.floor(f / FREQ_BIN_HZ) * FREQ_BIN_HZ)


def _tbin(t: float) -> int:
    return int(math.floor(t / TEMP_BIN_K) * TEMP_BIN_K)


# ---------------------------------------------------------------------------
# Minutes -> defrosts -> cycles
# ---------------------------------------------------------------------------
def minute_frame(events: Dict[str, list], start, end, humidity: Optional[list] = None) -> pd.DataFrame:
    m = {k: tdd.events_to_minutes(v, start, end) for k, v in events.items()}
    df = pd.DataFrame(index=m["freq"].index)
    df["freq"] = m["freq"]
    df["heat_kw"] = m["power_w"] / 1000.0
    df["el_kw"] = m["el_w"] / 1000.0 if "el_w" in m else np.nan
    df["at"] = m["outdoor"]
    for k in ("dhw", "defrost"):
        df[k] = m[k] if k in m else np.nan
    for k in ("bt16", "cd"):
        df[k] = m[k] if k in m else np.nan
    df["rh"] = tdd.events_to_minutes(humidity, start, end) if humidity else np.nan
    return df


def defrost_flags(df: pd.DataFrame) -> pd.Series:
    """Defrost per minute: the sensor if it has data, otherwise negative heat while running."""
    if df["defrost"].notna().any():
        return df["defrost"].fillna(0.0) > 0.5
    return hpprofile.defrost_from_heat(df["heat_kw"], df["freq"])


def _events(flag: pd.Series) -> List[tuple]:
    f = flag.astype(int)
    d = f.diff().fillna(f.iloc[0] if len(f) else 0)
    starts = list(flag.index[d == 1])
    ends = list(flag.index[d == -1])
    out = []
    for s in starts:
        e = next((x for x in ends if x > s), None)
        if e is not None:
            out.append((s, e))
    return out


def cycles(df: pd.DataFrame, lo, hi) -> Dict[str, list]:
    """Defrost cycles ending in [lo, hi) plus defrost and countdown events (for the thresholds)."""
    lo, hi = pd.Timestamp(lo), pd.Timestamp(hi)
    flag = defrost_flags(df)
    evs = _events(flag)
    one = pd.Timedelta(minutes=1)
    out_cycles, out_events, cd_starts = [], [], []
    for i, (s, e) in enumerate(evs):
        if not (lo <= e < hi) or (e - s) > pd.Timedelta(minutes=MAX_DEFROST_MIN):
            continue
        pre = df.loc[s - pd.Timedelta(minutes=12):s - one]
        cd_before = df["cd"].loc[:s - one].dropna()
        cdv = float(cd_before.iloc[-1]) if len(cd_before) else None
        ev = {"t": s.isoformat(), "dur_min": (e - s).total_seconds() / 60.0,
              "at": _f(df["at"].loc[s]), "bt16_min": _f(pre["bt16"].min()) if len(pre) else None,
              "cd_before": cdv, "f": _f(pre["freq"].mean()) if len(pre) else None,
              "early": cdv is not None and EARLY_CD_MIN <= cdv < COUNTDOWN_IDLE}
        out_events.append(ev)
        if i == 0:
            continue
        ps, pe = evs[i - 1]
        if (s - pe) > pd.Timedelta(hours=MAX_CYCLE_H) or (pe - ps) > pd.Timedelta(minutes=MAX_DEFROST_MIN):
            continue
        w = df.loc[pe:e - one]
        between = df.loc[pe:s - one]
        if len(w) < MIN_CYCLE_MIN or len(between) == 0:
            continue
        if (between["freq"].fillna(0.0) <= hpprofile.RUNNING_HZ).any() or (between["dhw"].fillna(0.0) > 0.5).any():
            continue                                  # a stop or hot water: no clean cycle
        if w["heat_kw"].isna().mean() > 0.1:
            continue
        run = between[between["freq"] > hpprofile.RUNNING_HZ]
        el_known = w["el_kw"].notna().mean() >= 0.9
        # 0.73.0: the parts of the cycle – the heating phase after the recovery and the defrost itself
        heat_ph = between.loc[pe + pd.Timedelta(minutes=hpprofile.DEFROST_AFTER_MIN):]
        heat_ph = heat_ph[heat_ph["el_kw"].notna() & heat_ph["heat_kw"].notna()]
        dfr = df.loc[s:e - one]
        out_cycles.append({
            "end": e.isoformat(), "minutes": float(len(w)), "run_min": float(len(between)),
            "dfr_min": (e - s).total_seconds() / 60.0,
            "heat_kwh": float(w["heat_kw"].fillna(0.0).sum() / 60.0),
            "el_kwh": float(w["el_kw"].fillna(0.0).sum() / 60.0) if el_known else None,
            "f": float(run["freq"].mean()), "at": float(w["at"].mean()),
            "rh": _f(w["rh"].mean()), "bt16": _f(run["bt16"].mean()),
            "n": float(len(run)), "sf": float(run["freq"].sum()), "st": float(run["at"].sum()),
            "sft": float((run["freq"] * run["at"]).sum()),
            "run_minutes": float(len(heat_ph)), "run_heat_kwh": float(heat_ph["heat_kw"].sum() / 60.0),
            "run_el_kwh": float(heat_ph["el_kw"].sum() / 60.0),
            "dfr_heat_kwh": float(dfr["heat_kw"].fillna(0.0).sum() / 60.0),
            "dfr_el_kwh": float(dfr["el_kw"].fillna(0.0).sum() / 60.0) if el_known else None})
    cd = df["cd"]
    if cd.notna().any():
        prev = cd.shift()
        mask = (cd < COUNTDOWN_IDLE) & (prev >= COUNTDOWN_IDLE) & (df.index >= lo) & (df.index < hi)
        for t in df.index[mask.fillna(False)]:
            cd_starts.append({"t": t.isoformat(), "bt16": _f(df["bt16"].loc[t]), "value": _f(cd.loc[t]),
                              "at": _f(df["at"].loc[t]), "f": _f(df["freq"].loc[t])})
        restart = (cd < COUNTDOWN_IDLE) & (cd > 0) & (prev == 0) & (df.index >= lo) & (df.index < hi)
        for t in df.index[restart.fillna(False)]:
            cd_starts.append({"t": t.isoformat(), "bt16": _f(df["bt16"].loc[t]), "value": _f(cd.loc[t]),
                              "at": _f(df["at"].loc[t]), "f": _f(df["freq"].loc[t]), "after_defrost": True})
    return {"cycles": out_cycles, "events": out_events, "cd_starts": cd_starts}


def _f(v) -> Optional[float]:
    try:
        v = float(v)
    except (TypeError, ValueError):
        return None
    return v if math.isfinite(v) else None


# ---------------------------------------------------------------------------
# Bins
# ---------------------------------------------------------------------------
SUMS = ("w", "minutes", "run_min", "dfr_min", "heat_kwh", "el_kwh", "el_minutes", "n", "sf", "st", "sft",
        "run_minutes", "run_heat_kwh", "run_el_kwh", "dfr_heat_kwh", "dfr_el_kwh", "dfr_el_minutes")  # 0.73.0


def add_cycles(st: Dict[str, Any], cyc: Sequence[Dict[str, Any]]) -> int:
    # 0.95.1: a cycle without outdoor temperature (sensor unavailable the whole cycle) has no bin;
    # before, math.floor(nan) stopped the update and the same chunk failed on every retry
    cyc = [c for c in cyc if _f(c.get("f")) is not None and _f(c.get("at")) is not None]
    for c in cyc:
        key = f"{_fbin(c['f'])}|{_tbin(c['at'])}|{rh_class(c.get('rh'))}"
        b = st["bins"].setdefault(key, {k: 0.0 for k in SUMS})
        for k in SUMS:
            b.setdefault(k, 0.0)
        b["w"] += 1.0
        for k in ("minutes", "run_min", "dfr_min", "heat_kwh", "n", "sf", "st", "sft"):
            b[k] += float(c[k])
        if c.get("run_minutes"):
            for k in ("run_minutes", "run_heat_kwh", "run_el_kwh"):
                b[k] += float(c[k])
        b["dfr_heat_kwh"] += float(c.get("dfr_heat_kwh") or 0.0)
        if c.get("dfr_el_kwh") is not None:
            b["dfr_el_kwh"] += float(c["dfr_el_kwh"])
            b["dfr_el_minutes"] += float(c["minutes"])
        if c.get("el_kwh") is not None:
            b["el_kwh"] += float(c["el_kwh"])
            b["el_minutes"] += float(c["minutes"])
        st["cycles"] = float(st.get("cycles") or 0.0) + 1.0
    return len(cyc)


def fade(st: Dict[str, Any], days: float) -> None:
    hl = hpprofile.half_life_days()                     # option profile_half_life_days (0 = off)
    if days <= 0 or hl <= 0:
        return
    k = 0.5 ** (days / hl)
    for b in st["bins"].values():
        for key in SUMS:
            b[key] = float(b.get(key, 0.0)) * k
    st["cycles"] = float(st.get("cycles") or 0.0) * k


def _steady_kwh(b: Dict[str, Any], res: Dict[str, Any]) -> Optional[float]:
    """Steady heat the compressor profile gives over the bin's cycle minutes."""
    coef = res.get("coef") if res else None
    if not coef or b["n"] <= 0:
        return None
    a, bf, ct, d = (float(coef.get(k, 0.0)) for k in ("a", "b", "c", "d"))
    rate_sum = a * b["n"] + bf * b["sf"] + ct * b["st"] + d * b["sft"]     # Σ kW over running minutes
    return rate_sum / b["n"] * b["minutes"] / 60.0


def _agg(bins: List[Dict[str, Any]]) -> Dict[str, float]:
    out = {k: 0.0 for k in SUMS}
    for b in bins:
        for k in SUMS:
            out[k] += float(b.get(k, 0.0))
    return out


def _select(st: Dict[str, Any], f: float, t: float, rh: Optional[float],
            exact: bool = False) -> Optional[Dict[str, float]]:
    """Bins for (f, t, rh): same humidity class first, then any class; neighbours if thin.
    ``exact`` (0.62.0, the neighbour of the temperature blend): only this frequency and
    temperature bin – no borrowing from further bins, that is what the blend does itself."""
    fb, tb, rc = _fbin(f), _tbin(t), rh_class(rh)
    parsed = []
    for key, b in st.get("bins", {}).items():
        try:
            kf, kt, kr = key.split("|")
            parsed.append((int(kf), int(kt), kr, b))
        except ValueError:
            continue
    if rc != "na":
        own = _agg([b for kf, kt, kr, b in parsed if kf == fb and kt == tb and kr == rc])
        if own["w"] >= MIN_BIN_WEIGHT:
            if own["w"] < POOL_WEIGHT:            # 0.55.1: thin class bin → shrink to all classes
                rest = _agg([b for kf, kt, kr, b in parsed if kf == fb and kt == tb and kr != rc])
                if rest["w"] > 0:
                    k = min(1.0, (POOL_WEIGHT - own["w"]) / rest["w"])
                    own = {key: own[key] + k * rest[key] for key in SUMS}
            return own
    if exact:
        if rc != "na":
            cls = _agg([b for kf, kt, kr, b in parsed if kf == fb and kt == tb and kr == rc])
            if cls["w"] >= MIN_BIN_WEIGHT:
                return cls
        agg = _agg([b for kf, kt, kr, b in parsed if kf == fb and kt == tb])
        return agg if agg["w"] >= MIN_BIN_WEIGHT else None
    tiers = [lambda kf, kt, kr: kf == fb and kt == tb,
              lambda kf, kt, kr: kf == fb and abs(kt - tb) <= TEMP_BIN_K,
              lambda kf, kt, kr: abs(kf - fb) <= FREQ_BIN_HZ and abs(kt - tb) <= TEMP_BIN_K,
              lambda kf, kt, kr: abs(kf - fb) <= FREQ_BIN_HZ and abs(kt - tb) <= 2 * TEMP_BIN_K]
    for tier in tiers:
        sel = [b for kf, kt, kr, b in parsed if tier(kf, kt, kr)]
        agg = _agg(sel)
        if agg["w"] >= MIN_BIN_WEIGHT:
            return agg
    return None


def _mix(parts: List[tuple]) -> Optional[Dict[str, float]]:
    """Blend aggregates by weight; each is first scaled to unit bin weight so a big bin does not
    swamp a small neighbour (only the ratios matter to the callers)."""
    parts = [(a, w) for a, w in parts if a is not None and w > 0 and a.get("w", 0.0) > 0]
    if not parts:
        return None
    tot = sum(w for _, w in parts)
    out = {k: 0.0 for k in SUMS}
    for a, w in parts:
        s = w / tot / float(a["w"])
        for k in SUMS:
            out[k] += float(a[k]) * s
    return out


def _select_t(st: Dict[str, Any], f: float, t: float, rh: Optional[float]) -> Optional[Dict[str, float]]:
    """0.62.0: linear between the centres of the two neighbouring temperature bins."""
    tb = _tbin(t)
    c = tb + TEMP_BIN_K / 2.0
    other = c + TEMP_BIN_K if t >= c else c - TEMP_BIN_K
    w_other = min(1.0, abs(t - c) / TEMP_BIN_K)
    a = _select(st, f, c, rh)
    if w_other <= 0.0:
        return a
    b = _select(st, f, other, rh, exact=True)
    if a is None or b is None:
        return a if a is not None else b
    return _mix([(a, 1.0 - w_other), (b, w_other)])


def _rh_weights(rh: Optional[float]) -> List[tuple]:
    """(representative humidity, weight): linear between the class centres (0.62.0)."""
    if rh is None or not math.isfinite(rh):
        return [(None, 1.0)]
    cs = [c for c, _ in RH_CENTRES]
    if rh <= cs[0]:
        return [(cs[0], 1.0)]
    for lo, hi in zip(cs, cs[1:]):
        if rh <= hi:
            w = (rh - lo) / (hi - lo)
            return [(lo, 1.0 - w), (hi, w)]
    return [(cs[-1], 1.0)]


def _select_smooth(st: Dict[str, Any], f: float, t: float, rh: Optional[float]) -> Optional[Dict[str, float]]:
    """Bins for (f, t, rh) without steps (0.62.0, owner 2026-12-11: the planner's COP jumped by 0.5
    at the 2-K bin edges): temperature and humidity blended between neighbouring bins / classes."""
    pairs = _rh_weights(rh)
    if len(pairs) > 1:                                  # only classes with own data take part
        own = [(r, w) for r, w in pairs if _has_class(st, f, t, r)]
        pairs = own or [(rh, 1.0)]
    parts = [(_select_t(st, f, t, r), w) for r, w in pairs]
    return _mix(parts)


def _has_class(st: Dict[str, Any], f: float, t: float, rh: Optional[float]) -> bool:
    """A bin of this humidity class at this frequency and near this temperature has data."""
    rc = rh_class(rh)
    fb, tb = _fbin(f), _tbin(t)
    w = 0.0
    for key, b in st.get("bins", {}).items():
        try:
            kf, kt, kr = key.split("|")
        except ValueError:
            continue
        if kr == rc and int(kf) == fb and abs(int(kt) - tb) <= TEMP_BIN_K:
            w += float(b.get("w", 0.0))
    return w >= MIN_BIN_WEIGHT


def net_factor(f: float, t: float, rh: Optional[float] = None, st: Optional[Dict[str, Any]] = None,
               res: Optional[Dict[str, Any]] = None) -> Optional[float]:
    """Net heat of whole defrost cycles / steady heat of the profile (None = unknown)."""
    if t is None or f is None:
        return None
    if t > FROST_MAX_C:
        return 1.0
    st = st if st is not None else load()
    res = res if res is not None else hpprofile.fit(hpprofile.load())
    if not res.get("calibrated"):
        return None
    agg = _select_smooth(st, f, t, rh)
    if agg is None:
        return None
    steady_kwh = _steady_kwh(agg, res)
    if not steady_kwh or steady_kwh <= 0:
        return None
    return float(min(FACTOR_RANGE[1], max(FACTOR_RANGE[0], agg["heat_kwh"] / steady_kwh)))


def cycle_loss_kwh(f: float, t: float, rh: Optional[float] = None) -> Optional[float]:
    """Heat one typical defrost cycle loses against steady running (0.110.0; None = unknown)."""
    if f is None or t is None or t > FROST_MAX_C:
        return None
    agg = _select_smooth(load(), f, t, rh)               # blended to one cycle (weight 1)
    steady = _steady_kwh(agg, hpprofile.fit(hpprofile.load())) if agg else None
    return max(0.0, float(steady - agg["heat_kwh"]) / max(float(agg["w"]), 1e-9)) if steady else None


def net_cop(f: float, t: float, rh: Optional[float] = None, st: Optional[Dict[str, Any]] = None) -> Optional[float]:
    st = st if st is not None else load()
    agg = _select_smooth(st, f, t, rh)
    if agg is None or agg["el_kwh"] <= 0 or agg["el_minutes"] <= 0:
        return None
    heat = agg["heat_kwh"] * agg["el_minutes"] / max(agg["minutes"], 1e-9)
    return float(heat / agg["el_kwh"])


def cop_breakdown(f: Optional[float], t: Optional[float], rh: Optional[float] = None,
                  st: Optional[Dict[str, Any]] = None) -> Optional[Dict[str, Any]]:
    """0.73.0: why the COP over whole defrost cycles is lower than while the heat pump heats.

    ``steady_cop`` = heat / electricity of the heating phase (after the recovery, before the next
    defrost); per mean cycle its minutes, the defrost minutes and the defrost's heat (negative =
    taken back from the screed) and electricity.  ``heat_factor`` / ``el_factor`` compare the
    cycle's heat / electricity with the heating phase's rates over the whole cycle, so that
    ``cycle_cop = steady_cop × heat_factor ÷ el_factor``.  None without bins or electric data."""
    if f is None or t is None:
        return None
    st = st if st is not None else load()
    agg = _select_smooth(st, float(f), float(t), rh)
    if agg is None or agg["w"] <= 0:
        return None
    w = agg["w"]
    out: Dict[str, Any] = {"cycles": round(w, 1), "cycle_min": agg["minutes"] / w, "defrost_min": agg["dfr_min"] / w,
                           "defrost_heat_kwh": agg["dfr_heat_kwh"] / w, "frost": float(t) <= FROST_MAX_C}
    if agg["run_minutes"] <= 0 or agg["run_el_kwh"] <= 0 or agg["el_kwh"] <= 0 or agg["el_minutes"] <= 0:
        return None
    heat_rate = agg["run_heat_kwh"] / agg["run_minutes"]          # kWh per minute
    el_rate = agg["run_el_kwh"] / agg["run_minutes"]
    if heat_rate <= 0 or el_rate <= 0:
        return None
    share = agg["el_minutes"] / max(agg["minutes"], 1e-9)           # cycles with electric data
    heat_c = agg["heat_kwh"] * share
    el_c = agg["el_kwh"]
    mins = agg["el_minutes"]
    out.update(steady_cop=heat_rate / el_rate, cycle_cop=heat_c / el_c,
               heat_factor=heat_c / (heat_rate * mins), el_factor=el_c / (el_rate * mins),
               heat_kw=heat_rate * 60.0, defrost_el_kwh=(agg["dfr_el_kwh"] / agg["dfr_el_minutes"] * agg["minutes"] / w)
               if agg["dfr_el_minutes"] > 0 else None)
    return out


def calibrated(st: Optional[Dict[str, Any]] = None) -> bool:
    st = st if st is not None else load()
    return any(b["w"] >= MIN_BIN_WEIGHT for b in st.get("bins", {}).values())


def net_limits(temps: Sequence[float], humidity: Sequence[Optional[float]],
               gross: Dict[str, Any]) -> Dict[str, Any]:
    """Per-hour min/max heat of the compressor profile turned into net heat (defrost included)."""
    st, res = load(), hpprofile.fit(hpprofile.load())
    f_high = float(gross.get("f_high_hz") or 0.0)
    f_lows = list(gross.get("f_min_hz") or [])
    lo, hi, fl, fh, marg, elc = [], [], [], [], [], []
    for h, t in enumerate(temps):
        rh = humidity[h] if h < len(humidity) else None
        f_low = float(f_lows[h]) if h < len(f_lows) else f_high
        k_lo = net_factor(f_low, float(t), rh, st, res)
        k_hi = net_factor(max(f_high, f_low), float(t), rh, st, res)
        k_lo = 1.0 if k_lo is None else k_lo
        k_hi = 1.0 if k_hi is None else k_hi
        m = marginal_factors(float(t), rh, f_low, max(f_high, f_low), st, res)
        q_hi = max(float(gross["max_kw"][h]) * k_hi, float(gross["min_kw"][h]) * k_lo)
        if m and config.STORAGE_DEFROST_MARGINAL_COST:
            # 0.38.0: the most net heat may come below the highest frequency (wet frost weather:
            # 69 Hz gave 4.35 kW net, 77 Hz only 3.87 kW on the owner's NIBE)
            q_hi = max(q_hi, float(m[-1][0]))
        lo.append(round(float(gross["min_kw"][h]) * k_lo, 3))
        hi.append(round(q_hi, 3))
        fl.append(round(k_lo, 3))
        fh.append(round(k_hi, 3))
        marg.append(m)
        elc.append(el_curve(float(t), rh, f_low, max(f_high, f_low), st, res))     # 0.55.0
    out = dict(gross)
    out.update(min_kw=lo, max_kw=hi, gross_min_kw=list(gross["min_kw"]), gross_max_kw=list(gross["max_kw"]),
               defrost_factor_min=fl, defrost_factor_max=fh, marginal=marg, el_curve=elc)
    return out


MARGINAL_STEP_HZ = 5.0           # frequency grid of the marginal-cost curve (0.38.0)
MARGINAL_MAX = 4.0               # cap of the cost factor (thin bins must not make a segment absurd)


def _lower_hull(pts: List[tuple]) -> List[tuple]:
    """Lower convex hull of (x, y) points sorted by x (monotone chain)."""
    hull: List[tuple] = []
    for p in sorted(pts):
        while len(hull) >= 2:
            (x1, y1), (x2, y2) = hull[-2], hull[-1]
            if (x2 - x1) * (p[1] - y1) - (y2 - y1) * (p[0] - x1) <= 0:     # hull[-1] not below the chord
                hull.pop()
            else:
                break
        if hull and abs(p[0] - hull[-1][0]) < 1e-9:
            continue
        hull.append(p)
    return hull


def marginal_factors(t: Optional[float], rh: Optional[float], f_low: float, f_high: float,
                     st: Optional[Dict[str, Any]] = None,
                     res: Optional[Dict[str, Any]] = None) -> Optional[List[List[float]]]:
    """Defrost part of the marginal cost of net heat in one hour (0.38.0).

    Over the frequencies ``f_low``…``f_high`` the net heat of whole defrost cycles is
    steady heat × net factor.  The lower convex hull of (net kW, steady kW) gives how much more
    the compressor has to run for one more net kWh; divided by that ratio at the lowest
    frequency this is the cost factor of each piece: ``[[q_net_upto, factor], …]`` with factors
    ≥ 1 and non-decreasing (convex).  Near 0 °C in wet weather 60 → 70 Hz adds little net heat
    because the defrosts come much more often, so its factor is high.  The supply-temperature
    loss stays with ``cop_per_k``.  None above ``FROST_MAX_C``, without data or with < 2 points.
    """
    if t is None or t > FROST_MAX_C or f_high is None or f_low is None:
        return None
    st = st if st is not None else load()
    res = res if res is not None else hpprofile.fit(hpprofile.load())
    if not res.get("calibrated") or not calibrated(st):
        return None
    freqs = list(np.arange(float(f_low), float(f_high), MARGINAL_STEP_HZ)) + [float(f_high)]
    pts = []
    for f in freqs:
        g = hpprofile.heat_kw(res, float(f), float(t))
        k = net_factor(float(f), float(t), rh, st, res)
        if g is None or k is None or g <= 0:
            continue
        pts.append((float(g) * float(k), float(g)))
    eff, best = [], -1.0                              # drop points with less net heat for more running
    for q, g in sorted(pts, key=lambda v: v[1]):
        if q > best + 1e-9:
            eff.append((q, g))
            best = q
    if len(eff) < 2:
        return None
    hull = _lower_hull(eff)
    if len(hull) < 2 or hull[0][0] <= 0:
        return None
    ref = hull[0][1] / hull[0][0]                     # steady kWh per net kWh at the lowest point
    out: List[List[float]] = [[round(hull[0][0], 3), 1.0]]
    last = 1.0
    for (qa, ga), (qb, gb) in zip(hull, hull[1:]):
        m = (gb - ga) / (qb - qa) / ref
        last = min(MARGINAL_MAX, max(last, m))
        out.append([round(qb, 3), round(last, 3)])
    return out


def el_curve(t: Optional[float], rh: Optional[float], f_low: float, f_high: float,
             st: Optional[Dict[str, Any]] = None,
             res: Optional[Dict[str, Any]] = None) -> Optional[List[List[float]]]:
    """Electricity of net heat in one hour from the measured net COP per frequency (0.55.0).

    Owner 2026-12-09: price high power with what it really costs.  Over ``f_low``…``f_high`` each
    frequency gives net heat ``q = steady heat × net factor`` and electricity ``e = q / net COP``
    (whole defrost cycles: defrosts and the supply of that power included).  The lower convex hull
    of (q, e) is the cheapest way to make each net kW; returned as ``[[q_upto, kWh_el per kWh], …]``
    – the first piece 0…q₀ at e₀/q₀, then the hull slopes (non-decreasing, within 1/COP_MAX …
    1/COP_MIN).  None above ``FROST_MAX_C``, uncalibrated or with fewer than two points."""
    if t is None or t > FROST_MAX_C or f_high is None or f_low is None:
        return None
    st = st if st is not None else load()
    res = res if res is not None else hpprofile.fit(hpprofile.load())
    if not res.get("calibrated") or not calibrated(st):
        return None
    lo_slope, hi_slope = 1.0 / float(config.COP_MAX_VALUE), 1.0 / float(config.COP_MIN_VALUE)
    freqs = list(np.arange(float(f_low), float(f_high), MARGINAL_STEP_HZ)) + [float(f_high)]
    pts = []
    for f in freqs:
        g = hpprofile.heat_kw(res, float(f), float(t))
        k = net_factor(float(f), float(t), rh, st, res)
        c = net_cop(float(f), float(t), rh, st)
        if g is None or k is None or c is None or g <= 0 or c <= 0:
            continue
        q = float(g) * float(k)
        pts.append((q, q / float(c)))
    eff, best = [], -1.0                              # drop points with less heat for more electricity
    for q, e in sorted(pts, key=lambda v: v[1]):
        if q > best + 1e-9:
            eff.append((q, e))
            best = q
    if len(eff) < 2:
        return None
    hull = _lower_hull(eff)
    if len(hull) < 2 or hull[0][0] <= 0:
        return None
    last = min(hi_slope, max(lo_slope, hull[0][1] / hull[0][0]))
    out: List[List[float]] = [[round(hull[0][0], 3), round(last, 4)]]
    for (qa, ea), (qb, eb) in zip(hull, hull[1:]):
        last = min(hi_slope, max(last, (eb - ea) / (qb - qa)))
        out.append([round(qb, 3), round(last, 4)])
    return out


def el_of(q: float, curve: Sequence[Sequence[float]]) -> float:
    """Electricity [kW] of ``q`` net kW along an :func:`el_curve` (the last slope beyond it)."""
    el, prev, rest = 0.0, 0.0, max(0.0, float(q))
    for upto, m in curve:
        w = min(rest, max(0.0, float(upto) - prev))
        el += w * float(m)
        rest -= w
        prev = float(upto)
    return el + rest * float(curve[-1][1])


def gross_for_net(q_net: float, t: Optional[float], rh: Optional[float] = None,
                  st: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """Heat the compressor must deliver while it runs so that ``q_net`` arrives over whole
    defrost cycles; unchanged when the profiles do not know the conditions."""
    out = {"gross_kw": float(q_net), "factor": None}
    if q_net <= 0 or t is None or t > FROST_MAX_C:
        return out
    st = st if st is not None else load()
    res = hpprofile.fit(hpprofile.load())
    if not res.get("calibrated") or not calibrated(st):
        return out
    best = None
    for f in np.arange(15.0, 101.0, 1.0):
        g = hpprofile.heat_kw(res, float(f), float(t))
        k = net_factor(float(f), float(t), rh, st, res)
        if g is None or k is None:
            continue
        best = (g, k, float(f))
        if g * k >= q_net:
            break
    if best is None:
        return out
    g, k, f = best
    return {"gross_kw": round(float(q_net) / k, 3), "factor": round(k, 3), "freq_hz": f}


# ---------------------------------------------------------------------------
# Thresholds from the evaporator / countdown sensors (brand independent)
# ---------------------------------------------------------------------------
def _median(v: List[float]) -> Optional[float]:
    v = [x for x in v if x is not None]
    return round(float(np.median(v)), 1) if v else None


def thresholds(st: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    st = st if st is not None else load()
    ev = st.get("events") or []
    cds = [c for c in st.get("cd_starts") or [] if not c.get("after_defrost")]
    early = [e for e in ev if e.get("early")]
    timer = [e for e in ev if e.get("cd_before") is not None and not e.get("early")]
    starts = [c.get("value") for c in st.get("cd_starts") or []]
    return {
        "defrosts": max(int(st.get("defrosts") or 0), len(ev)),      # all seen
        "defrosts_stored": len(ev),
        "max_per_class": MAX_PER_CLASS,
        "events_full": bool(st.get("events_full")),     # False: the older ones are still to be added
        "countdown_below_c": _median([c.get("bt16") for c in cds]),
        "countdown_starts": len(cds),
        "countdown_start_min": _median(starts),
        "countdown_start_range": [min(starts), max(starts)] if starts else None,
        "early_defrosts": len(early),
        "early_evaporator_c": _median([e.get("bt16_min") for e in early]),
        "early_freq_hz": _median([e.get("f") for e in early]),
        "timer_evaporator_c": _median([e.get("bt16_min") for e in timer]),
        "defrost_minutes": _median([e.get("dur_min") for e in ev]),
    }


def live(states: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """Current evaporator temperature and minutes to the next defrost (if the sensors exist)."""
    out = {}
    for key, ent in (("evaporator_c", config.HP_EVAPORATOR_TEMPERATURE_ENTITY),
                     ("countdown", config.HP_TIME_TO_DEFROST_ENTITY)):
        if ent:
            try:
                st = states.get(ent) or {}
                v = _f(st.get("state"))
                out[key] = units.convert(ent, v, units.unit_of(st)) if v is not None else None
            except AttributeError:
                out[key] = None
    if not out:
        return None
    cd = out.pop("countdown", None)
    out["countdown_running"] = cd is not None and cd < COUNTDOWN_IDLE
    out["minutes_to_defrost"] = cd if out["countdown_running"] else None
    return out


# ---------------------------------------------------------------------------
# Summary (dashboard, log)
# ---------------------------------------------------------------------------
def summary(st: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    st = st if st is not None else load()
    res = hpprofile.fit(hpprofile.load())
    rows = []
    for key, b in sorted(st.get("bins", {}).items(), key=lambda kv: tuple(kv[0].split("|"))):
        if b["w"] < 0.5:
            continue
        kf, kt, kr = key.split("|")
        steady = _steady_kwh(b, res) if res.get("calibrated") else None
        hours = b["minutes"] / 60.0
        el_heat = b["heat_kwh"] * b["el_minutes"] / max(b["minutes"], 1e-9)
        rows.append({"freq_hz": int(kf), "temp_c": int(kt), "humidity": kr, "cycles": round(b["w"], 1),
                     "run_min": round(b["run_min"] / b["w"]), "defrost_min": round(b["dfr_min"] / b["w"], 1),
                     "net_kw": round(b["heat_kwh"] / hours, 2) if hours > 0 else None,
                     "steady_kw": round(steady / hours, 2) if steady and hours > 0 else None,
                     "net_factor": round(b["heat_kwh"] / steady, 2) if steady else None,
                     "net_cop": round(el_heat / b["el_kwh"], 2) if b["el_kwh"] > 0 else None,
                     "steady_cop": round(b["run_heat_kwh"] / b["run_el_kwh"], 2)
                     if b.get("run_el_kwh", 0.0) > 0 and b.get("run_heat_kwh", 0.0) > 0 else None})
    return {"rows": rows, "cycles": round(float(st.get("cycles") or 0.0), 1), "calibrated": calibrated(st),
            "thresholds": thresholds(st), "last_ts": st.get("last_ts"), "updated_at": st.get("updated_at"),
            "last_run": st.get("last_run")}


# ---------------------------------------------------------------------------
# Learning from the Home Assistant history
# ---------------------------------------------------------------------------
def _humidity(ha_client: Any, start, end) -> Optional[list]:
    ent = str(config.OPENWEATHERMAP_TEMP_ENTITY or "")
    if not ent or not hasattr(ha_client, "get_attribute_history"):
        return None
    raw = ha_client.get_attribute_history(ent, "humidity", start.to_pydatetime(), end.to_pydatetime(), timeout=300)
    if not raw:
        return None
    return [(pd.Timestamp(t).tz_convert("UTC") if pd.Timestamp(t).tzinfo else pd.Timestamp(t).tz_localize("UTC"), v)
            for t, v in raw]


def _chunk(ha_client: Any, ents: Dict[str, str], t, t_end, with_humidity: bool = True) -> Optional[Dict[str, list]]:
    """:func:`cycles` of the history in [t, t_end); {} without data, None when the fetch failed."""
    from .fit import parse_history
    back = pd.Timedelta(hours=LOOKBACK_H)
    raw = ha_client.get_history_bulk(list(ents.values()), (t - back).to_pydatetime(), t_end.to_pydatetime(),
                                     timeout=300)
    if raw is None:
        return None
    events = parse_history(raw, ents)
    if not (events.get("freq") and events.get("power_w") and events.get("outdoor")):
        return {}
    hum = _humidity(ha_client, t - back, t_end) if with_humidity else None
    return cycles(minute_frame(events, t - back, t_end, hum), t, t_end)


@history_overlay.area("heat_pump")
def add_old_events(ha_client: Any, now: Optional[datetime] = None) -> Dict[str, Any]:
    """0.111.2, once: add the defrosts and countdown starts older than the stored ones (only the last
    400 were kept).  The bins, and with them the plan, stay as they are."""
    st = load()
    end = {k: pd.Timestamp(st[k][0]["t"]) for k in ("events", "cd_starts") if st.get(k)}
    ents = entities()
    if st.get("events_full"):
        return {"status": "skipped"}
    if not end:                                    # never saw a defrost: nothing older either
        st["events_full"] = True
        save(st)
        return {"status": "ok", "defrosts": 0, "stored": 0}
    now_ts = pd.Timestamp(now or datetime.now(timezone.utc)).tz_convert("UTC")
    start = now_ts - pd.Timedelta(days=int(config.TWO_NODE_FIT_WINDOW_DAYS))
    known = relearn_since(st)
    t = (min(start, pd.Timestamp(known)) if known else start).floor("min")
    stop = max(end.values()).ceil("min")
    found: Dict[str, list] = {"events": [], "cd_starts": []}
    while t < stop:
        t_end = min(stop, t + pd.Timedelta(days=1))
        res = _chunk(ha_client, ents, t, t_end, with_humidity=False)
        if res is None:
            return {"status": "error", "to": t.isoformat()}        # tried again later
        for k in found:
            found[k] += res.get(k) or []
        t = t_end
    st = load()                                    # the daily update may have saved in between
    for k, rows in found.items():
        cur = st.get(k) or []
        first = pd.Timestamp(cur[0]["t"]) if cur else None
        # a defrost one minute off (another source of the same history) is the same one
        old = [r for r in rows if first is None or pd.Timestamp(r["t"]) < first - pd.Timedelta(minutes=5)]
        if k == "events":
            st["defrosts"] = len(old) + len(cur)
        st[k] = keep_per_class(old + cur)
    st["events_full"] = True
    save(st)
    info = {"status": "ok", "defrosts": st["defrosts"], "stored": len(st["events"])}
    LOGGER.info("Defrost profile, older defrosts added: %s", info)
    return info


@history_overlay.area("heat_pump")
def update(ha_client: Any, now: Optional[datetime] = None, since: Optional[datetime] = None,
           reset: bool = False) -> Dict[str, Any]:
    """Fetch the history since the last run (first run: the fit window) and learn the cycles.

    ``since`` / ``reset`` (0.40.0): as :func:`floortwin.hpprofile.update`."""
    if not configured():
        return {"status": "skipped", "reason": "air source heat pump with frequency, thermal power and "
                                               "outdoor temperature needed"}
    ents = entities()
    now = now or datetime.now(timezone.utc)
    st = empty() if reset else load()
    end = pd.Timestamp(now).tz_convert("UTC") if pd.Timestamp(now).tzinfo else pd.Timestamp(now, tz="UTC")
    end = end.floor("min") - pd.Timedelta(minutes=5)
    window = pd.Timedelta(days=int(config.TWO_NODE_FIT_WINDOW_DAYS))
    start = pd.Timestamp(st["last_ts"]) if st.get("last_ts") else end - window
    start = max(start, end - window)
    if since is not None:
        start = min(start, pd.Timestamp(since).tz_convert("UTC") if pd.Timestamp(since).tzinfo
                    else pd.Timestamp(since, tz="UTC")).floor("min")
    if st.get("last_ts"):
        fade(st, (end - pd.Timestamp(st["last_ts"])).total_seconds() / 86400.0)
    added, chunks, t = 0, 0, start
    while t < end:
        t_end = min(end, t + pd.Timedelta(days=1))
        res = _chunk(ha_client, ents, t, t_end)
        if res is None:
            break
        if res:
            added += add_cycles(st, res["cycles"])
            st["defrosts"] = max(int(st.get("defrosts") or 0), len(st.get("events") or [])) + len(res["events"])
            st["events"] = (st.get("events") or []) + res["events"]
            st["cd_starts"] = (st.get("cd_starts") or []) + res["cd_starts"]
        chunks += 1
        st["last_ts"] = t_end.isoformat()
        t = t_end
    st["events"] = keep_per_class(st.get("events") or [])
    st["cd_starts"] = keep_per_class(st.get("cd_starts") or [])
    st["updated_at"] = datetime.now(timezone.utc).isoformat()
    info = {"status": "ok" if t >= end else "error", "from": start.isoformat(), "to": t.isoformat(),
            "chunks": chunks, "cycles_added": added}
    st["last_run"] = info
    save(st)
    LOGGER.info("Defrost profile: %s", info)
    return info


_LOCK = threading.Lock()
_THREAD: Optional[threading.Thread] = None
_LAST_TRY: Optional[float] = None
RETRY_S = 3600.0


def maybe_backfill(ha_client: Any) -> bool:
    """First start: learn the defrost cycles of the old history right away (background).  0.111.2: a
    store that kept only the last 400 defrosts gets the older ones once."""
    global _THREAD, _LAST_TRY
    st0 = load() if configured() else {}
    relearn = bool(st0.get("relearn"))                 # 0.73.0: old store → learn afresh once ...
    since = relearn_since(st0) if relearn else None    # 0.73.1: ... from the start of the history
    old_events = bool(st0.get("last_ts")) and not relearn and not st0.get("events_full")
    if not configured() or (st0.get("last_ts") and not relearn and not old_events) or (_THREAD is not None and _THREAD.is_alive()):
        return False
    now = datetime.now(timezone.utc).timestamp()
    if _LAST_TRY is not None and 0.0 <= now - _LAST_TRY < RETRY_S:
        return False
    with _LOCK:
        if _THREAD is not None and _THREAD.is_alive():
            return False
        _LAST_TRY = now

        def _run():
            try:
                if old_events:
                    add_old_events(ha_client)
                else:
                    update(ha_client, since=since, reset=relearn)
            except Exception:                    # pragma: no cover - logged, never fatal
                LOGGER.exception("Defrost profile backfill failed")

        _THREAD = threading.Thread(target=_run, name="defrost-profile-backfill", daemon=True)
        _THREAD.start()
    return True


def running_backfill() -> bool:
    """0.75.0: the background (re)learn is running."""
    return _THREAD is not None and _THREAD.is_alive()
