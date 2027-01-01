"""The controller's current decision in words ("Warum?" panel of the web dashboard).

``explain(row)`` turns the newest cycle row into a few short sentences in the request's language
(German source texts, translated by :mod:`floortwin.i18n`).  Each sentence is a dict
``{"key": topic, "text": ...}`` so the page can put the topic in bold.  Pure function: no I/O.
"""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any, Dict, List, Optional

from .. import outputs, standstill
from ..i18n import N_, t
from ..i18n import num as _de


def _clock(ts: Optional[str], hour: int) -> Optional[int]:
    """Local clock hour ``hour`` hours after the cycle time ``ts``."""
    try:
        when = datetime.fromisoformat(str(ts))
    except (TypeError, ValueError):
        return None
    return (when.astimezone() + timedelta(hours=hour)).hour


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


def _item(key: str, text: str) -> Dict[str, str]:
    return {"key": t(key), "text": text}


def _plan_sentence(row: Dict[str, Any]) -> Optional[Dict[str, str]]:
    sto = row.get("storage") or {}
    c = row.get("C") or {}
    status = sto.get("status")
    if not sto or status is None:
        return None
    if status not in ("ok", "band_violated"):
        return _item("Speicherplan", t("nicht nutzbar ({status}) – Regler C regelt ohne Plan.", status=status))
    heat = sto.get("heat_kw") or []
    now_kw = heat[0] if heat else None
    parts = []
    all_pauses = _pauses(sto)
    own = c.get("source") == "C"                      # 0.125.0: the plan only runs along
    if now_kw is not None and now_kw >= 0.05:
        parts.append(t("würde jetzt mit {kw} kW heizen", kw=_de(now_kw)) if own else t("heizt jetzt {kw} kW", kw=_de(now_kw)))
    elif own:
        parts.append(t("würde jetzt pausieren"))
    else:
        # 0.65.0: a pause that starts now gets its end, and the fire is named when it carries the room
        first = all_pauses[0] if all_pauses and all_pauses[0][0] == 0 else None
        end = _clock(row.get("ts"), first[1]) if first and first[1] < len(heat) else None
        text = t("pausiert bis {end} Uhr", end=end) if end is not None else t("pausiert gerade")
        fire = row.get("fire") or {}
        if fire.get("burning") or (fire.get("kw") or 0.0) > 0.05:
            text += t(" – der Kamin heizt")
        parts.append(text)
    pauses = [p for p in all_pauses if p[0] > 0][:2]
    for h0, h1 in pauses:
        a, b = _clock(row.get("ts"), h0), _clock(row.get("ts"), h1)
        if a is not None and b is not None:
            parts.append(t("Pause {a}–{b} Uhr", a=a, b=b))
    text = ", ".join(parts)
    if status == "band_violated":
        below = sto.get("below_band_k")                 # 0.109.1; 0: only an upper limit
        text += (t(" – der Raum liegt im Plan bis zu {k} K unter dem Komfortband", k=_de(max(below, 0.01), 2)) if below
                 else t(" – das Komfortband wird im Plan verletzt"))
    if c.get("source") != "storage":
        text += t(" (rechnet nur mit, steuert nicht)")
    return _item("Speicherplan", text + ".")


def _c_sentence(row: Dict[str, Any]) -> Optional[Dict[str, str]]:
    """0.125.0: what controller C wants while it is in charge, and why the heat pump gives more."""
    c = row.get("C") or {}
    if c.get("source") != "C" or c.get("power_kw") is None:
        return None
    want, target = float(c["power_kw"]), row.get("target_eff")
    text = t("steuert die Heizung und hält den Raum auf {t} °C.", t=_de(target))
    if c.get("off") or want <= 0.0:
        return _item("Regler C", text + " " + t("Gerade ist keine Wärme nötig."))
    text += " " + t("Nötig sind jetzt {kw} kW.", kw=_de(want))
    hp = c.get("hp") or {}
    got = hp.get("delivered_kw")
    if hp.get("phase") == "running" and got is not None and float(got) > want + 0.3:
        text += " " + t("Die Wärmepumpe bringt {kw} kW. Ist das schon ihre kleinste Leistung, läuft sie weiter, "
                        "bis der Estrich warm genug ist, und macht dann Pause.", kw=_de(got))
    return _item("Regler C", text)


def _hp_sentence(row: Dict[str, Any]) -> Optional[Dict[str, str]]:
    hp = (row.get("C") or {}).get("hp") or {}
    fl = row.get("freqlimit") or {}
    phase = hp.get("phase")
    from .data import hp_state
    if hp_state(row) == "defrost":                  # 0.73.0: not "steht"
        heat = (row.get("meas") or {}).get("power_kw")
        text = t("taut ab")
        if heat is not None and float(heat) < 0:
            text += t(" – holt {kw} kW aus dem Estrich zurück", kw=_de(-float(heat)))
        if fl.get("status") == "held":
            text += t("; FloorTwin hält die letzte Grenze ({hz} Hz)", hz=fl.get("hz"))
        return _item("Wärmepumpe", text + ".")
    if not hp:
        return None
    gm, tgt, start = hp.get("gm_now"), hp.get("gm_target"), hp.get("gm_start")
    if phase == "waiting_for_start" and hp.get("comfort_start"):
        cs = row.get("comfort_start") or {}
        return _item("Wärmepumpe", t("Notstart: Der Raum würde ohne Heizen unter die Bandgrenze von {edge} °C fallen – "
                                     "Vorlauf auf dem Maximum, bis sie startet (GM {gm} bis {start}).",
                                     edge=_de(cs.get("edge"), 2), gm=_de(gm, 0), start=_de(start, 0)))
    if phase == "waiting_for_start":
        return _item("Wärmepumpe", t("steht und wartet auf den Start: GM {gm} bis {start} – der Vorlauf wird "
                                     "angehoben, damit sie früher startet.", gm=_de(gm, 0), start=_de(start, 0)))
    if phase == "stopping":
        return _item("Wärmepumpe", t("soll ausgehen – der Vorlauf wird gesenkt."))
    hz, cap = fl.get("freq_now_hz"), fl.get("hz")
    heat = (row.get("meas") or {}).get("power_kw")
    if hz == 0 or (hz is None and heat is not None and heat < 0.1):
        # 0.65.0: was "läuft 0 Hz" while the pump stood still
        text = t("steht")
        if gm is not None:
            text += (t(" (GM {gm}, Start bei {start})", gm=_de(gm, 0), start=_de(start, 0)) if start is not None
                     else t(" (GM {gm})", gm=_de(gm, 0)))
        return _item("Wärmepumpe", text + ".")
    push = hp.get("gm_push_k")
    if fl.get("mode") == "cap" and hz is not None and cap is not None and hz <= cap - 3:
        text = t("läuft {hz} Hz unter der Grenze {cap} Hz", hz=hz, cap=cap)
        if tgt is not None:
            text += t(" → GM werden auf {gm} gezogen", gm=_de(tgt, 0))
        if push:
            text += t(" (Vorlauf +{k} K)", k=_de(push, 2))
        return _item("Wärmepumpe", text + ".")
    if hz is not None:
        text = t("läuft {hz} Hz", hz=hz)
        if cap is not None and fl.get("mode") == "cap":
            text += t(" an der Grenze {cap} Hz", cap=cap)
            if fl.get("window"):
                text += t(" (gilt für das ganze Heizfenster)")
            elif int(fl.get("ice_extra_hz") or 0) > 0:
                text += t(" (davon +{hz} Hz wegen Vereisung)", hz=int(fl["ice_extra_hz"]))
        if gm is not None:
            text += t(", GM {gm}", gm=_de(gm, 0))
            if tgt is not None:
                text += t(" (Ziel {gm})", gm=_de(tgt, 0))
        if hp.get("setpoint_kept"):
            text += t(", der Vorlauf-Sollwert bleibt stehen")
        return _item("Wärmepumpe", text + ".")
    return None


def _room_sentence(row: Dict[str, Any]) -> Optional[Dict[str, str]]:
    m = row.get("meas") or {}
    c = row.get("C") or {}
    room, target = m.get("room"), row.get("target_eff")
    if room is None or target is None:
        return None
    diff = float(room) - float(target)
    where = t("im Band") if abs(diff) <= 0.2 else (t("zu warm") if diff > 0 else t("zu kalt"))
    text = t("{room} °C, Ziel {target} °C – {where}.", room=_de(room, 2), target=_de(target), where=where)
    if c.get("screed") is not None and c.get("slab_target") is not None:
        text += t(" Estrich {screed} → Soll {slab} °C.", screed=_de(c["screed"]), slab=_de(c["slab_target"]))
    return _item("Raum", text)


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
    return t(" Pro Stunde gerechnet: eine Abtauung kostet {total} kWh Strom ({el} fürs Abtauen + {back}, um die "
             "Wärme aus dem Estrich nachzuheizen), über Ø {mins} min verteilt {extra} kW zusätzlich zu {run} kW "
             "Heizstrom (+{pct} %) – bei kleiner Leistung wiegt eine Abtauung schwer.",
             total=_de(total, 2), el=_de(el_dfr, 2), back=_de(back, 2), mins=_de(cyc_min, 0),
             extra=_de(extra_kw, 2), run=_de(run_kw, 2), pct=_de(100.0 * extra_kw / run_kw, 0))


def cop_sentence(cop: Optional[Dict[str, Any]]) -> Optional[Dict[str, str]]:
    """0.73.0: why the plan's COP is lower than the COP while the heat pump just heats.

    ``cop``: ``plan_cop`` (the plan's COP this hour = learned hourly COP at this outdoor temperature),
    ``outdoor``, ``hz`` and ``br`` (:func:`floortwin.dfprofile.cop_breakdown`, may be None)."""
    if not cop or cop.get("plan_cop") is None:
        return None
    plan, out_t, br = cop["plan_cop"], cop.get("outdoor"), cop.get("br") or None
    src = (t("gemessener Stunden-COP bei {t} °C", t=_de(out_t)) if out_t is not None
           else t("gemessener Stunden-COP"))
    src_d = (t("gemessenen Stunden-COP bei {t} °C", t=_de(out_t)) if out_t is not None
             else t("gemessenen Stunden-COP"))
    if not br or not br.get("steady_cop"):
        return _item("COP", t("{plan} im Plan – {src}, mit Abtauungen, Anläufen und Teillast. Den COP im reinen "
                              "Heizbetrieb lernt das Abtau-Profil aus den Zyklen (braucht den Stromzähler der "
                              "Wärmepumpe).", plan=_de(plan, 2), src=src))
    steady, cyc = br["steady_cop"], br["cycle_cop"]
    hz = f", {cop['hz']} Hz" if cop.get("hz") else ""
    if not br.get("frost"):
        return _item("COP", t("{plan} im Plan ({src}); im reinen Heizbetrieb {steady} – keine Abtauung bei dieser "
                              "Temperatur, der Rest sind Anläufe, Teillast und Vorlauf.",
                              plan=_de(plan, 2), src=src, steady=_de(steady, 1)))
    text = t("{plan} im Plan statt {steady} im reinen Heizbetrieb ({t} °C{hz}). Je Abtauzyklus (Ø {cyc_min} min) "
             "taut die WP {dfr_min} min ab und holt dabei {back} kWh aus dem Estrich zurück",
             plan=_de(plan, 2), steady=_de(steady, 1), t=_de(out_t), hz=hz, cyc_min=_de(br["cycle_min"], 0),
             dfr_min=_de(br["defrost_min"], 0), back=_de(max(0.0, -float(br["defrost_heat_kwh"])), 2))
    if br.get("defrost_el_kwh") is not None:
        text += t(", das kostet {el} kWh Strom", el=_de(br["defrost_el_kwh"], 2))
    hf, ef = float(br["heat_factor"]), float(br["el_factor"])
    text += t("; mit der Erholung danach kommen {hp} % der Wärme an für {ep} % des Stroms: "
              "{steady} × {hf} ÷ {ef} = {cyc} je Zyklus.",
              hp=_de(hf * 100, 0), ep=_de(ef * 100, 0), steady=_de(steady, 1), hf=_de(hf, 2), ef=_de(ef, 2),
              cyc=_de(cyc, 1))
    text += _per_hour(br)
    d = float(plan) - float(cyc)
    if d < -0.15:
        text += t(" Der Plan rechnet mit dem {src} ({plan}): darin stecken auch Anläufe, Teillast und höherer Vorlauf.",
                  src=src_d, plan=_de(plan, 2))
    elif d > 0.15:
        text += t(" Der Plan rechnet mit dem {src} ({plan}), einem Mittel über alle Heizstunden dieser Temperatur.",
                  src=src_d, plan=_de(plan, 2))
    else:
        text += t(" Das passt zum {src}, mit dem der Plan rechnet.", src=src_d)
    return _item("COP", text)


FALLBACK_DE = {"no plan": N_("kein gültiger Plan"), "fallback": N_("Beobachter nicht bereit – Heizkurve des Modells"),
               "curve_outside_hours": N_("außerhalb von active_hours – Heizkurve"), "observer not ready": N_("Beobachter nicht bereit")}


STILL = {                       # 0.134.0: a room sensor without a new value for hours, by what follows (standstill.consequence)
    "room": N_("{e} hat seit {h} h keinen neuen Wert, vielleicht ist die Batterie leer. Der Raum zählt nicht mit, bis sich der Wert wieder ändert."),
    "curve": N_("{e} hat seit {h} h keinen neuen Wert, vielleicht ist die Batterie leer. FloorTwin heizt nach der gelernten Heizkurve, bis sich der Wert wieder ändert."),
    "value": N_("{e} hat seit {h} h keinen neuen Wert, vielleicht ist die Batterie leer. FloorTwin rechnet mit dem alten Wert weiter, weil die Heizkurve als Ersatz "
                "ausgeschaltet ist (fallback_room_missing_min = 0).")}


def explain(row: Optional[Dict[str, Any]], lock_minutes: Optional[float] = None,
            cop: Optional[Dict[str, Any]] = None) -> List[Dict[str, str]]:
    """Short sentences on what the controller does now and why."""
    if not row:
        return [_item("Noch keine Daten", t("der erste Regelzyklus läuft in wenigen Minuten."))]
    out: List[Dict[str, str]] = []
    # 0.69.0: the two warnings of the old status page come first
    if row.get("legacy_lock"):
        wait = (t("{n} Minuten lang", n=_de(lock_minutes, 0)) if lock_minutes is not None else t("eine Weile"))
        out.append(_item("Legacy-Add-on aktiv", t("es schreibt noch sensor.ml_heating_state. FloorTwin sendet erst, "
                                                  "wenn es {wait} nichts mehr geschrieben hat – Legacy-Add-on stoppen.",
                                                  wait=wait)))
    still = row.get("standstill") if isinstance(row.get("standstill"), dict) else {}                         # 0.134.0
    names = standstill.watched() if still else {}
    for e, f in still.items():
        if f.get("does") in STILL:
            out.append(_item("Raumfühler steht still", t(STILL[f["does"]], e=f"{names[e]} ({e})" if names.get(e) else e, h=_de(f.get("hours"), 0))))
    if row.get("room_fallback") and not (row["room_fallback"] or {}).get("still"):                     # 0.92.3
        out.append(_item("Raumfühler fehlt", t("seit {n} min kein Raumwert – FloorTwin sendet die Heizkurve des "
                                               "Modells aus Ziel und Außentemperatur.",
                                               n=_de((row["room_fallback"] or {}).get("missing_min"), 0))))
    if row.get("outdoor_held"):                      # 0.92.3
        out.append(_item("Außentemperatur fehlt", t("weder Fühler noch Wetterprognose – FloorTwin rechnet mit dem "
                                                    "letzten Wert ({v} °C, vor {n} min).",
                                                    v=_de((row["outdoor_held"] or {}).get("value"), 1),
                                                    n=_de((row["outdoor_held"] or {}).get("age_min"), 0))))
    held = row.get("inputs_held") if isinstance(row.get("inputs_held"), dict) else {}      # 0.133.1
    if held.get("target"):
        out.append(_item("Solltemperatur fehlt", t("{e} liefert seit {n} min keinen Wert – FloorTwin rechnet mit dem letzten ({v}).",
                                                   e=held["target"].get("entity"), n=_de(held["target"].get("age_min"), 0), v=held["target"].get("value"))))
    if held.get("mode"):
        out.append(_item("Betriebsart fehlt", t("{e} liefert seit {n} min keinen Wert – FloorTwin rechnet mit dem letzten ({v}).",
                                                e=held["mode"].get("entity"), n=_de(held["mode"].get("age_min"), 0), v=held["mode"].get("value"))))
    for e, hours in (row["status_hangs"].items() if isinstance(row.get("status_hangs"), dict) else ()):      # 0.133.2
        out.append(_item("Status hängt", t("{e} steht seit {h} h auf „an“. So lange dauert keine Ladung und keine Abtauung, deshalb regelt FloorTwin ohne ihn "
                                           "weiter. Bitte prüfen, warum er nicht ausgeht.", e=e, h=_de(hours, 0))))
    if row.get("status") == outputs.STATE_NETWORK:
        out.append(_item("Home Assistant", t("war beim letzten Regelzyklus nicht erreichbar, der letzte Vorlauf bleibt. FloorTwin versucht es jede Minute wieder.")))
    if row.get("status") == outputs.STATE_MISSING_SENSORS and isinstance(row.get("missing"), list):
        out.append(_item("Fühler fehlen", t("kein Wert von {e}. FloorTwin hat keinen neuen Vorlauf berechnet, der letzte bleibt.",
                                            e=", ".join(str(e) for e in row["missing"]))))
    if row.get("status") == outputs.STATE_ERROR:
        out.append(_item("Fehler", t("der letzte Regelzyklus brach ab ({e}), es wurde kein Vorlauf berechnet. Einzelheiten stehen im Protokoll des Add-ons.",
                                     e=row.get("error"))))
    if row.get("storage_fallback") and not row.get("room_fallback"):        # 0.134.0: the room sensor's item says it then
        raw = str(row["storage_fallback"])
        why = t(FALLBACK_DE[raw]) if raw in FALLBACK_DE else raw
        curve = (row.get("C") or {}).get("source") in ("fallback", "curve_outside_hours")
        out.append(_item("Speicherplan nicht ausgeführt", t("({why}). In diesem Zyklus gilt die gelernte Heizkurve.", why=why) if curve
                         else t("({why}). In diesem Zyklus hält Regler C das Ziel ohne Preis-/PV-Offsets.", why=why)))
    if row.get("blocking"):
        reasons = ", ".join(str(r) for r in row["blocking"]) if isinstance(row["blocking"], list) else str(row["blocking"])
        from .data import hp_state
        kind = {"defrost": t("Abtauung"), "dhw": t("Warmwasser")}.get(hp_state(row))     # 0.73.0
        goes_on = (row.get("blocking_setpoint") or {}).get("phase") == "gm_steer"           # 0.132.0
        out.append(_item("Sperre", (f"{kind} ({reasons})" if kind else reasons)
                         + (t(" – danach heizt die Wärmepumpe direkt weiter, FloorTwin führt dafür schon die Gradminuten.") if goes_on
                            else t(" – FloorTwin sendet nichts, bis sie endet."))))
    elif row.get("grace"):
        out.append(_item("Nach Sperre", t("der letzte Vorlauf wird noch kurz gehalten.")))
    if row.get("mode") == "shadow" or row.get("sent") is False and not row.get("blocking"):
        out.append(_item("Schattenbetrieb", t("FloorTwin rechnet mit, sendet aber nichts.")))
    m = row.get("meas") or {}
    d = row.get("dhw") or {}
    if m.get("dhw"):
        out.append(_item("Warmwasser", t("wird gerade geladen.")))
    elif d.get("status") in ("planned", "go") and d.get("planned_start"):
        try:
            when = datetime.fromisoformat(str(d["planned_start"])).astimezone().strftime("%H:%M")
        except ValueError:
            when = None
        src = {"storage_plan": t("Speicherplan"), "cheapest": t("günstigste Zeit")}.get(d.get("source"))
        if when:
            text = (t("Go aktiv, Start {when} Uhr", when=when) if d.get("status") == "go"
                    else t("geplant {when} Uhr", when=when))
            out.append(_item("Warmwasser", text + (f" ({src})." if src else ".")))
    if (row.get("observer") or {}).get("airing"):
        out.append(_item("Lüften", t("erkannt – die Störung wird nicht gelernt.")))
    fire = row.get("fire") or {}
    held = (t(" (Sensor nicht verfügbar – geschätzt ab {temp} °C nach dem gelernten Verlauf)",
              temp=_de(fire.get("last_temp"), 0)) if fire.get("held") else "")                  # 0.74.1
    if fire.get("burning"):
        text = t("brennt seit {age} h: {temp} °C → {kw} kW in den Raum", age=_de(fire.get("age_h")),
                 temp=_de(fire.get("temp"), 0), kw=_de(fire.get("kw")))
        if fire.get("remaining_kwh") is not None:
            text += t(", erwartet noch ≈ {kwh} kWh in {h} h (im Plan berücksichtigt)",
                      kwh=_de(fire["remaining_kwh"]), h=_de(fire.get("remaining_h")))
        out.append(_item("Kamin", text + held + "."))
    elif (fire.get("kw") or 0.0) > 0.05:
        out.append(_item("Kamin", t("glüht nach: {kw} kW in den Raum", kw=_de(fire["kw"])) + held + "."))
    for f in (_c_sentence, _plan_sentence, _hp_sentence, _room_sentence):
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
        tail = (t(", gegenüber reiner Heizkurve (ohne Regler, ohne Speicher, ohne PV) {eur} €",
                  eur=_de(cc["savings_vs_curve_eur"], 2)) if cc.get("savings_vs_curve_eur") is not None else "")
        out.append(_item("Ersparnis", t("des Plans gegenüber normaler Regelung: {eur} €{tail} in {h} h.",
                                        eur=_de(sto["savings_eur"], 2), tail=tail, h=len(sto.get("heat_kw") or []))))
    return out
