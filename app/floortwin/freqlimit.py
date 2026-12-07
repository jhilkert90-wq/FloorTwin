"""Compressor frequency limit (0.44.0): the max. frequency that gives the wanted heat.

The owner's NIBE accepts a max. compressor frequency in 1-Hz steps (lowest 25 Hz).  Instead of
reaching a power stage only through the degree minutes (about an hour from stage 1 to the top
stage, export 2026-12-06), FloorTwin publishes the cap for the wanted heat and steers the degree
minutes so that the heat pump *wants* a high stage – the cap then sets the power:

* **cap mode** – the wanted gross heat is above what the smallest stage gives: cap = the
  frequency that gives that heat (learned compressor profile, inverted), GM steered to
  ``hp_freq_limit_gm_target``;
* **smallest-stage mode** – the smallest stage is enough (owner: on mild days usually; the
  NIBE's own lowest steady frequency is 20 Hz from about +1 °C up): cap = the lowest settable
  cap and the GM kept shallow just past ``gm_start``, so the heat pump stays in its first stage.

Heat per frequency comes from the steady bin means of :mod:`floortwin.hpprofile` near the source
temperature (shifted to it with the fit's temperature slope, made monotone), the linear fit as
fallback, plus a learned offset per 2-K temperature bin.  The offset learns only from settled
operation: frequency within ``STEADY_HZ`` for ``SETTLE_MIN`` minutes, then the heat averaged over
``AVERAGE_MIN`` minutes (one 0.1-K step of the flow/return sensors is ~0.09 kW at 12.7 l/min),
a deadband of ``DEADBAND_KW``, not after a start, a defrost or during hot water.
"""

from __future__ import annotations

import math
from typing import Any, Dict, List, Optional, Tuple

import numpy as np

from . import config
from . import hpprofile

STEADY_HZ = 1.0             # learning: frequency within this of the reference ...
START_MIN = 20.0            # not within this many minutes of a compressor start (NIBE start programme)
SETTLE_MIN = 15.0           # ... for this long before the heat counts (return ΔT lags the frequency)
AVERAGE_MIN = 30.0          # heat averaged over this much settled time (0.1-K sensor steps)
DEADBAND_KW = 0.15          # smaller deviations do not change the offset
LEARN_WEIGHT = 0.2          # EMA weight of one averaged block
MAX_OFFSET_KW = 1.5
NEAR_BIN_K = 3.0            # bin means within this of the temperature are used
HOLD_HZ = 2                 # publish a new cap only when it differs this much ...
HOLD_MIN = 30.0             # ... or the held one is this old
SHALLOW_GM_BELOW_START = 20.0   # smallest stage: GM just past gm_start
AUX_MARGIN_GM = 20.0        # GM target at least this far above the aux start (gm_start − difference)
TEMP_BIN_K = 2.0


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


def heat_at(freq: float, temp: float, st: Optional[Dict[str, Any]] = None,
            prof: Optional[Dict[str, Any]] = None) -> Optional[float]:
    """Heat [kW, gross] at ``freq`` and ``temp``, with the learned offset.  Beyond the bins the fit's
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
    return max(0.0, base + offset_kw(st or {}, temp))


def hz_for_heat(q_kw: float, temp: float, st: Optional[Dict[str, Any]] = None,
                prof: Optional[Dict[str, Any]] = None) -> Optional[Dict[str, Any]]:
    """Whole-Hz cap for ``q_kw`` (gross) at ``temp``, clamped to [min, max]; None without a profile."""
    prof = prof if prof is not None else hpprofile.load()
    f, q, src = curve(temp, prof)
    if not f:
        return None
    lo, hi = float(min_hz()), float(max_hz())
    grid = np.arange(lo, hi + 0.5, 1.0)
    heat = np.array([heat_at(v, temp, st, prof) or 0.0 for v in grid])
    heat = np.maximum.accumulate(heat)
    idx = int(np.searchsorted(heat, float(q_kw) - 1e-9))
    hz = int(grid[min(idx, len(grid) - 1)])
    return {"hz": hz, "source": src, "predicted_kw": round(float(heat[min(idx, len(grid) - 1)]), 3),
            "top_hz": round(float(f[-1]), 1)}


def floor_hz(f_low: Optional[float]) -> float:
    """The lowest reachable frequency: the NIBE's own smallest stage when it is lower than the lowest
    settable cap (it goes there by itself, a cap does not stop it), else the cap."""
    m = float(min_hz())
    return m if f_low is None else min(float(f_low), m)


def adjust_limits(lim: Optional[Dict[str, Any]], temps: List[float], st: Optional[Dict[str, Any]] = None,
                  prof: Optional[Dict[str, Any]] = None) -> Optional[Dict[str, Any]]:
    """Plan limits while the limit is on: the smallest continuous heat is the heat at
    :func:`floor_hz` (20 Hz on mild days, the 25-Hz cap in frost)."""
    if not lim or not lim.get("min_kw"):
        return lim
    prof = prof if prof is not None else hpprofile.load()
    out = dict(lim)
    lo, flo = [], []
    for i, t in enumerate(temps):
        f_low = (lim.get("f_min_hz") or [None] * len(temps))[i]
        fl = floor_hz(f_low)
        q = heat_at(fl, float(t), st, prof)
        q = lim["min_kw"][i] if q is None else min(float(q), float(lim["min_kw"][i]))
        lo.append(round(q, 3))
        flo.append(round(fl, 1))
    out.update(min_kw=lo, f_min_hz=flo, freqlimit=True)
    return out


# ---------------------------------------------------------------------------
# Learned offset
# ---------------------------------------------------------------------------
def offset_kw(st: Dict[str, Any], temp: float) -> float:
    return float((st.get("offset") or {}).get(_tkey(temp), 0.0))


def learn(st: Dict[str, Any], now: float, freq: Optional[float], delivered_kw: Optional[float],
          temp: Optional[float], blocked: bool, prof: Optional[Dict[str, Any]] = None,
          why: Optional[str] = None) -> Optional[Dict[str, Any]]:
    """One cycle of learning; returns the update when a block was taken over.

    ``blocked``: hot water, defrost (and its recovery), a fresh start – the settling restarts.
    ``why``: the caller's reason for ``blocked`` (``dhw`` / ``defrost``); the reason the learning
    waits is kept in ``st["learn"]["blocked"]`` for the status line (0.45.1)."""
    running = freq is not None and freq > 5.0
    if not running:
        st["run_since"] = None
    elif st.get("run_since") is None:
        st["run_since"] = float(now)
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
    elif delivered_kw is None or temp is None:
        reason = "no_data"
    if reason:
        st["learn"] = {"t": float(now), "blocked": reason}
        return None
    ref = lt.get("ref")
    if ref is None or abs(float(freq) - float(ref)) > STEADY_HZ:
        st["learn"] = {"t": float(now), "ref": float(freq), "since": float(now), "kwh": 0.0, "h": 0.0, "ta": 0.0,
                       "blocked": "freq_change" if ref is not None else None}
        return None
    if now - float(lt.get("since") or now) < SETTLE_MIN * 60.0 or last_t is None:
        return None
    dt_h = min(0.5, max(0.0, (now - float(last_t)) / 3600.0))
    lt["kwh"] = float(lt.get("kwh") or 0.0) + float(delivered_kw) * dt_h
    lt["ta"] = float(lt.get("ta") or 0.0) + float(temp) * dt_h
    lt["h"] = float(lt.get("h") or 0.0) + dt_h
    if lt["h"] * 60.0 < AVERAGE_MIN - 1e-6:
        return None
    mean_kw, ta = lt["kwh"] / lt["h"], lt["ta"] / lt["h"]
    lt.update(kwh=0.0, h=0.0, ta=0.0)
    pred = heat_at(float(ref), ta, st, prof)
    if pred is None:
        return None
    err = mean_kw - pred
    out = {"freq_hz": round(float(ref), 1), "temp_c": round(ta, 1), "measured_kw": round(mean_kw, 3),
           "predicted_kw": round(pred, 3), "error_kw": round(err, 3), "changed": False}
    if abs(err) > DEADBAND_KW:
        offs = st.setdefault("offset", {})
        k = _tkey(ta)
        offs[k] = round(float(np.clip(float(offs.get(k, 0.0)) + LEARN_WEIGHT * err, -MAX_OFFSET_KW, MAX_OFFSET_KW)), 4)
        out.update(changed=True, offset_kw=offs[k])
    st["last_learn"] = dict(out, at=float(now))
    return out


# ---------------------------------------------------------------------------
# Decision per cycle
# ---------------------------------------------------------------------------
def gm_target(est: Optional[Dict[str, Any]], mode: str) -> Optional[float]:
    """GM the drive steers to: deep in cap mode, just past gm_start in smallest-stage mode – never
    closer than ``AUX_MARGIN_GM`` to the aux start (gm_start − ``hp_gm_aux_start_difference``)."""
    if not est or est.get("gm_start") is None:
        return None
    start = float(est["gm_start"])
    aux = start - float(config.HP_GM_AUX_START_DIFFERENCE)
    want = start - SHALLOW_GM_BELOW_START if mode == "smallest" else float(config.HP_FREQ_LIMIT_GM_TARGET)
    return max(want, aux + AUX_MARGIN_GM)


def learn_status(st: Dict[str, Any], now: float) -> Dict[str, Any]:
    """Where the learning stands (0.45.1): for the status line, read-only."""
    lt = st.get("learn") or {}
    out: Dict[str, Any] = {"blocked": lt.get("blocked"), "last": st.get("last_learn")}
    if lt.get("blocked") == "start" and st.get("run_since") is not None:
        out["start_left_min"] = round(max(0.0, START_MIN - (now - float(st["run_since"])) / 60.0), 0)
    if lt.get("ref") is not None and lt.get("since") is not None:
        steady = max(0.0, (now - float(lt["since"])) / 60.0)
        avg = float(lt.get("h") or 0.0) * 60.0
        out.update(ref_hz=round(float(lt["ref"]), 1), steady_min=round(steady, 0), avg_min=round(avg, 0),
                   next_in_min=round(max(0.0, SETTLE_MIN - steady) + max(0.0, AVERAGE_MIN - avg), 0))
    return out


def decide(st: Dict[str, Any], now: float, *, on: bool, sending: bool, demand_kw: float,
           temp: Optional[float], dhw_on: bool, f_low: Optional[float],
           prof: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """The cap to publish and the mode for the drive.

    ``on``: option and switch; ``sending``: FloorTwin really sends (active, no legacy lock) – else
    the cap is only shown as ``would_hz``.  Returns ``hz`` (published), ``mode`` (cap / smallest /
    None = drive as without the limit) and the reason."""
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
        out.update(status="released", reason=reason)
        return out
    prof = prof if prof is not None else hpprofile.load()
    fl = floor_hz(f_low)
    q_floor = heat_at(fl, float(temp), st, prof)
    r = hz_for_heat(demand_kw, float(temp), st, prof)
    if r is None or q_floor is None:
        st["held"] = None
        out.update(status="released", reason="no_profile")
        return out
    mode = "smallest" if demand_kw <= q_floor + 1e-9 else "cap"
    want = min_hz() if mode == "smallest" else int(r["hz"])
    held = st.get("held") or {}
    hz = want
    if held.get("hz") is not None and abs(want - int(held["hz"])) < HOLD_HZ \
            and now - float(held.get("since") or now) < HOLD_MIN * 60.0:
        hz = int(held["hz"])
    else:
        st["held"] = {"hz": hz, "since": float(now)}
    out.update(mode=mode, wanted_kw=round(float(demand_kw), 3), would_hz=hz, source=r["source"],
               predicted_kw=round(q_floor if mode == "smallest" else (heat_at(hz, float(temp), st, prof) or 0.0), 3),
               floor_hz=round(fl, 1), floor_kw=round(q_floor, 3), offset_kw=round(offset_kw(st, float(temp)), 3))
    if not sending:
        out.update(hz=max_hz(), mode=None, status="shadow")
        return out
    out.update(hz=hz, status="limiting")
    return out
