"""Status texts shared by both dashboards (0.69.0).

The fireplace block, the switched-circuit lines and the glossary, moved out of
``dashboard/app.py`` so the web dashboard (``web/status.py``) can use them without Streamlit.
The texts are German, as the dashboard; ``**bold**`` and `` `code` `` are Markdown.
"""

from __future__ import annotations

from typing import Any, Dict, List

from .report import _f

def _de(v: float, spec: str) -> str:
    """German decimal comma (0.69.0: the valve lines showed 0.21 kW)."""
    return format(v, spec).replace(".", ",")


GLOSSARY = [
    '**Zwei-Knoten-Modell:** das Haus mit zwei Wärmespeichern – Raum und Estrich. Die Wärmepumpe heizt den Estrich, der Estrich den Raum. Deshalb reagiert der Raum erst nach Stunden.',
    '**Regler C (Estrich-Kaskade):** rechnet aus, wie warm der Estrich sein muss, damit der Raum das Ziel hält (Estrich-Soll), und welcher Vorlauf ihn in etwa 2,5 h dorthin bringt. Weicht der Raum ab, wird der Estrich-Soll angepasst; der I-Anteil gleicht dauerhafte Abweichungen langsam aus.',
    '**Pause:** braucht der Estrich keine Wärme, sendet FloorTwin einen Vorlauf unter dem aktuellen – die NIBE baut Gradminuten ab und pausiert.',
    '**Sicherheitskette:** Grenzen (min/max), Schrittbegrenzung je Zyklus, Totband gegen Kleinständerungen.',
    '**Shadow / aktiv:** im Shadow rechnet FloorTwin nur und schreibt `sensor.floortwin_*`; aktiv schreibt es den Vorlauf und die gemeinsamen Sensoren. Es sendet nie, solange das Legacy-Add-on noch läuft.',
    '**Notfall-Heizkurve:** ohne aktuellen Beobachter (z. B. nach langem Ausfall) die Heizkurve des Modells.',
    '**Unerklärte Wärme:** Wärme, deren Ursache das Modell nicht kennt (Personen, Kochen, Lüften).',
]


def fire_text(now: dict, learned: dict) -> list:
    """Kamin block (German): the fire now and what was learned from the fireplace temperature."""
    from . import fireplace
    lines = []
    if now.get("burning"):
        lines.append(f"Kamin brennt seit {_f(now.get('age_h'), 1)} h: {_f(now.get('temp'), 1)} °C → "
                     f"{_f(now.get('kw'), 1)} kW in den Raum; erwartet noch etwa "
                     f"{_f(now.get('remaining_kwh'), 1)} kWh in {_f(now.get('remaining_h'), 1)} h "
                     "(gelernter Verlauf, im Plan berücksichtigt).")
    elif now.get("temp") is not None:
        lines.append(f"Kamin aus ({_f(now.get('temp'), 1)} °C).")
    t0 = fireplace.t0_of(learned)
    if learned.get("k") is not None:
        lines.append(f"Gelernt: Wärme ab {_f(t0, 0)} °C, {_f(learned['k'], 1)} kW bei "
                     f"{_f(fireplace.TREF_C, 0)} °C.")
        if learned.get("t0_at_edge"):
            lines.append(f"Hinweis: Die Schwelle liegt am Rand des Suchbereichs "
                         f"({_f(min(fireplace.T0_GRID), 0)}–{_f(max(fireplace.T0_GRID), 0)} °C) – "
                         "der wahre Wert kann außerhalb liegen.")
    else:
        lines.append(f"Noch nicht gelernt – Startwerte (ab {_f(t0, 0)} °C); der nächtliche Fit lernt es.")
    n = int(learned.get("fires_learned") or 0)
    if n >= fireplace.MIN_FIRES:
        lines.append(f"{n} Feuer ausgewertet: im Mittel {_f(learned.get('energy_median_kwh'), 1)} kWh über "
                     f"{_f(learned.get('hours_median'), 1)} h, Spitze {_f(learned.get('peak_median_kw'), 1)} kW.")
        hint = fireplace.due_start_hours_text(learned)
        if hint:
            lines.append(f"Meist angezündet: {hint}.")
    else:
        lines.append(f"{n} von {fireplace.MIN_FIRES} Feuern ausgewertet – bis dahin ein Standardverlauf.")
    return lines


def valve_lines(meas: Dict[str, Any], prof: Dict[str, Any], kv_fit: float, ents: List[str]) -> List[str]:
    """0.53.0: one line per switched circuit (state now, open share, learned effects)."""
    opened = meas.get("valve_open") or []
    per = {e.get("entity"): e for e in prof.get("entities") or []}
    lines = []
    for i, ent in enumerate(ents):
        e = per.get(ent) or {}
        now = (f"**{'offen' if opened[i] >= 0.5 else 'zu'}**" if i < len(opened) and opened[i] is not None
               else "–")
        parts = [f"`{ent}`: {now}"]
        if e.get("share") is not None:
            parts.append(f"offen {100 * float(e['share']):.0f} % der letzten {prof.get('days', 14)} Tage")
        if e.get("status") == "ok":
            if e.get("no_effect"):
                parts.append("kein messbarer Einfluss – bleibt unberücksichtigt")
            else:
                parts.append(f"zweigt {_de(float(e['kv']), '.2f')} kW ab, Rücklauf {_de(float(e['ret']), '+.2f')} K "
                             f"(direkt aus {_de(float(e.get('open_h') or 0), '.0f')} offenen Heizstunden)")
        else:
            from .valves import MIN_OPEN_HOURS
            parts.append(f"noch nicht gelernt ({_de(float(e.get('open_h') or 0), '.0f')} von "
                         f"{MIN_OPEN_HOURS:.0f} offenen Heizstunden)")
        lines.append(" · ".join(parts))
    if kv_fit > 0 or prof.get("kv_total") is not None:
        lines.append(f"Im Modell: **{_de(kv_fit, '.2f')} kW** abgezweigt, solange alle Kreise offen sind (Fit, angelehnt an die "
                     f"direkte Schätzung {_de(float(prof.get('kv_total') or 0), '.2f')} kW)")
    ret_now = meas.get("valve_ret_k")
    lines.append("Estrichmessung läuft weiter" + (f" – Rücklauf gerade um {_de(-float(ret_now), '+.2f')} K korrigiert"
                                                   if ret_now else "") + "; während ein Kreis schaltet, zählt "
                 "sie etwas weniger.")
    return lines
