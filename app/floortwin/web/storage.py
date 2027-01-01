"""Views for the "Speicher" page of the web dashboard (0.68.0).

The newest storage plan with its quality numbers, the what-if simulation on the saved plan inputs,
the expected savings per plan, the learned COP map and plan against reality with the multi-day
replay – the same numbers and texts as the old ``render_storage`` page, as plain dicts.

Series go out column-wise (``{"t": [...], "heat": [...]}``) so the browser can overlay a simulation
on the current plan.  The simulation and the replay are heavy calculations: the server allows them
on the ingress port only.  The replay runs in a background thread of the web process; the page polls
its progress.
"""

from __future__ import annotations

import contextvars
import os
import threading
import time
from datetime import datetime, timedelta, timezone
from typing import Any, Callable, Dict, List, Optional, Sequence

from .. import config, i18n
from .. import storage_texts as tx
from ..i18n import N_, t
from .data import _f, _parse_ts, last_cycle, log_path, newest_plan, no_forecast_text, recent_cycles
from .model import _clean

TTL_S = 300.0
DAYS = (1, 3, 7, 14)
_CACHE: Dict[Any, Any] = {}
_LOCK = threading.Lock()

# hourly plan series: output name → (key in the plan block, digits)
SERIES = {"heat": ("heat_kw", 2), "base": ("baseline_heat_kw", 2), "pv": ("pv_surplus_kw", 2),
          "room": ("room_end_of_hour", 2), "base_room": ("baseline_room_end_of_hour", 2),
          "screed": ("screed_end_of_hour", 2), "base_screed": ("baseline_screed_end_of_hour", 2),
          "supply": ("supply_expected", 1), "base_supply": ("baseline_supply_expected", 1),
          "supply_gross": ("supply_gross_expected", 1),
          "min_heat": ("min_heat_kw_h", 2), "max_heat": ("max_heat_kw_h", 2), "gross_max": ("gross_max_heat_kw_h", 2),
          "outdoor": ("outdoor", 1), "cop": ("cop", 2), "dhw": ("dhw_heat_kw", 2), "fire": ("fire_kw", 2),
          "curve": ("curve_heat_kw", 2), "pv_fc": ("pv_kw", 2),
          "shift": ("target_shift_k", 2)}                                        # 0.95.6: band per hour                 # 0.75.0: heating along the heating curve
SOLVER_DE = {"milp": N_("Ein/Aus-Plan"), "lp_fallback": N_("Rückfall (ohne Ein/Aus)")}


def clamp_days(days: Any, default: int = 3) -> int:
    try:
        d = int(float(days))
    except (TypeError, ValueError, OverflowError):
        return default
    return d if d in DAYS else default


def _cached(key: Any, fn: Callable[[], Dict[str, Any]], now: Optional[float] = None) -> Dict[str, Any]:
    now = time.time() if now is None else now
    key = (i18n.current(), key)                          # 0.78.0: one cache per language
    with _LOCK:
        hit = _CACHE.get(key)
        if hit and 0.0 <= now - hit[0] < TTL_S:
            return hit[1]
    out = _clean(fn())
    with _LOCK:
        _CACHE[key] = (now, out)
    return out


def clear_cache() -> None:
    with _LOCK:
        _CACHE.clear()


def band_config() -> Dict[str, float]:
    """The band values as configured (clamped to the simulation limits, as the old page)."""
    out = {bk: tx.limit(bk, getattr(config, attr)) for _, (bk, attr, _) in tx.SIM_KEYS.items()}
    out["min_run_hours"] = int(out["min_run_hours"])
    return out


def band_from_body(body: Any) -> Dict[str, float]:
    """The band of a request, every value clamped; missing values = configured."""
    given = (body or {}).get("band") if isinstance(body, dict) else None
    given = given if isinstance(given, dict) else {}
    cur = band_config()
    out = {k: tx.limit(k, given[k]) if k in given else v for k, v in cur.items()}
    out["min_run_hours"] = int(out["min_run_hours"])
    return out


def band_fields() -> List[Dict[str, Any]]:
    """Inputs of the simulation form (label, limits, default, help) – the old page's texts."""
    d = config.DEFAULTS

    def de(v):
        return i18n.dec(f"{v:g}")
    rows = [("expensive_k", t("Absenken bis Ziel − K (teurer Strom)"), False,
             t("So weit darf der Raum in teuren Stunden unter das Ziel fallen.")),
            ("cheap_k", t("Vorheizen bis Ziel + K (günstiger Strom)"), False,
             t("So weit darf der Raum mit günstigem Netzstrom über das Ziel geheizt werden.")),
            ("pv_k", t("Vorheizen bis Ziel + K (PV-Überschuss)"), False,
             t("So weit darf der Raum mit PV-Überschuss über das Ziel geheizt werden.")),
            ("tolerance_pct", t("Mehrkosten für Ruhe % (Standard {v})", v=de(d["storage_cost_tolerance_pct"])), False,
             t("Der Plan sucht zuerst die billigste Fahrweise. Dann darf er bis zu so viel Prozent teurer werden, "
               "um weniger Starts und längere Läufe zu bekommen – nie teurer als ohne Speicher. Sparsam 0 %, "
               "Ausgewogen 3 %, Ruhig 8 %.")),
            ("ramp_kw", t("Sanftanlauf: Anstieg kW pro Stunde (Standard {v})", v=de(d["storage_ramp_kw_per_h"])), True,
             t("Jeder Lauf beginnt mit der kleinsten Leistung (+ 0,2 kW) und steigt höchstens so schnell – der "
               "Plan fängt dafür früher an. 0 = aus.")),
            ("min_run_hours", t("Mindestlaufzeit h (Standard {v})", v=d["storage_min_run_hours"]), True,
             t("Startet der Plan die Wärmepumpe, läuft sie mindestens so lange. Obergrenze 8."))]
    out = []
    for key, label, adv, help_ in rows:
        lo, hi, step = tx.BAND_LIMITS[key]
        out.append({"key": key, "label": label, "advanced": adv, "help": help_, "min": lo, "max": hi, "step": step})
        if key == "tolerance_pct":
            out[-1]["profiles"] = [{"label": t(name), "value": v} for name, v in tx.PROFILES]
    return out


def series(sto: Dict[str, Any], start: Optional[datetime]) -> Dict[str, Any]:
    """The plan block as hourly columns; ``t`` = hour starts (ISO)."""
    n = len(sto.get("heat_kw") or [])
    out: Dict[str, Any] = {"t": [(start + timedelta(hours=h)).isoformat() if start else None for h in range(n)]}
    for name, (key, digits) in SERIES.items():
        vals = list(sto.get(key) or [])
        if not vals:
            continue
        out[name] = [_f(vals[h], digits) if h < len(vals) else None for h in range(n)]
    prices = list(sto.get("price") or [])
    if prices:
        out["price"] = [None if h >= len(prices) or _f(prices[h], 4) is None else round(float(prices[h]) * 100, 2)
                        for h in range(n)]
    src = list(sto.get("price_source") or [])
    if src:
        out["price_source"] = [src[h] if h < len(src) else None for h in range(n)]
    from .data import plan_hz
    hz = plan_hz(sto)                                            # 0.72.0: logged, or computed (simulation)
    if any(v is not None for v in hz):
        out["hz"] = [hz[h] if h < len(hz) else None for h in range(n)]
    occ = list(sto.get("dhw_occ") or [])
    if any(v and v > 0 for v in occ):
        s = sto.get("dhw_start_h")
        s = float(s) if s is not None else float(next(i for i, v in enumerate(occ) if v and v > 0))
        out["dhw_window"] = {"start_h": s, "hours": float(sum(v or 0 for v in occ))}
        from ..freqlimit import rate_kw                          # 0.73.1: heat in the minutes without hot water
        heat = list(sto.get("heat_kw") or [])
        out["rate"] = [_f(rate_kw(float(heat[h]), occ[h])) if h < len(occ) and occ[h] and heat[h] is not None
                       else None for h in range(n)]
    return out


def kpis(sto: Dict[str, Any], target: Any = None) -> Dict[str, Any]:
    return {"savings_day": _f(sto.get("savings_eur_per_day")), "plan_cost": _f(sto.get("plan_cost_eur")),
            "baseline_cost": _f(sto.get("baseline_cost_eur")),
            "stored_diff_kwh": _f(sto.get("stored_diff_kwh")), "stored_diff_eur": _f(sto.get("stored_diff_eur")),
            "hours": min(24, len(sto.get("heat_kw") or []) or 24),     # 0.106.2: what the costs cover
            "starts": sto.get("plan_starts"),
            "longest_run_h": sto.get("plan_longest_run_h"), "solver": sto.get("solver"),
            "solver_label": t(SOLVER_DE.get(sto.get("solver"), sto.get("solver") or "–")),
            "min_heat_kw": _f(sto.get("min_heat_kw")), "start_cost_eur": _f(sto.get("start_cost_eur")),
            "min_run_hours": sto.get("min_run_hours"), "plan_change_kwh": _f(sto.get("plan_change_kwh"), 1),
            "plan_change_eur_per_kwh": _f(sto.get("plan_change_eur_per_kwh")),
            "run_hours_left": _f(sto.get("run_hours_left"), 1), "status": sto.get("status"),
            **{k: _f(v) for k, v in _fire(sto).items()},
            **{k: _f(v) for k, v in _curve(sto, target).items()}}


def _curve(sto: Dict[str, Any], target: Any) -> Dict[str, Any]:
    from .data import curve_cost
    return curve_cost(sto, target)


def _fire(sto: Dict[str, Any]) -> Dict[str, Any]:
    from .data import fire_saving
    return fire_saving(sto)


def _inputs_age() -> Optional[float]:
    from .. import storage
    path = os.path.join(str(config.DATA_DIR), storage.INPUTS_FILE)
    try:
        return round((time.time() - os.path.getmtime(path)) / 60.0, 0)
    except OSError:
        return None


def mode_text(mode: str) -> str:
    if mode == "off":
        return t(tx.MODE_OFF)
    return tx.mode_active(str(config.MODE)) if mode == "active" else t(tx.MODE_SHADOW)


def storage_view() -> Dict[str, Any]:
    mode = str(config.STORAGE_MODE)
    out: Dict[str, Any] = {"mode": mode, "mode_text": mode_text(mode), "available": False}
    if mode == "off":
        return out
    row = last_cycle("storage")
    if not row:
        out["no_plan"] = tx.no_plan_text((last_cycle() or {}).get("status"))
        return _clean(out)
    sto = row.get("storage") or {}
    start = _parse_ts(row.get("ts"))
    # 0.30.0: how calm the plan is (median plan change and withdrawn starts over 24 h)
    rows = recent_cycles(24.0)
    ch = sorted(float(r["storage"]["plan_change_kwh"]) for r in rows
                if (r.get("storage") or {}).get("plan_change_kwh") is not None)
    median = None
    if ch:
        m = len(ch) // 2
        median = ch[m] if len(ch) % 2 else (ch[m - 1] + ch[m]) / 2.0
    withdrawn = sum(1 for r in rows if (r.get("storage") or {}).get("start_withdrawn"))
    over = newest_plan(rows) is None                     # 0.134.0: the last plan no longer says what comes
    out.update({
        "over": over, "no_plan": no_forecast_text(rows) if over else None,
        "available": True, "ts": row.get("ts"), "target": _f(row.get("target")),
        "sent": _f((row.get("C") or {}).get("outlet"), 1),
        "room_now": _f((row.get("meas") or {}).get("room")), "screed_now": _f((row.get("state") or {}).get("screed")),
        "kpis": kpis(sto, row.get("target")), "change_median_kwh": _f(median, 1), "withdrawn_24h": withdrawn,
        "price_text": tx.price_source_text(sto["price_source"], sto.get("price_fit")) if sto.get("price_source") else "",
        "limits_text": tx.heat_limits_text(sto.get("heat_limits_source")),
        "cop_source": t(tx.COP_SOURCE.get(sto.get("cop_source"), "")),
        "net_limits": bool(sto.get("defrost_factor_max_h")),
        "series": series(sto, start),
        "band": band_config(), "fields": band_fields(),
        "inputs": _inputs_age() is not None, "inputs_age_min": _inputs_age(),
    })
    return _clean(out)


# ------------------------------------------------------------------ simulation (ingress)
def simulate(body: Any) -> Dict[str, Any]:
    from .. import storage
    inputs = storage.load_inputs()
    if inputs is None:
        return {"ok": False, "message": t("Für die Simulation fehlen noch die Planeingaben (nach dem nächsten Zyklus).")}
    band = band_from_body(body)
    try:
        res = storage.simulate(inputs, band)
    except Exception as exc:                            # noqa: BLE001 – shown to the user
        return {"ok": False, "message": t("Simulation fehlgeschlagen: {e}", e=exc)}
    if res.get("status") not in ("ok", "band_violated"):
        return {"ok": False, "message": t("Simulation fehlgeschlagen: {e}", e=res.get("message", res.get("status")))}
    row = last_cycle("storage")
    start = _parse_ts((row or {}).get("ts"))
    room = [v for v in res.get("room_end_of_hour") or [] if v is not None]
    screed = [v for v in res.get("screed_end_of_hour") or [] if v is not None]
    return _clean({"ok": True, "message": "", "band": band, "series": series(res, start), "kpis": kpis(res),
                   "room_min": _f(min(room)) if room else None, "room_max": _f(max(room)) if room else None,
                   "screed_max": _f(max(screed)) if screed else None})


def apply_band(body: Any) -> Dict[str, Any]:
    """The old "Übernehmen": write the band options."""
    from .. import supervisor
    band = band_from_body(body)
    ok, msg = supervisor.save_options({opt: band[bk] for _, (bk, _, opt) in tx.SIM_KEYS.items()})
    if ok:
        config.load()
    return {"ok": bool(ok), "message": msg}


# ------------------------------------------------------------------ savings over time
def _money_hours(s: Dict[str, Any]) -> float:
    """The hours a logged plan's costs cover: since 0.106.2 the first 24 h (or a shorter plan). Older
    rows cover the whole horizon while their lists keep 24 h: saving ÷ saving per day tells it; a
    saving too small for that leaves the listed hours."""
    n = float(len(s.get("heat_kw") or []) or 24)
    if s.get("stored_diff_eur") is not None:
        return n
    total, day = _f(s.get("savings_eur"), 3), _f(s.get("savings_eur_per_day"), 3)
    if total is None or not day or abs(day) < 0.02:
        return n
    return min(48.0, max(n, float(round(24.0 * total / day))))


def savings(days: Any = 3) -> Dict[str, Any]:
    d = clamp_days(days)

    def build():
        pts = []
        for r in recent_cycles(24.0 * d):
            s = r.get("storage") or {}
            if s.get("savings_eur_per_day") is None:
                continue
            c = s.get("savings_vs_curve_eur")             # 0.75.0: against the heating curve, per day
            pts.append({"t": r.get("ts"), "v": _f(s["savings_eur_per_day"], 3),
                        "curve": _f(float(c) * 24.0 / _money_hours(s), 3) if c is not None else None})
        return {"days": d, "points": pts}
    return _cached(("savings", d), build)


# ------------------------------------------------------------------ COP map
def copmap() -> Dict[str, Any]:
    from .. import copmap_job
    from .. import fit as tf
    from .. import loadforecast as lf
    from .. import state as state_store

    def de(v):
        return i18n.dec(f"{v:g}")
    lstate = (state_store.load() or {}).get("load_forecast") or {}
    fit = lf.cop_supply_fit(lstate)
    if fit.get("calibrated"):
        level = "success"
        text = t("Gelernt: COP sinkt um **{loss} % je Kelvin Vorlauf** (bei {out} °C außen und {sup} °C Vorlauf, "
                 "COP {cop}). Der Speicherplan rechnet damit.", loss=de(round(100 * fit["loss_per_k"], 1)),
                 out=de(fit["outdoor_ref_c"]), sup=de(fit["supply_ref_c"]), cop=de(round(fit["cop_ref"], 2)))
    else:
        level = "info"
        text = t("Noch nicht kalibriert ({bins} Klassen mit genug Daten; nötig: {need} Klassen über mindestens "
                 "{range} K Vorlauf). Bis dahin gilt `storage_cop_per_k` = {per_k} %/K.", bins=fit.get("bins", 0),
                 need=lf.MAP_MIN_BINS, range=de(lf.MAP_MIN_SUPPLY_RANGE_K),
                 per_k=de(round(100 * float(config.STORAGE_COP_PER_K), 1)))
    hist = lstate.get("cop_map_history")
    hist_text = ""
    if hist:
        hist_text = t("Aus dem Verlauf gelernt: {n} Heizintervalle ({a} bis {b}), seitdem laufend ergänzt.",
                      n=de(hist.get("intervals") or 0), a=str(hist.get("from"))[:10], b=str(hist.get("until"))[:10])
    bins = []
    for b in (lstate.get("cop_map") or {}).values():
        try:
            el = float(b.get("electric_kwh") or 0.0)
            if el <= 0:
                continue
            bins.append({"outdoor": round(float(b["temp_energy_kwh"]) / el, 1),
                         "supply": round(float(b["supply_energy_kwh"]) / el, 1),
                         "cop": round(float(b["heat_kwh"]) / el, 2), "hours": round(float(b.get("hours") or 0.0), 1)})
        except (KeyError, TypeError, ValueError):
            continue
    return _clean({"level": level, "text": text, "history": hist_text, "bins": bins,
                   "configured": copmap_job.configured(),
                   "pending": os.path.exists(os.path.join(tf.data_dir(), copmap_job.FLAG_FILE))})


def cop_relearn() -> Dict[str, Any]:
    from .. import copmap_job
    if not copmap_job.configured():
        return {"ok": False, "message": t("Zum Lernen aus dem Verlauf werden Wärme-, Strom-, Außen- und "
                                          "Vorlauf-Entität benötigt.")}
    try:
        copmap_job.request_relearn()
    except OSError as exc:
        return {"ok": False, "message": t("Konnte das Neulernen nicht anfordern: {e}", e=exc)}
    return {"ok": True, "message": t("Angefordert – FloorTwin lernt im nächsten Zyklus aus dem Verlauf "
                                     "(dauert ein paar Minuten).")}


# ------------------------------------------------------------------ plan against reality
def _iso(t: float) -> str:
    return datetime.fromtimestamp(float(t), tz=timezone.utc).isoformat()


def _rows(days: int, keys: Optional[Sequence[str]] = None) -> List[Dict[str, Any]]:
    """Log rows of the last ``days`` before the newest cycle (as the other ranges of the dashboard); ``keys``: only these
    entries (0.133.2: a week of whole rows takes 100 MB)."""
    from .. import planeval
    newest = _parse_ts((last_cycle() or {}).get("ts")) or datetime.now(timezone.utc)
    return planeval.read_rows(log_path(), newest - timedelta(days=days), None, keys)


def planeval_view(days: Any = 3) -> Dict[str, Any]:
    from .. import planeval
    d = clamp_days(days)

    def build():
        ev = planeval.evaluate(_rows(d))
        table = {"columns": [t(c) for c in (N_("Tag"), N_("Starts"), N_("geplant (Plan des Tages)"), N_("Ø Lauf h"),
                                            N_("längster Lauf h"), N_("Kosten gemessen €"), N_("Kosten geplant €"))],
                 "rows": []}
        for day, v in (ev.get("days") or {}).items():
            table["rows"].append([day, v.get("starts"), v.get("planned_starts"), v.get("mean_run_h"),
                                  v.get("longest_run_h"), v.get("measured_cost_eur"), v.get("planned_cost_eur")])
        return {"days": d, "plans": ev.get("plans", 0), "room": ev.get("room") or {},
                "in_band_share": ev.get("in_band_share"), "heat": ev.get("heat"),
                "room_series": [{"t": _iso(p["t"]), "planned": _f(p["planned"]), "measured": _f(p["measured"])}
                                for p in ev.get("room_series") or []],
                "heat_series": [{"t": _iso(p["t"]), "planned": _f(p["planned"]), "delivered": _f(p["delivered"])}
                                for p in ev.get("heat_series") or []],
                "table": table, "computed": time.strftime("%H:%M")}
    return _cached(("planeval", d), build)


COMFORT_MIN_BAND_K = 0.1      # 0.93.0: the band of the overview figure is at least this wide per side
COMFORT_C_BAND_K = 0.2        # without an executed storage plan controller C holds the target ± this


def _plan_band() -> tuple:
    return (max(float(config.PRICE_EXPENSIVE_OFFSET_K), COMFORT_MIN_BAND_K),
            max(float(config.PRICE_CHEAP_OFFSET_K), float(config.PV_OFFSET_K), COMFORT_MIN_BAND_K))


def comfort_band() -> Dict[str, Any]:
    """The band the overview judges the room by (0.93.0): with ``storage_mode: active`` the
    lowering and the larger pre-heating of the options, at least ``COMFORT_MIN_BAND_K`` per side;
    otherwise ± ``COMFORT_C_BAND_K``."""
    if str(config.STORAGE_MODE) == "active":
        lo, hi = _plan_band()
        return {"lower_k": lo, "upper_k": hi, "source": "storage"}
    return {"lower_k": COMFORT_C_BAND_K, "upper_k": COMFORT_C_BAND_K, "source": "C"}


def comfort_view(days: int = 7) -> Dict[str, Any]:
    """Time in the comfort band over the last ``days`` (0.93.0): share, hours below and above."""
    from .. import planeval
    band = comfort_band()
    lo, hi = _plan_band()

    def build():
        # 0.125.0: every cycle by the band of the one that was in charge then
        out = planeval.band_comfort(_rows(days, ("C", "climate", "meas", "target")), lo, hi, c_k=COMFORT_C_BAND_K)
        out.update(days=days, source=band["source"], band_lower_k=round(band["lower_k"], 2),
                   band_upper_k=round(band["upper_k"], 2))
        return out
    return _cached(("comfort", days, lo, hi, band["source"]), build)


# ------------------------------------------------------------------ replay (background thread)
_REPLAY: Dict[str, Any] = {"running": False, "progress": 0.0, "days": None, "result": None, "error": None,
                           "started": None, "finished": None, "eta_s": None}
_REPLAY_LOCK = threading.Lock()


def replay_state() -> Dict[str, Any]:
    with _REPLAY_LOCK:
        return _clean(dict(_REPLAY))


TUNE_TOLERANCES = (0.0, 2.0, 5.0, 10.0)              # 0.82.0: tried by "Automatisch abstimmen"
TUNE_KNEE_STARTS_PER_EUR = 2.0                       # a step must save ≥ 1 start per 0.50 € to be worth it
TUNE_DAYS = (7, 14, 31)                              # 0.82.1: its own range (31 = the whole log)
TUNE_DEFAULT_DAYS = 14
TUNE_MIN_DAYS = 7.0                                  # shorter: the recommendation is shaky


def _d(v: float, fmt: str = "g") -> str:
    return i18n.dec(format(float(v), fmt))


def recommend(rows: List[Dict[str, Any]], base: Optional[Dict[str, Any]] = None) -> Optional[Dict[str, Any]]:
    """The knee of the cost/calm curve: going up the tolerances, a step is taken when it saves at
    least one start per 0.50 € (per day) against the best step so far – after it, more calm costs
    more than it gives.

    ``base``: the run without the store, to explain when the plan starts more often (0.82.1)."""
    ok = [r for r in rows if r.get("cost_eur_per_day") is not None and r.get("starts_per_day") is not None]
    if not ok:
        return None
    best = ok[0]
    for cur in ok[1:]:
        # 0.82.1: against the best step so far, not the one before – a step that saves nothing
        # (2 % on the owner's 14 days) must not hide a later one that does (5 %: 0.71 → 0.5 a day)
        d_cost = float(cur["cost_eur_per_day"]) - float(best["cost_eur_per_day"])
        d_starts = float(best["starts_per_day"]) - float(cur["starts_per_day"])
        if d_starts > 1e-6 and (d_cost <= 0 or d_starts / d_cost >= TUNE_KNEE_STARTS_PER_EUR):
            best = cur
    first, last = ok[0], ok[-1]
    if best is not first:
        why = t("{p} %: Starts pro Tag {s} statt {s0}, Ø Lauf {r} h statt {r0} h, für {c} € pro Tag mehr als die "
                "billigste Fahrweise. Ein weiterer Schritt spart kaum noch Starts.",
                p=_d(best["tolerance_pct"]), s=_d(best["starts_per_day"], ".2f"), s0=_d(first["starts_per_day"], ".2f"),
                r=_d(best["mean_run_h"]), r0=_d(first["mean_run_h"]),
                c=_d(max(0.0, best["cost_eur_per_day"] - first["cost_eur_per_day"]), ".2f"))
        return {"tolerance_pct": best["tolerance_pct"], "why": why}
    parts = [t("Keine Stufe spart in diesem Zeitraum einen Start – 0 % ist am billigsten.")]
    if float(last.get("mean_run_h") or 0.0) > float(first.get("mean_run_h") or 0.0) + 0.05:
        parts.append(t("Mit {p} % wären die Läufe im Mittel {r} h statt {r0} h lang, für {c} € pro Tag mehr.",
                       p=_d(last["tolerance_pct"]), r=_d(last["mean_run_h"]), r0=_d(first["mean_run_h"]),
                       c=_d(max(0.0, last["cost_eur_per_day"] - first["cost_eur_per_day"]), ".2f")))
    if base and base.get("starts_per_day") is not None and base.get("cost_eur_per_day") is not None \
            and float(first["starts_per_day"]) > float(base["starts_per_day"]) + 0.01:
        parts.append(t("Mit Speicher startet die Wärmepumpe öfter als ohne ({s} statt {sb} pro Tag): der Plan pausiert "
                       "in teuren Stunden und spart damit {e} € pro Tag – mehr, als die Mehrkosten-Stufen erlauben.",
                       s=_d(first["starts_per_day"], ".2f"), sb=_d(base["starts_per_day"], ".2f"),
                       e=_d(max(0.0, base["cost_eur_per_day"] - first["cost_eur_per_day"]), ".2f")))
    return {"tolerance_pct": first["tolerance_pct"], "why": " ".join(parts)}


def _tune(rows: List[Dict[str, Any]], p: Any, progress) -> Optional[Dict[str, Any]]:
    from .. import planeval
    n_steps = len(TUNE_TOLERANCES) + 1
    base = planeval.replay(rows, p, runs=("without_storage",), progress=lambda f: progress(f / n_steps))
    if base is None:
        return None
    b = base["without_storage"]
    out = []
    for i, tol in enumerate(TUNE_TOLERANCES):
        r = planeval.replay(rows, p, runs=("storage",), band={"tolerance_pct": tol, "objective": "goals"},
                            progress=lambda f, i=i: progress((i + 1 + f) / n_steps))
        s = (r or {}).get("storage") or {}
        row = dict(s, tolerance_pct=tol)
        if s.get("cost_eur_per_day") is not None and b.get("cost_eur_per_day") is not None:
            row["saving_eur_per_day"] = round(float(b["cost_eur_per_day"]) - float(s["cost_eur_per_day"]), 3)
        out.append(row)
    cov = base.get("coverage") or {}
    return {"hours": base["hours"], "start": base["start"], "without_storage": b, "rows": out,
            "coverage": cov, "short": float(cov.get("days") or 0.0) < TUNE_MIN_DAYS,
            "recommended": recommend(out, b), "note": base["note"]}


BAND_MAX_BELOW_SHARE = 0.02          # a band variant may leave the room this share of hours below its own band
                                     # (target − its lowering; 0.92.2, before a fixed target − 0.1 K)
BAND_VARIANT_NAMES = {"now": N_("heute"), "preheat": N_("nur vorheizen"), "lower": N_("nur absenken"),
                      "mix": N_("Kompromiss")}


def band_variants() -> List[Dict[str, Any]]:
    """0.92.0: the band variants compared – today's offsets, pre-heat only (no lowering), lowering
    only (no pre-heating) and the compromise (pre-heat + 0.1 K, lower 0.1 K); the PV offset stays.
    Variants with the same offsets as an earlier one are left out."""
    cheap = float(config.PRICE_CHEAP_OFFSET_K)
    exp = float(config.PRICE_EXPENSIVE_OFFSET_K)
    out: List[Dict[str, Any]] = []
    for vid, c, e in (("now", cheap, exp), ("preheat", cheap, 0.0), ("lower", 0.0, exp),
                      ("mix", tx.limit("cheap_k", round(cheap + 0.1, 2)), min(exp, 0.1) if exp > 0 else 0.1)):
        c, e = round(c, 2), round(e, 2)
        if any(v["cheap_k"] == c and v["expensive_k"] == e for v in out):
            continue
        out.append({"id": vid, "cheap_k": c, "expensive_k": e})
    return out


def recommend_band(rows: List[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    """The cheapest variant that leaves the room below target − its own lowering in at most
    ``BAND_MAX_BELOW_SHARE`` of the hours; when none does, the one with the fewest such hours."""
    ok = [r for r in rows if r.get("cost_eur_per_day") is not None and r.get("below_share") is not None]
    if not ok:
        return None
    calm = [r for r in ok if float(r["below_share"]) <= BAND_MAX_BELOW_SHARE]
    best = min(calm, key=lambda r: r["cost_eur_per_day"]) if calm else min(ok, key=lambda r: r["below_share"])
    cheapest = min(ok, key=lambda r: r["cost_eur_per_day"])
    why = t("Vorheizen {c} K, Absenken {e} K: {h} von {n} Stunden tiefer als Ziel − {e} K, {k} € pro Tag.",
            c=_d(best["cheap_k"]), e=_d(best["expensive_k"]), h=best.get("hours_below", 0), n=best.get("hours", 0),
            k=_d(best["cost_eur_per_day"], ".2f"))
    if cheapest is not best:
        why += " " + t("Am billigsten wäre „{v}“ mit {k} € pro Tag, aber {h} Stunden tiefer als Ziel − {e} K.",
                       v=t(BAND_VARIANT_NAMES[cheapest["id"]]), k=_d(cheapest["cost_eur_per_day"], ".2f"),
                       h=cheapest.get("hours_below", 0), e=_d(cheapest["expensive_k"]))
    return {"id": best["id"], "cheap_k": best["cheap_k"], "expensive_k": best["expensive_k"], "why": why}


def _bands(rows: List[Dict[str, Any]], p: Any, progress) -> Optional[Dict[str, Any]]:
    """0.92.0: the replay with each band variant against controller C without storage."""
    from .. import planeval
    variants = band_variants()
    n_steps = len(variants) + 1
    base = planeval.replay(rows, p, runs=("without_storage",), progress=lambda f: progress(f / n_steps))
    if base is None:
        return None
    b = base["without_storage"]
    out = []
    for i, v in enumerate(variants):
        r = planeval.replay(rows, p, runs=("storage",), band={"cheap_k": v["cheap_k"], "expensive_k": v["expensive_k"]},
                            progress=lambda f, i=i: progress((i + 1 + f) / n_steps))
        s = (r or {}).get("storage") or {}
        row = dict(s, **v, hours=base["hours"])
        if s.get("cost_eur_per_day") is not None and b.get("cost_eur_per_day") is not None:
            row["saving_eur_per_day"] = round(float(b["cost_eur_per_day"]) - float(s["cost_eur_per_day"]), 3)
        out.append(row)
    cov = base.get("coverage") or {}
    return {"kind": "bands", "hours": base["hours"], "start": base["start"], "without_storage": b, "bands": out,
            "coverage": cov, "short": float(cov.get("days") or 0.0) < TUNE_MIN_DAYS,
            "recommended": recommend_band(out), "note": base["note"]}


def _replay_run(days: int, tune: bool = False, bands: bool = False) -> None:
    from .. import observer as obs_mod
    from .. import planeval

    t_start = time.time()

    def progress(f: float) -> None:
        f = min(1.0, max(0.0, float(f)))
        with _REPLAY_LOCK:
            _REPLAY["progress"] = round(f, 3)
            if f >= 0.01:                                 # 0.82.1: the remaining time from the pace so far
                _REPLAY["eta_s"] = int(round((time.time() - t_start) * (1.0 - f) / f))
    result, error = None, None
    try:
        p, _src = obs_mod.active_params()
        rows = _rows(days)
        result = (_bands(rows, p, progress) if bands else _tune(rows, p, progress) if tune
                  else planeval.replay(rows, p, progress=progress))
        if result is None:
            error = t("Für das Nachspielen fehlen Daten (Preise, Raum oder Estrich im Log).")
    except Exception as exc:                            # noqa: BLE001 – shown on the page
        error = t("Nachspielen fehlgeschlagen: {e}", e=exc)
    with _REPLAY_LOCK:
        _REPLAY.update(running=False, progress=1.0, result=result, error=error, eta_s=None,
                       finished=datetime.now(timezone.utc).isoformat())


def start_replay(body: Any, tune: bool = False, bands: bool = False) -> Dict[str, Any]:
    days = (body or {}).get("days") if isinstance(body, dict) else None
    if tune or bands:                                          # 0.82.1: its own range, 14 days by default
        try:
            d = int(float(days))
        except (TypeError, ValueError, OverflowError):
            d = TUNE_DEFAULT_DAYS
        d = d if d in TUNE_DAYS else TUNE_DEFAULT_DAYS
    else:
        d = clamp_days(days)
    with _REPLAY_LOCK:
        if _REPLAY["running"]:
            return {"ok": False, "message": t("Das Nachspielen läuft schon.")}
        _REPLAY.update(running=True, progress=0.0, days=d, result=None, error=None, tune=bool(tune), bands=bool(bands), eta_s=None,
                       started=datetime.now(timezone.utc).isoformat(), finished=None)
    ctx = contextvars.copy_context()                  # 0.78.0: messages in the request's language
    threading.Thread(target=ctx.run, args=(_replay_run, d, bool(tune), bool(bands)), name="floortwin-replay",
                     daemon=True).start()
    if bands:
        return {"ok": True, "message": t("Vergleich gestartet ({d} Tage, {n} Varianten) – das dauert eine Weile, die "
                                         "Seite zeigt die Restzeit.", d=d, n=len(band_variants()))}
    if tune:
        return {"ok": True, "message": t("Abstimmen gestartet ({d} Tage, {n} Stufen) – das dauert eine Weile, die Seite "
                                         "zeigt die Restzeit.", d=d, n=len(TUNE_TOLERANCES))}
    return {"ok": True, "message": (t("Nachspielen gestartet (1 Tag).") if d == 1
                                    else t("Nachspielen gestartet ({d} Tage).", d=d))}


def start_autotune(body: Any) -> Dict[str, Any]:
    return start_replay(body, tune=True)


def start_bandtune(body: Any) -> Dict[str, Any]:
    return start_replay(body, bands=True)


def apply_band_variant(body: Any) -> Dict[str, Any]:
    """0.92.0: write the offsets of the recommended band variant (or the ones in the body)."""
    from .. import supervisor
    b = body if isinstance(body, dict) else {}
    c, e = b.get("cheap_k"), b.get("expensive_k")
    if c is None or e is None:
        with _REPLAY_LOCK:
            rec = ((_REPLAY.get("result") or {}).get("recommended") or {}) \
                if (_REPLAY.get("result") or {}).get("kind") == "bands" else {}
        c, e = rec.get("cheap_k"), rec.get("expensive_k")
    if c is None or e is None:
        return {"ok": False, "message": t("Noch keine Empfehlung – erst vergleichen.")}
    c, e = tx.limit("cheap_k", c), tx.limit("expensive_k", e)
    ok, msg = supervisor.save_options({"price_cheap_offset_k": c, "price_expensive_offset_k": e})
    if ok:
        config.load()
    return {"ok": bool(ok), "message": msg or t("Vorheizen auf {c} K und Absenken auf {e} K gesetzt.",
                                               c=i18n.dec(f"{c:g}"), e=i18n.dec(f"{e:g}"))}


def apply_tolerance(body: Any) -> Dict[str, Any]:
    """Write the cost tolerance the auto-tune recommends (or the one in the body)."""
    from .. import supervisor
    v = (body or {}).get("tolerance_pct") if isinstance(body, dict) else None
    if v is None:
        with _REPLAY_LOCK:
            rec = ((_REPLAY.get("result") or {}).get("recommended") or {})
        v = rec.get("tolerance_pct")
    if v is None:
        return {"ok": False, "message": t("Noch keine Empfehlung – erst abstimmen.")}
    v = tx.limit("tolerance_pct", v)
    ok, msg = supervisor.save_options({"storage_cost_tolerance_pct": v, "storage_objective": "goals"})
    if ok:
        config.load()
    return {"ok": bool(ok), "message": msg or t("Mehrkosten für Ruhe auf {v} % gesetzt.", v=i18n.dec(f"{v:g}"))}


