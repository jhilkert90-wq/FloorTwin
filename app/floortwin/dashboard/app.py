"""FloorTwin dashboard (Home Assistant ingress).

Reads the files written by the control loop (state, log, nightly fit) and
writes only two kinds of files: the flag that starts a fit now and uploaded
seed grids.  Run: ``streamlit run floortwin/dashboard/app.py``.
"""

from __future__ import annotations

import os
import sys
from datetime import datetime, timedelta, timezone

import pandas as pd
import plotly.graph_objects as go
import streamlit as st

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))

from floortwin import __version__, config  # noqa: E402
from floortwin import cycle as ft_cycle  # noqa: E402
from floortwin import fit as tf  # noqa: E402
from floortwin import outputs  # noqa: E402
from floortwin import report as rep  # noqa: E402

PERIODS = {"letzte 24 Stunden": timedelta(hours=24), "letzte 3 Tage": timedelta(days=3),
           "letzte 7 Tage": timedelta(days=7), "letzte 14 Tage": timedelta(days=14), "alles": None}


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
    mode_txt = "aktiv – FloorTwin regelt" if config.MODE == "active" else "Shadow – nur Beobachtung, Legacy regelt"
    if config.MODE == "active" and config.ACTIVE_HOURS:
        mode_txt += f" (nur {config.ACTIVE_HOURS})"
    if not row:
        st.info(f"Betriebsart: {mode_txt}. Noch kein Regelzyklus gelaufen.")
        return
    code = row.get("status")
    text = outputs.STATE_TEXT.get(code, str(code))
    if code == 0 and config.MODE != "active":
        text = "Shadow – Regler C rechnet mit (nichts gesendet)"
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
    c1.metric("Raum", f"{rep._f(meas.get('room'), 2)} °C",
              delta=None if row.get("target_eff") is None or meas.get("room") is None
              else f"{rep._f(meas['room'] - row['target_eff'], 2)} K zum Ziel", delta_color="off")
    c2.metric("Ziel", f"{rep._f(row.get('target_eff'), 2)} °C",
              help="Raum-Sollwert aus Home Assistant. Preis-/PV-Offsets verschieben ihn nicht; sie sind nur das "
                   "Komfortband des Speicherplans.")
    soll = None if c.get("slab_target") is None else f"Soll {rep._f(c['slab_target'], 1)} °C"
    ret = None if meas.get("inlet") is None else f"Rücklauf {rep._f(meas['inlet'], 1)} °C"
    c3.metric("Estrich (Modell)", f"{rep._f(stt.get('screed'), 1)} °C",
              delta=" · ".join(v for v in (soll, ret) if v) or None, delta_color="off",
              help="Modellwert: mittlere Temperatur der ganzen Speichermasse (Estrich), vom Beobachter geschätzt – "
                   "kein Fühler. Beim Heizen liegt er etwa bei Rücklauf + s0 "
                   f"(s0 = {rep._f(float(((_auto_params() or {}).get('s0', config.TWO_NODE_S0))), 2)} K); ohne Heizen rechnet das Modell weiter, "
                   "während der Rücklauf nur das stehende Wasser im Rohr misst.")
    c4.metric("Vorlauf", f"{rep._f(c.get('outlet'), 1)} °C",
              help="gesendet" if config.MODE == "active" else "berechnet, nicht gesendet")
    with st.expander("Was der Regler gerade rechnet"):
        lines = []
        if c.get("source") == "fallback":
            lines.append("Der Beobachter ist noch nicht bereit – es läuft die **Notfall-Heizkurve** des Modells.")
        elif c.get("source") == "storage":
            lines.append(f"**Speicherplan aktiv:** für diese Stunde sind {rep._f(c.get('power_kw'), 2)} kW Wärme geplant "
                         f"→ Vorlauf {rep._f(c.get('outlet_raw'), 1)} °C" + (" (keine Wärme: Vorlauf unter dem Estrich)"
                                                                            if c.get("off") else "") + ".")
            lines.append(f"Geplanter Raum am Ende der Stunde {rep._f(c.get('plan_room_end_of_hour'), 2)} °C. Der Plan "
                         "wird alle 10 Minuten mit dem aktuellen Zustand neu gerechnet; die Preis-/PV-Offsets sind nur "
                         "noch das Komfortband.")
            lines.append(f"Regler C allein würde {rep._f(c.get('power_c_kw'), 2)} kW bzw. Vorlauf "
                         f"{rep._f(c.get('outlet_c'), 1)} °C wählen.")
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


def render_trend() -> None:
    st.subheader("Verlauf")
    hours = st.select_slider("Zeitraum", options=[12, 24, 48, 96, 168], value=48, format_func=lambda h: f"{h} h")
    res, cyc = rep.load_log(_log_path(), pd.Timestamp(datetime.now(timezone.utc) - timedelta(hours=hours)))
    if not len(cyc):
        st.info("Noch keine Daten.")
        return
    t = cyc.ts.dt.tz_convert("Europe/Berlin")
    fig = go.Figure()
    fig.add_trace(go.Scatter(x=t, y=cyc.room, name="Raum", line=dict(width=2)))
    fig.add_trace(go.Scatter(x=t, y=cyc.target, name="Ziel", line=dict(dash="dot")))
    fig.update_layout(height=260, yaxis_title="°C", margin=dict(l=10, r=10, t=10, b=10), legend=dict(orientation="h"))
    st.plotly_chart(fig, width="stretch")
    fig2 = go.Figure()
    fig2.add_trace(go.Scatter(x=t, y=cyc.C, name="Vorlauf FloorTwin"))
    if config.MODE != "active":
        fig2.add_trace(go.Scatter(x=t, y=cyc.published, name="Vorlauf Legacy (gesendet)", line=dict(dash="dot")))
    fig2.add_trace(go.Scatter(x=t, y=cyc.screed, name="Estrich"))
    fig2.add_trace(go.Scatter(x=t, y=cyc.slab_target, name="Estrich-Soll", line=dict(dash="dash")))
    fig2.update_layout(height=280, yaxis_title="°C", margin=dict(l=10, r=10, t=10, b=10), legend=dict(orientation="h"))
    st.plotly_chart(fig2, width="stretch")


def render_storage() -> None:
    st.subheader("Estrich als Speicher")
    if str(config.STORAGE_MODE) == "off":
        st.info("Ausgeschaltet – die Preis-/PV-Offsets und Strompreise wirken dann nicht. Mit `storage_mode: shadow` "
                "plant FloorTwin, wann geheizt werden sollte, und zeigt die erwartete Ersparnis – ohne die Regelung "
                "zu ändern; mit `active` regelt der Plan.")
        return
    res, cyc = rep.load_log(_log_path(), pd.Timestamp(datetime.now(timezone.utc) - timedelta(days=3)))
    row = _last_cycle("storage")
    plan = (row or {}).get("storage") or {}
    if not plan.get("heat_kw"):
        last = _last_cycle() or {}
        why = {6: "die Heizung ist aus", 9: "Kühlbetrieb", 4: "Fühler fehlen", 3: "Home Assistant nicht erreichbar"}
        reason = why.get(last.get("status"), "der Beobachter ist noch nicht bereit oder es läuft noch eine ältere Version")
        st.info(f"Noch kein Plan – {reason}. Der Planer rechnet in jedem Zyklus der Heizperiode "
                "(auch während Warmwasser/Abtauen), sobald der Beobachter bereit ist.")
        return
    st.caption(f"Plan von {rep._local(row.get('ts'))}")
    c1, c2, c3 = st.columns(3)
    c1.metric("Ersparnis (Plan)", f"{rep._f(plan.get('savings_eur_per_day'))} €/Tag",
              help="Gegenüber Heizen ohne Speicher (Regler C hält das Ziel), gleiche Preise und PV.")
    c2.metric("Kosten Plan", f"{rep._f(plan.get('plan_cost_eur'))} €")
    c3.metric("Kosten ohne Speicher", f"{rep._f(plan.get('baseline_cost_eur'))} €")
    hours = list(range(len(plan["heat_kw"])))
    start = pd.Timestamp(row["ts"]).tz_convert("Europe/Berlin")
    x = [start + pd.Timedelta(hours=h) for h in hours]
    fig = go.Figure()
    fig.add_trace(go.Bar(x=x, y=plan["heat_kw"], name="Wärme Plan (kW)"))
    fig.add_trace(go.Scatter(x=x, y=plan["baseline_heat_kw"], name="ohne Speicher (kW)", line=dict(dash="dot")))
    fig.add_trace(go.Bar(x=x, y=plan.get("pv_surplus_kw"), name="PV-Überschuss (kW el)", opacity=0.4))
    fig.add_trace(go.Scatter(x=x, y=[v * 10 for v in plan.get("price", [])], name="Preis (×10 €/kWh)", yaxis="y"))
    fig.update_layout(barmode="overlay", height=300, margin=dict(l=10, r=10, t=10, b=10),
                      legend=dict(orientation="h"), yaxis_title="kW")
    st.plotly_chart(fig, width="stretch")
    fig2 = go.Figure()
    fig2.add_trace(go.Scatter(x=x, y=plan.get("room_end_of_hour"), name="Raum (Plan)"))
    if plan.get("baseline_room_end_of_hour"):
        fig2.add_trace(go.Scatter(x=x, y=plan["baseline_room_end_of_hour"], name="Raum ohne Speicher",
                                  line=dict(dash="dot")))
    target = row.get("target")
    if target is not None:
        for off, name in ((-float(config.PRICE_EXPENSIVE_OFFSET_K), "Untergrenze"),
                          (float(config.PRICE_CHEAP_OFFSET_K), "Netz-Laden bis"), (float(config.PV_OFFSET_K), "PV-Laden bis")):
            fig2.add_hline(y=target + off, line_dash="dot", annotation_text=name)
    fig2.update_layout(height=260, margin=dict(l=10, r=10, t=10, b=10), yaxis_title="°C",
                       legend=dict(orientation="h"))
    st.plotly_chart(fig2, width="stretch")
    if len(cyc) and "storage_savings_day" in cyc and cyc.storage_savings_day.notna().any():
        t = cyc.ts.dt.tz_convert("Europe/Berlin")
        fig3 = go.Figure(go.Scatter(x=t, y=cyc.storage_savings_day, name="erwartete Ersparnis"))
        fig3.update_layout(height=220, margin=dict(l=10, r=10, t=10, b=10), yaxis_title="€/Tag")
        st.caption("Erwartete Ersparnis je Plan über die letzten 3 Tage")
        st.plotly_chart(fig3, width="stretch")
    if str(config.STORAGE_MODE) == "active":
        st.caption("Aktiv: der Vorlauf folgt dem Plan" + ("" if config.MODE == "active" else
                   " (FloorTwin selbst ist im Shadow-Modus – nichts wird gesendet)") + ". Die Preis-/PV-Offsets "
                   "verschieben das Ziel nicht mehr, sie sind das Band: Ziel − teuer-Offset … Ziel + günstig-Offset "
                   "(Netz) bzw. + PV-Offset (PV). Ohne gültigen Plan hält Regler C das Ziel ohne Offsets.")
    else:
        st.caption("Shadow: der Plan wird nur berechnet und angezeigt. Regler C hält das Ziel ohne Preis-/PV-Offsets; "
                   "die Offsets sind nur das Band des Plans: Ziel − teuer-Offset … Ziel + günstig-Offset (Netz) "
                   "bzw. + PV-Offset (PV).")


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


def render_evaluation() -> None:
    st.subheader("Log-Auswertung")
    st.caption("Fasst das FloorTwin-Log in Worten zusammen: Genauigkeit, Komfort, Vergleich mit Legacy (im Shadow) "
               "und ob die Kriterien für den nächsten Schritt erfüllt sind.")
    period = st.selectbox("Zeitraum", list(PERIODS), index=2, key="ft_period")
    exists = os.path.exists(_log_path()) or os.path.exists(_log_path() + ".1")
    if st.button("📊 Log auswerten", key="ft_eval", disabled=not exists):
        delta = PERIODS[period]
        since = pd.Timestamp(datetime.now(timezone.utc) - delta) if delta else None
        res, cyc = rep.load_log(_log_path(), since)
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


def main() -> None:
    config.load()
    st.set_page_config(page_title="FloorTwin", page_icon="🧱", layout="centered")
    st.title("🧱 FloorTwin")
    st.caption(f"Version {__version__} · Fußbodenheizung mit Zwei-Knoten-Modell und Regler C")
    tabs = st.tabs(["Status", "Verlauf", "Speicher", "Nächtlicher Fit", "Log-Auswertung"])
    with tabs[0]:
        render_status()
        render_glossary()
    with tabs[1]:
        render_trend()
    with tabs[2]:
        render_storage()
    with tabs[3]:
        render_fit()
    with tabs[4]:
        render_evaluation()


main()
