"""Read-only views for the Verlauf and Wärmepumpe pages of the web dashboard (0.64.0).

* ``history`` – room, target, plan, supply and screed over a time range;
* ``freqlimit_view`` – what the compressor frequency limit did and learned;
* ``hp_view`` – the learned compressor power profile (``hpprofile``);
* ``defrost_view`` – the learned defrost cycles (``dfprofile``).

The views only read; since 0.70.0 the learn, adopt and reset actions live at the end.
"""

from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List

from .. import config, heatcorr, heatwindow
from ..freqlimit_texts import freqlimit_block
from . import live
from .data import _f, _parse_ts, recent_cycles
from ..i18n import t

LOGGER = logging.getLogger(__name__)

MAX_POINTS = 600
HISTORY_KEYS = ("room", "target", "plan_room", "setpoint", "outlet", "screed", "slab_target", "plan_screed",
                "outdoor", "heat", "hz", "cap_hz", "pv", "wind")


def clamp_hours(hours: Any, default: float = 24.0) -> float:
    try:
        h = float(hours)
    except (TypeError, ValueError):
        h = default
    return max(1.0, min(h, 168.0)) if h == h else default


def _history_row(r: Dict[str, Any]) -> Dict[str, Any]:
    m = r.get("meas") or {}
    c = r.get("C") or {}
    fl = r.get("freqlimit") or {}
    screed = (r.get("state") or {}).get("screed", c.get("screed"))
    plan_screed = c.get("plan_screed_end_of_hour")
    return {
        "room": _f(m.get("room")), "target": _f(r.get("target_eff", r.get("target"))),
        "plan_room": _f(c.get("plan_room_end_of_hour")),
        "setpoint": _f(r.get("published_outlet", c.get("outlet")), 1), "outlet": _f(m.get("outlet"), 1),
        "screed": _f(screed), "plan_screed": _f(plan_screed),
        "slab_target": None if plan_screed is not None else _f(c.get("slab_target")),   # as the old page
        "outdoor": _f(m.get("outdoor"), 1), "heat": _f(max(0.0, m.get("power_kw") or 0.0)),
        "hz": _f(fl.get("freq_now_hz"), 1), "cap_hz": _f(fl.get("hz"), 1),
        "dhw": bool(m.get("dhw")),
        "pv": _f(m.get("pv_kw")), "wind": _f(m.get("wind"), 1),        # 0.76.1
    }


def _bucket(rows: List[Dict[str, Any]], max_points: int) -> List[Dict[str, Any]]:
    """Means over equal-count buckets so that a week stays at ``max_points`` points."""
    if len(rows) <= max_points:
        return rows
    size = -(-len(rows) // max_points)
    out = []
    for i in range(0, len(rows), size):
        part = rows[i:i + size]
        row: Dict[str, Any] = {"t": part[len(part) // 2]["t"]}
        for k in HISTORY_KEYS:
            vals = [p[k] for p in part if p.get(k) is not None]
            row[k] = round(sum(vals) / len(vals), 2) if vals else None
        out.append(row)
    return out


def _with_now(rows: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """0.120.0: the cycles and the values of now as the last point."""
    p = live.point(rows)
    return rows + [p] if p else rows


def history(hours: float = 24.0, max_points: int = MAX_POINTS) -> Dict[str, Any]:
    """Room/target/plan and supply/screed series of the last ``hours`` (relative to the newest row).

    Plan values belong to the end of their hour, so they come as their own series shifted by +1 h
    (``plan`` rows), as in the old Verlauf page."""
    rows = []
    for r in _with_now(recent_cycles(clamp_hours(hours))):
        if _parse_ts(r.get("ts")) is None:
            continue
        rows.append(dict(t=r.get("ts"), **_history_row(r)))
    pts = _bucket(rows, max_points)
    plan = []
    for p in pts:
        if p.get("plan_room") is None and p.get("plan_screed") is None:
            continue
        t = _parse_ts(p["t"])
        plan.append({"t": (t + timedelta(hours=1)).isoformat(), "room": p.get("plan_room"),
                     "screed": p.get("plan_screed")})
    stats = _stats(rows)
    return {"available": bool(rows), "hours": clamp_hours(hours), "points": pts, "plan": plan, "stats": stats,
            "mode": getattr(config, "MODE", None)}


def _stats(rows: List[Dict[str, Any]]) -> Dict[str, Any]:
    room = [r["room"] for r in rows if r.get("room") is not None]
    dev = [abs(r["room"] - r["target"]) for r in rows if r.get("room") is not None and r.get("target") is not None]
    kwh = dhw_kwh = 0.0                                  # heating and hot water never summed (0.75.1)
    for a, b in zip(rows, rows[1:]):
        ta, tb = _parse_ts(a["t"]), _parse_ts(b["t"])
        dt = (tb - ta).total_seconds() / 3600.0 if ta and tb else 0.0
        if 0 < dt <= 0.5:                                # no energy across gaps in the log
            if a.get("dhw"):
                dhw_kwh += (a.get("heat") or 0.0) * dt
            else:
                kwh += (a.get("heat") or 0.0) * dt
    return {"room_min": _f(min(room)) if room else None, "room_max": _f(max(room)) if room else None,
            "room_mean": _f(sum(room) / len(room)) if room else None,
            "dev_mean": _f(sum(dev) / len(dev)) if dev else None, "heat_kwh": _f(kwh, 1),
            "heat_dhw_kwh": _f(dhw_kwh, 1)}


# ---------------------------------------------------------------------------
# Frequency limit
# ---------------------------------------------------------------------------
def freqlimit_series(hours: float = 24.0) -> List[Dict[str, Any]]:
    """Per cycle: cap, real frequency, heat and icing (same masking as the old page)."""
    out = []
    for r in _with_now(recent_cycles(clamp_hours(hours))):
        fl = r.get("freqlimit") or {}
        if not fl:
            continue
        live = fl.get("status") in ("limiting", "shadow")          # not during a defrost / hot water
        delivered = fl.get("delivered_kw")
        out.append({
            "t": r.get("ts"), "hz": _f(fl.get("hz"), 1), "freq": _f(fl.get("freq_now_hz"), 1),
            "status": fl.get("status"), "wanted": _f(fl.get("wanted_kw")),
            "predicted": _f(fl.get("predicted_kw")) if live else None,
            "delivered": _f(delivered) if live and delivered is not None and delivered >= 0 else None,
            "gap": _f(fl.get("gap_k")) if live else None, "gap_ref": _f(fl.get("gap_ref_k")) if live else None,
            "trim": _f(fl.get("trim_kw")), "window": bool(fl.get("window")),
            "plan_hz": ((r.get("storage") or {}).get("freq_hz") or [None])[0],   # 0.72.0
        })
    return out


WINDOWS_MIN = 12            # windows on the chart, also from before its range


def windows_view(fst: Dict[str, Any], since=None) -> List[Dict[str, Any]]:
    """The heating windows (0.115.0): heat over (+) or under (−) the plan at the end, length, frequency.  Since
    0.118.0 also those that hot water or a pause ended, and the running one (``ended_by`` None).
    ``parts`` (0.122.0): ``[frequency, minutes]`` in order; ``mean``: older window, only its mean is known."""
    rows = heatwindow.windows(fst)
    t0 = since.timestamp() if since is not None else 0.0
    n = max(WINDOWS_MIN, sum(1 for w in rows if float(w["end"]) >= t0))
    now = heatwindow.running(fst)
    return [{"t": datetime.fromtimestamp(float(w["end"]), tz=timezone.utc).isoformat(timespec="minutes"),
             "ended_by": w.get("ended_by"), "over": _f(-float(w["miss_kwh"])), "carry": _f(-float(w["carry_kwh"])), "minutes": _f(w["minutes"], 0),
             "runon": _f(w.get("runon_kwh")), "runon_min": w.get("runon_min"),
             "expected": w.get("expected_min"), "hz": _f(w["hz"], 0), "temp": _f(w["temp"], 1), "changes": w["changes"],
             "used": bool(w.get("used")), "loose": _f(w.get("loose_min"), 0),
             "parts": w.get("parts") or [[_f(w["hz"], 0), _f(w["minutes"], 0)]], "mean": bool(not w.get("parts") and w["changes"])} for w in rows[-n:] + ([now] if now else [])]


def freqlimit_view(hours: float = 24.0) -> Dict[str, Any]:
    enabled = bool(getattr(config, "HP_FREQ_LIMIT_ENABLED", False) and config.HP_COMPRESSOR_FREQUENCY_ENTITY)
    if not enabled:
        return {"enabled": False}
    from .. import floorline, freqlimit
    from .. import state as state_store
    try:
        fst = (state_store.load() or {}).get("freqlimit") or {}
    except Exception:                                            # noqa: BLE001 – a broken state file
        LOGGER.warning("freqlimit state unreadable", exc_info=True)
        fst = {}
    fst = live.window_state(fst)
    row = live.row() or {}
    series = freqlimit_series(hours)
    t0 = _parse_ts(series[0]["t"]) if series else None
    checks = []
    for e in fst.get("log") or []:
        if not isinstance(e, dict) or e.get("kind") != "heat":
            continue
        if t0 is not None and e.get("at") is not None and float(e["at"]) < t0.timestamp():
            continue
        checks.append({"predicted": _f(e.get("predicted_kw")), "measured": _f(e.get("measured_kw")),
                       "changed": bool(e.get("changed")), "freq_hz": e.get("freq_hz"), "temp_c": _f(e.get("temp_c"), 1)})
    ice = fst.get("ice") or {}
    samples = [{"gap": _f(s[1]), "loss_pct": _f(s[2] * 100.0, 1)} for s in ice.get("samples") or []
               if isinstance(s, (list, tuple)) and len(s) >= 3]
    floors = freqlimit.learned_floors(fst)
    line = floorline.points() if floorline.enabled() else []
    heat_all = [e for e in fst.get("log") or [] if isinstance(e, dict) and e.get("kind") == "heat"]
    return {
        "enabled": True, "series": series, "checks": checks, "ice_samples": samples,
        "ice_slope_pct": _f(freqlimit.ice_slope(fst) * 100.0, 1), "ice_learned": "a" in ice,
        "checks_total": len(heat_all), "checks_changed": sum(1 for e in heat_all if e.get("changed")),
        "offset": [{k: _f(v) for k, v in r.items()} for r in heatcorr.per_temperature(fst)],   # 0.118.0: with the error left
        "offset_by_hz": heatcorr.enabled(), "offset_ok_kw": heatcorr.OK_KW,
        "floor": [{"temp_c": _f(c, 0), "hz": _f(hz, 1)} for c, hz, _ in line] if line else
                 [{"temp_c": int(k), "hz": _f(floors[k], 1)} for k in sorted(floors, key=int)],
        "floor_auto": bool(line), "floor_from_c": floorline.crossing(float(freqlimit.min_hz())) if line else None,
        "floor_line": [[_f(t, 1), _f(hz, 1)] for t, hz in freqlimit.floor_line(fst)],
        "min_hz": freqlimit.min_hz(), "low_min_hz": freqlimit.low_min_hz(),
        "low_zone_above_c": _f(getattr(config, "HP_FREQ_LIMIT_LOW_ZONE_ABOVE_C", None), 1),
        "status": fst.get("last_status"), "windows": windows_view(fst, t0),       # 0.115.0
        "window_sensors": heatwindow.measured(),
        "budget_kwh": heatwindow.budget_kwh(),
        # 0.71.0: the paragraphs of the old status page (cap, icing, minute loop, comparison, floor)
        "now": freqlimit_block(row.get("freqlimit") or {}),
    }


# ---------------------------------------------------------------------------
# Compressor profile
# ---------------------------------------------------------------------------
def hp_view() -> Dict[str, Any]:
    if not config.HP_COMPRESSOR_FREQUENCY_ENTITY:
        return {"configured": False}
    from .. import hpprofile
    try:
        st = hpprofile.load()
        s = hpprofile.summary(st)
    except Exception:                                            # noqa: BLE001
        LOGGER.warning("compressor profile unreadable", exc_info=True)
        return {"configured": True, "available": False}
    res, kd = s["fit"], s["kind"]
    out: Dict[str, Any] = {
        "configured": True, "available": bool(s["minutes"]),
        "source": "brine" if config.HP_SOURCE_TEMPERATURE_ENTITY else "outdoor",
        "kind": kd.get("kind"), "minutes": s["minutes"], "bins": res.get("bins", 0),
        "calibrated": bool(res.get("calibrated")), "uses_temperature": bool(res.get("uses_temperature")),
        "coef": res.get("coef"), "rmse_kw": res.get("rmse_kw"), "temp_range_k": res.get("temp_range_k"),
        "need": {"bins": hpprofile.MIN_BINS, "bin_minutes": hpprofile.MIN_BIN_MINUTES,
                 "freq_range_hz": hpprofile.MIN_FREQ_RANGE_HZ, "temp_range_k": hpprofile.MIN_TEMP_RANGE_K},
        "updated_at": s.get("updated_at"), "freq_reset_at": st.get("freq_reset_at"),
    }
    out["points"] = [{"f": _f(r["freq_hz"], 1), "t": _f(r["temp_c"], 1), "kw": _f(r["heat_kw"], 3),
                      "minutes": _f(r["minutes"], 0)} for r in hpprofile.bin_means(st)]
    curves = []
    if res.get("coef") and res.get("freq_max_hz") is not None:
        lo, hi = res["freq_min_hz"], res["freq_max_hz"]
        grid = [lo + k * (hi - lo) / 20.0 for k in range(21)]
        temps = hpprofile.REPORT_TEMPS if res.get("uses_temperature") else (None,)
        for t in temps:
            curves.append({"temp_c": t, "points": [[_f(f, 1), _f(hpprofile.heat_kw(res, f, t or 0.0), 3)] for f in grid]})
    out["curves"] = curves
    hist = []
    for tk, h in sorted((st.get("hist") or {}).items(), key=lambda kv: float(kv[0])):
        hist.append({"temp_c": _f(float(tk) + hpprofile.TEMP_BIN_K / 2.0, 1),
                     "bins": [[int(k), _f(v, 0)] for k, v in sorted(h.items(), key=lambda kv: int(kv[0]))]})
    out["hist"] = hist
    pt = s["per_temp"]
    lim = net = None
    if pt:
        try:
            lim = hpprofile.heat_limits([r["temp_c"] for r in pt], st)
            from .. import dfprofile
            if lim and dfprofile.calibrated():
                net = dfprofile.net_limits([r["temp_c"] for r in pt], [None] * len(pt), lim)["max_kw"]
        except Exception:                                        # noqa: BLE001
            LOGGER.warning("heat limits failed", exc_info=True)
    out["f_high_hz"] = lim.get("f_high_hz") if lim else None
    out["per_temp"] = [dict(r, plan_max_gross_kw=lim["max_kw"][i] if lim else None,
                            plan_max_net_kw=net[i] if net else None) for i, r in enumerate(pt)]
    row = live.row() or {}
    ta = (row.get("meas") or {}).get("outdoor")
    hint = hpprofile.min_heat_hint(s, ta) if res.get("calibrated") else None
    out["min_heat"] = {"outdoor": _f(ta, 1), "hint_kw": _f(hint), "current_kw": _f(config.HP_MIN_HEAT_KW),
                       "from_profile": bool(getattr(config, "STORAGE_HEAT_LIMITS_FROM_PROFILE", False))}
    return out


# ---------------------------------------------------------------------------
# Defrost profile
# ---------------------------------------------------------------------------
def defrost_view() -> Dict[str, Any]:
    if not config.HP_COMPRESSOR_FREQUENCY_ENTITY:
        return {"configured": False}
    if config.HP_SOURCE_TEMPERATURE_ENTITY:
        return {"configured": True, "ground": True}
    from .. import dfprofile
    try:
        s = dfprofile.summary()
    except Exception:                                            # noqa: BLE001
        LOGGER.warning("defrost profile unreadable", exc_info=True)
        return {"configured": True, "ground": False, "available": False}
    row = live.row() or {}
    return {"configured": True, "ground": False, "available": bool(s["rows"]), "cycles": s["cycles"],
            "calibrated": bool(s["calibrated"]), "thresholds": s["thresholds"], "rows": s["rows"],
            "live": row.get("defrost_live") or None, "updated_at": s.get("updated_at"),
            "net_heat_in_plan": bool(getattr(config, "STORAGE_DEFROST_NET_HEAT", False))}



# ---------------------------------------------------------------------------
# 0.70.0: learn, adopt and reset (the old Wärmepumpe buttons)
# ---------------------------------------------------------------------------
def _de(v: Any) -> str:
    from ..i18n import dec
    return dec(f"{float(v):g}")


def _learn_hp() -> tuple:
    from .. import hpprofile
    from ..ha import create_ha_client
    info = hpprofile.update(create_ha_client())
    if info.get("status") == "skipped":
        return False, str(info.get("reason") or t("übersprungen"))
    return (info.get("status") == "ok",
            t("{n} stationäre Minuten neu gelernt ({days} Tage abgefragt).", n=info.get("steady_minutes_added", 0),
              days=info.get("chunks", 0)))


def _learn_defrost() -> tuple:
    from .. import dfprofile
    from ..ha import create_ha_client
    info = dfprofile.update(create_ha_client())
    if info.get("status") == "skipped":
        return False, str(info.get("reason") or t("übersprungen"))
    return (info.get("status") == "ok",
            t("{n} Abtauzyklen neu gelernt ({days} Tage abgefragt).", n=info.get("cycles_added", 0),
              days=info.get("chunks", 0)))


def learn_hp() -> Dict[str, Any]:
    from . import jobs
    if not config.HP_COMPRESSOR_FREQUENCY_ENTITY:
        return {"ok": False, "message": t("hp_compressor_frequency_entity ist nicht gesetzt.")}
    return jobs.start("hp_learn", _learn_hp, t("Lese den Verlauf aus Home Assistant – das dauert etwas."))


def learn_defrost() -> Dict[str, Any]:
    from . import jobs
    if not config.HP_COMPRESSOR_FREQUENCY_ENTITY or config.HP_SOURCE_TEMPERATURE_ENTITY:
        return {"ok": False, "message": t("Abtauprofil nur bei Luft-Wärmepumpen mit Verdichterfrequenz.")}
    return jobs.start("defrost_learn", _learn_defrost, t("Lese den Verlauf aus Home Assistant – das dauert etwas."))


def apply_min_heat() -> Dict[str, Any]:
    """The old "hp_min_heat_kw = … übernehmen": the value is computed here, never taken from the request."""
    from .. import supervisor
    v = hp_view()
    hint = (v.get("min_heat") or {}).get("hint_kw")
    if hint is None:
        return {"ok": False, "message": t("Noch kein Vorschlag – das Profil ist nicht kalibriert oder die "
                                          "Außentemperatur fehlt.")}
    value = round(float(hint), 1)
    ok, msg = supervisor.save_options({"hp_min_heat_kw": value})
    if ok:
        config.load()
        msg = t("hp_min_heat_kw = {v} kW übernommen. {msg}", v=_de(value), msg=msg)
    return {"ok": bool(ok), "message": msg}


def reset_frequencies() -> Dict[str, Any]:
    from .. import hpprofile
    if not config.HP_COMPRESSOR_FREQUENCY_ENTITY:
        return {"ok": False, "message": t("hp_compressor_frequency_entity ist nicht gesetzt.")}
    hpprofile.reset_frequencies()
    return {"ok": True, "message": t("Frequenzverteilung zurückgesetzt – sie wird ab jetzt neu gelernt.")}
