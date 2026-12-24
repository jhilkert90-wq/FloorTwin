"""Readable evaluation of the two-node shadow logs and the nightly fit.

Pure functions used by the web dashboard (Modell & Fit) and by ``scripts/analyze_two_node_shadow.py``.  Texts are German on purpose:
they are shown to the user in the add-on dashboard.
"""

from __future__ import annotations

import json
import math
import os
from datetime import datetime, timedelta
from typing import Any, Dict, List, Optional, Tuple

import pandas as pd
from .i18n import N_, dec, num, t
from . import location


LEADS = (1.0, 2.0, 4.0, 8.0)
PRED_KEYS = ("p3b", "p3b_nodist", "p3b_constdist", "legacy")
PRED_LABELS = {
    "p3b": N_("Zwei-Knoten (Zusatzwärme klingt ab)"),
    "p3b_nodist": N_("Zwei-Knoten (ohne Zusatzwärme)"),
    "p3b_constdist": N_("Zwei-Knoten (Zusatzwärme konstant)"),
    "legacy": N_("aktuelles Regelmodell"),
}
VARIANT_LABELS = {"config": N_("fester Satz (Add-on-Optionen)"), "auto": N_("nächtlich gefitteter Satz")}
# Readiness criteria from plans/p3b_two_node_model.md
READY_MAE_4H = 0.15
READY_RATIO = 0.5
AIRING_DROPPED_WARN = 0.2      # 0.60.0: the fit page notes a filter that drops more training windows
MIN_SAMPLES = 20

PARAM_INFO: Dict[str, Tuple[str, str, str]] = {
    "cr": (N_("Wärmespeicher Raum/Gebäude"), N_("kWh/K"),
           N_("Wärme, die Luft, Wände und Möbel je Grad speichern. Je größer, desto träger reagiert der Raum.")),
    "cs": (N_("Wärmespeicher Estrich"), N_("kWh/K"),
           N_("Wärme, die der Estrich je Grad aufnimmt. Bestimmt, wie lange die Fußbodenheizung vorlädt.")),
    "r": (N_("Widerstand Estrich → Raum"), N_("K/kW"),
          N_("Wie schwer der Estrich seine Wärme an den Raum abgibt. Kleiner = der Boden gibt schneller ab.")),
    "u": (N_("Wärmeverlust nach außen"), N_("kW/K"),
          N_("Heizleistung, die je Grad Unterschied zwischen innen und außen verloren geht.")),
    "gpv": (N_("Sonnenwärme je kW PV"), N_("kW/kW"),
            N_("Raumwärme durch die Sonne, gemessen an der PV-Leistung.")),
    "bl": (N_("Wirkung Sonnenschutz"), N_("Anteil"),
           N_("Anteil der Sonnenwärme, den der Sonnenschutz abhält.")),
    "gfp": (N_("Kaminwärme"), N_("kW"), N_("Wärme des Kamins in den Raum, solange er an ist.")),
    "q0": (N_("Interne Gewinne"), N_("kW"),
           N_("Grundwärme von Geräten und Personen. Kann leicht negativ werden, wenn sie andere Effekte ausgleicht.")),
    "s0": (N_("Estrich minus Rücklauf"), N_("K"),
           N_("Abgleich zwischen Rücklauf und Estrich im Modell: so gewählt, dass der Beobachter im Mittel keine "
           "unerklärte Wärme braucht. Kann negativ sein, weil der Modell-Estrich die ganze Speichermasse meint. "
           "Übernommen wird er nur, wenn die Prüftage nicht schlechter werden.")),
    "eta": (N_("Wärmeübergang Wasser → Estrich"), N_("Anteil"),
            N_("1 = das Heizwasser gibt seine Wärme vollständig an den Estrich ab.")),
    "kv": (N_("Abzweig Rücklauf-Ventil"), N_("kW"),
           N_("Wärme, die dem Fußbodenkreis fehlt, solange ein Rücklauf-Ventil offen ist (z. B. Keller). "
           "Wird erst gelernt, wenn Rücklauf-Ventile eingetragen und im Trainingszeitraum mindestens 20 Stunden "
           "offen waren.")),
    "dpv": (N_("Sonnenwärme am Nachmittag (zusätzlich)"), N_("kW/kW"),
            N_("Wird nach dem Sonnenhöchststand zur Sonnenwärme je kW PV addiert: Fenster nach Osten und Westen "
            "machen aus derselben PV-Leistung unterschiedlich viel Raumwärme. Wird nur gelernt, wenn vormittags "
            "und nachmittags genug Sonne war.")),
    "uw": (N_("Wärmeverlust durch Wind"), N_("kW/(K·m/s)"),
           N_("Zusätzlicher Wärmeverlust je Kelvin Innen-Außen-Unterschied und je m/s Wind (Undichtigkeiten, "
           "Außenflächen). Wird nur gelernt, wenn ein Windsensor eingetragen ist und genug Winddaten da sind; "
           "die Prognose nimmt dann die Windvorhersage der Wetter-Entität.")),
}


def _f(v: Any, digits: int = 2) -> str:
    """Number for a text, with the language's decimal mark (0.78.0; was always a comma)."""
    try:
        x = float(v)
    except (TypeError, ValueError):
        return "–"
    if not math.isfinite(x):
        return "–"
    if abs(x) < 0.5 * 10 ** -digits:          # no "-0,00"
        x = 0.0
    return dec(f"{x:.{digits}f}")


def _diff_words(delta: float) -> str:
    """'0,6 K höheren' style wording; values within 0,05 K count as equal."""
    if abs(delta) < 0.05:
        return t("etwa gleich viel")
    return t("{k} K mehr", k=_f(abs(delta), 1)) if delta > 0 else t("{k} K weniger", k=_f(abs(delta), 1))


def _local(ts: Any) -> str:
    try:
        t = pd.Timestamp(ts)
        if t.tzinfo is None:
            t = t.tz_localize("UTC")
        return t.tz_convert(location.time_zone()).strftime("%d.%m.%Y %H:%M")
    except Exception:
        return str(ts or "–")


# ---------------------------------------------------------------------------
# Shadow log
# ---------------------------------------------------------------------------
def load_log(path: str, since: Optional[pd.Timestamp] = None,
             until: Optional[pd.Timestamp] = None) -> Tuple[pd.DataFrame, pd.DataFrame]:
    """Read a two-node JSONL log (and its rotated ``.1`` part), ``since`` … ``until`` (0.48.0)."""
    rows: List[Dict[str, Any]] = []
    for p in (path + ".1", path):
        if not os.path.exists(p):
            continue
        with open(p, encoding="utf-8") as fh:
            for line in fh:
                line = line.strip()
                if not line:
                    continue
                try:
                    rows.append(json.loads(line))
                except ValueError:
                    continue
    res = pd.DataFrame([r for r in rows if r.get("type") == "resolved"])
    cyc = pd.DataFrame([{
        "ts": r.get("ts"),
        "room": (r.get("meas") or {}).get("room"),
        "target": r.get("target"),
        "published": (r.get("A") or {}).get("outlet"),
        "B": (r.get("B") or {}).get("outlet"),
        "C": (r.get("C") or {}).get("outlet"),
        "C_hp_off": (r.get("C") or {}).get("hp_off", (r.get("C") or {}).get("off")),
        "status": r.get("status"),
        "legacy_lock": r.get("legacy_lock"),
        "mode": r.get("mode"),
        "slab_target": (r.get("C") or {}).get("slab_target"),
        "plan_room": (r.get("C") or {}).get("plan_room_end_of_hour"),
        "plan_change_kwh": (r.get("storage") or {}).get("plan_change_kwh"),
        "start_withdrawn": (r.get("storage") or {}).get("start_withdrawn"),
        "plan_screed": (r.get("C") or {}).get("plan_screed_end_of_hour"),
        "target_eff": r.get("target_eff"),
        "screed": (r.get("state") or {}).get("screed"),
        "dist_kw": (r.get("state") or {}).get("dist_kw"),
        "fireplace": (r.get("meas") or {}).get("fireplace"),
        "storage_savings_day": (r.get("storage") or {}).get("savings_eur_per_day"),
        "storage_status": (r.get("storage") or {}).get("status"),
        "storage_below_k": (r.get("storage") or {}).get("below_band_k"),
    } for r in rows if r.get("type") == "cycle"])
    for df in (res, cyc):
        if len(df):
            df["ts"] = pd.to_datetime(df["ts"], utc=True, format="ISO8601", errors="coerce")
    if since is not None:
        res = res[res.ts >= since] if len(res) else res
        cyc = cyc[cyc.ts >= since] if len(cyc) else cyc
    if until is not None:
        res = res[res.ts <= until] if len(res) else res
        cyc = cyc[cyc.ts <= until] if len(cyc) else cyc
    return res, cyc


def _night(ts: pd.Series) -> pd.Series:
    h = ts.dt.tz_convert(location.time_zone()).dt.hour
    return (h >= 22) | (h < 6)


def summarize(res: pd.DataFrame, cyc: pd.DataFrame) -> Dict[str, Any]:
    out: Dict[str, Any] = {"n_cycles": int(len(cyc)), "n_resolved": 0, "leads": {}}
    times = pd.concat([d.ts for d in (res, cyc) if len(d)]) if (len(res) or len(cyc)) else pd.Series(dtype="datetime64[ns, UTC]")
    if len(times):
        out["from"], out["to"] = times.min(), times.max()
    if len(res):
        res = res.dropna(subset=["actual"])
        out["n_resolved"] = int(len(res))
        night = _night(res.ts)
        for lead in LEADS:
            grp = res[res.lead_h == lead]
            lo: Dict[str, Any] = {"n": int(len(grp))}
            for key in PRED_KEYS:
                col = f"e_{key}"
                if col not in grp:
                    continue
                e = pd.to_numeric(grp[col], errors="coerce").dropna()
                if not len(e):
                    continue
                en = pd.to_numeric(grp.loc[night[grp.index], col], errors="coerce").dropna()
                ed = pd.to_numeric(grp.loc[~night[grp.index], col], errors="coerce").dropna()
                lo[key] = {"mae": float(e.abs().mean()), "bias": float(e.mean()), "n": int(len(e)),
                           "mae_night": float(en.abs().mean()) if len(en) else None,
                           "mae_day": float(ed.abs().mean()) if len(ed) else None}
            out["leads"][lead] = lo
    if len(cyc):
        pub = pd.to_numeric(cyc.published, errors="coerce")
        night = _night(cyc.ts)
        for key in ("B", "C"):
            d = (pd.to_numeric(cyc[key], errors="coerce") - pub).dropna()
            if len(d):
                dn = d[night[d.index]]
                out[key] = {"mean": float(d.mean()), "abs": float(d.abs().mean()),
                            "higher": float((d > 0.2).mean()), "lower": float((d < -0.2).mean()),
                            "night_mean": float(dn.mean()) if len(dn) else None}
        if "C_hp_off" in cyc:
            out["C_hp_off_share"] = float(pd.Series(cyc.C_hp_off).fillna(False).astype(bool).mean())
        dev = (pd.to_numeric(cyc.room, errors="coerce") - pd.to_numeric(cyc.target, errors="coerce")).dropna()
        if len(dev):
            out["room"] = {"mean": float(dev.mean()), "below_02": float((dev < -0.2).mean()),
                           "above_03": float((dev > 0.3).mean())}
        dist = pd.to_numeric(cyc.dist_kw, errors="coerce").dropna()
        if len(dist):
            out["dist"] = {"mean": float(dist.mean()), "min": float(dist.min()), "max": float(dist.max())}
    return out


def accuracy_table(summary: Dict[str, Any]) -> pd.DataFrame:
    rows = []
    for lead, lo in summary.get("leads", {}).items():
        for key in PRED_KEYS:
            if lo.get(key):
                rows.append({t("Vorhersage für"): f"{int(lead)} h", t("Modell"): t(PRED_LABELS[key]),
                             "mittlere Abweichung (K)": round(lo[key]["mae"], 3),
                             "Tendenz (K, + = zu kalt vorhergesagt)": round(lo[key]["bias"], 3),
                             "Anzahl": lo[key]["n"]})
    return pd.DataFrame(rows)


# ---------------------------------------------------------------------------
# Nightly fit
# ---------------------------------------------------------------------------
def reason_text(code: Dict[str, Any]) -> str:
    c = code.get("code")
    if c == "no_data":
        return t("Im Datenspeicher liegen noch zu wenige Daten (Startdaten hochladen oder ein paar Nächte "
                 "warten).")
    if c == "few_windows":
        return (t("Zu wenige vollständige Zeitfenster: {train} zum Lernen (mindestens {min_train}) und {val} "
                  "zum Prüfen (mindestens {min_val}). Lücken entstehen durch fehlende Sensorwerte, Neustarts "
                  "oder Warmwasser.", train=code.get('train'), min_train=code.get('min_train'), val=code.get('val'), min_val=code.get('min_val')))
    if c == "bounds":
        names = ", ".join(t(PARAM_INFO.get(p, (p,))[0]) for p in code.get("params", []))
        return (t("Der Fit stößt an eine erlaubte Grenze ({names}). Das deutet auf zu wenig aussagekräftige "
                  "Daten hin; die bisherigen Werte bleiben.", names=names))
    if c == "worse":
        return (t("Die neuen Werte hätten die zurückgehaltenen Tage schlechter vorhergesagt ({new} K statt "
                  "{old} K nach 4 h).", new=_f(code.get('new'), 3), old=_f(code.get('old'), 3)))
    if c == "curve":
        return (t("Die Heizkurve hätte sich um {change} K verschoben – mehr als die erlaubten 1 K pro Nacht.", change=_f(code.get('change'))))
    if c == "no_gain":
        return (t("Die neuen Werte wären nicht spürbar besser ({new} K statt {old} K nach 4 h, nötig sind "
                  "mindestens {min_gain} % Verbesserung). Die bisherigen Werte bleiben – so wandern die "
                  "Parameter nicht ziellos.", new=_f(code.get('new'), 3), old=_f(code.get('old'), 3), min_gain=_f((code.get('min_gain') or 0.005) * 100, 1)))
    if c == "not_significant":
        return (t("Die neuen Werte wären im Mittel etwas besser ({new} K statt {old} K nach 4 h), aber nicht mehr, "
                  "als die Prüftage untereinander streuen (±{se} K). Die bisherigen Werte bleiben.",
                  new=_f(code.get('new'), 3), old=_f(code.get('old'), 3), se=_f(code.get('se'), 3)))
    if c == "disturbance":
        return (t("Der Beobachter bräuchte an den Prüftagen im Mittel {value} kW unerklärte Wärme (erlaubt "
                  "±{limit} kW) – die Werte passen nicht zur Messung.", value=_f(code.get('value')), limit=_f(code.get('limit'))))
    if c == "s0_worse":
        return (t("Der neue Abgleich Estrich/Rücklauf (s0 {s0} K) hätte die unerklärte Wärme an den Prüftagen "
                  "vergrößert ({old} → {new} kW) – der bisherige Wert bleibt.", s0=_f(code.get('s0')),
                  old=_f(code.get('old')), new=_f(code.get('new'))))
    if c == "tau":
        return t("Die berechneten Zeitkonstanten wären physikalisch unplausibel.")
    if c == "invalid":
        return t("Die neuen Werte sind ungültig.")
    if c == "error":
        return t("Der Lauf ist mit einem Fehler abgebrochen: {message}", message=code.get('message'))
    return str(code.get("text") or c)


def fit_reasons(fit: Dict[str, Any]) -> List[str]:
    codes = fit.get("reason_codes")
    if codes:
        return [reason_text(c) for c in codes]
    return [str(r) for r in fit.get("reasons", [])]


def valve_note(fit: Dict[str, Any]) -> Optional[str]:
    """0.43.2: why kv was not learned (German, fit page)."""
    hours, share = fit.get("valve_hours"), fit.get("valve_share")
    if hours is None or not hours:
        return None
    base = t("Rücklauf-Ventil im Training {v} h offen ({v2} % der Zeit)", v=_f(hours, 0), v2=_f(100 * float(share or 0.0), 0))
    if "kv" in (fit.get("bound_fixed") or []):
        return base + t(": Abzweig am Rand des erlaubten Bereichs – nicht bestimmbar, bisheriger Wert festgehalten.")
    if "kv" in (fit.get("weak_kept") or []):
        # 0.66.0: the 0.59.0 significance rule, not the open hours, kept kv
        return base + t(": Abzweig aus diesen Daten nicht sicher von null zu unterscheiden – bisheriger Wert "
                        "gehalten.")
    if "kv" in (fit.get("fixed") or []):
        if float(share or 0.0) > 0.5:
            return base + t(": meist offen, daher nicht von der Grundwärme zu trennen – Abzweig festgehalten.")
        if float(hours) < 20.0:
            return base + t(": noch zu wenig (mindestens 20 h) – Abzweig festgehalten.")
        return base + ": Abzweig festgehalten."
    return base + "."


def wind_note(fit: Dict[str, Any]) -> Optional[str]:
    """0.76.1: what the fit made of the wind sensor (German, fit page); None without one."""
    share, mean = fit.get("wind_share"), fit.get("wind_mean_ms")
    if share is None:
        return None
    from . import data as tdd
    base = t("Wind im Training: {v} % der Zeit gemessen, im Mittel {v2} m/s", v=_f(100 * float(share), 0), v2=_f(mean, 1))
    learned = (fit.get("params_new") or {}).get("uw")
    if "uw" in (fit.get("bound_fixed") or []):
        return base + (t(": kein zusätzlicher Wärmeverlust durch Wind erkennbar (Wind-Faktor am Rand 0, z. B. weil "
                         "die windigen Tage auch die milden waren) – bleibt 0, der Fit prüft es jede Nacht neu."))
    if "uw" in (fit.get("weak_kept") or []):
        return base + t(": Wind-Einfluss aus diesen Daten nicht sicher von null zu unterscheiden – bisheriger Wert "
                        "gehalten.")
    if "uw" in (fit.get("fixed") or []):
        if float(share) < tdd.MIN_WIND_SHARE:
            return base + f": zu wenig Messwerte (mindestens {_f(100 * tdd.MIN_WIND_SHARE, 0)} %) – Wind-Faktor festgehalten."
        if mean is not None and float(mean) < tdd.MIN_WIND_MS:
            return base + f": zu wenig Wind (mindestens {_f(tdd.MIN_WIND_MS, 1)} m/s im Mittel) – Wind-Faktor festgehalten."
        return base + ": Wind-Faktor festgehalten."
    if learned is not None:
        return base + t(": Wind-Faktor {v} kW je K und m/s.", v=_f(learned, 4))
    return base + "."


def all_windows_note(fit: Dict[str, Any]) -> str:
    """0.60.0: the validation over all time windows (airing included) and the dropped share."""
    mae_all = (fit.get("val_mae_all_new") or {}).get("4h")
    dropped = fit.get("airing_windows_dropped")
    if mae_all is None:
        return ""
    text = t(" Über alle Zeitfenster (auch mit Lüften): {v} K nach 4 h.", v=_f(mae_all, 3))
    if dropped is not None and dropped > AIRING_DROPPED_WARN:
        text += (t(" Der Lüftungsfilter des Fits ließ {v} % der Trainingsfenster weg – „Fit: Lüften weglassen "
                   "ab Abfall“ ist eventuell zu empfindlich.", v=num(dropped * 100, 0)))
    return text


def fit_headline(status: Optional[Dict[str, Any]]) -> Tuple[str, str]:
    """(level, text) with level in success / warning / info / error."""
    if not status:
        return "info", (t("Der nächtliche Fit ist noch nicht gelaufen. Er startet jede Nacht zur eingestellten Zeit "
                          "oder sofort über den Knopf „Fit jetzt starten“."))
    fit = status.get("fit") or {}
    when = _local(status.get("finished_at"))
    note = " ".join(n for n in (valve_note(fit), wind_note(fit)) if n) or None
    allw = all_windows_note(fit)
    if fit.get("status") == "accepted":
        return "success", (t("Letzter Lauf {when}: neue Werte übernommen. Sie sagen die zurückgehaltenen Tage mit "
                             "{val_mae_new} K Abweichung nach 4 h voraus (vorher {val_mae_current} K).", when=when, val_mae_new=_f((fit.get('val_mae_new') or {}).get('4h'), 3), val_mae_current=_f((fit.get('val_mae_current') or {}).get('4h'), 3))
                           + (f" {note}" if note else "") + allw)
    if fit.get("status") == "kv_updated":
        return "success", (t("Letzter Lauf {when}: Modellwerte bestätigt, die abgezweigte Leistung der geschalteten "
                             "Kreise wurde aus der Wärmeleistung übernommen ({params_current} → {params_new} kW). "
                             "Abweichung nach 4 h {val_mae_new} K (vorher {val_mae_current} K). ", when=when, params_current=_f((fit.get('params_current') or {}).get('kv')), params_new=_f((fit.get('params_new') or {}).get('kv')), val_mae_new=_f((fit.get('val_mae_new') or {}).get('4h'), 3), val_mae_current=_f((fit.get('val_mae_current') or {}).get('4h'), 3)) + " ".join(fit_reasons(fit)) + allw)
    if fit.get("status") == "s0_updated":
        return "success", (t("Letzter Lauf {when}: Modellwerte bestätigt, nur der Abgleich Estrich/Rücklauf (s0) wurde "
                             "nachgeführt ({s0_previous} → {s0_estimated} K). Unerklärte Wärme an den Prüftagen: "
                             "{observer_dist_val_kw_previous} → {observer_dist_val_kw} kW. ", when=when, s0_previous=_f(fit.get('s0_previous')), s0_estimated=_f(fit.get('s0_estimated')), observer_dist_val_kw_previous=_f(fit.get('observer_dist_val_kw_previous')), observer_dist_val_kw=_f(fit.get('observer_dist_val_kw'))) + " ".join(fit_reasons(fit)) + allw)
    if fit.get("status") == "error":
        return "error", t("Letzter Lauf {when}: Fehler. ", when=when) + " ".join(fit_reasons(fit))
    return "warning", (t("Letzter Lauf {when}: keine neuen Werte übernommen. ", when=when) + " ".join(fit_reasons(fit))
                       + (f" {note}" if note else "") + allw)


def param_table(sets: Dict[str, Optional[Dict[str, float]]]) -> pd.DataFrame:
    """Rows per parameter, one column per parameter set."""
    rows = []
    for k, (name, unit, desc) in PARAM_INFO.items():
        row = {t("Größe"): t(name), t("Einheit"): t(unit)}
        for label, vals in sets.items():
            row[label] = None if not vals or k not in vals else round(float(vals[k]), 3)
        row[t("Bedeutung")] = t(desc)
        rows.append(row)
    return pd.DataFrame(rows)


def describe_changes(old: Optional[Dict[str, float]], new: Optional[Dict[str, float]],
                     min_rel: float = 0.03) -> List[str]:
    if not old or not new:
        return []
    out = []
    for k, (name, unit, _) in PARAM_INFO.items():
        if k not in old or k not in new:
            continue
        a, b = float(old[k]), float(new[k])
        scale = max(abs(a), 1e-9)
        rel = (b - a) / scale
        if abs(b - a) < max(min_rel * abs(a), 0.01):
            continue
        pct = ("+" if rel >= 0 else "") + _f(rel * 100, 0)
        out.append(t("{name} steigt von {a} auf {b} {unit} ({pct} %).", name=t(name), a=_f(a, 3), b=_f(b, 3), unit=t(unit),
                     pct=pct) if b > a else
                   t("{name} sinkt von {a} auf {b} {unit} ({pct} %).", name=t(name), a=_f(a, 3), b=_f(b, 3), unit=t(unit),
                     pct=pct))
    return out


def _round(v: Any, digits: int = 3) -> Optional[float]:
    try:
        return round(float(v), digits)
    except (TypeError, ValueError):
        return None


def history_table(path: str, limit: int = 60) -> pd.DataFrame:
    rows = []
    if not os.path.exists(path):
        return pd.DataFrame()
    with open(path, encoding="utf-8") as fh:
        lines = fh.readlines()[-limit:]
    for line in lines:
        try:
            r = json.loads(line)
        except ValueError:
            continue
        fit = r.get("fit") or {}
        rows.append({
            t("Lauf"): _local(r.get("finished_at") or r.get("started_at")),
            t("Ergebnis"): {"accepted": t("✅ übernommen"), "s0_updated": t("✅ bestätigt, s0 nachgeführt"),
                         "kv_updated": t("✅ bestätigt, abgezweigte Leistung übernommen"),
                         "rejected": t("⚠️ nicht übernommen"),
                         "error": t("❌ Fehler")}.get(fit.get("status"), t("– (nur Daten)")),
            t("Abweichung 4 h vorher (K)"): _round((fit.get("val_mae_current") or {}).get("4h")),
            t("Abweichung 4 h neu (K)"): _round((fit.get("val_mae_new") or {}).get("4h")),
            t("Abweichung 4 h alle Fenster (K)"): _round((fit.get("val_mae_all_new") or {}).get("4h")),
            t("Daten (Tage)"): round((pd.Timestamp(r["store_to"]) - pd.Timestamp(r["store_from"])).total_seconds() / 86400, 1)
            if r.get("store_from") and r.get("store_to") else None,
            t("Begründung"): " ".join(fit_reasons(fit)) if fit.get("status") != "accepted" else "",
            t("Unerklärte Wärme Prüftage (kW)"): _round(fit.get("observer_dist_val_kw"), 2),
            t("begrenzt"): ", ".join(t(PARAM_INFO.get(k, (k,))[0]) for k in (fit.get("clipped") or {})),
        })
    return pd.DataFrame(rows[::-1])


def next_run(fit_time: str, last_run: Optional[Dict[str, Any]], now: Optional[datetime] = None) -> datetime:
    now = (now or datetime.now().astimezone())
    try:
        hh, mm = (int(x) for x in str(fit_time).split(":", 1))
    except ValueError:
        hh, mm = 3, 15
    today = now.replace(hour=hh, minute=mm, second=0, microsecond=0)
    ran_today = bool(last_run and last_run.get("date") == now.date().isoformat())
    if now < today and not ran_today:
        return today
    return today + timedelta(days=1)


# ---------------------------------------------------------------------------
# FloorTwin (own log: floortwin_log.jsonl)
# ---------------------------------------------------------------------------
STATUS_NAMES = {0: N_("Regler C"), 2: N_("Sperre (WW/Enteisen)"), 3: N_("Netzwerkfehler"), 4: N_("Fühler fehlen"),
                5: N_("nach Sperre (gehalten)"), 6: N_("Heizung aus"), 7: N_("Fehler"), 8: N_("Notfall-Heizkurve"),
                9: N_("Kühlen (nur Planer)")}


def summarize_floortwin(res: pd.DataFrame, cyc: pd.DataFrame) -> Dict[str, Any]:
    out = summarize(res, cyc)
    if not len(cyc):
        return out
    if "status" in cyc:
        counts = cyc["status"].dropna().astype(int).value_counts(normalize=True)
        out["status_share"] = {int(k): float(v) for k, v in counts.items()}
    if "mode" in cyc and cyc["mode"].notna().any():
        out["mode"] = str(cyc["mode"].dropna().iloc[-1])
    if "legacy_lock" in cyc:
        out["legacy_lock_share"] = float(pd.Series(cyc["legacy_lock"]).fillna(False).astype(bool).mean())
    heat = cyc[cyc["status"].isin([0, 5, 8])] if "status" in cyc else cyc
    dev = (pd.to_numeric(heat.room, errors="coerce") - pd.to_numeric(heat.target, errors="coerce")).dropna()
    if len(dev):
        night = _night(heat.ts)[dev.index]
        out["comfort"] = {"within_02": float((dev.abs() <= 0.2).mean()),
                          "night_min": float(dev[night].min()) if night.any() else None,
                          "mean": float(dev.mean())}
    if "storage_savings_day" in cyc:
        sav = pd.to_numeric(cyc.storage_savings_day, errors="coerce").dropna()
        if len(sav):
            # 0.109.1: older rows also count plans that only used the planning reserve
            real = cyc.storage_status[cyc.storage_below_k.notna()] if "storage_below_k" in cyc else cyc.storage_status[:0]
            out["storage"] = {"mean_eur_day": float(sav.mean()), "max_eur_day": float(sav.max()),
                              "plans": int(len(sav)),
                              "violated_share": float((real == "band_violated").mean()) if len(real) else 0.0}
    pub = pd.to_numeric(cyc.published, errors="coerce")
    jumps = pub.diff().abs().dropna()
    if len(jumps):
        out["outlet_changes_per_day"] = float((jumps > 0.05).sum()) / max(
            1e-9, (cyc.ts.max() - cyc.ts.min()).total_seconds() / 86400.0)
    return out


def explain_floortwin(summary: Dict[str, Any]) -> List[str]:
    """German sentences for the FloorTwin log (shadow or active)."""
    if not summary.get("n_cycles") and not summary.get("n_resolved"):
        return [t("Im gewählten Zeitraum liegen noch keine Daten vor.")]
    mode = summary.get("mode", "shadow")
    who = "FloorTwin" if mode == "active" else t("die laufende Heizung")
    lines: List[str] = []
    if "from" in summary:
        lines.append(t("**Zeitraum:** {from_} bis {to} – {n_cycles} Zyklen, {n_resolved} überprüfte Vorhersagen. "
                       "Betriebsart: **{v}**.", from_=_local(summary['from']), to=_local(summary['to']), n_cycles=summary['n_cycles'], n_resolved=summary['n_resolved'], v=t("aktiv (FloorTwin regelt)") if mode == "active" else t("Shadow (die Heizung regelt selbst)")))
    shares = summary.get("status_share") or {}
    if shares:
        parts = [f"{t(STATUS_NAMES[k]) if k in STATUS_NAMES else k} {_f(v * 100, 0)} %" for k, v in sorted(shares.items(), key=lambda kv: -kv[1])]
        lines.append(t("**Zustände:** ") + ", ".join(parts) + ".")
        if shares.get(8, 0) > 0.05:
            lines.append(t("⚠️ Die Notfall-Heizkurve lief öfter: der Beobachter hatte keine aktuellen Werte (Raumfühler "
                           "oder Home Assistant zeitweise nicht erreichbar)."))
    if summary.get("legacy_lock_share"):
        lines.append(t("⚠️ In {legacy_lock_share} % der Zyklen lief das Legacy-Add-on noch – FloorTwin hat dann "
                       "nichts gesendet. Für den aktiven Betrieb das Legacy-Add-on stoppen.", legacy_lock_share=_f(summary['legacy_lock_share'] * 100, 0)))
    l4 = summary.get("leads", {}).get(4.0, {})
    p = l4.get("p3b")
    if p and l4.get("n", 0) >= MIN_SAMPLES:
        direction = t("zu kalt") if p["bias"] > 0 else t("zu warm")
        lines.append(t("**Vorhersage nach 4 Stunden:** im Mittel {mae} K neben der gemessenen Raumtemperatur", mae=_f(p['mae']))
                     + (t(", Tendenz {k} K {direction}.", k=_f(abs(p["bias"])), direction=direction) if abs(p["bias"]) >= 0.03 else
                        t(", ohne nennenswerte Tendenz.")))
    else:
        lines.append(t("**Vorhersage:** noch zu wenige überprüfte 4-h-Vorhersagen ({n}, mindestens {MIN_SAMPLES}).", n=l4.get('n', 0), MIN_SAMPLES=MIN_SAMPLES))
    comfort = summary.get("comfort")
    if comfort:
        s = (t("**Komfort ({who}):** {within_02} % der Zeit innerhalb ±0,2 K vom Ziel, ", who=who, within_02=_f(comfort['within_02'] * 100, 0))
             + (t("im Mittel genau am Ziel") if abs(comfort["mean"]) < 0.05 else
                t("im Mittel {k} K über dem Ziel", k=_f(abs(comfort["mean"]))) if comfort["mean"] > 0 else
                t("im Mittel {k} K unter dem Ziel", k=_f(abs(comfort["mean"])))))
        if comfort.get("night_min") is not None:
            s += t("; nachts höchstens {night_min} K unter dem Ziel", night_min=_f(abs(min(0.0, comfort['night_min']))))
        lines.append(s + ".")
    c = summary.get("C")
    if c and mode != "active":
        lines.append(t("**FloorTwin gegen die laufende Heizung:** FloorTwin hätte im Mittel {mean} Vorlauf gesendet "
                       "(in {higher} % der Zyklen mehr als 0,2 K höher, in {lower} % mehr als 0,2 K niedriger)", mean=_diff_words(c['mean']), higher=_f(c['higher'] * 100, 0), lower=_f(c['lower'] * 100, 0))
                     + (t("; nachts im Mittel {diff}", diff=_diff_words(c["night_mean"])) if c.get("night_mean") is not None else "")
                     + ".")
    if summary.get("C_hp_off_share") is not None:
        lines.append(t("**Pausen:** In {C_hp_off_share} % der Zyklen brauchte der Estrich keine Wärme – FloorTwin "
                       "sendet dann einen Vorlauf unter dem aktuellen, die NIBE baut Gradminuten ab und pausiert.", C_hp_off_share=_f(summary['C_hp_off_share'] * 100, 0)))
    if summary.get("outlet_changes_per_day") is not None and mode == "active":
        lines.append(t("**Ruhe im Stellsignal:** {outlet_changes_per_day} Vorlaufänderungen pro Tag.", outlet_changes_per_day=_f(summary['outlet_changes_per_day'], 1)))
    sto = summary.get("storage")
    if sto:
        lines.append(t("**Estrich als Speicher (Shadow):** {plans} Pläne; erwartete Ersparnis gegenüber Heizen ohne "
                       "Speicher im Mittel {mean_eur_day} €/Tag (höchstens {max_eur_day} €/Tag)", plans=sto['plans'], mean_eur_day=_f(sto['mean_eur_day']), max_eur_day=_f(sto['max_eur_day']))
                     + (t("; in {violated_share} % der Pläne ließ sich das Komfortband nicht ganz halten", violated_share=_f(sto['violated_share'] * 100, 0))
                        if sto["violated_share"] > 0 else "") + ".")
    dist = summary.get("dist")
    if dist:
        sign = t("mehr") if dist["mean"] >= 0 else t("weniger")
        lines.append(t("**Unerklärte Wärme:** im Mittel {mean} kW {sign}, als das Modell erwartet (Spanne {min} bis "
                       "{max} kW; Personen/Kochen positiv, Lüften negativ).", mean=_f(abs(dist['mean'])), sign=sign, min=_f(dist['min']), max=_f(dist['max'])))
    lines.extend(readiness_floortwin(summary))
    return lines


def readiness_floortwin(summary: Dict[str, Any]) -> List[str]:
    mode = summary.get("mode", "shadow")
    l4 = summary.get("leads", {}).get(4.0, {})
    p = l4.get("p3b")
    if mode != "active":
        if not p or l4.get("n", 0) < 100:
            return [t("**Bewertung:** Für eine Empfehlung zum Umschalten braucht es mindestens 100 überprüfte "
                      "4-h-Vorhersagen (etwa 2–3 Tage).")]
        ok = p["mae"] <= READY_MAE_4H and abs(p["bias"]) <= 0.1
        return [(t("**Bewertung:** ✅ Das Modell trifft die Raumtemperatur gut genug, um `mode: active` zu "
                   "testen (zuerst mit `active_hours`, Legacy-Add-on stoppen).")) if ok else
                (t("**Bewertung:** ⏳ Noch nicht umschalten: Abweichung nach 4 h {mae} K (Ziel ≤ {v} K), Tendenz "
                   "{bias} K (Ziel ±0,10 K).", mae=_f(p['mae']), v=_f(READY_MAE_4H), bias=_f(p['bias'])))]
    comfort = summary.get("comfort")
    if not comfort:
        return []
    ok_within = comfort["within_02"] >= 0.9
    ok_night = comfort.get("night_min") is None or comfort["night_min"] >= -0.3
    if ok_within and ok_night:
        return [t("**Bewertung:** ✅ Erfolgskriterien erfüllt (≥ 90 % innerhalb ±0,2 K, nachts nie mehr als 0,3 "
                  "K unter dem Ziel).")]
    missing = []
    if not ok_within:
        missing.append(t("nur {pct} % innerhalb ±0,2 K (Ziel 90 %)", pct=_f(comfort["within_02"] * 100, 0)))
    if not ok_night:
        missing.append(t("nachts bis {k} K unter dem Ziel (Ziel ≤ 0,3 K)", k=_f(abs(comfort["night_min"]))))
    return [t("**Bewertung:** ⏳ Erfolgskriterien noch nicht erfüllt: ") + "; ".join(missing) + "."]
