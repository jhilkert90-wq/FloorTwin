"""Fireplace heat from a temperature sensor at the fireplace (0.35.0).

The on/off entity (``fireplace_status_entity``) only says *that* the fire burns; its heat was a
constant ``gfp`` for ``fireplace_duration_hours``.  With ``fireplace_temp_entity`` (a temperature
sensor at the fireplace / flue, NIBE: BT53) FloorTwin learns

* **the heat**: heat into the room = ``k`` · share, share = (T − ``t0``) / (``TREF_C`` − ``t0``),
  clipped to [0, ``SHARE_MAX``] – ``k`` is the heat at ``TREF_C`` (60 °C) and ``t0`` the
  temperature above which the fire heats the room;  both are fitted every night on the fire
  windows of the two-node history (the room model stays as it is; ``t0`` from ``T0_GRID``);
* **the course of a fire**: every fire's share curve from its start (first 10-min interval above
  ``t0``) for up to ``CURVE_H`` hours; the mean curve predicts the rest of a burning fire
  (scaled to the share measured now), its energy and duration, and when fires usually start.

The on/off entity stays as a backup while the temperature is unavailable.  A fire that has not
started is not forecast (a wrong guess would leave the room cold).

Owner data 2026-09-01…11-30 (16 fires): heat above 44–48 °C predicted the room better than
BT53 ≥ 55 °C (MAE 0.086 vs 0.094 K over 0–8 h); learned t0 48 °C, k 5.7 kW at 60 °C, median
15.3 kWh and 4.2 h above t0 per fire, peak 6–8.6 kW; a lag
made it worse, a profile by fire age alone too (0.114 K).  Rest of a burning fire, leave-one-out:
mean curve scaled to the share now, MAE 3.4 / 3.0 / 1.9 kWh after 1 / 2 / 3 h (bias about −1 kWh;
fires vary from 9 to 20 kWh – refuelling cannot be foreseen).
"""

from __future__ import annotations

import json
import logging
import os
from dataclasses import replace
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

import numpy as np
import pandas as pd

from . import config, history_overlay

LOGGER = logging.getLogger(__name__)

STATE_FILE = "fireplace.json"
TEMP_FILE = "fireplace_temp.csv"
TREF_C = 60.0
T0_DEFAULT = 48.0
T0_GRID = (28.0, 32.0, 36.0, 40.0, 44.0, 48.0, 52.0, 56.0)   # 0.44.0: down to 28 °C (export 12-06: best at 36 = edge)
SHARE_MAX = 2.0
K_MAX = 30.0
STEP_H = 1.0 / 6.0
GAP_H = 1.0                   # below t0 for less than this: still the same fire
CURVE_H = 12
MIN_FIRES = 3
MIN_FIRE_WINDOWS = 20
KEEP_FIRES = 1000             # 0.43.2: the whole imported history (was 60)
TAIL_TAU_H = 1.5              # decay beyond the learned curve
RATIO_RANGE = (0.3, 3.0)
RAMP_H = 1.0                  # 0.107.0: with fire_forecast_ramp the measured share counts fully from this age on
RELIT_SHARE = 0.2             # 0.108.2: rise above the lowest share that makes a warm stove a new fire
HOLD_H = 24.0                 # 0.74.1: the last valid temperature carries on this long while unavailable
# mean share curve of the owner's 16 fires (t0 48 °C, every 30 min from the start), until 3 are learned
DEFAULT_CURVE_30MIN = (0.48, 1.0, 1.05, 0.85, 0.68, 0.53, 0.41, 0.27, 0.12, 0.05, 0.0)


def configured() -> bool:
    return bool(config.FIREPLACE_TEMP_ENTITY)


def _dir() -> str:
    from . import fit
    return fit.data_dir()


def load() -> Dict[str, Any]:
    try:
        with open(os.path.join(_dir(), STATE_FILE), encoding="utf-8") as fh:
            st = json.load(fh)
        return st if isinstance(st, dict) else {}
    except (OSError, ValueError):
        return {}


def save(st: Dict[str, Any]) -> None:
    os.makedirs(_dir(), exist_ok=True)
    path = os.path.join(_dir(), STATE_FILE)
    with open(path + ".tmp", "w", encoding="utf-8") as fh:
        json.dump(st, fh, default=float)
    os.replace(path + ".tmp", path)


def t0_of(st: Optional[Dict[str, Any]] = None) -> float:
    st = load() if st is None else st
    try:
        return float(st.get("t0") or T0_DEFAULT)
    except (TypeError, ValueError):
        return T0_DEFAULT


def share(temp: Any, t0: Optional[float] = None) -> Any:
    """Heat share (1 = the heat at ``TREF_C``) from the fireplace temperature."""
    t0 = T0_DEFAULT if t0 is None else float(t0)
    x = (np.asarray(temp, dtype=float) - t0) / max(1.0, TREF_C - t0)
    out = np.clip(np.nan_to_num(x, nan=0.0), 0.0, SHARE_MAX)
    return float(out) if np.ndim(out) == 0 else out


def params(p: Any, st: Optional[Dict[str, Any]] = None, balance: Optional[bool] = None) -> Any:
    """Parameter set with the learned fireplace heat ``k`` as ``gfp`` (temperature mode).

    0.99.0: the set with the heat balance has its own ``k_balance``; ``balance`` None: the set in charge."""
    if not configured():
        return p
    st = load() if st is None else st
    if balance is None:
        from .fit import balance_active
        balance = balance_active()
    k = st.get("k_balance") if balance and st.get("k_balance") is not None else st.get("k")
    return replace(p, gfp=float(k)) if k is not None else p


def curve(st: Optional[Dict[str, Any]] = None) -> List[float]:
    """Typical share curve per 10 min from the start (learned or the built-in default)."""
    st = load() if st is None else st
    c = st.get("curve")
    if isinstance(c, list) and len(c) >= 6 and int(st.get("fires_learned") or 0) >= MIN_FIRES:
        return [float(v) for v in c]
    xs = np.arange(len(DEFAULT_CURVE_30MIN)) * 3.0
    return [round(float(v), 3) for v in np.interp(np.arange(xs[-1] + 1), xs, DEFAULT_CURVE_30MIN)]


# -- runtime -------------------------------------------------------------------------------------
def track(run: Dict[str, Any], now: float, temp: Optional[float], st: Optional[Dict[str, Any]] = None
          ) -> Dict[str, Any]:
    """Follow the burning fire (start, last interval above t0); ``run`` is kept in the state.

    0.108.2: a fire starts when the temperature *crosses* t0.  When the nightly learning lowers t0 below
    the temperature of a stove that is still warm, the old fire goes on (its last bit of heat); before, it
    was a new one, and the plan expected the heat of a whole fire (7–33 kWh).  ``low`` is the lowest share
    since then: a clear rise above it is a fire lit again."""
    st = load() if st is None else st
    t0 = t0_of(st)
    s = share(temp, t0) if temp is not None else 0.0
    last = run.get("temp") if now - float(run.get("seen") or 0) <= GAP_H * 3600.0 else None
    if s > 0:
        if run.get("low") is not None:
            run["low"] = min(float(run["low"]), s)
        relit = run.get("low") is not None and s >= float(run["low"]) + RELIT_SHARE
        if relit or not run.get("start") or now - float(run.get("last_on") or 0) > GAP_H * 3600.0:
            if not relit and last is not None and float(last) > t0:
                run.update(start=run.get("start") or now - CURVE_H * 3600.0, low=s)
            else:
                run.clear()
                run.update(start=now, peak=0.0)
        run["last_on"] = now
        run["peak"] = max(float(run.get("peak") or 0.0), s)
    if temp is not None and (run or s > 0):
        run.update(temp=float(temp), seen=now)
    burning = s > 0
    age = (now - float(run["start"])) / 3600.0 if burning and run.get("start") else None
    return {"temp": temp, "share": round(s, 3), "burning": burning, "age_h": None if age is None else round(age, 2),
            "kw": round(s * float(st.get("k") or 0.0), 2) if st.get("k") is not None else None}


def forecast_share(run: Dict[str, Any], now: float, temp: Optional[float], n: int,
                   st: Optional[Dict[str, Any]] = None, ramp: Optional[bool] = None) -> np.ndarray:
    """Share per 10-min step over the next ``n`` steps while a fire burns (zeros otherwise).

    ``ramp`` (None: option ``fire_forecast_ramp``, 0.107.0): a young fire says little about the whole one.
    The factor on the mean course starts at 1 and moves to measured ÷ mean within ``RAMP_H``."""
    ramp = bool(getattr(config, "FIRE_FORECAST_RAMP", False)) if ramp is None else ramp
    st = load() if st is None else st
    s = share(temp, t0_of(st)) if temp is not None else 0.0
    out = np.zeros(n)
    if s <= 0 or not run.get("start"):
        return out
    c = curve(st)
    a = int(round((now - float(run["start"])) / 3600.0 / STEP_H))
    ref = c[a] if 0 <= a < len(c) else 0.0
    young = ramp and 0 <= a * STEP_H < RAMP_H and a < len(c)
    if ref > 0.05 or young:
        r = float(np.clip(s / ref, *RATIO_RANGE)) if ref > 0.05 else 1.0
        if young:
            r = 1.0 + (r - 1.0) * a * STEP_H / RAMP_H
        steps = np.arange(a + 1, a + n + 1)
        tail = c[-1] * np.exp(-(steps - (len(c) - 1)) * STEP_H / TAIL_TAU_H)   # beyond the curve
        ext = np.where(steps < len(c), np.asarray(c + [0.0])[np.minimum(steps, len(c))], tail)
        out = r * ext
    else:                                        # longer than a usual fire (refuelled): decay from now
        out = s * np.exp(-np.arange(1, n + 1) * STEP_H / TAIL_TAU_H)
    return np.clip(out, 0.0, SHARE_MAX)


def held_temp(last: Optional[Dict[str, Any]], run: Dict[str, Any], now: float,
              st: Optional[Dict[str, Any]] = None) -> Optional[Dict[str, Any]]:
    """0.74.1: the fireplace temperature while its sensor is unavailable, from the last valid
    reading ``last = {"temp", "at"}``.  A cold reading stays as it is (no fire); a burning fire
    follows the learned course from the last reading (``forecast_share``) – a held flat value would
    keep a fire burning for ever – turned back into a temperature, and ends below t0.  None when
    there is no reading or it is older than ``HOLD_H``."""
    try:
        temp, at = float((last or {})["temp"]), float((last or {})["at"])
    except (KeyError, TypeError, ValueError):
        return None
    age_h = (now - at) / 3600.0
    if age_h < 0 or age_h > HOLD_H:
        return None
    st = load() if st is None else st
    t0 = t0_of(st)
    out = {"held": True, "since": at, "last_temp": round(temp, 1)}
    if share(temp, t0) <= 0:
        return dict(out, temp=round(temp, 1))
    a = int(round(age_h / STEP_H))
    s = float(share(temp, t0)) if a <= 0 else float(forecast_share(run, at, temp, a, st)[a - 1])
    if s <= 0.01:
        return dict(out, temp=round(min(temp, t0 - 1.0), 1))
    return dict(out, temp=round(t0 + s * max(1.0, TREF_C - t0), 1))


def summary(run: Dict[str, Any], now: float, temp: Optional[float], st: Optional[Dict[str, Any]] = None
            ) -> Dict[str, Any]:
    """What the dashboard / log shows about the fire now."""
    st = load() if st is None else st
    k = float(st.get("k") or 0.0) if st.get("k") is not None else None
    info = track(dict(run), now, temp, st)
    if info["burning"] and k is not None:
        fc = forecast_share(run, now, temp, CURVE_H * 6, st)
        info["remaining_kwh"] = round(float(fc.sum()) * k * STEP_H, 1)
        on = np.nonzero(fc > 0.02)[0]
        info["remaining_h"] = round(float((on[-1] + 1) * STEP_H), 1) if len(on) else 0.0
        if info["age_h"] < RAMP_H:                # 0.107.0: both forecasts, for the comparison under trial
            for key, ramp in (("remaining_plain_kwh", False), ("remaining_ramp_kwh", True)):
                info[key] = round(float(forecast_share(run, now, temp, CURVE_H * 6, st, ramp).sum()) * k * STEP_H, 1)
    return info


# -- history and learning ------------------------------------------------------------------------
def load_temps() -> pd.Series:
    path = os.path.join(_dir(), TEMP_FILE)
    try:
        df = pd.read_csv(path, index_col="ts")
    except (OSError, ValueError, KeyError):
        return pd.Series(dtype=float)
    idx = pd.to_datetime(df.index, utc=True, format="ISO8601")
    return pd.Series(df["temp"].to_numpy(float), index=idx).sort_index()


def save_temps(s: pd.Series) -> None:
    os.makedirs(_dir(), exist_ok=True)
    path = os.path.join(_dir(), TEMP_FILE)
    pd.DataFrame({"temp": s.round(2)}, index=pd.Index(s.index, name="ts")).to_csv(path + ".tmp")
    os.replace(path + ".tmp", path)


@history_overlay.area("fireplace")
def fetch(ha_client: Any, now: Optional[datetime] = None, reset: bool = False) -> Dict[str, Any]:
    """Add the fireplace temperature history (10-min means) since the last run (``reset``, 0.40.0:
    read the whole window again, e.g. after a history import)."""
    from . import data as tdd
    from .fit import parse_history
    if not configured():
        return {"status": "skipped", "reason": "fireplace_temp_entity not set"}
    now = now or datetime.now(timezone.utc)
    st = load()
    if st.get("entity") != str(config.FIREPLACE_TEMP_ENTITY):
        if st.get("entity"):           # 0.108.2: another sensor – not mixed with the old one's temperatures
            LOGGER.info("Fireplace: sensor changed (%s → %s), its history is read afresh", st["entity"],
                        config.FIREPLACE_TEMP_ENTITY)
            reset = True
            st["fires"] = []
        st["entity"] = str(config.FIREPLACE_TEMP_ENTITY)
        save(st)
    temps = load_temps()
    if reset:
        temps = temps.iloc[0:0]
    end = pd.Timestamp(now).tz_convert("UTC").floor("10min")
    from .fit import history_days
    spare = 0 if "fireplace" in history_overlay.separated() else 7        # 0.108.0: the fit window, no more
    window = pd.Timedelta(days=history_days(now, "fireplace") + spare)    # 0.41.3: the whole import too
    start = max(temps.index.max() - pd.Timedelta(hours=1) if len(temps) else end - window, end - window)
    ents = {"temp": str(config.FIREPLACE_TEMP_ENTITY)}
    t, chunks, parts = start, 0, []
    while t < end:
        t_end = min(end, t + pd.Timedelta(days=1))
        raw = ha_client.get_history_bulk(list(ents.values()), (t - pd.Timedelta(hours=1)).to_pydatetime(),
                                         t_end.to_pydatetime(), timeout=300)
        if raw is None:
            break
        ev = parse_history(raw, ents).get("temp") or []
        if ev:
            idx = tdd.grid_index(t, t_end)
            if len(idx):
                minutes = tdd.events_to_minutes(ev, idx[0] - pd.Timedelta(minutes=10), idx[-1])
                mean, _ = tdd.minutes_to_grid(minutes, idx)
                parts.append(mean.dropna())
        chunks += 1
        t = t_end
    if parts:
        new = pd.concat(parts)
        temps = pd.concat([temps[~temps.index.isin(new.index)], new]).sort_index()
    if len(temps):                                 # an empty series has no time index
        temps = temps[temps.index >= end - window]
    save_temps(temps)
    return {"status": "ok" if t >= end else "error", "from": start.isoformat(), "to": t.isoformat(),
            "chunks": chunks, "rows": int(len(temps))}


def forget_import(end: float) -> Dict[str, Any]:
    """0.108.0: drop the learned fires the import gave (until ``end``); ``learn`` kept them for good."""
    st = load()
    cut = pd.Timestamp(end, unit="s", tz="UTC").isoformat()
    old = st.get("fires") or []
    st["fires"] = [f for f in old if str(f.get("start") or "") > cut]
    save(st)
    return {"status": "ok", "fires_removed": len(old) - len(st["fires"])}


def apply(g: pd.DataFrame, temps: Optional[pd.Series] = None, t0: Optional[float] = None) -> pd.DataFrame:
    """Grid with the fireplace column from the temperature (on/off kept where it is missing)."""
    temps = load_temps() if temps is None else temps
    if not len(temps) or g.empty:
        return g
    s = temps.reindex(g.index)
    g = g.copy()
    have = s.notna().to_numpy()
    fire = g["fireplace"].to_numpy(float) if "fireplace" in g else np.zeros(len(g))
    fire = np.where(have, share(s.to_numpy(float), t0_of() if t0 is None else t0), np.nan_to_num(fire))
    g["fireplace"] = fire
    return g


def fires(temps: pd.Series, t0: float) -> List[Dict[str, Any]]:
    """Fires in the temperature series: runs above t0 (gaps < GAP_H joined)."""
    if not len(temps):
        return []
    s = pd.Series(share(temps.to_numpy(float), t0), index=temps.index)
    on = s.to_numpy() > 0
    idx = s.index
    out, i, n = [], 0, len(on)
    gap = int(round(GAP_H / STEP_H))
    while i < n:
        if not on[i]:
            i += 1
            continue
        j = i
        while j < n and (on[j] or on[j:j + gap].any()):
            j += 1
        last = i + int(np.nonzero(on[i:j])[0][-1])
        vals = s.to_numpy()[i:last + 1]
        complete = last + gap < n
        out.append({"start": idx[i].isoformat(), "end": (idx[last] + pd.Timedelta(minutes=10)).isoformat(),
                    "hours": round((last + 1 - i) * STEP_H, 2), "share_sum": round(float(vals.sum()), 3),
                    "peak": round(float(vals.max()), 3), "complete": bool(complete),
                    "curve": [round(float(v), 3) for v in vals[:CURVE_H * 6]]})
        i = j
    return out


def _fit_k(g: pd.DataFrame, starts: np.ndarray, p: Any) -> Optional[tuple]:
    from scipy.optimize import least_squares

    from . import data as tdd
    if len(starts) < MIN_FIRE_WINDOWS:
        return None
    w = tdd.Windows(g, starts)

    def res(th):
        return (w.obs - tdd.predict(replace(p, gfp=float(th[0])), w)).ravel()

    sol = least_squares(res, [max(0.5, min(K_MAX - 1, float(p.gfp or 4.0)))], bounds=([0.0], [K_MAX]))
    return float(sol.x[0]), float(np.mean(np.abs(res(sol.x))))


def learn(store: pd.DataFrame, p: Any, now: Optional[datetime] = None, balance: Any = None) -> Dict[str, Any]:
    """Nightly: fit k and t0 on the fire windows, learn the fires' course and energy.

    ``balance`` (0.99.0): the second parameter set; its fire heat is fitted at the same t0."""
    from . import data as tdd
    if not configured():
        return {"status": "skipped", "reason": "fireplace_temp_entity not set"}
    temps = load_temps()
    if not len(temps):
        return {"status": "skipped", "reason": "no fireplace temperature history"}
    now = pd.Timestamp(now or datetime.now(timezone.utc))
    st = load()
    from .fit import window_days
    g = store[store.index >= now - pd.Timedelta(days=window_days(now))] if len(store) else store
    if "fireplace" in history_overlay.separated() and len(g):       # 0.108.0: no fire from before its own history
        g = g[g.index >= temps.index.min()]
    result: Dict[str, Any] = {"status": "ok", "t0_previous": st.get("t0"), "k_previous": st.get("k")}
    if len(g) > tdd.HORIZON + tdd.WARMUP + 50:
        widest = apply(g, temps, min(T0_GRID))
        starts = tdd.window_starts(widest, g.index.min(), g.index.max(), with_fireplace=True, every=2)
        scores = {}
        for t0 in T0_GRID:
            r = _fit_k(apply(g, temps, t0), starts, p)
            if r is not None:
                scores[t0] = r
        result.update(windows=int(len(starts)), scores={str(t): [round(k, 2), round(m, 4)]
                                                         for t, (k, m) in scores.items()})
        if scores:
            t0 = min(scores, key=lambda t: scores[t][1])
            k, mae = scores[t0]
            if k >= 0.2:
                edge = t0 in (min(T0_GRID), max(T0_GRID))     # best value on the grid's edge: maybe beyond
                st.update(t0=t0, k=round(k, 3), mae_k=round(mae, 4), fitted_at=now.isoformat(), t0_at_edge=edge)
                second = _fit_k(apply(g, temps, t0), starts, balance) if balance is not None else None
                if second is not None and second[0] >= 0.2:
                    st["k_balance"] = result["k_balance"] = round(second[0], 3)
                if edge:
                    LOGGER.warning("Fireplace: best threshold %.0f °C lies on the edge of the search grid %s – the "
                                   "true value may lie beyond it", t0, T0_GRID)
            else:
                result["reason"] = "fitted heat below 0.2 kW – kept"
        else:
            result["reason"] = f"fewer than {MIN_FIRE_WINDOWS} fire windows – k and t0 kept"
    t0 = t0_of(st)
    found = fires(temps, t0)
    k = float(st.get("k") or p.gfp or 0.0)
    for f in found:
        f["energy_kwh"] = round(f["share_sum"] * k * STEP_H, 2)
        f["peak_kw"] = round(f["peak"] * k, 2)
    old = [f for f in st.get("fires") or [] if f.get("start") < (found[0]["start"] if found else "9")]
    allf = (old + found)[-KEEP_FIRES:]
    st["fires"] = allf
    done = [f for f in allf if f.get("complete")]
    st["fires_learned"] = len(done)
    if len(done) >= MIN_FIRES:
        n = CURVE_H * 6
        mat = np.array([(list(f["curve"]) + [0.0] * n)[:n] for f in done], float)
        med = np.mean(mat, axis=0)       # the mean keeps the long (refuelled) fires; the median cut them
        last = int(np.nonzero(med > 0.01)[0][-1]) + 1 if np.any(med > 0.01) else 1
        st["curve"] = [round(float(v), 3) for v in med[:max(6, last + 1)]]
        kw = [f["share_sum"] * k * STEP_H for f in done]
        st["energy_median_kwh"] = round(float(np.median(kw)), 1)
        st["hours_median"] = round(float(np.median([f["hours"] for f in done])), 1)
        st["peak_median_kw"] = round(float(np.median([f["peak"] * k for f in done])), 1)
        hours = [0] * 24
        week = {"weekday": 0, "weekend": 0}
        for f in done:
            loc = datetime.fromisoformat(f["start"]).astimezone()
            hours[loc.hour] += 1
            week["weekend" if loc.weekday() >= 5 else "weekday"] += 1
        st["start_hours"] = hours
        st["start_days"] = week
    st["learned_at"] = now.isoformat()
    save(st)
    result.update(t0=st.get("t0"), t0_at_edge=bool(st.get("t0_at_edge")), k=st.get("k"), fires=len(found), fires_learned=st["fires_learned"],
                  energy_median_kwh=st.get("energy_median_kwh"), hours_median=st.get("hours_median"))
    LOGGER.info("Fireplace learned: %s", result)
    return result


def due_start_hours_text(st: Dict[str, Any]) -> Optional[str]:
    """'meist 18–21 Uhr' style hint (German, dashboard) from the learned start hours."""
    hours = st.get("start_hours")
    if not isinstance(hours, list) or sum(hours) < MIN_FIRES:
        return None
    order = sorted(range(24), key=lambda h: -hours[h])
    top = sorted(order[:3])
    from .i18n import t
    return ", ".join(t("{a}–{b} Uhr", a=f"{h:02d}", b=f"{(h + 1) % 24:02d}") for h in top if hours[h] > 0)
