"""Dashboard page "Heizkreise": room-by-room hydraulic balancing (German UI).

Reads and writes ``balance.json`` through :mod:`floortwin.balance_job`; the
evaluation itself runs in the control loop (daily, or after "Jetzt auswerten").
"""

from __future__ import annotations

import csv
import io
import json
import os
import sys
from datetime import date, datetime, timedelta, timezone
from typing import Any, Dict, List, Optional
from zoneinfo import ZoneInfo

import pandas as pd
import plotly.graph_objects as go
import streamlit as st
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import charts  # noqa: E402  (dashboard/charts.py)

from floortwin import balance
from floortwin import balance_import as bi
from floortwin import balance_job as bj

GOAL_DE = {"open": "möglichst offen", "balanced": "ausgewogen", "equal": "genau angleichen"}
GOAL_HELP = {"open": "Nur deutlich zu warme Räume werden gedrosselt, kalte Kreise geöffnet, soweit sie nicht schon "
                     "voll offen sind. Eine Restspreizung bleibt, wenn die kältesten Räume schon voll offen sind.",
             "balanced": "Drosseln kostet etwas: die Räume werden weiter angeglichen, dafür werden mehr Kreise "
                         "etwas gedrosselt und der Vorlauf steigt etwas.",
             "equal": "Alle Räume genau auf den Mittelwert. Unter allen Lösungen mit dieser Angleichung wird die "
                      "gewählt, bei der die Kreise am offensten bleiben (der Vorlauf gleicht das Niveau aus). "
                      "Nur wenn die kältesten Räume voll offen sind, müssen die anderen gedrosselt werden."}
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
               "flow_lpm": "Durchfluss l/min", "voll offen": "voll offen", "fully_open": "voll offen",
               "min l/min": "min l/min", "min_flow_lpm": "min l/min", "max l/min": "max l/min",
               "max_flow_lpm": "max l/min"}
ROOM_ALIASES = {"raum": "Raum", "room": "Raum", "name": "Raum", "fühler": "Fühler", "fuehler": "Fühler",
                "sensor": "Fühler", "entity": "Fühler", "raumfühler": "Fühler", "rolle": "Rolle", "role": "Rolle",
                "fläche": "Fläche m²", "fläche m²": "Fläche m²", "fläche m2": "Fläche m²", "area_m2": "Fläche m²",
                "ziel-offset": "Ziel-Offset K", "ziel-offset k": "Ziel-Offset K", "offset": "Ziel-Offset K",
                "target_offset_k": "Ziel-Offset K", "gewicht": "Gewicht", "weight": "Gewicht"}
DIST_ALIASES = {"verteiler": "Verteiler", "name": "Verteiler", "distributor": "Verteiler",
                "vorlauffühler": "Vorlauffühler", "vorlauffuehler": "Vorlauffühler", "vorlauf": "Vorlauffühler",
                "supply_entity": "Vorlauffühler"}
SETTING_KEYS = {"pumpe jetzt %": "pump_speed_pct", "pumpe jetzt": "pump_speed_pct", "pump_speed_pct": "pump_speed_pct",
                "pumpe max. %": "pump_speed_max_pct", "pumpe max %": "pump_speed_max_pct",
                "pumpe max.": "pump_speed_max_pct", "pump_speed_max_pct": "pump_speed_max_pct",
                "pumpenzuwachs": "pump_flow_gain", "zuwachs": "pump_flow_gain", "pump_flow_gain": "pump_flow_gain",
                "nacht von": "night_start", "night_start": "night_start",
                "nacht bis": "night_end", "night_end": "night_end",
                "gilt seit": "since", "durchflüsse gelten seit": "since", "since": "since"}
SECTIONS = {"räume": "rooms", "raeume": "rooms", "rooms": "rooms", "verteiler": "dists", "distributors": "dists",
            "heizkreise": "circuits", "kreise": "circuits", "circuits": "circuits",
            "einstellungen": "settings", "settings": "settings"}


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


def _flag(v: Any) -> bool:
    if isinstance(v, str):
        return _truthy(v)
    if v is None or (isinstance(v, float) and v != v):
        return False
    return bool(v)


def setup_from_frames(rooms: pd.DataFrame, circuits: pd.DataFrame, dists: pd.DataFrame,
                      extra: Dict[str, Any]) -> balance.Setup:
    def text(v):
        return "" if v is None or (isinstance(v, float) and v != v) else str(v).strip()

    return balance.Setup(
        rooms=[balance.Room(text(r["Raum"]), text(r["Fühler"]), ROLE_EN.get(text(r["Rolle"]), "regulate"),
                            _num(r["Fläche m²"]), _num(r["Ziel-Offset K"]), _num(r["Gewicht"], 1.0))
               for _, r in rooms.iterrows() if text(r["Raum"])],
        circuits=[balance.Circuit(text(c["Kreis"]), text(c["Raum"]), text(c["Verteiler"]), text(c["Rücklauffühler"]),
                                  _num(c["Länge m"]), _num(c["Durchfluss l/min"]), _flag(c["voll offen"]),
                                  _num(c["min l/min"], 0.3), _num(c["max l/min"], 3.0))
                  for _, c in circuits.iterrows() if text(c["Kreis"])],
        distributors=[balance.Distributor(text(d["Verteiler"]), text(d["Vorlauffühler"]))
                      for _, d in dists.iterrows() if text(d["Verteiler"])],
        **extra)


def _truthy(v: Any) -> bool:
    return str(v).strip().lower() in ("1", "ja", "true", "x", "yes", "wahr")


def _frame(header: List[str], rows: List[List[str]], cols: List[str], aliases: Dict[str, str]) -> pd.DataFrame:
    """Table from CSV rows: header names mapped through ``aliases``, unknown columns dropped."""
    names = [aliases.get(h.strip().lower(), h.strip()) for h in header]
    recs = [{n: (r[i].strip() if i < len(r) else "") for i, n in enumerate(names) if n in cols} for r in rows]
    out = pd.DataFrame(recs, columns=cols)
    return out.fillna("")


def _rooms_table(header: List[str], rows: List[List[str]]) -> pd.DataFrame:
    out = _frame(header, rows, ROOM_COLS, ROOM_ALIASES)
    out = out[out["Raum"].astype(str).str.strip() != ""].reset_index(drop=True)

    def role(v: Any) -> str:
        v = str(v).strip().lower()
        for de in ROLE_EN:
            if v == de.lower():
                return de
        if v in ROLE_DE:
            return ROLE_DE[v]
        return {"niedrig": "niedrige Priorität", "low": "niedrige Priorität",
                "ignoriert": "ignorieren"}.get(v, "regeln")

    out["Rolle"] = out["Rolle"].map(role)
    for col, default in (("Fläche m²", 0.0), ("Ziel-Offset K", 0.0), ("Gewicht", 1.0)):
        out[col] = out[col].map(lambda v, d=default: _num(v, d) if str(v).strip() else d)
    return out


def _dists_table(header: List[str], rows: List[List[str]]) -> pd.DataFrame:
    out = _frame(header, rows, DIST_COLS, DIST_ALIASES)
    return out[out["Verteiler"].astype(str).str.strip() != ""].reset_index(drop=True)


def _circuits_table(header: List[str], rows: List[List[str]]) -> pd.DataFrame:
    out = _frame(header, rows, CIRCUIT_COLS, CSV_ALIASES)
    out = out[out["Kreis"].astype(str).str.strip() != ""].reset_index(drop=True)
    out["voll offen"] = out["voll offen"].map(_truthy).astype(bool)
    for col, default in (("Länge m", 0.0), ("Durchfluss l/min", 0.0), ("min l/min", 0.3), ("max l/min", 3.0)):
        out[col] = out[col].map(lambda v, d=default: _num(v, d) if str(v).strip() else d)
    return out


def _time(v: str, default: str) -> str:
    try:
        h, _, m = str(v).strip().partition(":")
        return f"{int(h):02d}:{int(m or 0):02d}"
    except ValueError:
        return default


def _date(v: str) -> Optional[date]:
    v = str(v).strip()
    for fmt in ("%Y-%m-%d", "%d.%m.%Y", "%d.%m.%y"):
        try:
            return datetime.strptime(v, fmt).date()
        except ValueError:
            pass
    return None


def _settings(rows: List[List[str]]) -> Dict[str, Any]:
    out: Dict[str, Any] = {}
    for r in rows:
        key = SETTING_KEYS.get(r[0].strip().lower()) if r else None
        val = r[1].strip() if len(r) > 1 else ""
        if not key or not val:
            continue
        if key in ("night_start", "night_end"):
            out[key] = _time(val, "00:00" if key == "night_start" else "06:00")
        elif key == "since":
            d = _date(val)
            if d:
                out[key] = d
        else:
            out[key] = _num(val, 0.0)
    return out


def parse_setup_csv(raw: bytes) -> Dict[str, Any]:
    """Complete setup from one CSV with sections ``[Räume]``, ``[Verteiler]``, ``[Heizkreise]``
    and ``[Einstellungen]`` (``;`` or ``,``, German decimal comma allowed; empty cells that a
    spreadsheet adds are ignored). A CSV without sections is a plain circuit list.

    Returns ``rooms``, ``dists``, ``circuits`` (tables or ``None`` when the section is missing)
    and ``settings`` (pump, gain, night window, ``since`` as a date).
    """
    text = raw.decode("utf-8-sig", "ignore").replace("\r\n", "\n")
    sep = ";" if text.count(";") >= text.count(",") else ","
    lines = [[c for c in row] for row in csv.reader(io.StringIO(text), delimiter=sep)]
    lines = [r for r in lines if any(c.strip() for c in r)]
    sections: Dict[str, List[List[str]]] = {}
    current = None
    for r in lines:
        first = r[0].strip()
        if first.startswith("[") and first.endswith("]"):
            current = SECTIONS.get(first[1:-1].strip().lower())
            if current:
                sections[current] = []
            continue
        if current:
            sections[current].append(r)
    if not sections:                                       # plain circuit list
        sections = {"circuits": lines}
    out: Dict[str, Any] = {"rooms": None, "dists": None, "circuits": None,
                           "settings": _settings(sections.get("settings", []))}
    for key, build in (("rooms", _rooms_table), ("dists", _dists_table), ("circuits", _circuits_table)):
        rows = sections.get(key)
        if rows:
            out[key] = build(rows[0], rows[1:])
    return out


def import_circuits_csv(raw: bytes) -> pd.DataFrame:
    """Circuit list from a CSV (plain list or the ``[Heizkreise]`` section of a full setup)."""
    circuits = parse_setup_csv(raw)["circuits"]
    return circuits if circuits is not None else pd.DataFrame(columns=CIRCUIT_COLS)


def setup_to_csv(setup: balance.Setup, since: Optional[date] = None) -> str:
    """The setup as one CSV in the import format (``;``, decimal comma)."""
    def n(v: Any) -> str:
        return ("" if v is None else f"{float(v):g}".replace(".", ","))

    buf = io.StringIO()
    w = csv.writer(buf, delimiter=";", lineterminator="\n")
    w.writerow(["[Räume]"])
    w.writerow(ROOM_COLS)
    for r in setup.rooms:
        w.writerow([r.name, r.entity, ROLE_DE.get(r.role, r.role), n(r.area_m2), n(r.target_offset_k), n(r.weight)])
    w.writerow([])
    w.writerow(["[Verteiler]"])
    w.writerow(DIST_COLS)
    for d in setup.distributors:
        w.writerow([d.name, d.supply_entity])
    w.writerow([])
    w.writerow(["[Heizkreise]"])
    w.writerow(CIRCUIT_COLS)
    for c in setup.circuits:
        w.writerow([c.name, c.room, c.distributor, c.return_entity, n(c.length_m), n(c.flow_lpm),
                    "ja" if c.fully_open else "", n(c.min_flow_lpm), n(c.max_flow_lpm)])
    w.writerow([])
    w.writerow(["[Einstellungen]"])
    w.writerow(["Pumpe jetzt %", n(setup.pump_speed_pct)])
    w.writerow(["Pumpe max. %", n(setup.pump_speed_max_pct)])
    w.writerow(["Pumpenzuwachs", n(setup.pump_flow_gain)])
    w.writerow(["Nacht von", setup.night_start])
    w.writerow(["Nacht bis", setup.night_end])
    if since:
        w.writerow(["Gilt seit", since.isoformat()])
    return buf.getvalue()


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
    ex = data.get("excluded_nights") or {}
    for key, n in sorted(data["nights"].items(), reverse=True):
        rows.append({"Nacht": key, "sperren": key in ex, "Notiz": ex.get(key, ""),
                     "Stand": n.get("revision"), "Quelle": "Import" if n.get("source") == "import" else "HA",
                     "gültig": "✔" if n.get("valid") else "✘",
                     "Grund": n.get("reason") or "", "ruhig": _f((n.get("coverage") or 0) * 100, 0) + " %",
                     "Energiebilanz": _f((n.get("energy_ratio") or 0) * 100, 0) + " %"
                     if n.get("energy_ratio") else "–",
                     "außen °C": _f(n.get("outdoor"), 1)})
    return pd.DataFrame(rows)


def trend_figure(data: Dict[str, Any], setup: balance.Setup) -> Optional[go.Figure]:
    ex = data.get("excluded_nights") or {}
    nights = [n for k, n in sorted(data["nights"].items()) if n.get("valid") and k not in ex]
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


def _signature(data: Dict[str, Any]) -> str:
    return json.dumps([data.get("setup"), len(data.get("revisions") or [])], sort_keys=True, default=str)


def _working_copy(data: Dict[str, Any], setup: Optional[balance.Setup]) -> Dict[str, Any]:
    """The tables being edited, kept in the session until saved.

    The editors start from these tables; they are only replaced when the stored setup
    changes (saved here or in another tab, new revision) or a CSV is imported. Replacing
    them bumps ``ver`` so the editors start fresh from the new tables.
    """
    ss = st.session_state
    sig = _signature(data)
    work = ss.get("bal_work")
    if work is None or work["sig"] != sig:
        ver = (work["ver"] + 1) if work else 0
        work = {"sig": sig, "ver": ver, "rooms": rooms_frame(setup), "dists": dists_frame(setup),
                "circuits": circuits_frame(setup)}
        ss["bal_work"] = work
        first = not data.get("revisions")
        ss["bal_speed"] = float(setup.pump_speed_pct or 0) if setup else 0.0
        ss["bal_speed_max"] = float(setup.pump_speed_max_pct or 0) if setup else 0.0
        ss["bal_gain"] = float(setup.pump_flow_gain or 0) if setup else 0.0
        ss["bal_n0"] = setup.night_start if setup else "00:00"
        ss["bal_n1"] = setup.night_end if setup else "06:00"
        if first and "bal_since_d" not in ss:
            ss["bal_since_d"] = (datetime.now() - timedelta(days=bj.BACKFILL_DAYS)).date()
    return work


def apply_import(work: Dict[str, Any], imp: Dict[str, Any]) -> List[str]:
    """Put an imported CSV into the working copy and the setting widgets; returns what was read."""
    ss = st.session_state
    done = []
    for key, label in (("rooms", "Räume"), ("dists", "Verteiler"), ("circuits", "Heizkreise")):
        if imp.get(key) is not None:
            work[key] = imp[key]
            done.append(f"{len(imp[key])} {label}")
    widgets = {"pump_speed_pct": "bal_speed", "pump_speed_max_pct": "bal_speed_max", "pump_flow_gain": "bal_gain",
               "night_start": "bal_n0", "night_end": "bal_n1", "since": "bal_since_d"}
    for key, value in imp.get("settings", {}).items():
        ss[widgets[key]] = value
    if imp.get("settings"):
        done.append("Einstellungen")
    work["ver"] += 1
    return done


def render_setup_editor(data: Dict[str, Any]) -> None:
    ss = st.session_state
    setup = bj.setup_of(data)
    first = not data.get("revisions")
    work = _working_copy(data, setup)
    pending = ss.pop("bal_pending_csv", None)
    if pending is not None:
        try:
            imp = parse_setup_csv(pending)
        except Exception as exc:                            # malformed file: say so, keep the tables
            st.error(f"CSV konnte nicht gelesen werden: {exc}")
        else:
            done = apply_import(work, imp)
            ss["bal_import_msg"] = ("Aus der CSV übernommen: " + ", ".join(done) + ". Prüfen und dann "
                                    "„Einrichtung speichern“.") if done else "In der CSV wurde nichts gefunden."
    with st.expander("Einrichtung: Räume, Heizkreise, Verteiler, Pumpe", expanded=setup is None):
        st.markdown("Rollen: **regeln** = auf Ziel abgleichen · **niedrige Priorität** = nur etwas wärmer, wenn "
                    "Durchfluss übrig ist · **ignorieren** = Durchfluss bleibt · **passiv** = kein eigener Kreis, "
                    "nur beobachten. **voll offen** hakst du selbst an – diese Kreise werden nie erhöht.")
        up = st.file_uploader("Einrichtung aus CSV laden (Abschnitte [Räume], [Verteiler], [Heizkreise], "
                              "[Einstellungen] – oder nur eine Heizkreisliste)", type=["csv", "txt"], key="bal_csv")
        if up is not None and st.button("CSV übernehmen", key="bal_csv_load"):
            ss["bal_pending_csv"] = up.getvalue()
            st.rerun()
        msg = ss.pop("bal_import_msg", None)
        if msg:
            st.success(msg)
        entities = _ha_entities()
        if entities:
            st.caption("Vorschläge aus Home Assistant: " + ", ".join(
                e for e in entities if e.startswith(("sensor.hv_", "sensor.rt_")))[:600])
        ver = work["ver"]
        st.markdown("**Räume**")
        rooms = st.data_editor(work["rooms"], num_rows="dynamic", key=f"bal_rooms_{ver}", width="stretch",
                               column_config={"Rolle": st.column_config.SelectboxColumn(options=list(ROLE_DE.values()),
                                                                                         default="regeln")})
        st.markdown("**Verteiler**")
        dists = st.data_editor(work["dists"], num_rows="dynamic", key=f"bal_dists_{ver}", width="stretch")
        st.markdown("**Heizkreise** (Raum und Verteiler genau wie oben geschrieben)")
        circuits = st.data_editor(work["circuits"], num_rows="dynamic", key=f"bal_circuits_{ver}", width="stretch",
                                  column_config={"voll offen": st.column_config.CheckboxColumn(default=False)})
        c1, c2, c3 = st.columns(3)
        speed = c1.number_input("Pumpe jetzt %", 0.0, 100.0, step=5.0, key="bal_speed")
        speed_max = c2.number_input("Pumpe max. %", 0.0, 100.0, step=5.0, key="bal_speed_max")
        gain = c3.number_input("gemessener Zuwachs bei max. (z. B. 1,10)", 0.0, 2.0, step=0.01, key="bal_gain",
                               help="Test: Pumpe kurz auf max., die voll offenen Kreise ablesen; neu ÷ alt. "
                                    "0 = schätzen (max ÷ jetzt).")
        c4, c5 = st.columns(2)
        n_start = c4.text_input("Nacht von", key="bal_n0")
        n_end = c5.text_input("Nacht bis", key="bal_n1")
        since = None
        since_day = None
        if first:
            since_day = st.date_input("Diese Durchflüsse gelten seit", key="bal_since_d")
            since = datetime.combine(since_day, datetime.min.time()).astimezone(timezone.utc)
        extra = {"pump_speed_pct": speed or None, "pump_speed_max_pct": speed_max or None,
                 "pump_flow_gain": gain or None, "night_start": n_start, "night_end": n_end}
        new = setup_from_frames(rooms, circuits, dists, extra)
        problems = new.validate()
        for msg in problems:
            st.warning(msg)
        b1, b2 = st.columns(2)
        if b1.button("Einrichtung speichern", type="primary", key="bal_save", disabled=bool(problems)):
            bj.save_setup(data, new, since)
            bj.save(data)
            bj.request_run()
            # the saved tables are what the editors show: keep them, only note the new signature
            work.update(sig=_signature(data), rooms=rooms_frame(new), dists=dists_frame(new),
                        circuits=circuits_frame(new), ver=work["ver"] + 1)
            st.success("Gespeichert. Die Nächte werden im nächsten Regelzyklus ausgewertet (≤ 10 min).")
        b2.download_button("Einrichtung als CSV herunterladen", setup_to_csv(new, since_day).encode("utf-8-sig"),
                           file_name="floortwin_heizkreise.csv", mime="text/csv", key="bal_csv_export")


def render_goal(data: Dict[str, Any]) -> None:
    """0.49.0: how hard to balance – keep the circuits open or make the rooms exactly equal."""
    cur = str(data.get("goal") or balance.DEFAULT_GOAL)
    goal = st.segmented_control("Ziel des Abgleichs", list(GOAL_DE), default=cur, format_func=GOAL_DE.get,
                                key="bal_goal") or cur
    st.caption(GOAL_HELP[goal])
    if goal != cur:
        data["goal"] = goal
        bj.refresh_recommendation(data)
        bj.save(data)
        st.rerun()


def render_nights(data: Dict[str, Any]) -> None:
    """Night list; the owner locks nights that do not fit (e.g. 15 guests in the living room)."""
    df = nights_table(data)
    if df.empty:
        st.caption("Noch keine Nächte ausgewertet.")
        return
    edited = st.data_editor(df, key="bal_nights", hide_index=True, width="stretch",
                            disabled=[c for c in df.columns if c not in ("sperren", "Notiz")],
                            column_config={"sperren": st.column_config.CheckboxColumn(
                                help="Nacht passt nicht zum Normalfall (z. B. Besuch, offenes Fenster, Kamin "
                                     "unbemerkt) – sie zählt nicht für die Auswertung."),
                                "Notiz": st.column_config.TextColumn(help="Warum gesperrt, z. B. „15 Personen im WZ“.")})
    st.caption("Gesperrte Nächte bleiben in der Liste und im Export, zählen aber nicht für Mittelwerte und Empfehlung.")
    if st.button("Sperren übernehmen", key="bal_lock"):
        for _, r in edited.iterrows():
            bj.set_excluded(data, str(r["Nacht"]), bool(r["sperren"]), str(r["Notiz"] or ""))
        bj.refresh_recommendation(data)
        bj.save(data)
        st.success("Gespeichert – Mittelwerte und Empfehlung sind neu gerechnet.")
        st.rerun()


def export_zip(data: Dict[str, Any], raw: Optional[Dict[str, pd.DataFrame]] = None) -> bytes:
    """ZIP of :func:`floortwin.balance_job.export_tables` plus, optionally, the raw 5-min nights."""
    import zipfile
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for name, text in bj.export_tables(data).items():
            z.writestr(name, text)
        for key, frame in (raw or {}).items():
            out = frame.copy()
            out.index.name = "time"
            z.writestr(f"raw/{key}.csv", out.to_csv())
    return buf.getvalue()


def render_export(data: Dict[str, Any]) -> None:
    """0.49.0: everything of this page and the data the analysis uses, for an external analysis."""
    stamp = datetime.now().strftime("%Y%m%d_%H%M")
    c1, c2 = st.columns(2)
    c1.download_button("Heizkreis-Daten exportieren (ZIP)", export_zip(data),
                       file_name=f"floortwin_heizkreise_{stamp}.zip", mime="application/zip", key="bal_export")
    if c2.button("Mit Rohdaten aus Home Assistant laden", key="bal_export_raw",
                 help="Holt für jede ausgewertete Nacht den 5-min-Verlauf aller Fühler aus dem HA-Verlauf "
                      "(so, wie die Auswertung ihn liest). Dauert je Nacht einige Sekunden."):
        from floortwin.ha import create_ha_client
        with st.spinner("Lese die Nächte aus dem Home-Assistant-Verlauf …"):
            raw = bj.raw_nights(bi.wrap(create_ha_client()), data)
        st.session_state["bal_export_raw_zip"] = (export_zip(data, raw), len(raw))
    stored = st.session_state.get("bal_export_raw_zip")
    if stored:
        st.download_button(f"ZIP mit Rohdaten herunterladen ({stored[1]} Nächte)", stored[0],
                           file_name=f"floortwin_heizkreise_roh_{stamp}.zip", mime="application/zip",
                           key="bal_export_raw_dl")
    st.caption("Enthält Einrichtung, Stände, jede Nacht (auch gesperrte, mit Notiz) je Raum und Kreis, die "
               "Mittelwerte, die Empfehlung und eine README mit allen Spalten.")


NO_SENSOR = "– nicht verwenden –"


def _day(ts: Any) -> str:
    try:
        return datetime.fromtimestamp(float(ts)).strftime("%d.%m.%Y")
    except (TypeError, ValueError):
        return ""


def import_frame(analysis: Dict[str, Any], mapping: Dict[str, Dict[str, Any]], labels: Dict[str, str]) -> pd.DataFrame:
    """One row per series of the analysis: use, sensor, period and values."""
    rows = []
    for r in analysis.get("series", []):
        m = mapping.get(r["id"]) or {}
        ent = m.get("entity") or ""
        rows.append({"verwenden": bool(m.get("use")) and ent in labels, "Serie": r["id"],
                     "Sensor": f"{labels[ent]} – {ent}" if ent in labels else NO_SENSOR,
                     "Einheit": r.get("unit") or "", "von": _day(r["from"]), "bis": _day(r["to"]),
                     "Punkte": r["points"], "min": r.get("min"), "max": r.get("max"),
                     "Dateien": ", ".join(r.get("files") or [])})
    return pd.DataFrame(rows)


def mapping_from_frame(df: pd.DataFrame, labels: Dict[str, str]) -> Dict[str, Dict[str, Any]]:
    back = {f"{lab} – {e}": e for e, lab in labels.items()}
    out = {}
    for _, r in df.iterrows():
        ent = back.get(str(r["Sensor"]), "")
        out[str(r["Serie"])] = {"use": bool(r["verwenden"]) and bool(ent), "entity": ent}
    return out


def render_import(data: Dict[str, Any], setup: balance.Setup) -> None:
    """0.52.0: CSV history of the heating circuits → nights (like the data import: several files,
    pick the series and the sensor each one stands for)."""
    st.caption("CSV-Dateien mit dem Verlauf der Raum-, Rücklauf- und Vorlauffühler (HA-Verlaufsexport "
               "`entity_id,state,last_changed`, InfluxDB-CSV, breite Tabellen; auch .gz / .zip). Außentemperatur, "
               "Kamin, Warmwasser und Wärmeleistung kommen wie gewohnt aus Home Assistant bzw. dem Datenimport.")
    up = st.file_uploader("Dateien hochladen", accept_multiple_files=True, type=["csv", "gz", "zip", "txt"],
                          key="bal_imp_upload")
    if up:
        seen = st.session_state.setdefault("bal_imp_seen", set())
        for f in up:
            if (f.name, f.size) not in seen:
                bi.save_upload(f.name, f)
                seen.add((f.name, f.size))
    files = bi.list_files()
    if files:
        st.markdown("**Dateien** – nur angehakte Dateien werden eingelesen.")
    sel = bi.load_selection()
    for f in files:
        c0, c1, c2 = st.columns([1, 5, 1])
        use = c0.checkbox("verwenden", value=f["use"], key=f"bal_imp_use_{f['key']}", label_visibility="collapsed")
        if use != f["use"]:
            sel[f["key"]] = use
            bi.save_selection(sel)
            f["use"] = use
        origin = "Upload" if f["source"] == "upload" else "Datenimport-Ordner"
        c1.write(f"`{f['name']}` – {f['bytes'] / 1e6:.2f} MB · {origin}")
        if f["source"] == "upload" and c2.button("Löschen", key=f"bal_imp_del_{f['name']}"):
            bi.remove_file(f["name"])
            st.rerun()
    if files:
        st.caption("Große Dateien können auch per Samba nach `addon_configs/<slug>/floortwin/import/files` kopiert "
                   "werden – sie erscheinen hier und im Datenimport. Dateien aus diesem Ordner werden hier nur "
                   "abgewählt, nie gelöscht.")
    n_use = sum(1 for f in files if f["use"])
    if files and st.button(f"Dateien einlesen ({n_use})", key="bal_imp_analyse", disabled=not n_use):
        with st.spinner("Dateien werden gelesen …"):
            try:
                res = bi.analyse(setup)
                st.success(f"{len(res['series'])} Reihen in {len(res['layouts'])} Dateien gefunden.")
            except Exception as exc:                      # shown, never fatal for the dashboard
                st.error(f"Einlesen fehlgeschlagen: {exc}")
    labels = bi.targets(setup)
    analysis = bi.load_analysis()
    if analysis and analysis.get("series"):
        st.markdown("**Reihen zuordnen** – nur angehakte Reihen mit Fühler werden verwendet; mehrere Reihen "
                    "für denselben Fühler werden zusammengesetzt.")
        df = st.data_editor(import_frame(analysis, bi.load_mapping(analysis), labels), key="bal_imp_map",
                            hide_index=True, width="stretch",
                            disabled=["Serie", "Einheit", "von", "bis", "Punkte", "min", "max", "Dateien"],
                            column_config={"verwenden": st.column_config.CheckboxColumn(),
                                           "Sensor": st.column_config.SelectboxColumn(
                                               options=[NO_SENSOR] + [f"{lab} – {e}" for e, lab in labels.items()],
                                               required=True)})
        if st.button("Übernehmen und Nächte auswerten", type="primary", key="bal_imp_apply"):
            man = bi.apply(mapping_from_frame(df, labels))
            bj.request_run()
            st.success(f"{len(man['entities'])} Fühler übernommen – die Nächte erscheinen mit dem nächsten "
                       "Regelzyklus unter „Nächte“ (bis zu 60 je Lauf).")
    man = bi.load_manifest()
    if man and man.get("entities"):
        ents = man["entities"]
        lo = min(v["from"] for v in ents.values())
        hi = max(v["to"] for v in ents.values())
        st.info(f"Import aktiv: {len(ents)} von {len(labels)} Fühlern, {_day(lo)} – {_day(hi)}."
                + (f" Noch {data['import_left']} Nächte offen." if data.get("import_left") else ""))
        missing = [f"{lab} ({e})" for e, lab in labels.items() if e not in ents]
        if missing:
            st.caption("Ohne Import (aus Home Assistant): " + ", ".join(missing))
        if st.button("Import zurücknehmen", key="bal_imp_clear"):
            bi.clear()
            st.rerun()
    revs = data.get("revisions") or []
    if revs:
        cur = datetime.fromisoformat(revs[0]["since"]).astimezone(ZoneInfo("Europe/Berlin")).date()
        c1, c2 = st.columns([3, 1])
        new = c1.date_input("Ausgangsstand gilt seit", value=cur, format="DD.MM.YYYY", key="bal_imp_since",
                            help="Ab diesem Tag waren die Ventile so eingestellt wie im ersten Stand. Ältere "
                                 "Nächte werden angezeigt, aber nicht verwendet (Ventilstand unbekannt).")
        if c2.button("Speichern", key="bal_imp_since_save") and new != cur:
            try:
                bj.set_initial_since(data, new)
            except ValueError as exc:
                st.error(str(exc))
            else:
                bj.refresh_recommendation(data)
                bj.save(data)
                bj.request_run()
                st.success("Gespeichert – betroffene Nächte werden mit dem nächsten Regelzyklus ausgewertet.")
                st.rerun()


def pressure_text(data: Dict[str, Any]) -> str:
    """0.50.0: what is known about the pressure coupling between the circuits."""
    pr = data.get("pressure") or {}
    learned = {d: v for d, v in pr.items() if v.get("samples")}
    if not learned:
        return ("Kopplung der Kreise noch nicht gelernt: das Modell nimmt an, dass Öffnen eines Kreises die anderen "
                "nicht ändert. Lies nach dem Einstellen alle Kreise neu ab (auch die nicht verstellten) – daraus "
                "lernt FloorTwin, wie viel Wasser die anderen verlieren, wenn die Summe steigt.")
    parts = [f"{d}: {_f(-v['eps'] * 100, 0)} % je % mehr Summe ({len(v['samples'])} Stand"
             f"{'' if len(v['samples']) == 1 else 'e'})" for d, v in sorted(learned.items())]
    return ("Kopplung der Kreise gelernt – so viel Durchfluss verlieren die übrigen Kreise eines Verteilers, wenn "
            "die Summe steigt: " + "; ".join(parts) + ". „Am Ende erwartet“ = Ablesung, wenn alle Ventile stehen.")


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
        st.caption(f"Ziel „{GOAL_DE.get(rec.get('goal'), rec.get('goal') or '')}“: {rec.get('throttled', 0)} Kreise "
                   f"weniger, {rec.get('opened', 0)} mehr; voller Schritt: Spreizung {_f(rec.get('spread_full'))} K, "
                   f"Vorlauf {'+' if (rec.get('supply_change_full') or 0) >= 0 else ''}"
                   f"{_f(rec.get('supply_change_full'), 2)} K.")
        press = rec.get("pressure") or {}
        shown = [c for c in rec["circuits"]
                 if c["delta"] or c["note"] or (press and abs(c.get("expected", c["new"]) - c["new"]) >= 0.03)]
        df = pd.DataFrame([dict({"Kreis": c["circuit"], "Raum": c["room"], "jetzt": _f(c["now"]),
                                 "einstellen": _f(c["new"]) if c["delta"] else "nicht verstellen",
                                 "Δ": ("+" if c["delta"] > 0 else "") + _f(c["delta"])},
                                **({"am Ende erwartet": _f(c.get("expected", c["new"]))} if press else {}),
                                Hinweis=c["note"]) for c in shown])
        st.dataframe(df, hide_index=True, width="stretch")
        st.caption(pressure_text(data))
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
        cur = rec if rec and rec.get("revision") == rev["id"] else {}
        by = {c["circuit"]: c for c in (cur or {}).get("circuits", [])}
        form = pd.DataFrame([{"Kreis": c.name, "Raum": c.room, "bisher": c.flow_lpm,
                              "verstellt": bool(by.get(c.name, {}).get("delta")),
                              "abgelesen": by.get(c.name, {}).get("expected", by.get(c.name, {}).get("new", c.flow_lpm)),
                              "voll offen": c.fully_open}
                             for c in setup.circuits])
        edited = st.data_editor(form, key="bal_reading", hide_index=True, width="stretch",
                                disabled=["Kreis", "Raum", "bisher"],
                                column_config={"abgelesen": st.column_config.NumberColumn(min_value=0.0, step=0.05,
                                                                                          format="%.2f"),
                                               "verstellt": st.column_config.CheckboxColumn(
                                                   help="Ventil dieses Kreises wurde gedreht.")})
        all_read = st.checkbox("Alle Kreise nach dem Einstellen neu abgelesen (auch die nicht verstellten)",
                               key="bal_all_read",
                               help="Ändern sich nicht verstellte Kreise, weil andere geöffnet oder gedrosselt "
                                    "wurden, lernt FloorTwin daraus die Kopplung der Kreise.")
        note = st.text_input("Notiz (optional)", key="bal_note")
        if st.button("Übernommen – neuer Stand", type="primary", key="bal_adopt"):
            flows = {r["Kreis"]: float(r["abgelesen"]) for _, r in edited.iterrows()}
            fully = [r["Kreis"] for _, r in edited.iterrows() if bool(r["voll offen"])]
            adjusted = [r["Kreis"] for _, r in edited.iterrows() if bool(r["verstellt"])]
            new = bj.new_revision(data, flows, fully, note=note, adjusted=adjusted, all_read=bool(all_read))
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
        render_goal(data)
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
    ex = data.get("excluded_nights") or {}
    with st.expander(f"Nächte (sperren){f' – {len(ex)} gesperrt' if ex else ''}"):
        render_nights(data)
    with st.expander("Stände (Ventileinstellungen)"):
        st.dataframe(pd.DataFrame([{"Stand": r["id"], "seit": r["since"][:16].replace("T", " "),
                                    "Notiz": r.get("note", ""), "Summe l/min": _f(sum(r["flows"].values()))}
                                   for r in reversed(data["revisions"])]), hide_index=True, width="stretch")
    with st.expander("Heizverteiler-Import (CSV)"):
        render_import(data, setup)
    with st.expander("Export für externe Analyse"):
        render_export(data)
    render_setup_editor(data)
