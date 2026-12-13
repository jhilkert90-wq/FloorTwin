"""The controller's current decision in words ("Warum?" panel of the web dashboard).

``explain(row)`` turns the newest cycle row into a few short German sentences (the dashboard
UI is German).  Each sentence is a dict ``{"key": topic, "text": ...}`` so the page can put the
topic in bold.  Pure function: no I/O.
"""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any, Dict, List, Optional


def _de(v: Any, digits: int = 1) -> str:
    try:
        return f"{float(v):.{digits}f}".replace(".", ",")
    except (TypeError, ValueError):
        return "–"


def _clock(ts: Optional[str], hour: int) -> Optional[int]:
    """Local clock hour ``hour`` hours after the cycle time ``ts``."""
    try:
        t = datetime.fromisoformat(str(ts))
    except (TypeError, ValueError):
        return None
    return (t.astimezone() + timedelta(hours=hour)).hour


def _pauses(sto: Dict[str, Any]) -> List[tuple]:
    heat = sto.get("heat_kw") or []
    out, h0 = [], None
    for h, v in enumerate(heat):
        off = (v or 0.0) < 0.05
        if off and h0 is None:
            h0 = h
        if not off and h0 is not None:
            out.append((h0, h))
            h0 = None
    if h0 is not None:
        out.append((h0, len(heat)))
    return out


def _plan_sentence(row: Dict[str, Any]) -> Optional[Dict[str, str]]:
    sto = row.get("storage") or {}
    c = row.get("C") or {}
    status = sto.get("status")
    if not sto or status is None:
        return None
    if status not in ("ok", "band_violated"):
        return {"key": "Speicherplan", "text": f"nicht nutzbar ({status}) – Regler C regelt ohne Plan."}
    heat = sto.get("heat_kw") or []
    now_kw = heat[0] if heat else None
    parts = []
    all_pauses = _pauses(sto)
    if now_kw is not None and now_kw >= 0.05:
        parts.append(f"heizt jetzt {_de(now_kw)} kW")
    else:
        # 0.65.0: a pause that starts now gets its end, and the fire is named when it carries the room
        first = all_pauses[0] if all_pauses and all_pauses[0][0] == 0 else None
        end = _clock(row.get("ts"), first[1]) if first and first[1] < len(heat) else None
        text = f"pausiert bis {end} Uhr" if end is not None else "pausiert gerade"
        fire = row.get("fire") or {}
        if fire.get("burning") or (fire.get("kw") or 0.0) > 0.05:
            text += " – der Kamin heizt"
        parts.append(text)
    pauses = [p for p in all_pauses if p[0] > 0][:2]
    for h0, h1 in pauses:
        a, b = _clock(row.get("ts"), h0), _clock(row.get("ts"), h1)
        if a is not None and b is not None:
            parts.append(f"Pause {a}–{b} Uhr")
    text = ", ".join(parts)
    if status == "band_violated":
        text += " – das Komfortband wird im Plan verletzt"
    if c.get("source") != "storage":
        text += " (Plan rechnet nur mit, Regler C regelt)"
    return {"key": "Speicherplan", "text": text + "."}


def _hp_sentence(row: Dict[str, Any]) -> Optional[Dict[str, str]]:
    hp = (row.get("C") or {}).get("hp") or {}
    fl = row.get("freqlimit") or {}
    phase = hp.get("phase")
    from .data import hp_state
    if hp_state(row) == "defrost":                  # 0.73.0: not "steht"
        heat = (row.get("meas") or {}).get("power_kw")
        text = "taut ab"
        if heat is not None and float(heat) < 0:
            text += f" – holt {_de(-float(heat))} kW aus dem Estrich zurück"
        if fl.get("status") == "held":
            text += f"; FloorTwin hält die letzte Grenze ({fl.get('hz')} Hz)"
        return {"key": "Wärmepumpe", "text": text + "."}
    if not hp:
        return None
    gm, tgt, start = hp.get("gm_now"), hp.get("gm_target"), hp.get("gm_start")
    if phase == "waiting_for_start":
        return {"key": "Wärmepumpe", "text": f"steht und wartet auf den Start: GM {_de(gm, 0)} bis {_de(start, 0)}"
                                             f" – der Vorlauf wird angehoben, damit sie früher startet."}
    if phase == "stopping":
        return {"key": "Wärmepumpe", "text": "soll ausgehen – der Vorlauf wird gesenkt."}
    hz, cap = fl.get("freq_now_hz"), fl.get("hz")
    heat = (row.get("meas") or {}).get("power_kw")
    if hz == 0 or (hz is None and heat is not None and heat < 0.1):
        # 0.65.0: was "läuft 0 Hz" while the pump stood still
        text = "steht"
        if gm is not None:
            text += f" (GM {_de(gm, 0)}" + (f", Start bei {_de(start, 0)})" if start is not None else ")")
        return {"key": "Wärmepumpe", "text": text + "."}
    push = hp.get("gm_push_k")
    if fl.get("mode") == "cap" and hz is not None and cap is not None and hz <= cap - 3:
        text = f"läuft {hz} Hz unter der Grenze {cap} Hz"
        if tgt is not None:
            text += f" → GM werden auf {_de(tgt, 0)} gezogen"
        if push:
            text += f" (Vorlauf +{_de(push, 2)} K)"
        return {"key": "Wärmepumpe", "text": text + "."}
    if hz is not None:
        text = f"läuft {hz} Hz"
        if cap is not None and fl.get("mode") == "cap":
            text += f" an der Grenze {cap} Hz"
            if int(fl.get("ice_extra_hz") or 0) > 0:
                text += f" (davon +{int(fl['ice_extra_hz'])} Hz wegen Vereisung)"
        if gm is not None:
            text += f", GM {_de(gm, 0)}"
            if tgt is not None:
                text += f" (Ziel {_de(tgt, 0)})"
        return {"key": "Wärmepumpe", "text": text + "."}
    return None


def _room_sentence(row: Dict[str, Any]) -> Optional[Dict[str, str]]:
    m = row.get("meas") or {}
    c = row.get("C") or {}
    room, target = m.get("room"), row.get("target_eff")
    if room is None or target is None:
        return None
    diff = float(room) - float(target)
    where = "im Band" if abs(diff) <= 0.2 else ("zu warm" if diff > 0 else "zu kalt")
    text = f"{_de(room, 2)} °C, Ziel {_de(target)} °C – {where}."
    if c.get("screed") is not None and c.get("slab_target") is not None:
        text += f" Estrich {_de(c['screed'])} → Soll {_de(c['slab_target'])} °C."
    return {"key": "Raum", "text": text}


def _per_hour(br: Dict[str, Any]) -> str:
    """0.77.0: the defrost's cost spread over the cycle, against the heating electricity per hour –
    the cycle COP is already an energy ratio over the whole cycle; this shows why one defrost in
    six hours weighs so much at a low compressor load."""
    try:
        steady, heat_kw = float(br["steady_cop"]), float(br["heat_kw"])
        el_dfr, cyc_min = float(br["defrost_el_kwh"]), float(br["cycle_min"])
    except (KeyError, TypeError, ValueError):
        return ""
    if steady <= 0 or heat_kw <= 0 or cyc_min <= 0:
        return ""
    el_dfr = round(el_dfr, 2)
    back = round(max(0.0, -float(br.get("defrost_heat_kwh") or 0.0)) / steady, 2)
    total = el_dfr + back                         # from the shown parts, so the sum adds up
    extra_kw = total / (cyc_min / 60.0)
    run_kw = heat_kw / steady
    return (f" Pro Stunde gerechnet: eine Abtauung kostet {_de(total, 2)} kWh Strom ({_de(el_dfr, 2)} fürs Abtauen + "
            f"{_de(back, 2)}, um die Wärme aus dem Estrich nachzuheizen), über Ø {_de(cyc_min, 0)} min verteilt "
            f"{_de(extra_kw, 2)} kW zusätzlich zu {_de(run_kw, 2)} kW Heizstrom (+{_de(100.0 * extra_kw / run_kw, 0)} %) "
            "– bei kleiner Leistung wiegt eine Abtauung schwer.")


def cop_sentence(cop: Optional[Dict[str, Any]]) -> Optional[Dict[str, str]]:
    """0.73.0: why the plan's COP is lower than the COP while the heat pump just heats.

    ``cop``: ``plan_cop`` (the plan's COP this hour = learned hourly COP at this outdoor temperature),
    ``outdoor``, ``hz`` and ``br`` (:func:`floortwin.dfprofile.cop_breakdown`, may be None)."""
    if not cop or cop.get("plan_cop") is None:
        return None
    plan, t, br = cop["plan_cop"], cop.get("outdoor"), cop.get("br") or None
    at = f" bei {_de(t)} °C" if t is not None else ""
    src = f"gemessener Stunden-COP{at}"
    src_d = f"gemessenen Stunden-COP{at}"
    if not br or not br.get("steady_cop"):
        text = (f"{_de(plan, 2)} im Plan – {src}, mit Abtauungen, Anläufen und Teillast. Den COP im reinen "
                "Heizbetrieb lernt das Abtau-Profil aus den Zyklen (braucht den Stromzähler der Wärmepumpe).")
        return {"key": "COP", "text": text}
    steady, cyc = br["steady_cop"], br["cycle_cop"]
    hz = f", {cop['hz']} Hz" if cop.get("hz") else ""
    if not br.get("frost"):
        return {"key": "COP", "text": f"{_de(plan, 2)} im Plan ({src}); im reinen Heizbetrieb {_de(steady, 1)} – "
                                      "keine Abtauung bei dieser Temperatur, der Rest sind Anläufe, Teillast und Vorlauf."}
    text = (f"{_de(plan, 2)} im Plan statt {_de(steady, 1)} im reinen Heizbetrieb ({_de(t)} °C{hz}). "
            f"Je Abtauzyklus (Ø {_de(br['cycle_min'], 0)} min) taut die WP {_de(br['defrost_min'], 0)} min ab und holt "
            f"dabei {_de(max(0.0, -float(br['defrost_heat_kwh'])), 2)} kWh aus dem Estrich zurück")
    if br.get("defrost_el_kwh") is not None:
        text += f", das kostet {_de(br['defrost_el_kwh'], 2)} kWh Strom"
    hf, ef = float(br["heat_factor"]), float(br["el_factor"])
    text += (f"; mit der Erholung danach kommen {_de(hf * 100, 0)} % der Wärme an für {_de(ef * 100, 0)} % des Stroms: "
             f"{_de(steady, 1)} × {_de(hf, 2)} ÷ {_de(ef, 2)} = {_de(cyc, 1)} je Zyklus.")
    text += _per_hour(br)
    d = float(plan) - float(cyc)
    if d < -0.15:
        text += f" Der Plan rechnet mit dem {src_d} ({_de(plan, 2)}): darin stecken auch Anläufe, Teillast und höherer Vorlauf."
    elif d > 0.15:
        text += f" Der Plan rechnet mit dem {src_d} ({_de(plan, 2)}), einem Mittel über alle Heizstunden dieser Temperatur."
    else:
        text += f" Das passt zum {src_d}, mit dem der Plan rechnet."
    return {"key": "COP", "text": text}


FALLBACK_DE = {"no plan": "kein gültiger Plan", "fallback": "Beobachter nicht bereit – Heizkurve des Modells",
               "curve_outside_hours": "außerhalb von active_hours – Heizkurve"}


def explain(row: Optional[Dict[str, Any]], lock_minutes: Optional[float] = None,
            cop: Optional[Dict[str, Any]] = None) -> List[Dict[str, str]]:
    """Short sentences on what the controller does now and why."""
    if not row:
        return [{"key": "Noch keine Daten", "text": "der erste Regelzyklus läuft in wenigen Minuten."}]
    out: List[Dict[str, str]] = []
    # 0.69.0: the two warnings of the old status page come first
    if row.get("legacy_lock"):
        wait = f"{_de(lock_minutes, 0)} Minuten lang" if lock_minutes is not None else "eine Weile"
        out.append({"key": "Legacy-Add-on aktiv", "text": "es schreibt noch sensor.ml_heating_state. FloorTwin sendet "
                                                          f"erst, wenn es {wait} nichts mehr geschrieben hat – "
                                                          "Legacy-Add-on stoppen."})
    if row.get("storage_fallback"):
        why = FALLBACK_DE.get(str(row["storage_fallback"]), str(row["storage_fallback"]))
        out.append({"key": "Speicherplan nicht ausgeführt", "text": f"({why}). In diesem Zyklus hält Regler C das "
                                                                    "Ziel ohne Preis-/PV-Offsets."})
    if row.get("blocking"):
        reasons = ", ".join(str(r) for r in row["blocking"]) if isinstance(row["blocking"], list) else str(row["blocking"])
        from .data import hp_state
        kind = {"defrost": "Abtauung", "dhw": "Warmwasser"}.get(hp_state(row))     # 0.73.0
        out.append({"key": "Sperre", "text": (f"{kind} ({reasons})" if kind else reasons)
                    + " – FloorTwin sendet nichts, bis sie endet."})
    elif row.get("grace"):
        out.append({"key": "Nach Sperre", "text": "der letzte Vorlauf wird noch kurz gehalten."})
    if row.get("mode") == "shadow" or row.get("sent") is False and not row.get("blocking"):
        out.append({"key": "Schattenbetrieb", "text": "FloorTwin rechnet mit, sendet aber nichts."})
    m = row.get("meas") or {}
    d = row.get("dhw") or {}
    if m.get("dhw"):
        out.append({"key": "Warmwasser", "text": "wird gerade geladen."})
    elif d.get("status") in ("planned", "go") and d.get("planned_start"):
        try:
            when = datetime.fromisoformat(str(d["planned_start"])).astimezone().strftime("%H:%M")
        except ValueError:
            when = None
        src = {"storage_plan": "Speicherplan", "cheapest": "günstigste Zeit"}.get(d.get("source"))
        if when:
            text = ("Go aktiv, Start " if d.get("status") == "go" else "geplant ") + f"{when} Uhr"
            out.append({"key": "Warmwasser", "text": text + (f" ({src})." if src else ".")})
    if (row.get("observer") or {}).get("airing"):
        out.append({"key": "Lüften", "text": "erkannt – die Störung wird nicht gelernt."})
    fire = row.get("fire") or {}
    held = (f" (Sensor nicht verfügbar – geschätzt ab {_de(fire.get('last_temp'), 0)} °C nach dem gelernten Verlauf)"
            if fire.get("held") else "")                  # 0.74.1
    if fire.get("burning"):
        text = f"brennt seit {_de(fire.get('age_h'))} h: {_de(fire.get('temp'), 0)} °C → {_de(fire.get('kw'))} kW in den Raum"
        if fire.get("remaining_kwh") is not None:
            text += f", erwartet noch ≈ {_de(fire['remaining_kwh'])} kWh in {_de(fire.get('remaining_h'))} h (im Plan berücksichtigt)"
        out.append({"key": "Kamin", "text": text + held + "."})
    elif (fire.get("kw") or 0.0) > 0.05:
        out.append({"key": "Kamin", "text": f"glüht nach: {_de(fire['kw'])} kW in den Raum{held}."})
    for f in (_plan_sentence, _hp_sentence, _room_sentence):
        s = f(row)
        if s:
            out.append(s)
    cs = cop_sentence(cop)
    if cs:
        out.append(cs)
    sto = row.get("storage") or {}
    if sto.get("savings_eur") is not None and sto.get("status") in ("ok", "band_violated"):
        from .data import curve_cost                 # 0.75.0: against heating by the heating curve alone
        cc = curve_cost(sto, row.get("target"))
        tail = (f", gegenüber reiner Heizkurve (ohne Regler, ohne Speicher, ohne PV) {_de(cc['savings_vs_curve_eur'], 2)} €"
                if cc.get("savings_vs_curve_eur") is not None else "")
        out.append({"key": "Ersparnis", "text": f"des Plans gegenüber normaler Regelung: {_de(sto['savings_eur'], 2)} €{tail} "
                                                f"in {len(sto.get('heat_kw') or [])} h."})
    return out
