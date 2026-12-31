"""Heizkreise setup as tables and as one CSV (0.67.0), and the balancing export ZIP (0.70.0).

Used by the web dashboard: German column
names, the CSV import with sections ``[Räume]``, ``[Verteiler]``, ``[Heizkreise]`` and
``[Einstellungen]``, and the export in the same format.
"""

from __future__ import annotations

import csv
import io
import math
from datetime import date, datetime
from typing import Any, Dict, List, Optional

import pandas as pd

from . import balance, config
from .i18n import N_

GOAL_DE = {"open": N_("möglichst offen"), "balanced": N_("ausgewogen"), "equal": N_("genau angleichen")}
GOAL_HELP = {"open": N_("Nur deutlich zu warme Räume werden gedrosselt, kalte Kreise geöffnet, soweit sie nicht schon "
                     "voll offen sind. Eine Restspreizung bleibt, wenn die kältesten Räume schon voll offen sind."),
             "balanced": N_("Drosseln kostet etwas: die Räume werden weiter angeglichen, dafür werden mehr Kreise "
                         "etwas gedrosselt und der Vorlauf steigt etwas."),
             "equal": N_("Alle Räume genau auf den Mittelwert. Unter allen Lösungen mit dieser Angleichung wird die "
                      "gewählt, bei der die Kreise am offensten bleiben (der Vorlauf gleicht das Niveau aus). "
                      "Nur wenn die kältesten Räume voll offen sind, müssen die anderen gedrosselt werden.")}
ROLE_DE = {"regulate": N_("regeln"), "low_priority": N_("niedrige Priorität"), "ignore": N_("ignorieren"), "passive": N_("passiv")}
ROLE_EN = {v: k for k, v in ROLE_DE.items()}
ROOM_COLS = [N_("Raum"), N_("Fühler"), N_("Rolle"), N_("Fläche m²"), N_("Ziel-Offset K"), N_("Gewicht")]
CIRCUIT_COLS = [N_("Kreis"), N_("Raum"), N_("Verteiler"), N_("Rücklauffühler"), N_("Länge m"), N_("Durchfluss l/min"), N_("voll offen"),
                N_("min l/min"), N_("max l/min")]
DIST_COLS = [N_("Verteiler"), N_("Vorlauffühler")]
# CSV import: accepted header names -> column
CSV_ALIASES = {"kreis": "Kreis", "heizkreis": "Kreis", "name": "Kreis", "circuit": "Kreis",
               "raum": "Raum", "room": "Raum", "verteiler": "Verteiler", "distributor": "Verteiler",
               "etage": "Verteiler", "rücklauffühler": "Rücklauffühler", "ruecklauffuehler": "Rücklauffühler",
               "return_entity": "Rücklauffühler", "länge": "Länge m", "länge m": "Länge m",
               "länge geschätzt [m]": "Länge m", "length_m": "Länge m", "durchfluss": "Durchfluss l/min",
               "durchfluss [l/min]": "Durchfluss l/min", "durchfluss l/min": "Durchfluss l/min",
               "flow_lpm": "Durchfluss l/min", "voll offen": "voll offen", "fully_open": "voll offen",
               "min l/min": "min l/min", "min_flow_lpm": "min l/min", "max l/min": "max l/min",
               "max_flow_lpm": "max l/min", "return sensor": "Rücklauffühler", "length m": "Länge m",
               "flow l/min": "Durchfluss l/min", "fully open": "voll offen"}
ROOM_ALIASES = {"raum": "Raum", "room": "Raum", "name": "Raum", "fühler": "Fühler", "fuehler": "Fühler",
                "sensor": "Fühler", "entity": "Fühler", "raumfühler": "Fühler", "rolle": "Rolle", "role": "Rolle",
                "fläche": "Fläche m²", "fläche m²": "Fläche m²", "fläche m2": "Fläche m²", "area_m2": "Fläche m²",
                "ziel-offset": "Ziel-Offset K", "ziel-offset k": "Ziel-Offset K", "offset": "Ziel-Offset K",
                "target_offset_k": "Ziel-Offset K", "gewicht": "Gewicht", "weight": "Gewicht",
                "area m²": "Fläche m²", "target offset k": "Ziel-Offset K"}
DIST_ALIASES = {"verteiler": "Verteiler", "name": "Verteiler", "distributor": "Verteiler",
                "vorlauffühler": "Vorlauffühler", "vorlauffuehler": "Vorlauffühler", "vorlauf": "Vorlauffühler",
                "supply_entity": "Vorlauffühler", "supply sensor": "Vorlauffühler"}
SETTING_KEYS = {"pumpe jetzt %": "pump_speed_pct", "pumpe jetzt": "pump_speed_pct", "pump_speed_pct": "pump_speed_pct",
                "pumpe max. %": "pump_speed_max_pct", "pumpe max %": "pump_speed_max_pct",
                "pumpe max.": "pump_speed_max_pct", "pump_speed_max_pct": "pump_speed_max_pct",
                "pumpenzuwachs": "pump_flow_gain", "zuwachs": "pump_flow_gain", "pump_flow_gain": "pump_flow_gain",
                "nacht von": "night_start", "night_start": "night_start",
                "nacht bis": "night_end", "night_end": "night_end",
                "gilt seit": "since", "durchflüsse gelten seit": "since", "since": "since"}
SECTIONS = {"räume": "rooms", "raeume": "rooms", "rooms": "rooms", "verteiler": "dists", "distributors": "dists", "manifolds": "dists",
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
    return f if math.isfinite(f) else default             # 0.133.1: "inf" ended up in the file and stopped the page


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
        return {"niedrig": "niedrige Priorität", "low": "niedrige Priorität", "low priority": "niedrige Priorität",
                "regulate": "regeln", "ignore": "ignorieren", "passive": "passiv",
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
    h, _, m = str(v).strip().partition(":")
    hour, minute = config.time_of_day(f"{h}:{m or 0}", (-1, 0))
    return default if hour < 0 else f"{hour:02d}:{minute:02d}"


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


# 0.70.0: the balancing export (web dashboard, Heizkreise)
def export_zip(data: Dict[str, Any], raw: Optional[Dict[str, Any]] = None) -> bytes:
    """ZIP of :func:`floortwin.balance_job.export_tables` plus, optionally, the raw 5-min nights."""
    import zipfile

    from . import balance_job as bj
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for name, text in bj.export_tables(data).items():
            z.writestr(name, text)
        for key, frame in (raw or {}).items():
            out = frame.copy()
            out.index.name = "time"
            z.writestr(f"raw/{key}.csv", out.to_csv())
    return buf.getvalue()
