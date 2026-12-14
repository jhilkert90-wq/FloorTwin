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
from typing import Any, Callable, Dict, List, Optional

from .. import config, i18n
from .. import storage_texts as tx
from ..i18n import N_, t
from .data import _f, _parse_ts, last_cycle, log_path, recent_cycles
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
          "curve": ("curve_heat_kw", 2), "pv_fc": ("pv_kw", 2)}                 # 0.75.0: heating along the heating curve
SOLVER_DE = {"milp": N_("Ein/Aus-Plan"), "lp_fallback": N_("Rückfall (ohne Ein/Aus)")}


def clamp_days(days: Any, default: int = 3) -> int:
    try:
        d = int(float(days))
    except (TypeError, ValueError):
        return default
    return d if d in DAYS else default


def _cached(key: Any, fn: Callable[[], Dict[str, Any]], now: Optional[float] = None) -> Dict[str, Any]:
    now = time.time() if now is None else now
    key = (i18n.current(), key)                          # 0.78.0: one cache per language
    with _LOCK:
        hit = _CACHE.get(key)
        if hit and now - hit[0] < TTL_S:
            return hit[1]
    out = _clean(fn())
    with _LOCK:
        _CACHE[key] = (now, out)
    return out


def clear_cache() -> None:
    with _LOCK:
        _CACHE.clear()


def band_config() -> Dict[str, float]:
    """The 9 band values as configured (clamped to the simulation limits, as the old page)."""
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
            ("comfort_weight", t("Komfortgewicht €/(K·h) (Standard {v})", v=de(d["storage_comfort_weight"])), True,
             t("Malus je Kelvin und Stunde unter dem Ziel. Höher = bleibt näher am Ziel, spart weniger; 0 = nutzt "
               "das ganze Band. Obergrenze {max}.", max=de(tx.COMFORT_MAX))),
            ("smoothing", t("Glättung €/kW (Standard {v})", v=de(d["storage_smoothing_eur_per_kw"])), True,
             t("Kosten je kW Änderung der Wärme von Stunde zu Stunde. Höher = ruhigere Pläne, kleine Preisvorteile "
               "entfallen; 0 = Zickzack möglich. Obergrenze {max}.", max=de(tx.SMOOTHING_MAX))),
            ("start_cost", t("Kosten je Start € (Standard {v})", v=de(d["storage_start_cost_eur"])), True,
             t("Jeder Verdichterstart kostet im Plan diesen Betrag. Höher = weniger Starts, längere Läufe. "
               "Obergrenze 1.")),
            ("min_run_hours", t("Mindestlaufzeit h (Standard {v})", v=d["storage_min_run_hours"]), True,
             t("Startet der Plan die Wärmepumpe, läuft sie mindestens so lange. Obergrenze 8.")),
            ("plan_change", t("Kosten je kWh Planänderung € (Standard {v})", v=de(d["storage_plan_change_eur_per_kwh"])),
             True, t("Jede kWh Abweichung vom vorherigen Plan (nächste Stunden) kostet diesen Betrag. Höher = "
                     "ruhigere Pläne, kleine Vorteile entfallen. Obergrenze {max}.", max=de(0.2))),
            ("deviation_cost", t("Abweichungskosten €/kWh (Standard {v})", v=de(d["storage_deviation_cost_eur_per_kwh"])),
             True, t("Gestaffelte Kosten für mehr oder weniger Wärme als Regler C in Stunden ohne PV-Überschuss: bis "
                     "{a} kW einfach, bis {b} kW dreifach, darüber {c}-fach. Höher = näher an Regler C, kein Pendeln "
                     "zwischen Vollgas und Aus; 0 = aus.", a=de(0.5), b=de(1.5), c=de(7.5)))]
    out = []
    for key, label, adv, help_ in rows:
        lo, hi, step = tx.BAND_LIMITS[key]
        out.append({"key": key, "label": label, "advanced": adv, "help": help_, "min": lo, "max": hi, "step": step})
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
            "baseline_cost": _f(sto.get("baseline_cost_eur")), "starts": sto.get("plan_starts"),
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
    out.update({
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
    """The old "Übernehmen": write the 9 band options."""
    from .. import supervisor
    band = band_from_body(body)
    ok, msg = supervisor.save_options({opt: band[bk] for _, (bk, _, opt) in tx.SIM_KEYS.items()})
    if ok:
        config.load()
    return {"ok": bool(ok), "message": msg}


# ------------------------------------------------------------------ savings over time
def savings(days: Any = 3) -> Dict[str, Any]:
    d = clamp_days(days)

    def build():
        pts = []
        for r in recent_cycles(24.0 * d):
            s = r.get("storage") or {}
            if s.get("savings_eur_per_day") is None:
                continue
            n = len(s.get("heat_kw") or []) or 24
            c = s.get("savings_vs_curve_eur")             # 0.75.0: against the heating curve, per day
            pts.append({"t": r.get("ts"), "v": _f(s["savings_eur_per_day"], 3),
                        "curve": _f(float(c) * 24.0 / n, 3) if c is not None else None})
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


def _rows(days: int) -> List[Dict[str, Any]]:
    """Log rows of the last ``days`` before the newest cycle (as the other ranges of the dashboard)."""
    from .. import planeval
    newest = _parse_ts((last_cycle() or {}).get("ts")) or datetime.now(timezone.utc)
    return planeval.read_rows(log_path(), newest - timedelta(days=days), None)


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


# ------------------------------------------------------------------ replay (background thread)
_REPLAY: Dict[str, Any] = {"running": False, "progress": 0.0, "days": None, "result": None, "error": None,
                           "started": None, "finished": None}
_REPLAY_LOCK = threading.Lock()


def replay_state() -> Dict[str, Any]:
    with _REPLAY_LOCK:
        return _clean(dict(_REPLAY))


def _replay_run(days: int) -> None:
    from .. import observer as obs_mod
    from .. import planeval

    def progress(f: float) -> None:
        with _REPLAY_LOCK:
            _REPLAY["progress"] = round(min(1.0, max(0.0, float(f))), 3)
    result, error = None, None
    try:
        p, _src = obs_mod.active_params()
        result = planeval.replay(_rows(days), p, progress=progress)
        if result is None:
            error = t("Für das Nachspielen fehlen Daten (Preise, Raum oder Estrich im Log).")
    except Exception as exc:                            # noqa: BLE001 – shown on the page
        error = t("Nachspielen fehlgeschlagen: {e}", e=exc)
    with _REPLAY_LOCK:
        _REPLAY.update(running=False, progress=1.0, result=result, error=error,
                       finished=datetime.now(timezone.utc).isoformat())


def start_replay(body: Any) -> Dict[str, Any]:
    d = clamp_days((body or {}).get("days") if isinstance(body, dict) else None)
    with _REPLAY_LOCK:
        if _REPLAY["running"]:
            return {"ok": False, "message": t("Das Nachspielen läuft schon.")}
        _REPLAY.update(running=True, progress=0.0, days=d, result=None, error=None,
                       started=datetime.now(timezone.utc).isoformat(), finished=None)
    ctx = contextvars.copy_context()                  # 0.78.0: messages in the request's language
    threading.Thread(target=ctx.run, args=(_replay_run, d), name="floortwin-replay", daemon=True).start()
    return {"ok": True, "message": (t("Nachspielen gestartet (1 Tag).") if d == 1
                                    else t("Nachspielen gestartet ({d} Tage).", d=d))}
