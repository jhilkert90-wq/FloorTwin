"""Sensor health and outage notifications (0.89.0).

Every cycle checks all input entities FloorTwin reads (the ``*_entity`` options except its own
outputs, ``return_valve_entities``, the weather entity) and the circuit setup's room, return and
supply sensors.  An input is failed when Home Assistant does not know it or reports
``unavailable`` / ``unknown`` / an empty state.

- A failure is reported as "failed" once it lasts ``CONFIRM_MIN`` (a check one cycle later; Home
  Assistant's own start makes many entities unavailable for a moment).  One that is gone by the
  next check is reported once as "short" with its duration, so every outage a cycle sees is told.
- Events (failed, recovered with its duration, Home Assistant unreachable with its duration) go
  to ``health.json`` (the newest ``MAX_EVENTS``), to ``sensor.floortwin_notification`` and, with
  ``notify_service``, straight to a notify service (push to the phone).
- ``history_stats`` counts the outages of the last 7 days from Home Assistant's history (also the
  ones shorter than a cycle) for *Diagnose → Sensoren*.
"""

from __future__ import annotations

import json
import logging
import os
import threading
import time
from datetime import datetime, timezone
from typing import Any, Dict, Iterable, List, Optional, Tuple

from . import config, pvforecast, standstill, units
from .i18n import t

LOGGER = logging.getLogger(__name__)

STORE = "health.json"
NOTIFY_ENTITY = "sensor.floortwin_notification"
BAD_STATES = ("unavailable", "unknown", "", "nan", "inf", "-inf")   # 0.95.1: nan / inf = no value
IMPLAUSIBLE = "implausible"
HANGS = "hangs"                                      # 0.133.2: a hot-water or defrost status on for hours
STILL = "still"                                      # 0.134.0: a room sensor without a new value for hours
CONFIRM_MIN = 5.0
MAX_EVENTS = 200
HISTORY_DAYS = 7
HISTORY_EVERY_S = 3600.0
# options FloorTwin writes (outputs), not inputs
OUTPUT_OPTIONS = ("target_outlet_temp_entity", "hp_freq_limit_entity", "dhw_go_entity",
                  "hp_freq_limit_control_entity", "heating_limit_control_entity", "cooling_start_control_entity")

_LOCK = threading.Lock()
_HIST_THREAD: Optional[threading.Thread] = None
_HIST_TRY = {"at": 0.0}


# ---------------------------------------------------------------------------- store
def _path() -> str:
    return os.path.join(str(config.DATA_DIR), STORE)


def load() -> Dict[str, Any]:
    try:
        with open(_path(), encoding="utf-8") as fh:
            data = json.load(fh)
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def save(data: Dict[str, Any]) -> None:
    try:
        os.makedirs(str(config.DATA_DIR), exist_ok=True)
        tmp = _path() + ".tmp"
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump(data, fh)
        os.replace(tmp, _path())
    except OSError:
        LOGGER.warning("Sensor health: store not written", exc_info=True)


def _iso(ts: float) -> str:
    return datetime.fromtimestamp(ts, tz=timezone.utc).isoformat(timespec="seconds")


def _ts(text: Any) -> Optional[float]:
    try:
        return datetime.fromisoformat(str(text).replace("Z", "+00:00")).timestamp()
    except ValueError:
        return None


# ---------------------------------------------------------------------------- inputs
def _option_name(key: str) -> str:
    """The option's name from the add-on translations, without the "[Group] " prefix."""
    try:
        from .i18n import current
        from .web.settings import _addon_translations
        name = str((_addon_translations(current()).get(key) or {}).get("name") or "")
    except Exception:                            # noqa: BLE001 - names are cosmetic
        name = ""
    if name.startswith("[") and "]" in name:
        name = name.split("]", 1)[1].strip()
    return name or key


def inputs() -> List[Tuple[str, str]]:
    """(entity, role) of every input to watch, each entity once."""
    out: List[Tuple[str, str]] = []
    seen = set()

    def add(entity: Any, role: str) -> None:
        e = str(entity or "").strip()
        if e and "." in e and e not in seen:
            seen.add(e)
            out.append((e, role))

    for key in config.DEFAULTS:
        if key in OUTPUT_OPTIONS:
            continue
        if key == "pv_forecast_entity":              # 0.103.0: may hold several sensors
            for e in pvforecast.entities():
                add(e, _option_name(key))
        elif key.endswith("_entity"):
            add(getattr(config, key.upper(), ""), _option_name(key))
    for e in str(getattr(config, "RETURN_VALVE_ENTITIES", "") or "").replace(";", ",").split(","):
        add(e, t("Geschalteter Kreis"))
    try:
        from . import balance_job
        setup = balance_job.setup_of(balance_job.load())
    except Exception:                            # noqa: BLE001 - no circuit setup
        setup = None
    if setup is not None:
        for r in setup.rooms:
            add(r.entity, t("Raum {name}", name=r.name))
        for c in setup.circuits:
            add(c.return_entity, t("Rücklauf Kreis {name}", name=c.name))
        for d in setup.distributors:
            add(d.supply_entity, t("Vorlauf Verteiler {name}", name=d.name))
    return out


def failed_now(states: Dict[str, Any], watched: List[Tuple[str, str]]) -> Dict[str, str]:
    """{entity: state} of the inputs that are missing, unavailable / unknown or show an impossible value."""
    bad = {}
    for entity, _role in watched:
        st = states.get(entity)
        if not isinstance(st, dict):
            bad[entity] = "missing"
            continue
        s = str(st.get("state", "")).strip().lower()
        if s in BAD_STATES:
            bad[entity] = s or "empty"
        elif not units.possible(entity, s, units.unit_of(st)):
            bad[entity] = IMPLAUSIBLE             # e.g. −127 °C: FloorTwin does not use the value
    return bad


# ---------------------------------------------------------------------------- events
def ha_unreachable(now: float) -> None:
    """A cycle could not reach Home Assistant: remember since when (event once it is back)."""
    with _LOCK:
        data = load()
        if not data.get("ha_down_since"):
            data["ha_down_since"] = _iso(now)
            save(data)


def _message(events: List[Dict[str, Any]]) -> str:
    parts = []
    for ev in events:
        if ev["kind"] == "failed" and ev.get("state") == IMPLAUSIBLE:
            parts.append(t("Unmöglicher Messwert, FloorTwin verwendet ihn nicht: {role} ({entity})", role=ev["role"], entity=ev["entity"]))
        elif ev["kind"] == "failed" and ev.get("state") == HANGS:
            parts.append(t("Hängt seit Stunden auf „an“, FloorTwin regelt ohne ihn weiter: {role} ({entity})", role=ev["role"], entity=ev["entity"]))
        elif ev["kind"] == "failed" and ev.get("state") == STILL:
            parts.append(_still_text(ev))
        elif ev["kind"] == "failed":
            parts.append(t("Ausgefallen: {role} ({entity})", role=ev["role"], entity=ev["entity"]))
        elif ev["kind"] == "recovered":
            parts.append(t("Wieder da nach {min} min: {role} ({entity})", min=round(ev["minutes"]),
                           role=ev["role"], entity=ev["entity"]))
        elif ev["kind"] == "short":
            parts.append(t("Kurz ausgefallen (höchstens {min} min): {role} ({entity})", min=round(ev["minutes"]),
                           role=ev["role"], entity=ev["entity"]))
        elif ev["kind"] == "ha_unreachable":
            parts.append(t("Home Assistant war {min} min nicht erreichbar", min=round(ev["minutes"])))
    return "; ".join(parts)


def _still_text(ev: Dict[str, Any]) -> str:
    """0.134.0: a room sensor stands still (battery empty?) and what FloorTwin does about it."""
    h = round((float(_ts(ev["at"]) or 0.0) - float(_ts(ev["since"]) or 0.0)) / 3600.0)
    what = {"curve": t("FloorTwin heizt ohne ihn nach der Heizkurve"), "value": t("FloorTwin rechnet mit dem alten Wert weiter")}.get(
        str(ev.get("does")), t("der Raum zählt nicht mehr mit"))
    return t("Seit {h} h kein neuer Wert (Batterie leer?), {what}: {role} ({entity})", h=h, what=what, role=ev["role"], entity=ev["entity"])


def update(ha: Any, states: Dict[str, Any], now: float, pub: Any = None, hangs: Iterable[str] = (),
           still: Optional[Dict[str, Dict[str, Any]]] = None) -> Dict[str, Any]:
    """Check the inputs of this cycle, record events, write the notification sensor.  ``hangs``: the status
    entities the last cycle left out (:func:`floortwin.blocking.hanging`).  ``still``: the room sensors that stand still
    (:func:`floortwin.standstill.update`), {entity: {"since": …, "does": what follows, None while switched off}}."""
    watched = inputs()
    roles = dict(watched)
    idle = {e for e, f in (still or {}).items() if not f.get("does")}        # switched off: seen, not reported
    still = {e: f for e, f in (still or {}).items() if e in roles and e not in idle}
    bad = {**{e: HANGS for e in hangs if e in roles}, **{e: STILL for e in still}, **failed_now(states, watched)}
    with _LOCK:
        data = load()
        pending: Dict[str, str] = dict(data.get("pending") or {})     # seen failed, not yet confirmed
        failed: Dict[str, str] = dict(data.get("failed") or {})       # confirmed: entity → since
        counts: Dict[str, Dict[str, float]] = dict(data.get("counts") or {})
        events: List[Dict[str, Any]] = list(data.get("events") or [])
        new: List[Dict[str, Any]] = []
        down = data.pop("ha_down_since", None)
        if down and _ts(down) is not None:
            minutes = (now - float(_ts(down))) / 60.0
            new.append({"kind": "ha_unreachable", "entity": "", "role": "Home Assistant",
                        "at": _iso(now), "since": down, "minutes": round(minutes, 1)})
        for entity, state in bad.items():
            if entity in failed:
                continue
            if state == STILL:                    # waited for hours already
                failed[entity] = _iso(float(still[entity]["since"]))
                pending.pop(entity, None)
                new.append({"kind": "failed", "entity": entity, "role": roles[entity], "at": _iso(now), "since": failed[entity],
                            "state": state, "does": still[entity].get("does")})
                continue
            since = pending.get(entity)
            if since is None:
                pending[entity] = _iso(now)
                continue
            if (now - float(_ts(since) or now)) / 60.0 >= CONFIRM_MIN:
                failed[entity] = since
                pending.pop(entity, None)
                new.append({"kind": "failed", "entity": entity, "role": roles.get(entity, entity),
                            "at": _iso(now), "since": since, "state": state})
        for entity in list(pending):
            if entity not in bad:                 # short outage (gone by the next check): reported once
                since = pending.pop(entity)
                minutes = (now - float(_ts(since) or now)) / 60.0
                c = counts.setdefault(entity, {"n": 0, "minutes": 0.0})
                c["n"] += 1
                c["minutes"] = round(c["minutes"] + minutes, 1)
                if entity in roles:
                    new.append({"kind": "short", "entity": entity, "role": roles[entity],
                                "at": _iso(now), "since": since, "minutes": round(minutes, 1)})
        for entity in list(failed):
            if entity not in roles or (entity in idle and entity not in bad):       # no longer configured or reported: no event
                failed.pop(entity)
                continue
            if entity not in bad:
                since = failed.pop(entity)
                minutes = (now - float(_ts(since) or now)) / 60.0
                c = counts.setdefault(entity, {"n": 0, "minutes": 0.0})
                c["n"] += 1
                c["minutes"] = round(c["minutes"] + minutes, 1)
                new.append({"kind": "recovered", "entity": entity, "role": roles.get(entity, entity),
                            "at": _iso(now), "since": since, "minutes": round(minutes, 1)})
        if new:
            data["event_id"] = int(data.get("event_id") or 0) + 1
            data["message"] = _message(new)
            data["last_event"] = new[-1]
            events = (events + new)[-MAX_EVENTS:]
        values = {}
        for entity, _role in watched:
            st = states.get(entity)
            if isinstance(st, dict):
                values[entity] = [str(st.get("state", ""))[:40], (st.get("attributes") or {}).get("unit_of_measurement")]
        data.update(pending=pending, failed=failed, counts=counts, events=events, checked_at=_iso(now),
                    watched=len(watched), values=values, still=sorted(still))
        save(data)
    for ev in new:
        LOGGER.warning("Sensor health: %s %s %s", ev["kind"], ev.get("entity"), ev.get("minutes", ""))
    if pub is not None:
        _publish(pub, data, roles)
    if new:
        notify(ha, data["message"])
    return {"watched": len(watched), "failed": sorted(failed), "pending": sorted(pending),
            "events": [{k: ev.get(k) for k in ("kind", "entity", "minutes")} for ev in new]}


def _publish(pub: Any, data: Dict[str, Any], roles: Dict[str, str]) -> None:
    failed = data.get("failed") or {}
    attrs = {
        "failed": [{"entity": e, "role": roles.get(e, e), "since": s} for e, s in sorted(failed.items())],
        "event_id": int(data.get("event_id") or 0),
        "last_event": data.get("last_event"),
        "message": data.get("message") or "",
        "events": list(data.get("events") or [])[-10:],
        "watched": data.get("watched"),
    }
    try:
        pub.own(NOTIFY_ENTITY, len(failed), attrs, digits=None)
    except Exception:                            # noqa: BLE001
        LOGGER.debug("Notification sensor not written", exc_info=True)


def cycles_failed(ha: Any, n: int, text: str) -> None:
    """0.133.1: the control loop ends with an error again and again.  Only the push message: the notification sensor
    speaks of sensors, and the example automation for it would call this "sensor back"."""
    notify(ha, t("FloorTwin kann seit {n} Regelzyklen nicht rechnen ({e}). Bitte das Protokoll des Add-ons ansehen.", n=n, e=text))


def notify(ha: Any, message: str) -> None:
    """Push ``message`` with ``notify_service`` (empty: nothing)."""
    service = str(getattr(config, "NOTIFY_SERVICE", "") or "").strip()
    if not service or not message:
        return
    domain, _, name = service.partition(".")
    if not name:
        domain, name = "notify", domain
    try:
        ha.call_service(domain, name, {"title": "FloorTwin", "message": message})
    except Exception as exc:                     # noqa: BLE001
        LOGGER.warning("Notification via %s failed: %s", service, exc)


# ---------------------------------------------------------------------------- history (analysis)
def outages_from_history(series: List[Dict[str, Any]], start: float, end: float) -> Dict[str, Any]:
    """Outages of one entity from its history records (``state``, ``last_changed``)."""
    n, minutes, last = 0, 0.0, None
    bad_since: Optional[float] = None
    for rec in series:
        if not isinstance(rec, dict):
            continue
        ts = _ts(rec.get("last_changed") or rec.get("last_updated"))
        if ts is None:
            continue
        ts = max(ts, start)
        bad = str(rec.get("state", "")).strip().lower() in BAD_STATES
        if bad and bad_since is None:
            bad_since = ts
        elif not bad and bad_since is not None:
            n += 1
            minutes += (ts - bad_since) / 60.0
            last = _iso(bad_since)
            bad_since = None
    if bad_since is not None:
        n += 1
        minutes += (end - bad_since) / 60.0
        last = _iso(bad_since)
    return {"n": n, "minutes": round(minutes, 1), "last": last}


def history_stats(ha: Any, now: Optional[float] = None) -> Optional[Dict[str, Any]]:
    """Outages per input over the last ``HISTORY_DAYS`` days from Home Assistant's history."""
    now = float(now if now is not None else time.time())
    watched = inputs()
    if not watched:
        return None
    start = now - HISTORY_DAYS * 86400.0
    raw = ha.get_history_bulk([e for e, _ in watched], datetime.fromtimestamp(start, tz=timezone.utc))
    if not isinstance(raw, list):
        return None
    per: Dict[str, Any] = {e: {"n": 0, "minutes": 0.0, "last": None, "seen": False} for e, _ in watched}
    room_sensors = standstill.watched()                  # 0.134.0
    for series in raw:
        if not isinstance(series, list) or not series or not isinstance(series[0], dict):
            continue
        ent = series[0].get("entity_id")
        if ent in per:
            per[ent] = dict(outages_from_history(series, start, now), seen=True)
            if ent in room_sensors:
                per[ent]["still_h"] = standstill.longest_h(series, start)
    out = {"at": _iso(now), "days": HISTORY_DAYS, "per": per}
    with _LOCK:
        data = load()
        data["history"] = out
        save(data)
    return out


def maybe_start_history(ha: Any, now: float) -> None:
    """Refresh the history statistics in the background, at most every hour."""
    global _HIST_THREAD
    if _HIST_THREAD is not None and _HIST_THREAD.is_alive():
        return
    last = _ts((load().get("history") or {}).get("at"))
    if (last is not None and 0.0 <= now - last < HISTORY_EVERY_S) or 0.0 <= now - _HIST_TRY["at"] < HISTORY_EVERY_S:
        return
    _HIST_TRY["at"] = now

    def run() -> None:
        try:
            history_stats(ha, now)
        except Exception:                        # noqa: BLE001
            LOGGER.warning("Sensor health: history statistics failed", exc_info=True)
    _HIST_THREAD = threading.Thread(target=run, name="floortwin-health", daemon=True)
    _HIST_THREAD.start()


def view() -> Dict[str, Any]:
    """Diagnose → Sensoren: every input with its state now, outages in 7 days and the events."""
    data = load()
    failed = data.get("failed") or {}
    pending = data.get("pending") or {}
    hist = (data.get("history") or {}).get("per") or {}
    counts = data.get("counts") or {}
    values = data.get("values") or {}
    rows = []
    for entity, role in inputs():
        h = hist.get(entity) or {}
        v = values.get(entity) or [None, None]
        rows.append({
            "entity": entity, "role": role, "state": v[0], "unit": v[1],
            "failed_since": failed.get(entity), "pending_since": pending.get(entity), "still": entity in (data.get("still") or []),
            "outages_7d": h.get("n"), "minutes_7d": h.get("minutes"), "last_outage": h.get("last"),
            "outages_seen": (counts.get(entity) or {}).get("n", 0),
        })
    rows.sort(key=lambda r: (not r["failed_since"], -(r["outages_7d"] or 0), r["role"]))
    return {"rows": rows, "events": list(reversed(list(data.get("events") or [])[-50:])),
            "history_at": (data.get("history") or {}).get("at"), "history_days": HISTORY_DAYS,
            "checked_at": data.get("checked_at"), "notify_service": str(getattr(config, "NOTIFY_SERVICE", "") or ""),
            "entity": NOTIFY_ENTITY, "confirm_min": CONFIRM_MIN}


def reset_for_tests() -> None:
    global _HIST_THREAD
    _HIST_THREAD = None
    _HIST_TRY["at"] = 0.0
