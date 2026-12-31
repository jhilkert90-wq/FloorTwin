"""Compressor frequency limit (0.44.0): the max. frequency that gives the wanted heat.

The owner's NIBE accepts a max. compressor frequency in 1-Hz steps (lowest 25 Hz).  Instead of
reaching a power stage only through the degree minutes (about an hour from stage 1 to the top
stage, export 2026-12-06), FloorTwin publishes the cap for the wanted heat and steers the degree
minutes so that the heat pump *wants* a high stage – the cap then sets the power:

* **cap mode** – the wanted gross heat is above what the smallest stage gives: cap = the
  frequency that gives that heat (learned compressor profile, inverted), GM steered to
  ``hp_freq_limit_gm_target``;
* **smallest-stage mode** – below ``hp_freq_limit_low_zone_above_c``: the smallest stage is
  enough: cap = the lowest settable cap (25 Hz, the NIBE runs its own minimum there – 25–33 Hz in
  frost) and the GM kept shallow just past ``gm_start``;
* **low mode** (0.48.0) – from ``hp_freq_limit_low_zone_above_c`` up and less heat wanted than at
  the lowest cap: between ``hp_freq_limit_low_min_hz`` (20 Hz) and 25 Hz no cap can act, the NIBE
  sets the frequency itself.  FloorTwin publishes the lowest cap and steers the GM of the running
  compressor to gm_start − ``hp_freq_limit_low_gm_tolerance``.  As soon as more heat is wanted
  than the lowest cap gives, the mode goes back to the cap.

Heat per frequency comes from the steady bin means of :mod:`floortwin.hpprofile` near the source
temperature (shifted to it with the fit's temperature slope, made monotone), the linear fit as
fallback, plus a learned offset per 2-K temperature bin.  The offset learns only from settled
operation: frequency within ``STEADY_HZ`` for ``SETTLE_MIN`` minutes, then the heat averaged over
``AVERAGE_MIN`` minutes (one 0.1-K step of the flow/return sensors is ~0.09 kW at 12.7 l/min),
a deadband of ``DEADBAND_KW``, not after a start, a defrost or during hot water.
"""

from __future__ import annotations

import math
from typing import Any, Callable, Dict, List, Optional, Tuple

import numpy as np

from . import config
from . import floorline
from . import heatcorr
from . import hpprofile

STEADY_HZ = 2.5             # learning: frequency within this of the previous cycle's (0.46.0: was 1 Hz
                            # of a fixed reference – a cap rising with the icing restarted it)
START_MIN = 20.0            # not within this many minutes of a compressor start (NIBE start programme)
DEFROST_RECOVERY_MIN = 20.0  # 0.46.0: nor this long after a defrost (the NIBE runs ~15 min at its max)
SETTLE_MIN = 10.0           # ... settled this long before the heat counts (return ΔT lags; was 15)
AVERAGE_MIN = 20.0          # heat averaged over this much settled time (was 30: with a defrost every
                            # ~55 min, 20 + 15 + 30 min never fitted between two defrosts)
DEADBAND_KW = 0.15          # smaller deviations do not change the offset
LEARN_WEIGHT = 0.2          # EMA weight of one averaged block
MAX_OFFSET_KW = 1.5
NEAR_BIN_K = 3.0            # bin means within this of the temperature are used
HOLD_HZ = 2                 # publish a new cap only when it differs this much ...
HOLD_MIN = 30.0             # ... or the held one is this old
SHALLOW_GM_BELOW_START = 20.0   # smallest stage: GM just past gm_start
AUX_MARGIN_GM = 20.0        # GM target at least this far above the aux start (gm_start − difference)
MAX_STAGE_SHARE = 0.75      # 0.61.2: the NIBE reaches its highest stage at gm_start − this × difference (owner)
MAX_STAGE_EXTRA_GM = 5.0    # ... and the lagging target goes this far past it
LAG_HZ = 3                  # 0.61.2: compressor this far below the published cap = lagging
LOW_ZONE_HYST_K = 0.5       # 0.48.0: the 20–25 Hz range ends only this far below its threshold
LOW_HYST_KW = 0.2           # ... and is entered only this far below the heat at the lowest cap
LOW_BLOCK_MIN = 30.0        # after the minute loop left the range (heat short), it stays off this long
TEMP_BIN_K = 2.0
# Icing (0.46.0): owner's data 2026-12-05…07 – heat ∝ 1 − 3.2 %/K · (gap − mean gap) at every
# frequency (25–82 Hz), gap = outdoor − evaporator (BT16); model error 0.44 → 0.28 kW
ICE_PRIOR = 0.032
ICE_MAX = 0.08
ICE_FACTOR_MIN, ICE_FACTOR_MAX = 0.6, 1.25
ICE_GAP_WEIGHT = 0.05       # EMA weight of one settled cycle for the mean gap
ICE_DECAY = 0.995           # forgetting of the slope regression per settled cycle
ICE_MIN_SAMPLES = 30
ICE_PRIOR_SAMPLES = 100.0   # the slope is pulled to the prior with this weight: 10-min samples pair an
                            # instant gap with an interval-mean heat, which flattens the slope
ICE_MIN_GAP_SAMPLES = 6     # the factor acts once the mean gap has this many samples (0.47.0: 5-min samples)
ICE_MIN_SPREAD_K = 1.5      # the slope is learned only when the gap varied this much
ICE_STEP_HZ = 2             # the icing part of the cap rises at most this much per cycle
# Smallest frequency per 1 °C (0.46.0): owner – a 25-Hz cap at −2 °C runs at 30 Hz
FLOOR_MARGIN_HZ = 2.5       # settled this much above the cap = it cannot go lower (it overshoots a cap by 1–2 Hz)
FLOOR_CAP_RANGE_HZ = 15.0   # only caps up to min + this teach the floor (a lowered high cap the NIBE is
                            # still ramping down from is no floor; the owner's floor is 28–33 Hz)
FLOOR_NEAR_K = 3.0
FLOOR_RISE_HZ = 6.0         # 0.87.3: a floor this far above the floor of a colder bin is implausible
FLOOR_RISE_K = 5.0          # ... colder bins within this many K are compared
AT_CAP_MEMORY_H = 6.0       # 0.87.3: ran settled at a low cap at this °C within this time → it can go that low
AT_CAP_NEAR_K = 1
LOG_KEEP = 200              # learning history for the dashboard charts (comparisons, floor updates)
ICE_SAMPLES_KEEP = 400      # (gap − mean gap, relative heat) pairs for the icing chart


# ---------------------------------------------------------------------------
# Switch
# ---------------------------------------------------------------------------
def enabled(ha: Any = None, states: Optional[Dict[str, Any]] = None) -> bool:
    """Option on and, with a switch entity, the switch on (an unknown switch state = off)."""
    if not bool(config.HP_FREQ_LIMIT_ENABLED):
        return False
    ent = str(config.HP_FREQ_LIMIT_SWITCH_ENTITY or "")
    if not ent:
        return True
    if ha is None:
        return False
    try:
        return bool(ha.get_state(ent, states or {}, is_binary=True))
    except Exception:
        return False


def min_hz() -> int:
    return int(config.HP_FREQ_LIMIT_MIN_HZ)


def max_hz() -> int:
    return int(config.HP_FREQ_LIMIT_MAX_HZ)


def low_min_hz() -> int:
    """The NIBE's own minimum frequency (0.48.0), never above the lowest cap."""
    return int(min(int(config.HP_FREQ_LIMIT_LOW_MIN_HZ), min_hz()))


def _set_zone_at(temp: Optional[float]) -> bool:
    """From the set ``hp_freq_limit_low_zone_above_c`` up the NIBE may run below the lowest cap (0.48.0)."""
    return temp is not None and min_hz() > low_min_hz() \
        and float(temp) >= float(config.HP_FREQ_LIMIT_LOW_ZONE_ABOVE_C)


def line_hz(temp: Optional[float], prof: Optional[Dict[str, Any]] = None) -> Optional[float]:
    """The smallest frequency of the learned line in whole Hz (:mod:`floorline`); None with the option off or
    where nothing was learned – then the set threshold and minimum count."""
    hz = floorline.hz_at(temp, prof) if floorline.enabled() else None
    return None if hz is None else float(round(hz))


def low_zone_at(temp: Optional[float], prof: Optional[Dict[str, Any]] = None) -> bool:
    """Whether the NIBE may run below the lowest cap at ``temp``: by the learned line, else by the set threshold."""
    hz = line_hz(temp, prof)
    return _set_zone_at(temp) if hz is None else hz < min_hz()


def low_zone(st: Dict[str, Any], temp: Optional[float], prof: Optional[Dict[str, Any]] = None) -> bool:
    """:func:`low_zone_at` with a hysteresis of ``LOW_ZONE_HYST_K`` (kept in ``st["low_zone"]``)."""
    if temp is None:
        st["low_zone"] = False
        return False
    on = low_zone_at(temp, prof) or bool(st.get("low_zone") and low_zone_at(float(temp) + LOW_ZONE_HYST_K, prof))
    st["low_zone"] = bool(on)
    drop_set_floors(st)
    return bool(on)


def floor_is_set(temp: Optional[float]) -> bool:
    """0.111.1 (owner): in the 20–25 Hz range above the set threshold no minimum per 1 °C is learned – judged by
    the temperature and by its 1-°C step.  The line (:mod:`floorline`) learns there from the profile."""
    return temp is not None and (_set_zone_at(temp) or _set_zone_at(int(round(float(temp)))))


def learned_floors(st: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    """The learned smallest frequencies that count: the 1-°C steps below the set threshold.  Steps
    above it (learned before 0.111.1 or before the threshold was moved) are ignored."""
    return {k: v for k, v in ((st or {}).get("floor") or {}).items() if not _set_zone_at(int(k))}


def drop_set_floors(st: Dict[str, Any]) -> None:
    """Remove the stored steps inside the 20–25 Hz range."""
    if st.get("floor"):
        st["floor"] = learned_floors(st)


# ---------------------------------------------------------------------------
# Heat per frequency
# ---------------------------------------------------------------------------
def _tkey(temp: float) -> str:
    return f"{math.floor(float(temp) / TEMP_BIN_K) * TEMP_BIN_K:g}"


def curve(temp: float, prof: Optional[Dict[str, Any]] = None) -> Tuple[List[float], List[float], str]:
    """(frequencies, heat [kW], source) at ``temp``, monotone in the frequency.

    Bin means within ``NEAR_BIN_K`` are shifted to ``temp`` with the fit's slope dq/dT = c + d·f,
    grouped per 5-Hz bin (minute-weighted) and made non-decreasing; with fewer than two points the
    linear fit gives the curve."""
    prof = prof if prof is not None else hpprofile.load()
    res = hpprofile.fit(prof)
    c = res.get("coef") or {}
    groups: Dict[float, List[float]] = {}
    for r in hpprofile.bin_means(prof):
        if abs(r["temp_c"] - temp) > NEAR_BIN_K:
            continue
        slope = float(c.get("c", 0.0)) + float(c.get("d", 0.0)) * r["freq_hz"]
        q = r["heat_kw"] + slope * (temp - r["temp_c"])
        key = math.floor(r["freq_hz"] / hpprofile.FREQ_BIN_HZ) * hpprofile.FREQ_BIN_HZ
        g = groups.setdefault(key, [0.0, 0.0, 0.0])
        g[0] += r["minutes"] * r["freq_hz"]
        g[1] += r["minutes"] * q
        g[2] += r["minutes"]
    pts = sorted((g[0] / g[2], g[1] / g[2]) for g in groups.values() if g[2] > 0)
    if len(pts) >= 2:
        f = [p[0] for p in pts]
        q = [float(v) for v in np.maximum.accumulate([p[1] for p in pts])]
        return f, q, "bins"
    if res.get("calibrated"):
        f = [float(min_hz()) * 0.5, float(max_hz())]
        return f, [hpprofile.heat_kw(res, v, temp) or 0.0 for v in f], "fit"
    return [], [], "none"


def _fit_heat(temp: float, freq: float, prof: Dict[str, Any]) -> Optional[float]:
    res = hpprofile.fit(prof)
    return hpprofile.heat_kw(res, freq, temp) if res.get("coef") else None


def profile_heat(freq: float, temp: float, prof: Optional[Dict[str, Any]] = None) -> Optional[float]:
    """Heat [kW, gross] of the profile alone, without a learned correction.  Beyond the bins the fit's
    frequency slope extends the curve (e.g. 25 Hz in frost, where the NIBE itself never goes)."""
    prof = prof if prof is not None else hpprofile.load()
    f, q, src = curve(temp, prof)
    if not f:
        return None
    if f[0] <= freq <= f[-1] or src != "bins":
        base = float(np.interp(freq, f, q))
    else:
        edge_f, edge_q = (f[0], q[0]) if freq < f[0] else (f[-1], q[-1])
        a, b = _fit_heat(temp, freq, prof), _fit_heat(temp, edge_f, prof)
        base = edge_q + ((a - b) if a is not None and b is not None else 0.0)
    return base


def heat_at(freq: float, temp: float, st: Optional[Dict[str, Any]] = None,
            prof: Optional[Dict[str, Any]] = None) -> Optional[float]:
    """Heat [kW, gross] at ``freq`` and ``temp``, with the learned offset."""
    prof = prof if prof is not None else hpprofile.load()
    base = profile_heat(freq, temp, prof)
    return None if base is None else max(0.0, base + offset_kw(st or {}, temp, freq, prof))


def hz_for_heat(q_kw: float, temp: float, st: Optional[Dict[str, Any]] = None,
                prof: Optional[Dict[str, Any]] = None) -> Optional[Dict[str, Any]]:
    """Whole-Hz cap for ``q_kw`` (gross) at ``temp``, clamped to [min, max]; None without a profile."""
    prof = prof if prof is not None else hpprofile.load()
    f, q, src = curve(temp, prof)
    if not f:
        return None
    lo, hi = float(min_hz()), float(max_hz())
    grid = np.arange(lo, hi + 0.5, 1.0)
    base = np.array([profile_heat(v, temp, prof) for v in grid], dtype=float)
    heat = np.maximum(np.nan_to_num(base + offsets_kw(st if st is not None else {}, temp, grid, prof)), 0.0)
    heat = np.maximum.accumulate(heat)
    idx = int(np.searchsorted(heat, float(q_kw) - 1e-9))
    hz = int(grid[min(idx, len(grid) - 1)])
    return {"hz": hz, "source": src, "predicted_kw": round(float(heat[min(idx, len(grid) - 1)]), 3),
            "top_hz": round(float(f[-1]), 1)}


def rate_kw(mean_kw: float, occ: Optional[float]) -> float:
    """0.73.1: the heat in the minutes without hot water for an hourly mean ``mean_kw`` when a
    charge takes ``occ`` of the hour (the plan's ``Q ≤ p_max·(1 − occ)``)."""
    if occ is None:
        return float(mean_kw)
    try:
        o = min(max(float(occ), 0.0), 0.95)
    except (TypeError, ValueError):
        return float(mean_kw)
    return float(mean_kw) / (1.0 - o)


def plan_freqs(heat_net: List[Optional[float]], temps: List[Optional[float]],
               humidity: Optional[List[Optional[float]]] = None, st: Optional[Dict[str, Any]] = None,
               prof: Optional[Dict[str, Any]] = None, off_kw: float = 0.05,
               occ: Optional[List[Optional[float]]] = None) -> List[Optional[int]]:
    """0.72.0: the compressor frequency each plan hour needs (whole Hz, None = no heat or unknown).

    The plan's heat is net of defrosts when ``storage_defrost_net_heat`` is on and the defrost
    profile is calibrated; then the gross heat while running comes from
    ``dfprofile.gross_for_net``.  The frequency is the smallest one from :func:`floor_hz` up to
    :func:`max_hz` whose heat (profile curve plus learned offset, as :func:`heat_at`) reaches it –
    no icing, which the live limit adds minute by minute.  The curve is built once per hour.

    0.73.1: ``occ`` is the share of each hour a hot-water charge takes; the hour's heat is a mean
    given in the rest of the hour, so the frequency is the one for :func:`rate_kw`."""
    n = len(heat_net)
    out: List[Optional[int]] = [None] * n
    if not config.HP_COMPRESSOR_FREQUENCY_ENTITY:
        return out
    prof = prof if prof is not None else hpprofile.load()
    res = hpprofile.fit(prof)
    if not res.get("calibrated"):
        return out
    st = st or {}
    net = False
    try:
        from . import dfprofile
        net = bool(config.STORAGE_DEFROST_NET_HEAT) and dfprofile.configured() and dfprofile.calibrated()
    except Exception:                                    # noqa: BLE001 – a broken defrost file: gross = net
        net = False
    hi = float(max_hz())
    for h in range(n):
        q, t = heat_net[h], temps[h] if h < len(temps) else None
        if q is None or t is None or float(q) < off_kw:
            continue
        q, t = rate_kw(float(q), occ[h] if occ and h < len(occ) else None), float(t)
        if net:
            rh = humidity[h] if humidity and h < len(humidity) else None
            try:
                q = float(dfprofile.gross_for_net(q, t, rh)["gross_kw"])
            except Exception:                            # noqa: BLE001
                pass
        f, qc, src = curve(t, prof)
        if not f:
            continue
        lo = float(floor_hz(t, st, prof=prof))
        grid = np.arange(lo, hi + 0.5, 1.0)
        base = np.interp(grid, f, qc)
        if src == "bins" and res.get("coef"):
            for i, v in enumerate(grid):                 # beyond the bins: the fit's slope, as heat_at
                if v < f[0] or v > f[-1]:
                    edge_f, edge_q = (f[0], qc[0]) if v < f[0] else (f[-1], qc[-1])
                    a, b = hpprofile.heat_kw(res, float(v), t), hpprofile.heat_kw(res, float(edge_f), t)
                    base[i] = edge_q + ((a - b) if a is not None and b is not None else 0.0)
        heat = np.maximum.accumulate(np.maximum(base + offsets_kw(st, t, grid, prof), 0.0))
        idx = int(np.searchsorted(heat, q - 1e-9))
        out[h] = int(grid[min(idx, len(grid) - 1)])
    return out


def floor_hz(temp: Optional[float] = None, st: Optional[Dict[str, Any]] = None, low: Optional[bool] = None,
             prof: Optional[Dict[str, Any]] = None) -> float:
    """The lowest reachable frequency (0.48.0).  With ``hp_freq_limit_floor_line`` the learned line, where there
    is one.  Else below ``hp_freq_limit_low_zone_above_c`` the lowest settable cap – or the smallest frequency
    learned at this temperature (in frost the NIBE runs 28–33 Hz with a 25-Hz cap); from there up always the
    NIBE's own set minimum ``hp_freq_limit_low_min_hz`` (0.111.1: nothing learned there).  ``low`` overrides the
    threshold test (hysteresis of :func:`decide`)."""
    line = line_hz(temp, prof)
    return set_floor_hz(temp, st, low) if line is None else line


def set_floor_hz(temp: Optional[float] = None, st: Optional[Dict[str, Any]] = None, low: Optional[bool] = None) -> float:
    """:func:`floor_hz` by the set threshold and minimum and the minima per 1 °C, without the learned line."""
    zone = _set_zone_at(temp) if low is None else bool(low)
    if zone:
        return float(low_min_hz())
    lo = float(min_hz())
    learned = floor_learned(st, temp)
    if learned is not None and learned > lo:
        return float(round(learned))
    return lo


def floor_line(st: Optional[Dict[str, Any]], prof: Optional[Dict[str, Any]] = None) -> List[Tuple[float, float]]:
    """Points (outdoor °C, Hz) of the smallest frequency the plan uses, for the chart: the learned line with
    ``hp_freq_limit_floor_line``, else from the coldest learned step up, with the step at
    ``hp_freq_limit_low_zone_above_c``."""
    if floorline.enabled() and floorline.points(prof):
        return [(t, hz) for t, hz, _ in floorline.points(prof)]
    keys = [int(k) for k in learned_floors(st)]
    if not keys:
        return []
    thr = float(config.HP_FREQ_LIMIT_LOW_ZONE_ABOVE_C)
    zone = _set_zone_at(thr)
    end = max(max(keys) + 1.0, thr) if zone else max(keys) + 1.0
    temps = [t for t in np.arange(min(keys), end + 1e-9, 0.5) if not (zone and t >= thr - 1e-9)]
    pts = [(round(float(t), 1), floor_hz(float(t), st, low=False)) for t in temps]
    if zone:
        pts += [(thr, floor_hz(thr - 0.01, st, low=False)), (thr, float(low_min_hz())),
                (thr + 6.0, float(low_min_hz()))]
    return pts


def adjust_limits(lim: Optional[Dict[str, Any]], temps: List[float], st: Optional[Dict[str, Any]] = None,
                  prof: Optional[Dict[str, Any]] = None) -> Optional[Dict[str, Any]]:
    """Plan limits while the limit is on: the smallest continuous heat is the heat at
    :func:`floor_hz` (20 Hz from ``hp_freq_limit_low_zone_above_c`` up, the 25-Hz cap or the learned
    smallest frequency below; with ``hp_freq_limit_floor_line`` the learned line)."""
    if not lim or not lim.get("min_kw"):
        return lim
    prof = prof if prof is not None else hpprofile.load()
    out = dict(lim)
    lo, flo = [], []
    for i, t in enumerate(temps):
        fl = floor_hz(float(t), st, prof=prof)
        q = heat_at(fl, float(t), st, prof)
        q = lim["min_kw"][i] if q is None else float(q)
        lo.append(round(q, 3))
        flo.append(int(round(fl)))
    out.update(min_kw=lo, f_min_hz=flo, freqlimit=True)
    return out


# ---------------------------------------------------------------------------
# Icing (0.46.0)
# ---------------------------------------------------------------------------
def gap_ref(st: Dict[str, Any], temp: float) -> Optional[float]:
    """Mean source − evaporator gap while running (all icing states, like the profile bins): per
    2-K bin, else the overall mean; None before anything was learned."""
    ice = st.get("ice") or {}
    if float(ice.get("n", ICE_MIN_GAP_SAMPLES)) < ICE_MIN_GAP_SAMPLES:
        return None
    k = (ice.get("gap") or {}).get(_tkey(temp))
    if k is not None:
        return float(k)
    return float(ice["gap_all"]) if ice.get("gap_all") is not None else None


def ice_slope(st: Dict[str, Any]) -> float:
    """Relative heat loss per K of gap above the mean (learned; prior 3.2 %/K from the owner's data)."""
    ice = st.get("ice") or {}
    return float(ice.get("a", ICE_PRIOR))


def ice_factor(st: Dict[str, Any], temp: Optional[float], gap: Optional[float]) -> float:
    """Heat relative to the profile (mean icing): < 1 with more ice than on average, > 1 with a clean
    evaporator; 1 without an evaporator reading or before the mean gap is known."""
    if temp is None or gap is None:
        return 1.0
    ref = gap_ref(st, temp)
    if ref is None:
        return 1.0
    return float(np.clip(1.0 - ice_slope(st) * (float(gap) - ref), ICE_FACTOR_MIN, ICE_FACTOR_MAX))


def _keep(lst: List[Any], item: Any, n: int) -> List[Any]:
    lst.append(item)
    return lst[-n:]


def _learn_ice(st: Dict[str, Any], temp: float, gap: float, rel: Optional[float],
               now: Optional[float] = None) -> None:
    """One settled cycle: the mean gap per bin and the slope of the relative heat on the gap."""
    ice = st.setdefault("ice", {})
    ice["n"] = int(ice.get("n", 0)) + 1
    gaps = ice.setdefault("gap", {})
    k = _tkey(temp)
    gaps[k] = round(float(gap) if k not in gaps else float(gaps[k]) + ICE_GAP_WEIGHT * (float(gap) - float(gaps[k])), 3)
    ice["gap_all"] = round(float(gap) if ice.get("gap_all") is None
                           else float(ice["gap_all"]) + ICE_GAP_WEIGHT * (float(gap) - float(ice["gap_all"])), 3)
    if rel is None:
        return
    x = float(gap) - float(gaps[k])
    ice["samples"] = _keep(list(ice.get("samples") or []),
                           [round(float(now or 0.0)), round(x, 2), round(float(rel), 4), round(float(temp), 1)],
                           ICE_SAMPLES_KEEP)
    sums = ice.setdefault("sums", {"n": 0.0, "x": 0.0, "y": 0.0, "xx": 0.0, "xy": 0.0})
    for key in sums:
        sums[key] *= ICE_DECAY
    sums["n"] += 1.0
    sums["x"] += x
    sums["y"] += rel
    sums["xx"] += x * x
    sums["xy"] += x * rel
    n = sums["n"]
    var = sums["xx"] / n - (sums["x"] / n) ** 2
    if n >= ICE_MIN_SAMPLES and var >= ICE_MIN_SPREAD_K ** 2:
        slope = (sums["xy"] / n - sums["x"] / n * sums["y"] / n) / var
        a = (n * float(np.clip(-slope, 0.0, ICE_MAX)) + ICE_PRIOR_SAMPLES * ICE_PRIOR) / (n + ICE_PRIOR_SAMPLES)
        ice["a"] = round(float(a), 4)


# ---------------------------------------------------------------------------
# Learned smallest frequency per 1 °C (0.46.0)
# ---------------------------------------------------------------------------
def _fkey(temp: float) -> str:
    return f"{int(round(float(temp)))}"


def floor_plausible(fl: Dict[str, Any], temp: float, hz: float) -> bool:
    """0.87.3: the NIBE's smallest frequency does not rise towards warmer temperatures.  ``hz`` at
    ``temp`` is implausible when it lies more than ``FLOOR_RISE_HZ`` above the floor of a colder
    learned bin within ``FLOOR_RISE_K`` (a defrost's ramp-up once taught 48 Hz at 0 °C next to
    25 Hz at −2 °C)."""
    t = int(round(float(temp)))
    colder = [float(v) for k, v in (fl or {}).items() if t - FLOOR_RISE_K <= int(k) < t]
    return not colder or float(hz) <= min(colder) + FLOOR_RISE_HZ


def note_at_cap(st: Dict[str, Any], temp: float, now: float, hz: float) -> None:
    """0.87.3: the heat pump ran settled at (or below) a low cap at ``temp`` with ``hz`` – the lowest
    such frequency per 1-°C step within ``AT_CAP_MEMORY_H`` is remembered."""
    ac = st.setdefault("at_cap", {})
    for k in [k for k, v in ac.items() if not isinstance(v, dict) or now - float(v.get("at", 0)) > AT_CAP_MEMORY_H * 3600.0]:
        ac.pop(k, None)
    k = _fkey(temp)
    old = ac.get(k)
    ac[k] = {"at": float(now), "hz": int(round(min(float(hz), float(old["hz"])) if old else float(hz)))}


def recently_at_cap(st: Dict[str, Any], temp: float, now: float, hz: float) -> bool:
    """0.87.3: it ran clearly below ``hz`` at this °C (±``AT_CAP_NEAR_K``) within ``AT_CAP_MEMORY_H``,
    following a cap – so ``hz`` now is a gap in the limit (defrost programme, hot water, a restart,
    anything else), never its smallest frequency."""
    t = int(round(float(temp)))
    return any(isinstance(v, dict) and abs(int(k) - t) <= AT_CAP_NEAR_K
               and now - float(v.get("at", 0)) <= AT_CAP_MEMORY_H * 3600.0
               and float(hz) >= float(v.get("hz", hz)) + FLOOR_MARGIN_HZ
               for k, v in (st.get("at_cap") or {}).items())


def implausible_floors(fl: Dict[str, Any]) -> List[str]:
    """The bins of ``fl`` that :func:`floor_plausible` rejects against the other bins."""
    return [k for k, v in (fl or {}).items()
            if not floor_plausible({kk: vv for kk, vv in fl.items() if kk != k}, float(k), float(v))]


def floor_learned(st: Optional[Dict[str, Any]], temp: Optional[float]) -> Optional[float]:
    """The NIBE's own smallest frequency near ``temp`` (learned where it ran above a lower cap):
    the 1-°C bin, else interpolated between the nearest learned bins within ``FLOOR_NEAR_K``.
    Implausible bins (:func:`floor_plausible`) are skipped (0.87.3)."""
    fl = learned_floors(st)
    for k in implausible_floors(fl):
        fl.pop(k, None)
    if temp is None or not fl:
        return None
    pts = sorted((int(k), float(v)) for k, v in fl.items())
    t = float(temp)
    exact = fl.get(_fkey(t))
    if exact is not None:
        return float(exact)
    lo = [p for p in pts if p[0] <= t and t - p[0] <= FLOOR_NEAR_K]
    hi = [p for p in pts if p[0] >= t and p[0] - t <= FLOOR_NEAR_K]
    if lo and hi:
        return float(round(np.interp(t, [lo[-1][0], hi[0][0]], [lo[-1][1], hi[0][1]])))
    near = lo[-1:] + hi[:1]
    return float(near[0][1]) if near else None


def _learn_floor(st: Dict[str, Any], temp: float, freq: float, cap: float,
                 now: Optional[float] = None) -> Optional[Dict[str, Any]]:
    """The heat pump ran settled above the cap → it cannot go lower here; it ran at a cap below the
    learned value → the learned value was too high."""
    drop_set_floors(st)
    if cap > float(min_hz()) + FLOOR_CAP_RANGE_HZ or floor_is_set(temp):
        return None
    fl = st.setdefault("floor", {})
    k = _fkey(temp)
    old = fl.get(k)
    if freq > cap + FLOOR_MARGIN_HZ:
        obs = int(round(freq))
        if not floor_plausible(fl, temp, obs) or (now is not None and recently_at_cap(st, temp, now, obs)):
            return None
    elif old is not None and freq <= cap + 0.5 and cap < int(old):
        obs = int(max(cap, min_hz()))
    else:
        return None
    new = obs                                     # whole Hz, taken at once (0.47.0: owner – far too slow)
    fl[k] = int(max(min_hz(), min(new, max_hz())))
    return {"temp_c": int(k), "floor_hz": fl[k], "freq_hz": int(round(freq)), "cap_hz": int(cap)}


# ---------------------------------------------------------------------------
# Learned offset
# ---------------------------------------------------------------------------
def offset_kw(st: Dict[str, Any], temp: float, freq: Optional[float] = None,
              prof: Optional[Dict[str, Any]] = None) -> float:
    """The correction of the profile in force: one value per 2 K, or with ``hp_freq_limit_correction_by_hz``
    the one for this frequency (:mod:`floortwin.heatcorr`)."""
    if freq is not None and heatcorr.enabled():
        return float(offsets_kw(st, temp, [float(freq)], prof)[0])
    return float((st.get("offset") or {}).get(_tkey(temp), 0.0))


def offsets_kw(st: Dict[str, Any], temp: float, freqs: Any, prof: Optional[Dict[str, Any]] = None) -> np.ndarray:
    """:func:`offset_kw` at each of ``freqs``."""
    if not heatcorr.enabled():
        return np.full(len(freqs), offset_kw(st, temp))
    fit_correction(st, prof)
    return heatcorr.over(st, freqs, temp)


def fit_correction(st: Dict[str, Any], prof: Optional[Dict[str, Any]] = None) -> None:
    """Bring the correction per frequency to the present profile (also while the option is off)."""
    prof = prof if prof is not None else hpprofile.load()
    heatcorr.ensure(st, prof, lambda f, t: profile_heat(f, t, prof))


def learn_offset(st: Dict[str, Any], freq: float, temp: float, err: float, weight: float, deadband: float,
                 prof: Optional[Dict[str, Any]] = None) -> Tuple[bool, float]:
    """One comparison for both corrections.  ``err``: ice-free heat measured − expected with the correction in
    force [kW].  Returns whether that correction changed, and its new value."""
    prof = prof if prof is not None else hpprofile.load()
    fit_correction(st, prof)
    base = profile_heat(freq, temp, prof) or 0.0
    raw = float(err) + offset_kw(st, temp, freq, prof)                      # against the profile alone
    err_bin = raw - offset_kw(st, temp)
    heatcorr.note_error(st, freq, temp, {"bin": err_bin, "hz": raw - heatcorr.at(st, freq, temp)})
    heatcorr.learn(st, prof, lambda f, t: profile_heat(f, t, prof), freq, temp, base + raw)
    changed = abs(err_bin) > deadband
    if changed:
        offs, k = st.setdefault("offset", {}), _tkey(temp)
        offs[k] = round(float(np.clip(float(offs.get(k, 0.0)) + weight * err_bin, -MAX_OFFSET_KW, MAX_OFFSET_KW)), 4)
    if heatcorr.enabled():                                                  # every comparison counts
        return True, round(offset_kw(st, temp, freq, prof), 4)
    return changed, offset_kw(st, temp)


def learn(st: Dict[str, Any], now: float, freq: Optional[float], delivered_kw: Optional[float],
          temp: Optional[float], blocked: bool, prof: Optional[Dict[str, Any]] = None,
          why: Optional[str] = None, evap: Optional[float] = None,
          cap: Optional[float] = None) -> Optional[Dict[str, Any]]:
    """One cycle of learning; returns the update when a block was taken over.

    ``blocked``: hot water or a defrost (``why`` names it; the reason the learning waits is kept in
    ``st["learn"]["blocked"]`` for the status line, 0.45.1).  Since 0.46.0 only the defrost itself
    and ``DEFROST_RECOVERY_MIN`` after it are skipped (the NIBE runs at its maximum then) – before,
    the open defrost balance blocked nearly every cycle at −3…−6 °C (defrost every ~50–60 min).
    A cycle is settled when the frequency is within ``STEADY_HZ`` of the previous cycle's (a cap
    rising with the icing stays settled); the measured heat is divided by the icing factor
    (``evap``) before it is compared with the profile.  ``cap``: the cap in force since the last
    cycle – a settled frequency above it teaches the smallest frequency at this temperature."""
    if freq is not None:
        freq = float(round(float(freq)))          # whole Hz (the sensor shows the ramp in tenths)
    running = freq is not None and freq > 5.0
    if not running:
        st["run_since"] = None
    elif st.get("run_since") is None or float(st["run_since"]) > now:      # later than now: the clock was set back
        st["run_since"] = float(now)
    if blocked and why == "defrost":
        st["last_defrost"] = float(now)
    prev_f = st.get("prev_f")
    st["prev_f"] = float(freq) if running and not blocked else None
    lt = st.get("learn") or {}
    st["learn"] = lt
    last_t = lt.get("t")
    lt["t"] = float(now)
    reason = None
    if blocked:
        reason = why or "blocked"
    elif not running:
        reason = "off"
    elif now - float(st["run_since"]) < START_MIN * 60.0:
        reason = "start"
    elif st.get("last_defrost") is not None and 0.0 <= now - float(st["last_defrost"]) < DEFROST_RECOVERY_MIN * 60.0:
        reason = "after_defrost"
    elif delivered_kw is None or temp is None:
        reason = "no_data"
    if reason:
        st["learn"] = {"t": float(now), "blocked": reason}
        return None
    if prev_f is None or abs(float(freq) - float(prev_f)) > STEADY_HZ or lt.get("since") is None:
        st["learn"] = {"t": float(now), "ref": float(freq), "since": float(now), "kwh": 0.0, "pred": 0.0,
                       "h": 0.0, "ta": 0.0, "blocked": "freq_change" if prev_f is not None else None}
        return None
    lt["ref"] = float(freq)
    gap = float(temp) - float(evap) if evap is not None else None
    base = heat_at(float(freq), float(temp), st, prof)
    if gap is not None and now - float(lt["since"]) >= SETTLE_MIN * 60.0:
        _learn_ice(st, float(temp), gap, (float(delivered_kw) / base - 1.0) if base and base > 0.3 else None,
                   now=now)
    floor = None
    if cap is not None and (st.get("cap_ref") is None or abs(float(cap) - float(st["cap_ref"])) >= 1.0):
        st["cap_ref"], st["cap_since"] = float(cap), float(now)   # 0.55.1: the cap must have held too
    cap_held = cap is not None and now - float(st.get("cap_since") or now) >= SETTLE_MIN * 60.0
    if cap_held and now - float(lt["since"]) >= SETTLE_MIN * 60.0:
        if float(freq) <= float(cap) + 0.5 and float(cap) <= float(min_hz()) + FLOOR_CAP_RANGE_HZ:
            note_at_cap(st, float(temp), float(now), float(freq))
        floor = _learn_floor(st, float(temp), float(freq), float(cap), now=float(now))
        if floor:
            st["last_floor"] = dict(floor, at=float(now))
            st["log"] = _keep(list(st.get("log") or []), dict(floor, kind="floor", at=round(float(now))), LOG_KEEP)
    if now - float(lt["since"]) < SETTLE_MIN * 60.0 or last_t is None or base is None:
        return floor and {"floor": floor}
    fac = ice_factor(st, float(temp), gap)
    dt_h = min(0.5, max(0.0, (now - float(last_t)) / 3600.0))
    lt["kwh"] = float(lt.get("kwh") or 0.0) + float(delivered_kw) / fac * dt_h
    lt["pred"] = float(lt.get("pred") or 0.0) + float(base) * dt_h
    lt["raw"] = float(lt.get("raw") or 0.0) + float(delivered_kw) * dt_h        # 0.53.2: as measured
    lt["pred_ice"] = float(lt.get("pred_ice") or 0.0) + float(base) * fac * dt_h  # profile with the ice
    lt["ta"] = float(lt.get("ta") or 0.0) + float(temp) * dt_h
    lt["h"] = float(lt.get("h") or 0.0) + dt_h
    if lt["h"] * 60.0 < AVERAGE_MIN - 1e-6:
        return floor and {"floor": floor}
    mean_kw, pred, ta = lt["kwh"] / lt["h"], lt["pred"] / lt["h"], lt["ta"] / lt["h"]
    raw = float(lt.get("raw") or 0.0) / lt["h"]
    pred_ice = float(lt.get("pred_ice") or 0.0) / lt["h"]
    lt.update(kwh=0.0, pred=0.0, h=0.0, ta=0.0, raw=0.0, pred_ice=0.0)
    err = mean_kw - pred
    # 0.53.2: like the minute loop – the heat as measured against the profile with the ice (the
    # error stays ice-free); the mean ice factor lets the page show the ice-free profile too
    out = {"freq_hz": int(freq), "temp_c": round(ta, 1), "measured_kw": round(raw, 3),
           "predicted_kw": round(pred_ice, 3), "error_kw": round(err, 3), "changed": False,
           "ice_factor": round(pred_ice / pred, 3) if pred > 0 else round(fac, 3)}
    changed, off = learn_offset(st, float(freq), ta, err, LEARN_WEIGHT, DEADBAND_KW, prof)
    if changed:
        out.update(changed=True, offset_kw=off)
    st["last_learn"] = dict(out, at=float(now))
    st["log"] = _keep(list(st.get("log") or []),
                      dict(out, kind="heat", at=round(float(now)), offset_now_kw=round(off, 4),
                           ice_slope=round(ice_slope(st), 4)), LOG_KEEP)
    if floor:
        out["floor"] = floor
    return out


# ---------------------------------------------------------------------------
# Decision per cycle
# ---------------------------------------------------------------------------
def lagging(fl: Optional[Dict[str, Any]]) -> bool:
    """0.61.2: cap mode and the compressor clearly below the published cap while the heat is short
    (owner 2026-12-10: cap 49 Hz, compressor 43 Hz after a hot water charge)."""
    if not fl or fl.get("mode") != "cap":
        return False
    hz, freq = fl.get("hz"), fl.get("freq_now_hz")
    wanted, got = fl.get("wanted_kw"), fl.get("delivered_kw")
    if hz is None or freq is None or wanted is None or got is None:
        return False
    return float(freq) <= float(hz) - LAG_HZ and float(got) < float(wanted)


def gm_target(est: Optional[Dict[str, Any]], mode: str, lagging: bool = False) -> Optional[float]:
    """GM the drive steers to: deep in cap mode, just past gm_start in smallest-stage mode,
    gm_start − ``hp_freq_limit_low_gm_tolerance`` in low mode (20–25 Hz, 0.48.0) – never
    closer than ``AUX_MARGIN_GM`` to the aux start (gm_start − ``hp_gm_aux_start_difference``).

    ``lagging`` (0.61.2, cap mode): the compressor stays below the cap, so the target goes at least
    ``MAX_STAGE_EXTRA_GM`` past the GM of the highest stage (gm_start − ``MAX_STAGE_SHARE`` ×
    difference) – still never closer than ``AUX_MARGIN_GM`` to the aux start."""
    if not est or est.get("gm_start") is None:
        return None
    start = float(est["gm_start"])
    from .hpdrive import aux_difference
    aux = start - aux_difference(est)
    if mode == "low":
        want = start - float(config.HP_FREQ_LIMIT_LOW_GM_TOLERANCE)
    elif mode == "smallest":
        want = start - SHALLOW_GM_BELOW_START
    else:
        want = float(config.HP_FREQ_LIMIT_GM_TARGET)
        if lagging:
            diff = aux_difference(est)
            want = min(want, start - MAX_STAGE_SHARE * diff - MAX_STAGE_EXTRA_GM)
    return max(want, aux + AUX_MARGIN_GM)


def learn_status(st: Dict[str, Any], now: float) -> Dict[str, Any]:
    """Where the learning stands (0.45.1): for the status line, read-only."""
    lt = st.get("learn") or {}
    ice = st.get("ice") or {}
    out: Dict[str, Any] = {"blocked": lt.get("blocked"), "last": st.get("last_learn"),
                           "ice_slope": round(ice_slope(st), 4), "ice_learned": "a" in ice,
                           "floor": dict(sorted(learned_floors(st).items(), key=lambda kv: int(kv[0]))),
                           "last_floor": st.get("last_floor"), "last_defrost": st.get("last_defrost")}
    if lt.get("blocked") == "start" and st.get("run_since") is not None:
        out["start_left_min"] = round(max(0.0, START_MIN - (now - float(st["run_since"])) / 60.0), 0)
    if lt.get("ref") is not None and lt.get("since") is not None:
        steady = max(0.0, (now - float(lt["since"])) / 60.0)
        avg = float(lt.get("h") or 0.0) * 60.0
        out.update(ref_hz=int(round(float(lt["ref"]))), steady_min=round(steady, 0), avg_min=round(avg, 0),
                   next_in_min=round(max(0.0, SETTLE_MIN - steady) + max(0.0, AVERAGE_MIN - avg), 0))
    return out


RUN_HZ = 5.0               # 0.82.2: above this the compressor runs
ABOVE_HZ = 2               # the measured frequency counts as above the limit beyond this


def track(st: Dict[str, Any], now: float, info: Dict[str, Any]) -> Dict[str, Any]:
    """0.82.2: what happened last (start, hot water, defrost, a lowered limit) and since when the
    compressor runs above the limit – the NIBE follows a lower limit only slowly (owner's log
    01.–15.12.: 96 episodes above it, median 10 min, after a lowered limit or a start/release).

    Called once per cycle after :func:`decide` with ``freq_now_hz`` in ``info``; returns the
    fields for the cycle row (``last_event``, ``last_event_min``, ``above_min``)."""
    freq, status, hz = info.get("freq_now_hz"), info.get("status"), info.get("hz")
    running = freq is not None and float(freq) >= RUN_HZ
    ev = None
    if status in ("released", "held"):
        reason = info.get("reason")
        ev = "dhw" if reason == "dhw" else "defrost" if reason == "defrost" or status == "held" else None
    elif running and st.get("was_running") is False:
        ev = "start"
    elif status == "limiting" and hz is not None and st.get("prev_hz") is not None and int(hz) < int(st["prev_hz"]):
        ev = "lowered"
    if ev:
        st["last_event"] = {"kind": ev, "at": float(now)}
    if freq is not None:
        st["was_running"] = running
    st["prev_hz"] = int(hz) if status == "limiting" and hz is not None else None
    above = status == "limiting" and running and hz is not None and float(freq) > float(hz) + ABOVE_HZ
    if not above:
        st["above_since"] = None
    elif st.get("above_since") is None:
        st["above_since"] = float(now)
    out: Dict[str, Any] = {}
    last = st.get("last_event") or {}
    if last.get("kind"):
        out.update(last_event=last["kind"], last_event_min=int(round((float(now) - float(last["at"])) / 60.0)))
    if st.get("above_since") is not None:
        out["above_min"] = int(round((float(now) - float(st["above_since"])) / 60.0))
    return out


def decide(st: Dict[str, Any], now: float, *, on: bool, sending: bool, demand_kw: float,
           temp: Optional[float], dhw_on: bool, f_low: Optional[float],
           prof: Optional[Dict[str, Any]] = None, evap: Optional[float] = None,
           window: Optional[Callable[[], Dict[str, Any]]] = None) -> Dict[str, Any]:
    """The cap to publish and the mode for the drive.

    ``on``: option and switch; ``sending``: FloorTwin really sends (active, no legacy lock) – else
    the cap is only shown as ``would_hz``.  Returns ``hz`` (published), ``mode`` (cap / smallest /
    None = drive as without the limit) and the reason.  ``evap``: evaporator temperature while the
    compressor runs (0.46.0) – with more ice than on average the cap rises to keep the heat (the
    icing part at most ``ICE_STEP_HZ`` per cycle), with a clean evaporator it is lower.

    ``window`` (0.115.0, :func:`floortwin.heatwindow.plan`, called only when a cap is decided): the mean heat of
    the heating window replaces the wanted heat, the trim, the icing and the hold – the cap stays while the
    window's account fits."""
    out: Dict[str, Any] = {"enabled": bool(on), "hz": max_hz(), "mode": None}
    if not on:
        st["held"] = None
        out["status"] = "switched_off"
        return out
    if dhw_on:
        reason = "dhw"
    elif demand_kw <= 0.0:
        reason = "no_demand"
    elif temp is None:
        reason = "no_temperature"
    else:
        reason = None
    if reason:
        st["held"] = None
        st["last_mode"] = None
        st["ice_extra"] = 0
        st["trim_kw"] = 0.0
        out.update(status="released", reason=reason)
        return out
    prof = prof if prof is not None else hpprofile.load()
    zone = low_zone(st, float(temp), prof)
    line = line_hz(float(temp), prof)
    fl = floor_hz(float(temp), st, low=zone, prof=prof)
    gap = float(temp) - float(evap) if evap is not None else None
    fac = ice_factor(st, float(temp), gap)
    win = window() if window is not None else None
    if win:
        demand_kw, fac = float(win["profile_kw"]), 1.0
        st["trim_kw"] = 0.0
    q_floor_mean = heat_at(fl, float(temp), st, prof)
    q_floor = None if q_floor_mean is None else q_floor_mean * fac
    trim = float(st.get("trim_kw") or 0.0)           # 0.47.0: from the minute loop (freqctl)
    r = hz_for_heat(demand_kw + trim, float(temp), st, prof)
    if r is None or q_floor is None:
        st["held"] = None
        out.update(status="released", reason="no_profile")
        return out
    q_cap_low = None
    if zone:                                          # 0.48.0: 20–25 Hz – the NIBE sets the frequency
        q_min = heat_at(float(min_hz()), float(temp), st, prof)
        q_cap_low = None if q_min is None else max(q_min * fac, q_floor)
        blocked = now < float(st.get("low_block_until") or 0.0)
        limit = (q_cap_low or 0.0) - (0.0 if st.get("last_mode") == "low" else LOW_HYST_KW)
        mode = "low" if q_cap_low is not None and not blocked and demand_kw + trim <= limit + 1e-9 else "cap"
        if mode == "cap" and q_cap_low is None and demand_kw <= q_floor + 1e-9:
            mode = "smallest"
    else:
        mode = "smallest" if demand_kw <= q_floor + 1e-9 else "cap"
    st["last_mode"] = mode
    if mode == "low":
        trim = 0.0
        st["trim_kw"] = 0.0
        r = hz_for_heat(demand_kw, float(temp), st, prof) or r
    extra = full = 0
    if mode == "cap" and abs(fac - 1.0) > 1e-6:
        r_ice = hz_for_heat((demand_kw + trim) / fac, float(temp), st, prof)
        full = int(r_ice["hz"]) - int(r["hz"]) if r_ice else 0
        extra = min(full, int(st.get("ice_extra") or 0) + ICE_STEP_HZ)
    st["ice_extra"] = extra
    want = min_hz() if mode in ("smallest", "low") else int(np.clip(int(r["hz"]) + extra, min_hz(), max_hz()))
    held = st.get("held") or {}
    hz = want
    kept = False
    if win:
        if win["hold"] and held.get("hz") is not None and st.get("held_mode") == mode:
            hz = int(held["hz"])
            kept = hz != want
        elif held.get("hz") != hz:
            st["held"] = {"hz": hz, "since": float(now)}
        st["held_mode"] = mode
    elif held.get("hz") is not None and abs(want - int(held["hz"])) < HOLD_HZ \
            and 0.0 <= now - float(held.get("since") or now) < HOLD_MIN * 60.0:
        hz = int(held["hz"])
        kept = hz != want
    else:
        st["held"] = {"hz": hz, "since": float(now)}
    out.update(mode=mode, wanted_kw=round(float(demand_kw), 3), would_hz=hz, source=r["source"],
               predicted_kw=round(q_floor if mode in ("smallest", "low") else (heat_at(hz, float(temp), st, prof) or 0.0) * fac, 3),
               floor_hz=int(round(fl)), floor_kw=round(q_floor, 3), offset_kw=round(offset_kw(st, float(temp), fl if mode in ("smallest", "low") else hz, prof), 3),
               floor_learned=line is not None or (not zone and floor_learned(st, float(temp)) is not None and fl > float(min_hz())),
               low_zone=bool(zone), low_min_hz=low_min_hz() if zone else None,
               low_cap_kw=None if q_cap_low is None else round(q_cap_low, 3),
               ice_factor=round(fac, 3), ice_extra_hz=extra, trim_kw=round(trim, 3),
               base_hz=int(r["hz"]), base_kw=r.get("predicted_kw"), ice_full_hz=full, want_hz=int(want), kept=kept,   # 0.73.0: the chain
               gap_k=None if gap is None else round(gap, 1),
               gap_ref_k=None if gap_ref(st, float(temp)) is None else round(gap_ref(st, float(temp)), 1))
    if win:
        out.update(wanted_kw=win["kw"], window={k: v for k, v in win.items() if k != "profile_kw"},
                   predicted_kw=round(float(out["predicted_kw"]) * float(win["factor"]), 3))
    if not sending:
        out.update(hz=max_hz(), mode=None, status="shadow")
        return out
    out.update(hz=hz, status="limiting")
    return out
