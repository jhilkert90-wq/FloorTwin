"""Read-only data for the web dashboard: condensed views of the cycle log.

Everything here reads the log (``floortwin_log.jsonl`` in the data folder) and returns
JSON-ready dicts; nothing writes.  The log can be large, so it is read from the end.
"""

from __future__ import annotations

import json
import logging
import os
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional

from .. import config, outputs
from ..i18n import N_, t

LOGGER = logging.getLogger(__name__)

LOG_FILE = "floortwin_log.jsonl"
CHUNK = 256_000


def log_path() -> str:
    return os.path.join(str(config.DATA_DIR), LOG_FILE)


def _parse_ts(value: Any) -> Optional[datetime]:
    try:
        t = datetime.fromisoformat(str(value))
    except (TypeError, ValueError):
        return None
    return t if t.tzinfo else t.replace(tzinfo=timezone.utc)


def _tail_lines(path: str, stop):
    """Cycle rows of ``path`` from the end, then of its rotated part ``path.1`` (0.77.1: the log is
    renamed at 20 MB and the views started at the rotation); ``stop(row)`` True ends the read (that
    row excluded)."""
    for p in (path, path + ".1"):
        stopped = yield from _tail_one(p, stop)
        if stopped:
            return


def _tail_one(path: str, stop):
    """Rows of one file from the end; returns True when ``stop`` ended the read."""
    try:
        fh = open(path, "rb")
    except OSError:
        return False
    with fh:
        fh.seek(0, 2)
        pos = fh.tell()
        rest = b""
        while pos > 0:
            step = min(CHUNK, pos)
            pos -= step
            fh.seek(pos)
            buf = fh.read(step) + rest
            lines = buf.split(b"\n")
            rest = lines[0] if pos > 0 else b""
            for raw in reversed(lines[1:] if pos > 0 else lines):
                try:
                    row = json.loads(raw.decode("utf-8", "ignore"))
                except ValueError:
                    continue
                if not isinstance(row, dict) or row.get("type") != "cycle":
                    continue
                if stop(row):
                    return True
                yield row
    return False


def last_cycle(need: str = "") -> Optional[Dict[str, Any]]:
    """Newest cycle row; with ``need`` the newest one whose ``need`` block has a plan (``heat_kw``)."""
    for row in _tail_lines(log_path(), lambda r: False):
        if not need or (row.get(need) or {}).get("heat_kw"):
            return row
    return None


def last_cycle_with(pred, max_rows: int = 600) -> Optional[Dict[str, Any]]:
    """0.73.0: newest cycle row (of the last ``max_rows``) for which ``pred(row)`` is true."""
    n = 0
    for row in _tail_lines(log_path(), lambda r: False):
        if pred(row):
            return row
        n += 1
        if n >= max_rows:
            return None
    return None


def _has_controller(row: Dict[str, Any]) -> bool:
    return (row.get("C") or {}).get("slab_target") is not None and row.get("target_eff") is not None


def current() -> tuple:
    """0.73.0: the newest cycle and, while it lacks controller C's values (a lock returns before C),
    the newest cycle that has them (without its storage plan, once that no longer says what comes)."""
    row = last_cycle()
    prev = None
    if row is not None and not _has_controller(row):
        prev = last_cycle_with(_has_controller)
        if prev and prev.get("storage") and newest_plan() is None:                       # 0.134.0
            prev = {k: v for k, v in prev.items() if k != "storage"}
    return row, prev


FORECAST_MAX_AGE_S = 3600.0                         # an older plan or forecast no longer says what comes
CURVE_SOURCES = ("room_missing", "fallback")        # the heating curve heats and nothing is planned (cycle.py)
NO_FORECAST = {outputs.STATE_OFF: N_("Die Heizung ist aus, deshalb gibt es keine Vorschau."),
               outputs.STATE_COOLING_INACTIVE: N_("Im Kühlbetrieb gibt es keine Vorschau."),
               outputs.STATE_COOLING: N_("Im Kühlbetrieb gibt es keine Vorschau."),
               outputs.STATE_MISSING_SENSORS: N_("Ein Fühler fehlt, deshalb gibt es keine Vorschau."),
               "curve": N_("Gerade gilt die gelernte Heizkurve, deshalb gibt es keine Vorschau.")}


def _by_curve(row: Dict[str, Any]) -> bool:
    return (row.get("C") or {}).get("source") in CURVE_SOURCES


def nothing_planned(row: Dict[str, Any]) -> bool:
    """0.134.0: this cycle ends every plan and forecast before it: the heating curve heats (room temperature missing,
    observer not ready), the heating is off or cools.  Hot water, a defrost or an error end nothing."""
    return _by_curve(row) or row.get("status") in (outputs.STATE_OFF, outputs.STATE_COOLING_INACTIVE, outputs.STATE_COOLING)


def newest_plan(rows: Optional[List[Dict[str, Any]]] = None) -> Optional[Dict[str, Any]]:
    """The newest cycle (of ``rows``, oldest first, or of the log) whose storage plan still says what comes, or None."""
    newest = None
    for row in reversed(rows) if rows else _tail_lines(log_path(), lambda r: False):
        at = _parse_ts(row.get("ts"))
        newest = newest or at
        if nothing_planned(row) or (at and newest and (newest - at).total_seconds() > FORECAST_MAX_AGE_S):
            return None
        if (row.get("storage") or {}).get("heat_kw"):
            return row
    return None


def no_forecast_text(rows: List[Dict[str, Any]]) -> Optional[str]:
    """Why nothing is planned, in a sentence; None when the rows do not tell."""
    for row in reversed(rows[-12:]):
        key = "curve" if _by_curve(row) else row.get("status")
        if key in NO_FORECAST:
            return t(NO_FORECAST[key])
        if (row.get("C") or {}).get("source"):
            return None
    return None


def hp_state(row: Dict[str, Any]) -> str:
    """0.73.0: what the heat pump does now – defrost / dhw / running / off."""
    m = row.get("meas") or {}
    fl = row.get("freqlimit") or {}
    blk = row.get("blocking") or []
    blk = blk if isinstance(blk, list) else [blk]
    heat, hz = m.get("power_kw"), fl.get("freq_now_hz")
    from ..hpprofile import DEFROST_NEG_KW, RUNNING_HZ
    live = row.get("live") or {}
    hz = live.get("hz") if hz is None else hz
    if live.get("defrost") is not None:              # 0.120.0: the sensor now, not what the cycle held
        if live["defrost"] or (heat is not None and float(heat) < DEFROST_NEG_KW and (hz or 0) > RUNNING_HZ):
            return "defrost"
    elif (config.DEFROST_STATUS_ENTITY and config.DEFROST_STATUS_ENTITY in blk) \
            or (fl.get("status") == "held" and fl.get("reason") == "defrost") \
            or (row.get("blocking_setpoint") or {}).get("phase") in ("hold_defrost", "defrost_resume") \
            or (heat is not None and float(heat) < DEFROST_NEG_KW and (hz or 0) > RUNNING_HZ):
        return "defrost"
    if m.get("dhw") or (config.DHW_STATUS_ENTITY and config.DHW_STATUS_ENTITY in blk):
        return "dhw"
    if (heat is not None and float(heat) > 0.1) or (hz or 0) > RUNNING_HZ:
        return "running"
    return "off"


def cop_context(row: Optional[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    """0.73.0: the plan's COP this hour and the defrost profile's breakdown at its conditions."""
    plan_row = row if (row or {}).get("storage", {}).get("heat_kw") else newest_plan()
    sto = (plan_row or {}).get("storage") or {}
    cops = sto.get("cop") or []
    if not cops or cops[0] is None:
        return None
    t = (sto.get("outdoor") or [None])[0]
    rh = (sto.get("humidity") or [None])[0]
    hz = (plan_hz(sto) or [None])[0] if plan_row else None
    if not hz and row and hp_state(row) == "running":          # never the defrost's own frequency
        hz = (row.get("freqlimit") or {}).get("freq_now_hz") or None
    br = None
    try:
        from .. import dfprofile
        if dfprofile.configured() and t is not None and hz:
            br = dfprofile.cop_breakdown(float(hz), float(t), rh)
    except Exception:
        LOGGER.warning("COP breakdown failed", exc_info=True)
    return {"plan_cop": round(float(cops[0]), 2), "outdoor": t, "hz": hz, "br": br}


def recent_cycles(hours: float, now: Optional[datetime] = None) -> List[Dict[str, Any]]:
    """Cycle rows of the last ``hours`` (relative to the newest row), oldest first."""
    rows: List[Dict[str, Any]] = []
    newest: List[datetime] = []

    def stop(row):
        t = _parse_ts(row.get("ts"))
        if t is None:
            return False
        if not newest:
            newest.append(now or t)
        return t < newest[0] - timedelta(hours=hours)

    for row in _tail_lines(log_path(), stop):
        rows.append(row)
    rows.reverse()
    return rows


def _f(v: Any, digits: int = 2) -> Optional[float]:
    try:
        x = float(v)
    except (TypeError, ValueError):
        return None
    return None if x != x else round(x, digits)


def now_view(row: Optional[Dict[str, Any]], prev: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """The newest cycle condensed for the overview cards.  ``prev`` (0.73.0): the newest cycle with
    controller C's values, used for screed, slab target, target and GM while a lock hides them."""
    if not row:
        return {"available": False}
    out = _now_view(row)
    live = row.get("live") or {}                      # 0.120.0: measured now (web/live.py)
    out["live_ts"] = live.get("ts")
    for k, d in (("hz", None), ("gm", 0), ("gm_start", 0)):
        if out.get(k) is None and live.get(k) is not None:
            out[k] = live[k] if d is None else _f(live[k], d)
    out["hp_state"] = hp_state(row)
    stale: List[str] = []
    if out["screed"] is None:
        out["screed"] = _f(((row.get("state") or {}).get("screed")), 1)
    if prev is not None:
        pv = _now_view(prev)
        for k in ("screed", "slab_target", "target", "gm", "gm_start", "gm_target"):
            if out.get(k) is None and pv.get(k) is not None:
                out[k] = pv[k]
                stale.append(k)
        for k in ("target_set", "cop", "savings_eur", "plan_cost_eur", "baseline_cost_eur", "plan_status",
                  "fire_heat_kwh", "fire_el_kwh", "fire_saving_eur",
                  "curve_heat_kwh", "curve_valve_kwh", "curve_el_kwh", "curve_cost_eur", "savings_vs_curve_eur", "unexplained_kwh",
                  "stored_diff_kwh", "stored_diff_eur"):  # the plan
            if out.get(k) is None and pv.get(k) is not None:
                out[k] = pv[k]
    if stale:
        out["stale"] = stale
        out["stale_from"] = prev.get("ts")
    return out


def _now_view(row: Dict[str, Any]) -> Dict[str, Any]:
    m = row.get("meas") or {}
    c = row.get("C") or {}
    hp = c.get("hp") or {}
    fl = row.get("freqlimit") or {}
    sto = row.get("storage") or {}
    dhw = row.get("dhw") or {}
    cop = sto.get("cop") or []
    pause = plan_pauses(sto)
    return {
        "available": True,
        "ts": row.get("ts"),
        "mode": row.get("mode"),
        "status": row.get("status"),
        "sent": bool(row.get("sent")),
        "blocking": row.get("blocking"),
        "source": c.get("source"),
        "controls": "C" if c_in_charge(row) else "storage",      # 0.125.0
        "room": _f(m.get("room")),
        "target": _f(row.get("target_eff")),
        "target_set": _f(row.get("target")),       # 0.95.2: the set target before the room shift
        "screed": _f(c.get("screed"), 1),
        "slab_target": _f(c.get("slab_target"), 1),
        "outlet": _f(m.get("outlet"), 1),
        "inlet": _f(m.get("inlet"), 1),
        "setpoint": _f(row.get("published_outlet"), 1),
        "heat_kw": _f(m.get("power_kw"), 3),
        "outdoor": _f(m.get("outdoor"), 1),
        "pv_kw": _f(m.get("pv_kw")),
        "sun_heat_kw": sun_heat(row),
        "dhw_running": bool(m.get("dhw")),
        "hz": fl.get("freq_now_hz"),
        "cap_hz": fl.get("hz"),
        "freq_mode": fl.get("mode"),
        "gm": _f(hp.get("gm_now"), 0),
        "gm_target": _f(hp.get("gm_target"), 0),
        "gm_start": _f(hp.get("gm_start"), 0),
        "gm_push_k": _f(hp.get("gm_push_k")),
        "hp_phase": hp.get("phase"),
        "demand_kw": _f(hp.get("demand_kw")),
        "plan_kw": _f(c.get("plan_net_kw"), 3),
        "dist_kw": _f(c.get("dist_kw")),
        "defrost_today": (hp.get("defrost_today") or {}).get("count"),
        "cop": _f(cop[0]) if cop else None,
        "plan_status": sto.get("status"),
        "savings_eur": _f(sto.get("savings_eur")),
        "plan_cost_eur": _f(sto.get("plan_cost_eur")),
        "baseline_cost_eur": _f(sto.get("baseline_cost_eur")),
        "stored_diff_kwh": _f(sto.get("stored_diff_kwh")),     # 0.106.2: contained in savings_eur
        "stored_diff_eur": _f(sto.get("stored_diff_eur")),
        "plan_hours": min(24, len(sto.get("heat_kw") or [])) or None,    # 0.106.2: what the costs cover
        **{k: _f(v) for k, v in fire_saving(sto).items()},     # 0.73.1
        **{k: _f(v) for k, v in curve_cost(sto, row.get("target")).items()},   # 0.75.0
        "pause": pause,
        "dhw_status": dhw.get("status"),
        "dhw_reason": dhw.get("reason"),
        "dhw_temp": _f(dhw.get("top_temp"), 1),
        "dhw_charges": dhw.get("charges_today"),
        "dhw_planned_start": dhw.get("planned_start"),
        "dhw_duration_h": _f(dhw.get("duration_h")),
        "dhw_source": dhw.get("source"),
        "airing": bool((row.get("observer") or {}).get("airing")),
        "fire": fire_view(row),
        "steps": list(c.get("steps") or []),
    }


def sun_heat(row: Dict[str, Any]) -> Optional[float]:
    """Heat of the sun in the room [kW] as the control counts it: the PV power (without PV the estimated sun) with the
    learned factors and the sun protection, at the time of the values.  Nothing else of the room's gains is in it."""
    m = row.get("meas") or {}
    try:
        from .. import model as tn
        from .. import solar
        from ..observer import active_params, logged_sun_kw
        sun = logged_sun_kw(m)
        if sun is None:
            return None
        p, _ = active_params()
        at = datetime.fromisoformat(str((row.get("live") or {}).get("ts") or row.get("ts"))).timestamp()
        kw = tn.gains_kw(p, sun, m.get("sun") or 0.0, afternoon_share=tn.afternoon(at), season=solar.season(at)) - p.q0
        return _f(max(0.0, float(kw)))
    except Exception:                                            # noqa: BLE001 - display only
        LOGGER.debug("Sun heat failed", exc_info=True)
        return None


def fire_view(row: Dict[str, Any]) -> Dict[str, Any]:
    """The fireplace now (0.63.2): from ``row["fire"]`` (``fireplace.summary``) or the bare temperature."""
    f = dict((row or {}).get("fire") or {})
    temp = f.get("temp", ((row or {}).get("meas") or {}).get("fire_temp"))
    if temp is None and not f:
        return {"configured": False}
    kw = _f(f.get("kw")) or 0.0
    return {"configured": True, "burning": bool(f.get("burning")), "temp": _f(temp, 0), "kw": kw,
            "age_h": _f(f.get("age_h"), 1), "remaining_kwh": _f(f.get("remaining_kwh"), 1),
            "remaining_h": _f(f.get("remaining_h"), 1), "active": bool(f.get("burning")) or kw > 0.05,
            **({"held": True, "held_since": f.get("held_since"), "last_temp": _f(f.get("last_temp"), 0)}
               if f.get("held") else {})}                # 0.74.1: sensor unavailable, estimated


def plan_pauses(sto: Dict[str, Any], start_ts: Optional[str] = None) -> List[Dict[str, int]]:
    """Runs of planned hours with no heat, as hour offsets ``{"from": h0, "to": h1}``."""
    heat = sto.get("heat_kw") or []
    out: List[Dict[str, int]] = []
    h0 = None
    for h, v in enumerate(heat):
        off = (v or 0.0) < 0.05
        if off and h0 is None:
            h0 = h
        if not off and h0 is not None:
            out.append({"from": h0, "to": h})
            h0 = None
    if h0 is not None:
        out.append({"from": h0, "to": len(heat)})
    return out


def c_in_charge(row: Optional[Dict[str, Any]]) -> bool:
    """0.125.0: controller C heats, not the storage plan: chosen, or because there is no valid plan.  A cycle
    that says neither (hot water, defrost) goes by the option."""
    source = ((row or {}).get("C") or {}).get("source")
    return source == "C" if source in ("C", "storage") else str(config.STORAGE_MODE) != "active"


def c_forecast(rows: List[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    """The newest cycle row with controller C's forecast while it is in charge, None if there is no fresh one."""
    if not rows or not c_in_charge(rows[-1]):
        return None
    newest = _parse_ts(rows[-1].get("ts"))
    for r in reversed(rows[-12:]):
        if nothing_planned(r):                           # 0.134.0
            return None
        if (r.get("c_forecast") or {}).get("heat_kw"):
            at = _parse_ts(r.get("ts"))
            return r if at and newest and (newest - at).total_seconds() <= FORECAST_MAX_AGE_S else None
    return None


def decided_charge(newest: Optional[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    """The hot-water charge FloorTwin decided on (0.140.1), whoever heats: ``start``, ``end`` (datetimes), ``kw``."""
    d = (newest or {}).get("dhw") or {}
    a = _parse_ts(newest.get("ts")) if d.get("status") in ("running", "go") else _parse_ts(d.get("planned_start")) \
        if d.get("status") == "planned" and d.get("planned_start") else None
    if a is None:
        return None
    hours = float(d.get("duration_h") or 1.0)
    return {"start": a, "end": a + timedelta(hours=hours), "kw": float(d.get("heat_kwh") or 0.0) / hours}


def _with_charge(plan: List[Dict[str, Any]], charge: Optional[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """The hours with the decided hot-water charge instead of the one of the storage plan, which only compares."""
    for q in plan:
        at, occ = _parse_ts(q.get("t")), 0.0
        if charge and at:
            occ = max(0.0, (min(at + timedelta(hours=1), charge["end"]) - max(at, charge["start"])).total_seconds() / 3600.0)
        q.update(dhw_occ=_f(occ, 3), dhw=_f(occ * charge["kw"]) if occ else 0.0,
                 rate=_f(freqlimit_rate(q["heat"], occ)) if occ and (q.get("heat") or 0.0) >= 0.05 else None)
    return plan


def _with_controller_c(plan: List[Dict[str, Any]], row: Dict[str, Any],
                       charge: Optional[Dict[str, Any]] = None) -> List[Dict[str, Any]]:
    """The hours as controller C will heat them; the storage plan stays as the line to compare with (``base``)."""
    cf, start = row["c_forecast"], _parse_ts(row.get("ts"))
    hours = _with_charge([{"t": (start + timedelta(hours=h)).isoformat(), "heat": q} for h, q in enumerate(cf["heat_kw"])], charge)
    hz = plan_hz({"heat_kw": cf["heat_kw"], "outdoor": cf.get("outdoor"), "dhw_occ": [q["dhw_occ"] for q in hours]})
    known = {_parse_ts(q["t"]).replace(second=0): q for q in plan if q.get("t")}
    out = []
    for h, heat in enumerate(cf["heat_kw"]):
        at = start + timedelta(hours=h)
        near = [t for t in known if abs((t - at).total_seconds()) <= 1800.0]
        q = known[min(near, key=lambda t: abs((t - at).total_seconds()))] if near else {}

        def col(key, h=h):
            v = cf.get(key) or []
            return _f(v[h]) if h < len(v) else None
        out.append(dict(q, t=at.isoformat(), target=col("target"), heat=_f(heat), room=col("room_end_of_hour"),
                        screed=col("screed_end_of_hour"), supply=col("supply"), outdoor=_f(col("outdoor"), 1),
                        base=q.get("heat"), base_room=q.get("room"),
                        dhw=hours[h]["dhw"], dhw_occ=hours[h]["dhw_occ"], rate=hours[h]["rate"], hz=hz[h] if h < len(hz) else None))
    return out


def timeline(hours: float = 24.0) -> Dict[str, Any]:
    """History of the last ``hours`` plus what comes, as series for the charts: the newest storage plan, or
    controller C's forecast while it is in charge (0.125.0, ``controls``)."""
    from . import live
    rows = recent_cycles(hours)
    now_point = live.point(rows)                         # 0.120.0: the lines reach the present
    hist = []
    for r in rows + ([now_point] if now_point else []):
        m = r.get("meas") or {}
        c = r.get("C") or {}
        hp = c.get("hp") or {}
        fl = r.get("freqlimit") or {}
        hist.append({
            "t": r.get("ts"), "room": _f(m.get("room")), "target": _f(r.get("target_eff")),
            "heat": _f(max(0.0, m.get("power_kw") or 0.0)), "outlet": _f(m.get("outlet"), 1),
            "setpoint": _f(r.get("published_outlet"), 1), "hz": fl.get("freq_now_hz"), "cap_hz": fl.get("hz"),
            "gm": _f(hp.get("gm_now"), 0), "outdoor": _f(m.get("outdoor"), 1), "screed": _f(c.get("screed"), 2),
            "dhw": bool(m.get("dhw")), "pv": _f(m.get("pv_kw")),
            "fire": _f(((r.get("fire") or {}).get("kw") or 0.0)),
            "fire_temp": _f((r.get("fire") or {}).get("temp", m.get("fire_temp")), 0),     # 0.73.0: Kamin page
            # 0.95.6: PV surplus of the cycle's hour – the PV band is drawn where there was some
            "ctl": c.get("source"),                      # 0.125.0: who heated – the band follows it
            "pv_sur": _f(((r.get("storage") or {}).get("pv_surplus_kw") or [None])[0]),
        })
    row = newest_plan(rows)
    plan = []
    if row:
        sto = row.get("storage") or {}
        start = _parse_ts(row.get("ts"))
        n = len(sto.get("heat_kw") or [])

        def col(key, h, digits=2):
            v = sto.get(key) or []
            return _f(v[h], digits) if h < len(v) else None

        tg0 = _f(row.get("target"))
        tsh = sto.get("target_shift_k") or []
        for h in range(n):
            plan.append({
                # 0.95.5: the target of this hour (with the room-control shift) – the band follows it
                "target": None if tg0 is None else _f(tg0 + float((tsh[h] if h < len(tsh) else (tsh[-1] if tsh else 0.0)) or 0.0)),
                "t": (start + timedelta(hours=h)).isoformat() if start else None,
                "heat": col("heat_kw", h), "base": col("baseline_heat_kw", h),
                "price": None if col("price", h, 4) is None else round(col("price", h, 4) * 100, 2),
                "room": col("room_end_of_hour", h), "base_room": col("baseline_room_end_of_hour", h),
                "screed": col("screed_end_of_hour", h), "supply": col("supply_expected", h, 1),
                "outdoor": col("outdoor", h, 1), "cop": col("cop", h), "pv": col("pv_surplus_kw", h),
                "pv_fc": col("pv_kw", h),
                "source": (sto.get("price_source") or [None] * n)[h] if h < len(sto.get("price_source") or []) else None,
                "dhw": col("dhw_heat_kw", h), "dhw_occ": col("dhw_occ", h, 3), "fire": col("fire_kw", h),
            })
            p = plan[-1]                                 # 0.73.1: heat in the minutes without hot water
            q0, o0 = col("heat_kw", h, 4), col("dhw_occ", h, 4)
            p["rate"] = _f(freqlimit_rate(q0, o0)) if q0 is not None and o0 and q0 >= 0.05 else None
        hz = plan_hz(sto)
        for h, p in enumerate(plan):
            p["hz"] = hz[h] if h < len(hz) else None
    newest = rows[-1] if rows else (row or last_cycle())
    own = c_forecast(rows)
    if own:
        plan = _with_controller_c(plan, own, decided_charge(newest))
    elif rows and c_in_charge(rows[-1]):
        # no forecast yet (first cycles after the update): at least not the plan's pauses as if they came
        for q in plan:
            q.update(heat=q["base"], room=q["base_room"], base=q["heat"], base_room=q["room"], screed=None, supply=None,
                     rate=None, hz=None)
        plan = _with_charge(plan, decided_charge(newest))
    from .storage import COMFORT_C_BAND_K
    band = {"c_k": COMFORT_C_BAND_K, "below_k": _f(getattr(config, "PRICE_EXPENSIVE_OFFSET_K", 0.0)),
            "above_k": _f(getattr(config, "PRICE_CHEAP_OFFSET_K", 0.0)),
            "pv_k": _f(getattr(config, "PV_OFFSET_K", 0.0))}
    why_none = None if plan else no_forecast_text(rows)                     # 0.134.0
    return {"history": hist, "plan": plan, "plan_ts": (own or row or {}).get("ts"), "band": band,
            "controls": None if why_none else "C" if c_in_charge(rows[-1] if rows else None) else "storage",
            "no_plan": why_none,
            "has_plan": bool(row) and str(config.STORAGE_MODE) != "off",
            "dhw_window": dhw_window(row, newest),
            "costs": {k: _f((row or {}).get("storage", {}).get(k)) for k in
                      ("plan_cost_eur", "baseline_cost_eur", "savings_eur", "stored_diff_kwh", "stored_diff_eur")} | {
                          "hours": min(24, len((row or {}).get("storage", {}).get("heat_kw") or []) or 24)} | {
                k: _f(v) for k, v in fire_saving((row or {}).get("storage") or {}).items()} | {
                k: _f(v) for k, v in curve_cost((row or {}).get("storage") or {}, (row or {}).get("target")).items()
                if k in CURVE_KEYS} if row else {}}


# 0.108.1: ``unexplained_kwh`` tells why the plan needs more or less heat than the curve
CURVE_KEYS = ("curve_heat_kwh", "curve_valve_kwh", "curve_el_kwh", "curve_cost_eur", "savings_vs_curve_eur", "unexplained_kwh")


def curve_cost(sto: Dict[str, Any], target: Any = None) -> Dict[str, Any]:
    """0.75.0: heating along the heating curve – no controller, no storage, no PV – over the plan's
    hours (logged since 0.75.0, computed for older rows with the active parameters and the row's
    target)."""
    if sto.get("curve_heat_kwh") is not None:
        return {k: sto.get(k) for k in CURVE_KEYS if sto.get(k) is not None}
    if target is None or not sto.get("outdoor") or not sto.get("cop"):
        return {}
    try:
        from ..observer import active_params
        from ..storage import curve_cost as calc
        p, _ = active_params()
        return {k: v for k, v in calc(sto, p.u, p.q0, float(target)).items() if k in CURVE_KEYS}
    except Exception:                                            # noqa: BLE001 – display only
        LOGGER.debug("Heating-curve cost failed", exc_info=True)
        return {}


def fire_saving(sto: Dict[str, Any]) -> Dict[str, Any]:
    """0.73.1: what the planned fireplace heat saves (logged since 0.73.1, computed for older rows)."""
    if sto.get("fire_saving_eur") is not None:
        return {k: sto.get(k) for k in ("fire_heat_kwh", "fire_el_kwh", "fire_saving_eur")}
    if not sto.get("fire_kw"):
        return {}
    from ..storage import fire_saving as calc
    try:
        return calc(sto)
    except Exception:                                            # noqa: BLE001 – display only
        return {}


def freqlimit_rate(mean_kw: float, occ: Optional[float]) -> float:
    from ..freqlimit import rate_kw
    return rate_kw(mean_kw, occ)


def plan_hz(sto: Dict[str, Any]) -> List[Optional[int]]:
    """0.72.0: the compressor frequency per plan hour – logged since 0.72.0, computed from the
    learned profile for older rows."""
    occ = list(sto.get("dhw_occ") or [])
    if sto.get("freq_hz") and (sto.get("freq_hz_rate") or not any(float(o or 0) > 0 for o in occ)):
        return list(sto["freq_hz"])                              # 0.73.1: older rows: DHW hours recomputed
    from .. import freqlimit
    from .. import state as state_store
    try:
        st = (state_store.load() or {}).get("freqlimit") or {}
        return freqlimit.plan_freqs(list(sto.get("heat_kw") or []), list(sto.get("outdoor") or []),
                                    list(sto.get("humidity") or []), st, occ=occ)
    except Exception:                                            # noqa: BLE001 – display only
        LOGGER.debug("Plan frequencies failed", exc_info=True)
        return []


def dhw_window(plan_row: Optional[Dict[str, Any]], newest: Optional[Dict[str, Any]]) -> Optional[Dict[str, str]]:
    """The planned hot-water charge as ``{"start", "end"}`` (ISO), or None.

    From the storage plan (``dhw_start_h`` and the hour shares ``dhw_occ``, as the old Speicher
    page); without a charge in the plan from the hot-water block of the newest row
    (``planned_start`` + ``duration_h``, e.g. while controller C runs without the plan).  While controller C is
    in charge the storage plan's charge is only a comparison: the decided one counts (0.140.1)."""
    if newest and newest.get("dhw") and c_in_charge(newest):
        ch = decided_charge(newest)
        return {"start": ch["start"].isoformat(), "end": ch["end"].isoformat()} if ch else None
    sto = (plan_row or {}).get("storage") or {}
    occ = [float(v or 0.0) for v in (sto.get("dhw_occ") or [])]
    start = _parse_ts((plan_row or {}).get("ts"))
    if start is not None and any(v > 0 for v in occ):
        s_h = sto.get("dhw_start_h")
        s_h = float(s_h) if s_h is not None else float(next(i for i, v in enumerate(occ) if v > 0))
        a = start + timedelta(hours=s_h)
        return {"start": a.isoformat(), "end": (a + timedelta(hours=sum(occ))).isoformat()}
    d = (newest or {}).get("dhw") or {}
    a = _parse_ts(d.get("planned_start")) if d.get("planned_start") else None
    if a is not None and d.get("status") in ("planned", "go"):
        dur = float(d.get("duration_h") or 1.0)
        return {"start": a.isoformat(), "end": (a + timedelta(hours=dur)).isoformat()}
    return None


def loop_view(row: Optional[Dict[str, Any]], prev: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """Values of the blocks of the control-loop diagram (page Regelkreis)."""
    if not row:
        return {"available": False}
    from ..freqlimit_texts import hz_chain
    n = now_view(row, prev)
    c = row.get("C") or {}
    obs = row.get("observer") or {}
    st = row.get("state") or {}
    fl = row.get("freqlimit") or {}
    sto = row.get("storage") or {}
    if not sto.get("heat_kw"):                       # 0.73.0: a cycle without a plan – show the last one while it counts
        sto = (newest_plan() or {}).get("storage") or {}
        if sto.get("heat_kw") and n["plan_kw"] is None:
            n["plan_kw"] = _f(sto["heat_kw"][0], 3)
            n["pause"] = plan_pauses(sto)
    price = (sto.get("price") or [None])[0]
    return {
        "available": True,
        "ts": row.get("ts"),
        "input": {"target": n["target"], "price_ct": None if price is None else round(price * 100, 1),
                  "outdoor": n["outdoor"], "pv_kw": n["pv_kw"],
                  "fire_kw": n["fire"].get("kw") if n["fire"].get("active") else None},
        "plan": {"on": str(config.STORAGE_MODE) != "off", "status": sto.get("status"), "heat_kw": n["plan_kw"], "savings_eur": n["savings_eur"],
                 "pauses": n["pause"], "solver": sto.get("solver"), "solve_ms": _f(sto.get("solve_ms"), 0),
                 "prices_known_hours": sto.get("prices_known_hours"),
                 "stored_diff_kwh": n.get("stored_diff_kwh"), "stored_diff_eur": n.get("stored_diff_eur"),
                 "curve_cost_eur": n.get("curve_cost_eur"), "savings_vs_curve_eur": n.get("savings_vs_curve_eur")},
        "controller": {"outlet": _f(c.get("outlet"), 1), "slab_target": n["slab_target"], "error": _f(c.get("error")),
                       "integral_kh": _f(c.get("integral_kh"), 3), "frozen": c.get("frozen"),
                       "source": c.get("source"), "steps": n["steps"]},
        "gm": {"now": n["gm"], "target": n["gm_target"], "start": n["gm_start"], "push_k": n["gm_push_k"],
               "phase": n["hp_phase"], "cap_hz": n["cap_hz"], "hz": n["hz"], "freq_mode": n["freq_mode"],
               "freq_status": fl.get("status")},
        "hp": {"hz": n["hz"], "heat_kw": n["heat_kw"], "cop": n["cop"], "defrost_today": n["defrost_today"],
               "outlet": n["outlet"], "inlet": n["inlet"], "state": n["hp_state"]},
        "hz_chain": hz_chain(row),                                  # 0.73.0
        "screed": {"value": n["screed"], "target": n["slab_target"]},
        "room": {"value": n["room"], "target": n["target"]},
        "observer": {"status": obs.get("status"), "dist_kw": _f(st.get("dist_kw")), "airing": bool(obs.get("airing")),
                     "room": _f(st.get("room")), "screed": _f(st.get("screed")), "innovation": _f(obs.get("innovation_room"), 3)},
    }
