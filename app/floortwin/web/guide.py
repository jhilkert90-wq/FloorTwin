"""Guided setup (0.103.0, option ``setup_guide``): seven steps from the sensors to switching on.

1. sensors, 2. house data, 3. supply limits, 4. the heat pump (0.125.0), 5. extras (optional), 6. the automation
with the installation's own entities, 7. watch and switch on.  Each step says whether it is done; the checks are
those of the setup check (:mod:`floortwin.web.setup`).

The switch between ``shadow`` and ``active`` asks the server: :func:`requirements` is evaluated again
with fresh states when the button is pressed, so an old page cannot switch on.  Back to ``shadow``
always works.  What the person confirmed here is in ``setup_guide.json``; the options themselves go
through the Supervisor like everything else.
"""

from __future__ import annotations

import json
import logging
import os
import re
import time
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

from .. import building, config, outputs, units
from ..i18n import N_, num, t
from . import guide_yaml, sensors, setup
from .data import _parse_ts, last_cycle, recent_cycles
from .settings import control_view

LOGGER = logging.getLogger(__name__)

STATE_FILE = "setup_guide.json"
TARGET_KEY = "guide_target"             # the heat pump's setpoint the automation writes (no option)
TARGET = sensors.Sensor(TARGET_KEY, N_("Vorlauf-Sollwert der Wärmepumpe"), "setpoint", (5.0, 70.0),
                        ("vorlauf", "supply", "setpoint", "soll", "flow", "waermepumpe", "heat_pump"))
DOC_TARGET, DOC_OUTDOOR = "number.heat_pump_supply_setpoint", "sensor.outdoor_temperature"
DOC_NOTIFY, DOC_SUPPLY = "notify.mobile_app_my_phone", "sensor.ml_vorlauftemperatur"
DOC_LIMIT, HERE = "number.heat_pump_max_frequency", "#LIMIT#"
WATCH_DAYS = 3                          # recommended days in shadow
FOLLOW_TOL_K = 1.0
LOW, HIGH = (10.0, 35.0), (20.0, 55.0)  # what clamp_min_abs and clamp_max_abs may be here
EXTRAS = ("power_consumption_entity", "price_entity", "pv_power_entity", "pv_forecast_entity", "dhw_status_entity",
          "defrost_status_entity")
_DAYS: Dict[str, Any] = {}


def enabled() -> bool:
    return bool(getattr(config, "SETUP_GUIDE", False))


# ------------------------------------------------------------------ what was confirmed
def _path() -> str:
    from .. import fit
    return os.path.join(fit.data_dir(), STATE_FILE)


def _load() -> Dict[str, Any]:
    try:
        with open(_path(), encoding="utf-8") as fh:
            data = json.load(fh)
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _save(**changes: Any) -> bool:
    data = dict(_load(), **changes)
    try:
        os.makedirs(os.path.dirname(_path()), exist_ok=True)
        with open(_path() + ".tmp", "w", encoding="utf-8") as fh:
            json.dump(data, fh)
        os.replace(_path() + ".tmp", _path())
    except OSError:
        LOGGER.warning("Guided setup not saved", exc_info=True)
        return False
    return True


def target() -> str:
    """The entity through which Home Assistant sets the heat pump's supply."""
    return str(_load().get("target") or "")


# ------------------------------------------------------------------ the steps
def _state(states: Dict[str, Any], entity: str) -> Optional[float]:
    try:
        return float((states.get(entity) or {}).get("state"))
    except (TypeError, ValueError, AttributeError):
        return None


def _celsius(states: Dict[str, Any], entity: str) -> Optional[float]:
    v = _state(states, entity)
    unit = ((states.get(entity) or {}).get("attributes") or {}).get("unit_of_measurement")
    return None if v is None else sensors.to_floortwin("temperature", v, unit) if units._norm(unit) else v


def _sensors_step(states: Dict[str, Any], live: bool) -> Dict[str, Any]:
    items = setup.sensor_items(states, live)
    open_items = [i for i in items if i["level"] in ("bad", "warn")]
    needed = [i for i in items if i["level"] != "off"]
    ok = not any(i["level"] == "bad" for i in items)
    text = t("Alle nötigen Sensoren sind eingetragen und liefern Werte.") if ok else t(
        "Wähle für jeden Punkt die passende Entität. FloorTwin schlägt vor, was zur Einheit passt.")
    return {"key": "sensors", "title": t("Sensoren auswählen"), "done": ok, "text": text, "items": open_items,
            "good": [i["title"] for i in needed if i not in open_items]}


def _model_ready() -> bool:
    from .model import auto_params
    learned = str(getattr(config, "TWO_NODE_PARAMS_SOURCE", "auto") or "auto") == "auto" and bool(auto_params())
    return learned or not setup.reference_house()


def _house_step() -> Dict[str, Any]:
    ok = _model_ready()
    return {"key": "house", "title": t("Hausdaten eingeben"), "done": ok, "text": t(
        "Das Modell kennt dein Haus. Der nächtliche Fit verbessert es aus den Messwerten.") if ok else t(
        "Trage weiter unten unter „Einrichtung“ Heizlast, Fläche, Estrich und Bodenbelag ein und drücke dort „Übernehmen“. Ungefähre Werte genügen.")}


def _curve(goal: Optional[float]) -> Optional[Dict[str, float]]:
    from ..observer import active_params
    try:
        return building.curve(active_params()[0], goal if goal is not None else 22.0)
    except Exception:                                    # noqa: BLE001 - only a hint for the limits
        LOGGER.debug("No heating curve for the guided setup", exc_info=True)
        return None


def _limits_step(states: Dict[str, Any]) -> Dict[str, Any]:
    lo, hi = float(config.CLAMP_MIN_ABS), float(config.CLAMP_MAX_ABS)
    text = t("Kälter oder wärmer als diese Grenzen stellt FloorTwin den Vorlauf nie. Die höchste Temperatur richtet sich nach deinem Boden; sie steht in den Unterlagen zur Fußbodenheizung.")
    c = _curve(_celsius(states, str(config.TARGET_INDOOR_TEMP_ENTITY or ""))) if _model_ready() else None
    hint = ""
    if c:
        need = c["supply_at_0"] + 15.0 * c["rise_per_k"]
        hint = t("Bei −15 °C braucht dein Haus nach dem Modell etwa {v} °C Vorlauf.", v=num(need, 0))
        if need > hi:
            hint += " " + t("Das liegt über deiner Grenze: An sehr kalten Tagen würde es zu kühl.")
    return {"key": "limits", "title": t("Grenzen für den Vorlauf"), "done": bool(_load().get("limits")), "text": text,
            "hint": hint, "min": lo, "max": hi}


# what the heat pump tells (entities) and what the person has to enter: option, label, unit, smallest, largest
HP_ENTITIES = ("hp_start_estimate_entity", "hp_compressor_frequency_entity", "hp_time_to_defrost_entity",
               "hp_evaporator_temperature_entity", "hp_freq_limit_control_entity")
HP_FIELDS = (
    ("hp_gm_start", N_("Start bei Gradminuten"), "GM", -2000.0, 0.0),
    ("hp_gm_stop", N_("Stopp über Gradminuten"), "GM", -500.0, 500.0),
    ("hp_gm_aux_start_difference", N_("Startdifferenz Zusatzheizung"), "GM", 10.0, 2000.0),
    ("hp_min_heat_kw", N_("Kleinste Heizleistung"), "kW", 0.1, 10.0),
    ("two_node_p_max_kw", N_("Größte Heizleistung"), "kW", 1.0, 50.0),
    ("hp_freq_limit_min_hz", N_("Kleinste einstellbare Frequenzgrenze"), "Hz", 10.0, 60.0),
    ("hp_freq_limit_max_hz", N_("Größte Frequenz"), "Hz", 40.0, 200.0),
)
HP_FROM_SENSOR = {"hp_gm_start": "gm_start", "hp_gm_stop": "gm_stop", "hp_gm_aux_start_difference": "gm_aux_start_difference"}


def _told(states: Dict[str, Any]) -> Dict[str, float]:
    """The degree-minute values the start sensor tells; they come before the options."""
    a = (states.get(str(config.HP_START_ESTIMATE_ENTITY or "")) or {}).get("attributes") or {}
    out = {}
    for option, name in HP_FROM_SENSOR.items():
        v = a.get(name)
        if isinstance(v, (int, float)) and not isinstance(v, bool):
            out[option] = float(v)
    return out


def _heatpump_step(states: Dict[str, Any], live: bool) -> Dict[str, Any]:
    told = _told(states)
    fields = []
    for option, label, unit, lo, hi in HP_FIELDS:
        own = float(getattr(config, option.upper()))
        unknown = option == "hp_gm_start" and own >= 0.0
        fields.append({"key": option, "label": t(label), "unit": unit, "sensor": told.get(option),
                       "value": None if unknown else own})
    rows = [setup._sensor_item(s, states, live, False) or setup._unset(s, t(s.help))
            for s in (sensors.BY_KEY[k] for k in HP_ENTITIES)]
    return {"key": "heatpump", "title": t("Wärmepumpe"), "done": bool(_load().get("heatpump")), "items": rows,
            "fields": fields, "limit": bool(config.HP_FREQ_LIMIT_ENABLED), "text": t(
                "So weiß FloorTwin, wann deine Wärmepumpe startet und stoppt und wie klein und groß sie heizen kann. Die Gradminuten kommen aus dem Sensor, wenn er sie liefert, sonst aus den Feldern. Die Werte stehen im Menü oder in der Anleitung der Wärmepumpe. Arbeitet sie nicht mit Gradminuten, lass den Start leer.")}


def _extras_step(states: Dict[str, Any], live: bool) -> Dict[str, Any]:
    rows = [setup._sensor_item(s, states, live, False) or setup._unset(s, t(s.help))
            for s in (sensors.BY_KEY[k] for k in EXTRAS)]
    weather = setup._weather_item(states, live)
    return {"key": "extras", "title": t("Extras, alles freiwillig"), "done": None, "items": [weather] + rows,
            "price": bool(config.ELECTRICITY_PRICE_ENABLED), "text": t(
                "Mit Wetter, Strompreis und PV plant FloorTwin günstige Stunden. Macht die Wärmepumpe auch Warmwasser, trage den Sensor dafür unbedingt ein.")}


def automation(states: Optional[Dict[str, Any]] = None) -> Dict[str, str]:
    """The two automations of the documentation with this installation's entities."""
    states = states or {}
    entity = target()
    supply, silent = t(guide_yaml.SUPPLY), t(guide_yaml.SILENT)
    silent = silent.replace(f"  - action: {DOC_NOTIFY}", f"{HERE}  - action: {DOC_NOTIFY}")
    attrs = (states.get(building.CURVE_ENTITY) or {}).get("attributes") or {}
    for name, key in (("at_0", "supply_at_0"), ("rise", "rise_per_k"), ("lowest", "lowest"), ("highest", "highest")):
        try:                                             # own values where the curve would be missing
            v = round(float(attrs[key]), 3)
        except (KeyError, TypeError, ValueError):
            continue
        supply = re.sub(rf"({name}: .*'{key}'\) \| float\()[^)]*\)", lambda m, v=v: f"{m.group(1)}{v:g})", supply)
    swap = [(DOC_SUPPLY, str(config.TARGET_OUTLET_TEMP_ENTITY or DOC_SUPPLY)),
            (DOC_OUTDOOR, str(config.OUTDOOR_TEMP_ENTITY or DOC_OUTDOOR))]
    if entity:
        swap += [(DOC_TARGET, entity), ("number.set_value", entity.split(".", 1)[0] + ".set_value")]
    if str(config.NOTIFY_SERVICE or ""):
        swap.append((DOC_NOTIFY, str(config.NOTIFY_SERVICE)))
    out = []
    for text in (supply, silent):
        for old, new in swap:
            text = text.replace(old, new)
        out.append(text)
    limit, block = str(config.HP_FREQ_LIMIT_CONTROL_ENTITY or ""), ""
    if config.HP_FREQ_LIMIT_ENABLED and "." in limit:        # 0.133.1: the last limit would stay in the heat pump
        block = t(guide_yaml.LIMIT).replace(DOC_LIMIT, limit).replace("number.set_value", limit.split(".", 1)[0] + ".set_value")
        block = re.sub(r"value: \d+", f"value: {int(config.HP_FREQ_LIMIT_MAX_HZ)}", block)
    out[1] = out[1].replace(HERE, block)
    return {"supply": out[0], "silent": out[1]}


def follows(states: Dict[str, Any]) -> Dict[str, Any]:
    """Does the heat pump's setpoint have the value the automation should write now?"""
    entity = target()
    if not entity:
        return {"ok": False, "text": t("Wähle zuerst die Entität, über die Home Assistant den Vorlauf-Sollwert deiner Wärmepumpe stellt.")}
    have = _celsius(states, entity)
    if have is None:
        return {"ok": False, "text": t("{e} liefert gerade keinen Wert.", e=entity)}
    status = ((states.get("sensor.floortwin_status") or {}).get("attributes") or {}).get("mode")
    source = str(config.TARGET_OUTLET_TEMP_ENTITY or "") if status == "active" else building.CURVE_ENTITY
    want = _celsius(states, source)
    if want is None:
        return {"ok": False, "text": t("{e} gibt es noch nicht – nach dem nächsten Regelzyklus noch einmal ansehen.", e=source)}
    v = {"e": entity, "a": num(have, 1), "b": num(want, 1)}
    if abs(have - want) <= FOLLOW_TOL_K:
        return {"ok": True, "text": t("Die Verbindung steht: {e} hat {a} °C, FloorTwin gibt {b} °C vor.", **v)}
    return {"ok": False, "text": t("{e} hat {a} °C, FloorTwin gibt {b} °C vor. Läuft die Automation? Nach dem Anlegen dauert es bis zu 10 Minuten.", **v)}


def _automation_step(states: Dict[str, Any], live: bool) -> Dict[str, Any]:
    entity = target()
    f = follows(states) if live else {"ok": False, "text": t("Home Assistant ist vom Dashboard aus gerade nicht erreichbar.")}
    unit = ((states.get(str(config.OUTDOOR_TEMP_ENTITY or "")) or {}).get("attributes") or {}).get("unit_of_measurement")
    return {"key": "automation", "title": t("Automation anlegen"), "done": f["ok"], "text": t(
        "FloorTwin stellt die Wärmepumpe nicht selbst, das macht eine Automation. Öffne in Home Assistant Einstellungen → Automationen, lege eine neue an, wähle ⋮ → „Als YAML bearbeiten“ und füge den Text ein. Sie schreibt schon jetzt die Heizkurve von FloorTwin; so siehst du vor dem Einschalten, ob die Wärmepumpe folgt. Regelt zurzeit etwas anderes den Vorlauf, lass die Automation bis zum Einschalten aus."),
        "item": {"key": TARGET_KEY, "option": TARGET_KEY, "entity": entity, "pickable": True, "title": t(TARGET.label),
                 "level": "ok" if f["ok"] else "warn" if entity else "bad", "text": f["text"]},
        "fahrenheit": t("Der Außenfühler misst in °F, die Automation rechnet in °C. Nimm dort einen Fühler in °C.")
        if units._norm(unit) in ("°f", "f") else "",
        "yaml": automation(states) if entity else None}


def shadow_days(now: Optional[float] = None) -> float:
    """Days with control cycles, counted by the hour, up to :data:`WATCH_DAYS` + 1 (cached 10 min)."""
    now = time.time() if now is None else now
    if not _DAYS or now - _DAYS["at"] > 600.0:
        hours = set()
        try:
            for r in recent_cycles(24.0 * (WATCH_DAYS + 1)):
                ts = _parse_ts(r.get("ts"))
                if ts is not None:
                    hours.add(ts.astimezone(timezone.utc).strftime("%Y%m%d%H"))
        except Exception:                                # noqa: BLE001 - no log yet
            LOGGER.debug("Days in shadow not counted", exc_info=True)
        _DAYS.update(at=now, days=len(hours) / 24.0)
    return _DAYS["days"]


def requirements(states: Optional[Dict[str, Any]], now: Optional[float] = None) -> List[Dict[str, Any]]:
    """What has to be true before FloorTwin may control; the server checks it at every switch."""
    now = time.time() if now is None else now
    if states is None:
        return [{"ok": False, "text": t("Home Assistant ist erreichbar")}]
    items = setup.sensor_items(states, True)
    bad = [i["title"] for i in items if i["level"] == "bad"]
    bad += [i["title"] for i in items if i["level"] == "warn" and i.get("option") in setup.REQUIRED + setup.HEAT_GROUP
            and not _plausible(i["option"], states)]
    try:
        rows = recent_cycles(24.0)
    except Exception:                                    # noqa: BLE001 - no log yet
        rows = []
    swapped = (setup.swap_item(rows) or {}).get("level") == "bad"
    text = t("Alle nötigen Sensoren liefern sinnvolle Werte")
    if bad:
        text += t(" (offen: {s})", s=", ".join(bad))
    return [
        {"ok": not bad, "text": text},
        {"ok": not swapped, "text": t("Vorlauf und Rücklauf sind nicht vertauscht")},
        {"ok": _model_ready(), "text": t("Das Modell kennt dein Haus (Hausdaten eingegeben oder gelernt)")},
        {"ok": setup.cycle_item(last_cycle(), now)["level"] == "ok", "text": t("Die Regelschleife läuft")},
        {"ok": not outputs.legacy_active(states, datetime.fromtimestamp(now, tz=timezone.utc)),
         "text": t("Das alte Add-on ML Heating läuft nicht")},
        {"ok": bool(config.TARGET_OUTLET_TEMP_ENTITY) and float(config.CLAMP_MIN_ABS) < float(config.CLAMP_MAX_ABS)
         and "clamp_min_abs" not in config.SWAPPED,
         "text": t("Ausgabe und Grenzen für den Vorlauf sind eingestellt")},
    ]


def _plausible(option: str, states: Dict[str, Any]) -> bool:
    """A value without a unit is fine, one outside the sensor's range is not."""
    s, entity = sensors.BY_KEY[option], str(getattr(config, option.upper(), "") or "")
    v = _state(states, entity)
    unit = ((states.get(entity) or {}).get("attributes") or {}).get("unit_of_measurement")
    if v is None or (unit and not sensors.unit_ok(s.kind, unit)):
        return False
    if s.kind == "power" and not unit:
        v = v / 1000.0                                   # read as W
    return s.rng[0] <= (sensors.to_floortwin(s.kind, v, unit) if unit else v) <= s.rng[1]


def _switch_step(states: Optional[Dict[str, Any]], linked: bool) -> Dict[str, Any]:
    from .. import fit as tf
    active, days = str(config.MODE) == "active", shadow_days()
    checks = [] if active else requirements(states)
    info = []
    if not active:
        info.append(t("Seit {n} Tagen läuft FloorTwin mit.", n=num(min(days, WATCH_DAYS), 1)) if days < WATCH_DAYS
                    else t("FloorTwin läuft seit mindestens {n} Tagen mit.", n=WATCH_DAYS))
        mae = tf.auto_info().get("val_mae_4h")
        info.append(t("Das Modell sagt den Raum 4 Stunden voraus auf ±{v} K genau vorher.", v=num(mae, 2))
                    if isinstance(mae, (int, float)) else t("Der nächtliche Fit hat dein Haus noch nicht gelernt; FloorTwin rechnet mit den Hausdaten."))
        mode = next((m["label"] for m in control_view()["modes"] if m["key"] == str(config.STORAGE_MODE)), "–")
        info.append(t("Nach dem Einschalten steuert: {m}. Das stellst du ganz oben auf dieser Seite um.", m=mode))
    warn = []
    if not active and days < WATCH_DAYS:
        warn.append(t("Empfohlen sind mindestens {n} Tage zum Beobachten.", n=WATCH_DAYS))
    if not active and not linked:
        warn.append(t("Der Schritt „Automation anlegen“ ist noch offen: Ohne Automation kommt der Vorlauf nicht bei der Wärmepumpe an."))
    return {"key": "switch", "title": t("Beobachten und einschalten"), "done": active, "active": active, "checks": checks,
            "ready": active or all(c["ok"] for c in checks), "info": info, "warn": warn, "text": t(
                "FloorTwin regelt. Zurück in den Schattenbetrieb geht jederzeit.") if active else t(
                "Vergleiche ein paar Tage lang den Vorlauf von FloorTwin auf der Übersicht mit deiner Heizkurve. Passt er, schalte ein.")}


def view(live: bool = True) -> Optional[Dict[str, Any]]:
    """The steps, None while the feature is off."""
    if not enabled():
        return None
    states = setup.live_states() if live else None
    is_live = states is not None
    known = states if states is not None else setup._health_states()
    auto = _automation_step(known, is_live)
    steps = [_sensors_step(known, is_live), _house_step(), _limits_step(known), _heatpump_step(known, is_live), _extras_step(known, is_live), auto,
             _switch_step(states, auto["done"])]
    needed = [s for s in steps if s["done"] is not None]
    return {"steps": steps, "done": sum(1 for s in needed if s["done"]), "of": len(needed)}


# ------------------------------------------------------------------ actions (ingress only)
def _off() -> Optional[Dict[str, Any]]:
    return None if enabled() else {"ok": False, "message": t("Die geführte Einrichtung ist ausgeschaltet.")}


def save_target(entity: str) -> Dict[str, Any]:
    """The heat pump's setpoint entity for the automation text (picker of the setup check)."""
    if _off():
        return _off()
    if not re.match(r"^(number|input_number)\.[a-z0-9_]+$", entity):
        return {"ok": False, "message": t("Bitte eine Entität vom Typ number oder input_number wählen.")}
    ok = _save(target=entity)
    return {"ok": ok, "message": t("Gespeichert – die Automation unten nutzt {e}.", e=entity) if ok else t("Nicht gespeichert.")}


def save_limits(body: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    """``{"min": °C, "max": °C}`` → ``clamp_min_abs`` / ``clamp_max_abs``."""
    from .. import supervisor
    if _off():
        return _off()
    try:
        lo, hi = float((body or {})["min"]), float((body or {})["max"])
    except (KeyError, TypeError, ValueError):
        return {"ok": False, "message": t("Bitte zwei Zahlen eingeben.")}
    if not (LOW[0] <= lo <= LOW[1] and HIGH[0] <= hi <= HIGH[1] and hi - lo >= 5.0):
        return {"ok": False, "message": t("Erlaubt sind {a} … {b} °C für die niedrigste und {c} … {d} °C für die höchste Temperatur, mit mindestens 5 K Abstand.",
                                          a=num(LOW[0], 0), b=num(LOW[1], 0), c=num(HIGH[0], 0), d=num(HIGH[1], 0))}
    ok, msg = supervisor.save_options({"clamp_min_abs": lo, "clamp_max_abs": hi})
    if ok:
        config.load()
        _save(limits=True)
    return {"ok": bool(ok), "message": msg}


def save_heatpump(body: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    """``{"values": {option: number}, "limit": bool}`` – only the fields of :data:`HP_FIELDS`; an empty start = unknown."""
    from .. import supervisor
    if _off():
        return _off()
    body = body if isinstance(body, dict) else {}
    values, limit = body.get("values"), body.get("limit")
    if not isinstance(values, dict) or not isinstance(limit, bool):
        return {"ok": False, "message": t("Unbekannte Option.")}
    changes: Dict[str, Any] = {"hp_freq_limit_enabled": limit}
    for option, label, unit, lo, hi in HP_FIELDS:
        if option not in values:
            continue
        raw = values[option]
        if raw is None and option == "hp_gm_start":
            raw = 0
        if isinstance(raw, bool) or not isinstance(raw, (int, float)) or not lo <= raw <= hi:
            return {"ok": False, "message": t("{x}: erlaubt sind {a} bis {b} {u}.", x=t(label), a=num(lo, 1 if unit == "kW" else 0),
                                              b=num(hi, 1 if unit == "kW" else 0), u=unit)}
        changes[option] = config._coerce(config.DEFAULTS[option], raw)
    new = {o: changes.get(o, getattr(config, o.upper())) for o, *_ in HP_FIELDS}
    if new["hp_gm_start"] < 0 and new["hp_gm_stop"] <= new["hp_gm_start"]:
        return {"ok": False, "message": t("Der Stopp muss über dem Start liegen.")}
    if new["two_node_p_max_kw"] <= new["hp_min_heat_kw"] or new["hp_freq_limit_max_hz"] <= new["hp_freq_limit_min_hz"]:
        return {"ok": False, "message": t("Der größte Wert muss über dem kleinsten liegen.")}
    ok, msg = supervisor.save_options(changes)
    if ok:
        config.load()
        _save(heatpump=True)
    return {"ok": bool(ok), "message": msg}


def save_price(body: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    """``{"on": bool}`` → ``electricity_price_enabled``."""
    from .. import supervisor
    if _off():
        return _off()
    on = (body or {}).get("on")
    if not isinstance(on, bool):
        return {"ok": False, "message": t("Unbekannte Option.")}
    ok, msg = supervisor.save_options({"electricity_price_enabled": on})
    if ok:
        config.load()
    return {"ok": bool(ok), "message": msg}


def set_mode(body: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    """``{"mode": "active"|"shadow"}``; ``active`` only when every requirement holds right now."""
    from .. import supervisor
    if _off():
        return _off()
    mode = (body or {}).get("mode")
    if mode not in ("active", "shadow"):
        return {"ok": False, "message": t("Unbekannte Option.")}
    if mode == "active":
        setup.reset_live()                               # fresh states, not the cached ones
        missing = [c["text"] for c in requirements(setup.live_states()) if not c["ok"]]
        if missing:
            return {"ok": False, "message": t("Nicht eingeschaltet. Noch offen: {s}.", s="; ".join(missing))}
    ok, msg = supervisor.save_options({"mode": mode})
    if not ok:
        return {"ok": False, "message": msg}
    config.load()
    LOGGER.info("Mode set to %s by the guided setup", mode)
    if mode == "active":
        return {"ok": True, "message": t("Eingeschaltet – FloorTwin regelt ab dem nächsten Zyklus.")}
    return {"ok": True, "message": t("Schattenbetrieb ab dem nächsten Zyklus. Mit der Automation aus der Anleitung (ab Version 0.101.0) folgt die Wärmepumpe dann der gelernten Heizkurve. Eine ältere Automation sendet den letzten Vorlauf weiter: schalte sie aus.")}
