"""Compressor power profile learned from the compressor frequency (0.24.0).

Independent of how the heat pump decides (degree minutes, hysteresis, a modulating
controller) and of its source (air or ground): the compressor frequency, the source
temperature (outdoor air, or the brine with ``hp_source_temperature_entity``) and the
thermal power show what the compressor delivers.  Learned like the nightly fit, from the
Home Assistant history: the first run reaches back ``two_node_fit_window_days`` (as far as
the recorder keeps the data), later runs only add what is new.

Only **steady heating minutes** count: compressor running for at least ``RUN_MIN`` minutes,
frequency within ``STEADY_HZ`` over the last ``STEADY_WINDOW_MIN`` minutes, thermal power
above ``MIN_POWER_KW``, no DHW, no defrost and not within ``DEFROST_BEFORE_MIN`` minutes before or ``DEFROST_AFTER_MIN`` minutes after
a defrost.  They are collected in bins (``FREQ_BIN_HZ`` × ``TEMP_BIN_K``) and fitted as

    heat [kW] = a + b·f + c·T + d·f·T          (f in Hz, T source temperature in °C)

(``c`` and ``d`` only once the bins span at least ``MIN_TEMP_RANGE_K``).  A histogram of the
steady frequencies tells the kind of compressor: fixed speed (on/off), a few stages, or
modulating; the lowest and highest steady frequency per temperature bin give the smallest
continuous heat output (a hint for ``hp_min_heat_kw``) and the maximum output at that
temperature.  Old data fade with a half-life of ``HALF_LIFE_DAYS``.
"""

from __future__ import annotations

import json
import logging
import math
import os
import threading
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Tuple

import numpy as np
import pandas as pd

from . import config
from . import data as tdd

LOGGER = logging.getLogger(__name__)

PROFILE_FILE = "hp_profile.json"
RULES_VERSION = 2           # 2 (0.25.1): longer start / defrost exclusions – relearned from the history
RUNNING_HZ = 5.0            # frequency above this = compressor running
RUN_MIN = 20                # minutes since the start before a minute counts (NIBE: ~5 min at 40 Hz, then ramp)
STEADY_WINDOW_MIN = 5
STEADY_HZ = 2.0             # max. frequency spread inside the window
MIN_POWER_KW = 0.3
DEFROST_AFTER_MIN = 20      # the recovery after a defrost does not count (NIBE: ~7 min at 40 Hz, then ramp)
DEFROST_BEFORE_MIN = 10     # nor the ramp into it (NIBE: up to 60 Hz before the defrost)
FREQ_BIN_HZ = 5.0
TEMP_BIN_K = 2.0
MIN_BIN_MINUTES = 20.0
MIN_BINS = 3
MIN_FREQ_RANGE_HZ = 15.0
MIN_TEMP_RANGE_K = 4.0
HALF_LIFE_DAYS = 45.0
PEAK_HALF_WIDTH_HZ = 2      # a stage = its peak ± this many Hz
STEPPED_SHARE = 0.7         # ≤ 4 peaks hold this share of the steady time → stepped
FIXED_SPAN_HZ = 6.0         # P10..P90 of the steady frequencies narrower → fixed speed
REPORT_TEMPS = (-10.0, -5.0, 0.0, 5.0, 10.0)


# ---------------------------------------------------------------------------
# Store
# ---------------------------------------------------------------------------
def _path() -> str:
    from . import fit
    return os.path.join(fit.data_dir(), PROFILE_FILE)


def empty() -> Dict[str, Any]:
    return {"version": RULES_VERSION, "last_ts": None, "bins": {}, "hist": {}, "minutes": 0.0,
            "updated_at": None}


def load() -> Dict[str, Any]:
    try:
        with open(_path(), encoding="utf-8") as fh:
            st = json.load(fh) or {}
    except (OSError, ValueError):
        return empty()
    return st if st.get("version") == RULES_VERSION else empty()


def save(st: Dict[str, Any]) -> None:
    path = _path()
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path + ".tmp", "w", encoding="utf-8") as fh:
        json.dump(st, fh, indent=1, default=float)
    os.replace(path + ".tmp", path)


def entities() -> Dict[str, str]:
    m = {"freq": str(config.HP_COMPRESSOR_FREQUENCY_ENTITY or ""),
         "power_w": str(config.THERMAL_POWER_ENTITY_ID or ""),
         "source": str(config.HP_SOURCE_TEMPERATURE_ENTITY or "") or str(config.OUTDOOR_TEMP_ENTITY_ID or ""),
         "dhw": str(config.DHW_STATUS_ENTITY or ""),
         "defrost": str(config.DEFROST_STATUS_ENTITY or "")}
    return {k: v for k, v in m.items() if v}


def configured() -> bool:
    e = entities()
    return all(k in e for k in ("freq", "power_w", "source"))


# ---------------------------------------------------------------------------
# Minutes -> steady samples -> bins
# ---------------------------------------------------------------------------
DEFROST_NEG_KW = -0.3       # without a defrost sensor: heat below this ...
DEFROST_NEG_MIN = 2         # ... for this many minutes while the compressor runs = defrost
IMPORT_OLD_WEIGHT = 0.25    # 0.40.0: imported data older than the fit window count with this weight


def defrost_from_heat(heat_kw: pd.Series, freq: pd.Series) -> pd.Series:
    """Defrost per minute without a sensor: negative heat while the compressor runs (0.40.0, shared
    with the defrost profile and the history import)."""
    neg = (heat_kw < DEFROST_NEG_KW) & (freq.fillna(0.0) > RUNNING_HZ)
    lengths = neg.groupby((~neg).cumsum()).transform("sum")       # length of each negative run
    return neg & (lengths >= DEFROST_NEG_MIN)


def old_weight_days(half_life_days: float) -> float:
    """Fading days that scale the sums to ``IMPORT_OLD_WEIGHT``."""
    return float(half_life_days) * math.log2(1.0 / IMPORT_OLD_WEIGHT)


def minute_frame(events: Dict[str, list], start, end) -> pd.DataFrame:
    """1-minute samples (zero-order hold) of frequency, heat [kW], source temperature, flags."""
    m = {k: tdd.events_to_minutes(v, start, end) for k, v in events.items()}
    idx = m["freq"].index
    df = pd.DataFrame(index=idx)
    df["freq"] = m["freq"]
    df["heat_kw"] = m["power_w"] / 1000.0
    df["temp"] = m["source"]
    for k in ("dhw", "defrost"):
        df[k] = m[k].fillna(0.0) if k in m else 0.0
    if "defrost" not in m or not m["defrost"].notna().any():
        # 0.40.0: without a defrost sensor the steady filter still has to skip defrosts
        df["defrost"] = defrost_from_heat(df["heat_kw"], df["freq"]).astype(float)
    return df


def steady(df: pd.DataFrame) -> pd.DataFrame:
    """The steady heating minutes of ``df`` (columns freq, heat_kw, temp)."""
    if df.empty:
        return df
    f = df["freq"]
    on = (f > RUNNING_HZ).fillna(False)
    run = on.astype(int).groupby((~on).cumsum()).cumsum()          # minutes since the start
    spread = f.rolling(STEADY_WINDOW_MIN + 1, min_periods=STEADY_WINDOW_MIN + 1).max() - \
        f.rolling(STEADY_WINDOW_MIN + 1, min_periods=STEADY_WINDOW_MIN + 1).min()
    defrost = df["defrost"] > 0.5
    d = defrost.astype(float)
    after = d.rolling(DEFROST_AFTER_MIN + 1, min_periods=1).max() > 0.5
    before = d[::-1].rolling(DEFROST_BEFORE_MIN + 1, min_periods=1).max()[::-1] > 0.5
    after = after | before
    ok = (on & (run >= RUN_MIN) & (spread <= STEADY_HZ) & (df["heat_kw"] > MIN_POWER_KW)
          & (df["dhw"] < 0.5) & ~after & df["temp"].notna())
    return df[ok.fillna(False)]


def _bin_key(f: float, t: float) -> str:
    return f"{math.floor(f / FREQ_BIN_HZ) * FREQ_BIN_HZ:g}|{math.floor(t / TEMP_BIN_K) * TEMP_BIN_K:g}"


def add_samples(st: Dict[str, Any], samples: pd.DataFrame) -> int:
    """Add steady minutes to the bins and the 1-Hz histogram (keyed by temperature bin)."""
    bins, hist = st.setdefault("bins", {}), st.setdefault("hist", {})
    for f, q, t in zip(samples["freq"].to_numpy(), samples["heat_kw"].to_numpy(), samples["temp"].to_numpy()):
        b = bins.setdefault(_bin_key(f, t), {"n": 0.0, "f": 0.0, "q": 0.0, "t": 0.0, "qq": 0.0})
        b["n"] += 1.0
        b["f"] += float(f)
        b["q"] += float(q)
        b["t"] += float(t)
        b["qq"] += float(q) * float(q)
        tk = f"{math.floor(t / TEMP_BIN_K) * TEMP_BIN_K:g}"
        h = hist.setdefault(tk, {})
        h[str(int(round(f)))] = h.get(str(int(round(f))), 0.0) + 1.0
    st["minutes"] = float(st.get("minutes") or 0.0) + float(len(samples))
    return int(len(samples))


def fade(st: Dict[str, Any], days: float) -> None:
    """Old data lose weight (half-life ``HALF_LIFE_DAYS``)."""
    if days <= 0:
        return
    k = 0.5 ** (days / HALF_LIFE_DAYS)
    for b in st.get("bins", {}).values():
        for key in ("n", "f", "q", "t", "qq"):
            b[key] *= k
    for h in st.get("hist", {}).values():
        for key in list(h):
            h[key] *= k


# ---------------------------------------------------------------------------
# Fit and analysis
# ---------------------------------------------------------------------------
def bin_means(st: Dict[str, Any], min_minutes: float = MIN_BIN_MINUTES) -> List[Dict[str, float]]:
    out = []
    for key, b in (st.get("bins") or {}).items():
        n = float(b.get("n") or 0.0)
        if n < min_minutes:
            continue
        q = b["q"] / n
        out.append({"freq_hz": b["f"] / n, "temp_c": b["t"] / n, "heat_kw": q, "minutes": n,
                    "sd_kw": math.sqrt(max(0.0, b["qq"] / n - q * q))})
    return sorted(out, key=lambda r: (r["temp_c"], r["freq_hz"]))


def fit(st: Dict[str, Any]) -> Dict[str, Any]:
    """Weighted least squares on the bin means: heat = a + b·f (+ c·T + d·f·T)."""
    rows = bin_means(st)
    res: Dict[str, Any] = {"calibrated": False, "bins": len(rows)}
    if len(rows) < 2:
        return res
    f = np.array([r["freq_hz"] for r in rows])
    t = np.array([r["temp_c"] for r in rows])
    q = np.array([r["heat_kw"] for r in rows])
    w = np.sqrt(np.array([r["minutes"] for r in rows]))
    res.update(freq_range_hz=round(float(f.max() - f.min()), 1), temp_range_k=round(float(t.max() - t.min()), 1),
               freq_min_hz=round(float(f.min()), 1), freq_max_hz=round(float(f.max()), 1),
               temp_min_c=round(float(t.min()), 1), temp_max_c=round(float(t.max()), 1))
    with_t = res["temp_range_k"] >= MIN_TEMP_RANGE_K and len(rows) >= 4
    cols = [np.ones_like(f), f] + ([t, f * t] if with_t else [])
    a = np.column_stack(cols)
    coef, *_ = np.linalg.lstsq(a * w[:, None], q * w, rcond=None)
    coef = list(map(float, coef)) + ([] if with_t else [0.0, 0.0])
    pred = a @ np.array(coef[:a.shape[1]])
    res.update(coef={"a": coef[0], "b": coef[1], "c": coef[2], "d": coef[3]}, uses_temperature=with_t,
               rmse_kw=round(float(np.sqrt(np.average((pred - q) ** 2, weights=w ** 2))), 3),
               calibrated=len(rows) >= MIN_BINS and res["freq_range_hz"] >= MIN_FREQ_RANGE_HZ and coef[1] > 0)
    return res


def heat_kw(res: Dict[str, Any], freq_hz: float, temp_c: float) -> Optional[float]:
    c = res.get("coef")
    if not c:
        return None
    return max(0.0, c["a"] + c["b"] * freq_hz + c["c"] * temp_c + c["d"] * freq_hz * temp_c)


def _hist_total(st: Dict[str, Any]) -> Dict[int, float]:
    tot: Dict[int, float] = {}
    for h in (st.get("hist") or {}).values():
        for k, v in h.items():
            tot[int(k)] = tot.get(int(k), 0.0) + float(v)
    return tot


def _quantile(h: Dict[int, float], q: float) -> Optional[float]:
    total = sum(h.values())
    if total <= 0:
        return None
    acc = 0.0
    for k in sorted(h):
        acc += h[k]
        if acc >= q * total:
            return float(k)
    return float(max(h))


def peaks(h: Dict[int, float], max_peaks: int = 4) -> List[Tuple[int, float]]:
    """The strongest frequencies (± ``PEAK_HALF_WIDTH_HZ``) and their share of the steady time."""
    total = sum(h.values())
    if total <= 0:
        return []
    left = dict(h)
    out = []
    for _ in range(max_peaks):
        if not left:
            break
        win = {k: sum(left.get(j, 0.0) for j in range(k - PEAK_HALF_WIDTH_HZ, k + PEAK_HALF_WIDTH_HZ + 1))
               for k in left}
        k = max(win, key=win.get)
        if win[k] / total < 0.05:
            break
        out.append((k, win[k] / total))
        for j in range(k - PEAK_HALF_WIDTH_HZ, k + PEAK_HALF_WIDTH_HZ + 1):
            left.pop(j, None)
    return out


def kind(st: Dict[str, Any]) -> Dict[str, Any]:
    """Fixed speed, stepped (a few frequencies per temperature) or modulating."""
    hists = {tk: {int(k): float(v) for k, v in h.items()} for tk, h in (st.get("hist") or {}).items()}
    hists = {tk: h for tk, h in hists.items() if sum(h.values()) >= 60.0}
    if not hists:
        return {"kind": "unknown"}
    spans, shares, per_temp = [], [], {}
    for tk, h in sorted(hists.items(), key=lambda x: float(x[0])):
        lo, hi = _quantile(h, 0.1), _quantile(h, 0.9)
        pk = peaks(h)
        spans.append(hi - lo)
        shares.append(sum(s for _, s in pk))
        per_temp[tk] = {"peaks_hz": [k for k, _ in sorted(pk)], "p10_hz": lo, "p90_hz": hi,
                        "minutes": round(sum(h.values()))}
    weights = [sum(h.values()) for h in hists.values()]
    span = float(np.average(spans, weights=weights))
    share = float(np.average(shares, weights=weights))
    k = "fixed_speed" if span < FIXED_SPAN_HZ else ("stepped" if share >= STEPPED_SHARE else "modulating")
    return {"kind": k, "span_hz": round(span, 1), "peak_share": round(share, 2), "per_temp": per_temp}


def summary(st: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """Fit, compressor kind and min/max heat per source temperature (for the dashboard and the log)."""
    st = st if st is not None else load()
    res = fit(st)
    kd = kind(st)
    rows = []
    for tk, info in (kd.get("per_temp") or {}).items():
        t = float(tk) + TEMP_BIN_K / 2.0
        qmin = heat_kw(res, info["p10_hz"], t) if res.get("coef") else None
        qmax = heat_kw(res, info["p90_hz"], t) if res.get("coef") else None
        rows.append({"temp_c": t, "f_min_hz": info["p10_hz"], "f_max_hz": info["p90_hz"],
                     "heat_min_kw": None if qmin is None else round(qmin, 2),
                     "heat_max_kw": None if qmax is None else round(qmax, 2),
                     "peaks_hz": info["peaks_hz"], "minutes": info["minutes"]})
    return {"fit": res, "kind": kd, "per_temp": rows, "minutes": round(float(st.get("minutes") or 0.0)),
            "last_ts": st.get("last_ts"), "updated_at": st.get("updated_at"), "last_run": st.get("last_run")}


def min_heat_hint(s: Dict[str, Any], temp_c: Optional[float]) -> Optional[float]:
    """Smallest continuous heat output at ``temp_c`` (nearest temperature bin with data)."""
    rows = [r for r in s.get("per_temp") or [] if r.get("heat_min_kw") is not None]
    if not rows or temp_c is None:
        return None
    return min(rows, key=lambda r: abs(r["temp_c"] - temp_c))["heat_min_kw"]


# ---------------------------------------------------------------------------
# Learning from the Home Assistant history (with the nightly fit, or on demand)
# ---------------------------------------------------------------------------
def update(ha_client: Any, now: Optional[datetime] = None, since: Optional[datetime] = None,
           reset: bool = False) -> Dict[str, Any]:
    """Fetch the history since the last run (first run: the fit window) and learn from it.

    ``since`` / ``reset`` (0.40.0, history import): learn anew from ``since``; the part older than
    the fit window is scaled to ``IMPORT_OLD_WEIGHT`` before the window is learned."""
    if not configured():
        return {"status": "skipped", "reason": "hp_compressor_frequency_entity / thermal power / outdoor "
                                               "temperature not configured"}
    ents = entities()
    now = now or datetime.now(timezone.utc)
    st = empty() if reset else load()
    end = pd.Timestamp(now).tz_convert("UTC") if pd.Timestamp(now).tzinfo else pd.Timestamp(now, tz="UTC")
    end = end.floor("min") - pd.Timedelta(minutes=DEFROST_BEFORE_MIN + 5)   # a defrost right after is known
    window = pd.Timedelta(days=int(config.TWO_NODE_FIT_WINDOW_DAYS))
    start = pd.Timestamp(st["last_ts"]) if st.get("last_ts") else end - window
    start = max(start, end - window)
    if since is not None:
        start = min(start, pd.Timestamp(since).tz_convert("UTC") if pd.Timestamp(since).tzinfo
                    else pd.Timestamp(since, tz="UTC")).floor("min")
    scaled = start >= end - window
    if st.get("last_ts"):
        fade(st, (end - pd.Timestamp(st["last_ts"])).total_seconds() / 86400.0)
    from .fit import parse_history
    added, chunks, t = 0, 0, start
    warm = pd.Timedelta(minutes=RUN_MIN + STEADY_WINDOW_MIN + DEFROST_AFTER_MIN)
    ahead = pd.Timedelta(minutes=DEFROST_BEFORE_MIN)
    while t < end:
        if not scaled and t >= end - window:
            fade(st, old_weight_days(HALF_LIFE_DAYS))
            scaled = True
        t_end = min(end, t + pd.Timedelta(days=1))
        if not scaled:
            t_end = min(t_end, end - window)
        raw = ha_client.get_history_bulk(list(ents.values()), (t - warm - pd.Timedelta(hours=1)).to_pydatetime(),
                                         (t_end + ahead).to_pydatetime(), timeout=300)
        if raw is None:
            break
        events = parse_history(raw, ents)
        if events.get("freq") and events.get("power_w") and events.get("source"):
            df = minute_frame(events, t - warm, t_end + ahead)
            s = steady(df)
            added += add_samples(st, s[(s.index >= t) & (s.index < t_end)])
        chunks += 1
        st["last_ts"] = t_end.isoformat()
        t = t_end
    st["updated_at"] = datetime.now(timezone.utc).isoformat()
    info = {"status": "ok" if t >= end else "error", "from": start.isoformat(), "to": t.isoformat(),
            "chunks": chunks, "steady_minutes_added": added}
    st["last_run"] = info
    save(st)
    s = summary(st)
    info.update(kind=s["kind"].get("kind"), calibrated=s["fit"].get("calibrated"), bins=s["fit"].get("bins"))
    LOGGER.info("Compressor profile: %s", info)
    return info


_LOCK = threading.Lock()
_THREAD: Optional[threading.Thread] = None
_LAST_TRY: Optional[float] = None
RETRY_S = 3600.0


def running_backfill() -> bool:
    return _THREAD is not None and _THREAD.is_alive()


def maybe_backfill(ha_client: Any) -> bool:
    """First start with the frequency sensor: learn from the old history right away (background)."""
    global _THREAD, _LAST_TRY
    if not configured() or load().get("last_ts") or (_THREAD is not None and _THREAD.is_alive()):
        return False
    now = datetime.now(timezone.utc).timestamp()
    if _LAST_TRY is not None and now - _LAST_TRY < RETRY_S:      # HA history failed: retry hourly
        return False
    with _LOCK:
        if _THREAD is not None and _THREAD.is_alive():
            return False
        _LAST_TRY = now

        def _run():
            try:
                update(ha_client)
            except Exception:                    # pragma: no cover - logged, never fatal
                LOGGER.exception("Compressor profile backfill failed")

        _THREAD = threading.Thread(target=_run, name="hp-profile-backfill", daemon=True)
        _THREAD.start()
    return True


# ---------------------------------------------------------------------------
# Heat limits per hour for the storage planner (0.26.0)
# ---------------------------------------------------------------------------
LIMIT_MIN_BIN_MINUTES = 60.0
F_HIGH_QUANTILE = 0.98


def heat_limits(temps, st: Optional[Dict[str, Any]] = None) -> Optional[Dict[str, List[float]]]:
    """Smallest and largest continuous heat [kW] at each source temperature of ``temps``.

    * smallest: the lowest steady frequency (P10) of the temperature bins, interpolated over the
      temperature (held beyond the data – on the owner's NIBE it rises from 20 Hz above 3 °C to
      31 Hz at −7 °C), turned into heat with the fit at that temperature;
    * largest: the highest frequency the compressor ever held (P98 over all temperatures) at that
      temperature – mild days never ask for the maximum, so the bin's own P90 would understate it.

    None while the profile is not calibrated.
    """
    st = st if st is not None else load()
    res = fit(st)
    if not res.get("calibrated"):
        return None
    pts = []
    total: Dict[int, float] = {}
    for tk, h in (st.get("hist") or {}).items():
        hh = {int(k): float(v) for k, v in h.items()}
        for k, v in hh.items():
            total[k] = total.get(k, 0.0) + v
        if sum(hh.values()) >= LIMIT_MIN_BIN_MINUTES:
            pts.append((float(tk) + TEMP_BIN_K / 2.0, _quantile(hh, 0.1)))
    f_high = _quantile(total, F_HIGH_QUANTILE)
    if not pts or f_high is None:
        return None
    pts.sort()
    tx, fx = [t for t, _ in pts], [f for _, f in pts]
    lo, hi, flo = [], [], []
    for t in temps:
        t = float(t)
        f_low = float(np.interp(t, tx, fx))
        q_low = heat_kw(res, f_low, t) or 0.0
        q_high = heat_kw(res, max(f_high, f_low), t) or 0.0
        lo.append(round(q_low, 3))
        hi.append(round(max(q_high, q_low), 3))
        flo.append(round(f_low, 1))
    return {"min_kw": lo, "max_kw": hi, "f_high_hz": f_high, "f_min_hz": flo}


def reset_frequencies(now: Optional[datetime] = None) -> Dict[str, Any]:
    """Forget the frequency distribution (stages, smallest/largest frequency per temperature) and
    learn it anew from now on – after changing the heat pump's frequency curve (0.28.0).  The
    heat-vs-frequency fit (``bins``) stays: the physics of a frequency does not change."""
    st = load()
    st["hist"] = {}
    st["freq_reset_at"] = (now or datetime.now(timezone.utc)).isoformat()
    if not st.get("last_ts"):
        st["last_ts"] = st["freq_reset_at"]           # no backfill of the old distribution
    save(st)
    return st
