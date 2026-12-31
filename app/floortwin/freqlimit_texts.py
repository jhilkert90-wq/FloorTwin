"""Status texts of the compressor frequency limit (0.44.0–0.53.2; 0.71.0 moved out of the old
dashboard).  Shown on the Wärmepumpe page of the web dashboard as paragraphs (``freqlimit_block``).
German source texts, translated by :mod:`floortwin.i18n`; ``**bold**`` and `` `code` `` are Markdown.
"""

from __future__ import annotations

from datetime import datetime

from . import config
from .i18n import N_, t
from .report import _f

WHY = {"dhw": N_("Warmwasser läuft"), "no_demand": N_("keine Wärme gewünscht"),
       "no_temperature": N_("keine Außentemperatur"), "no_profile": N_("Verdichterprofil noch nicht gelernt"),
       "defrost": N_("Abtauung – letzte Grenze gehalten"), "inactive": N_("Regelung nicht aktiv")}


def _why(reason) -> str:
    return t(WHY[reason]) if reason in WHY else t("Fehler")


def _pm(v: float) -> str:
    return "+" if float(v) >= 0 else "−"


def window_paragraph(fl: dict) -> str:
    """0.115.0: the heating window – how far it is, its account and what the limit rests on."""
    w = (fl or {}).get("window")
    if not w:
        return ""
    if w.get("minutes") is not None:
        txt = t("**Heizfenster:** seit {a} min, erwartet sind etwa {b} min bis zur nächsten Abtauung", a=w["elapsed_min"],
                b=w["minutes"])
        txt += (t(" (laut Abtau-Countdown der Wärmepumpe).") if w.get("countdown") else t(" (gelernt aus ähnlichen Fenstern).") if float(w.get("similar") or 0.0) >= 0.5
                else t(" (noch kein ähnliches Fenster gelernt)."))
    else:
        txt = t("**Heizfenster:** bei dieser Außentemperatur ohne Abtauung, FloorTwin rechnet immer eine Stunde voraus.")
    miss = float(w.get("miss_kwh") or 0.0)
    if miss >= 0.05:
        txt += t(" Bisher fehlen {kwh} kWh gegenüber dem Plan.", kwh=_f(miss, 2))
    elif miss <= -0.05:
        txt += t(" Bisher kamen {kwh} kWh mehr als geplant.", kwh=_f(-miss, 2))
    if w.get("loss_kwh"):
        txt += t(" Für die nächste Abtauung sind {kwh} kWh eingerechnet.", kwh=_f(w["loss_kwh"], 2))
    end = w.get("end_miss_kwh")
    if w.get("hold") and end is not None:
        txt += t(" Am Ende bleiben voraussichtlich {kwh} kWh Unterschied, deshalb ändert sich die Grenze nicht (erst ab {b} kWh).",
                 kwh=_f(abs(float(end)), 2), b=_budget(w))
    return txt


def _budget(w: dict) -> str:
    """The allowed deviation the cycle decided with (rows before it was an option: 0.5 kWh)."""
    v = float(w.get("budget_kwh") or 0.5)
    return _f(v, 1 if abs(v * 10.0 - round(v * 10.0)) < 1e-6 else 2)


def freqlimit_text(fl: dict, details: bool = True) -> str:
    """Status line of the compressor frequency limit (0.44.0)."""
    if not fl:
        return ""
    hz = fl.get("hz")
    status = fl.get("status")
    if status == "switched_off":
        return t("Verdichtergrenze: aus – Ausgang {hz} Hz (keine Begrenzung).", hz=hz)
    if status in ("released", "error"):
        return t("Verdichtergrenze: freigegeben ({why}) – Ausgang {hz} Hz.", why=_why(fl.get("reason")), hz=hz)
    if status == "held":
        return t("Verdichtergrenze: {hz} Hz ({why}).", hz=hz, why=t(WHY["defrost"]))
    off = fl.get("offset_kw")
    learned = (t(" (inkl. gelernter Korrektur {sign}{kw} kW)", sign=_pm(off), kw=_f(abs(float(off)), 2))
               if off else "")
    if fl.get("mode") == "low":
        core = t("– 20–25 Hz regelt die WP selbst: {wanted} kW brutto gewünscht, weniger als bei {min} Hz ({cap} kW); "
                 "FloorTwin führt nur die Gradminuten flach auf GM-Start − {tol}, die WP läuft bis hinab zu {floor_hz} Hz "
                 "({floor_kw} kW). Braucht es mehr Wärme, gilt wieder die Frequenzgrenze",
                 wanted=_f(fl.get("wanted_kw"), 2), min=freqlimit_min(), cap=_f(fl.get("low_cap_kw"), 2),
                 tol=int(config.HP_FREQ_LIMIT_LOW_GM_TOLERANCE), floor_hz=_f(fl.get("floor_hz"), 0),
                 floor_kw=_f(fl.get("floor_kw"), 2))
    elif fl.get("mode") == "smallest" or (status == "shadow" and (fl.get("would_hz") or 0) <= freqlimit_min()):
        learned_floor = t(" (gelernt)") if fl.get("floor_learned") else ""
        core = t("kleinste Stufe reicht ({wanted} kW brutto gewünscht, kleinste Stufe {floor_kw} kW bei {floor_hz} Hz"
                 "{learned}) – Gradminuten flach", wanted=_f(fl.get("wanted_kw"), 2), floor_kw=_f(fl.get("floor_kw"), 2),
                 floor_hz=_f(fl.get("floor_hz"), 0), learned=learned_floor)
    elif fl.get("window"):
        core = t("für {wanted} kW im Mittel des Heizfensters; bei dieser Frequenz sind {pred} kW zu erwarten – die Grenze bleibt "
                 "stehen, solange die Wärme bis zum Fensterende passt", wanted=_f(fl.get("wanted_kw"), 2),
                 pred=_f(fl.get("predicted_kw"), 2))
    else:
        core = t("für {wanted} kW Wärme (brutto, solange der Verdichter läuft); das Profil gibt bei dieser Frequenz "
                 "{pred} kW{learned} – Gradminuten tief, die Grenze bestimmt die Leistung",
                 wanted=_f(fl.get("wanted_kw"), 2), pred=_f(fl.get("predicted_kw"), 2), learned=learned)
    if details and not fl.get("window"):
        core += ice_text(fl) + trim_text(fl)
    if status == "shadow":
        return t("Verdichtergrenze (nur angezeigt, nicht gesendet): wäre {hz} Hz {core}.", hz=fl.get("would_hz"),
                 core=core)
    return t("Verdichtergrenze: {hz} Hz {core}.", hz=hz, core=core)


TICK_PHASE = {"settled": N_("eingeschwungen"), "settling": N_("schwingt ein"), "start": N_("Startprogramm"),
              "after_defrost": N_("nach der Abtauung"), "defrost": N_("Abtauung"), "off": N_("Verdichter aus")}


def _phase(p) -> str:
    return t(TICK_PHASE[p]) if p in TICK_PHASE else str(p)


def _trim_part(trim: float, article: bool) -> str:
    if trim > 0:
        why = t("die Messung lag darunter – Grenze höher") if article else t("Messung lag darunter – Grenze höher")
    else:
        why = t("die Messung lag darüber – Grenze tiefer") if article else t("Messung lag darüber – Grenze tiefer")
    return t("Leistungsabgleich {sign}{kw} kW ({why})", sign="+" if trim > 0 else "−", kw=_f(abs(trim), 2), why=why)


def trim_text(fl: dict) -> str:
    """0.47.0: the minute loop – heat trim and its phase."""
    trim = float(fl.get("trim_kw") or 0.0)
    tick = fl.get("tick") or {}
    parts = []
    if abs(trim) >= 0.05:
        parts.append(_trim_part(trim, False))
    if tick.get("phase"):
        parts.append(t("Minutenregler: {phase}", phase=_phase(tick["phase"])))
    return "; " + "; ".join(parts) if parts else ""


def ice_paragraph(fl: dict) -> str:
    """0.53.2: the icing as a paragraph – and that it raises the cap so the heat still comes."""
    gap, ref, fac = fl.get("gap_k"), fl.get("gap_ref_k"), fl.get("ice_factor")
    if gap is None or ref is None or fac is None:
        return ""
    pct = (float(fac) - 1.0) * 100.0
    extra = int(fl.get("ice_extra_hz") or 0)
    if pct < -0.5:
        state = t("mehr Eis als üblich, Leistung −{pct} %", pct=_f(abs(pct), 0))
    elif pct > 0.5:
        state = t("Verdampfer freier als üblich, Leistung +{pct} %", pct=_f(pct, 0))
    else:
        state = t("Eis wie üblich")
    txt = t("**Vereisung:** Verdampfer {gap} K unter außen (üblich {ref} K) – {state}.", gap=_f(gap, 1),
            ref=_f(ref, 1), state=state)
    hz = fl.get("would_hz") if fl.get("status") == "shadow" else fl.get("hz")
    if extra > 0:
        txt += (t(" Damit trotzdem genug Wärme kommt, ist die Grenze um {n} Hz angehoben", n=extra)
                + (t(" (ohne Eis wären es {hz} Hz)", hz=int(hz) - extra) if hz is not None else "") + ".")
    elif extra < 0:
        txt += (t(" Weil der Verdampfer freier ist, liegt die Grenze {n} Hz tiefer", n=abs(extra))
                + (t(" (sonst {hz} Hz)", hz=int(hz) - extra) if hz is not None else "") + ".")
    return txt


def learn_paragraph(fl: dict) -> str:
    """0.53.2: the last comparison with the measurement – with the icing it was taken at."""
    ln = (fl or {}).get("learn")
    if not isinstance(ln, dict):
        return ""
    last = ln.get("last") or {}
    if last.get("measured_kw") is not None:
        at = last.get("at")
        when = datetime.fromtimestamp(float(at)).astimezone().strftime("%H:%M") if at else t("zuletzt")
        ld = ln.get("last_defrost")
        before = t(" (vor der letzten Abtauung)") if at and ld and float(at) < float(ld) else ""
        fac = last.get("ice_factor")
        pred = last.get("predicted_kw")
        ice = ""
        if fac and pred is not None and abs(float(fac) - 1.0) >= 0.03:
            pct = (float(fac) - 1.0) * 100.0
            ice = t(" (mit Vereisung {sign}{pct} %, eisfrei {kw} kW)", sign=_pm(pct), pct=_f(abs(pct), 0),
                    kw=_f(float(pred) / float(fac), 2))
        err = float(last.get("error_kw") or 0.0)
        verdict = (t("übernommen, Korrektur jetzt {kw} kW", kw=_f(last.get("offset_kw"), 2)) if last.get("changed")
                   else t("im Totband – nichts geändert"))
        part = t("{when}{before}: gemessen {meas} kW bei {hz} Hz, laut Profil {pred} kW{ice} → {sign}{err} kW, {verdict}.",
                 when=when, before=before, meas=_f(last["measured_kw"], 2), hz=_f(last.get("freq_hz"), 0),
                 pred=_f(pred, 2), ice=ice, sign=_pm(err), err=_f(abs(err), 2), verdict=verdict)
    else:
        part = t("noch kein Abgleich.")
    blocked = ln.get("blocked")
    now_part = ""
    if ln.get("ref_hz") is not None and (ln.get("steady_min") or blocked != "freq_change"):
        now_part = t(" Jetzt: eingeschwungen seit {min} min bei {hz} Hz, nächster Abgleich in ~{next} min.",
                     min=_f(ln.get("steady_min"), 0), hz=_f(ln["ref_hz"], 0), next=_f(ln.get("next_in_min"), 0))
    elif blocked:
        left = ln.get("start_left_min")
        wait = t(LEARN_WAIT[blocked]) if blocked in LEARN_WAIT else str(blocked)
        now_part = t(" Jetzt: wartet – {wait}.", wait=wait.format(
            left=t(", noch {n} min", n=_f(left, 0)) if left is not None else ""))
    return t("**Abgleich mit der Messung:** ") + part + now_part


def freqlimit_block(fl: dict) -> list:
    """0.53.2: the compressor cap as paragraphs (cap, icing, minute loop, comparison, smallest
    frequency) instead of one long line."""
    if not fl:
        return []
    head = freqlimit_text(fl, details=False)
    word = t("Verdichtergrenze")
    head = head.replace(word, f"**{word}**", 1)
    out = [head + freqlimit_control_text(fl)]
    if fl.get("window"):
        out.append(window_paragraph(fl))
    elif fl.get("status") in ("limiting", "shadow"):
        ice = ice_paragraph(fl)
        if ice:
            out.append(ice)
        tick = fl.get("tick") or {}
        trim = float(fl.get("trim_kw") or 0.0)
        parts = []
        if tick.get("phase"):
            parts.append(_phase(tick["phase"]))
        if abs(trim) >= 0.05:
            parts.append(_trim_part(trim, True))
        if parts:
            out.append(t("**Minutenregler:** {parts}.", parts="; ".join(parts)))
    lp = learn_paragraph(fl)
    if lp:
        out.append(lp)
    floors = ((fl.get("learn") or {}).get("floor") or {}) if isinstance(fl.get("learn"), dict) else {}
    if floors:
        out.append(t("**Kleinste Frequenz gelernt:** {list}.", list=", ".join(
            f"{_f(float(k), 0)} °C {_f(v, 0)} Hz" for k, v in floors.items())))
    return out


def ice_text(fl: dict) -> str:
    """0.46.0: icing from the evaporator – its effect on the heat and the cap."""
    gap, ref, fac = fl.get("gap_k"), fl.get("gap_ref_k"), fl.get("ice_factor")
    if gap is None or ref is None or fac is None:
        return ""
    pct = (float(fac) - 1.0) * 100.0
    extra = int(fl.get("ice_extra_hz") or 0)
    cap = t(", Grenze {sign}{n} Hz", sign=_pm(extra), n=abs(extra)) if extra else ""
    state = (t("mehr Eis als im Mittel") if pct < -0.5 else
             (t("Verdampfer frei") if pct > 0.5 else t("Eis wie im Mittel")))
    return t("; Vereisung: Verdampfer {gap} K unter außen (Mittel {ref} K) – {state}, Leistung {sign}{pct} %{cap}",
             gap=_f(gap, 1), ref=_f(ref, 1), state=state, sign=_pm(pct), pct=_f(abs(pct), 0), cap=cap)


LEARN_WAIT = {"start": N_("Verdichter erst kurz an (Startprogramm{left})"), "dhw": N_("Warmwasser läuft"),
              "defrost": N_("Abtauung"), "after_defrost": N_("nach der Abtauung (Verdichter läuft frei hoch)"),
              "off": N_("Verdichter aus"), "freq_change": N_("Frequenz hat sich geändert"),
              "no_data": N_("keine Leistungsmessung"), "inactive": N_("Regelung nicht aktiv"),
              "blocked": N_("gesperrt")}


def freqlimit_control_text(fl: dict) -> str:
    """0.45.0: what happened with the control entity."""
    ent = fl.get("control_entity")
    if not ent:
        return ""
    if fl.get("control_written") is not None:
        return t(" → `{ent}` auf {hz} Hz gesetzt.", ent=ent, hz=_f(fl["control_written"], 0))
    skipped = str(fl.get("control_skipped") or "")
    if skipped.startswith("shadow"):
        return t(" → `{ent}` nicht gesetzt (Shadow, würde {hz} Hz schreiben).", ent=ent, hz=skipped.rsplit(" ", 1)[-1])
    if skipped == "unchanged":
        return t(" → `{ent}` steht schon auf {hz} Hz.", ent=ent, hz=_f(fl.get("control_state"), 0))
    if skipped == "error":
        return t(" → `{ent}` konnte nicht gesetzt werden (siehe Log).", ent=ent)
    return t(" → `{ent}` wird nicht gesteuert (Begrenzung aus).", ent=ent)


def freqlimit_min() -> int:
    return int(config.HP_FREQ_LIMIT_MIN_HZ)


def _sg(v: float, digits: int = 2) -> str:
    return _pm(v) + _f(abs(float(v)), digits)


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
    if status == "switched_off":
        return [t("**Verdichtergrenze aus:** FloorTwin begrenzt die Frequenz nicht, die Wärmepumpe regelt sie selbst.")]
    if status == "held":
        return [t("**Abtauung:** die Wärmepumpe taut gerade ab und holt dabei Wärme aus dem Estrich zurück. Die Grenze "
                  "bleibt bei {hz} Hz, bis sie wieder heizt – danach läuft sie ohne neue Rechnung weiter, die Erholung "
                  "nach der Abtauung zählt nicht als Abweichung.", hz=fl.get("hz"))]
    if status in ("released", "error"):
        reason = fl.get("reason")
        why = t(WHY[reason]) if reason in WHY and reason != "defrost" else t("Fehler")
        return [t("**Grenze freigegeben** ({why}): {hz} Hz, die Wärmepumpe regelt selbst.", why=why, hz=fl.get("hz"))]
    out = []
    wanted = fl.get("wanted_kw")
    if fl.get("window"):
        return _window_chain(fl) + _measured_tail(row, fl)
    net, gross, dfac = c.get("plan_net_kw"), c.get("power_kw"), c.get("defrost_factor")
    if c.get("source") == "storage" and net is not None and dfac:
        txt = t("**1. Wärme:** der Speicherplan will {net} kW netto – gerechnet über ganze Abtauzyklen. Jede Abtauung "
                "holt Wärme aus dem Estrich zurück, laut Abtau-Profil kommen bei {temp} °C nur {pct} % der "
                "Verdichterwärme an. Solange der Verdichter läuft, muss er deshalb {gross} kW bringen "
                "({net} ÷ {fac}).", net=_f(net, 2), temp=_f(temp, 1), pct=_f(float(dfac) * 100, 0),
                gross=_f(gross, 2), fac=_f(dfac, 2))
    elif c.get("source") == "storage" and net is not None:
        txt = t("**1. Wärme:** der Speicherplan will {net} kW (ohne Abtau-Zuschlag).", net=_f(net, 2))
    else:
        txt = t("**1. Wärme:** Regler C will {kw} kW.", kw=_f(wanted, 2))
    if wanted is not None and gross is not None and abs(float(wanted) - float(gross)) >= 0.05:
        txt += t(" Für die Grenze zählen {kw} kW (höchstens, was die WP gerade bringen kann).", kw=_f(wanted, 2))
    out.append(txt)
    trim = float(fl.get("trim_kw") or 0.0)
    if abs(trim) >= 0.05:
        out.append(t("**2. Minutenregler:** die gemessene Wärme lag darunter – {trim} kW → {kw} kW.", trim=_sg(trim),
                     kw=_f(float(wanted or 0.0) + trim, 2)) if trim > 0 else
                   t("**2. Minutenregler:** die gemessene Wärme lag darüber – {trim} kW → {kw} kW.", trim=_sg(trim),
                     kw=_f(float(wanted or 0.0) + trim, 2)))
    if fl.get("mode") in ("smallest", "low"):
        out.append(t("**3. Kleinste Stufe reicht:** {kw} kW bei {hz} Hz sind mindestens so viel wie gewünscht. "
                     "FloorTwin hält die Gradminuten flach, die Wärmepumpe läuft auf ihrer kleinsten Frequenz.",
                     kw=_f(fl.get("floor_kw"), 2), hz=_f(fl.get("floor_hz"), 0)))
    else:
        hz = int(fl.get("would_hz") if status == "shadow" else fl.get("hz") or 0)
        extra = int(fl.get("ice_extra_hz") or 0)
        base = fl.get("base_hz")
        base = int(base) if base is not None else hz - extra
        full = int(fl["ice_full_hz"]) if fl.get("ice_full_hz") is not None else extra
        off = fl.get("offset_kw")
        corr = t(", mit der gelernten Korrektur {kw} kW", kw=_sg(off)) if off and abs(float(off)) >= 0.01 else ""
        bkw = fl.get("base_kw")
        out.append(t("**3. Leistungsprofil:** bei {temp} °C bringt der Verdichter das mit {hz} Hz", temp=_f(temp, 1),
                     hz=base)
                   + (t(" ({kw} kW laut Profil{corr})", kw=_f(bkw, 2), corr=corr) if bkw is not None else corr)
                   + t(". Das Profil gilt für die übliche Vereisung bei dieser Temperatur."))
        gap, ref, fac = fl.get("gap_k"), fl.get("gap_ref_k"), fl.get("ice_factor")
        if gap is None or ref is None or fac is None:
            out.append(t("**4. Vereisung:** keine Verdampfertemperatur – keine Korrektur."))
        else:
            pct = (1.0 - float(fac)) * 100.0
            d = float(gap) - float(ref)
            per_k = t(" (gelernt: {pct} % je K)", pct=_f(pct / d, 1)) if abs(d) >= 0.2 and abs(pct) >= 0.5 else ""
            if pct > 0.5:
                txt = t("**4. Vereisung:** der Verdampfer ist {gap} K kälter als außen, üblich sind {ref} K. Das Eis "
                        "isoliert ihn, die Wärmepumpe holt bei gleicher Frequenz {pct} % weniger Wärme{per_k}",
                        gap=_f(gap, 1), ref=_f(ref, 1), pct=_f(pct, 0), per_k=per_k)
                if bkw is not None:
                    txt += t(" – {kw} statt {base} kW", kw=_f(float(bkw) * float(fac), 2), base=_f(bkw, 2))
                txt += t(". Damit trotzdem genug ankommt, braucht sie {hz} Hz ({sign}{n} Hz)", hz=base + full,
                         sign=_pm(full), n=abs(full))
                if extra < full:
                    txt += t("; die Grenze steigt aber höchstens {step} Hz je Regelzyklus, jetzt +{n} Hz – so springt "
                             "sie nicht bei einem kurzen Ausreißer der Verdampfertemperatur", step=ICE_STEP, n=extra)
                out.append(txt + f" → {base + extra} Hz.")
            elif pct < -0.5:
                out.append(t("**4. Vereisung:** der Verdampfer ist nur {gap} K kälter als außen (üblich {ref} K), er ist "
                             "freier als im Profil: {pct} % mehr Wärme{per_k}. Die Grenze liegt deshalb {n} Hz tiefer "
                             "→ {hz} Hz.", gap=_f(gap, 1), ref=_f(ref, 1), pct=_f(-pct, 0), per_k=per_k,
                             n=abs(extra), hz=base + extra))
            else:
                out.append(t("**4. Vereisung:** wie üblich (Verdampfer {gap} K unter außen) – keine Korrektur.",
                             gap=_f(gap, 1)))
        want = fl.get("want_hz")
        if fl.get("kept") and want is not None:
            out.append(t("**5. Halten:** {want} Hz weichen weniger als 2 Hz von der gehaltenen Grenze ab, die noch keine "
                         "30 min alt ist – es bleibt bei {hz} Hz, damit die Wärmepumpe nicht ständig nachregelt.",
                         want=want, hz=hz))
        else:
            out.append(t("**5. Grenze:** {hz} Hz", hz=hz)
                       + (t(" (nur angezeigt, im Schattenbetrieb nicht gesendet).") if status == "shadow" else "."))
    return out + _measured_tail(row, fl)


def _measured_tail(row: dict, fl: dict) -> list:
    """What the heat pump does now, against the limit and against the plan."""
    now_hz, status = fl.get("freq_now_hz"), fl.get("status")
    tail = []
    if now_hz is not None:
        tail.append(t("Die Wärmepumpe läuft jetzt mit {hz} Hz", hz=now_hz)
                    + (t(" und bringt {kw} kW", kw=_f(fl.get("delivered_kw"), 2)) if fl.get("delivered_kw") is not None
                       else "") + ".")
    cap = int(fl.get("would_hz") if status == "shadow" else fl.get("hz") or 0)
    above = fl.get("above_min")
    if now_hz is not None and above is not None and status == "limiting" and int(now_hz) > cap + 2:
        # 0.82.2: the NIBE follows a lower limit only slowly (owner's log: median 10 min)
        ev, ev_min = fl.get("last_event"), fl.get("last_event_min")
        if ev in EVENT and ev_min is not None and int(ev_min) <= ABOVE_CALM_MIN:
            tail.append(t("Sie liegt noch {n} Hz über der Grenze von {cap} Hz: nach {what} vor {m} min kommt die NIBE nur "
                          "langsam herunter, meist innerhalb von 10 min.", n=int(now_hz) - cap, cap=cap, what=t(EVENT[ev]),
                          m=int(ev_min)))
        elif int(above) > ABOVE_CALM_MIN:
            tail.append(t("Sie liegt seit {m} min {n} Hz über der Grenze von {cap} Hz – kommt die Grenze bei der "
                          "Wärmepumpe an? Bitte die Automation prüfen, die sie überträgt.", m=int(above),
                          n=int(now_hz) - cap, cap=cap))
        else:
            tail.append(t("Sie liegt {n} Hz über der Grenze von {cap} Hz; die NIBE folgt einer Grenze nur langsam.",
                          n=int(now_hz) - cap, cap=cap))
    sto = row.get("storage") or {}
    plan_hz = (sto.get("freq_hz") or [None])[0]
    if plan_hz is not None and fl.get("mode") == "cap":
        diff = cap - int(plan_hz)
        q_h, t_h = (sto.get("heat_kw") or [None])[0], (sto.get("outdoor") or [None])[0]
        basis = (t(" für {kw} kW im Stundenmittel bei {temp} °C laut Vorhersage", kw=_f(q_h, 2), temp=_f(t_h, 1))
                 if q_h is not None and t_h is not None else "")
        tail.append((t("Der Plan rechnet für die ganze Stunde mit {hz} Hz{basis}", hz=plan_hz, basis=basis) if fl.get("window") else
                     t("Der Plan rechnet für die ganze Stunde mit {hz} Hz{basis} – ohne Minutenregler und Vereisung",
                       hz=plan_hz, basis=basis))
                    + ("." if abs(diff) < 2 else _window_difference(row, fl, cap, diff) if fl.get("window") else
                       t("; die Grenze ({cap} Hz) gilt für die Wärme dieses Zyklus, daher {n} Hz Unterschied.",
                         cap=cap, n=abs(diff))))
    return [t("**Messung:** ") + " ".join(tail)] if tail else []


def _window_difference(row: dict, fl: dict, cap: int, diff: int) -> str:
    """0.119.0: why the limit of the calm control differs from the plan's frequency (owner: "26 Hz, is that right?")."""
    w, c, why = fl["window"], row.get("C") or {}, []
    if diff < 0 and c.get("soft_start") and c.get("soft_start_from_kw") is not None:
        why.append(t("die Wärme steigt langsam an, jetzt {a} statt {b} kW", a=_f(c.get("soft_start_kw"), 2), b=_f(c["soft_start_from_kw"], 2)))
    miss = float(w.get("miss_kwh") or 0.0)
    if diff < 0 and miss <= -0.05:
        why.append(t("es kamen schon {kwh} kWh zu viel", kwh=_f(-miss, 2)))
    if diff > 0 and miss >= 0.05:
        why.append(t("es fehlen noch {kwh} kWh", kwh=_f(miss, 2)))
    if w.get("hold"):
        why.append(t("die Grenze bleibt stehen, solange am Ende weniger als {b} kWh abweichen", b=_budget(w)))
    txt = t(". Die Grenze ({cap} Hz) liegt {n} Hz darunter", cap=cap, n=-diff) if diff < 0 else \
        t(". Die Grenze ({cap} Hz) liegt {n} Hz darüber", cap=cap, n=diff)
    return txt + (": " + ", ".join(why) if why else "") + "."


def _window_chain(fl: dict) -> list:
    """0.115.0: the frequency of a heating window, step by step."""
    w = fl["window"]
    out = [t("**1. Wärme:** {net} kW sollen ankommen, Abtauungen eingerechnet.", net=_f(w["net_kw"], 2))]
    if w.get("minutes") is not None:
        out.append(t("**2. Heizfenster:** es läuft seit {a} min und dauert etwa {b} min. Bei der Rechnung zählen die nächsten {c} min "
                     "und die {kwh} kWh, die Abtauung und Erholung kosten.", a=w["elapsed_min"], b=w["minutes"], c=w["rest_min"],
                     kwh=_f(w["loss_kwh"], 2)) + (t(" Die Dauer kommt vom Abtau-Countdown der Wärmepumpe.") if w.get("countdown") else ""))
    else:
        out.append(t("**2. Heizfenster:** bei dieser Außentemperatur taut die Wärmepumpe nicht ab, es zählen die nächsten {c} min.",
                     c=w["rest_min"]))
    miss = float(w.get("miss_kwh") or 0.0)
    if abs(miss) >= 0.05:
        out.append(t("**3. Konto:** bisher fehlen {kwh} kWh, sie kommen dazu.", kwh=_f(miss, 2)) if miss > 0 else
                   t("**3. Konto:** bisher kamen {kwh} kWh zu viel, sie werden abgezogen.", kwh=_f(-miss, 2)))
    else:
        out.append(t("**3. Konto:** Plan und gelieferte Wärme stimmen überein."))
    hz = int(fl.get("would_hz") if fl.get("status") == "shadow" else fl.get("hz") or 0)
    pct = (float(w["factor"]) - 1.0) * 100.0
    if fl.get("mode") in ("low", "smallest"):
        txt = t("**4. Frequenz:** im Mittel sind {kw} kW nötig, dafür reicht die kleinste Stufe (Grenze {hz} Hz).", kw=_f(w["kw"], 2), hz=hz)
    else:
        need = w.get("need_kw")                        # 0.119.0: what is needed now, not at the last choice
        txt = t("**4. Frequenz:** im Mittel sind jetzt {need} kW nötig. Die Grenze von {hz} Hz wurde für {kw} kW gewählt.",
                need=_f(need, 2), kw=_f(w["kw"], 2), hz=hz) if need is not None and abs(float(need) - float(w["kw"])) >= 0.05 else \
            t("**4. Frequenz:** im Mittel sind {kw} kW nötig, das sind {hz} Hz.", kw=_f(w["kw"], 2), hz=hz)
    if abs(pct) >= 1.0:
        txt += t(" In ähnlichen Fenstern kam {sign}{pct} % Wärme gegenüber dem Profil, das ist berücksichtigt.", sign=_pm(pct),
                 pct=_f(abs(pct), 0))
    out.append(txt)
    if w.get("hold") and w.get("end_miss_kwh") is not None:
        out.append(t("**5. Halten:** bis zum Fensterende bleiben voraussichtlich {kwh} kWh Unterschied. Die Grenze ändert sich erst ab "
                     "{b} kWh. Anfangs mehr und später weniger Wärme ist eingeplant.", kwh=_f(abs(float(w["end_miss_kwh"])), 2),
                     b=_budget(w)))
    else:
        out.append(t("**5. Neu gewählt:** die Grenze bleibt nun möglichst bis zur nächsten Abtauung stehen."))
    return out


ICE_STEP = 2      # = freqlimit.ICE_STEP_HZ (kept here so the texts need no numpy import)
ABOVE_CALM_MIN = 30        # 0.82.2: above the limit this long after an event is normal
EVENT = {"start": N_("dem Start"), "dhw": N_("dem Warmwasser"), "defrost": N_("der Abtauung"),
         "lowered": N_("dem Senken der Grenze")}
