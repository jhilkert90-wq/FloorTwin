"""Before / after of a valve change, and a test change that can be measured (0.128.0, under trial).

A valve change only shows when its effect on the rooms, *relative to each other*, is larger than the
scatter from night to night.  This module

* notes for every night who heated (storage plan or controller C) and how the return valve stood, read
  from the cycle log (:func:`annotate`) – a changed controller must not pass for an effect of the valves;
* proposes a test change: few valves, each far enough to be measured (:func:`propose`);
* keeps the expectation of the moment the owner enters the new readings (:func:`freeze`);
* compares the nights before and after with it (:func:`compare`).

Method: per room the deviation from the mean of the regulated rooms ``y`` is fitted over both states as
``y = a + b·after + c·(outdoor − mean) [+ d·controller]``; ``b`` is the effect of the valves at equal
weather, with its standard error.  The slope has a weak prior around 0, so a few nights at two different
temperatures cannot trade the effect for the weather.  Targets cancel out, because only the change counts.

Whether a valve really passes more or less water is seen in the *return ratio*
``(return − room) / (supply − room)``: it needs no flow meter and hardly depends on the weather.  The mean change of
the untouched circuits is taken off, since it holds what changed for all of them.
"""

from __future__ import annotations

import json
import logging
import math
import os
from datetime import datetime
from typing import Any, Dict, List, Optional, Tuple

import numpy as np
import pandas as pd

from . import balance, config, location

LOGGER = logging.getLogger(__name__)

LOG_FILE = "floortwin_log.jsonl"
MIN_NIGHTS = 5                 # valid nights needed on each side
MAX_NIGHTS = 28                # nights before the change: only the last ones (the season)
MODE_SHARE = 0.8               # a night belongs to a controller when it heated this share of the cycles
MIN_CYCLES = 12                # cycles of the night needed in the log to say anything (2 h)
SLOPE_PRIOR = 0.02             # K per K outdoor: how much a room's deviation may follow the weather
SD_FLOOR_K = 0.04              # scatter of a room is never taken smaller (few nights look too good)
PHI_SD_FLOOR = 0.015
Z = 2.0                        # two standard errors
G_RANGE = (1.5, 8.0)           # plausible coupling of the rooms [W/m²K]; 3 is the assumption
SMALL_K = 0.05                 # an expected change below this counts as "not touched"
MIN_HEAT_W = 1000.0            # nights with less heat (mostly a pause) say nothing about the circuits
# test change
TEST_ROOMS = 4                 # at most this many rooms
TEST_MIN_K, TEST_MAX_K = 0.15, 0.30       # size of the expected change per room
TEST_OVERSHOOT = 1.8           # × today's deviation: a little past the mean, so that it can be measured
TEST_NIGHTS = 7                # nights after a test change, at least
TEST_FROM_K = 0.05             # rooms closer to the mean are left alone
VALVE_DIFF = 0.3               # share of the night the return valve was open: a larger difference is named


# ---------------------------------------------------------------------------
# Who heated: from the cycle log into the night records
# ---------------------------------------------------------------------------
def _log_rows(paths: List[str], hours: set) -> List[Dict[str, Any]]:
    """The cycles of the wanted UTC hours ("YYYY-MM-DDTHH"); the other lines are not parsed."""
    out = []
    for path in paths:
        try:
            fh = open(path, encoding="utf-8")
        except OSError:
            continue
        with fh:
            for line in fh:
                i = line.find('"ts": "')
                if i < 0 or line[i + 7:i + 20] not in hours:
                    continue
                try:
                    row = json.loads(line)
                    row["_t"] = pd.Timestamp(row["ts"])
                except (ValueError, KeyError, TypeError):
                    continue
                if row.get("type", "cycle") == "cycle":
                    out.append(row)
    return out


def _window(setup: balance.Setup, day: str, tz: Optional[str]) -> Tuple[pd.Timestamp, pd.Timestamp]:
    d = pd.Timestamp(day).tz_localize(tz or location.time_zone())
    h0, m0 = (int(x) for x in setup.night_start.split(":"))
    h1, m1 = (int(x) for x in setup.night_end.split(":"))
    return (d + pd.Timedelta(hours=h0, minutes=m0)).tz_convert("UTC"), (d + pd.Timedelta(hours=h1, minutes=m1)).tz_convert("UTC")


def night_run(rows: List[Dict[str, Any]]) -> Dict[str, Any]:
    """One night's cycles in short: who heated, share of heating cycles, return valve."""
    src = [str((r.get("C") or {}).get("source") or "") for r in rows]
    src = ["storage" if s == "storage" else "C" for s in src if s]
    out: Dict[str, Any] = {"cycles": len(rows), "mode": None}
    if src:
        plan = src.count("storage") / len(src)
        out["mode"] = "storage" if plan >= MODE_SHARE else ("C" if plan <= 1.0 - MODE_SHARE else "mixed")
    for key, field, fn in (("heating", "power_kw", lambda v: float(v) > 0.2), ("valve", "valve", float)):
        vals = [fn((r.get("meas") or {}).get(field)) for r in rows if (r.get("meas") or {}).get(field) is not None]
        if vals:
            out[key] = round(float(np.mean(vals)), 2)
    return out


def annotate(data: Dict[str, Any], tz: Optional[str] = None) -> int:
    """Add ``run`` to every night the cycle log still covers (it reaches back about 14 days)."""
    if not data.get("setup"):
        return 0
    setup = balance.Setup.from_dict(data["setup"])
    todo = [k for k, n in (data.get("nights") or {}).items() if n.get("valid") and "run" not in n]
    if not todo:
        return 0
    newest = max(pd.Timestamp(k) for k in todo)
    todo = [k for k in todo if newest - pd.Timestamp(k) <= pd.Timedelta(days=40)]
    windows = {k: _window(setup, k, tz) for k in todo}
    hours = {(a + pd.Timedelta(hours=i)).strftime("%Y-%m-%dT%H") for a, b in windows.values()
             for i in range(int((b - a).total_seconds() // 3600) + 1)}
    base = os.path.join(str(config.DATA_DIR), LOG_FILE)
    rows = _log_rows([base + ".1", base], hours)
    done = 0
    for key, (a, b) in windows.items():
        mine = [r for r in rows if a <= r["_t"] < b]
        if len(mine) >= MIN_CYCLES:
            data["nights"][key]["run"] = night_run(mine)
            done += 1
    return done


def mode_now() -> str:
    return "storage" if str(config.STORAGE_MODE) == "active" else "C"


def mode_of(night: Dict[str, Any]) -> Optional[str]:
    return (night.get("run") or {}).get("mode")


# ---------------------------------------------------------------------------
# Expectation
# ---------------------------------------------------------------------------
def regulated(setup: balance.Setup) -> List[str]:
    return [r.name for r in setup.rooms if r.role == "regulate"]


def _solve(m: balance.RoomModel, flows: Dict[str, float], reg: List[str]) -> Tuple[Dict[str, float], float]:
    """Room temperatures and supply with the mean of ``reg`` held.  The model is linear, so this is one
    system of equations (the same result as ``solve_supply`` and ``temps``, much faster)."""
    n = len(m.rooms)
    mat, rhs = np.zeros((n + 1, n + 1)), np.zeros(n + 1)
    tm0 = float(np.mean(list(m.t0.values())))
    for i, r in enumerate(m.rooms):
        gt, gc = m._gt(r, flows), m.g * m.area[r]
        mat[i, :n] = -gc / n
        mat[i, i] += gt + m.h[r] + gc
        mat[i, n] = -gt
        rhs[i] = m.res[r] - m.q0[r] + (m.h[r] + gc) * m.t0[r] - gc * tm0
    for r in reg:
        mat[n, m.rooms.index(r)] = 1.0 / len(reg)
    rhs[n] = float(np.mean([m.t0[r] for r in reg]))
    x = np.linalg.solve(mat, rhs)
    return dict(zip(m.rooms, (float(v) for v in x[:n]))), float(x[n])


def expectation(setup: balance.Setup, summary: Dict[str, Any], flows: Dict[str, float],
                coupling: float = 3.0) -> Dict[str, Any]:
    """Expected change per room against the mean of the regulated rooms for ``flows`` (the summary belongs to
    the flows in ``setup``), with the range the unknown coupling of the rooms leaves open."""
    out: Dict[str, Any] = {"coupling": coupling, "rooms": {}}
    parts = {}
    for g in {G_RANGE[0], coupling, G_RANGE[1]}:
        m = balance.RoomModel(setup, summary, g)
        reg = [r for r in regulated(setup) if r in m.rooms]
        if len(reg) < 2:
            return out
        q = {c.name: float(flows.get(c.name, c.flow_lpm)) for c in setup.circuits}
        temps, supply = _solve(m, q, reg)
        parts[g] = ({r: temps[r] - m.t0[r] for r in reg}, supply - m.vl0)
    for r in parts[coupling][0]:
        vals = [parts[g][0][r] for g in parts]
        out["rooms"][r] = {"k": round(parts[coupling][0][r], 4), "lo": round(min(vals), 4), "hi": round(max(vals), 4)}
    out["supply"] = round(parts[coupling][1], 3)
    return out


# ---------------------------------------------------------------------------
# Statistics
# ---------------------------------------------------------------------------
def _fit(y: np.ndarray, cols: List[np.ndarray], w: np.ndarray, groups: np.ndarray, prior: Dict[int, float],
         floor: float) -> Tuple[np.ndarray, np.ndarray, float]:
    """Weighted least squares with a prior (standard deviation around 0) on some columns.

    Returns (coefficients, standard errors, scatter of one night)."""
    x = np.column_stack(cols).astype(float)
    start = np.concatenate([y[groups == g] - np.average(y[groups == g], weights=w[groups == g]) for g in np.unique(groups)])
    sd = max(floor, float(np.sqrt(np.sum(start ** 2) / max(1, len(y) - len(np.unique(groups))))))
    coef = cov = None
    for _ in range(3):
        a = (x * w[:, None]).T @ x
        for j, s in prior.items():
            a[j, j] += (sd / s) ** 2
        cov = np.linalg.pinv(a)
        coef = cov @ ((x * w[:, None]).T @ y)
        res = y - x @ coef
        sd = max(floor, float(np.sqrt(np.sum(w * res ** 2) / np.sum(w) * len(y) / max(1, len(y) - x.shape[1]))))
    return coef, np.sqrt(np.clip(np.diag(cov), 0.0, None)) * sd, sd


def relative(night: Dict[str, Any], reg: List[str]) -> Optional[Dict[str, float]]:
    """Every regulated room against their mean; None when one is missing (the mean would shift)."""
    rooms = night.get("rooms") or {}
    if any(r not in rooms for r in reg):
        return None
    mean = float(np.mean([rooms[r]["temp"] for r in reg]))
    return {r: rooms[r]["temp"] - mean for r in reg}


def _outdoor(nights: List[Dict[str, Any]]) -> np.ndarray:
    v = np.array([float(n["outdoor"]) if n.get("outdoor") is not None else np.nan for n in nights])
    m = np.nanmean(v) if np.isfinite(v).any() else 0.0
    return np.where(np.isfinite(v), v, m) - m


def _base(before: List[Dict[str, Any]], after: List[Dict[str, Any]]) -> Tuple[List[np.ndarray], np.ndarray, Dict[int, float]]:
    """Columns intercept, after, outdoor and, when both controllers heated, the controller."""
    nights = before + after
    flag = np.array([0.0] * len(before) + [1.0] * len(after))
    cols, prior = [np.ones(len(nights)), flag, _outdoor(nights)], {2: SLOPE_PRIOR}
    c = np.array([1.0 if mode_of(n) == "C" else 0.0 for n in nights])
    if 0.0 < c.mean() < 1.0:
        prior[len(cols)] = 0.1
        cols.append(c - c.mean())
    return cols, flag, prior


def pick(before: List[Dict[str, Any]], after: List[Dict[str, Any]]) -> Dict[str, Any]:
    """Which nights to compare: the controllers that heated enough nights on both sides.  Without one, all
    nights are taken and ``same_mode`` is False: the change of the controller cannot be told from the valves."""
    def count(ns):
        out: Dict[str, int] = {}
        for n in ns:
            key = mode_of(n) or "unknown"
            out[key] = out.get(key, 0) + 1
        return out

    cb, ca = count(before), count(after)
    both = [m for m in ("storage", "C") if cb.get(m, 0) >= MIN_NIGHTS and ca.get(m, 0) >= MIN_NIGHTS]
    if both:
        keep = lambda n: mode_of(n) in both                                            # noqa: E731
        return {"before": [n for n in before if keep(n)], "after": [n for n in after if keep(n)],
                "same_mode": True, "modes": both, "count_before": cb, "count_after": ca}
    same = set(cb) == set(ca) and len(cb) == 1               # one controller, or both unknown (older nights)
    return {"before": before, "after": after, "same_mode": same or not after, "modes": sorted(set(cb) | set(ca)),
            "count_before": cb, "count_after": ca}


def phi(night: Dict[str, Any], c: balance.Circuit) -> Optional[float]:
    """Return ratio (return − room)/(supply − room) of a circuit in one night."""
    info, room = (night.get("circuits") or {}).get(c.name), (night.get("rooms") or {}).get(c.room)
    if not info or not room or c.flow_lpm <= 0 or float(night.get("heat_sum_w") or 0.0) < MIN_HEAT_W:
        return None
    drop = info["heat_w"] / (balance.cp_w() * c.flow_lpm)           # supply − return as the night saw it
    span = info["return"] + drop - room["temp_mean"]
    return float((info["return"] - room["temp_mean"]) / span) if span > 1.0 else None


# ---------------------------------------------------------------------------
# Comparison
# ---------------------------------------------------------------------------
def _room_verdict(exp: Dict[str, float], k: float, se: float, enough: bool) -> str:
    e = exp["k"]
    if not enough:
        return "collecting"
    if abs(e) < SMALL_K:
        return "still" if abs(k - e) <= max(SMALL_K, Z * se) else "moved"
    if abs(e) < Z * se:
        return "too_small" if abs(k - e) <= max(SMALL_K, Z * se) else "moved"
    band = Z * se
    if exp["lo"] - band <= k <= exp["hi"] + band and k * e > 0 and abs(k) > Z * se:
        return "as_expected"
    if abs(k) <= Z * se:
        return "no_effect"
    if k * e < 0:
        return "opposite"
    return "stronger" if abs(k) > abs(e) else "weaker"


def _circuits(before, after, sb: balance.Setup, sa: balance.Setup, enough: bool) -> List[Dict[str, Any]]:
    """Did the valves pass what was read?  Change of the return ratio against the untouched circuits."""
    now = {c.name: c for c in sa.circuits}
    rows = []
    for c in sb.circuits:
        n = now.get(c.name)
        if n is None:
            continue
        b = [(x, phi(x, c)) for x in before]
        a = [(x, phi(x, n)) for x in after]
        b, a = [x for x in b if x[1] is not None], [x for x in a if x[1] is not None]
        row = {"circuit": c.name, "room": c.room, "before": c.flow_lpm, "after": n.flow_lpm,
               "turned": abs(n.flow_lpm - c.flow_lpm) >= balance.FLOW_STEP - 1e-9}
        if len(b) >= 2 and len(a) >= 2:
            cols, flag, prior = _base([x[0] for x in b], [x[0] for x in a])
            y = np.array([x[1] for x in b + a])
            coef, se, _sd = _fit(y, cols, np.ones(len(y)), flag, prior, PHI_SD_FLOOR)
            row.update(phi=float(np.mean([x[1] for x in b])), d=float(coef[1]), se=float(se[1]))
        rows.append(row)
    known = [r for r in rows if "d" in r and 0.02 < r["phi"] < 0.98]
    still = [r for r in known if not r["turned"]]
    common = float(np.median([r["d"] for r in still])) if len(still) >= 3 else 0.0
    for r in known:
        k = r["before"] * (1.0 / r["phi"] - 1.0)                     # floor side in l/min, from the state before
        r["exp"] = 1.0 / (1.0 + k / r["after"]) - r["phi"]
        r["d"] -= common
        p = min(0.98, max(0.02, r["phi"] + r["d"]))
        r["implied"] = round(k / (1.0 / p - 1.0), 2)
        if not enough:
            r["verdict"] = "collecting"
        elif not r["turned"]:
            r["verdict"] = ""
        elif abs(r["exp"]) < Z * r["se"]:
            r["verdict"] = "too_small"
        elif len(still) < 3:
            r["verdict"] = "no_reference"
        else:
            r["verdict"] = "as_read" if abs(r["d"] - r["exp"]) <= max(Z * r["se"], 0.5 * abs(r["exp"])) else "not_as_read"
    return rows


def _supply(before, after) -> Optional[Dict[str, float]]:
    """Change of the supply needed for the same heat [K], from supply − room mean against the heat pump's heat."""
    def rows(ns):
        out = []
        for n in ns:
            heat = float(n.get("heat_sum_w") or 0.0) / float(n.get("energy_ratio") or 1.0)      # = heat pump, when measured
            temps = [r["temp_mean"] for r in (n.get("rooms") or {}).values()]
            if heat >= MIN_HEAT_W and temps and 0.7 <= float(n.get("energy_ratio") or 1.0) <= 1.4:
                out.append((float(n["supply"]) - float(np.median(temps)), heat / 1000.0))
        return out

    b, a = rows(before), rows(after)
    if len(b) < 3 or len(a) < 3:
        return None
    y, q = (np.array([r[i] for r in b + a]) for i in (0, 1))
    flag = np.array([0.0] * len(b) + [1.0] * len(a))
    coef, se, _sd = _fit(y, [np.ones(len(y)), flag, q - q.mean()], np.ones(len(y)), flag, {}, 0.1)
    return {"k": round(float(coef[1]), 2), "se": round(float(se[1]), 2)}


def _learn(setup: balance.Setup, summary: Dict[str, Any], flows: Dict[str, float],
           rooms: List[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    """Share of the expected change that came (1 = as expected) and the coupling of the rooms that fits best."""
    use = [r for r in rooms if r.get("se")]
    num = sum(r["k"] * r["exp"] / r["se"] ** 2 for r in use)
    den = sum(r["exp"] ** 2 / r["se"] ** 2 for r in use)
    if den <= 0:
        return None
    # rooms that miss the best line by more than their own error: other things changed too, the error grows
    miss = sum(((r["k"] - num / den * r["exp"]) / r["se"]) ** 2 for r in use) / max(1, len(use) - 1)
    out: Dict[str, Any] = {"share": round(num / den, 2), "se": round(math.sqrt(max(1.0, miss) / den), 2)}
    out["clear"] = out["se"] <= 0.35
    if out["clear"]:
        grid = [0.5 * 1.04 ** i for i in range(115)]                  # 0.5 … 44 W/m²K
        chi = []
        for g in grid:
            m = balance.RoomModel(setup, summary, g)
            reg = [r for r in regulated(setup) if r in m.rooms]
            t, _vl = _solve(m, flows, reg)
            chi.append(sum(((r["k"] - (t[r["room"]] - m.t0[r["room"]])) / r["se"]) ** 2 for r in use))
        best = int(np.argmin(chi))
        ok = [g for g, c in zip(grid, chi) if c <= chi[best] + Z ** 2 * max(1.0, miss)]
        out.update(coupling=round(grid[best], 1), coupling_lo=round(min(ok), 1), coupling_hi=round(max(ok), 1),
                   open_end=best == len(grid) - 1 or ok[-1] == grid[-1])
    return out


def _rms(v: List[float]) -> float:
    return float(np.sqrt(np.mean(np.square(np.array(v) - np.mean(v)))))


def compare(before: List[Dict[str, Any]], after: List[Dict[str, Any]], sb: balance.Setup, sa: balance.Setup, *,
            frozen: Optional[Dict[str, Any]] = None, coupling: float = 3.0) -> Dict[str, Any]:
    """Nights before against nights after a change of the valves (valid, not locked ones, oldest first)."""
    reg = regulated(sb)
    before = [n for n in before if relative(n, reg)][-MAX_NIGHTS:]
    after = [n for n in after if relative(n, reg)]
    sel = pick(before, after)
    before, after = sel["before"], sel["after"]
    out: Dict[str, Any] = {"nights_before": len(before), "nights_after": len(after), "need": MIN_NIGHTS,
                           "same_mode": sel["same_mode"], "modes": sel["modes"], "count_before": sel["count_before"],
                           "count_after": sel["count_after"], "rooms": [], "circuits": [], "learned": None, "supply": None}
    enough = len(before) >= MIN_NIGHTS and len(after) >= MIN_NIGHTS
    out["enough"] = enough
    if len(before) < 2 or len(reg) < 2:
        return out
    target = float(np.median([n.get("target", 22.0) for n in before]))
    summary = balance.summarize(before, sb, target)
    flows = {c.name: c.flow_lpm for c in sa.circuits}
    exp = frozen if (frozen or {}).get("rooms") else expectation(sb, summary, flows, coupling)
    out["frozen"] = exp is frozen
    out["supply_expected"] = exp.get("supply")
    for key, ns in (("before", before), ("after", after)):
        ta = [n["outdoor"] for n in ns if n.get("outdoor") is not None]
        valve = [n["run"]["valve"] for n in ns if (n.get("run") or {}).get("valve") is not None]
        out[f"outdoor_{key}"] = round(float(np.mean(ta)), 1) if ta else None
        out[f"valve_{key}"] = round(float(np.mean(valve)), 2) if valve else None
    if out["valve_before"] is not None and out["valve_after"] is not None:
        out["valve_changed"] = abs(out["valve_before"] - out["valve_after"]) > VALVE_DIFF
    offset = {r.name: r.target_offset_k for r in sa.rooms}
    rel_b, rel_a = [relative(n, reg) for n in before], [relative(n, reg) for n in after]
    if len(after) >= 2:
        cols, flag, prior = _base(before, after)
        for r in reg:
            y = np.array([x[r] for x in rel_b + rel_a])
            w = np.array([float(n["rooms"][r].get("weight") or 0.25) for n in before + after])
            coef, se, sd = _fit(y, cols, w, flag, prior, SD_FLOOR_K)
            e = exp["rooms"].get(r) or {"k": 0.0, "lo": 0.0, "hi": 0.0}
            now = float(np.average(y[:len(before)], weights=w[:len(before)])) - offset.get(r, 0.0)
            out["rooms"].append({"room": r, "before": now, "exp": e["k"], "exp_lo": e["lo"], "exp_hi": e["hi"],
                                 "k": float(coef[1]), "se": float(se[1]), "sd": sd,
                                 "verdict": _room_verdict(e, float(coef[1]), float(se[1]), enough)})
        mean = float(np.mean([x["before"] for x in out["rooms"]]))
        for x in out["rooms"]:
            x["before"] -= mean
        vb, ve, va = ([x["before"] + d(x) for x in out["rooms"]] for d in (lambda x: 0.0, lambda x: x["exp"], lambda x: x["k"]))
        # error of the change of the RMS: its derivative by each room's value × that room's error
        se = math.sqrt(sum((v / (len(va) * max(_rms(va), 0.02)) * x["se"]) ** 2 for v, x in zip(va, out["rooms"])))
        out["spread"] = {"before": round(float(np.ptp(vb)), 3), "expected": round(float(np.ptp(ve)), 3), "after": round(float(np.ptp(va)), 3)}
        out["rms"] = {"before": round(_rms(vb), 3), "expected": round(_rms(ve), 3), "after": round(_rms(va), 3), "se": round(se, 3)}
        gain = _rms(vb) - _rms(va)
        out["verdict"] = "collecting" if not enough else ("better" if gain > Z * se else "worse" if gain < -Z * se else "same")
        if out["verdict"] in ("better", "worse") and not sel["same_mode"]:
            out["verdict"] = "mode_changed"
        if enough and sel["same_mode"]:
            out["learned"] = _learn(sb, summary, {c.name: flows.get(c.name, c.flow_lpm) for c in sb.circuits}, out["rooms"])
        out["measurable"] = any(abs(x["exp"]) >= max(SMALL_K, Z * x["se"]) for x in out["rooms"])
        out["supply"] = _supply(before, after)
        for x in out["rooms"]:
            x.update({k: round(v, 3) for k, v in x.items() if isinstance(v, float)})
    out["circuits"] = [{k: round(v, 3) if isinstance(v, float) else v for k, v in r.items()}
                       for r in _circuits(before, after, sb, sa, enough)]
    return out


# ---------------------------------------------------------------------------
# Proposal of a test change
# ---------------------------------------------------------------------------
def scatter(nights: List[Dict[str, Any]], reg: List[str]) -> Dict[str, float]:
    """Night-to-night scatter of each room's deviation from the mean at equal weather [K]."""
    rel = [(n, relative(n, reg)) for n in nights]
    rel = [x for x in rel if x[1]]
    if len(rel) < 3:
        return {}
    cols = [np.ones(len(rel)), _outdoor([x[0] for x in rel])]
    zero = np.zeros(len(rel))
    return {r: _fit(np.array([x[1][r] for x in rel]), cols, np.ones(len(rel)), zero, {1: SLOPE_PRIOR}, SD_FLOOR_K)[2] for r in reg}


def nights_needed(rooms: List[Dict[str, Any]], before: int) -> int:
    """Nights after the change until every tested room shows: the expected change is three standard errors (seen
    in about five of six cases) and the smallest plausible one still two."""
    for n in range(TEST_NIGHTS, 21):
        se = math.sqrt(1.0 / n + 1.0 / max(before, MIN_NIGHTS))
        if all((Z + 1.0) * r["sd"] * se <= abs(r["exp"]) and Z * r["sd"] * se <= abs(r["exp_small"]) for r in rooms):
            return n
    return 21


def propose(setup: balance.Setup, summary: Dict[str, Any], nights: List[Dict[str, Any]],
            coupling: float = 3.0, mode: Optional[str] = None) -> Optional[Dict[str, Any]]:
    """A test change: few valves, each in the direction that also helps, large enough to be measured.

    Rooms far from the mean come first when their scatter is small and they have few circuits.  Fully open
    circuits are never raised, and at least three circuits stay untouched as the reference."""
    model = balance.RoomModel(setup, summary, coupling)
    reg = [r for r in regulated(setup) if r in model.rooms]
    sd = scatter(nights, regulated(setup))
    if len(reg) < 3 or not sd:
        return None
    flow = {c.name: c.flow_lpm for c in setup.circuits}
    found = []
    for r in reg:
        bias = float(summary["rooms"][r]["bias_rel"])
        cs = setup.circuits_of(r)
        if abs(bias) < TEST_FROM_K or (bias < 0 and any(c.fully_open for c in cs)):
            continue
        want = -math.copysign(min(TEST_MAX_K, max(TEST_MIN_K, TEST_OVERSHOOT * abs(bias))), bias)

        def scaled(f: float, cs=cs) -> Dict[str, float]:
            return {c.name: min(c.max_flow_lpm, max(c.min_flow_lpm, c.flow_lpm * f)) for c in cs}

        def effect(f: float, r=r, scaled=scaled) -> float:
            return _solve(model, dict(flow, **scaled(f)), reg)[0][r] - model.t0[r]

        lo, hi = (1.0, 2.0) if want > 0 else (0.4, 1.0)
        for _ in range(30):
            mid = 0.5 * (lo + hi)
            lo, hi = (mid, hi) if effect(mid) < want else (lo, mid)
        new = {k: balance._round(v) for k, v in scaled(0.5 * (lo + hi)).items()}
        if all(abs(new[c.name] - c.flow_lpm) < balance.FLOW_STEP - 1e-9 for c in cs):
            continue
        found.append({"room": r, "new": new, "score": abs(want) / sd.get(r, 0.1) / math.sqrt(len(cs))})
    chosen, step = [], {}
    for x in sorted(found, key=lambda x: -x["score"])[:TEST_ROOMS]:
        if len(flow) - len(step) - len(x["new"]) >= 3:
            chosen.append(x["room"])
            step.update(x["new"])
    if not chosen:
        return None
    # the meters read in 0.05 l/min and the rooms push each other: step back where a room would move too far
    for _ in range(40):
        flows = dict(flow, **step)
        temps = _solve(model, flows, reg)[0]
        far = [r for r in chosen if abs(temps[r] - model.t0[r]) > TEST_MAX_K
               and any(abs(step[c.name] - c.flow_lpm) > balance.FLOW_STEP * 1.5 for c in setup.circuits_of(r))]
        if not far:
            break
        for c in setup.circuits_of(max(far, key=lambda r: abs(temps[r] - model.t0[r]))):
            if abs(step[c.name] - c.flow_lpm) > balance.FLOW_STEP * 1.5:
                step[c.name] = balance._round(step[c.name] + math.copysign(balance.FLOW_STEP, c.flow_lpm - step[c.name]))
    exp = expectation(setup, summary, flows, coupling)
    bias = {r: float(summary["rooms"][r]["bias_rel"]) for r in reg}
    rooms = [{"room": r, "now": round(bias[r], 3), "exp": exp["rooms"][r]["k"], "exp_lo": exp["rooms"][r]["lo"],
              "exp_hi": exp["rooms"][r]["hi"], "sd": round(sd[r], 3), "tested": r in chosen,
              "exp_small": min((exp["rooms"][r]["lo"], exp["rooms"][r]["hi"]), key=abs)} for r in reg]
    valid = [n for n in nights if mode_of(n) == mode] if mode else list(nights)
    circuits = [{"circuit": c.name, "room": c.room, "now": c.flow_lpm, "new": flows[c.name],
                 "delta": round(flows[c.name] - c.flow_lpm, 2)} for c in setup.circuits
                if abs(flows[c.name] - c.flow_lpm) >= balance.FLOW_STEP - 1e-9]
    circuits.sort(key=lambda c: c["delta"])                           # throttle first, then open
    after = [bias[r] + exp["rooms"][r]["k"] for r in reg]
    return {"circuits": circuits, "rooms": rooms, "flows": flows, "supply": exp.get("supply"),
            "spread_now": round(float(np.ptp(list(bias.values()))), 3), "spread_after": round(float(np.ptp(after)), 3),
            "mode": mode, "nights_ready": len(valid), "need": MIN_NIGHTS, "ready": len(valid) >= MIN_NIGHTS,
            "nights_after": nights_needed([r for r in rooms if r["tested"]], len(valid)),
            "total_now": round(sum(flow.values()), 2), "total_after": round(sum(flows.values()), 2)}


# ---------------------------------------------------------------------------
# On the store of balance_job
# ---------------------------------------------------------------------------
def _valid(data: Dict[str, Any], rev_id: int) -> List[Dict[str, Any]]:
    from . import balance_job as bj
    return [n for n in bj.nights_of(data, rev_id) if n.get("valid")]


def freeze(data: Dict[str, Any], flows: Dict[str, float]) -> Optional[Dict[str, Any]]:
    """The expected change for the readings just entered, kept with the new state (called before it is opened)."""
    from . import balance_job as bj
    rev, setup = bj.current_revision(data), bj.setup_with_revision(data)
    if rev is None or setup is None:
        return None
    nights = _valid(data, rev["id"])[-MAX_NIGHTS:]
    if len(nights) < 2:
        return None
    try:
        summary = balance.summarize(nights, setup, float(np.median([n["target"] for n in nights])))
        exp = expectation(setup, summary, flows, bj.coupling(data))
    except Exception:                                                 # noqa: BLE001 – the reading must be stored anyway
        LOGGER.warning("No expectation for the new valve state", exc_info=True)
        return None
    return dict(exp, base=rev["id"]) if exp["rooms"] else None


def comparisons(data: Dict[str, Any]) -> List[Dict[str, Any]]:
    """Every valve state with nights against the state with nights before it, newest first.  The current state
    is listed from its first day on, so that the page can say what is still missing."""
    from . import balance_job as bj
    revs, out, prev = data.get("revisions") or [], [], None
    for i, rev in enumerate(revs):
        nights = _valid(data, rev["id"])
        last = i == len(revs) - 1
        if prev is not None and (nights or last):
            frozen = rev.get("expected") if (rev.get("expected") or {}).get("base") == prev["id"] else None
            res = compare(_valid(data, prev["id"]), nights, bj.setup_of_revision(data, prev["id"]),
                          bj.setup_of_revision(data, rev["id"]), frozen=frozen, coupling=bj.coupling(data))
            res.update(revision=rev["id"], base=prev["id"], since=rev.get("since"), note=rev.get("note", ""),
                       all_read=rev.get("all_read"), settle_until=rev.get("settle_until"),
                       turned=sum(1 for c in res["circuits"] if c["turned"]))
            out.append(res)
        if nights:
            prev = rev
    return out[::-1]


def proposal(data: Dict[str, Any], now: Optional[datetime] = None) -> Optional[Dict[str, Any]]:
    """The test change for the current state; None while a new state still settles or gathers its nights."""
    from . import balance_job as bj
    rev, setup, summ = bj.current_revision(data), bj.setup_with_revision(data), data.get("summary") or {}
    if rev is None or setup is None or summ.get("revision") != rev["id"] or not summ.get("rooms"):
        return None
    nights = _valid(data, rev["id"])
    if len(nights) < bj.MIN_NIGHTS or any(r not in summ["rooms"] for r in regulated(setup)):
        return None
    return propose(setup, summ, nights[-MAX_NIGHTS:], bj.coupling(data), mode_now())
