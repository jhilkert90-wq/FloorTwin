"""Dashboard page "Heizkreise": room-by-room hydraulic balancing (German UI).

Reads and writes ``balance.json`` through :mod:`floortwin.balance_job`; the
evaluation itself runs in the control loop (daily, or after "Jetzt auswerten").
"""

from __future__ import annotations

import io
import os
import sys
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

import pandas as pd
import plotly.graph_objects as go
import streamlit as st
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import charts  # noqa: E402  (dashboard/charts.py)

from floortwin import balance
from floortwin import balance_job as bj

ROLE_DE = {"regulate": "regeln", "low_priority": "niedrige Priorität", "ignore": "ignorieren", "passive": "passiv"}
ROLE_EN = {v: k for k, v in ROLE_DE.items()}
ROOM_COLS = ["Raum", "Fühler", "Rolle", "Fläche m²", "Ziel-Offset K", "Gewicht"]
CIRCUIT_COLS = ["Kreis", "Raum", "Verteiler", "Rücklauffühler", "Länge m", "Durchfluss l/min", "voll offen",
                "min l/min", "max l/min"]
DIST_COLS = ["Verteiler", "Vorlauffühler"]
# CSV import: accepted header names -> column
CSV_ALIASES = {"kreis": "Kreis", "heizkreis": "Kreis", "name": "Kreis", "circuit": "Kreis",
               "raum": "Raum", "room": "Raum", "verteiler": "Verteiler", "distributor": "Verteiler",
               "etage": "Verteiler", "rücklauffühler": "Rücklauffühler", "ruecklauffuehler": "Rücklauffühler",
               "return_entity": "Rücklauffühler", "länge": "Länge m", "länge m": "Länge m",
               "länge geschätzt [m]": "Länge m", "length_m": "Länge m", "durchfluss": "Durchfluss l/min",
               "durchfluss [l/min]": "Durchfluss l/min", "durchfluss l/min": "Durchfluss l/min",
               "flow_lpm": "Durchfluss l/min", "voll offen": "voll offen", "fully_open": "voll offen"}


def _f(v: Any, digits: int = 2) -> str:
    if v is None or (isinstance(v, float) and v != v):
        return "–"
    return f"{float(v):.{digits}f}".replace(".", ",")


# ---------------------------------------------------------------------------
# Setup <-> tables
# ---------------------------------------------------------------------------
def rooms_frame(setup: Optional[balance.Setup]) -> pd.DataFrame:
    rows = [[r.name, r.entity, ROLE_DE.get(r.role, r.role), r.area_m2, r.target_offset_k, r.weight]
            for r in (setup.rooms if setup else [])]
    return pd.DataFrame(rows, columns=ROOM_COLS)


def circuits_frame(setup: Optional[balance.Setup]) -> pd.DataFrame:
    rows = [[c.name, c.room, c.distributor, c.return_entity, c.length_m, c.flow_lpm, c.fully_open,
             c.min_flow_lpm, c.max_flow_lpm] for c in (setup.circuits if setup else [])]
    return pd.DataFrame(rows, columns=CIRCUIT_COLS)


def dists_frame(setup: Optional[balance.Setup]) -> pd.DataFrame:
    return pd.DataFrame([[d.name, d.supply_entity] for d in (setup.distributors if setup else [])],
                        columns=DIST_COLS)


def _num(v: Any, default: float = 0.0) -> float:
    try:
        f = float(str(v).replace(",", "."))
    except (TypeError, ValueError):
        return default
    return default if f != f else f


def setup_from_frames(rooms: pd.DataFrame, circuits: pd.DataFrame, dists: pd.DataFrame,
                      extra: Dict[str, Any]) -> balance.Setup:
    def text(v):
        return "" if v is None or (isinstance(v, float) and v != v) else str(v).strip()

    return balance.Setup(
        rooms=[balance.Room(text(r["Raum"]), text(r["Fühler"]), ROLE_EN.get(text(r["Rolle"]), "regulate"),
                            _num(r["Fläche m²"]), _num(r["Ziel-Offset K"]), _num(r["Gewicht"], 1.0))
               for _, r in rooms.iterrows() if text(r["Raum"])],
        circuits=[balance.Circuit(text(c["Kreis"]), text(c["Raum"]), text(c["Verteiler"]), text(c["Rücklauffühler"]),
                                  _num(c["Länge m"]), _num(c["Durchfluss l/min"]), bool(c["voll offen"] is True),
                                  _num(c["min l/min"], 0.3), _num(c["max l/min"], 3.0))
                  for _, c in circuits.iterrows() if text(c["Kreis"])],
        distributors=[balance.Distributor(text(d["Verteiler"]), text(d["Vorlauffühler"]))
                      for _, d in dists.iterrows() if text(d["Verteiler"])],
        **extra)


def import_circuits_csv(raw: bytes) -> pd.DataFrame:
    """Circuit list from a CSV (``;`` or ``,``, German decimal comma allowed)."""
    text = raw.decode("utf-8-sig", "ignore")
    sep = ";" if text.count(";") >= text.count(",") else ","
    df = pd.read_csv(io.StringIO(text), sep=sep, dtype=str)
    df = df.rename(columns={c: CSV_ALIASES.get(c.strip().lower(), c.strip()) for c in df.columns})
    out = pd.DataFrame(columns=CIRCUIT_COLS)
    for col in CIRCUIT_COLS:
        if col in df:
            out[col] = df[col]
    out["voll offen"] = out["voll offen"].map(lambda v: str(v).strip().lower() in ("1", "ja", "true", "x", "yes")) \
        if "voll offen" in df else False
    for col, default in (("Länge m", 0.0), ("Durchfluss l/min", 0.0), ("min l/min", 0.3), ("max l/min", 3.0)):
        out[col] = out[col].map(lambda v, d=default: _num(v, d))
    return out.fillna("")


# ---------------------------------------------------------------------------
# Views
# ---------------------------------------------------------------------------
def room_table(data: Dict[str, Any], setup: balance.Setup) -> pd.DataFrame:
    summ = data.get("summary") or {}
    rows = []
    for r in setup.rooms:
        info = (summ.get("rooms") or {}).get(r.name)
        heat = info.get("heat_w") if info else None
        cs = setup.circuits_of(r.name)
        floor_k = None
        if info and heat and cs:
            rl = [summ["circuits"][c.name]["return"] for c in cs if c.name in summ.get("circuits", {})]
            if rl and sum(rl) / len(rl) - info["temp"] > 0.2 and r.area_m2 > 0:
                floor_k = heat / (sum(rl) / len(rl) - info["temp"]) / r.area_m2
        rows.append({"Raum": r.name, "Rolle": ROLE_DE.get(r.role, r.role),
                     "Nacht °C": _f(info["temp"]) if info else "–",
                     "Abw. Ziel K": _f(info["bias"], 2) if info else "–",
                     "Abw. Mittel K": _f(info["bias_rel"], 2) if info else "–",
                     "Verlauf": info.get("trend", "–") if info else "–",
                     "Wärme W": _f(heat, 0) if heat else "–",
                     "W/m²": _f(heat / r.area_m2, 1) if heat and r.area_m2 else "–",
                     "Boden W/m²K": _f(floor_k, 1) if floor_k else "–"})
    return pd.DataFrame(rows)


def circuit_table(data: Dict[str, Any], setup: balance.Setup, dist: str) -> pd.DataFrame:
    summ = (data.get("summary") or {}).get("circuits") or {}
    rows = []
    for c in setup.circuits:
        if c.distributor != dist:
            continue
        info = summ.get(c.name)
        rows.append({"Kreis": c.name, "Raum": c.room, "l/min": _f(c.flow_lpm),
                     "voll offen": "✔" if c.fully_open else "",
                     "Rücklauf °C": _f(info["return"]) if info else "–",
                     "Wärme W": _f(info["heat_w"], 0) if info else "–",
                     "W/m Rohr": _f(info["heat_w"] / c.length_m, 2) if info and c.length_m else "–"})
    return pd.DataFrame(rows)


def nights_table(data: Dict[str, Any]) -> pd.DataFrame:
    rows = []
    for key, n in sorted(data["nights"].items(), reverse=True):
        rows.append({"Nacht": key, "Stand": n.get("revision"), "gültig": "✔" if n.get("valid") else "✘",
                     "Grund": n.get("reason") or "", "ruhig": _f((n.get("coverage") or 0) * 100, 0) + " %",
                     "Energiebilanz": _f((n.get("energy_ratio") or 0) * 100, 0) + " %"
                     if n.get("energy_ratio") else "–",
                     "außen °C": _f(n.get("outdoor"), 1)})
    return pd.DataFrame(rows)


def trend_figure(data: Dict[str, Any], setup: balance.Setup) -> Optional[go.Figure]:
    nights = [n for _, n in sorted(data["nights"].items()) if n.get("valid")]
    reg = [r.name for r in setup.rooms if r.role == "regulate"]
    if len(nights) < 2 or not reg:
        return None
    fig = go.Figure()
    x = [n["date"] for n in nights]
    for name in reg:
        ys = []
        for n in nights:
            rr = n["rooms"]
            vals = [rr[r]["temp"] - n["target"] for r in reg if r in rr]
            ys.append(rr[name]["temp"] - n["target"] - sum(vals) / len(vals) if name in rr and vals else None)
        fig.add_trace(go.Scatter(x=x, y=ys, name=name, mode="lines+markers"))
    for rev in data["revisions"][1:]:
        fig.add_vline(x=rev["since"][:10], line_dash="dot", line_color="gray")
    fig.add_hline(y=0, line_color="gray")
    fig.update_layout(height=340, margin=dict(l=10, r=10, t=30, b=10), title="Abweichung vom Mittel der Räume (K)",
                      yaxis=dict(tickformat=".2f"), legend=dict(orientation="h", y=-0.25))
    return fig


# ---------------------------------------------------------------------------
@st.cache_data(ttl=300, show_spinner=False)
def _ha_entities() -> List[str]:
    """Sensor ids from Home Assistant for the suggestions (empty when unreachable)."""
    try:
        from floortwin.ha import create_ha_client
        import os
        if not os.environ.get("SUPERVISOR_TOKEN") and not os.environ.get("HASS_TOKEN"):
            return []
        states = create_ha_client().get_all_states()
        return sorted(e for e in states if e.startswith(("sensor.", "input_number.")))
    except Exception:
        return []


def render_setup_editor(data: Dict[str, Any]) -> None:
    setup = bj.setup_of(data)
    first = not data.get("revisions")
    with st.expander("Einrichtung: Räume, Heizkreise, Verteiler, Pumpe", expanded=setup is None):
        st.markdown("Rollen: **regeln** = auf Ziel abgleichen · **niedrige Priorität** = nur etwas wärmer, wenn "
                    "Durchfluss übrig ist · **ignorieren** = Durchfluss bleibt · **passiv** = kein eigener Kreis, "
                    "nur beobachten. **voll offen** hakst du selbst an – diese Kreise werden nie erhöht.")
        entities = _ha_entities()
        if entities:
            st.caption("Vorschläge aus Home Assistant: " + ", ".join(
                e for e in entities if e.startswith(("sensor.hv_", "sensor.rt_")))[:600])
        if "bal_circuits_import" in st.session_state:
            circ_df = st.session_state.pop("bal_circuits_import")
        else:
            circ_df = circuits_frame(setup)
        rooms = st.data_editor(rooms_frame(setup), num_rows="dynamic", key="bal_rooms", width="stretch",
                               column_config={"Rolle": st.column_config.SelectboxColumn(options=list(ROLE_DE.values()),
                                                                                         default="regeln")})
        room_names = [str(x) for x in rooms["Raum"].dropna() if str(x).strip()]
        dists = st.data_editor(dists_frame(setup), num_rows="dynamic", key="bal_dists", width="stretch")
        dist_names = [str(x) for x in dists["Verteiler"].dropna() if str(x).strip()]
        circuits = st.data_editor(
            circ_df, num_rows="dynamic", key="bal_circuits", width="stretch",
            column_config={"Raum": st.column_config.SelectboxColumn(options=room_names),
                           "Verteiler": st.column_config.SelectboxColumn(options=dist_names),
                           "voll offen": st.column_config.CheckboxColumn(default=False)})
        up = st.file_uploader("Heizkreise aus CSV übernehmen (Kreis; Raum; Verteiler; Rücklauffühler; Länge; "
                              "Durchfluss; voll offen)", type=["csv"], key="bal_csv")
        if up is not None and st.button("CSV in die Tabelle laden", key="bal_csv_load"):
            st.session_state["bal_circuits_import"] = import_circuits_csv(up.getvalue())
            st.rerun()
        c1, c2, c3 = st.columns(3)
        speed = c1.number_input("Pumpe jetzt %", 0.0, 100.0, float(setup.pump_speed_pct or 0) if setup else 0.0,
                                step=5.0, key="bal_speed")
        speed_max = c2.number_input("Pumpe max. %", 0.0, 100.0, float(setup.pump_speed_max_pct or 0) if setup else 0.0,
                                    step=5.0, key="bal_speed_max")
        gain = c3.number_input("gemessener Zuwachs bei max. (z. B. 1,10)", 0.0, 2.0,
                               float(setup.pump_flow_gain or 0) if setup else 0.0, step=0.01, key="bal_gain",
                               help="Test: Pumpe kurz auf max., die voll offenen Kreise ablesen; neu ÷ alt. "
                                    "0 = schätzen (max ÷ jetzt).")
        c4, c5 = st.columns(2)
        n_start = c4.text_input("Nacht von", setup.night_start if setup else "00:00", key="bal_n0")
        n_end = c5.text_input("Nacht bis", setup.night_end if setup else "06:00", key="bal_n1")
        since = None
        if first:
            d = st.date_input("Diese Durchflüsse gelten seit", key="bal_since_d")
            since = datetime.combine(d, datetime.min.time()).astimezone(timezone.utc)
        extra = {"pump_speed_pct": speed or None, "pump_speed_max_pct": speed_max or None,
                 "pump_flow_gain": gain or None, "night_start": n_start, "night_end": n_end}
        new = setup_from_frames(rooms, circuits, dists, extra)
        problems = new.validate()
        for msg in problems:
            st.warning(msg)
        if st.button("Einrichtung speichern", type="primary", key="bal_save", disabled=bool(problems)):
            bj.save_setup(data, new, since)
            bj.save(data)
            bj.request_run()
            st.success("Gespeichert. Die Nächte werden im nächsten Regelzyklus ausgewertet (≤ 10 min).")


def render_recommendation(data: Dict[str, Any], setup: balance.Setup) -> None:
    rec = data.get("recommendation")
    rev = bj.current_revision(data)
    if rec and rec.get("revision") == rev["id"] and not rec.get("balanced"):
        st.subheader("Empfehlung")
        c1, c2, c3 = st.columns(3)
        c1.metric("Spreizung jetzt → danach", f"{_f(rec['spread_now'])} → {_f(rec['spread_after'])} K",
                  help="Größte minus kleinste Abweichung der geregelten Räume vom Mittel, nachts; „danach“ = "
                       "Vorhersage nach diesem (halben) Schritt.")
        c2.metric("Vorlauf", ("+" if rec["supply_change"] >= 0 else "") + f"{_f(rec['supply_change'], 2)} K",
                  help="Erwartete Änderung des Vorlaufs; der Regler hält den Mittelwert der Räume.")
        c3.metric("Summe jetzt → danach", f"{_f(rec['total_now'])} → {_f(rec['total_after'])} l/min",
                  help="Die Pumpe läuft im flachen Teil ihrer Kennlinie: drosseln senkt die Summe, die voll "
                       "offenen Kreise bekommen dadurch kaum mehr.")
        df = pd.DataFrame([{"Kreis": c["circuit"], "Raum": c["room"], "jetzt": _f(c["now"]), "neu": _f(c["new"]),
                            "Δ": ("+" if c["delta"] > 0 else "") + _f(c["delta"]), "Hinweis": c["note"]}
                           for c in rec["circuits"] if c["delta"] or c["note"]])
        st.dataframe(df, hide_index=True, width="stretch")
        if rec["order"]:
            st.caption("Reihenfolge: erst drosseln, dann öffnen, zum Schluss alle Durchflüsse ablesen – "
                       + " → ".join(rec["order"]))
        rooms = pd.DataFrame([{"Raum": r, "jetzt °C": _f(v["now"]), "erwartet °C": _f(v["predicted"])}
                              for r, v in rec["rooms"].items()])
        with st.expander("Erwartete Raumtemperaturen (nachts, Mittelwert gehalten)"):
            st.dataframe(rooms, hide_index=True, width="stretch")
        pump = rec.get("pump") or {}
        if pump.get("advise"):
            st.warning(f"**Pumpendrehzahl erhöhen** (letzte Möglichkeit): {pump['reason']}.")
        elif pump.get("binding"):
            st.caption(f"Pumpe: {pump.get('reason', '')}"
                       + ("" if pump.get("gain_measured") else " (Zuwachs geschätzt)") + ".")
    elif rec and rec.get("balanced"):
        st.success(f"Abgeglichen: Spreizung {_f(rec['spread_now'])} K – keine Änderung nötig.")

    with st.expander("Ventile eingestellt? Neue Ablesung übernehmen", expanded=bool(rec and not rec.get("balanced"))):
        suggested = {c["circuit"]: c["new"] for c in (rec or {}).get("circuits", [])} \
            if rec and rec.get("revision") == rev["id"] else {}
        form = pd.DataFrame([{"Kreis": c.name, "Raum": c.room, "bisher": c.flow_lpm,
                              "abgelesen": suggested.get(c.name, c.flow_lpm), "voll offen": c.fully_open}
                             for c in setup.circuits])
        edited = st.data_editor(form, key="bal_reading", hide_index=True, width="stretch",
                                disabled=["Kreis", "Raum", "bisher"],
                                column_config={"abgelesen": st.column_config.NumberColumn(min_value=0.0, step=0.05,
                                                                                          format="%.2f")})
        note = st.text_input("Notiz (optional)", key="bal_note")
        if st.button("Übernommen – neuer Stand", type="primary", key="bal_adopt"):
            flows = {r["Kreis"]: float(r["abgelesen"]) for _, r in edited.iterrows()}
            fully = [r["Kreis"] for _, r in edited.iterrows() if bool(r["voll offen"])]
            new = bj.new_revision(data, flows, fully, note=note)
            bj.save(data)
            st.success(f"Stand {new['id']} gespeichert. Einschwingen {bj.SETTLE_HOURS} h, danach wird wieder "
                       "beobachtet.")


def render() -> None:
    st.subheader("Heizkreise – Abgleich Raum für Raum")
    data = bj.load()
    setup = bj.setup_with_revision(data)
    ph = bj.phase(data)
    if setup is None:
        st.info("Trage Räume, Heizkreise und Verteiler ein. FloorTwin wertet dann jede Nacht "
                "(Standard 0–6 Uhr) Rücklauf, Vorlauf und Raumtemperaturen aus und empfiehlt Durchflüsse. "
                "Es wird nichts angesteuert – die Ventile stellst du selbst.")
        render_setup_editor(data)
        return
    rev = bj.current_revision(data)
    summ = data.get("summary") or {}
    last = data.get("last_run")
    st.info(f"**{ph['text']}** · Stand {rev['id']} seit {rev['since'][:10]}"
            + (f" · letzte Auswertung {datetime.fromisoformat(last).astimezone():%d.%m. %H:%M}" if last else ""))
    c1, c2, c3 = st.columns(3)
    c1.metric("Spreizung nachts", f"{_f(summ.get('spread'))} K" if summ.get("nights") else "–")
    c2.metric("Mittel zum Ziel", f"{_f(summ.get('mean_bias'))} K" if summ.get("nights") else "–",
              help="Liegen alle Räume zu hoch oder zu tief, ist das Sache des Reglers, nicht der Ventile.")
    c3.metric("Energiebilanz", f"{_f((summ.get('energy_ratio') or 0) * 100, 0)} %" if summ.get("energy_ratio") else "–",
              help="Summe der Kreise (Durchfluss × Spreizung) ÷ Wärmeleistung der Wärmepumpe; ~100 % = Durchflüsse "
                   "und Fühler passen.")
    if st.button("Jetzt auswerten", key="bal_run"):
        bj.request_run()
        st.success("Angestoßen – das Ergebnis kommt mit dem nächsten Regelzyklus (≤ 10 min).")
    if ph["phase"] in ("recommendation", "balanced", "observing", "settling"):
        render_recommendation(data, setup)
    st.subheader("Räume")
    st.dataframe(room_table(data, setup), hide_index=True, width="stretch")
    st.caption("Nachtwert = Mittel der letzten Stunde des Nachtfensters. Verlauf = Tendenz der letzten zwei Stunden "
               "relativ zu den anderen Räumen; driftende Nächte zählen weniger. Abgeglichen wird die Abweichung "
               "vom Mittel.")
    fig = trend_figure(data, setup)
    if fig is not None:
        charts.show(fig)
    for d in setup.distributors:
        st.subheader(f"Verteiler {d.name}")
        st.dataframe(circuit_table(data, setup, d.name), hide_index=True, width="stretch")
    with st.expander("Nächte"):
        st.dataframe(nights_table(data), hide_index=True, width="stretch")
    with st.expander("Stände (Ventileinstellungen)"):
        st.dataframe(pd.DataFrame([{"Stand": r["id"], "seit": r["since"][:16].replace("T", " "),
                                    "Notiz": r.get("note", ""), "Summe l/min": _f(sum(r["flows"].values()))}
                                   for r in reversed(data["revisions"])]), hide_index=True, width="stretch")
    render_setup_editor(data)
