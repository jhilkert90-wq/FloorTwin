"""Storage plan: plan vs reality (0.23.0) and the multi-day evaluation (storage phase 3).

Both work on the cycle log (``floortwin_log.jsonl``):

* :func:`evaluate` compares what the plans predicted with what happened – room after 1/3/6 h,
  heat of the next hour, compressor starts and run times per day, time in the band and the
  heating cost of a day (measured electricity × the hour's price) against the plan's cost.
* :func:`replay` re-runs a past period on the model with the recorded prices, PV surplus,
  outdoor temperatures and gains: the storage plan with the current settings against
  controller C without storage (perfect foresight of the recorded inputs, hourly).
"""

from __future__ import annotations

import json
import math
from datetime import datetime
from typing import Any, Dict, List, Optional, Sequence

import numpy as np

from . import config, solar
from . import model as tn
from .observer import logged_sun_kw

LEADS_H = (1, 3, 6)
RUNNING_KW = 0.3


def _ts(row: Dict[str, Any]) -> Optional[float]:
    try:
        return datetime.fromisoformat(str(row["ts"])).timestamp()
    except (KeyError, ValueError):
        return None


def read_rows(path: str, since: Optional[datetime] = None, until: Optional[datetime] = None,
              keys: Optional[Sequence[str]] = None) -> List[Dict[str, Any]]:
    """Cycle rows of the log and its rotated part ``.1`` (oldest first), from ``since`` to ``until``
    (0.48.0; the rotated part since 0.77.1).  ``keys`` (0.109.0): only these entries, for long periods."""
    t0 = since.timestamp() if since else None
    t1 = until.timestamp() if until else None
    out = []
    for p in (path + ".1", path):
        try:
            with open(p, encoding="utf-8", errors="replace") as fh:
                for line in fh:
                    if '"cycle"' not in line:
                        continue
                    try:
                        row = json.loads(line)
                    except ValueError:
                        continue
                    t = _ts(row)
                    if t is None or (t0 is not None and t < t0) or (t1 is not None and t > t1):
                        continue
                    if keys is not None:
                        row = {k: row[k] for k in keys if k in row}
                    row["_t"] = t
                    out.append(row)
        except OSError:
            continue
    out.sort(key=lambda r: r["_t"])
    return out


def _delivered_kw(row: Dict[str, Any]) -> Optional[float]:
    obs = row.get("observer") or {}
    v = obs.get("power_kw")
    if v is None:
        v = (row.get("meas") or {}).get("power_kw")
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def runs_from_rows(rows: List[Dict[str, Any]]) -> List[Dict[str, float]]:
    """Compressor runs from the delivered heat (blocked cycles keep the previous state)."""
    runs, start, prev_t, on = [], None, None, False
    for r in rows:
        p = _delivered_kw(r)
        if r.get("status") != 2 and p is not None:
            on = p >= RUNNING_KW
        if on and start is None:
            start = r["_t"]
        if not on and start is not None:
            runs.append({"start": start, "end": r["_t"]})
            start = None
        prev_t = r["_t"]
    if start is not None and prev_t is not None:
        runs.append({"start": start, "end": prev_t, "open": True})
    return runs


def _nearest(rows: List[Dict[str, Any]], times: np.ndarray, t: float, tol_s: float = 660.0) -> Optional[Dict]:
    i = int(np.searchsorted(times, t))
    best = None
    for j in (i - 1, i):
        if 0 <= j < len(rows) and abs(times[j] - t) <= tol_s:
            if best is None or abs(times[j] - t) < abs(best["_t"] - t):
                best = rows[j]
    return best


def evaluate(rows: List[Dict[str, Any]]) -> Dict[str, Any]:
    """Plan vs reality over ``rows``."""
    times = np.array([r["_t"] for r in rows], float)
    out: Dict[str, Any] = {"cycles": len(rows)}
    plans = [r for r in rows if (r.get("storage") or {}).get("room_end_of_hour")]
    # 0.126.0: a plan is only compared with what followed while it was executed.  With none executed (storage_mode
    # shadow all the time) all of them, as before: a rough look at the forecast
    done = [r for r in plans if (r.get("C") or {}).get("source") == "storage"]
    by_c = np.array([r["_t"] for r in rows if (r.get("C") or {}).get("source") == "C"], float)
    if done:
        lead_s = 3600.0 * max(LEADS_H)
        plans = [r for r in done if not ((by_c > r["_t"]) & (by_c <= r["_t"] + lead_s)).any()]
        out["plans"] = len(plans)
    out["plans"] = len(plans)
    # room after 1/3/6 h
    room = {}
    series = []
    for lead in LEADS_H:
        errs = []
        for r in plans:
            pred = r["storage"]["room_end_of_hour"]
            if len(pred) < lead:
                continue
            hit = _nearest(rows, times, r["_t"] + 3600.0 * lead)
            meas = (hit or {}).get("meas", {}).get("room")
            if meas is None or pred[lead - 1] is None:
                continue
            errs.append(float(pred[lead - 1]) - float(meas))
            if lead == 1:
                series.append({"t": r["_t"] + 3600.0, "planned": float(pred[0]), "measured": float(meas)})
        if errs:
            e = np.array(errs)
            room[f"{lead}h"] = {"n": len(e), "bias": round(float(e.mean()), 3), "mae": round(float(np.abs(e).mean()), 3)}
    out["room"] = room
    out["room_series"] = series
    # heat of the next hour: one plan per clock hour
    heat, seen = [], set()
    for r in plans:
        hour = int(r["_t"] // 3600)
        if hour in seen or not r["storage"].get("heat_kw"):
            continue
        seen.add(hour)
        win = [x for x in rows if r["_t"] < x["_t"] <= r["_t"] + 3600.0]
        vals = [(x["_t"], _delivered_kw(x)) for x in win if _delivered_kw(x) is not None and x.get("status") != 2]
        if len(vals) < 4:
            continue
        heat.append({"t": r["_t"], "planned": float(r["storage"]["heat_kw"][0]),
                     "delivered": float(np.mean([v for _, v in vals]))})
    if heat:
        d = np.array([h["planned"] - h["delivered"] for h in heat])
        out["heat"] = {"n": len(heat), "bias_kw": round(float(d.mean()), 3), "mae_kw": round(float(np.abs(d).mean()), 3)}
    out["heat_series"] = heat
    # starts and runs per local day
    runs = runs_from_rows(rows)
    days: Dict[str, Dict[str, Any]] = {}
    for run in runs:
        day = datetime.fromtimestamp(run["start"]).astimezone().date().isoformat()
        d = days.setdefault(day, {"starts": 0, "runs_h": []})
        d["starts"] += 1
        d["runs_h"].append((run["end"] - run["start"]) / 3600.0)
    # planned starts / cost: first plan of each day (its next 24 h); measured cost of the same 24 h
    for r in plans:
        day = datetime.fromtimestamp(r["_t"]).astimezone().date().isoformat()
        d = days.setdefault(day, {"starts": 0, "runs_h": []})
        if "planned_starts" in d:
            continue
        st = r["storage"]
        # 0.77.2: the plan's first 24 h (a 48-h plan doubled "geplant"); older rows: the whole plan
        starts = st.get("plan_starts_24h", st.get("plan_starts"))
        cost_p = st.get("plan_cost_24h_eur", st.get("plan_cost_eur"))
        if starts is not None:
            d["planned_starts"] = starts
        if cost_p is not None:
            d["planned_cost_eur"] = cost_p
            cost, el, covered = 0.0, 0.0, 0.0
            for x in rows:
                if r["_t"] < x["_t"] <= r["_t"] + 86400.0 and x.get("energy"):
                    pr = ((x.get("storage") or {}).get("price") or [None])[0]
                    e = float(x["energy"].get("el_heat_kwh") or 0.0)
                    if pr is not None:
                        cost += float(pr) * e
                        el += e
                        covered += float(x["energy"].get("hours") or 0.0)
            if covered >= 20.0:
                d["measured_cost_eur"] = round(cost, 3)
                d["measured_el_kwh"] = round(el, 2)
    out["days"] = {k: {**v, "runs_h": [round(x, 1) for x in v["runs_h"]],
                       "mean_run_h": round(float(np.mean(v["runs_h"])), 1) if v["runs_h"] else None,
                       "longest_run_h": round(float(max(v["runs_h"])), 1) if v["runs_h"] else None}
                   for k, v in sorted(days.items())}
    # comfort: time in the band
    exp_k, cheap_k, pv_k = (float(config.PRICE_EXPENSIVE_OFFSET_K), float(config.PRICE_CHEAP_OFFSET_K),
                            float(config.PV_OFFSET_K))
    inside = total = 0
    for r in rows:
        rm, tg = (r.get("meas") or {}).get("room"), r.get("target")
        if rm is None or tg is None:
            continue
        total += 1
        inside += (tg - exp_k - 0.02) <= rm <= (tg + max(cheap_k, pv_k) + 0.02)
    out["in_band_share"] = round(inside / total, 3) if total else None
    out["runs"] = [{"start": r["start"], "hours": round((r["end"] - r["start"]) / 3600.0, 2),
                    "open": bool(r.get("open"))} for r in runs]
    return out


# ---------------------------------------------------------------------------
# Multi-day evaluation (storage phase 3): replay on the model with recorded inputs
# ---------------------------------------------------------------------------
def hourly_inputs(rows: List[Dict[str, Any]], p: tn.TwoNodeParams) -> Optional[Dict[str, Any]]:
    """Hourly outdoor, gain, price, PV surplus and target from the log (hour means)."""
    if not rows:
        return None
    t0 = math.floor(rows[0]["_t"] / 3600.0) * 3600.0
    n = int((rows[-1]["_t"] - t0) // 3600.0)
    if n < 6:
        return None
    buckets: List[List[Dict[str, Any]]] = [[] for _ in range(n)]
    for r in rows:
        k = int((r["_t"] - t0) // 3600.0)
        if 0 <= k < n:
            buckets[k].append(r)
    keys = ("ta", "gain", "price", "pv", "target")
    out = {k: [] for k in keys}
    last = {"ta": 5.0, "gain": p.q0, "price": None, "pv": 0.0, "target": 21.0}
    walls: Dict[float, float] = {}                               # 0.111.0: heat of the walls' delay per row
    if p.lag_h > 0:
        known = [r for r in rows if (r.get("meas") or {}).get("outdoor") is not None]
        ta_r = np.array([float(r["meas"]["outdoor"]) for r in known])
        dt = np.diff([r["_t"] for r in known], prepend=known[0]["_t"]) / 3600.0 if known else np.empty(0)
        walls = dict(zip((r["_t"] for r in known),
                         tn.lag_gain(p, tn.lagged(ta_r, p.lag_h, (known[0]["meas"].get("outdoor_lag") if known else None),
                                                  dt), ta_r).tolist()))
    for b in buckets:
        vals = {k: [] for k in keys}
        for r in b:
            m, stt, sto = r.get("meas") or {}, r.get("state") or {}, r.get("storage") or {}
            if m.get("outdoor") is not None:
                vals["ta"].append(float(m["outdoor"]))
            g = float(tn.gains_kw(p, float(logged_sun_kw(m) or 0.0), float(m.get("sun") or 0.0),
                                  float(m.get("fireplace") or 0.0), float(stt.get("dist_kw") or 0.0),
                                  afternoon_share=tn.afternoon(r["_t"]), season=solar.season(r["_t"])))
            g += float(stt.get("profile_kw") or 0.0)              # 0.109.0: then not in dist_kw
            if p.uw and m.get("wind") is not None and m.get("room") is not None and m.get("outdoor") is not None:
                g += float(tn.wind_gain(p, float(m["wind"]), float(m["room"]), float(m["outdoor"])))   # 0.76.0
            g += walls.get(r["_t"], 0.0)
            g += float(m.get("presence_kw") or 0.0)               # 0.114.0
            vals["gain"].append(g)
            if sto.get("price"):
                vals["price"].append(float(sto["price"][0]))
            if sto.get("pv_surplus_kw"):
                vals["pv"].append(float(sto["pv_surplus_kw"][0]))
            if r.get("target") is not None:
                vals["target"].append(float(r["target"]))
        for k in keys:
            if vals[k]:
                last[k] = float(np.mean(vals[k]))
            out[k].append(last[k])
    first = rows[0]
    room = (first.get("meas") or {}).get("room")
    screed = (first.get("state") or {}).get("screed")
    if room is None or screed is None or not any(v is not None for v in out["price"]):
        return None
    known = [v for v in out["price"] if v is not None]
    out["price"] = [v if v is not None else float(np.mean(known)) for v in out["price"]]
    out.update(hours=n, room=float(room), screed=float(screed), start=t0)
    return out


def coverage(data: Dict[str, Any]) -> Dict[str, Any]:
    """What a replayed period covered (0.82.1): days, outdoor range, PV surplus and price spread."""
    n = int(data["hours"])
    ta = [float(v) for v in data["ta"]]
    price = [float(v) for v in data["price"]]
    spreads = [max(price[k:k + 24]) - min(price[k:k + 24]) for k in range(0, n - 23, 24)]
    return {"days": round(n / 24.0, 1), "outdoor_min": round(min(ta), 1), "outdoor_mean": round(float(np.mean(ta)), 1),
            "outdoor_max": round(max(ta), 1), "pv_surplus_kwh": round(float(sum(data["pv"])), 1),
            "price_spread_ct": round(100.0 * float(np.mean(spreads)), 1) if spreads else None}


def _limits(temps: List[float]) -> Optional[Dict[str, Any]]:
    """Heat limits and the measured electricity curve per hour, as in the control loop (0.82.0:
    before, the replay priced every kWh at a flat COP and missed that full power is less efficient)."""
    from . import dfprofile, hpprofile
    if not (config.STORAGE_HEAT_LIMITS_FROM_PROFILE and hpprofile.configured()):
        return None
    try:
        lim = hpprofile.heat_limits(temps)                # 0.26.0
        if lim and config.STORAGE_DEFROST_NET_HEAT and dfprofile.configured() and dfprofile.calibrated():
            lim = dfprofile.net_limits(temps, [None] * len(temps), lim)
        return lim
    except Exception:
        return None


COMFORT_TOL_K = 0.02         # 0.92.2: numerical tolerance around the band edges (as in_band_share)


def comfort(devs: Sequence[float], lower_k: float = 0.0, upper_k: float = 0.0) -> Dict[str, Any]:
    """Comfort of a replay from the hourly room − target: mean, lowest, highest, and the hours
    below the band (target − ``lower_k``, the lowering used) and above it (target + ``upper_k``,
    the pre-heating used), each with ``COMFORT_TOL_K``.  0.92.0 counted a fixed 0.1 K; 0.92.2
    (owner): the lowering a variant uses is allowed, only what falls below it counts."""
    if not devs:
        return {}
    d = np.asarray(devs, float)
    lo, hi = -(float(lower_k) + COMFORT_TOL_K), float(upper_k) + COMFORT_TOL_K
    below = int(np.sum(d < lo))
    return {"room_mean_dev_k": round(float(d.mean()), 3), "room_min_dev_k": round(float(d.min()), 2),
            "room_max_dev_k": round(float(d.max()), 2), "hours_below": below,
            "hours_above": int(np.sum(d > hi)), "below_share": round(below / len(d), 3),
            "band_lower_k": round(float(lower_k), 2), "band_upper_k": round(float(upper_k), 2)}


BAND_STEP_MAX_H = 1.0 / 3.0   # 0.93.0: a log gap counts at most 20 min (one or two cycles)


def band_comfort(rows: Sequence[Dict[str, Any]], lower_k: float, upper_k: float,
                 tol_k: float = COMFORT_TOL_K, c_k: Optional[float] = None) -> Dict[str, Any]:
    """Measured time in the comfort band from log rows (0.93.0, the overview's figure).

    The band is target − ``lower_k`` … target + ``upper_k`` with ``tol_k`` on both edges.  Each
    row counts for the time until the next row (at most ``BAND_STEP_MAX_H``).  Rows outside
    heating, without room or target, or with the fireplace burning (its heat is no control error)
    are left out.  ``c_k`` (0.125.0): the band is ± this where controller C was in charge (``C.source``)."""
    pts, by_c = [], None
    for r in rows:
        source = (r.get("C") or {}).get("source")
        if source is not None:                            # a cycle without one (hot water) belongs to the last
            by_c = source != "storage"
        if r.get("climate") not in (None, "heating"):
            continue
        m = r.get("meas") or {}
        rm, tg = m.get("room"), r.get("target")
        if rm is None or tg is None or r.get("_t") is None or m.get("fireplace"):
            continue
        pts.append((float(r["_t"]), float(rm) - float(tg), bool(by_c) and c_k is not None))
    out: Dict[str, Any] = {"hours": 0.0, "share": None, "hours_below": 0.0, "hours_above": 0.0,
                           "band_lower_k": round(float(lower_k), 2), "band_upper_k": round(float(upper_k), 2)}
    if not pts:
        return out
    t = np.array([x[0] for x in pts])
    d = np.array([x[1] for x in pts])
    dt = np.diff(t, append=t[-1] + (np.median(np.diff(t)) if len(t) > 1 else 600.0)) / 3600.0
    w = np.clip(dt, 0.0, BAND_STEP_MAX_H)
    own = np.array([x[2] for x in pts])
    lo = -np.where(own, float(c_k or 0.0), float(lower_k)) - float(tol_k)
    hi = np.where(own, float(c_k or 0.0), float(upper_k)) + float(tol_k)
    total = float(w.sum())
    below, above = float(w[d < lo].sum()), float(w[d > hi].sum())
    out.update(hours=round(total, 1), hours_below=round(below, 1), hours_above=round(above, 1),
               share=round((total - below - above) / total, 3) if total > 0 else None,
               min_dev_k=round(float(d.min()), 2), mean_dev_k=round(float(d.mean()), 3))
    return out


def replay(rows: List[Dict[str, Any]], p: tn.TwoNodeParams, horizon_h: int = 24,
           cop: float = 4.6, progress=None, band: Optional[Dict[str, Any]] = None,
           runs: Sequence[str] = ("storage", "without_storage")) -> Optional[Dict[str, Any]]:
    """Storage plan vs controller C without storage over the recorded period (on the model).

    ``band``: plan options for this replay (the auto-tune tries several tolerances); ``runs``:
    which of the two runs to compute (the auto-tune needs controller C only once)."""
    from . import loadforecast as lf
    from . import storage
    data = hourly_inputs(rows, p)
    if data is None:
        return None
    n, S6 = data["hours"], storage.STEPS_PER_H
    feed_in = float(config.FEED_IN_TARIFF_EUR_KWH)

    def window(key, h):
        v = data[key][h:h + horizon_h]
        return v + [v[-1]] * (horizon_h - len(v))

    bd = band or {}

    def bk(key: str, default: Any) -> float:
        v = bd.get(key)
        return max(0.0, float(default if v is None else v))
    band_lo = bk("expensive_k", config.PRICE_EXPENSIVE_OFFSET_K)            # as storage.plan reads the band
    band_hi = max(bk("cheap_k", config.PRICE_CHEAP_OFFSET_K), bk("pv_k", config.PV_OFFSET_K))
    results = {}
    for name in runs:
        room, ts, running, heat_now = data["room"], data["screed"], False, 0.0
        cost, heat_hist, rooms, inside = 0.0, [], [], 0
        devs: List[float] = []                            # 0.92.0: room − target per hour
        for h in range(n):
            ta = np.repeat(window("ta", h), S6)
            gain = np.repeat(window("gain", h), S6)
            target = data["target"][h]
            base = lf.simulate_heat(p, room, ts, ta, gain, target)
            limits = _limits(window("ta", h))
            elc = ((limits or {}).get("el_curve") or [None])[0] if config.STORAGE_COP_FROM_DEFROST_PROFILE else None
            if name == "storage":
                r = storage.plan(p, room=room, screed=ts, ta=ta, gain=gain, target=target,
                                 prices=window("price", h), pv_surplus_kw=window("pv", h),
                                 cop=[cop] * horizon_h, baseline_heat=base, running_now=running,
                                 heat_limits=limits, band=band, heat_now_kw=heat_now if running else None)
                q = float(r["heat_kw"][0]) if r.get("heat_kw") else float(np.mean(base[:S6]))
                power = np.full(S6, q)
            else:
                power = np.asarray(base[:S6], float)
                q = float(power.mean())
            tr_, ts_ = tn.simulate(p, room, ts, ta[:S6], gain[:S6], power=power)
            room, ts = float(tr_[-1]), float(ts_[-1])
            el = storage.hour_electricity(q, elc, cop)        # 0.82.0: the measured curve, as the plan
            pv_used = min(float(data["pv"][h]), el)
            cost += float(data["price"][h]) * (el - pv_used) + feed_in * pv_used
            heat_hist.append(q)
            running = q >= storage.HEAT_ON_KW
            heat_now = q
            rooms.append(room)
            devs.append(room - float(target))
            inside += (target - band_lo - COMFORT_TOL_K) <= room <= (target + band_hi + COMFORT_TOL_K)
            if progress:
                progress((h + 1 + n * list(runs).index(name)) / (len(runs) * n))
        stats = storage.run_stats(heat_hist, True, "x")
        lens, cur, first = [], 0, []
        for i, q in enumerate(heat_hist):
            if q >= storage.HEAT_ON_KW:
                if cur == 0 and i > 0:
                    first.append(q)                       # the first hour of a run (0.82.0)
                cur += 1
            elif cur:
                lens.append(cur)
                cur = 0
        if cur:
            lens.append(cur)
        results[name] = {"cost_eur": round(cost, 2), "cost_eur_per_day": round(cost * 24.0 / n, 3),
                         "starts": stats["x_starts"], "starts_per_day": round(stats["x_starts"] * 24.0 / n, 2),
                         "mean_run_h": round(float(np.mean(lens)), 1) if lens else 0.0,
                         "first_hour_max_kw": round(max(first), 2) if first else None,
                         "room_min": round(min(rooms), 2), "room_max": round(max(rooms), 2),
                         "in_band_share": round(inside / n, 3), "heat_kwh": round(sum(heat_hist), 1),
                         **(comfort(devs, band_lo, band_hi) if name == "storage" else comfort(devs))}
    out = {"hours": n, "start": data["start"], "coverage": coverage(data),
           "note": "model replay with the recorded prices, PV and outdoor temperatures (perfect foresight)"}
    out.update(results)
    if "storage" in results and "without_storage" in results:
        s, b = results["storage"], results["without_storage"]
        out.update(saving_eur=round(b["cost_eur"] - s["cost_eur"], 2),
                   saving_eur_per_day=round((b["cost_eur"] - s["cost_eur"]) * 24.0 / n, 3))
    return out
