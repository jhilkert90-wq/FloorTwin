"""Status texts of the web dashboard (0.69.0, ``web/status.py``).

The fireplace block, the switched-circuit lines and the glossary.  German source texts, translated by
:mod:`floortwin.i18n`; ``**bold**`` and `` `code` `` are Markdown.
"""

from __future__ import annotations

from typing import Any, Dict, List

from .i18n import N_, dec, t
from .report import _f


def _de(v: float, spec: str) -> str:
    """Decimal mark of the language (0.69.0: the valve lines showed 0.21 kW)."""
    return dec(format(v, spec))


GLOSSARY = [
    N_("**Zwei-Knoten-Modell:** das Haus mit zwei Wärmespeichern – Raum und Estrich. Die Wärmepumpe heizt den "
       "Estrich, der Estrich den Raum. Deshalb reagiert der Raum erst nach Stunden."),
    N_("**Regler C (Estrich-Kaskade):** rechnet aus, wie warm der Estrich sein muss, damit der Raum das Ziel hält "
       "(Estrich-Soll), und welcher Vorlauf ihn in etwa 2,5 h dorthin bringt. Weicht der Raum ab, wird der "
       "Estrich-Soll angepasst; der I-Anteil gleicht dauerhafte Abweichungen langsam aus."),
    N_("**Pause:** braucht der Estrich keine Wärme, sendet FloorTwin einen Vorlauf unter dem aktuellen – die NIBE "
       "baut Gradminuten ab und pausiert."),
    N_("**Sicherheitskette:** Grenzen (min/max), Schrittbegrenzung je Zyklus, Totband gegen Kleinständerungen."),
    N_("**Shadow / aktiv:** im Shadow rechnet FloorTwin nur und schreibt `sensor.floortwin_*`; aktiv schreibt es den "
       "Vorlauf und die gemeinsamen Sensoren. Es sendet nie, solange das Legacy-Add-on noch läuft."),
    N_("**Notfall-Heizkurve:** ohne aktuellen Beobachter (z. B. nach langem Ausfall) die Heizkurve des Modells."),
    N_("**Unerklärte Wärme:** Wärme, deren Ursache das Modell nicht kennt (Personen, Kochen, Lüften)."),
]


def fire_text(now: dict, learned: dict) -> list:
    """Kamin block: the fire now and what was learned from the fireplace temperature."""
    from . import fireplace
    lines = []
    if now.get("burning"):
        lines.append(t("Kamin brennt seit {age} h: {temp} °C → {kw} kW in den Raum; erwartet noch etwa {kwh} kWh in "
                       "{h} h (gelernter Verlauf, im Plan berücksichtigt).", age=_f(now.get("age_h"), 1),
                       temp=_f(now.get("temp"), 1), kw=_f(now.get("kw"), 1), kwh=_f(now.get("remaining_kwh"), 1),
                       h=_f(now.get("remaining_h"), 1)))
    elif now.get("temp") is not None:
        lines.append(t("Kamin aus ({temp} °C).", temp=_f(now.get("temp"), 1)))
    t0 = fireplace.t0_of(learned)
    if learned.get("k") is not None:
        lines.append(t("Gelernt: Wärme ab {t0} °C, {k} kW bei {tref} °C.", t0=_f(t0, 0), k=_f(learned["k"], 1),
                       tref=_f(fireplace.TREF_C, 0)))
        if learned.get("t0_at_edge"):
            lines.append(t("Hinweis: Die Schwelle liegt am Rand des Suchbereichs ({lo}–{hi} °C) – der wahre Wert kann "
                           "außerhalb liegen.", lo=_f(min(fireplace.T0_GRID), 0), hi=_f(max(fireplace.T0_GRID), 0)))
    else:
        lines.append(t("Noch nicht gelernt – Startwerte (ab {t0} °C); der nächtliche Fit lernt es.", t0=_f(t0, 0)))
    n = int(learned.get("fires_learned") or 0)
    if n >= fireplace.MIN_FIRES:
        lines.append(t("{n} Feuer ausgewertet: im Mittel {kwh} kWh über {h} h, Spitze {kw} kW.", n=n,
                       kwh=_f(learned.get("energy_median_kwh"), 1), h=_f(learned.get("hours_median"), 1),
                       kw=_f(learned.get("peak_median_kw"), 1)))
        hint = fireplace.due_start_hours_text(learned)
        if hint:
            lines.append(t("Meist angezündet: {hint}.", hint=hint))
    else:
        lines.append(t("{n} von {need} Feuern ausgewertet – bis dahin ein Standardverlauf.", n=n,
                       need=fireplace.MIN_FIRES))
    return lines


def valve_lines(meas: Dict[str, Any], prof: Dict[str, Any], kv_fit: float, ents: List[str]) -> List[str]:
    """0.53.0: one line per switched circuit (state now, open share, learned effects)."""
    opened = meas.get("valve_open") or []
    per = {e.get("entity"): e for e in prof.get("entities") or []}
    lines = []
    for i, ent in enumerate(ents):
        e = per.get(ent) or {}
        now = (f"**{t('offen') if opened[i] >= 0.5 else t('zu')}**" if i < len(opened) and opened[i] is not None
               else "–")
        parts = [f"`{ent}`: {now}"]
        if e.get("share") is not None:
            parts.append(t("offen {pct} % der letzten {days} Tage", pct=f"{100 * float(e['share']):.0f}",
                           days=prof.get("days", 14)))
        if e.get("status") == "ok":
            if e.get("no_effect"):
                parts.append(t("kein messbarer Einfluss – bleibt unberücksichtigt"))
            else:
                parts.append(t("zweigt {kv} kW ab, Rücklauf {ret} K (direkt aus {h} offenen Heizstunden)",
                               kv=_de(float(e["kv"]), ".2f"), ret=_de(float(e["ret"]), "+.2f"),
                               h=_de(float(e.get("open_h") or 0), ".0f")))
        else:
            from .valves import MIN_OPEN_HOURS
            parts.append(t("noch nicht gelernt ({h} von {need} offenen Heizstunden)",
                           h=_de(float(e.get("open_h") or 0), ".0f"), need=f"{MIN_OPEN_HOURS:.0f}"))
        lines.append(" · ".join(parts))
    if kv_fit > 0 or prof.get("kv_total") is not None:
        lines.append(t("Im Modell: **{kv} kW** abgezweigt, solange alle Kreise offen sind (Fit, angelehnt an die "
                       "direkte Schätzung {direct} kW)", kv=_de(kv_fit, ".2f"),
                       direct=_de(float(prof.get("kv_total") or 0), ".2f")))
    ret_now = meas.get("valve_ret_k")
    lines.append(t("Estrichmessung läuft weiter")
                 + (t(" – Rücklauf gerade um {k} K korrigiert", k=_de(-float(ret_now), "+.2f")) if ret_now else "")
                 + t("; während ein Kreis schaltet, zählt sie etwas weniger."))
    return lines
