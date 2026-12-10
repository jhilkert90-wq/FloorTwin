"""FloorTwin dashboard (Home Assistant ingress).

Reads the files written by the control loop (state, log, nightly fit) and
writes only two kinds of files: the flag that starts a fit now and uploaded
seed grids.  Run: ``streamlit run floortwin/dashboard/app.py``.
"""

from __future__ import annotations

import os
import sys
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional

import pandas as pd
import plotly.graph_objects as go
import streamlit as st

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))

from floortwin import __version__, config  # noqa: E402
from floortwin import cycle as ft_cycle  # noqa: E402
from floortwin import fit as tf  # noqa: E402
from floortwin import outputs  # noqa: E402
from floortwin import report as rep  # noqa: E402
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import charts  # noqa: E402  (dashboard/charts.py)
import timerange  # noqa: E402  (dashboard/timerange.py, 0.48.0)


def _ts(t):
    return None if t is None else pd.Timestamp(t)


def _log_path() -> str:
    return os.path.join(str(config.DATA_DIR), ft_cycle.LOG_FILE)


def _config_params() -> dict:
    return {k: float(getattr(config, f"TWO_NODE_{k.upper()}")) for k in rep.PARAM_INFO}


def _auto_params():
    return (tf._read_json(os.path.join(tf.data_dir(), tf.PARAMS_FILE)) or {}).get("params")


def _last_cycle(need: str = ""):
    """Newest cycle row of the log; with ``need`` the newest one that has this key filled."""
    path = _log_path()
    if not os.path.exists(path):
        return None
    with open(path, "rb") as fh:
        fh.seek(0, 2)
        size = fh.tell()
        fh.seek(max(0, size - 200_000))
        tail = fh.read().decode("utf-8", "ignore").splitlines()
    import json
    for line in reversed(tail):
        try:
            row = json.loads(line)
        except ValueError:
            continue
        if row.get("type") == "cycle" and (not need or (row.get(need) or {}).get("heat_kw")):
            return row
    return None


# ---------------------------------------------------------------------------
def render_status() -> None:
    st.subheader("Jetzt")
    row = _last_cycle()
    mode_txt = "aktiv – FloorTwin regelt" if config.MODE == "active" else "Shadow – nur Beobachtung, die Heizung regelt selbst"
    if config.MODE == "active" and config.ACTIVE_HOURS:
        mode_txt += f" (nur {config.ACTIVE_HOURS})"
    if not row:
        st.info(f"Betriebsart: {mode_txt}. Noch kein Regelzyklus gelaufen.")
        return
    code = row.get("status")
    text = outputs.STATE_TEXT.get(code, str(code))
    if code == 0 and config.MODE != "active":
        text = "Shadow – Regler C rechnet mit (nichts gesendet)"
    elif code == 0 and (row.get("C") or {}).get("source") == "storage":
        text = "OK – Speicherplan aktiv"                # 0.29.0: the plan controls, not C
    level = "success" if code == 0 else ("info" if code in (2, 5, 6, 9) else "warning")
    getattr(st, level)(f"**{text}** · Betriebsart: {mode_txt} · letzter Zyklus {rep._local(row.get('ts'))}")
    if row.get("legacy_lock"):
        st.warning("Das Legacy-Add-on schreibt noch `sensor.ml_heating_state`. FloorTwin sendet erst, wenn es "
                   f"{config.LEGACY_LOCK_MINUTES} Minuten lang nichts mehr geschrieben hat – Legacy-Add-on stoppen.")
    meas, stt, c = row.get("meas") or {}, row.get("state") or {}, row.get("C") or {}
    if str(config.STORAGE_MODE) == "active" and c and c.get("source") != "storage":
        why = row.get("storage_fallback") or {"fallback": "Beobachter nicht bereit – Heizkurve des Modells",
                                              "curve_outside_hours": "außerhalb von active_hours – Heizkurve"}.get(
            c.get("source"), str(c.get("source")))
        st.warning(f"**Speicherplan nicht ausgeführt** ({why}). In diesem Zyklus hält Regler C das Ziel ohne "
                   "Preis-/PV-Offsets.")
    c1, c2, c3, c4 = st.columns(4)
    plan_run = c.get("source") == "storage" and c.get("plan_room_end_of_hour") is not None
    # 0.29.0: while the storage plan runs, the target of this hour is the plan's room, not the HA setpoint,
    # and the screed target is the plan's screed – controller C's slab target is not used then.
    goal = c.get("plan_room_end_of_hour") if plan_run else row.get("target_eff")
    c1.metric("Raum", f"{rep._f(meas.get('room'), 2)} °C",
              delta=None if goal is None or meas.get("room") is None
              else f"{rep._f(meas['room'] - goal, 2)} K zum {'Plan' if plan_run else 'Ziel'}", delta_color="off")
    if plan_run:
        c2.metric("Ziel (Plan in 1 h)", f"{rep._f(goal, 2)} °C",
                  delta=f"Sollwert HA {rep._f(row.get('target_eff'), 2)} °C", delta_color="off",
                  help="Der Speicherplan führt den Raum innerhalb des Komfortbands um den HA-Sollwert (vorheizen "
                       "bei günstigem Strom/PV, absenken bei teurem). Angezeigt ist der geplante Raum am Ende der "
                       "laufenden Stunde – dieselbe Kurve wie auf der Seite Speicher.")
        soll = None if c.get("plan_screed_end_of_hour") is None else \
            f"Plan in 1 h {rep._f(c['plan_screed_end_of_hour'], 1)} °C"
    else:
        c2.metric("Ziel", f"{rep._f(row.get('target_eff'), 2)} °C",
                  help="Raum-Sollwert aus Home Assistant. Preis-/PV-Offsets verschieben ihn nicht; sie sind nur das "
                       "Komfortband des Speicherplans.")
        soll = None if c.get("slab_target") is None else f"Soll {rep._f(c['slab_target'], 1)} °C"
    ret = None if meas.get("inlet") is None else f"Rücklauf {rep._f(meas['inlet'], 1)} °C"
    c3.metric("Estrich (Modell)", f"{rep._f(stt.get('screed'), 1)} °C",
              delta=soll, delta_color="off",
              help="Modellwert: mittlere Temperatur der ganzen Speichermasse (Estrich), vom Beobachter geschätzt – "
                   "kein Fühler. Beim Heizen liegt er etwa bei Rücklauf + s0 "
                   f"(s0 = {rep._f(float(((_auto_params() or {}).get('s0', config.TWO_NODE_S0))), 2)} K); ohne Heizen rechnet das Modell weiter, "
                   "während der Rücklauf nur das stehende Wasser im Rohr misst."
                   + (f" Rücklauf jetzt: {ret.split(' ', 1)[1]}." if ret else "")
                   + (" Mit Speicherplan ist das Soll der geplante Estrich am Ende der Stunde; Regler C allein "
                      f"hätte {rep._f(c.get('slab_target_c'), 1)} °C gewählt." if plan_run else ""))
    c4.metric("Vorlauf", f"{rep._f(c.get('outlet'), 1)} °C",
              help="gesendet" if config.MODE == "active" else "berechnet, nicht gesendet")
    if row.get("freqlimit"):
        st.caption("\n\n".join(freqlimit_block(row["freqlimit"])))
    with st.expander("Was der Regler gerade rechnet"):
        lines = []
        if c.get("source") == "fallback":
            lines.append("Der Beobachter ist noch nicht bereit – es läuft die **Notfall-Heizkurve** des Modells.")
        elif c.get("source") == "storage":
            net = c.get("plan_net_kw", c.get("power_kw"))
            gross_txt = ""
            if c.get("defrost_factor") and c.get("power_kw") is not None and net is not None \
                    and float(c["power_kw"]) > float(net) + 0.05:
                gross_txt = (f"; der Verdichter liefert dafür beim Laufen {rep._f(c.get('power_kw'), 2)} kW brutto, "
                             "weil Abtauungen Wärme zurückholen")
            step_txt = ""
            if c.get("plan_step_from_kw") is not None:
                step_txt = (f" Zwischenstufe: der Plan springt von {rep._f(c.get('plan_step_from_kw'), 2)} auf "
                            f"{rep._f(c.get('plan_step_to_kw'), 2)} kW, für diese 10 Minuten gilt die Mitte.")
            lines.append(f"**Speicherplan aktiv:** für diese Stunde sind {rep._f(net, 2)} kW Wärme geplant "
                         f"(Mittel der Stunde, wie im Diagramm){gross_txt} → Vorlauf {rep._f(c.get('outlet_raw'), 1)} °C"
                         + (" (keine Wärme: Vorlauf unter dem Estrich)" if c.get("off") else "") + "." + step_txt)
            lines.append(f"Geplanter Raum am Ende der Stunde {rep._f(c.get('plan_room_end_of_hour'), 2)} °C, Estrich "
                         f"{rep._f(c.get('plan_screed_end_of_hour'), 1)} °C. Der Plan "
                         "wird alle 10 Minuten mit dem aktuellen Zustand neu gerechnet; die Preis-/PV-Offsets sind nur "
                         "noch das Komfortband.")
            lines.append(f"Regler C allein würde jetzt {rep._f(c.get('power_c_kw'), 2)} kW bzw. Vorlauf "
                         f"{rep._f(c.get('outlet_c'), 1)} °C wählen" + (" (ohne Abtau-Zuschlag)." if gross_txt else "."))
            if (row.get("storage") or {}).get("track_c_hours"):
                lines.append("Preis-Offsets ≤ 0,05 K: in Stunden ohne PV-Überschuss folgt der Plan der Wärme von "
                             "Regler C; ein kleiner Rest-Unterschied kommt vom Stundenmittel gegenüber dem Wert jetzt.")
        else:
            lines.append(f"Damit der Raum das Ziel hält, müsste der Estrich bei den erwarteten Bedingungen "
                         f"(Außentemperatur {rep._f(c.get('ta_ff'), 1)} °C, Sonne/Kamin/Personen "
                         f"{rep._f(c.get('gain_ff'), 2)} kW) etwa **{rep._f(c.get('slab_steady'), 1)} °C** warm sein.")
            lines.append(f"Der Raum weicht um {rep._f(c.get('error'), 2)} K vom Ziel ab"
                         + (f", dazu kommt der langsame Ausgleich (I-Anteil) {rep._f(c.get('i_part'), 2)} K" if c.get("i_part") else "")
                         + f" → Estrich-Soll **{rep._f(c.get('slab_target'), 1)} °C**.")
            if c.get("off"):
                lines.append("Der Estrich braucht keine Wärme: der Vorlauf liegt unter dem aktuellen, die NIBE baut "
                             "Gradminuten ab und pausiert.")
            else:
                lines.append(f"Dafür braucht der Estrich {rep._f(c.get('power_kw'), 2)} kW → Vorlauf "
                             f"{rep._f(c.get('outlet_raw'), 1)} °C.")
        steps = c.get("steps") or []
        names = {"clamp": "an die Grenzen angepasst", "step": "Schritt begrenzt", "deadband": "Totband (keine Änderung)",
                 "grace": "nach Sperre gehalten"}
        if steps:
            lines.append("Sicherheitskette: " + ", ".join(names.get(s, s) for s in steps) + ".")
        st.markdown("\n".join(f"- {line}" for line in lines))


DHW_STATUS = {"running": "Warmwasser läuft", "go": "Go aktiv – wartet auf den Start",
              "planned": "geplant", "no_demand": "kein Bedarf"}
DHW_REASON = {"mandatory_open": "Pflichtladung offen", "extra_top_low": "Extra-Ladung (oben unter "
              "{below} °C)", "extra_predicted": "Extra-Ladung absehbar (oben fällt in etwa {cross} h unter "
              "{below} °C)", "tank_warm": "Speicher warm genug", "done": "erledigt",
              "manual_requested": "weitere Ladung von Hand angefordert"}
DHW_MANUAL = {"pending": "Weitere Ladung angefordert", "done": "weitere Ladung erledigt",
              "no_demand": "weitere Ladung: Wärmepumpe hat nicht geladen (kein Bedarf)",
              "expired": "weitere Ladung nicht mehr im Fenster gestartet", "cancelled": "Anforderung zurückgenommen"}


def dhw_manual_state(d: dict, now: Optional[datetime] = None) -> dict:
    """0.61.0: whether "Weitere Ladung heute planen" may be pressed, and why not."""
    now = now or datetime.now(timezone.utc)
    try:
        ws, we = (datetime.fromisoformat(d[k]) for k in ("window_start", "window_end"))
    except (KeyError, TypeError, ValueError):
        return {"can": False, "why": "Warmwasserfenster unbekannt."}
    pending = d.get("manual") == "pending"
    if pending:
        return {"can": False, "pending": True, "why": ""}
    if not ws <= now < we:
        return {"can": False, "why": f"nur im Warmwasserfenster ({ws.astimezone():%H:%M}–{we.astimezone():%H:%M})"}
    if not d.get("mandatory_done"):
        return {"can": False, "why": "die Pflichtladung ist heute noch nicht gelaufen"}
    if d.get("kind") or d.get("status") in ("running", "go", "planned"):
        return {"can": False, "why": "es ist bereits eine Ladung geplant oder aktiv"}
    return {"can": True, "why": ""}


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
    learned = f" (inkl. gelernter Korrektur {'+' if float(off) >= 0 else '−'}{rep._f(abs(float(off)), 2)} kW)" if off else ""
    if fl.get("mode") == "low":
        core = (f"– 20–25 Hz regelt die WP selbst: {rep._f(fl.get('wanted_kw'), 2)} kW brutto gewünscht, weniger als "
                f"bei {freqlimit_min()} Hz ({rep._f(fl.get('low_cap_kw'), 2)} kW); FloorTwin führt nur die Gradminuten "
                f"flach auf GM-Start − {int(config.HP_FREQ_LIMIT_LOW_GM_TOLERANCE)}, die WP läuft bis hinab zu "
                f"{rep._f(fl.get('floor_hz'), 0)} Hz ({rep._f(fl.get('floor_kw'), 2)} kW). Braucht es mehr Wärme, "
                "gilt wieder die Frequenzgrenze")
    elif fl.get("mode") == "smallest" or (status == "shadow" and (fl.get("would_hz") or 0) <= freqlimit_min()):
        learned_floor = " (gelernt)" if fl.get("floor_learned") else ""
        core = (f"kleinste Stufe reicht ({rep._f(fl.get('wanted_kw'), 2)} kW brutto gewünscht, kleinste Stufe "
                f"{rep._f(fl.get('floor_kw'), 2)} kW bei {rep._f(fl.get('floor_hz'), 0)} Hz{learned_floor}) – Gradminuten flach")
    else:
        core = (f"für {rep._f(fl.get('wanted_kw'), 2)} kW Wärme (brutto, solange der Verdichter läuft); das Profil gibt "
                f"bei dieser Frequenz {rep._f(fl.get('predicted_kw'), 2)} kW{learned} – Gradminuten tief, die Grenze "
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
        parts.append(f"Leistungsabgleich {'+' if trim > 0 else '−'}{rep._f(abs(trim), 2)} kW "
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
        state = f"mehr Eis als üblich, Leistung −{rep._f(abs(pct), 0)} %"
    elif pct > 0.5:
        state = f"Verdampfer freier als üblich, Leistung +{rep._f(pct, 0)} %"
    else:
        state = "Eis wie üblich"
    txt = (f"**Vereisung:** Verdampfer {rep._f(gap, 1)} K unter außen (üblich {rep._f(ref, 1)} K) – {state}.")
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
            ice = (f" (mit Vereisung {'+' if pct >= 0 else '−'}{rep._f(abs(pct), 0)} %, eisfrei "
                   f"{rep._f(float(pred) / float(fac), 2)} kW)")
        err = float(last.get("error_kw") or 0.0)
        verdict = (f"übernommen, Korrektur jetzt {rep._f(last.get('offset_kw'), 2)} kW" if last.get("changed")
                   else "im Totband – nichts geändert")
        part = (f"{when}{before}: gemessen {rep._f(last['measured_kw'], 2)} kW bei {rep._f(last.get('freq_hz'), 0)} Hz, "
                f"laut Profil {rep._f(pred, 2)} kW{ice} → {'+' if err >= 0 else '−'}{rep._f(abs(err), 2)} kW, {verdict}.")
    else:
        part = "noch kein Abgleich."
    blocked = ln.get("blocked")
    now_part = ""
    if ln.get("ref_hz") is not None and (ln.get("steady_min") or blocked != "freq_change"):
        now_part = (f" Jetzt: eingeschwungen seit {rep._f(ln.get('steady_min'), 0)} min bei {rep._f(ln['ref_hz'], 0)} Hz, "
                    f"nächster Abgleich in ~{rep._f(ln.get('next_in_min'), 0)} min.")
    elif blocked:
        left = ln.get("start_left_min")
        now_part = " Jetzt: wartet – " + LEARN_WAIT.get(blocked, blocked).format(
            left=f", noch {rep._f(left, 0)} min" if left is not None else "") + "."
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
            parts.append(f"Leistungsabgleich {'+' if trim > 0 else '−'}{rep._f(abs(trim), 2)} kW "
                         f"({'die Messung lag darunter – Grenze höher' if trim > 0 else 'die Messung lag darüber – Grenze tiefer'})")
        if parts:
            out.append("**Minutenregler:** " + "; ".join(parts) + ".")
    lp = learn_paragraph(fl)
    if lp:
        out.append(lp)
    floors = ((fl.get("learn") or {}).get("floor") or {}) if isinstance(fl.get("learn"), dict) else {}
    if floors:
        out.append("**Kleinste Frequenz gelernt:** " + ", ".join(
            f"{rep._f(float(k), 0)} °C {rep._f(v, 0)} Hz" for k, v in floors.items()) + ".")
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
    return (f"; Vereisung: Verdampfer {rep._f(gap, 1)} K unter außen (Mittel {rep._f(ref, 1)} K) – {state}, "
            f"Leistung {'+' if pct >= 0 else '−'}{rep._f(abs(pct), 0)} %{cap}")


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
        return f" → `{ent}` auf {rep._f(fl['control_written'], 0)} Hz gesetzt."
    skipped = str(fl.get("control_skipped") or "")
    if skipped.startswith("shadow"):
        return f" → `{ent}` nicht gesetzt (Shadow, würde {skipped.rsplit(' ', 1)[-1]} Hz schreiben)."
    if skipped == "unchanged":
        return f" → `{ent}` steht schon auf {rep._f(fl.get('control_state'), 0)} Hz."
    if skipped == "error":
        return f" → `{ent}` konnte nicht gesetzt werden (siehe Log)."
    return f" → `{ent}` wird nicht gesteuert (Begrenzung aus)."


def freqlimit_min() -> int:
    return int(config.HP_FREQ_LIMIT_MIN_HZ)


def dhw_text(d: dict, bs: "dict | None" = None) -> list:
    """Lines of the hot water block (0.33.0); ``d`` is the log row's ``dhw``, ``bs`` its
    ``blocking_setpoint`` (0.37.0: GM steering during the charge)."""
    if not d:
        return []
    when = d.get("planned_start")
    when = pd.Timestamp(when).strftime("%H:%M") if when else None
    reason = DHW_REASON.get(d.get("reason"), d.get("reason") or "–").format(
        below=rep._f(config.DHW_EXTRA_CHARGE_BELOW_C, 0), cross=rep._f(d.get("extra_from_h"), 1))
    src = {"storage_plan": "Speicherplan", "cheapest": "günstigste Zeit für Regler C"}.get(d.get("source"), "")
    lines = [f"**{DHW_STATUS.get(d.get('status'), d.get('status'))}** – {reason}"
             + (f", Start {when}" if when and d.get("status") == "planned" else "")
             + (f" ({src})" if src and d.get("status") == "planned" else "") + "."]
    if d.get("heat_kwh"):
        lines.append(f"Bedarf {rep._f(d.get('heat_kwh'), 1)} kWh Wärme, etwa "
                     f"{rep._f(60 * float(d.get('duration_h') or 0), 0)} min, {rep._f(d.get('el_kwh'), 2)} kWh Strom "
                     f"(Ladefühler {rep._f(d.get('load_temp'), 1)} °C, oben {rep._f(d.get('top_temp'), 1)} °C).")
    lines.append(f"Fenster {pd.Timestamp(d['window_start']).strftime('%H:%M')}–"
                 f"{pd.Timestamp(d['window_end']).strftime('%H:%M')}, heute {d.get('charges_today', 0)} "
                 f"Ladung(en). {'Gelernt' if d.get('from_data') else 'Startwerte'}: {rep._f(d.get('rate_kw'), 1)} kW, "
                 f"COP {rep._f(d.get('cop'), 1)}, {rep._f(d.get('volume_l'), 0)} l "
                 f"({d.get('charges_learned', 0)} Ladungen gelernt).")
    if d.get("from_standstill"):
        lines.append("Die Ladung startet die Wärmepumpe aus dem Stillstand – im Plan als Verdichterstart gerechnet"
                     + (f", mit etwa {rep._f(d.get('preheat_min'), 0)} min Verdichter-Vorwärmung ohne Wärme"
                        if d.get("preheat_min") else "") + ".")
    if d.get("preheating"):
        lines.append("Der Verdichter wärmt vor (Frequenz 0) – die eigentliche Ladung hat noch nicht begonnen.")
    if d.get("preheat_learned_from") is not None and d.get("preheat_min") is not None:
        direct = d.get("preheat_direct") or 0
        tail = (f"; {direct} Direktstarts (unter 10 min Vorwärmung) nicht berücksichtigt" if direct else "")
        lines.append(f"Vorwärmung aus dem Stillstand: {rep._f(d.get('preheat_min'), 0)} min "
                     + (f"(aus {d['preheat_learned_from']} Ladungen bei ähnlicher Außentemperatur gelernt{tail})."
                        if d["preheat_learned_from"] >= 3 else
                        f"(Annahme nach Außentemperatur: 45 min bei 0 °C und kälter, 15 min ab 20 °C – "
                        f"{d.get('preheat_valid', 0)} gültige Ladungen, zu wenige in der Nähe{tail})."))
    if d.get("hold") == "confirm":
        lines.append("Start jetzt zum ersten Mal gewählt – das Go folgt, wenn der nächste Zyklus es bestätigt.")
    elif d.get("hold") == "comfort":
        lines.append("Go zurückgehalten: mit der Ladung jetzt fiele der Raum unter das Komfortband; ein späterer "
                     "Start hält ihn darin.")
    if bs and bs.get("phase") == "gm_steer":
        lines.append(f"Gradminuten-Führung: GM {rep._f(bs.get('gm_now'), 0)} → Ziel {rep._f(bs.get('target'), 0)} "
                     f"(GM-Start {rep._f(bs.get('gm_start'), 0)}, Untergrenze {rep._f(bs.get('floor'), 0)}), damit die "
                     "Wärmepumpe nach dem Warmwasser ohne neuen Start weiterheizt.")
    cool = d.get("cooling_k_per_h") or {}
    if cool:
        parts = []
        for key, name in (("top", "oben"), ("load", "Ladefühler")):
            vals = [v for v in cool.get(key) or [] if v is not None]
            if vals:
                parts.append(f"{name} im Mittel {rep._f(sum(vals) / len(vals), 2)} K/h (max. {rep._f(max(vals), 2)})")
        if parts:
            lines.append("Abkühlung gelernt: " + ", ".join(parts) + ".")
    return lines


def fire_text(now: dict, learned: dict) -> list:
    """Kamin block (German): the fire now and what was learned from the fireplace temperature."""
    from floortwin import fireplace
    lines = []
    if now.get("burning"):
        lines.append(f"Kamin brennt seit {rep._f(now.get('age_h'), 1)} h: {rep._f(now.get('temp'), 1)} °C → "
                     f"{rep._f(now.get('kw'), 1)} kW in den Raum; erwartet noch etwa "
                     f"{rep._f(now.get('remaining_kwh'), 1)} kWh in {rep._f(now.get('remaining_h'), 1)} h "
                     "(gelernter Verlauf, im Plan berücksichtigt).")
    elif now.get("temp") is not None:
        lines.append(f"Kamin aus ({rep._f(now.get('temp'), 1)} °C).")
    t0 = fireplace.t0_of(learned)
    if learned.get("k") is not None:
        lines.append(f"Gelernt: Wärme ab {rep._f(t0, 0)} °C, {rep._f(learned['k'], 1)} kW bei "
                     f"{rep._f(fireplace.TREF_C, 0)} °C.")
        if learned.get("t0_at_edge"):
            lines.append(f"Hinweis: Die Schwelle liegt am Rand des Suchbereichs "
                         f"({rep._f(min(fireplace.T0_GRID), 0)}–{rep._f(max(fireplace.T0_GRID), 0)} °C) – "
                         "der wahre Wert kann außerhalb liegen.")
    else:
        lines.append(f"Noch nicht gelernt – Startwerte (ab {rep._f(t0, 0)} °C); der nächtliche Fit lernt es.")
    n = int(learned.get("fires_learned") or 0)
    if n >= fireplace.MIN_FIRES:
        lines.append(f"{n} Feuer ausgewertet: im Mittel {rep._f(learned.get('energy_median_kwh'), 1)} kWh über "
                     f"{rep._f(learned.get('hours_median'), 1)} h, Spitze {rep._f(learned.get('peak_median_kw'), 1)} kW.")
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
                parts.append(f"zweigt {float(e['kv']):.2f} kW ab, Rücklauf {float(e['ret']):+.2f} K "
                             f"(direkt aus {float(e.get('open_h') or 0):.0f} offenen Heizstunden)")
        else:
            from floortwin.valves import MIN_OPEN_HOURS
            parts.append(f"noch nicht gelernt ({float(e.get('open_h') or 0):.0f} von "
                         f"{MIN_OPEN_HOURS:.0f} offenen Heizstunden)")
        lines.append(" · ".join(parts))
    if kv_fit > 0 or prof.get("kv_total") is not None:
        lines.append(f"Im Modell: **{kv_fit:.2f} kW** abgezweigt, solange alle Kreise offen sind (Fit, angelehnt an die "
                     f"direkte Schätzung {float(prof.get('kv_total') or 0):.2f} kW)")
    ret_now = meas.get("valve_ret_k")
    lines.append("Estrichmessung läuft weiter" + (f" – Rücklauf gerade um {-float(ret_now):+.2f} K korrigiert"
                                                   if ret_now else "") + "; während ein Kreis schaltet, zählt "
                 "sie etwas weniger.")
    return lines


def render_valves() -> None:
    """Switched circuits (return valves, room thermostats): state and learned effects (0.42.0 / 0.53.0)."""
    from floortwin import valves
    if not valves.configured():
        return
    row = _last_cycle() or {}
    st.subheader("Geschaltete Kreise (Rücklauf-Ventile / Raumthermostate)")
    auto = _auto_params() or {}
    kv = float(auto.get("kv", config.TWO_NODE_KV) or 0.0)
    prof = valves.load_profile() or {}
    lines = valve_lines(row.get("meas") or {}, prof, kv, valves.entities())
    st.markdown("\n".join(f"- {line}" for line in lines))
    if prof.get("hourly_share"):
        st.caption("Wirksamer Offen-Anteil je Tagesstunde (für die Vorhersage)")
        st.bar_chart(pd.DataFrame({"offen (%)": [100 * v for v in prof["hourly_share"]]},
                                  index=[f"{h:02d}" for h in range(24)]), height=180)


def render_gain_profile() -> None:
    """Daily profile of the unexplained heat and airing detection (0.43.0)."""
    from floortwin import gains
    row = _last_cycle() or {}
    obs = row.get("observer") or {}
    prof = gains.load_profile() if gains.enabled() else None
    if not prof and not obs.get("airing"):
        return
    st.subheader("Tagesprofil & Lüften")
    lines = []
    if obs.get("airing"):
        lines.append("Gerade wird **gelüftet** (Raum in einer Stunde deutlich gefallen): Der Einbruch zählt nicht als "
                     "Wärmeverlust, die Vorhersage erwartet, dass der Raum zurückkommt.")
    if prof and prof.get("active"):
        lines.append(f"Unerklärte Wärme schwankt über den Tag um **{float(prof.get('range_kw') or 0.0):.2f} kW** "
                     f"und wird in den Vorhersagen berücksichtigt (Vorhersagefehler 4 h auf den Prüftagen "
                     f"{prof.get('val_mae_4h_without')} → {prof.get('val_mae_4h')} K; Stunden in UTC).")
    elif prof:
        lines.append(f"Tagesprofil gelernt ({float(prof.get('range_kw') or 0.0):.2f} kW Schwankung), bringt auf den "
                     f"Prüftagen aber keinen Vorteil ({prof.get('val_mae_4h_without')} → {prof.get('val_mae_4h')} K) "
                     "– wird nicht verwendet.")
    st.markdown("\n".join(f"- {line}" for line in lines))
    if prof:
        st.bar_chart(pd.DataFrame({"kW": prof["hourly_kw"]}, index=[f"{h:02d}" for h in range(24)]), height=180)


def render_fire() -> None:
    from floortwin import fireplace
    if not fireplace.configured():
        return
    row = _last_cycle() or {}
    learned = fireplace.load()
    st.subheader("Kamin")
    now = dict(row.get("fire") or {})
    if not now and (row.get("meas") or {}).get("fire_temp") is not None:
        now = {"temp": row["meas"]["fire_temp"]}
    st.markdown("\n".join(f"- {line}" for line in fire_text(now, learned)))
    k = learned.get("k")
    if k is not None:
        c = fireplace.curve(learned)
        fig = go.Figure(go.Scatter(x=[i * fireplace.STEP_H for i in range(len(c))], y=[v * k for v in c],
                                   mode="lines", name="typischer Verlauf"))
        fig.update_layout(height=220, margin=dict(l=10, r=10, t=30, b=10), title="Typischer Verlauf eines Feuers",
                          xaxis_title="Stunden ab Anzünden", yaxis_title="kW in den Raum")
        st.plotly_chart(fig, use_container_width=True)
    st.caption("Ohne Temperatur (Sensor nicht verfügbar) gilt der Kaminstatus an/aus als Rückfallebene. "
               "Ein Feuer, das noch nicht brennt, wird nicht vorhergesagt.")
    c1, c2 = st.columns([1, 2])
    if c1.button("Kamin neu lernen", key="fire_relearn",
                 help="Startet den nächtlichen Fit jetzt: holt den Temperaturverlauf, lernt Wärme, Schwelle und "
                      "Verlauf der Feuer neu und passt danach das Raummodell an."):
        os.makedirs(os.path.dirname(tf.flag_file()), exist_ok=True)
        with open(tf.flag_file(), "w", encoding="utf-8") as fh:
            fh.write(datetime.now(timezone.utc).isoformat())
        st.success("Angefordert – läuft im nächsten Zyklus im Hintergrund (einige Minuten).")
    at = learned.get("learned_at")
    c2.caption((f"Zuletzt gelernt: {rep._local(at)}." if at else "Noch nicht gelernt.")
               + f" Automatisch jede Nacht mit dem Fit ({config.TWO_NODE_FIT_TIME} Uhr)."
               + ("" if config.TWO_NODE_FIT_ENABLED else " Der nächtliche Fit ist aus (two_node_fit_enabled)."))


def render_dhw() -> None:
    if not config.DHW_PLAN_ENABLED:
        return
    row = _last_cycle()
    d = (row or {}).get("dhw") or {}
    if not d:
        return
    st.subheader("Warmwasser")
    st.markdown("\n".join(f"- {line}" for line in dhw_text(d, (row or {}).get("blocking_setpoint"))))
    st.caption(f"Ausgang {config.DHW_GO_ENTITY}: Go bleibt mindestens {config.DHW_GO_MINUTES} min an; startet das "
               "Warmwasser in der Zeit, bis zu dessen Ende. Im Shadow-Modus bleibt er aus. Geplant wird nur im "
               "Fenster; Ladungen von Hand oder durch die Wärmepumpe zählen jederzeit mit.")
    from floortwin import dhw as dhw_mod
    ms = dhw_manual_state(d)
    m1, m2 = st.columns([1, 2])
    if ms.get("pending"):
        start = d.get("planned_start")
        m2.caption(f"{DHW_MANUAL['pending']}"
                   + (f" – geplant für {datetime.fromisoformat(start):%H:%M}." if start else
                      " – der Speicher braucht gerade keine Wärme; FloorTwin plant, sobald er abkühlt.")
                   + ("" if config.MODE == "active" else " Im Shadow-Modus wird kein Go gesendet."))
        if m1.button("Anforderung zurücknehmen", key="dhw_manual_cancel"):
            dhw_mod.request_manual(cancel=True)
            st.success("Wird im nächsten Zyklus zurückgenommen.")
    else:
        if m1.button("Weitere Ladung heute planen", key="dhw_manual", disabled=not ms["can"]
                     or dhw_mod.manual_requested(),
                     help="Plant heute noch eine Warmwasserladung zur günstigsten Zeit im Warmwasserfenster – "
                          "auch wenn die Pflichtladung schon lief und keine Extra-Ladung fällig ist. "
                          "Go nur im Modus active."):
            dhw_mod.request_manual()
            st.success("Angefordert – der nächste Zyklus plant die Ladung.")
        last = DHW_MANUAL.get(d.get("manual") or "")
        m2.caption(("Nicht möglich: " + ms["why"] + "." if ms["why"] else "")
                   + (f" Heute: {last}." if last else ""))
    from floortwin import dhw_calib
    at = d.get("calibrated_at")
    c1, c2 = st.columns([1, 2])
    if c1.button("Warmwasser kalibrieren", key="dhw_calibrate",
                 help="Lernt Ladungen (Dauer, Wärme, Strom, COP, Volumen) und die Abkühlung des Speichers je "
                      f"Tagesstunde aus den letzten {dhw_calib.CALIB_DAYS} Tagen neu. Danach jede Nacht um "
                      f"{dhw_calib.NIGHT_TIME[0]:02d}:{dhw_calib.NIGHT_TIME[1]:02d} automatisch."):
        dhw_calib.request()
        st.success("Kalibrierung angefordert – sie läuft im nächsten Zyklus im Hintergrund.")
    c2.caption(("Kalibrierung läuft …" if d.get("calibration_running") else
                f"Zuletzt kalibriert: {rep._local(at)}" if at else "Noch nicht kalibriert.")
               + f" Nachkalibrierung jede Nacht um {dhw_calib.NIGHT_TIME[0]:02d}:{dhw_calib.NIGHT_TIME[1]:02d}.")


def render_trend() -> None:
    st.subheader("Verlauf")
    t0, t1, _label = timerange.pick("trend", "24 h")
    res, cyc = rep.load_log(_log_path(), _ts(t0), _ts(t1))
    if not len(cyc):
        st.info("Noch keine Daten.")
        return
    t = cyc.ts.dt.tz_convert("Europe/Berlin")
    fig = go.Figure()
    fig.add_trace(go.Scatter(x=t, y=cyc.room, name="Raum", line=dict(width=2)))
    fig.add_trace(go.Scatter(x=t, y=cyc.target, name="Ziel (HA)", line=dict(dash="dot")))
    t1 = t + pd.Timedelta(hours=1)                     # 0.29.0: plan values belong to the end of the hour
    if "plan_room" in cyc and cyc.plan_room.notna().any():
        fig.add_trace(go.Scatter(x=t1, y=cyc.plan_room, name="Raum Plan (für 1 h später)", line=dict(dash="dash")))
    fig.update_layout(height=260, yaxis_title="°C", margin=dict(l=10, r=10, t=10, b=10), legend=dict(orientation="h"))
    charts.show(fig)
    fig2 = go.Figure()
    fig2.add_trace(go.Scatter(x=t, y=cyc.C, name="Vorlauf FloorTwin"))
    if config.MODE != "active":
        fig2.add_trace(go.Scatter(x=t, y=cyc.published, name="Vorlauf Ist (Heizung)", line=dict(dash="dot")))
    fig2.add_trace(go.Scatter(x=t, y=cyc.screed, name="Estrich"))
    plan_on = cyc.plan_screed.notna() if "plan_screed" in cyc else pd.Series(False, index=cyc.index)
    fig2.add_trace(go.Scatter(x=t, y=cyc.slab_target.where(~plan_on), name="Estrich-Soll (Regler C)",
                              line=dict(dash="dash")))
    if plan_on.any():
        fig2.add_trace(go.Scatter(x=t1, y=cyc.plan_screed, name="Estrich Plan (für 1 h später)",
                                  line=dict(dash="dash")))
    fig2.update_layout(height=280, yaxis_title="°C", margin=dict(l=10, r=10, t=10, b=10), legend=dict(orientation="h"))
    charts.show(fig2)


SIM_KEYS = {"sim_expensive_k": ("expensive_k", "PRICE_EXPENSIVE_OFFSET_K", "price_expensive_offset_k"),
            "sim_cheap_k": ("cheap_k", "PRICE_CHEAP_OFFSET_K", "price_cheap_offset_k"),
            "sim_pv_k": ("pv_k", "PV_OFFSET_K", "pv_offset_k"),
            "sim_comfort_weight": ("comfort_weight", "STORAGE_COMFORT_WEIGHT", "storage_comfort_weight"),
            "sim_smoothing": ("smoothing", "STORAGE_SMOOTHING_EUR_PER_KW", "storage_smoothing_eur_per_kw"),
            "sim_start_cost": ("start_cost", "STORAGE_START_COST_EUR", "storage_start_cost_eur"),
            "sim_min_run": ("min_run_hours", "STORAGE_MIN_RUN_HOURS", "storage_min_run_hours"),
            "sim_plan_change": ("plan_change", "STORAGE_PLAN_CHANGE_EUR_PER_KWH", "storage_plan_change_eur_per_kwh"),
            "sim_deviation": ("deviation_cost", "STORAGE_DEVIATION_COST_EUR_PER_KWH",
                              "storage_deviation_cost_eur_per_kwh")}


COMFORT_MAX = 0.5          # €/(K·h): above this the plan practically never goes below the target
SMOOTHING_MAX = 0.2        # €/kW, as the option schema (0.55.0: was 0.02 and cut the 0.03 default)


def _de(v: float) -> str:
    return f"{v:g}".replace(".", ",")


def _limit(key: str, value: float) -> float:
    return min(value, COMFORT_MAX) if key == "sim_comfort_weight" else (
        min(value, SMOOTHING_MAX) if key == "sim_smoothing" else value)


def _freeze() -> None:
    """Freeze the storage page on its current data (simulation in progress)."""
    if st.session_state.get("sim") is None:
        from floortwin import storage as _st
        st.session_state["sim"] = {"inputs": _st.load_inputs(), "row": _last_cycle("storage"),
                                   "frozen_at": datetime.now().astimezone().strftime("%H:%M"),
                                   "runs": [], "result": None}


def _unfreeze() -> None:
    st.session_state["sim"] = None
    for key, (_, attr, _) in SIM_KEYS.items():          # back to the configured values
        st.session_state[key] = _limit(key, float(getattr(config, attr)))


def _band_from_widgets() -> dict:
    out = {band_key: float(st.session_state[key]) for key, (band_key, _, _) in SIM_KEYS.items()}
    out["min_run_hours"] = int(round(out["min_run_hours"]))
    return out


def price_source_text(source: list, line: dict = None) -> str:
    """Where the plan's prices come from (0.31.0)."""
    def _de(v, digits):
        return f"{round(float(v or 0.0), digits):g}".replace(".", ",")
    n = {k: list(source).count(k) for k in ("tibber", "forecast", "pattern", "mean")}
    parts = [f"{n['tibber']} h Tibber"]
    if n["forecast"]:
        line = line or {}
        how = {"linear": f"umgerechnet mit {_de(line.get('factor'), 3)} × Prognose "
                         f"{'+' if float(line.get('offset') or 0) >= 0 else '−'} "
                         f"{_de(abs(float(line.get('offset') or 0)) * 100, 1)} ct",
               "offset": f"Prognose {'+' if float(line.get('offset') or 0) >= 0 else '−'} "
                         f"{_de(abs(float(line.get('offset') or 0)) * 100, 1)} ct"}.get(
            line.get("method"), "Prognose ohne Umrechnung (noch zu wenig gemeinsame Stunden)")
        parts.append(f"{n['forecast']} h Börsenprognose ({how}, gelernt aus {line.get('pairs', 0)} h)")
    if n["pattern"]:
        parts.append(f"{n['pattern']} h Preisverlauf vom Vortag")
    if n["mean"]:
        parts.append(f"{n['mean']} h Mittelwert der bekannten Preise")
    return "Preise: " + ", ".join(parts) + ". Gestrichelt = geschätzt, bis Tibber die Preise für morgen " \
        "liefert (ab 13 Uhr alle 5 Minuten abgefragt)."


def _storage_figures(x, plan: dict, sim: dict = None, target=None, band: dict = None, sent=None, now=None):
    """Plan charts.  ``x`` are the hour starts; values named *_end_of_hour are drawn at the end of their
    hour (0.29.0: they were drawn one hour early), hourly means and bars at the middle of the hour, and
    ``now`` = (room, screed) puts the measured start in front of the plan curves."""
    show = sim or plan
    step = (x[1] - x[0]) if len(x) > 1 else pd.Timedelta(hours=1)
    xm = [t + step / 2 for t in x]                      # hourly values (heat, price, supply mean)
    xe = [t + step for t in x]                          # end-of-hour values (room, screed)
    room_now, screed_now = now if now else (None, None)

    def _e(vals, start):
        """End-of-hour series with the measured start in front."""
        vals = list(vals or [])
        if start is None or not x:
            return {"x": xe[:len(vals)], "y": vals}
        return {"x": [x[0]] + xe[:len(vals)], "y": [start] + vals}
    fig = go.Figure()
    fig.add_trace(go.Bar(x=xm, y=show["heat_kw"], name="Wärme " + ("Simulation" if sim else "Plan") + " (kW)"))
    if sim:
        fig.add_trace(go.Scatter(x=xm, y=plan["heat_kw"], name="Wärme aktueller Plan (kW)",
                                 line=dict(dash="dash"), mode="lines"))
    # 0.36.0: the planned hot water charge (heat into the tank) and the fireplace heat (stacked on the
    # floor heat: both warm the room) in the same chart
    dhw_heat = show.get("dhw_heat_kw") or plan.get("dhw_heat_kw") or []
    if any(v and v > 0.01 for v in dhw_heat):
        fig.add_trace(go.Bar(x=xm, y=dhw_heat, name="Warmwasser geplant (kW Wärme)", marker_color="#9467bd",
                             opacity=0.75))
    fire_kw = plan.get("fire_kw") or []
    if any(v and v > 0.01 for v in fire_kw):
        heat = list(show["heat_kw"])
        fig.add_trace(go.Bar(x=xm[:len(fire_kw)], y=fire_kw, base=[(heat[i] if i < len(heat) else 0) or 0
                                                                     for i in range(len(fire_kw))],
                             name="Kamin erwartet (kW in den Raum)", marker_color="#ff7f0e", opacity=0.75))
    fig.add_trace(go.Scatter(x=xm, y=show["baseline_heat_kw"], name="ohne Speicher (kW)", line=dict(dash="dot")))
    if show.get("pv_surplus_kw"):                      # without y plotly would draw x as horizontal bars
        fig.add_trace(go.Bar(x=xm, y=show["pv_surplus_kw"], name="PV-Überschuss (kW el)", opacity=0.4))
    price10 = [v * 10 for v in show.get("price", [])]
    src = plan.get("price_source") or []
    if src and any(s != "tibber" for s in src[:len(price10)]):
        # 0.31.0: hours beyond Tibber's prices (forecast / yesterday's profile) dashed
        tib = [v if i < len(src) and src[i] == "tibber" else None for i, v in enumerate(price10)]
        est = [v if i >= len(src) or src[i] != "tibber" or (i + 1 < len(src) and src[i + 1] != "tibber") else None
               for i, v in enumerate(price10)]
        fig.add_trace(go.Scatter(x=xm, y=tib, name="Preis Tibber (×10 ct/kWh)", line=dict(color="#2ca02c")))
        fig.add_trace(go.Scatter(x=xm, y=est, name="Preis geschätzt (×10 ct/kWh)",
                                 line=dict(color="#2ca02c", dash="dash")))
    else:
        fig.add_trace(go.Scatter(x=xm, y=price10, name="Preis (×10 ct/kWh)"))
    if show.get("min_heat_kw_h"):                      # 0.26.0: limits per hour (profile or options)
        fig.add_trace(go.Scatter(x=xm, y=show["min_heat_kw_h"], name="kleinste Dauerleistung (kW)",
                                 line=dict(shape="hv", dash="dot", width=1, color="#7f7f7f")))
        net = bool(show.get("defrost_factor_max_h"))
        if net and show.get("gross_max_heat_kw_h"):     # 0.32.1: the compressor maximum before defrosts
            fig.add_trace(go.Scatter(x=xm, y=show["gross_max_heat_kw_h"], name="größte Leistung brutto (kW)",
                                     line=dict(shape="hv", dash="dot", width=1, color="#b0b0b0")))
        fig.add_trace(go.Scatter(x=xm, y=show.get("max_heat_kw_h"),
                                 name="größte Leistung netto (Planer, kW)" if net else "größte Leistung (kW)",
                                 line=dict(shape="hv", dash="dot", width=1, color="#404040")))
    occ = show.get("dhw_occ") or []
    if any(v and v > 0 for v in occ) and x:          # 0.33.0: the hot water charge in the plan
        s = show.get("dhw_start_h")
        s = float(s) if s is not None else float(next(i for i, v in enumerate(occ) if v and v > 0))
        a = x[0] + pd.Timedelta(hours=s)
        b = a + pd.Timedelta(hours=float(sum(v or 0 for v in occ)))
        fig.add_vrect(x0=a, x1=b, fillcolor="#9467bd", opacity=0.18, line_width=0,
                      annotation_text="Warmwasser", annotation_position="top left")
    fig.update_layout(barmode="overlay", height=300, margin=dict(l=10, r=10, t=10, b=10),
                      legend=dict(orientation="h"), yaxis_title="kW")
    room_c, screed_c, supply_c = "#1f5fbf", "#c0504d", "#e08a1e"   # solid = plan/sim, dashed = current plan, dotted = without
    lbl = "Simulation" if sim else "Plan"
    fig2 = go.Figure()
    fig2.add_trace(go.Scatter(**_e(show.get("room_end_of_hour"), room_now), name="Raum " + lbl, line=dict(color=room_c)))
    if sim:
        fig2.add_trace(go.Scatter(**_e(plan.get("room_end_of_hour"), room_now), name="Raum aktueller Plan",
                                  line=dict(color=room_c, dash="dash", width=1)))
    if show.get("baseline_room_end_of_hour"):
        fig2.add_trace(go.Scatter(**_e(show["baseline_room_end_of_hour"], room_now), name="Raum ohne Speicher",
                                  line=dict(color=room_c, dash="dot")))
    yr = [v for key in ("room_end_of_hour", "baseline_room_end_of_hour") for src in (show, plan)
          for v in (src.get(key) or []) if v is not None] + ([room_now] if room_now is not None else [])
    if target is not None and band:
        lines = ((-band["expensive_k"], "Absenken bis (teurer Strom)"),
                 (band["cheap_k"], "Vorheizen bis (günstiger Strom)"),
                 (band["pv_k"], "Vorheizen bis (PV-Überschuss)"))
        for off, name in lines:
            fig2.add_hline(y=target + off, line_dash="dot", annotation_text=name)
        yr += [target + off for off, _ in lines]            # the axis shows every band line
    fig2.update_layout(height=300, margin=dict(l=10, r=10, t=30, b=10), title="Raum", yaxis_title="°C",
                       yaxis=dict(tickformat=".1f", range=[min(yr) - 0.05, max(yr) + 0.05] if yr else None),
                       legend=dict(orientation="h"))
    fig3 = go.Figure()
    fig3.add_trace(go.Scatter(**_e(show.get("screed_end_of_hour"), screed_now), name="Estrich " + lbl, line=dict(color=screed_c)))
    if sim and plan.get("screed_end_of_hour"):
        fig3.add_trace(go.Scatter(**_e(plan["screed_end_of_hour"], screed_now), name="Estrich aktueller Plan",
                                  line=dict(color=screed_c, dash="dash", width=1)))
    if show.get("baseline_screed_end_of_hour"):
        fig3.add_trace(go.Scatter(**_e(show["baseline_screed_end_of_hour"], screed_now), name="Estrich ohne Speicher",
                                  line=dict(color=screed_c, dash="dot")))
    if show.get("supply_expected"):
        fig3.add_trace(go.Scatter(x=xm, y=show["supply_expected"], name="Vorlauf " + lbl, mode="lines+markers",
                                  line=dict(color=supply_c), marker=dict(size=4), connectgaps=False))
    if sim and plan.get("supply_expected"):
        fig3.add_trace(go.Scatter(x=xm, y=plan["supply_expected"], name="Vorlauf aktueller Plan",
                                  line=dict(color=supply_c, dash="dash", width=1), connectgaps=False))
    gross_sup = show.get("supply_gross_expected") or plan.get("supply_gross_expected")
    if gross_sup and show.get("supply_expected") and any(
            g is not None and s is not None and g > s + 0.05 for g, s in zip(gross_sup, show["supply_expected"])):
        fig3.add_trace(go.Scatter(x=xm, y=gross_sup, name="Vorlauf gesendet (brutto, mit Abtau-Zuschlag)",
                                  line=dict(color=supply_c, dash="dashdot", width=1), connectgaps=False))
    if show.get("baseline_supply_expected"):
        fig3.add_trace(go.Scatter(x=xm, y=show["baseline_supply_expected"], name="Vorlauf ohne Speicher",
                                  line=dict(color=supply_c, dash="dot"), connectgaps=False))
    if sent is not None and x:                         # 0.26.1: what is sent now (plan + heat pump drive)
        fig3.add_trace(go.Scatter(x=[x[0]], y=[sent], name="gesendet jetzt", mode="markers",
                                  marker=dict(color=supply_c, size=11, symbol="diamond")))
    fig3.update_layout(height=320, margin=dict(l=10, r=10, t=30, b=10), title="Estrich und erwarteter Vorlauf",
                       yaxis_title="°C", yaxis=dict(tickformat=".1f"), legend=dict(orientation="h"))
    fig4 = None
    if show.get("outdoor") and show.get("cop"):        # forecast outdoor temperature and the COP it gives
        n = min(len(x), len(show["outdoor"]), len(show["cop"]))
        fig4 = go.Figure()
        fig4.add_trace(go.Scatter(x=xm[:n], y=show["outdoor"][:n], name="Außentemperatur (°C)",
                                  line=dict(color="#1f77b4")))
        fig4.add_trace(go.Scatter(x=xm[:n], y=show["cop"][:n], name="COP", yaxis="y2", line=dict(color="#2ca02c")))
        src = {"defrost_profile": " (Netto-COP aus den Abtaudaten je Frequenz)",
               "mixed": " (bei Frost Netto-COP aus den Abtaudaten, sonst COP-Kennlinie)",
               "cop_line": " (COP-Kennlinie)"}.get(show.get("cop_source"), "")
        fig4.update_layout(height=260, margin=dict(l=10, r=10, t=30, b=10), title="Außentemperatur und COP" + src,
                           yaxis=dict(title="°C"), yaxis2=dict(title="COP", overlaying="y", side="right"),
                           legend=dict(orientation="h"))
    return fig, fig2, fig3, fig4


def render_plan_vs_reality() -> None:
    """Plan vs reality and the multi-day replay (storage phase 3)."""
    from floortwin import observer as obs_mod
    from floortwin import planeval
    with st.expander("Plan gegen Wirklichkeit"):
        t0, t1, _label = timerange.pick("pv", "3 Tage")
        rows = planeval.read_rows(_log_path(), t0, t1)
        ev = planeval.evaluate(rows)
        if not ev["plans"]:
            st.info("Im Zeitraum gibt es noch keine Speicherpläne im Log.")
            return
        c1, c2, c3, c4 = st.columns(4)
        for col, lead in zip((c1, c2, c3), ("1h", "3h", "6h")):
            r = ev["room"].get(lead)
            col.metric(f"Raum nach {lead[:-1]} h", "–" if not r else f"±{_de(round(r['mae'], 2))} K",
                       help="Mittlere Abweichung geplanter gegen gemessenen Raum; Schieflage > 0 = Plan zu warm.")
            if r:
                col.caption(f"Schieflage {_de(round(r['bias'], 2))} K · {r['n']} Pläne")
        c4.metric("Zeit im Band", "–" if ev["in_band_share"] is None else f"{_de(round(100 * ev['in_band_share']))} %")
        if ev.get("heat"):
            st.caption(f"Wärme der nächsten Stunde: geplant gegen geliefert ±{_de(round(ev['heat']['mae_kw'], 2))} kW "
                       f"(Schieflage {_de(round(ev['heat']['bias_kw'], 2))} kW, {ev['heat']['n']} Stunden).")
        if ev["room_series"]:
            df = pd.DataFrame(ev["room_series"])
            x = pd.to_datetime(df.t, unit="s", utc=True).dt.tz_convert("Europe/Berlin")
            fig = go.Figure()
            fig.add_trace(go.Scatter(x=x, y=df.measured, name="Raum gemessen"))
            fig.add_trace(go.Scatter(x=x, y=df.planned, name="Raum geplant (1 h vorher)", line=dict(dash="dot")))
            fig.update_layout(height=260, margin=dict(l=10, r=10, t=10, b=10), yaxis=dict(title="°C", tickformat=".2f"),
                              legend=dict(orientation="h"))
            charts.show(fig)
        if ev["heat_series"]:
            dh = pd.DataFrame(ev["heat_series"])
            x = pd.to_datetime(dh.t, unit="s", utc=True).dt.tz_convert("Europe/Berlin")
            fig = go.Figure()
            fig.add_trace(go.Bar(x=x, y=dh.delivered, name="geliefert (kW)"))
            fig.add_trace(go.Scatter(x=x, y=dh.planned, name="geplant (kW)", mode="markers+lines", line=dict(dash="dot")))
            fig.update_layout(height=240, margin=dict(l=10, r=10, t=10, b=10), yaxis_title="kW", legend=dict(orientation="h"))
            charts.show(fig)
        rows_t = []
        for day, d in ev["days"].items():
            rows_t.append({"Tag": day, "Starts": d.get("starts"), "geplant (Plan des Tages)": d.get("planned_starts"),
                           "Ø Lauf h": d.get("mean_run_h"), "längster Lauf h": d.get("longest_run_h"),
                           "Kosten gemessen €": d.get("measured_cost_eur"), "Kosten geplant €": d.get("planned_cost_eur")})
        st.dataframe(pd.DataFrame(rows_t).astype(object).where(pd.DataFrame(rows_t).notna(), "–"),
                     hide_index=True, width="stretch")
        st.caption("Starts aus der gelieferten Wärme (≥ 0,3 kW); Kosten gemessen = Heizstrom × Stundenpreis der "
                   "24 h nach dem ersten Plan des Tages (ab 0.23.0 im Log).")

        st.markdown("**Auswertung mehrerer Tage (Nachspielen)** – der Zeitraum wird auf dem Modell mit den "
                    "aufgezeichneten Preisen, PV und Außentemperaturen nachgespielt: Speicherplan mit den aktuellen "
                    "Einstellungen gegen Regler C ohne Speicher.")
        if st.button("Nachspielen", key="pv_replay"):
            bar = st.progress(0.0)
            p, _src = obs_mod.active_params()
            st.session_state["pv_replay_result"] = planeval.replay(rows, p, progress=lambda f: bar.progress(min(1.0, f)))
            bar.empty()
        rp = st.session_state.get("pv_replay_result")
        if rp:
            s, b = rp["storage"], rp["without_storage"]
            st.dataframe(pd.DataFrame([
                {"": "mit Speicher", "Kosten €/Tag": s["cost_eur_per_day"], "Starts": s["starts"], "Ø Lauf h": s["mean_run_h"],
                 "Zeit im Band": f"{round(100 * s['in_band_share'])} %", "Raum min–max °C": f"{s['room_min']}–{s['room_max']}"},
                {"": "ohne Speicher", "Kosten €/Tag": b["cost_eur_per_day"], "Starts": b["starts"], "Ø Lauf h": b["mean_run_h"],
                 "Zeit im Band": f"{round(100 * b['in_band_share'])} %", "Raum min–max °C": f"{b['room_min']}–{b['room_max']}"},
            ]), hide_index=True, width="stretch")
            st.caption(f"{rp['hours']} Stunden · Ersparnis {_de(rp['saving_eur_per_day'])} €/Tag · "
                       "Modellrechnung mit den echten Eingangsdaten (die Zukunft ist dabei bekannt).")
        elif rp is None and "pv_replay_result" in st.session_state:
            st.info("Für das Nachspielen fehlen Daten (Preise, Raum oder Estrich im Log).")


def render_cop_map() -> None:
    """Learned COP vs outdoor and supply temperature (storage phase 6)."""
    from floortwin import loadforecast as lf
    from floortwin import state as state_store
    lstate = (state_store.load() or {}).get("load_forecast") or {}
    fit = lf.cop_supply_fit(lstate)
    with st.expander("COP-Kennfeld (Außentemperatur × Vorlauf)"):
        if fit.get("calibrated"):
            st.success(f"Gelernt: COP sinkt um **{_de(round(100 * fit['loss_per_k'], 1))} % je Kelvin Vorlauf** "
                       f"(bei {_de(fit['outdoor_ref_c'])} °C außen und {_de(fit['supply_ref_c'])} °C Vorlauf, "
                       f"COP {_de(round(fit['cop_ref'], 2))}). Der Speicherplan rechnet damit.")
        else:
            st.info(f"Noch nicht kalibriert ({fit.get('bins', 0)} Klassen mit genug Daten; nötig: "
                    f"{lf.MAP_MIN_BINS} Klassen über mindestens {_de(lf.MAP_MIN_SUPPLY_RANGE_K)} K Vorlauf). Bis "
                    f"dahin gilt `storage_cop_per_k` = {_de(round(100 * float(config.STORAGE_COP_PER_K), 1))} %/K.")
        from floortwin import copmap_job
        hist = lstate.get("cop_map_history")
        if hist:
            st.caption(f"Aus dem Verlauf gelernt: {_de(hist.get('intervals') or 0)} Heizintervalle "
                       f"({str(hist.get('from'))[:10]} bis {str(hist.get('until'))[:10]}), seitdem laufend ergänzt.")
        if copmap_job.configured():
            pending = os.path.exists(os.path.join(tf.data_dir(), copmap_job.FLAG_FILE))
            if pending:
                st.caption("Neu lernen aus dem Verlauf ist angefordert – läuft im nächsten Zyklus im Hintergrund.")
            elif st.button("Aus dem Verlauf neu lernen", key="cop_relearn",
                           help="Baut das Kennfeld aus dem HA-Verlauf (Fit-Fenster) neu auf: Wärme, Strom, "
                                "Außentemperatur und Vorlauf je 10 min, nur Heizbetrieb."):
                copmap_job.request_relearn()
                st.success("Angefordert – FloorTwin lernt im nächsten Zyklus aus dem Verlauf (dauert ein paar Minuten).")
        else:
            st.caption("Zum Lernen aus dem Verlauf werden Wärme-, Strom-, Außen- und Vorlauf-Entität benötigt.")
        bins = lstate.get("cop_map") or {}
        if not bins:
            st.caption("Es werden Laufzeiten mit Vorlauf, Wärme und Strom gesammelt (je 2 K außen × 1 K Vorlauf).")
            return
        rows = []
        for key, b in bins.items():
            el = float(b.get("electric_kwh") or 0.0)
            if el <= 0:
                continue
            rows.append({"Außen °C": round(float(b["temp_energy_kwh"]) / el, 1),
                         "Vorlauf °C": round(float(b["supply_energy_kwh"]) / el, 1),
                         "COP": round(float(b["heat_kwh"]) / el, 2), "Stunden": round(float(b["hours"]), 1)})
        df = pd.DataFrame(rows)
        if not df.empty:
            fig = go.Figure(go.Scatter(x=df["Außen °C"], y=df["Vorlauf °C"], mode="markers+text",
                                       text=[f"{c:.1f}" for c in df["COP"]], textposition="top center",
                                       marker=dict(size=[8 + min(20.0, 2 * h) for h in df["Stunden"]],
                                                   color=df["COP"], colorscale="RdYlGn", showscale=True,
                                                   colorbar=dict(title="COP"))))
            fig.update_layout(height=320, margin=dict(l=10, r=10, t=10, b=10), xaxis_title="Außentemperatur °C",
                              yaxis_title="Vorlauf °C")
            charts.show(fig)
            st.caption("Punktgröße = Stunden mit Daten; Werte mit Abtauverlusten (netto).")


def render_storage() -> None:
    st.subheader("Estrich als Speicher")
    if str(config.STORAGE_MODE) == "off":
        st.info("Ausgeschaltet – die Preis-/PV-Offsets und Strompreise wirken dann nicht. Mit `storage_mode: shadow` "
                "plant FloorTwin, wann geheizt werden sollte, und zeigt die erwartete Ersparnis – ohne die Regelung "
                "zu ändern; mit `active` regelt der Plan.")
        return
    from floortwin import storage as _st
    from floortwin import supervisor
    for key, (_, attr, _) in SIM_KEYS.items():
        st.session_state.setdefault(key, _limit(key, float(getattr(config, attr))))
    sim = st.session_state.get("sim")
    row = sim["row"] if sim else _last_cycle("storage")
    inputs = sim["inputs"] if sim else _st.load_inputs()
    plan = (row or {}).get("storage") or {}
    if not plan.get("heat_kw"):
        last = _last_cycle() or {}
        why = {6: "die Heizung ist aus", 9: "Kühlbetrieb", 4: "Fühler fehlen", 3: "Home Assistant nicht erreichbar"}
        reason = why.get(last.get("status"), "der Beobachter ist noch nicht bereit oder es läuft noch eine ältere Version")
        st.info(f"Noch kein Plan – {reason}. Der Planer rechnet in jedem Zyklus der Heizperiode "
                "(auch während Warmwasser/Abtauen), sobald der Beobachter bereit ist.")
        return

    # --- what-if: band values, simulate, apply ----------------------------------------------
    with st.container(border=True):
        st.markdown("**Simulation** – Band ändern, simulieren, vergleichen; *Übernehmen* schreibt die Werte in "
                    "die Konfiguration.")
        c1, c2, c3 = st.columns(3)
        c1.number_input("Absenken bis Ziel − K (teurer Strom)", 0.0, 2.0, step=0.05, key="sim_expensive_k",
                        on_change=_freeze, help="So weit darf der Raum in teuren Stunden unter das Ziel fallen.")
        c2.number_input("Vorheizen bis Ziel + K (günstiger Strom)", 0.0, 2.0, step=0.05, key="sim_cheap_k",
                        on_change=_freeze, help="So weit darf der Raum mit günstigem Netzstrom über das Ziel geheizt werden.")
        c3.number_input("Vorheizen bis Ziel + K (PV-Überschuss)", 0.0, 2.0, step=0.05, key="sim_pv_k",
                        on_change=_freeze, help="So weit darf der Raum mit PV-Überschuss über das Ziel geheizt werden.")
        with st.expander("Erweitert"):
            e1, e2 = st.columns(2)
            e1.number_input(f"Komfortgewicht €/(K·h) (Standard {_de(config.DEFAULTS['storage_comfort_weight'])})",
                            0.0, COMFORT_MAX, step=0.01, key="sim_comfort_weight", on_change=_freeze,
                            help="Malus je Kelvin und Stunde unter dem Ziel. Höher = bleibt näher am Ziel, spart "
                                 f"weniger; 0 = nutzt das ganze Band. Obergrenze {_de(COMFORT_MAX)}.")
            e2.number_input(f"Glättung €/kW (Standard {_de(config.DEFAULTS['storage_smoothing_eur_per_kw'])})",
                            0.0, SMOOTHING_MAX, step=0.001, format="%.3f", key="sim_smoothing", on_change=_freeze,
                            help="Kosten je kW Änderung der Wärme von Stunde zu Stunde. Höher = ruhigere Pläne, "
                                 f"kleine Preisvorteile entfallen; 0 = Zickzack möglich. Obergrenze {_de(SMOOTHING_MAX)}.")
            e3, e4 = st.columns(2)
            e3.number_input(f"Kosten je Start € (Standard {_de(config.DEFAULTS['storage_start_cost_eur'])})",
                            0.0, 1.0, step=0.05, key="sim_start_cost", on_change=_freeze,
                            help="Jeder Verdichterstart kostet im Plan diesen Betrag. Höher = weniger Starts, "
                                 "längere Läufe. Obergrenze 1.")
            e4.number_input(f"Mindestlaufzeit h (Standard {config.DEFAULTS['storage_min_run_hours']})",
                            0.0, 8.0, step=1.0, format="%.0f", key="sim_min_run", on_change=_freeze,
                            help="Startet der Plan die Wärmepumpe, läuft sie mindestens so lange. Obergrenze 8.")
            e5, e6 = st.columns(2)
            e6.number_input("Abweichungskosten €/kWh (Standard "
                            f"{_de(config.DEFAULTS['storage_deviation_cost_eur_per_kwh'])})",
                            0.0, 0.2, step=0.01, key="sim_deviation", on_change=_freeze,
                            help="Gestaffelte Kosten für mehr oder weniger Wärme als Regler C in Stunden ohne "
                                 "PV-Überschuss: bis 0,5 kW einfach, bis 1,5 kW dreifach, darüber 7,5-fach. Höher = "
                                 "näher an Regler C, kein Pendeln zwischen Vollgas und Aus; 0 = aus.")
            e5.number_input("Kosten je kWh Planänderung € (Standard "
                            f"{_de(config.DEFAULTS['storage_plan_change_eur_per_kwh'])})",
                            0.0, 0.2, step=0.01, key="sim_plan_change", on_change=_freeze,
                            help="Jede kWh Abweichung vom vorherigen Plan (nächste Stunden) kostet diesen Betrag. "
                                 "Höher = ruhigere Pläne, kleine Vorteile entfallen. Obergrenze 0,2.")
        b1, b2, b3 = st.columns(3)
        do_sim = b1.button("Simulieren", type="primary", disabled=inputs is None, key="sim_run")
        do_apply = b2.button("Übernehmen", disabled=sim is None, key="sim_apply")
        b3.button("Zurücksetzen", disabled=sim is None, key="sim_reset",
                  on_click=_unfreeze)                  # 0.29.1: a callback runs before the inputs exist
        if inputs is None:
            st.caption("Für die Simulation fehlen noch die Planeingaben (ab 0.18.0 nach dem nächsten Zyklus).")
    if do_apply:
        band = _band_from_widgets()
        ok, msg = supervisor.save_options({opt: band[bk] for _, (bk, _, opt) in SIM_KEYS.items()})
        (st.success if ok else st.error)(msg)
        if ok:
            config.load()
            st.session_state["sim"] = None
            sim = None
    if do_sim and inputs is not None:
        _freeze()
        sim = st.session_state["sim"]
        band = _band_from_widgets()
        res = _st.simulate(sim["inputs"], band)
        if res.get("status") in ("ok", "band_violated"):
            sim["result"] = res
            room = res["room_end_of_hour"]
            sim["runs"].append({"Lauf": len(sim["runs"]) + 1, "Ausrollen −K": band["expensive_k"],
                                "Netz +K": band["cheap_k"], "PV +K": band["pv_k"],
                                "Ersparnis €/Tag": res["savings_eur_per_day"],
                                "Start €": band["start_cost"], "Mindestlauf h": band["min_run_hours"],
                                "Starts": res.get("plan_starts"), "längster Lauf h": res.get("plan_longest_run_h"),
                                "Raum min °C": min(room), "Raum max °C": max(room),
                                "Estrich max °C": max(res["screed_end_of_hour"]), "Status": res["status"]})
        else:
            st.error(f"Simulation fehlgeschlagen: {res.get('message', res.get('status'))}")
    if sim:
        st.warning(f"Eingefroren seit {sim['frozen_at']} – die Seite aktualisiert sich nicht, bis du sie verlässt, "
                   "*Übernehmen* oder *Zurücksetzen* klickst.")

    result = (sim or {}).get("result")
    shown = result or plan
    st.caption(f"Plan von {rep._local(row.get('ts'))}" + (" · Simulation" if result else ""))
    m1, m2, m3 = st.columns(3)
    m1.metric("Ersparnis " + ("(Simulation)" if result else "(Plan)"), f"{rep._f(shown.get('savings_eur_per_day'))} €/Tag",
              delta=None if not result else f"{rep._f(result['savings_eur_per_day'] - plan.get('savings_eur_per_day', 0))} "
              "gegenüber aktuellem Plan", delta_color="normal",
              help="Gegenüber Heizen ohne Speicher (Regler C hält das Ziel), gleiche Preise und PV.")
    m2.metric("Kosten " + ("Simulation" if result else "Plan"), f"{rep._f(shown.get('plan_cost_eur'))} €")
    m3.metric("Kosten ohne Speicher", f"{rep._f(shown.get('baseline_cost_eur'))} €")
    if shown.get("plan_starts") is not None:
        s1, s2, s3 = st.columns(3)
        s1.metric("Verdichterstarts (Plan)", shown["plan_starts"],
                  help="Starts im Planungszeitraum; eine schon laufende Wärmepumpe zählt nicht.")
        s2.metric("Längster Lauf (Plan)", f"{shown.get('plan_longest_run_h')} h")
        s3.metric("Planer", {"milp": "Ein/Aus-Plan", "lp_fallback": "Rückfall (ohne Ein/Aus)"}.get(
            shown.get("solver"), shown.get("solver") or "–"),
            help=f"Mindestleistung {rep._f(shown.get('min_heat_kw'))} kW, "
                 f"{rep._f(shown.get('start_cost_eur'))} € je Start, Mindestlauf {shown.get('min_run_hours')} h.")
    if not result:                                     # 0.30.0: how calm the plan is
        _, cyc24 = rep.load_log(_log_path(), pd.Timestamp(datetime.now(timezone.utc) - timedelta(hours=24)))
        ch = cyc24["plan_change_kwh"].dropna() if "plan_change_kwh" in cyc24 else pd.Series(dtype=float)
        wd = int(cyc24["start_withdrawn"].fillna(False).astype(bool).sum()) if "start_withdrawn" in cyc24 else 0
        q1, q2, q3 = st.columns(3)
        q1.metric("Planänderung jetzt", "–" if shown.get("plan_change_kwh") is None
                  else f"{rep._f(shown['plan_change_kwh'], 1)} kWh",
                  help="Wie viel Wärme der neue Plan in den nächsten 6 h anders verteilt als der vorherige. "
                       f"Jede kWh kostet im Plan {rep._f(shown.get('plan_change_eur_per_kwh'), 2)} €.")
        q2.metric("Planänderung Median 24 h", "–" if ch.empty else f"{rep._f(float(ch.median()), 1)} kWh")
        q3.metric("Zurückgezogene Starts 24 h", wd,
                  help="Angekündigte Starts, die der Plan vor dem Anlaufen des Verdichters wieder abgesagt hat. "
                       "Ein laufender Verdichter hält seine Mindestlaufzeit"
                       + (f" (noch {rep._f(shown['run_hours_left'], 1)} h)." if shown.get("run_hours_left") else "."))
    start = pd.Timestamp(row["ts"]).tz_convert("Europe/Berlin")
    x = [start + pd.Timedelta(hours=h) for h in range(len(shown["heat_kw"]))]
    band = _band_from_widgets() if result else {"expensive_k": float(config.PRICE_EXPENSIVE_OFFSET_K),
                                                 "cheap_k": float(config.PRICE_CHEAP_OFFSET_K),
                                                 "pv_k": float(config.PV_OFFSET_K)}
    fig, fig2, fig3, fig4 = _storage_figures(x, plan, result, row.get("target"), band,
                                             sent=(row.get("C") or {}).get("outlet"),
                                             now=((row.get("meas") or {}).get("room"),
                                                  (row.get("state") or {}).get("screed")))
    charts.show(fig)
    if plan.get("price_source"):
        st.caption(price_source_text(plan["price_source"], plan.get("price_fit")))
    if shown.get("heat_limits_source") == "profile":
        st.caption("Kleinste und größte Leistung je Stunde aus dem Verdichterprofil bei der vorhergesagten "
                   "Außentemperatur (Seite Wärmepumpe).")
    elif shown.get("heat_limits_source") == "profile+defrost":
        st.caption("Kleinste und größte Leistung je Stunde aus dem Verdichterprofil bei der vorhergesagten "
                   "Außentemperatur, **netto nach Abtauen** (Abtauprofil, Seite Wärmepumpe): damit rechnet der "
                   "Planer. „Brutto“ ist die höchste gehaltene Frequenz ohne Abtauverluste – so viel liefert der "
                   "Verdichter, während er heizt; im Mittel über die Abtauzyklen kommt nur „netto“ an.")
    if fig4 is not None:
        charts.show(fig4)
        st.caption("Der Plan rechnet jede Stunde mit dem COP bei der vorhergesagten Außentemperatur (gelernte "
                   "COP-Linie) – wärmere Stunden sind billiger, dazu kommt der COP-Verlust durch höheren Vorlauf.")
    charts.show(fig2)
    charts.show(fig3)
    st.caption("Vorlauf: Stundenmittel des erwarteten Vorlaufs (Estrich + Wärme ÷ Wärmeübergang); Lücken = keine "
               "Wärme geplant (Wärmepumpe aus). Gesendet wird zusätzlich die Anpassung an die Wärmepumpe "
               "(Startvorschub, Rückführung der gelieferten Wärme, Laufuntergrenze) – die Raute zeigt den Wert jetzt.")
    if sim and sim["runs"]:
        st.caption("Simulationsläufe")
        st.dataframe(pd.DataFrame(sim["runs"]), hide_index=True, width="stretch")
    if not sim:
        st.caption("Erwartete Ersparnis je Plan")
        t0, t1, label = timerange.pick("savings", "3 Tage")
        res_log, cyc = rep.load_log(_log_path(), _ts(t0), _ts(t1))
        if len(cyc) and "storage_savings_day" in cyc and cyc.storage_savings_day.notna().any():
            t = cyc.ts.dt.tz_convert("Europe/Berlin")
            fig3 = go.Figure(go.Scatter(x=t, y=cyc.storage_savings_day, name="erwartete Ersparnis"))
            fig3.update_layout(height=220, margin=dict(l=10, r=10, t=10, b=10), yaxis_title="€/Tag")
            charts.show(fig3)
        else:
            st.caption(f"Keine Pläne im Zeitraum ({label}).")
    render_cop_map()
    render_plan_vs_reality()
    if str(config.STORAGE_MODE) == "active":
        st.caption("Aktiv: der Vorlauf folgt dem Plan" + ("" if config.MODE == "active" else
                   " (FloorTwin selbst ist im Shadow-Modus – nichts wird gesendet)") + ". Die Preis-/PV-Offsets "
                   "verschieben das Ziel nicht, sie sind das Band. Ohne gültigen Plan hält Regler C das Ziel ohne Offsets.")
    else:
        st.caption("Shadow: der Plan wird nur berechnet und angezeigt. Regler C hält das Ziel ohne Preis-/PV-Offsets; "
                   "die Offsets sind nur das Band des Plans.")


def render_fit() -> None:
    st.subheader("Nächtlicher Fit")
    status = tf.status()
    level, text = rep.fit_headline(status)
    getattr(st, level)(text)
    last = tf._read_json(os.path.join(tf.data_dir(), tf.LAST_RUN_FILE))
    nxt = rep.next_run(config.TWO_NODE_FIT_TIME, last)
    c1, c2, c3 = st.columns(3)
    if status and status.get("store_from") and status.get("store_to"):
        days = (pd.Timestamp(status["store_to"]) - pd.Timestamp(status["store_from"])).total_seconds() / 86400
        c1.metric("Datenbasis", f"{days:.0f} Tage")
    else:
        c1.metric("Datenbasis", "–")
    c2.metric("Nächster Lauf", nxt.strftime("%d.%m. %H:%M") if config.TWO_NODE_FIT_ENABLED else "aus")
    source = config.TWO_NODE_PARAMS_SOURCE if _auto_params() else "config"
    c3.metric("Regler nutzt", "gefitteten Satz" if source == "auto" else "festen Satz",
              help="Einstellbar mit two_node_params_source (config | auto).")
    b1, b2 = st.columns(2)
    with b1:
        if st.button("▶️ Fit jetzt starten", key="ft_fit_now"):
            try:
                os.makedirs(os.path.dirname(tf.flag_file()), exist_ok=True)
                with open(tf.flag_file(), "w", encoding="utf-8") as fh:
                    fh.write(datetime.now(timezone.utc).isoformat())
                st.success("Fit angefordert – startet im nächsten Zyklus.")
            except OSError as exc:
                st.error(f"Konnte den Fit nicht anfordern: {exc}")
    with b2:
        up = st.file_uploader("Startdaten (two_node_seed.csv.gz)", type=["gz", "csv"], key="ft_seed")
        if up is not None:
            seed = os.path.join(tf.data_dir(), "seed")
            os.makedirs(seed, exist_ok=True)
            name = os.path.basename(up.name) or "two_node_seed.csv.gz"
            with open(os.path.join(seed, name), "wb") as fh:
                fh.write(up.getbuffer())
            st.success(f"{name} gespeichert – Übernahme beim nächsten Fit.")
    fitres = (status or {}).get("fit")
    if fitres:
        with st.expander("Details des letzten Laufs"):
            sets = {"fest (Optionen)": _config_params(), "gefittet": _auto_params(),
                    "Vorschlag letzter Lauf": fitres.get("params_raw")}
            st.dataframe(rep.param_table(sets), hide_index=True, width="stretch")
            changes = rep.describe_changes(fitres.get("params_current"), fitres.get("params_new"))
            if changes:
                st.markdown("\n".join(f"- {c}" for c in changes))
    table = rep.history_table(os.path.join(tf.data_dir(), tf.HISTORY_FILE))
    if not table.empty:
        with st.expander("Bisherige Läufe"):
            st.dataframe(table, hide_index=True, width="stretch")
    render_fit_compare()


def render_fit_compare() -> None:
    """0.41.0: fit window comparison – 60 days against all heating days; the owner decides."""
    cmp = tf.load_compare()
    if not cmp and tf.import_start() is None:
        return
    st.markdown("#### Fenster-Vergleich")
    st.caption(f"Vergleicht den Fit über {int(config.TWO_NODE_FIT_WINDOW_DAYS)} Tage mit dem Fit über alle Heiztage "
               "(Datenimport + HA). Beide werden an denselben zurückgehaltenen Tagen geprüft: den neuesten "
               "Tagen und den kältesten Heiztagen. Umgestellt wird nur per Knopf.")
    uses = bool(config.TWO_NODE_FIT_USE_IMPORT)
    st.write(f"Aktuell: **{'ganzer Zeitraum' if uses else f'{int(config.TWO_NODE_FIT_WINDOW_DAYS)} Tage'}**")
    if cmp and cmp.get("status") == "ok":
        rows = []
        names = {"short": f"{int(config.TWO_NODE_FIT_WINDOW_DAYS)} Tage", "long": "ganzer Zeitraum"}
        for key in ("short", "long"):
            v = (cmp.get("variants") or {}).get(key) or {}
            rows.append({"Fenster": names[key], "Tage": v.get("days"), "Trainingsfenster": v.get("n_train"),
                         "Außentemp. von": v.get("at_min"), "bis": v.get("at_max"),
                         "MAE 4 h neueste Tage": v.get("mae_new"), "MAE 4 h kälteste Tage": v.get("mae_cold"),
                         "Rechenzeit s": v.get("duration_s"), "Hinweis": v.get("reason") or ""})
        cur = cmp.get("current") or {}
        rows.append({"Fenster": "aktueller Satz", "MAE 4 h neueste Tage": cur.get("mae_new"),
                     "MAE 4 h kälteste Tage": cur.get("mae_cold")})
        st.dataframe(pd.DataFrame(rows), hide_index=True, width="stretch")
        if cmp.get("cold_days"):
            st.caption(f"Kälteste Heiztage ({cmp.get('cold_at')} °C im Mittel): {', '.join(cmp['cold_days'])} · "
                       f"gerechnet {str(cmp.get('ts', ''))[:16].replace('T', ' ')} UTC")
        better = cmp.get("better")
        if better:
            st.info("Genauer: **" + names[better] + "** (Mittel aus beiden Prüfungen, kleiner ist besser).")
    elif cmp:
        st.warning(f"Vergleich nicht möglich: {cmp.get('reason', '–')}")
    else:
        st.caption("Noch kein Vergleich – er läuft nach „Übernehmen“ im Datenimport oder per Knopf.")
    from floortwin import supervisor
    c1, c2, c3 = st.columns(3)
    if c1.button("Vergleich neu rechnen", key="ft_cmp_run"):
        tf.request_compare()
        st.success("Vergleich angefordert – läuft mit dem nächsten Fit (startet im nächsten Zyklus).")
    if c2.button("Ganzen Zeitraum verwenden", key="ft_cmp_long", disabled=uses):
        ok, msg = supervisor.save_options({"two_node_fit_use_import": True})
        (st.success if ok else st.error)(msg)
    if c3.button(f"{int(config.TWO_NODE_FIT_WINDOW_DAYS)} Tage behalten", key="ft_cmp_short", disabled=not uses):
        ok, msg = supervisor.save_options({"two_node_fit_use_import": False})
        (st.success if ok else st.error)(msg)


def render_evaluation() -> None:
    st.subheader("Log-Auswertung")
    st.caption("Fasst das FloorTwin-Log in Worten zusammen: Genauigkeit, Komfort, Vergleich mit der laufenden Heizung (im Shadow) "
               "und ob die Kriterien für den nächsten Schritt erfüllt sind.")
    t0, t1, period = timerange.pick("eval", "7 Tage", ("24 h", "3 Tage", "7 Tage", "14 Tage", timerange.ALL,
                                                      timerange.DATE))
    exists = os.path.exists(_log_path()) or os.path.exists(_log_path() + ".1")
    if st.button("📊 Log auswerten", key="ft_eval", disabled=not exists):
        res, cyc = rep.load_log(_log_path(), _ts(t0), _ts(t1))
        st.session_state["ft_eval_result"] = (period, rep.summarize_floortwin(res, cyc))
    stored = st.session_state.get("ft_eval_result")
    if stored:
        label, summary = stored
        st.markdown(f"#### Auswertung – {label}")
        st.markdown("\n".join(f"- {line}" for line in rep.explain_floortwin(summary)))
        table = rep.accuracy_table(summary)
        if not table.empty:
            with st.expander("Alle Zahlen"):
                st.dataframe(table, hide_index=True, width="stretch")


def render_export() -> None:
    """0.29.0: one ZIP with everything the dashboard shows and learns, for an offline analysis."""
    from floortwin import export
    with st.expander("Export für die Analyse"):
        st.caption("Ein ZIP mit allen gelernten Daten und Kurven (Verdichterprofil, Abtau-Profil, COP-Linie und "
                   "COP-Kennfeld, Modellparameter, Fit-Verlauf, Prognose-Bias), dem aktuellen Speicherplan je "
                   "Stunde, den Optionen und dem Regel-Log als JSON und CSV. Die README im ZIP sagt zu jeder Datei, "
                   "was sie ist und wo FloorTwin sie verwendet. Enthält keine Passwörter oder Tokens.")
        days = st.segmented_control("Log-Zeitraum", [1, 3, 7, 14, 0], default=7, key="export_days",
                                    format_func=lambda d: "alles" if d == 0 else f"{d} Tag" + ("" if d == 1 else "e"))
        if st.button("Export erstellen", key="export_build"):
            with st.spinner("Export wird erstellt …"):
                st.session_state["export_zip"] = (export.build_zip(None if not days else float(days)),
                                                  export.file_name())
        if st.session_state.get("export_zip"):
            data, name = st.session_state["export_zip"]
            st.download_button(f"{name} herunterladen ({len(data) // 1024} kB)", data, file_name=name,
                               mime="application/zip", key="export_download")


def render_glossary() -> None:
    with st.expander("Was bedeuten die Begriffe?"):
        st.markdown("""
- **Zwei-Knoten-Modell:** das Haus mit zwei Wärmespeichern – Raum und Estrich. Die Wärmepumpe heizt den Estrich,
  der Estrich den Raum. Deshalb reagiert der Raum erst nach Stunden.
- **Regler C (Estrich-Kaskade):** rechnet aus, wie warm der Estrich sein muss, damit der Raum das Ziel hält
  (Estrich-Soll), und welcher Vorlauf ihn in etwa 2,5 h dorthin bringt. Weicht der Raum ab, wird der Estrich-Soll
  angepasst; der I-Anteil gleicht dauerhafte Abweichungen langsam aus.
- **Pause:** braucht der Estrich keine Wärme, sendet FloorTwin einen Vorlauf unter dem aktuellen – die NIBE baut
  Gradminuten ab und pausiert.
- **Sicherheitskette:** Grenzen (min/max), Schrittbegrenzung je Zyklus, Totband gegen Kleinständerungen.
- **Shadow / aktiv:** im Shadow rechnet FloorTwin nur und schreibt `sensor.floortwin_*`; aktiv schreibt es den
  Vorlauf und die gemeinsamen Sensoren. Es sendet nie, solange das Legacy-Add-on noch läuft.
- **Notfall-Heizkurve:** ohne aktuellen Beobachter (z. B. nach langem Ausfall) die Heizkurve des Modells.
- **Unerklärte Wärme:** Wärme, deren Ursache das Modell nicht kennt (Personen, Kochen, Lüften).
""")


WZ_FIELDS = [  # key, label, kind, extra
    ("heat_load_kw", "Heizlast bei NAT (kW)", "num", dict(min_value=1.0, max_value=40.0, step=0.5,
     help="Aus der Heizlastberechnung (Heizlast des ganzen Hauses).")),
    ("nat_c", "Norm-Außentemperatur NAT (°C)", "num", dict(min_value=-25.0, max_value=0.0, step=1.0,
     help="Auslegungstemperatur des Standorts, z. B. −12 °C.")),
    ("design_indoor_c", "Raumtemperatur der Heizlastberechnung (°C)", "num", dict(min_value=16.0, max_value=24.0,
     step=0.5, help="Meist 20 °C – nicht die heutige Soll-Raumtemperatur.")),
    ("heated_area_m2", "Beheizte Wohnfläche (m²)", "num", dict(min_value=20.0, max_value=1000.0, step=5.0)),
    ("floor_area_m2", "Fläche mit Fußbodenheizung (m²)", "num", dict(min_value=10.0, max_value=1000.0, step=5.0)),
    ("screed_cm", "Estrichdicke (cm)", "num", dict(min_value=2.0, max_value=12.0, step=0.5,
     help="Zementestrich über den Rohren, üblich 4,5–7 cm.")),
    ("covering", "Bodenbelag (überwiegend)", "sel", None),
    ("construction", "Bauweise", "sel", None),
    ("hp_kw", "Nennwärmeleistung der Wärmepumpe (kW)", "num", dict(min_value=1.0, max_value=40.0, step=0.5)),
    ("flow_lpm", "Durchfluss Heizkreis (l/min)", "num", dict(min_value=2.0, max_value=60.0, step=0.5)),
    ("fireplace_kw", "Kamin-Nennleistung (kW, 0 = keiner)", "num", dict(min_value=0.0, max_value=20.0, step=0.5)),
    ("glazing", "Fensterflächen Richtung Sonne", "sel", None),
]


def first_start() -> bool:
    """No fitted parameters yet and the model options still at their defaults."""
    if _auto_params():
        return False
    return all(abs(float(getattr(config, f"TWO_NODE_{k.upper()}")) - float(config.DEFAULTS[f"two_node_{k}"])) < 1e-9
               for k in ("cr", "cs", "r", "u"))


def render_setup() -> None:
    from floortwin import model as tn
    from floortwin import supervisor
    from floortwin import wizard
    st.subheader("Einrichtung – Startwerte aus den Hausdaten")
    st.markdown("Aus wenigen Hausdaten errechnet FloorTwin die ersten Modellparameter. Der **nächtliche Fit** "
                "verbessert sie danach aus den Messwerten – die Startwerte müssen nur ungefähr stimmen.")
    defaults = wizard.house_defaults()
    options = {"covering": list(wizard.COVERINGS), "construction": list(wizard.CONSTRUCTION),
               "glazing": list(wizard.GLAZING)}
    cols = st.columns(2)
    for i, (key, label, kind, extra) in enumerate(WZ_FIELDS):
        st.session_state.setdefault(f"wz_{key}", defaults[key])
        with cols[i % 2]:
            if kind == "num":
                st.number_input(label, key=f"wz_{key}", **extra)
            else:
                st.selectbox(label, options[key], key=f"wz_{key}",
                             help="Holzständerhäuser mit Estrichböden sind thermisch schwerer, als man denkt."
                             if key == "construction" else None)
    house = wizard.HouseData(**{k: st.session_state[f"wz_{k}"] for k, *_ in WZ_FIELDS})
    new = wizard.estimate(house)
    p_new = wizard.to_model(new)
    p_cur = tn.TwoNodeParams(**{k: v for k, v in _config_params().items()
                                if k in ("cr", "cs", "r", "u", "gpv", "bl", "gfp", "q0", "s0", "eta")},
                             flow_lpm=float(config.TWO_NODE_FLOW_LPM), p_max=float(config.TWO_NODE_P_MAX_KW))
    auto = _auto_params() or {}

    rows = []
    for k in ("u", "cs", "r", "cr", "gpv", "gfp", "q0", "s0", "eta", "flow_lpm", "p_max_kw"):
        info = rep.PARAM_INFO.get(k, ({"flow_lpm": "Durchfluss", "p_max_kw": "WP-Leistung max."}.get(k, k),
                                      {"flow_lpm": "l/min", "p_max_kw": "kW"}.get(k, ""), ""))
        cur = float(getattr(config, f"TWO_NODE_{k.upper()}"))
        row_ = {"Parameter": info[0], "Einheit": info[1], "neu (Hausdaten)": new[k],
                "aktuell (Konfiguration)": round(cur, 4)}
        if auto:
            row_["Fit (nächtlich)"] = round(float(auto[k]), 4) if k in auto else "–"
        rows.append(row_)
    st.dataframe(pd.DataFrame(rows), hide_index=True, width="stretch", height=35 * (len(rows) + 1) + 3)
    st.caption("Plausibilität der neuen Werte")
    st.dataframe(pd.DataFrame(wizard.checks(p_new, house)), hide_index=True, width="stretch")

    last = _last_cycle() or {}
    target = float(last.get("target") or 21.0)          # heating curve at the current room target
    c_new, c_cur = wizard.heating_curve(p_new, target), wizard.heating_curve(p_cur, target)
    fig = go.Figure()
    fig.add_trace(go.Scatter(x=c_new["outdoor"], y=c_new["supply"], name="Vorlauf neu (°C)"))
    fig.add_trace(go.Scatter(x=c_cur["outdoor"], y=c_cur["supply"], name="Vorlauf aktuell (°C)", line=dict(dash="dash")))
    fig.add_trace(go.Scatter(x=c_new["outdoor"], y=c_new["load_kw"], name="Heizlast neu (kW)", yaxis="y2",
                             line=dict(color="#c0504d")))
    fig.add_trace(go.Scatter(x=c_cur["outdoor"], y=c_cur["load_kw"], name="Heizlast aktuell (kW)", yaxis="y2",
                             line=dict(color="#c0504d", dash="dash")))
    fig.update_layout(height=340, margin=dict(l=10, r=10, t=30, b=10),
                      title=f"Heizkurve und Heizlast bei {_de(round(target, 1))} °C Raumziel",
                      xaxis_title="Außentemperatur °C", yaxis=dict(title="Vorlauf °C", tickformat=".0f"),
                      yaxis2=dict(title="Heizlast kW", overlaying="y", side="right", showgrid=False, tickformat=".1f"),
                      legend=dict(orientation="h", y=-0.3))
    charts.show(fig)
    s_new, s_cur = wizard.step_room(p_new), wizard.step_room(p_cur)
    fig2 = go.Figure()
    fig2.add_trace(go.Scatter(x=s_new["hours"], y=s_new["room_k"], name="neu"))
    fig2.add_trace(go.Scatter(x=s_cur["hours"], y=s_cur["room_k"], name="aktuell", line=dict(dash="dash")))
    fig2.update_layout(height=300, margin=dict(l=10, r=10, t=30, b=10),
                       title="Sprungantwort: +2 K Vorlauf → Raumtemperatur",
                       xaxis_title="Stunden", yaxis=dict(title="K", tickformat=".1f"),
                       legend=dict(orientation="h", y=-0.3))
    charts.show(fig2)

    if auto:
        st.info("Es gibt bereits gefittete Werte. *Übernehmen* schreibt die Startwerte in die Konfiguration und "
                "stellt `two_node_params_source` auf `auto`: FloorTwin rechnet weiter mit dem Fit, die Startwerte "
                "wirken erst, wenn du auf `config` umstellst oder der Fit zurückgesetzt wird.")
    else:
        st.caption("*Übernehmen* schreibt die Startwerte und stellt `two_node_params_source` auf `auto`: sobald der "
                   "nächtliche Fit gelaufen ist, rechnet FloorTwin mit den gelernten Werten.")
    if st.button("Übernehmen", type="primary", key="wz_apply"):
        # 0.56.0: also "auto", so the nightly fit takes over from these start values once it has run
        ok, msg = supervisor.save_options(dict(wizard.to_options(new), two_node_params_source="auto"))
        (st.success if ok else st.error)(msg)
        if ok:
            config.load()


KIND_DE = {"fixed_speed": "Ein/Aus (feste Drehzahl)", "stepped": "Stufen", "modulating": "modulierend",
           "unknown": "noch unbekannt"}


def render_hp_profile() -> None:
    """Compressor power profile learned from frequency, source temperature and heat (0.24.0)."""
    from floortwin import hpprofile
    from floortwin import supervisor
    st.subheader("Verdichter-Leistungsprofil")
    if not config.HP_COMPRESSOR_FREQUENCY_ENTITY:
        st.info("Trage in der Konfiguration `hp_compressor_frequency_entity` ein (Verdichterfrequenz in Hz). "
                "FloorTwin lernt dann aus dem HA-Verlauf, welche Wärme der Verdichter bei welcher Frequenz und "
                "Quellentemperatur liefert – sofort aus den alten Daten, danach jede Nacht mit dem Fit. Bei "
                "Erdwärmepumpen zusätzlich `hp_source_temperature_entity` (Sole ein).")
        return
    if st.button("Jetzt aus dem Verlauf lernen", key="hpp_learn"):
        from floortwin.ha import create_ha_client
        with st.spinner("Lese den Verlauf aus Home Assistant …"):
            info = hpprofile.update(create_ha_client())
        (st.success if info.get("status") == "ok" else st.warning)(
            f"{info.get('steady_minutes_added', 0)} stationäre Minuten neu gelernt "
            f"({info.get('chunks', 0)} Tage abgefragt)." if info.get("status") != "skipped" else info.get("reason"))
    s = hpprofile.summary()
    res, kd = s["fit"], s["kind"]
    src = "Sole ein" if config.HP_SOURCE_TEMPERATURE_ENTITY else "Außentemperatur"
    c1, c2, c3 = st.columns(3)
    c1.metric("Verdichter", KIND_DE.get(kd.get("kind"), kd.get("kind")))
    c2.metric("Stationäre Laufzeit", f"{s['minutes'] / 60.0:.0f} h".replace(".", ","))
    c3.metric("Klassen", res.get("bins", 0))
    if not s["minutes"]:
        st.caption("Noch keine Daten – das erste Lernen aus dem Verlauf läuft im Hintergrund oder per Knopf.")
        return
    if res.get("calibrated"):
        c = res["coef"]
        formula = f"{_de(round(c['a'], 2))} + {_de(round(c['b'], 4))}·f"
        if res.get("uses_temperature"):
            formula += f" + {_de(round(c['c'], 3))}·T + {_de(round(c['d'], 5))}·f·T"
        st.success(f"Wärme [kW] = {formula}  (f in Hz, T = {src} in °C; Abweichung ±{_de(res['rmse_kw'])} kW)")
        if not res.get("uses_temperature"):
            st.caption(f"Die Daten decken erst {_de(res.get('temp_range_k', 0))} K {src} ab – der Einfluss der "
                       f"Temperatur wird ab {_de(hpprofile.MIN_TEMP_RANGE_K)} K gelernt.")
    else:
        st.info(f"Noch nicht kalibriert: nötig sind {hpprofile.MIN_BINS} Klassen (je "
                f"{_de(hpprofile.MIN_BIN_MINUTES)} min) über mindestens {_de(hpprofile.MIN_FREQ_RANGE_HZ)} Hz.")
    rows = hpprofile.bin_means(hpprofile.load())
    if rows:
        df = pd.DataFrame(rows)
        fig = go.Figure(go.Scatter(x=df["freq_hz"], y=df["heat_kw"], mode="markers", name="gemessen",
                                   marker=dict(size=[6 + min(18.0, m / 30.0) for m in df["minutes"]],
                                               color=df["temp_c"], colorscale="RdBu_r", showscale=True,
                                               colorbar=dict(title="°C"))))
        if res.get("coef"):
            f = [res["freq_min_hz"] + k * (res["freq_max_hz"] - res["freq_min_hz"]) / 20 for k in range(21)]
            temps = hpprofile.REPORT_TEMPS if res.get("uses_temperature") else (None,)
            for t in temps:
                fig.add_trace(go.Scatter(x=f, y=[hpprofile.heat_kw(res, x, t or 0.0) for x in f], mode="lines",
                                         name="Kennlinie" if t is None else f"{_de(t)} °C",
                                         line=dict(width=1.5, dash="dot")))
        fig.update_layout(height=340, margin=dict(l=10, r=10, t=10, b=10), xaxis_title="Verdichterfrequenz Hz",
                          yaxis_title="Wärmeleistung kW", legend=dict(orientation="h"))
        charts.show(fig)
        st.caption("Punkte = Klassen (5 Hz × 2 K), Größe = Minuten, Farbe = Quellentemperatur. Nur stationäre "
                   "Heizminuten: Verdichter ≥ 20 min an (Anlauf), Frequenz 5 min ruhig, kein Warmwasser, nicht 10 min "
                   "vor bis 20 min nach dem Abtauen.")
    pt = s["per_temp"]
    if pt:
        if kd.get("kind") == "stepped":
            fig = go.Figure()
            for i in range(max(len(r["peaks_hz"]) for r in pt)):
                pts = [(r["temp_c"], r["peaks_hz"][i]) for r in pt if len(r["peaks_hz"]) > i]
                fig.add_trace(go.Scatter(x=[a for a, _ in pts], y=[b for _, b in pts], mode="lines+markers",
                                         name=f"Stufe {i + 1}"))
            fig.update_layout(height=260, margin=dict(l=10, r=10, t=10, b=10), xaxis_title=f"{src} °C",
                              yaxis_title="Frequenz Hz", legend=dict(orientation="h"))
            charts.show(fig)
            st.caption("Häufigste Frequenzen je Temperaturklasse – die Stufen der Wärmepumpe.")
        lim = hpprofile.heat_limits([r["temp_c"] for r in pt])
        net = None
        try:
            from floortwin import dfprofile
            if lim and dfprofile.calibrated():                    # 0.32.1: what the plan really uses
                net = dfprofile.net_limits([r["temp_c"] for r in pt], [None] * len(pt), lim)["max_kw"]
        except Exception:
            net = None
        st.dataframe(pd.DataFrame([{f"{src} °C": _de(r["temp_c"]), "kleinste Frequenz Hz": r["f_min_hz"],
                                    "kleinste Wärme kW": r["heat_min_kw"], "übliche Frequenz Hz (P90)": r["f_max_hz"],
                                    "übliche Wärme kW (P90)": r["heat_max_kw"],
                                    "Planer max. brutto kW": lim["max_kw"][i] if lim else None,
                                    "Planer max. netto kW": net[i] if net else None,
                                    "Stufen Hz": ", ".join(str(x) for x in r["peaks_hz"]),
                                    "Minuten": r["minutes"]} for i, r in enumerate(pt)]), hide_index=True, width="stretch")
        st.caption("„Übliche Frequenz“: 90 % der Heizminuten dieser Klasse lagen darunter – seltene hohe Stufen "
                   "erscheinen nur unter „Stufen“. Der Speicherplan rechnet als größte Leistung mit der höchsten "
                   "je gehaltenen Frequenz"
                   + (f" ({_de(lim['f_high_hz'])} Hz, über alle Temperaturen)" if lim else "")
                   + " bei der jeweiligen Temperatur („Planer max. brutto“); mit dem Abtauprofil davon nur der Teil, "
                   "der über die Abtauzyklen im Mittel ankommt („Planer max. netto“ – diese Grenze nutzt der Plan). "
                   "Die Frequenz wählt die Wärmepumpe selbst: "
                   "braucht es mehr Wärme, fallen die Gradminuten und sie schaltet höher.")
        last = _last_cycle()
        ta = ((last or {}).get("meas") or {}).get("outdoor")
        hint = hpprofile.min_heat_hint(s, ta)
        if hint is not None and res.get("calibrated"):
            st.markdown(f"Kleinste Dauerleistung bei {_de(ta)} °C: **{_de(hint)} kW** – derzeit "
                        f"`hp_min_heat_kw` = {_de(float(config.HP_MIN_HEAT_KW))} kW.")
            if config.STORAGE_HEAT_LIMITS_FROM_PROFILE:
                st.caption("Der Speicherplan nimmt kleinste und größte Leistung jeder Stunde aus diesem Profil "
                           "(vorhergesagte Außentemperatur); `hp_min_heat_kw` gilt für Regler C ohne Plan und als "
                           "Rückfall, solange das Profil nicht kalibriert ist.")
            if abs(hint - float(config.HP_MIN_HEAT_KW)) >= 0.1 and st.button(
                    f"hp_min_heat_kw = {_de(round(hint, 1))} übernehmen", key="hpp_apply"):
                ok, msg = supervisor.save_options({"hp_min_heat_kw": round(hint, 1)})
                (st.success if ok else st.error)(msg)
                if ok:
                    config.load()


FL_BLUE, FL_ORANGE, FL_RED, FL_GREY = "#1f5fbf", "#e08a1e", "#c0504d", "#7f7f7f"


def _freqlimit_series(start: Optional[datetime] = None, end: Optional[datetime] = None) -> pd.DataFrame:
    """Per cycle from ``start`` to ``end`` (default: the last 24 h): cap, real frequency, heat and icing
    (0.46.0, for the charts; 0.48.0: time range)."""
    import json
    path = _log_path()
    if start is None and end is None:
        start = datetime.now(timezone.utc) - timedelta(hours=24)
    rows = []
    for p in (path + ".1", path):
        if not os.path.exists(p):
            continue
        with open(p, encoding="utf-8") as fh:
            for line in fh:
                if '"freqlimit"' not in line:
                    continue
                try:
                    r = json.loads(line)
                except ValueError:
                    continue
                fl = r.get("freqlimit") or {}
                if r.get("type") != "cycle" or not fl:
                    continue
                ts = pd.Timestamp(r.get("ts"))
                if ts.tzinfo is None:
                    ts = ts.tz_localize("UTC")
                if not timerange.in_range(ts, start, end):
                    continue
                rows.append({"ts": ts, "hz": fl.get("hz"), "freq": fl.get("freq_now_hz"),
                             "status": fl.get("status"), "wanted": fl.get("wanted_kw"),
                             "predicted": fl.get("predicted_kw"), "delivered": fl.get("delivered_kw"),
                             "gap": fl.get("gap_k"), "gap_ref": fl.get("gap_ref_k"),
                             "factor": fl.get("ice_factor"), "extra": fl.get("ice_extra_hz"),
                             "trim": fl.get("trim_kw")})
    df = pd.DataFrame(rows)
    if len(df):
        df["ts"] = pd.to_datetime(df["ts"], utc=True).dt.tz_convert(datetime.now().astimezone().tzinfo)
        live = df["status"].isin(["limiting", "shadow"])          # not during a defrost / hot water
        for col in ("predicted", "delivered", "gap", "gap_ref", "factor"):
            df[col] = df[col].where(live)
        df["delivered"] = df["delivered"].where(df["delivered"] >= 0)   # a defrost inside the interval
    return df


def _fl_layout(fig, height: int, x: str, y: str) -> None:
    fig.update_layout(height=height, margin=dict(l=10, r=10, t=10, b=10), xaxis_title=x, yaxis_title=y,
                      plot_bgcolor="rgba(0,0,0,0)", hovermode="x unified" if x == "" else "closest")
    fig.update_xaxes(showgrid=False)
    fig.update_yaxes(gridcolor="rgba(127,127,127,0.2)", zeroline=False)


def render_freqlimit_learning() -> None:
    """0.46.0: what the frequency limit learned and how – profile vs measurement, icing, smallest Hz."""
    from floortwin import freqlimit
    from floortwin import state as state_store
    if not config.HP_FREQ_LIMIT_ENABLED or not config.HP_COMPRESSOR_FREQUENCY_ENTITY:
        return
    st.subheader("Verdichtergrenze: Lernfortschritt")
    fst = (state_store.load() or {}).get("freqlimit") or {}
    log = [e for e in (fst.get("log") or []) if isinstance(e, dict)]
    heat = [e for e in log if e.get("kind") == "heat"]
    ice = fst.get("ice") or {}
    c1, c2, c3 = st.columns(3)
    c1.metric("Abgleiche mit der Messung", len(heat),
              delta=f"{sum(1 for e in heat if e.get('changed'))} übernommen", delta_color="off")
    c2.metric("Leistungsverlust je K Vereisung", f"{rep._f(freqlimit.ice_slope(fst) * 100.0, 1)} %",
              delta="gelernt" if "a" in ice else "Startwert aus deinen Daten", delta_color="off")
    floors = fst.get("floor") or {}
    c3.metric("Kleinste Frequenz gelernt", f"{len(floors)} °C-Stufen")

    t0, t1, label = timerange.pick("freqlimit", "24 h")
    df = _freqlimit_series(t0 or datetime(1970, 1, 1, tzinfo=timezone.utc), t1)
    if not len(df):
        st.caption(f"Im Zeitraum ({label}) keine Zyklen mit Verdichtergrenze im Log.")
    if len(df) and df["freq"].notna().any():
        fig = go.Figure()
        fig.add_trace(go.Scatter(x=df["ts"], y=df["hz"], name="Grenze (gesendet)", line=dict(shape="hv", color=FL_BLUE, width=2)))
        fig.add_trace(go.Scatter(x=df["ts"], y=df["freq"], name="Ist-Frequenz", mode="lines+markers",
                                 line=dict(color=FL_ORANGE, width=2, dash="dot"), marker=dict(size=5)))
        _fl_layout(fig, 260, "", "Hz")
        charts.show(fig)
        st.caption(f"Grenze und tatsächliche Verdichterfrequenz ({label}). Liegt die Ist-Frequenz dauerhaft "
                   "über einer niedrigen Grenze, kann die Wärmepumpe dort nicht tiefer – daraus lernt FloorTwin die "
                   "kleinste Frequenz je °C. Direkt nach dem Abtauen läuft sie ~15 min frei hoch.")
        fig = go.Figure()
        fig.add_trace(go.Scatter(x=df["ts"], y=df["wanted"], name="gewünscht (brutto)", line=dict(shape="hv", color=FL_GREY, width=1.5)))
        fig.add_trace(go.Scatter(x=df["ts"], y=df["predicted"], name="laut Profil (mit Vereisung)",
                                 line=dict(shape="hv", color=FL_BLUE, width=2)))
        fig.add_trace(go.Scatter(x=df["ts"], y=df["delivered"], name="gemessen", mode="lines+markers",
                                 line=dict(color=FL_ORANGE, width=2, dash="dot"), marker=dict(size=5)))
        _fl_layout(fig, 260, "", "Wärmeleistung kW")
        charts.show(fig)
        st.caption("Gewünschte, vorhergesagte und gemessene Wärmeleistung. Mit wachsendem Eis fällt die gemessene "
                   "Leistung bis zur nächsten Abtauung – die Grenze steigt dann mit (höchstens 2 Hz je Zyklus).")
    if len(df) and "trim" in df and df["trim"].fillna(0).abs().max() >= 0.05:
        fig = go.Figure(go.Bar(x=df["ts"], y=df["trim"], name="Leistungsabgleich", marker_color=FL_BLUE,
                               hovertemplate="%{x|%H:%M}: %{y:+.2f} kW<extra></extra>"))
        _fl_layout(fig, 200, "", "kW")
        charts.show(fig)
        st.caption("Leistungsabgleich des Minutenreglers: positiv = die gemessene Wärme lag unter der gewünschten, "
                   "die Grenze wurde angehoben (höchstens 4 Hz je 4 min); nach jeder Abtauung beginnt er bei 0.")
    if len(df) and df["gap"].notna().any():
        fig = go.Figure()
        fig.add_trace(go.Scatter(x=df["ts"], y=df["gap"], name="außen − Verdampfer", mode="lines+markers",
                                 line=dict(color=FL_RED, width=2), marker=dict(size=5)))
        fig.add_trace(go.Scatter(x=df["ts"], y=df["gap_ref"], name="Mittel (wie im Profil)",
                                 line=dict(color=FL_GREY, width=1.5, dash="dash")))
        _fl_layout(fig, 240, "", "K")
        charts.show(fig)
        st.caption("Vereisung: Je mehr Eis am Verdampfer, desto kälter wird er gegenüber außen. Über dem Mittel "
                   "liefert jede Frequenz weniger Wärme, darunter (frisch abgetaut) mehr.")
    samples = ice.get("samples") or []
    if len(samples) >= 5:
        sx = [s[1] for s in samples]
        sy = [s[2] * 100.0 for s in samples]
        fig = go.Figure(go.Scatter(x=sx, y=sy, mode="markers", name="eingeschwungene Zyklen",
                                   marker=dict(size=8, color=FL_BLUE, opacity=0.6, line=dict(width=1, color="white")),
                                   hovertemplate="%{x:.1f} K über dem Mittel: %{y:+.0f} %<extra></extra>"))
        a = freqlimit.ice_slope(fst)
        lo, hi = min(sx), max(sx)
        fig.add_trace(go.Scatter(x=[lo, hi], y=[-a * lo * 100.0, -a * hi * 100.0], mode="lines",
                                 name=f"gelernt: −{rep._f(a * 100.0, 1)} % je K", line=dict(color=FL_RED, width=2)))
        _fl_layout(fig, 280, "Vereisung: Abstand über dem Mittel K", "Wärme gegenüber Profil %")
        charts.show(fig)
        st.caption("Zusammenhang Vereisung → Leistung: jeder Punkt 5 eingeschwungene Minuten (ohne Start, "
                   "Abtauung und das freie Hochlaufen danach). Die Steigung nutzt die Grenze, um bei Eis nachzuregeln.")
    lo_t = t0.timestamp() if t0 else None
    heat = [e for e in heat if e.get("at") is None or timerange.in_range(float(e["at"]), lo_t, t1.timestamp())]
    if heat:
        mx = [e.get("predicted_kw") for e in heat]
        my = [e.get("measured_kw") for e in heat]
        top = max([v for v in mx + my if v is not None] + [1.0]) * 1.05
        fig = go.Figure()
        fig.add_trace(go.Scatter(x=[0, top], y=[0, top], mode="lines", name="gleich", line=dict(color=FL_GREY, width=1, dash="dash")))
        for changed, name, color in ((False, "im Totband (±0,15 kW)", FL_BLUE), (True, "übernommen", FL_RED)):
            pts = [e for e in heat if bool(e.get("changed")) == changed]
            if pts:
                fig.add_trace(go.Scatter(x=[e.get("predicted_kw") for e in pts], y=[e.get("measured_kw") for e in pts],
                                         mode="markers", name=name, marker=dict(size=9, color=color, line=dict(width=1, color="white")),
                                         customdata=[[e.get("freq_hz"), e.get("temp_c")] for e in pts],
                                         hovertemplate="%{customdata[0]:.0f} Hz bei %{customdata[1]:.1f} °C: Profil %{x:.2f} kW, "
                                                       "gemessen %{y:.2f} kW<extra></extra>"))
        _fl_layout(fig, 300, "laut Profil (mit Vereisung) kW", "gemessen kW")
        charts.show(fig)
        st.caption(f"Jeder Punkt ein Abgleich aus 5 eingeschwungenen Minuten ({label}). Punkte auf der Linie: das Profil stimmt; größere Abweichungen "
                   "verschieben die Korrektur des Temperaturbereichs um ein Fünftel.")
    offs = fst.get("offset") or {}
    if offs:
        keys = sorted(offs, key=float)
        fig = go.Figure(go.Bar(x=[f"{rep._f(float(k), 0)} bis {rep._f(float(k) + freqlimit.TEMP_BIN_K, 0)} °C" for k in keys],
                               y=[offs[k] for k in keys], marker_color=FL_BLUE, name="Korrektur",
                               hovertemplate="%{x}: %{y:+.2f} kW<extra></extra>"))
        _fl_layout(fig, 220, "Außentemperatur", "Korrektur kW")
        charts.show(fig)
        st.caption("Gelernte Korrektur der Profilleistung je 2-K-Bereich (negativ: die Wärmepumpe liefert weniger als das Profil).")
    if floors:
        keys = sorted(floors, key=int)
        fig = go.Figure()
        fig.add_trace(go.Scatter(x=[int(k) for k in keys], y=[floors[k] for k in keys], mode="lines+markers",
                                 name="kleinste Frequenz (gelernt)", line=dict(color=FL_BLUE, width=2), marker=dict(size=9),
                                 hovertemplate="%{x} °C: %{y:.1f} Hz<extra></extra>"))
        fig.add_hline(y=freqlimit.min_hz(), line=dict(color=FL_GREY, dash="dash", width=1),
                      annotation_text=f"kleinste Grenze {freqlimit.min_hz()} Hz", annotation_position="bottom right")
        if freqlimit.min_hz() > freqlimit.low_min_hz():
            thr = float(config.HP_FREQ_LIMIT_LOW_ZONE_ABOVE_C)
            fig.add_vline(x=thr, line=dict(color=FL_ORANGE, dash="dot", width=1),
                          annotation_text=f"ab {rep._f(thr, 1)} °C: 20–25 Hz regelt die WP", annotation_position="top left")
        _fl_layout(fig, 240, "Außentemperatur °C", "Hz")
        charts.show(fig)
        st.caption("Unter dieser Frequenz kann die Wärmepumpe bei der jeweiligen Temperatur nicht laufen – der Plan "
                   "rechnet dort mit der Wärme bei dieser Frequenz als kleinster Dauerleistung. Rechts der orangen Linie "
                   f"darf sie bis {freqlimit.low_min_hz()} Hz hinab; zwischen {freqlimit.low_min_hz()} und "
                   f"{freqlimit.min_hz()} Hz regelt sie die Frequenz selbst (FloorTwin führt nur die Gradminuten).")
    if not (heat or floors or samples or len(df)):
        st.caption("Noch nichts gelernt – die Diagramme erscheinen nach den ersten eingeschwungenen Zyklen.")


HUM_DE = {"dry": "trocken (< 85 %)", "humid": "feucht (85–93 %)", "wet": "nass (≥ 93 %)", "na": "unbekannt"}


def render_defrost_profile() -> None:
    """Defrost cycles: net heat and net COP per frequency, outdoor temperature and humidity (0.28.0)."""
    from floortwin import dfprofile, hpprofile
    if not config.HP_COMPRESSOR_FREQUENCY_ENTITY:
        return
    st.subheader("Abtauung: was netto ankommt")
    if config.HP_SOURCE_TEMPERATURE_ENTITY:
        st.caption("Erdwärmepumpe: keine Abtauung.")
        return
    if st.button("Abtau-Profil aus dem Verlauf lernen", key="dfp_learn"):
        from floortwin.ha import create_ha_client
        with st.spinner("Lese den Verlauf aus Home Assistant …"):
            info = dfprofile.update(create_ha_client())
        (st.success if info.get("status") == "ok" else st.warning)(
            f"{info.get('cycles_added', 0)} Abtauzyklen neu gelernt ({info.get('chunks', 0)} Tage abgefragt)."
            if info.get("status") != "skipped" else info.get("reason"))
    s = dfprofile.summary()
    th = s["thresholds"]
    last = _last_cycle() or {}
    live = last.get("defrost_live") or {}
    c1, c2, c3, c4 = st.columns(4)
    c1.metric("Abtauzyklen", _de(s["cycles"]))
    c2.metric("Abtauungen", th.get("defrosts") or 0)
    c3.metric("Dauer einer Abtauung", f"{_de(th['defrost_minutes'])} min" if th.get("defrost_minutes") else "–")
    if live.get("countdown_running"):
        c4.metric("Nächste Abtauung in", f"{_de(live['minutes_to_defrost'])} min")
    elif live:
        c4.metric("Abtau-Countdown", "läuft nicht")
    if th.get("countdown_below_c") is not None or th.get("early_defrosts"):
        parts = []
        if th.get("countdown_below_c") is not None:
            parts.append(f"Der Countdown startet, wenn der Verdampfer unter **{_de(th['countdown_below_c'])} °C** fällt "
                         f"({th['countdown_starts']} Starts); Startwert im Median {_de(th.get('countdown_start_min'))} min")
        if th.get("early_defrosts"):
            parts.append(f"**{th['early_defrosts']} vorzeitige Abtauungen** (Countdown noch nicht abgelaufen) bei "
                         f"Verdampfer {_de(th['early_evaporator_c'])} °C, Verdichter {_de(th['early_freq_hz'])} Hz")
        if th.get("timer_evaporator_c") is not None:
            parts.append(f"reguläre Abtauungen bei Verdampfer {_de(th['timer_evaporator_c'])} °C (Median)")
        st.markdown("; ".join(parts) + ".")
    if not s["rows"]:
        st.caption("Noch keine Abtauzyklen – das erste Lernen aus dem Verlauf läuft im Hintergrund oder per Knopf. "
                   "Ein Zyklus zählt von Abtauende zu Abtauende, wenn der Verdichter dazwischen durchläuft.")
        return
    df = pd.DataFrame(s["rows"])
    fig = go.Figure()
    for t, g in df.groupby("temp_c"):
        g = g.groupby("freq_hz", as_index=False).agg(net_factor=("net_factor", "mean"), cycles=("cycles", "sum"))
        fig.add_trace(go.Scatter(x=g["freq_hz"] + 5, y=g["net_factor"], mode="lines+markers",
                                 name=f"{_de(t)}…{_de(t + 2)} °C", marker=dict(size=[6 + min(14, c) for c in g["cycles"]])))
    fig.update_layout(height=280, margin=dict(l=10, r=10, t=10, b=10), xaxis_title="Verdichterfrequenz Hz",
                      yaxis_title="Netto / stationär", legend=dict(orientation="h"))
    charts.show(fig)
    st.caption("Anteil der stationären Verdichterwärme, der über ganze Abtauzyklen (Abtauende bis Abtauende, "
               "Abtauung und Erholung eingeschlossen) netto im Estrich ankommt. Punktgröße = Zyklen.")
    st.dataframe(pd.DataFrame([{"Frequenz Hz": f"{r['freq_hz']}–{r['freq_hz'] + 10}",
                                "Außentemperatur °C": f"{_de(r['temp_c'])}…{_de(r['temp_c'] + 2)}",
                                "Luftfeuchte": HUM_DE.get(r["humidity"], r["humidity"]), "Zyklen": r["cycles"],
                                "Laufzeit bis Abtauung min": r["run_min"], "Abtauung min": r["defrost_min"],
                                "netto kW": r["net_kw"], "stationär kW": r["steady_kw"],
                                "Faktor": r["net_factor"], "Netto-COP": r["net_cop"]} for r in s["rows"]]),
                 hide_index=True, width="stretch")
    if config.STORAGE_DEFROST_NET_HEAT:
        st.caption("Der Speicherplan rechnet je Stunde mit der Netto-Wärme bei vorhergesagter Außentemperatur und "
                   "Luftfeuchte (`storage_defrost_net_heat`); der Vorlauf wird für die dafür nötige Laufleistung gesetzt.")
    if hpprofile.load().get("freq_reset_at"):
        st.caption(f"Frequenzverteilung neu gelernt seit {str(hpprofile.load()['freq_reset_at'])[:16].replace('T', ' ')}.")
    with st.expander("Frequenzkurve der Wärmepumpe geändert?"):
        st.markdown("Nach einer geänderten Stufen- oder Frequenzkurve passen die gelernten Frequenzen je Temperatur "
                    "(Stufen, kleinste und größte Frequenz) nicht mehr. Der Knopf vergisst nur diese Verteilung und "
                    "lernt sie ab jetzt neu; die Leistungskurve (Wärme je Frequenz) bleibt. Bis genug neue Daten da "
                    "sind (je Temperaturklasse 60 min), gilt `hp_min_heat_kw`.")
        ok = st.checkbox("Ja, die Kurve wurde geändert", key="hpp_reset_ok")
        if st.button("Frequenzverteilung ab jetzt neu lernen", key="hpp_reset", disabled=not ok):
            hpprofile.reset_frequencies()
            st.success("Frequenzverteilung zurückgesetzt – sie wird ab jetzt neu gelernt.")


PAGES = ["Status", "Verlauf", "Speicher", "Heizkreise", "Wärmepumpe", "Nächtlicher Fit", "Log-Auswertung", "Datenimport", "Einrichtung"]
REFRESH_S = 60


def _page_changed() -> None:
    if st.session_state.get("page") is None:           # re-click on the active page: stays (see main)
        return
    if st.session_state.get("page") != "Speicher" and st.session_state.get("sim") is not None:
        _unfreeze()                                    # leaving the storage page ends the simulation


@st.fragment(run_every=REFRESH_S)
def _refresh_watch() -> None:
    """Rerun the app when the control loop wrote a new cycle – except on a frozen storage page."""
    try:
        mtime = os.path.getmtime(_log_path())
    except OSError:
        return
    seen = st.session_state.get("seen_log_mtime")
    st.session_state["seen_log_mtime"] = mtime
    if seen is None or mtime == seen:
        return
    if st.session_state.get("page") == "Speicher" and st.session_state.get("sim") is not None:
        return
    st.rerun(scope="app")


def main() -> None:
    config.load()
    st.set_page_config(page_title="FloorTwin", page_icon="🧱", layout="centered")
    st.title("🧱 FloorTwin")
    st.caption(f"Version {__version__} · Fußbodenheizung mit Zwei-Knoten-Modell und Regler C")
    st.session_state.setdefault("page", "Einrichtung" if first_start() else PAGES[0])
    if "_restore_page" in st.session_state:            # a click on the active page deselected it
        st.session_state["page"] = st.session_state.pop("_restore_page")
    page = st.segmented_control("Seite", PAGES, key="page", on_change=_page_changed,
                                label_visibility="collapsed")
    if page is None:
        st.session_state["_restore_page"] = st.session_state.get("_last_page", PAGES[0])
        st.rerun()
    st.session_state["_last_page"] = page
    if page != "Speicher" and st.session_state.get("sim") is not None:
        _unfreeze()                                    # left the storage page: end the simulation
    _refresh_watch()
    if page == "Status":
        if first_start():
            st.info("Noch keine gefitteten Parameter und die Modellwerte stehen auf Standard – die Seite "
                    "**Einrichtung** errechnet passende Startwerte aus deinen Hausdaten.")
        render_status()
        render_dhw()
        render_fire()
        render_valves()
        render_gain_profile()
        render_glossary()
        render_export()
    elif page == "Verlauf":
        render_trend()
    elif page == "Speicher":
        render_storage()
    elif page == "Heizkreise":
        sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
        import balance_page                                # noqa: E402  (dashboard/balance_page.py)
        balance_page.render()
    elif page == "Wärmepumpe":
        render_hp_profile()
        render_freqlimit_learning()
        render_defrost_profile()
    elif page == "Nächtlicher Fit":
        render_fit()
    elif page == "Datenimport":
        sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
        import import_page                                 # noqa: E402  (dashboard/import_page.py)
        import_page.render()
    elif page == "Einrichtung":
        render_setup()
    else:
        render_evaluation()
        render_export()


main()
