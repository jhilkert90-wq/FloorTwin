"""Status texts of the compressor frequency limit (0.44.0–0.53.2; 0.71.0 moved out of the old
dashboard).  Shown on the Wärmepumpe page of the web dashboard as paragraphs (``freqlimit_block``).
German on purpose, as the dashboard; ``**bold**`` and `` `code` `` are Markdown.
"""

from __future__ import annotations

from datetime import datetime

from . import config
from .report import _f


def freqlimit_text(fl: dict, details: bool = True) -> str:
    """Status line of the compressor frequency limit (0.44.0)."""
    if not fl:
        return ""
    hz = fl.get("hz")
    why = {"dhw": "Warmwasser läuft", "no_demand": "keine Wärme gewünscht", "no_temperature": "keine Außentemperatur",
           "no_profile": "Verdichterprofil noch nicht gelernt", "defrost": "Abtauung – letzte Grenze gehalten"}
    status = fl.get("status")
    if status == "switched_off":
        return f"Verdichtergrenze: aus – Ausgang {hz} Hz (keine Begrenzung)."
    if status in ("released", "error"):
        return f"Verdichtergrenze: freigegeben ({why.get(fl.get('reason'), 'Fehler')}) – Ausgang {hz} Hz."
    if status == "held":
        return f"Verdichtergrenze: {hz} Hz ({why['defrost']})."
    off = fl.get("offset_kw")
    learned = f" (inkl. gelernter Korrektur {'+' if float(off) >= 0 else '−'}{_f(abs(float(off)), 2)} kW)" if off else ""
    if fl.get("mode") == "low":
        core = (f"– 20–25 Hz regelt die WP selbst: {_f(fl.get('wanted_kw'), 2)} kW brutto gewünscht, weniger als "
                f"bei {freqlimit_min()} Hz ({_f(fl.get('low_cap_kw'), 2)} kW); FloorTwin führt nur die Gradminuten "
                f"flach auf GM-Start − {int(config.HP_FREQ_LIMIT_LOW_GM_TOLERANCE)}, die WP läuft bis hinab zu "
                f"{_f(fl.get('floor_hz'), 0)} Hz ({_f(fl.get('floor_kw'), 2)} kW). Braucht es mehr Wärme, "
                "gilt wieder die Frequenzgrenze")
    elif fl.get("mode") == "smallest" or (status == "shadow" and (fl.get("would_hz") or 0) <= freqlimit_min()):
        learned_floor = " (gelernt)" if fl.get("floor_learned") else ""
        core = (f"kleinste Stufe reicht ({_f(fl.get('wanted_kw'), 2)} kW brutto gewünscht, kleinste Stufe "
                f"{_f(fl.get('floor_kw'), 2)} kW bei {_f(fl.get('floor_hz'), 0)} Hz{learned_floor}) – Gradminuten flach")
    else:
        core = (f"für {_f(fl.get('wanted_kw'), 2)} kW Wärme (brutto, solange der Verdichter läuft); das Profil gibt "
                f"bei dieser Frequenz {_f(fl.get('predicted_kw'), 2)} kW{learned} – Gradminuten tief, die Grenze "
                "bestimmt die Leistung")
    if details:
        core += ice_text(fl) + trim_text(fl)
    if status == "shadow":
        return f"Verdichtergrenze (nur angezeigt, nicht gesendet): wäre {fl.get('would_hz')} Hz {core}."
    return f"Verdichtergrenze: {hz} Hz {core}."


TICK_PHASE = {"settled": "eingeschwungen", "settling": "schwingt ein", "start": "Startprogramm",
              "after_defrost": "nach der Abtauung", "defrost": "Abtauung", "off": "Verdichter aus"}


def trim_text(fl: dict) -> str:
    """0.47.0: the minute loop – heat trim and its phase."""
    trim = float(fl.get("trim_kw") or 0.0)
    tick = fl.get("tick") or {}
    parts = []
    if abs(trim) >= 0.05:
        parts.append(f"Leistungsabgleich {'+' if trim > 0 else '−'}{_f(abs(trim), 2)} kW "
                     f"({'Messung lag darunter – Grenze höher' if trim > 0 else 'Messung lag darüber – Grenze tiefer'})")
    if tick.get("phase"):
        parts.append(f"Minutenregler: {TICK_PHASE.get(tick['phase'], tick['phase'])}")
    return "; " + "; ".join(parts) if parts else ""


def ice_paragraph(fl: dict) -> str:
    """0.53.2: the icing as a paragraph – and that it raises the cap so the heat still comes."""
    gap, ref, fac = fl.get("gap_k"), fl.get("gap_ref_k"), fl.get("ice_factor")
    if gap is None or ref is None or fac is None:
        return ""
    pct = (float(fac) - 1.0) * 100.0
    extra = int(fl.get("ice_extra_hz") or 0)
    if pct < -0.5:
        state = f"mehr Eis als üblich, Leistung −{_f(abs(pct), 0)} %"
    elif pct > 0.5:
        state = f"Verdampfer freier als üblich, Leistung +{_f(pct, 0)} %"
    else:
        state = "Eis wie üblich"
    txt = (f"**Vereisung:** Verdampfer {_f(gap, 1)} K unter außen (üblich {_f(ref, 1)} K) – {state}.")
    hz = fl.get("would_hz") if fl.get("status") == "shadow" else fl.get("hz")
    if extra > 0:
        txt += (f" Damit trotzdem genug Wärme kommt, ist die Grenze um {extra} Hz angehoben"
                + (f" (ohne Eis wären es {int(hz) - extra} Hz)" if hz is not None else "") + ".")
    elif extra < 0:
        txt += (f" Weil der Verdampfer freier ist, liegt die Grenze {abs(extra)} Hz tiefer"
                + (f" (sonst {int(hz) - extra} Hz)" if hz is not None else "") + ".")
    return txt


def learn_paragraph(fl: dict) -> str:
    """0.53.2: the last comparison with the measurement – with the icing it was taken at."""
    ln = (fl or {}).get("learn")
    if not isinstance(ln, dict):
        return ""
    last = ln.get("last") or {}
    if last.get("measured_kw") is not None:
        at = last.get("at")
        when = datetime.fromtimestamp(float(at)).astimezone().strftime("%H:%M") if at else "zuletzt"
        ld = ln.get("last_defrost")
        before = " (vor der letzten Abtauung)" if at and ld and float(at) < float(ld) else ""
        fac = last.get("ice_factor")
        pred = last.get("predicted_kw")
        ice = ""
        if fac and pred is not None and abs(float(fac) - 1.0) >= 0.03:
            pct = (float(fac) - 1.0) * 100.0
            ice = (f" (mit Vereisung {'+' if pct >= 0 else '−'}{_f(abs(pct), 0)} %, eisfrei "
                   f"{_f(float(pred) / float(fac), 2)} kW)")
        err = float(last.get("error_kw") or 0.0)
        verdict = (f"übernommen, Korrektur jetzt {_f(last.get('offset_kw'), 2)} kW" if last.get("changed")
                   else "im Totband – nichts geändert")
        part = (f"{when}{before}: gemessen {_f(last['measured_kw'], 2)} kW bei {_f(last.get('freq_hz'), 0)} Hz, "
                f"laut Profil {_f(pred, 2)} kW{ice} → {'+' if err >= 0 else '−'}{_f(abs(err), 2)} kW, {verdict}.")
    else:
        part = "noch kein Abgleich."
    blocked = ln.get("blocked")
    now_part = ""
    if ln.get("ref_hz") is not None and (ln.get("steady_min") or blocked != "freq_change"):
        now_part = (f" Jetzt: eingeschwungen seit {_f(ln.get('steady_min'), 0)} min bei {_f(ln['ref_hz'], 0)} Hz, "
                    f"nächster Abgleich in ~{_f(ln.get('next_in_min'), 0)} min.")
    elif blocked:
        left = ln.get("start_left_min")
        now_part = " Jetzt: wartet – " + LEARN_WAIT.get(blocked, blocked).format(
            left=f", noch {_f(left, 0)} min" if left is not None else "") + "."
    return "**Abgleich mit der Messung:** " + part + now_part


def freqlimit_block(fl: dict) -> list:
    """0.53.2: the compressor cap as paragraphs (cap, icing, minute loop, comparison, smallest
    frequency) instead of one long line."""
    if not fl:
        return []
    head = freqlimit_text(fl, details=False)
    head = head.replace("Verdichtergrenze", "**Verdichtergrenze**", 1)
    out = [head + freqlimit_control_text(fl)]
    if fl.get("status") in ("limiting", "shadow"):
        ice = ice_paragraph(fl)
        if ice:
            out.append(ice)
        tick = fl.get("tick") or {}
        trim = float(fl.get("trim_kw") or 0.0)
        parts = []
        if tick.get("phase"):
            parts.append(TICK_PHASE.get(tick["phase"], tick["phase"]))
        if abs(trim) >= 0.05:
            parts.append(f"Leistungsabgleich {'+' if trim > 0 else '−'}{_f(abs(trim), 2)} kW "
                         f"({'die Messung lag darunter – Grenze höher' if trim > 0 else 'die Messung lag darüber – Grenze tiefer'})")
        if parts:
            out.append("**Minutenregler:** " + "; ".join(parts) + ".")
    lp = learn_paragraph(fl)
    if lp:
        out.append(lp)
    floors = ((fl.get("learn") or {}).get("floor") or {}) if isinstance(fl.get("learn"), dict) else {}
    if floors:
        out.append("**Kleinste Frequenz gelernt:** " + ", ".join(
            f"{_f(float(k), 0)} °C {_f(v, 0)} Hz" for k, v in floors.items()) + ".")
    return out


def ice_text(fl: dict) -> str:
    """0.46.0: icing from the evaporator – its effect on the heat and the cap."""
    gap, ref, fac = fl.get("gap_k"), fl.get("gap_ref_k"), fl.get("ice_factor")
    if gap is None or ref is None or fac is None:
        return ""
    pct = (float(fac) - 1.0) * 100.0
    extra = int(fl.get("ice_extra_hz") or 0)
    cap = f", Grenze {'+' if extra >= 0 else '−'}{abs(extra)} Hz" if extra else ""
    state = "mehr Eis als im Mittel" if pct < -0.5 else ("Verdampfer frei" if pct > 0.5 else "Eis wie im Mittel")
    return (f"; Vereisung: Verdampfer {_f(gap, 1)} K unter außen (Mittel {_f(ref, 1)} K) – {state}, "
            f"Leistung {'+' if pct >= 0 else '−'}{_f(abs(pct), 0)} %{cap}")


LEARN_WAIT = {"start": "Verdichter erst kurz an (Startprogramm{left})", "dhw": "Warmwasser läuft",
              "defrost": "Abtauung", "after_defrost": "nach der Abtauung (Verdichter läuft frei hoch)",
              "off": "Verdichter aus", "freq_change": "Frequenz hat sich geändert",
              "no_data": "keine Leistungsmessung", "inactive": "Regelung nicht aktiv", "blocked": "gesperrt"}


def freqlimit_control_text(fl: dict) -> str:
    """0.45.0: what happened with the control entity."""
    ent = fl.get("control_entity")
    if not ent:
        return ""
    if fl.get("control_written") is not None:
        return f" → `{ent}` auf {_f(fl['control_written'], 0)} Hz gesetzt."
    skipped = str(fl.get("control_skipped") or "")
    if skipped.startswith("shadow"):
        return f" → `{ent}` nicht gesetzt (Shadow, würde {skipped.rsplit(' ', 1)[-1]} Hz schreiben)."
    if skipped == "unchanged":
        return f" → `{ent}` steht schon auf {_f(fl.get('control_state'), 0)} Hz."
    if skipped == "error":
        return f" → `{ent}` konnte nicht gesetzt werden (siehe Log)."
    return f" → `{ent}` wird nicht gesteuert (Begrenzung aus)."


def freqlimit_min() -> int:
    return int(config.HP_FREQ_LIMIT_MIN_HZ)
