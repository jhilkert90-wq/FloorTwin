"""0.94.0: "Einrichtung prüfen" – the first-setup checklist and the sensor picker.

Every item has a level (``ok`` / ``info`` / ``warn`` / ``bad``), a title and one sentence of
what to do.  The checks:

- the required sensors (room, target, outdoor, supply, and thermal power or return): configured,
  found in Home Assistant, available, unit known, value plausible;
- the recommended weather entity and the configured optional sensors;
- supply and return swapped (the last 24 h of heating cycles);
- the flow against heat output and spread, a missing hot-water status (0.98.0);
- the model (learned, start values, still the reference house, sensors the fit lacks), the control loop (age of the last cycle), the mode;
- the output path: does the heat pump's supply setpoint follow ``target_outlet_temp_entity``?
  (checked when ``hp_supply_setpoint_entity`` is set: ``hp_setpoint`` in the cycle rows);
- the legacy add-on (lock, data found / taken over).

The states come live from Home Assistant when the web process can reach it (the picker needs
that anyway), else from ``health.json`` (written by the control loop every cycle).
"""

from __future__ import annotations

import logging
import os
import re
import time
from datetime import datetime
from typing import Any, Dict, List, Optional, Tuple

from .. import config, health, units
from ..i18n import N_, num, t
from .data import _parse_ts, last_cycle, recent_cycles

LOGGER = logging.getLogger(__name__)

# key, label, kind, plausible range in FloorTwin's unit (°C, kW, l/min), search hints for the picker
SENSORS: List[Tuple[str, str, str, Tuple[float, float], Tuple[str, ...]]] = [
    ("indoor_temp_entity", N_("Raumtemperatur"), "temperature", (10.0, 30.0), ("raum", "room", "indoor", "innen", "wohn")),
    ("target_indoor_temp_entity", N_("Soll-Raumtemperatur"), "temperature", (10.0, 30.0), ("soll", "target", "ziel", "setpoint")),
    ("outdoor_temp_entity", N_("Außentemperatur"), "temperature", (-40.0, 45.0), ("aussen", "außen", "outdoor", "outside", "bt1")),
    ("outlet_temp_entity", N_("Vorlauftemperatur"), "temperature", (5.0, 70.0), ("vorlauf", "supply", "flow_temp", "bt25", "bt2")),
    ("inlet_temp_entity", N_("Rücklauftemperatur"), "temperature", (5.0, 70.0), ("rucklauf", "rücklauf", "return", "bt3")),
    ("thermal_power_entity", N_("Wärmeleistung"), "power", (-20.0, 50.0), ("waerme", "wärme", "thermal", "heat", "leistung")),
    ("flow_rate_entity", N_("Durchfluss"), "flow", (0.0, 200.0), ("durchfluss", "flow", "bf1")),
    ("power_consumption_entity", N_("Stromaufnahme der Wärmepumpe"), "power", (0.0, 30.0), ("strom", "electric", "consumption", "verbrauch")),
    ("pv_power_entity", N_("PV-Leistung"), "power", (0.0, 100.0), ("pv", "solar", "photovolt")),
]
REQUIRED = ("indoor_temp_entity", "target_indoor_temp_entity", "outdoor_temp_entity", "outlet_temp_entity")
HEAT_GROUP = ("thermal_power_entity", "inlet_temp_entity")      # one of them is required
PICKABLE = tuple(s[0] for s in SENSORS)
BAD_STATES = ("unavailable", "unknown", "", "none")
ENTITY_RE = re.compile(r"^[a-z_][a-z0-9_]*\.[a-z0-9_]+$")
FOLLOW_TOL_K = 1.0            # the heat pump's setpoint "follows" when within ±1 K of FloorTwin's value
FOLLOW_MIN_ROWS = 6           # one hour of sending cycles
SWAP_MIN_ROWS = 12            # two hours of heating cycles
FLOW_MIN_ROWS = 12            # 0.98.0: flow from heat output and spread: two hours of heating cycles
FLOW_MIN_SPREAD_K = 2.0       # ... with at least this spread (a small one makes the division noisy)
FLOW_TOL = 0.15               # ... may differ by this share from the flow the model uses
DHW_OVER_MAX_K = 5.0          # 0.98.0: supply this far above clamp_max_abs = hot water, not the floor
HOUSE_OPTIONS = ("two_node_cr", "two_node_cs", "two_node_r", "two_node_u")
LEVELS = ("bad", "warn", "info", "ok")
_LIVE: Dict[str, Any] = {"at": 0.0, "states": None}
LIVE_TTL_S = 30.0


def _kind_unit_ok(kind: str, unit: Any) -> bool:
    return units._norm(unit) in units.KNOWN.get(kind, set())


def _to_floortwin(kind: str, value: float, unit: Any) -> float:
    """``value`` in °C, kW or l/min (the power converter gives W)."""
    fn = units.converter(kind, unit)
    v = fn(value) if fn else value
    if kind == "power":
        v = v / 1000.0 if units._norm(unit) in units.KNOWN["power"] else v
    return v


def _ha_client() -> Any:
    token = os.environ.get("SUPERVISOR_TOKEN")
    if not token and not os.environ.get("HASS_TOKEN"):
        return None
    from ..ha import HAClient
    if token:
        return HAClient("http://supervisor/core", token, timeout=5.0)
    return HAClient(os.environ.get("HASS_URL", "http://localhost:8123"), os.environ.get("HASS_TOKEN", ""), timeout=5.0)


def live_states(now: Optional[float] = None) -> Optional[Dict[str, Any]]:
    """{entity: state dict} straight from Home Assistant (cached 30 s), None when not reachable."""
    now = time.time() if now is None else now
    if _LIVE["states"] is not None and now - _LIVE["at"] < LIVE_TTL_S:
        return _LIVE["states"]
    try:
        ha = _ha_client()
        states = ha.get_all_states() if ha is not None else None
    except Exception:                                    # noqa: BLE001 - fall back to health.json
        LOGGER.debug("Home Assistant states unavailable for the setup check", exc_info=True)
        states = None
    if isinstance(states, dict) and states:
        _LIVE.update(at=now, states=states)
        return states
    return None


def _health_states() -> Dict[str, Any]:
    data = health.load()
    values = data.get("values") or {}
    out = {e: {"state": v[0], "attributes": {"unit_of_measurement": v[1]}} for e, v in values.items()
           if isinstance(v, list) and len(v) == 2}
    for e in data.get("failed") or {}:                   # confirmed outages (also entities HA does not know)
        out.setdefault(e, {"state": "unavailable", "attributes": {}})
    return out


def _date(text: Any) -> str:
    """An ISO date or time stamp as a date in the dashboard's language."""
    from ..i18n import current
    try:
        d = datetime.fromisoformat(str(text)[:10])
    except ValueError:
        return ""
    return d.strftime("%d.%m.%Y" if current() == "de" else "%Y-%m-%d")


def _check(key: str, level: str, title: str, text: str, **extra: Any) -> Dict[str, Any]:
    return dict({"key": key, "level": level, "title": title, "text": text}, **extra)


def _sensor_item(key: str, label: str, kind: str, rng: Tuple[float, float], states: Dict[str, Any],
                 live: bool, required: bool) -> Optional[Dict[str, Any]]:
    entity = str(getattr(config, key.upper(), "") or "").strip()
    base = {"option": key, "entity": entity, "kind": kind, "pickable": key in PICKABLE}
    if not entity:
        if not required:
            return None
        return _check(key, "bad", t(label), t("Nicht eingetragen – unten auswählen oder im Konfigurationstab des Add-ons eintragen."), **base)
    st = states.get(entity)
    if not isinstance(st, dict):
        if live:
            return _check(key, "bad" if required else "warn", t(label),
                         t("{e} gibt es in Home Assistant nicht.", e=entity), **base)
        return _check(key, "info", t(label), t("{e}: noch nicht geprüft (nach dem nächsten Regelzyklus).", e=entity), **base)
    raw = str(st.get("state", "")).strip()
    unit = (st.get("attributes") or {}).get("unit_of_measurement")
    base.update(value=raw, unit=unit or "")
    if raw.lower() in BAD_STATES:
        return _check(key, "bad" if required else "warn", t(label),
                     t("{e} ist gerade nicht verfügbar ({s}).", e=entity, s=raw or "–"), **base)
    try:
        value = float(raw)
    except ValueError:
        return _check(key, "bad" if required else "warn", t(label),
                     t("{e} liefert keine Zahl („{s}“).", e=entity, s=raw[:20]), **base)
    if not unit:
        hint = {"temperature": "°C", "power": "W", "flow": "l/min"}.get(kind, "")
        return _check(key, "warn", t(label), t("{e} hat keine Einheit – FloorTwin liest den Wert als {u}.", e=entity, u=hint), **base)
    if not _kind_unit_ok(kind, unit):
        return _check(key, "warn", t(label),
                     t("Einheit „{u}“ ist unbekannt – der Wert wird unverändert genutzt.", u=unit), **base)
    v = _to_floortwin(kind, value, unit)
    if not rng[0] <= v <= rng[1]:
        return _check(key, "warn", t(label), t("{v} liegt außerhalb von {lo} … {hi} – richtiger Sensor?",
                                              v=f"{num(v, 1)} {_unit_label(kind)}", lo=num(rng[0], 0), hi=num(rng[1], 0)), **base)
    return _check(key, "ok", t(label), f"{entity} · {num(v, 1)} {_unit_label(kind)}", **base)


def _unit_label(kind: str) -> str:
    return {"temperature": "°C", "power": "kW", "flow": "l/min"}.get(kind, "")


def sensor_items(states: Dict[str, Any], live: bool) -> List[Dict[str, Any]]:
    items: List[Dict[str, Any]] = []
    by_key = {s[0]: s for s in SENSORS}
    for key in REQUIRED:
        _, label, kind, rng, _h = by_key[key]
        items.append(_sensor_item(key, label, kind, rng, states, live, True))
    # thermal power or the return temperature: at least one, both are fine
    group = [_sensor_item(k, by_key[k][1], by_key[k][2], by_key[k][3], states, live, False) for k in HEAT_GROUP]
    if not any(g for g in group):
        items.append(_check("heat_group", "bad", t("Wärmeleistung oder Rücklauf"),
                           t("Bitte die Rücklauftemperatur auswählen: FloorTwin braucht sie zum Lernen. Eine gemessene Wärmeleistung macht das Modell genauer; ohne sie rechnet FloorTwin die Wärme aus Durchfluss und Spreizung."),
                           option="inlet_temp_entity", entity="", kind="temperature", pickable=True))
    else:
        items.extend(g for g in group if g)
    for key in ("flow_rate_entity", "power_consumption_entity", "pv_power_entity"):
        _, label, kind, rng, _h = by_key[key]
        it = _sensor_item(key, label, kind, rng, states, live, False)
        if it is not None:
            items.append(it)
    return [i for i in items if i is not None]


def _weather_item(states: Dict[str, Any], live: bool) -> Dict[str, Any]:
    entity = str(getattr(config, "OPENWEATHERMAP_TEMP_ENTITY", "") or "").strip()
    title = t("Wetterprognose")
    base = {"option": "openweathermap_temp_entity", "entity": entity}
    if not entity:
        return _check("weather", "warn", title, t("Keine Wetter-Entität: Plan und Vorheizen rechnen ohne Außentemperatur-Prognose."), **base)
    st = states.get(entity)
    if not isinstance(st, dict):
        if not live:
            return _check("weather", "info", title, t("{e}: noch nicht geprüft (nach dem nächsten Regelzyklus).", e=entity), **base)
        return _check("weather", "warn", title, t("{e} gibt es in Home Assistant nicht.", e=entity), **base)
    if str(st.get("state", "")).lower() in BAD_STATES:
        return _check("weather", "warn", title, t("{e} ist gerade nicht verfügbar ({s}).", e=entity, s=st.get("state") or "–"), **base)
    return _check("weather", "ok", title, entity, **base)


def swap_item(rows: List[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    """Supply below return in most heating cycles of the last 24 h: the two sensors are swapped."""
    n = below = 0
    for r in rows:
        m = r.get("meas") or {}
        o, i, p = m.get("outlet"), m.get("inlet"), m.get("power_kw")
        if o is None or i is None or p is None or float(p) <= 0.5 or m.get("dhw"):
            continue
        n += 1
        if float(o) < float(i) - 0.5:
            below += 1
    if n < SWAP_MIN_ROWS:
        return None
    if below / n > 0.5:
        return _check("swap", "bad", t("Vorlauf und Rücklauf"),
                     t("Beim Heizen war der Vorlauf in {p} % der Zyklen kälter als der Rücklauf – Sensoren vertauscht?",
                       p=num(100.0 * below / n, 0)), option="outlet_temp_entity")
    return _check("swap", "ok", t("Vorlauf und Rücklauf"), t("Vorlauf beim Heizen über dem Rücklauf."))


def estimated_flow(rows: List[Dict[str, Any]]) -> Optional[float]:
    """Flow [l/min] from the measured heat and the spread of the heating cycles (0.98.0), median."""
    from statistics import median
    from ..model import kj_per_l_k
    if not str(getattr(config, "THERMAL_POWER_ENTITY", "") or ""):
        return None                                      # then the heat is computed from the flow itself
    vals = []
    for r in rows:
        m = r.get("meas") or {}
        o, i, p = m.get("outlet"), m.get("inlet"), m.get("power_kw")
        if o is None or i is None or p is None or float(p) < 1.0 or m.get("dhw"):
            continue
        if float(o) - float(i) >= FLOW_MIN_SPREAD_K:
            vals.append(float(p) * 60.0 / kj_per_l_k() / (float(o) - float(i)))
    return median(vals) if len(vals) >= FLOW_MIN_ROWS else None


def flow_item(rows: List[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    """The model's flow (``two_node_flow_lpm``) against the measured heat; a guess when unknown (0.98.0)."""
    title = t("Durchfluss im Modell")
    used = float(config.TWO_NODE_FLOW_LPM)
    base = {"option": "two_node_flow_lpm", "entity": ""}
    est = estimated_flow(rows)
    if est is not None:
        if abs(est - used) <= FLOW_TOL * used:
            return _check("flow", "ok", title, t("{v} l/min passt zu Wärmeleistung und Spreizung.", v=num(used, 1)), **base)
        return _check("flow", "warn", title, t(
            "Eingestellt sind {v} l/min, Wärmeleistung und Spreizung ergeben {e} l/min. Bitte in der Einrichtung unten oder unter two_node_flow_lpm anpassen, sonst lernt das Modell eine falsche Heizkurve.",
            v=num(used, 1), e=num(est, 1)), **base)
    if used == config.DEFAULTS["two_node_flow_lpm"] and not str(config.FLOW_RATE_ENTITY or ""):
        if not str(config.THERMAL_POWER_ENTITY or ""):
            return _check("flow", "warn", title, t(
                "Ohne Wärmeleistung rechnet FloorTwin die Wärme aus dem Durchfluss. Es gibt keinen Durchfluss-Sensor, und eingestellt ist noch die Vorgabe von {v} l/min – bitte den Durchfluss deiner Heizung eintragen.",
                v=num(used, 1)), **base)
        return _check("flow", "info", title, t("Noch die Vorgabe von {v} l/min; FloorTwin prüft sie nach zwei Stunden Heizen.", v=num(used, 1)), **base)
    return None


def dhw_item(rows: List[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    """Without a hot-water status a charge counts as floor heat and spoils the model (0.98.0)."""
    if str(config.DHW_STATUS_ENTITY or ""):
        return None
    title = t("Warmwasser-Status")
    base = {"option": "dhw_status_entity", "entity": ""}
    limit = float(config.CLAMP_MAX_ABS) + DHW_OVER_MAX_K
    top = max((float(m["outlet"]) for m in ((r.get("meas") or {}) for r in rows) if m.get("outlet") is not None), default=None)
    if top is not None and top > limit:
        return _check("dhw", "warn", title, t(
            "Der Vorlauf erreichte {v} °C – das sieht nach Warmwasser aus. Ohne dhw_status_entity zählt diese Wärme als Heizwärme und verfälscht das Modell.",
            v=num(top, 1)), **base)
    return _check("dhw", "info", title, t(
        "Macht die Wärmepumpe auch Warmwasser? Dann dhw_status_entity im Konfigurationstab eintragen, sonst zählt die Ladung als Heizwärme."), **base)


def reference_house() -> bool:
    """The model's start values are still the defaults, i.e. the reference installation (0.98.0)."""
    return all(float(getattr(config, k.upper())) == float(config.DEFAULTS[k]) for k in HOUSE_OPTIONS)


def model_item() -> Dict[str, Any]:
    from .model import auto_params
    from .. import fit as tf
    title = t("Modell")
    learned = str(getattr(config, "TWO_NODE_PARAMS_SOURCE", "auto") or "auto") == "auto"
    if not (learned and auto_params()) and reference_house():
        return _check("model", "warn", title, t(
            "FloorTwin rechnet noch mit den Werten des Referenzhauses. Unter „Einrichtung“ unten ein paar Hausdaten eingeben, dann startet das Modell mit deinem Haus."))
    lacking = tf.missing_options()
    if learned and lacking:
        labels = {s[0]: s[1] for s in SENSORS}
        return _check("model", "warn", title, t(
            "Der nächtliche Fit kann das Haus nicht lernen. Es fehlt: {s}.", s=", ".join(t(labels[k]) for k in lacking)))
    src = str(getattr(config, "TWO_NODE_PARAMS_SOURCE", "config") or "config")
    if src != "auto":
        return _check("model", "info", title, t("Feste Parameter aus der Konfiguration; der nächtliche Fit wird nicht genutzt. Der Assistent unten setzt Startwerte und schaltet auf „gelernt“."))
    if auto_params():
        info = tf._read_json(os.path.join(tf.data_dir(), tf.PARAMS_FILE)) or {}
        at = _date(info.get("accepted_at"))
        return _check("model", "ok", title, t("Gelernte Parameter (Fit vom {d}).", d=at) if at else t("Gelernte Parameter."))
    return _check("model", "info", title, t("Startwerte – der nächtliche Fit lernt das Haus, sobald einige Tage Daten da sind."))


def cycle_item(row: Optional[Dict[str, Any]], now: float) -> Dict[str, Any]:
    title = t("Regelzyklus")
    if not row:
        return _check("cycle", "bad", title, t("Noch kein Regelzyklus im Protokoll – läuft das Add-on?"))
    ts = _parse_ts(row.get("ts"))
    if ts is None:
        return _check("cycle", "warn", title, t("Letzter Zyklus ohne Zeitstempel."))
    age_min = (now - ts.timestamp()) / 60.0
    interval = float(getattr(config, "CYCLE_INTERVAL_MINUTES", 10) or 10)
    if age_min > 3 * interval:
        return _check("cycle", "bad", title, t("Letzter Regelzyklus vor {m} min – die Regelschleife hängt oder ist gestoppt.",
                                              m=num(age_min, 0)))
    return _check("cycle", "ok", title, t("Letzter Zyklus vor {m} min.", m=num(max(age_min, 0.0), 0)))


def mode_item() -> Dict[str, Any]:
    if str(config.MODE) == "active":
        return _check("mode", "ok", t("Betriebsart"), t("Aktiv: FloorTwin sendet den Vorlauf."), option="mode")
    return _check("mode", "info", t("Betriebsart"),
                 t("Schattenbetrieb: FloorTwin rechnet mit, sendet aber nichts. Zum Regeln im Konfigurationstab „mode: active“ setzen."),
                 option="mode")


def follow_share(rows: List[Dict[str, Any]]) -> Tuple[int, Optional[float]]:
    """(cycles compared, share within ±1 K) of the heat pump's setpoint against FloorTwin's sensor."""
    n = ok = 0
    for r in rows:
        hp, pub = r.get("hp_setpoint"), r.get("published_outlet")
        if not r.get("sent") or hp is None or pub is None:
            continue
        n += 1
        if abs(float(hp) - float(pub)) <= FOLLOW_TOL_K:
            ok += 1
    return n, (ok / n if n else None)


def output_item(row: Optional[Dict[str, Any]], rows: List[Dict[str, Any]]) -> Dict[str, Any]:
    title = t("Ausgabe an die Wärmepumpe")
    out = str(getattr(config, "TARGET_OUTLET_TEMP_ENTITY", "") or "")
    base = {"option": "target_outlet_temp_entity", "entity": out, "docs": True}
    if str(config.MODE) != "active":
        return _check("output", "info", title, t("Im Schattenbetrieb wird nichts gesendet."), **base)
    if not row or not row.get("sent"):
        return _check("output", "warn", title, t("Der letzte Zyklus hat nichts gesendet – Status auf der Übersicht ansehen."), **base)
    pub = row.get("published_outlet")
    first = t("{e} = {v} °C.", e=out, v=num(pub, 1)) if pub is not None else t("{e} wird beschrieben.", e=out)
    if not str(getattr(config, "HP_SUPPLY_SETPOINT_ENTITY", "") or ""):
        return _check("output", "info", title, first + " " + t(
            "Ob die Wärmepumpe folgt, prüft FloorTwin, wenn hp_supply_setpoint_entity (ihr Vorlauf-Sollwert) eingetragen ist. Die Automation dafür steht in der Doku unter „Erste Einrichtung“."), **base)
    n, share = follow_share(rows)
    if n < FOLLOW_MIN_ROWS or share is None:
        return _check("output", "info", title, first + " " + t("Vergleich mit dem Sollwert der Wärmepumpe: noch zu wenige Zyklen."), **base)
    if share >= 0.8:
        return _check("output", "ok", title, first + " " + t("Die Wärmepumpe folgt ({p} % der Zyklen innerhalb ±1 K).", p=num(100 * share, 0)), **base)
    return _check("output", "warn", title, first + " " + t(
        "Der Sollwert der Wärmepumpe folgt nur in {p} % der Zyklen (±1 K) – die Automation prüfen (Doku „Erste Einrichtung“).",
        p=num(100 * share, 0)), **base)


def legacy_item(row: Optional[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    from .. import legacy_import
    title = t("Legacy-Add-on")
    if row and row.get("legacy_lock"):
        return _check("legacy", "bad", title, t("Das alte Add-on (ml_heating_underfloor) läuft noch – FloorTwin sendet erst, wenn es gestoppt ist."))
    try:
        found = legacy_import.find_legacy_dir()
    except OSError:
        found = None
    if not found:
        return None
    marker = os.path.join(str(config.DATA_DIR), legacy_import.MARKER)
    if os.path.exists(marker):
        try:
            import json
            with open(marker, encoding="utf-8") as fh:
                at = _date((json.load(fh) or {}).get("at"))
        except (OSError, ValueError):
            at = ""
        return _check("legacy", "ok", title, t("Daten des alten Add-ons übernommen ({d}).", d=at) if at else t("Daten des alten Add-ons übernommen."))
    if not config.LEGACY_IMPORT:
        return _check("legacy", "info", title, t("Daten des alten Add-ons gefunden; die Übernahme ist aus (legacy_import)."))
    return _check("legacy", "info", title, t("Daten des alten Add-ons gefunden; FloorTwin übernimmt sie beim nächsten Start."))


def checklist(live: bool = True, now: Optional[float] = None) -> Dict[str, Any]:
    """Every check with its level; ``counts`` per level.  ``live`` asks Home Assistant first."""
    now = time.time() if now is None else now
    states = live_states(now) if live else None
    is_live = states is not None
    if states is None:
        states = _health_states()
    row = last_cycle()
    try:
        rows = recent_cycles(24.0)
    except Exception:                                    # noqa: BLE001 - no log yet
        rows = []
    items: List[Dict[str, Any]] = sensor_items(states, is_live)
    items.append(_weather_item(states, is_live))
    sw = swap_item(rows)
    if sw is not None:
        items.append(sw)
    items += [i for i in (flow_item(rows), dhw_item(rows)) if i is not None]
    items += [model_item(), cycle_item(row, now), mode_item(), output_item(row, rows[-12:])]
    lg = legacy_item(row)
    if lg is not None:
        items.append(lg)
    counts = {lv: sum(1 for i in items if i["level"] == lv) for lv in LEVELS}
    return {"items": items, "counts": counts, "live": is_live,
            "checked_at": datetime.fromtimestamp(now).astimezone().isoformat(timespec="seconds")}


def summary() -> Dict[str, Any]:
    """The overview's warning: the open items from the control loop's last check (no HA call)."""
    c = checklist(live=False)
    bad = [i["title"] for i in c["items"] if i["level"] == "bad"]
    return {"bad": len(bad), "warn": c["counts"]["warn"], "titles": bad[:4]}


# ---------------------------------------------------------------------------- sensor picker
def candidates(key: str, states: Optional[Dict[str, Any]] = None, limit: int = 300) -> Dict[str, Any]:
    """Entities that fit option ``key`` (by unit), the likely ones first."""
    spec = {s[0]: s for s in SENSORS}.get(key)
    if spec is None:
        return {"ok": False, "message": t("Unbekannte Option.")}
    states = states if states is not None else live_states()
    if states is None:
        return {"ok": False, "message": t("Home Assistant ist vom Dashboard aus nicht erreichbar – im Konfigurationstab eintragen.")}
    _, _label, kind, _rng, hints = spec
    current = str(getattr(config, key.upper(), "") or "")
    rows = []
    for entity, st in states.items():
        if not isinstance(st, dict) or entity.split(".", 1)[0] not in ("sensor", "input_number", "number"):
            continue
        attrs = st.get("attributes") or {}
        if not _kind_unit_ok(kind, attrs.get("unit_of_measurement")):
            continue
        name = str(attrs.get("friendly_name") or "")
        hay = (entity + " " + name).lower()
        score = 0 if entity == current else (1 if any(h in hay for h in hints) else 2)
        rows.append((score, name.lower(), {"entity": entity, "name": name, "state": str(st.get("state", ""))[:20],
                                            "unit": attrs.get("unit_of_measurement") or ""}))
    rows.sort(key=lambda r: (r[0], r[1], r[2]["entity"]))
    return {"ok": True, "key": key, "current": current, "entities": [r[2] for r in rows[:limit]],
            "more": max(0, len(rows) - limit)}


def save_sensor(body: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    """Save one picked sensor (``{"key": option, "entity": id}``) like the configuration tab does."""
    from .. import supervisor
    body = body or {}
    key = str(body.get("key") or "")
    entity = str(body.get("entity") or "").strip()
    if key not in PICKABLE:
        return {"ok": False, "message": t("Unbekannte Option.")}
    if entity and not ENTITY_RE.match(entity):
        return {"ok": False, "message": t("Keine gültige Entität: {e}", e=entity[:60])}
    if key in REQUIRED and not entity:
        return {"ok": False, "message": t("Dieser Sensor ist Pflicht.")}
    ok, msg = supervisor.save_options({key: entity})
    if ok:
        config.load()
        _LIVE.update(at=0.0, states=None)
        msg = t("Gespeichert – die Regelung nutzt {e} ab dem nächsten Zyklus.", e=entity or "–")
    return {"ok": bool(ok), "message": msg}


def reset_for_tests() -> None:
    _LIVE.update(at=0.0, states=None)
