"""Correction of the compressor profile per frequency (``hp_freq_limit_correction_by_hz``, under trial).

The usual correction (:func:`floortwin.freqlimit.offset_kw`) is one value per 2 K of outdoor temperature.  It
cannot fit a heat pump that gives less than the profile at 20 Hz and more at 60 Hz, so it wanders with the
frequency; and it belongs to the profile it was learned with, so it is wrong after the profile was relearned.

Here every comparison goes to a cell of 2 K × 5 Hz that keeps the **measured** (ice-free) heat, not the
deviation:

* the correction at a frequency and temperature is the weighted mean deviation of the cells around it, pulled
  to 0 where nothing was learned (:func:`at`);
* when the profile changes, the deviations are computed again from the measured heat (:func:`ensure`).

The cells learn while the option is off, too.  :func:`note_error` keeps the error that is left after the
correction, for both ways: judged before the comparison is learned.

Pure functions on ``state["freqlimit"]``; ``profile(freq, temp)`` is the profile's heat without a correction.
"""

from __future__ import annotations

import math
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

import numpy as np

from . import config

Profile = Callable[[float, float], Optional[float]]

TEMP_CELL_K, HZ_CELL = 2.0, 5.0
NEAR_K, NEAR_HZ = 1.0, 3.0  # distance at which a cell counts 1/e
PRIOR = 1.0                 # weight of "no correction", in comparisons
MEMORY = 10                 # comparisons a cell remembers, and its highest weight
MAX_KW = 1.5
ERROR_MEMORY = 30           # comparisons the remaining error is averaged over
OK_KW = 0.15                # the profile fits within this (one 0.1-K step of the sensors is about 0.09 kW)
LOW_HZ = 30.0               # the dashboard shows the correction below and from here


def enabled() -> bool:
    return bool(config.HP_FREQ_LIMIT_CORRECTION_BY_HZ)


def stamp(prof: Dict[str, Any]) -> str:
    """Tells two states of the compressor profile apart."""
    return f"{prof.get('updated_at')}|{float(prof.get('minutes') or 0.0):.0f}|{len(prof.get('bins') or {})}"


def cells(st: Optional[Dict[str, Any]]) -> List[Dict[str, float]]:
    return list(((st or {}).get("by_hz") or {}).get("cells", {}).values())


def _add(store: Dict[str, Any], freq: float, temp: float, heat: float, dev: float) -> None:
    key = f"{math.floor(temp / TEMP_CELL_K) * TEMP_CELL_K:g}|{math.floor(freq / HZ_CELL) * HZ_CELL:g}"
    c = store["cells"].setdefault(key, {"n": 0, "f": freq, "t": temp, "q": heat, "d": dev})
    c["n"] = min(int(c["n"]) + 1, MEMORY)
    for name, v in (("f", freq), ("t", temp), ("q", heat), ("d", dev)):
        c[name] = round(float(c[name]) + (v - float(c[name])) / c["n"], 4)


def ensure(st: Dict[str, Any], prof: Dict[str, Any], profile: Profile) -> Dict[str, Any]:
    """The store, fitting the present profile.  The first time it learns from the kept comparisons; after a
    change of the profile every deviation is computed again from the measured heat."""
    now = stamp(prof)
    store = st.get("by_hz")
    if store is None:
        store = st["by_hz"] = {"stamp": now, "cells": {}}
        for e in st.get("log") or []:
            try:
                if e.get("kind") != "heat":
                    continue
                f, t = float(e["freq_hz"]), float(e["temp_c"])
                heat = float(e["measured_kw"]) / float(e.get("ice_factor") or 1.0)
                base = profile(f, t)
                if base is None:
                    continue
                err = float(e["error_kw"])
            except (AttributeError, KeyError, TypeError, ValueError, ZeroDivisionError):
                continue
            note_error(st, f, t, {"bin": err, "hz": heat - base - at(st, f, t)})
            _add(store, f, t, heat, heat - base)
    elif store.get("stamp") != now:
        for c in store["cells"].values():
            base = profile(float(c["f"]), float(c["t"]))
            if base is not None:
                c["d"] = round(float(c["q"]) - base, 4)
        store["stamp"] = now
    return store


def learn(st: Dict[str, Any], prof: Dict[str, Any], profile: Profile, freq: float, temp: float, heat: float) -> None:
    """One comparison: ``heat`` = measured heat without the ice [kW]."""
    store = ensure(st, prof, profile)
    base = profile(float(freq), float(temp))
    if base is not None:
        _add(store, float(freq), float(temp), float(heat), float(heat) - base)


def at(st: Optional[Dict[str, Any]], freq: float, temp: float) -> float:
    """Correction [kW] at one frequency."""
    return float(over(st, [freq], temp)[0])


def over(st: Optional[Dict[str, Any]], freqs: Sequence[float], temp: float) -> np.ndarray:
    """Correction [kW] at each of ``freqs``."""
    f = np.asarray(freqs, dtype=float)
    cs = cells(st)
    if not cs:
        return np.zeros(len(f))
    cf, ct, n, d = (np.array([float(c[k]) for c in cs]) for k in ("f", "t", "n", "d"))
    w = n * np.exp(-np.abs(ct - float(temp)) / NEAR_K - np.abs(f[:, None] - cf) / NEAR_HZ)
    return np.clip((w * d).sum(axis=1) / (w.sum(axis=1) + PRIOR), -MAX_KW, MAX_KW)


# ---------------------------------------------------------------------------
# The error left after the correction
# ---------------------------------------------------------------------------
def _hz_range(freq: float) -> str:
    return "low" if freq < 25.0 else "mid" if freq < 45.0 else "high"


def note_error(st: Dict[str, Any], freq: float, temp: float, errors: Dict[str, float]) -> None:
    """``errors``: measured − expected [kW] with the correction per temperature (``bin``) and per frequency
    (``hz``), before the comparison was learned.  Kept per 2 K and per frequency range."""
    left = st.setdefault("left", {})
    for way, err in errors.items():
        for key in (f"{math.floor(temp / TEMP_CELL_K) * TEMP_CELL_K:g}", _hz_range(freq)):
            r = left.setdefault(way, {}).setdefault(key, {"n": 0, "mean": 0.0, "abs": 0.0})
            r["n"] = int(r["n"]) + 1
            k = 1.0 / min(r["n"], ERROR_MEMORY)
            r["mean"] = round(r["mean"] + k * (float(err) - r["mean"]), 4)
            r["abs"] = round(r["abs"] + k * (abs(float(err)) - r["abs"]), 4)


def left(st: Optional[Dict[str, Any]], way: str, key: str) -> Optional[Dict[str, float]]:
    return (((st or {}).get("left") or {}).get(way) or {}).get(key)


def per_temperature(st: Dict[str, Any]) -> List[Dict[str, Any]]:
    """Rows of the chart: per 2 K the correction in force and the error it leaves."""
    way = "hz" if enabled() else "bin"
    offs = st.get("offset") or {}
    keys = {k for k in (((st.get("left") or {}).get(way)) or {}) if k not in ("low", "mid", "high")}
    keys |= {f"{math.floor(float(c['t']) / TEMP_CELL_K) * TEMP_CELL_K:g}" for c in cells(st)} if way == "hz" else set(offs)

    def mean(lo: float, slow: bool) -> Optional[float]:
        cs = [c for c in cells(st) if lo <= float(c["t"]) < lo + TEMP_CELL_K and (float(c["f"]) < LOW_HZ) == slow]
        n = sum(c["n"] for c in cs)
        return round(sum(at(st, c["f"], c["t"]) * c["n"] for c in cs) / n, 3) if n else None

    out = []
    for k in sorted(keys, key=float):
        r = left(st, way, k) or {}
        lo = float(k)
        out.append({"from_c": lo, "to_c": lo + TEMP_CELL_K, "left": r.get("mean"), "left_abs": r.get("abs"), "n": r.get("n", 0),
                    "kw": offs.get(k) if way == "bin" else None,
                    "low_kw": mean(lo, True) if way == "hz" else None, "high_kw": mean(lo, False) if way == "hz" else None})
    return out


def ranges() -> List[Tuple[str, str]]:
    """Frequency ranges of the comparison on the page *Entwicklung*."""
    return [("low", "20–24 Hz"), ("mid", "25–44 Hz"), ("high", "≥ 45 Hz")]
