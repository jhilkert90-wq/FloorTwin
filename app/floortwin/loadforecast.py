"""Heat pump electrical load forecast (for EOS Connect).

Output (same format as the legacy add-on's ``sensor.ml_heating_wp_load_forecast``):

* state: electrical energy of the current hour [kWh] (measured so far plus the
  forecast for the rest of the hour),
* ``attributes.forecast``: ``[{"start": "<hour start, Europe/Berlin, ISO>",
  "value": <kWh electrical>}, ...]`` for ``heat_forecast_horizon_hours`` hours,
  starting with the current hour.

How it is computed:

* **Heat:** the two-node model is simulated over the horizon with controller C
  in closed loop (outdoor/PV forecast, fireplace, decaying disturbance, target
  held at the current target, integral frozen).  Cooling and "off" → no heat.
* **Electricity:** heat / COP(outdoor).  The COP line is learned from the
  interval energies (thermal power entity = net heat incl. defrost, electrical
  power entity) in outdoor-temperature bins with exponential decay, fitted
  energy-weighted (same method and option names as the legacy add-on).
* **DHW and standby:** learned daily DHW energy with its hourly shape and the
  mean standby power (median / mean of the last 7 complete days).
* The legacy add-on's learned COP bins and daily DHW/standby energy
  (``heat_forecast_state.json``) are imported once as a start.
"""

from __future__ import annotations

import json
import logging
import math
import os
from datetime import datetime, timedelta, timezone
from statistics import median
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple
from zoneinfo import ZoneInfo

import numpy as np

from . import config, controller, location
from . import model as tn

LOGGER = logging.getLogger(__name__)
STEPS_PER_H = int(round(1.0 / tn.STEP_H))
BERLIN = ZoneInfo("Europe/Berlin")      # kept for old imports; local time is location.tz() (0.79.0)
LEGACY_STATE_FILE = "heat_forecast_state.json"
LEGACY_WEIGHT = 0.5          # imported legacy bins count half (own data takes over sooner)
ACCURACY_KEEP = 48


# ---------------------------------------------------------------------------
# Interval energies from the HA history (one request per cycle)
# ---------------------------------------------------------------------------
def cop_decay(age_h: float) -> float:
    """Weight of a COP sample of this age (``cop_half_life_days``; 0 = all count the same, 0.41.0)."""
    hl = float(config.COP_HALF_LIFE_DAYS or 0.0)
    return 1.0 if hl <= 0 else 0.5 ** (age_h / max(1.0, hl * 24.0))


def _epoch(t: Any) -> float:
    return t.timestamp() if hasattr(t, "timestamp") else float(t)


def _hold(events: List[tuple], t: float) -> Optional[float]:
    value = None
    for ts, v in events:
        if ts > t:
            break
        value = v
    return value


def interval_energies(ha: Any, since: float, until: float) -> Optional[Dict[str, float]]:
    """Exact energies over [since, until) from the held HA history.

    Returns ``heat_mean_kw`` (heat into the floor, DHW = 0 apart from defrosts; observer input),
    ``heat_kwh``, ``el_heat_kwh`` (electricity while space heating),
    ``el_dhw_kwh``, ``el_idle_kwh`` (standby), ``el_kwh`` (all),
    ``heat_hours`` and ``hours``.  None when the thermal power is unknown for
    more than half of the interval.
    """
    if not config.THERMAL_POWER_ENTITY or until - since < 60 or until - since > 2 * 3600:
        return None
    try:
        from .fit import parse_history

        entities = {"power_w": config.THERMAL_POWER_ENTITY}
        if config.DHW_STATUS_ENTITY:
            entities["dhw"] = config.DHW_STATUS_ENTITY
        if config.POWER_CONSUMPTION_ENTITY:
            entities["el_w"] = config.POWER_CONSUMPTION_ENTITY
        start = datetime.fromtimestamp(since, tz=timezone.utc)
        end = datetime.fromtimestamp(until, tz=timezone.utc)
        raw = ha.get_history_bulk(list(entities.values()), start, end, timeout=15)
        if not raw:
            return None
        ev = parse_history(raw, entities)
    except Exception:
        LOGGER.debug("Interval history unavailable", exc_info=True)
        return None
    return energies_from_events(ev, since, until)


def _by_time(row: Tuple[float, Any]) -> float:
    """Sort key: time only (equal times would compare the values, and None < float fails)."""
    return row[0]


def energies_from_events(ev: Mapping[str, list], since: float, until: float) -> Optional[Dict[str, float]]:
    series = {k: sorted(((_epoch(t), v) for t, v in (ev.get(k) or [])), key=_by_time) for k in ("power_w", "dhw", "el_w")}
    if not series["power_w"]:
        return None
    cuts = sorted({since, until} | {t for s in series.values() for t, _ in s if since < t < until})
    min_on = float(config.HP_POWER_MIN_ON_W)
    out = dict(heat_kwh=0.0, heat_pos_kwh=0.0, heat_neg_kwh=0.0, el_heat_kwh=0.0, el_dhw_kwh=0.0,
               el_idle_kwh=0.0, el_kwh=0.0, heat_hours=0.0, hours=0.0)
    known_heat = known_el = 0.0
    for a, b in zip(cuts, cuts[1:]):
        dt_h = (b - a) / 3600.0
        p = _hold(series["power_w"], a)
        d = _hold(series["dhw"], a)
        e = _hold(series["el_w"], a)
        dhw = d is not None and d > 0.5
        if p is not None and math.isfinite(p):
            # signed: negative while defrosting – 0.77.0: also during DHW (the floor gives that heat)
            q = (min(0.0, p) if dhw else p) / 1000.0 * dt_h
            out["heat_kwh"] += q
            out["heat_pos_kwh" if q >= 0 else "heat_neg_kwh"] += q
            known_heat += dt_h
        if e is not None and math.isfinite(e):
            e_kw = max(0.0, e) / 1000.0
            out["el_kwh"] += e_kw * dt_h
            known_el += dt_h
            if dhw:
                out["el_dhw_kwh"] += e_kw * dt_h
            elif e >= min_on:
                out["el_heat_kwh"] += e_kw * dt_h
                out["heat_hours"] += dt_h
            else:
                out["el_idle_kwh"] += e_kw * dt_h
    total_h = (until - since) / 3600.0
    if known_heat < 0.5 * total_h:
        return None
    out["hours"] = total_h
    out["heat_mean_kw"] = out["heat_kwh"] / known_heat
    out["heat_known_hours"] = known_heat
    out["el_known_hours"] = known_el
    return out


# ---------------------------------------------------------------------------
# Learning: COP bins, daily DHW / standby energy, measured hours
# ---------------------------------------------------------------------------
def add_cop_observation(state: dict, *, outdoor_c: float, heat_kwh: float, electric_kwh: float,
                        elapsed_hours: float, timestamp: datetime) -> None:
    """Decayed sufficient statistics per outdoor-temperature bin (legacy method)."""
    if (not all(math.isfinite(v) for v in (outdoor_c, heat_kwh, electric_kwh, elapsed_hours))
            or heat_kwh <= 0 or electric_kwh <= 0 or elapsed_hours <= 0):
        return
    bins = state.setdefault("cop_bins", {})
    width = max(1.0, float(config.COP_BIN_WIDTH_K))
    key = str(int(math.floor(outdoor_c / width) * width))
    now_iso = timestamp.astimezone(timezone.utc).isoformat()
    bucket = bins.setdefault(key, {"heat_kwh": 0.0, "electric_kwh": 0.0, "temp_energy_kwh": 0.0,
                                   "hours": 0.0, "updated_at": now_iso})
    try:
        age_h = max(0.0, (timestamp - datetime.fromisoformat(bucket["updated_at"])).total_seconds() / 3600.0)
    except (KeyError, TypeError, ValueError):
        age_h = 0.0
    decay = cop_decay(age_h)
    for f in ("heat_kwh", "electric_kwh", "temp_energy_kwh", "hours"):
        bucket[f] = float(bucket.get(f, 0.0)) * decay
    bucket["heat_kwh"] += heat_kwh
    bucket["electric_kwh"] += electric_kwh
    bucket["temp_energy_kwh"] += outdoor_c * electric_kwh
    bucket["hours"] += elapsed_hours
    bucket["updated_at"] = now_iso


def _add_interval(days: dict, start: datetime, stop: datetime, energy: float, field: str) -> None:
    """Distribute interval energy and coverage onto local-hour buckets."""
    total_h = (stop - start).total_seconds() / 3600.0
    if total_h <= 0:
        return
    cursor = start
    while cursor < stop:
        nxt = cursor.replace(minute=0, second=0, microsecond=0) + timedelta(hours=1)
        seg_stop = min(stop, nxt)
        seg_h = (seg_stop - cursor).total_seconds() / 3600.0
        local = (cursor + (seg_stop - cursor) / 2).astimezone(location.tz())
        day = days.setdefault(local.date().isoformat(), {"dhw": [0.0] * 24, "standby": [0.0] * 24,
                                                         "dhw_coverage_h": 0.0, "standby_coverage_h": 0.0})
        day[field][local.hour] += energy * seg_h / total_h
        day[f"{field}_coverage_h"] = min(24.0, float(day.get(f"{field}_coverage_h", 0.0)) + seg_h)
        cursor = seg_stop


def _hour_key(t: datetime) -> str:
    return t.astimezone(timezone.utc).strftime("%Y-%m-%dT%H")


# ---------------------------------------------------------------------------
# COP vs supply temperature (storage phase 6, 0.22.0)
# ---------------------------------------------------------------------------
MAP_OUT_BIN_K = 2.0
MAP_SUPPLY_BIN_K = 1.0
MAP_MIN_BINS = 4
MAP_MIN_SUPPLY_RANGE_K = 3.0
MAP_MAX_SUPPLY_SLOPE = 0.4          # |c| ≤ 0.4 COP per K
MAP_LOSS_LIMITS = (0.005, 0.08)     # relative COP loss per K used by the planner


def add_cop_map_observation(state: dict, *, outdoor_c: float, supply_c: float, heat_kwh: float,
                            electric_kwh: float, elapsed_hours: float, timestamp: datetime) -> None:
    """Book one running interval into the outdoor × supply bins."""
    if elapsed_hours <= 0 or electric_kwh <= 0 or not all(math.isfinite(v) for v in (outdoor_c, supply_c, heat_kwh)):
        return
    key = f"{math.floor(outdoor_c / MAP_OUT_BIN_K):d}|{math.floor(supply_c / MAP_SUPPLY_BIN_K):d}"
    bins = state.setdefault("cop_map", {})
    b = bins.setdefault(key, {"heat_kwh": 0.0, "electric_kwh": 0.0, "hours": 0.0,
                              "temp_energy_kwh": 0.0, "supply_energy_kwh": 0.0})
    b["heat_kwh"] += heat_kwh
    b["electric_kwh"] += electric_kwh
    b["hours"] += elapsed_hours
    b["temp_energy_kwh"] += outdoor_c * electric_kwh
    b["supply_energy_kwh"] += supply_c * electric_kwh
    b["updated_at"] = timestamp.isoformat()


def cop_supply_fit(state: Mapping[str, Any], now: Optional[datetime] = None) -> Dict[str, Any]:
    """COP = a + b·T_out + c·T_supply, energy-weighted over the bins (with the COP half-life)."""
    now = now or datetime.now(timezone.utc)
    pts = []
    for b in (state.get("cop_map") or {}).values():
        try:
            age_h = max(0.0, (now - datetime.fromisoformat(b["updated_at"])).total_seconds() / 3600.0)
        except (KeyError, TypeError, ValueError):
            age_h = 0.0
        decay = cop_decay(age_h)
        el, heat, hours = (float(b.get(f, 0.0)) * decay for f in ("electric_kwh", "heat_kwh", "hours"))
        if el <= 0 or heat <= 0 or hours < float(config.COP_MIN_HOURS_PER_BIN):
            continue
        pts.append((float(b["temp_energy_kwh"]) * decay / el, float(b["supply_energy_kwh"]) * decay / el,
                    heat / el, el))
    out: Dict[str, Any] = {"bins": len(pts), "calibrated": False}
    if len(pts) < 3:
        return out
    t, s, y, w = (np.array(v, float) for v in zip(*pts))
    w = np.minimum(w, float(config.COP_MAX_BIN_WEIGHT_SHARE) * w.sum()) if len(pts) >= 3 else w
    X = np.column_stack([np.ones_like(t), t, s])
    sw = np.sqrt(w)
    coef, *_ = np.linalg.lstsq(X * sw[:, None], y * sw, rcond=None)
    a, b_, c = (float(v) for v in coef)
    s_ref = float(np.average(s, weights=w))
    t_ref = float(np.average(t, weights=w))
    cop_ref = a + b_ * t_ref + c * s_ref
    srange = float(s.max() - s.min())
    out.update(intercept=round(a, 4), slope_outdoor=round(b_, 4), slope_supply=round(c, 4),
               supply_ref_c=round(s_ref, 2), outdoor_ref_c=round(t_ref, 2), supply_range_k=round(srange, 2),
               cop_ref=round(cop_ref, 3))
    ok = (len(pts) >= MAP_MIN_BINS and srange >= MAP_MIN_SUPPLY_RANGE_K and -MAP_MAX_SUPPLY_SLOPE <= c < 0
          and cop_ref > 0)
    out["calibrated"] = bool(ok)
    if cop_ref > 0:
        out["loss_per_k"] = round(-c / cop_ref, 4)
    return out


def supply_loss_per_k(fit: Mapping[str, Any], cop: float) -> Optional[float]:
    """Relative COP loss per K of supply at this COP (None = not calibrated)."""
    if not fit.get("calibrated") or cop <= 0:
        return None
    lo, hi = MAP_LOSS_LIMITS
    return min(hi, max(lo, -float(fit["slope_supply"]) / cop))


def learn(state: dict, since: float, until: float, energies: Mapping[str, float],
          outdoor_c: Optional[float], climate_mode: str, supply_c: Optional[float] = None) -> None:
    """Feed one interval into the COP bins, daily profiles and measured hours."""
    start = datetime.fromtimestamp(since, tz=timezone.utc)
    stop = datetime.fromtimestamp(until, tz=timezone.utc)
    if energies.get("el_known_hours", 0.0) < 0.5 * energies.get("hours", 0.0):
        return                                       # no electrical data
    if climate_mode == "heating" and outdoor_c is not None:
        add_cop_observation(state, outdoor_c=float(outdoor_c), heat_kwh=float(energies["heat_kwh"]),
                            electric_kwh=float(energies["el_heat_kwh"]),
                            elapsed_hours=float(energies["heat_hours"]), timestamp=stop)
        if supply_c is not None and float(energies.get("heat_hours") or 0.0) > 0:
            add_cop_map_observation(state, outdoor_c=float(outdoor_c), supply_c=float(supply_c),
                                    heat_kwh=float(energies["heat_kwh"]), electric_kwh=float(energies["el_heat_kwh"]),
                                    elapsed_hours=float(energies["heat_hours"]), timestamp=stop)
    days = state.setdefault("daily_energy", {})
    _add_interval(days, start, stop, float(energies["el_dhw_kwh"]), "dhw")
    _add_interval(days, start, stop, float(energies["el_idle_kwh"]), "standby")
    for key in sorted(days)[:-14]:
        days.pop(key, None)
    # measured electricity per UTC hour (for the current slot and the accuracy)
    hours = state.setdefault("hours", {})
    cursor = start
    total_h = (stop - start).total_seconds() / 3600.0
    while cursor < stop:
        nxt = cursor.replace(minute=0, second=0, microsecond=0) + timedelta(hours=1)
        seg_stop = min(stop, nxt)
        seg_h = (seg_stop - cursor).total_seconds() / 3600.0
        h = hours.setdefault(_hour_key(cursor), {"el": 0.0, "cov_h": 0.0})
        h["el"] += float(energies["el_kwh"]) * seg_h / total_h
        h["cov_h"] = min(1.0, h["cov_h"] + seg_h)
        cursor = seg_stop
    for key in sorted(hours)[:-ACCURACY_KEEP - 2]:
        hours.pop(key, None)


def import_legacy(state: dict, legacy_dir: Optional[str]) -> bool:
    """Take over the legacy add-on's learned COP bins and daily DHW/standby energy once."""
    if state.get("legacy_imported") or not config.LEGACY_IMPORT or not legacy_dir:
        return False
    path = os.path.join(legacy_dir, LEGACY_STATE_FILE)
    try:
        with open(path, encoding="utf-8") as fh:
            legacy = json.load(fh) or {}
    except (OSError, ValueError):
        return False
    bins = state.setdefault("cop_bins", {})
    for key, b in (legacy.get("cop_bins") or {}).items():
        if key in bins or not isinstance(b, Mapping):
            continue
        try:
            bins[key] = {f: float(b.get(f, 0.0)) * LEGACY_WEIGHT
                         for f in ("heat_kwh", "electric_kwh", "temp_energy_kwh", "hours")}
            bins[key]["updated_at"] = str(b.get("updated_at"))
        except (TypeError, ValueError):
            continue
    days = state.setdefault("daily_energy", {})
    for key, d in (legacy.get("daily_energy") or {}).items():
        if key not in days and isinstance(d, Mapping) and len(d.get("dhw", [])) == 24:
            days[key] = {"dhw": [float(v) for v in d["dhw"]], "standby": [float(v) for v in d.get("standby", [0.0] * 24)],
                         "dhw_coverage_h": float(d.get("dhw_coverage_h", 0.0)),
                         "standby_coverage_h": float(d.get("standby_coverage_h", 0.0))}
    state["legacy_imported"] = datetime.now(timezone.utc).isoformat(timespec="seconds")
    LOGGER.info("Load forecast: imported %d COP bins and %d days from the legacy add-on",
                len(legacy.get("cop_bins") or {}), len(legacy.get("daily_energy") or {}))
    return True


# ---------------------------------------------------------------------------
# COP line and DHW / standby profiles
# ---------------------------------------------------------------------------
def fit_energy_weighted_cop(samples: Sequence[Mapping[str, float]], *, cop_min: float, cop_max: float,
                            max_abs_slope: float = 0.5, max_weight_share: Optional[float] = None) -> Dict[str, Any]:
    """``COP = intercept + slope * outdoor`` weighted by electrical kWh (legacy method)."""
    points = []
    for s in samples:
        try:
            x, heat, el = float(s["outdoor_c"]), float(s["heat_kwh"]), float(s["electric_kwh"])
        except (KeyError, TypeError, ValueError):
            continue
        if all(math.isfinite(v) for v in (x, heat, el)) and heat > 0 and el > 0:
            points.append([x, heat / el, el])
    if not points:
        return {"intercept": None, "slope": None, "samples": 0, "temp_range_c": None}
    if max_weight_share is not None and len(points) >= 3:
        share = max(1.0 / len(points), min(1.0, float(max_weight_share)))
        lo, hi = 0.0, max(w for _, _, w in points)
        for _ in range(64):
            cap = (lo + hi) / 2.0
            if cap <= share * sum(min(w, cap) for _, _, w in points):
                lo = cap
            else:
                hi = cap
        points = [[x, y, min(w, lo)] for x, y, w in points]
    ws = sum(w for _, _, w in points)
    mx = sum(x * w for x, _, w in points) / ws
    my = sum(y * w for _, y, w in points) / ws
    var = sum(w * (x - mx) ** 2 for x, _, w in points)
    cov = sum(w * (x - mx) * (y - my) for x, y, w in points)
    slope = max(-max_abs_slope, min(max_abs_slope, cov / var if var > 1e-12 else 0.0))
    intercept = min(cop_max, max(cop_min, my - slope * mx))
    return {"intercept": intercept, "slope": slope, "samples": len(points),
            "temp_range_c": [min(p[0] for p in points), max(p[0] for p in points)],
            "observed_cop_range": [min(p[1] for p in points), max(p[1] for p in points)]}


def cop_curve(state: Mapping[str, Any], now: Optional[datetime] = None) -> Dict[str, Any]:
    now = now or datetime.now(timezone.utc)
    samples = []
    for b in (state.get("cop_bins") or {}).values():
        try:
            age_h = max(0.0, (now - datetime.fromisoformat(b["updated_at"])).total_seconds() / 3600.0)
        except (KeyError, TypeError, ValueError):
            age_h = 0.0
        decay = cop_decay(age_h)
        el, heat, hours = (float(b.get(f, 0.0)) * decay for f in ("electric_kwh", "heat_kwh", "hours"))
        if el <= 0 or heat <= 0 or hours < float(config.COP_MIN_HOURS_PER_BIN):
            continue
        samples.append({"outdoor_c": float(b.get("temp_energy_kwh", 0.0)) * decay / el,
                        "heat_kwh": heat, "electric_kwh": el})
    fit = fit_energy_weighted_cop(samples, cop_min=float(config.COP_MIN_VALUE), cop_max=float(config.COP_MAX_VALUE),
                                  max_weight_share=float(config.COP_MAX_BIN_WEIGHT_SHARE))
    if len(samples) < 2:
        return {"intercept": float(config.COP_START_INTERCEPT), "slope": float(config.COP_START_SLOPE),
                "samples": fit["samples"], "calibrated": False, "temp_range_c": fit["temp_range_c"]}
    fit["calibrated"] = True
    return fit


def cop_at(curve: Mapping[str, Any], outdoor: float) -> float:
    cop = float(curve["intercept"]) + float(curve["slope"]) * float(outdoor)
    return min(float(config.COP_MAX_VALUE), max(float(config.COP_MIN_VALUE), cop))


def dhw_standby_profiles(state: Mapping[str, Any], starts: Sequence[datetime]) -> Tuple[List[float], List[float], Dict[str, Any]]:
    days = state.get("daily_energy") or {}
    dhw_days = [d for _, d in sorted(days.items()) if float(d.get("dhw_coverage_h", 0.0)) >= 21.6][-7:]
    sb_days = [d for _, d in sorted(days.items()) if float(d.get("standby_coverage_h", 0.0)) >= 21.6][-7:]
    dhw_day = median([sum(d["dhw"]) for d in dhw_days]) if dhw_days else float(config.DHW_DEFAULT_DAILY_KWH)
    if dhw_days:
        shape = [sum(d["dhw"][h] for d in dhw_days) / len(dhw_days) for h in range(24)]
        total = sum(shape)
        shape = [v / total for v in shape] if total > 0 else [1.0 / 24.0] * 24
    else:
        shape = [0.0] * 24
        for h in range(8, 13):
            shape[h] = 1.0 / 5.0
    today = starts[0].date()
    consumed = sum(sum(d["dhw"]) for k, d in days.items() if k == today.isoformat())
    remaining = max(0.0, dhw_day - consumed)
    dhw = []
    for s in starts:
        v = dhw_day * shape[s.hour]
        if s.date() == today:
            v = min(v, remaining)
            remaining -= v
        dhw.append(max(0.0, v))
    sb = [sum(d["standby"]) / 24.0 for d in sb_days]
    sb_kw = sum(sb) / len(sb) if sb else float(config.STANDBY_DEFAULT_KW)
    return dhw, [sb_kw] * len(starts), {"dhw_learned_days": len(dhw_days), "dhw_daily_kwh": round(dhw_day, 3),
                                        "standby_learned_days": len(sb_days), "standby_kw": round(sb_kw, 4)}


# ---------------------------------------------------------------------------
# Heat demand: two-node model + controller C in closed loop
# ---------------------------------------------------------------------------
def simulate_heat(p: tn.TwoNodeParams, room: float, screed: float, ta: np.ndarray, gain: np.ndarray,
                  target: float, integral_kh: float = 0.0, bounds: tuple = (18.0, 35.0),
                  ff_offset: Optional[np.ndarray] = None, valve: Optional[Sequence[float]] = None,
                  target_shift: Optional[Sequence[float]] = None) -> np.ndarray:
    """Heat into the floor [kW] per 10-min step when controller C controls the house.

    Same control law as at runtime (feed-forward over 2 x screed time, PI with
    the integral frozen at its current value, outlet bounds); the heat follows
    the planning model ``eta * m_cp * (outlet - screed)``.
    ``ff_offset`` (0.91.0, K per step): added to the outdoor mean the feed-forward sees – the
    error of the forecast C would have had (forecast − real), so a replay does not know the
    weather better than the live controller did.
    ``valve`` (0.92.3): expected open share of the return valves per step; ``kv · share`` leaves
    the screed, and controller C delivers it on top (as at runtime).
    ``target_shift`` (0.95.5, K per step): the room-control shift of the reference target, so the
    baseline holds the same target as the storage plan (the last value holds beyond its end).
    """
    n = len(ta)
    sink = (np.zeros(n) if valve is None or float(getattr(p, "kv", 0.0) or 0.0) <= 0.0
            else float(p.kv) * np.asarray(list(valve)[:n] + [0.0] * max(0, n - len(valve)), dtype=float))
    cum_s = np.concatenate([[0.0], np.cumsum(sink)])
    n_ff = max(1, int(round(2 * float(config.CASCADE_SLAB_HOURS) / tn.STEP_H)))
    cum_ta = np.concatenate([[0.0], np.cumsum(ta)])
    cum_g = np.concatenate([[0.0], np.cumsum(gain)])
    lo, hi = float(bounds[0]), float(bounds[1])
    tgt = np.full(n, float(target))
    if target_shift is not None and len(target_shift):
        sh = [float(v) for v in list(target_shift)[:n]]
        tgt = tgt + np.asarray(sh + [sh[-1]] * (n - len(sh)))
    tr, ts = float(room), float(screed)
    heat = np.zeros(n)
    for k in range(n):
        j = min(n, k + n_ff)
        ta_ff = (cum_ta[j] - cum_ta[k]) / (j - k)
        if ff_offset is not None:
            ta_ff += float(ff_offset[k])
        g_ff = (cum_g[j] - cum_g[k]) / (j - k)
        st = {"i": integral_kh, "t": None}
        s_ff = (cum_s[j] - cum_s[k]) / (j - k)
        c = controller.cascade(p, st, 0.0, tr, float(tgt[k]), ts, ta_ff, g_ff, freeze=True, bounds=bounds, sink_ff=s_ff)
        outlet = float(np.clip(float(c["outlet_raw"]), lo, hi))
        power = float(tn.planned_power(p, outlet, ts))
        heat[k] = power
        tr, ts = tn.step(p, tr, ts, ta[k], gain[k], power - sink[k])
    return heat


def hour_starts(now: datetime, hours: int) -> List[datetime]:
    hour = now.astimezone(timezone.utc).replace(minute=0, second=0, microsecond=0)
    return [(hour + timedelta(hours=i)).astimezone(location.tz()) for i in range(max(0, int(hours)))]


def build(state: dict, now: datetime, *, p: Optional[tn.TwoNodeParams], room: Optional[float],
          screed: Optional[float], ta: Optional[np.ndarray], gain: Optional[np.ndarray],
          target: Optional[float], integral_kh: float, climate_mode: str,
          outdoor_hourly: Sequence[float],
          heat_plan_kw: Optional[Sequence[float]] = None,
          el_plan_kwh: Optional[Sequence[float]] = None,
          dhw_el_kwh: Optional[Sequence[float]] = None,
          valve: Optional[Sequence[float]] = None) -> Tuple[float, Dict[str, Any]]:
    """(state value, attributes) of the load-forecast sensor.

    ``heat_plan_kw`` (hourly blocks from now, storage_mode active) replaces the
    controller-C heat for the planned hours; C continues after the plan horizon.
    ``el_plan_kwh`` (same blocks, 0.22.0): the plan's own electricity – it includes the
    COP loss of a higher supply – is used for those hours instead of heat / COP line.
    ``dhw_el_kwh`` (hourly blocks from now, 0.33.0): the planned / running hot water charge replaces
    the learned DHW profile (planned hot water).
    """
    horizon = int(config.HEAT_FORECAST_HORIZON_HOURS)
    starts = hour_starts(now, horizon)
    elapsed = (now - starts[0].astimezone(timezone.utc)).total_seconds() / 3600.0
    remaining_first = max(0.0, 1.0 - elapsed)
    heat_th = [0.0] * horizon
    plan_el = [0.0] * horizon                 # electricity of the planned steps (when given)
    plan_heat = [0.0] * horizon               # ... and their heat (not divided by the COP line)
    heat_source = "none"
    if climate_mode == "heating" and all(v is not None for v in (p, room, screed, ta, gain, target)):
        heat = simulate_heat(p, room, screed, ta, gain, target, integral_kh,
                             (float(config.CLAMP_MIN_ABS), float(config.CLAMP_MAX_ABS)), valve=valve)
        heat_source = "two_node_controller_c"
        if heat_plan_kw:
            heat = np.array(heat, dtype=float)
            n_plan = min(len(heat), len(heat_plan_kw) * STEPS_PER_H)
            heat[:n_plan] = np.repeat(np.asarray(heat_plan_kw, dtype=float), STEPS_PER_H)[:n_plan]
            heat_source = "storage_plan"
        n_el = min(len(heat), len(el_plan_kwh) * STEPS_PER_H) if (heat_plan_kw and el_plan_kwh) else 0
        for k, kw in enumerate(heat):
            slot = int((elapsed + (k + 0.5) * tn.STEP_H) // 1.0)
            if 0 <= slot < horizon:
                heat_th[slot] += kw * tn.STEP_H
                if k < n_el:
                    plan_el[slot] += float(el_plan_kwh[k // STEPS_PER_H]) / STEPS_PER_H
                    plan_heat[slot] += kw * tn.STEP_H
    curve = cop_curve(state, now)
    outdoor = list(outdoor_hourly[:horizon]) + [outdoor_hourly[-1] if outdoor_hourly else 5.0] * horizon
    heat_el = [plan_el[i] + (h - plan_heat[i]) / cop_at(curve, outdoor[i]) for i, h in enumerate(heat_th)]
    dhw, standby, prof = dhw_standby_profiles(state, starts)
    if dhw_el_kwh is not None:                      # planned hot water: blocks [now+h, now+h+1) → clock hours
        dhw = [0.0] * horizon
        for h, v in enumerate(dhw_el_kwh):
            for slot, share in ((int(elapsed + h), 1.0 - (elapsed % 1.0)), (int(elapsed + h) + 1, elapsed % 1.0)):
                if 0 <= slot < horizon and share > 0:
                    dhw[slot] += float(v) * share
        prof["dhw_source"] = "plan"
    else:
        dhw[0] *= remaining_first
        prof["dhw_source"] = "profile"
    if not config.HEAT_FORECAST_INCLUDE_DHW:
        dhw = [0.0] * horizon
    standby[0] *= remaining_first
    measured = (state.get("hours") or {}).get(_hour_key(starts[0]), {}).get("el", 0.0)
    total = [heat_el[i] + dhw[i] + standby[i] for i in range(horizon)]
    total[0] += measured
    forecast = [{"start": s.isoformat(), "value": round(float(v), 4)} for s, v in zip(starts, total)]
    _record_accuracy(state, starts, total)
    attrs = {
        "forecast": forecast,
        "forecast_heat_th_kwh": [round(v, 4) for v in heat_th],
        "forecast_heat_el_kwh": [round(v, 4) for v in heat_el],
        "forecast_dhw_el_kwh": [round(v, 4) for v in dhw],
        "forecast_standby_el_kwh": [round(v, 4) for v in standby],
        "forecast_total_el_kwh": [round(v, 4) for v in total],
        "current_hour_measured_kwh": round(measured, 4),
        "current_hour_remaining_h": round(remaining_first, 3),
        "generated_at": now.astimezone(timezone.utc).isoformat(timespec="seconds"),
        "horizon_hours": horizon,
        "includes": ["heating", "dhw", "standby"] if config.HEAT_FORECAST_INCLUDE_DHW else ["heating", "standby"],
        "climate_mode_assumed": climate_mode,
        "heat_source": heat_source,
        "cop_curve": {k: (round(v, 4) if isinstance(v, float) else v) for k, v in curve.items()},
        "cop_calibrated": bool(curve.get("calibrated")),
        "cop_supply": cop_supply_fit(state, now),
        "electricity_source": "storage_plan" if any(plan_el) else "cop_line",
        **prof,
        "accuracy": accuracy(state),
        "producer": "floortwin",
    }
    return round(float(total[0]), 4), attrs


def _record_accuracy(state: dict, starts: Sequence[datetime], total: Sequence[float]) -> None:
    """Remember the forecast for the next hour once; compare finished hours."""
    preds = state.setdefault("predictions", {})
    if len(starts) > 1:
        preds.setdefault(_hour_key(starts[1]), round(float(total[1]), 4))
    for key in sorted(preds)[:-ACCURACY_KEEP - 2]:
        preds.pop(key, None)


def accuracy(state: Mapping[str, Any]) -> Dict[str, Any]:
    hours, preds = state.get("hours") or {}, state.get("predictions") or {}
    now_key = _hour_key(datetime.now(timezone.utc))
    errs = [hours[k]["el"] - v for k, v in preds.items()
            if k in hours and k < now_key and hours[k].get("cov_h", 0.0) >= 0.9]
    errs = errs[-ACCURACY_KEEP:]
    if not errs:
        return {"hours": 0}
    return {"hours": len(errs), "mae_kwh": round(float(np.mean(np.abs(errs))), 4),
            "bias_kwh": round(float(np.mean(errs)), 4)}
