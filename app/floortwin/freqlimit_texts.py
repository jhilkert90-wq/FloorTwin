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


def _sg(v: float, digits: int = 2) -> str:
    return ("+" if float(v) >= 0 else "−") + _f(abs(float(v)), digits)


def hz_chain(row: dict) -> list:
    """0.73.0: how the compressor frequency of this cycle arises, step by step (Regelkreis on
    Modell & Fit): wanted heat (net → gross over the defrost cycles), minute controller, profile
    with the learned correction, icing and its step limit, the hold, the measurement and the
    plan's frequency.  Markdown paragraphs; empty without a frequency limit in the row."""
    fl = (row or {}).get("freqlimit") or {}
    if not fl:
        return []
    c = row.get("C") or {}
    m = row.get("meas") or {}
    status = fl.get("status")
    temp = m.get("outdoor")
    now_hz = fl.get("freq_now_hz")
    if status == "switched_off":
        return ["**Verdichtergrenze aus:** FloorTwin begrenzt die Frequenz nicht, die Wärmepumpe regelt sie selbst."]
    if status == "held":
        return [f"**Abtauung:** die Wärmepumpe taut gerade ab und holt dabei Wärme aus dem Estrich zurück. "
                f"Die Grenze bleibt bei {fl.get('hz')} Hz, bis sie wieder heizt – danach läuft sie ohne neue "
                "Rechnung weiter, die Erholung nach der Abtauung zählt nicht als Abweichung."]
    if status in ("released", "error"):
        why = {"dhw": "Warmwasser läuft", "no_demand": "keine Wärme gewünscht", "no_temperature": "keine Außentemperatur",
               "no_profile": "Verdichterprofil noch nicht gelernt"}.get(fl.get("reason"), "Fehler")
        return [f"**Grenze freigegeben** ({why}): {fl.get('hz')} Hz, die Wärmepumpe regelt selbst."]
    out = []
    wanted = fl.get("wanted_kw")
    net, gross, dfac = c.get("plan_net_kw"), c.get("power_kw"), c.get("defrost_factor")
    if c.get("source") == "storage" and net is not None and dfac:
        txt = (f"**1. Wärme:** der Speicherplan will {_f(net, 2)} kW netto – gerechnet über ganze Abtauzyklen. "
               f"Jede Abtauung holt Wärme aus dem Estrich zurück, laut Abtau-Profil kommen bei {_f(temp, 1)} °C "
               f"nur {_f(float(dfac) * 100, 0)} % der Verdichterwärme an. Solange der Verdichter läuft, muss er "
               f"deshalb {_f(gross, 2)} kW bringen ({_f(net, 2)} ÷ {_f(dfac, 2)}).")
    elif c.get("source") == "storage" and net is not None:
        txt = f"**1. Wärme:** der Speicherplan will {_f(net, 2)} kW (ohne Abtau-Zuschlag)."
    else:
        txt = f"**1. Wärme:** Regler C will {_f(wanted, 2)} kW."
    if wanted is not None and gross is not None and abs(float(wanted) - float(gross)) >= 0.05:
        txt += f" Für die Grenze zählen {_f(wanted, 2)} kW (höchstens, was die WP gerade bringen kann)."
    out.append(txt)
    trim = float(fl.get("trim_kw") or 0.0)
    if abs(trim) >= 0.05:
        out.append(f"**2. Minutenregler:** die gemessene Wärme lag {'darunter' if trim > 0 else 'darüber'} – "
                   f"{_sg(trim)} kW → {_f(float(wanted or 0.0) + trim, 2)} kW.")
    if fl.get("mode") in ("smallest", "low"):
        out.append(f"**3. Kleinste Stufe reicht:** {_f(fl.get('floor_kw'), 2)} kW bei {_f(fl.get('floor_hz'), 0)} Hz "
                   "sind mindestens so viel wie gewünscht. FloorTwin hält die Gradminuten flach, die Wärmepumpe "
                   "läuft auf ihrer kleinsten Frequenz.")
    else:
        hz = int(fl.get("would_hz") if status == "shadow" else fl.get("hz") or 0)
        extra = int(fl.get("ice_extra_hz") or 0)
        base = fl.get("base_hz")
        base = int(base) if base is not None else hz - extra
        full = int(fl["ice_full_hz"]) if fl.get("ice_full_hz") is not None else extra
        off = fl.get("offset_kw")
        corr = f", mit der gelernten Korrektur {_sg(off)} kW" if off and abs(float(off)) >= 0.01 else ""
        bkw = fl.get("base_kw")
        out.append(f"**3. Leistungsprofil:** bei {_f(temp, 1)} °C bringt der Verdichter das mit {base} Hz"
                   + (f" ({_f(bkw, 2)} kW laut Profil{corr})" if bkw is not None else corr) + ". Das Profil gilt für "
                   "die übliche Vereisung bei dieser Temperatur.")
        gap, ref, fac = fl.get("gap_k"), fl.get("gap_ref_k"), fl.get("ice_factor")
        if gap is None or ref is None or fac is None:
            out.append("**4. Vereisung:** keine Verdampfertemperatur – keine Korrektur.")
        else:
            pct = (1.0 - float(fac)) * 100.0
            d = float(gap) - float(ref)
            per_k = f" (gelernt: {_f(pct / d, 1)} % je K)" if abs(d) >= 0.2 and abs(pct) >= 0.5 else ""
            if pct > 0.5:
                txt = (f"**4. Vereisung:** der Verdampfer ist {_f(gap, 1)} K kälter als außen, üblich sind {_f(ref, 1)} K. "
                       f"Das Eis isoliert ihn, die Wärmepumpe holt bei gleicher Frequenz {_f(pct, 0)} % weniger "
                       f"Wärme{per_k}")
                if bkw is not None:
                    txt += f" – {_f(float(bkw) * float(fac), 2)} statt {_f(bkw, 2)} kW"
                txt += f". Damit trotzdem genug ankommt, braucht sie {base + full} Hz ({'+' if full >= 0 else '−'}{abs(full)} Hz)"
                if extra < full:
                    txt += (f"; die Grenze steigt aber höchstens {ICE_STEP} Hz je Regelzyklus, jetzt +{extra} Hz – "
                            "so springt sie nicht bei einem kurzen Ausreißer der Verdampfertemperatur")
                out.append(txt + f" → {base + extra} Hz.")
            elif pct < -0.5:
                out.append(f"**4. Vereisung:** der Verdampfer ist nur {_f(gap, 1)} K kälter als außen (üblich "
                           f"{_f(ref, 1)} K), er ist freier als im Profil: {_f(-pct, 0)} % mehr Wärme{per_k}. Die Grenze "
                           f"liegt deshalb {abs(extra)} Hz tiefer → {base + extra} Hz.")
            else:
                out.append(f"**4. Vereisung:** wie üblich (Verdampfer {_f(gap, 1)} K unter außen) – keine Korrektur.")
        want = fl.get("want_hz")
        if fl.get("kept") and want is not None:
            out.append(f"**5. Halten:** {want} Hz weichen weniger als 2 Hz von der gehaltenen Grenze ab, die noch keine "
                       f"30 min alt ist – es bleibt bei {hz} Hz, damit die Wärmepumpe nicht ständig nachregelt.")
        else:
            out.append(f"**5. Grenze:** {hz} Hz" + (" (nur angezeigt, im Schattenbetrieb nicht gesendet)." if status == "shadow" else "."))
    tail = []
    if now_hz is not None:
        tail.append(f"Die Wärmepumpe läuft jetzt mit {now_hz} Hz"
                    + (f" und bringt {_f(fl.get('delivered_kw'), 2)} kW" if fl.get("delivered_kw") is not None else "") + ".")
    plan_hz = ((row.get("storage") or {}).get("freq_hz") or [None])[0]
    if plan_hz is not None and fl.get("mode") == "cap":
        hz = int(fl.get("would_hz") if status == "shadow" else fl.get("hz") or 0)
        diff = hz - int(plan_hz)
        tail.append(f"Der Plan rechnet für diese Stunde mit {plan_hz} Hz – mit dem Profil, aber ohne die aktuelle "
                    "Vereisung" + (f"; die {abs(diff)} Hz Unterschied kommen vor allem von Eis, Minutenregler und Halten." if abs(diff) >= 2 else "."))
    if tail:
        out.append("**Messung:** " + " ".join(tail))
    return out


ICE_STEP = 2      # = freqlimit.ICE_STEP_HZ (kept here so the texts need no numpy import)
