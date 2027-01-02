"""Features under trial (0.98.0) – the dashboard page *Entwicklung*.

The way of every new feature:

1. It starts here: an expert option whose default is ``off``, plus an entry in :data:`FEATURES`.
   Switched off, FloorTwin computes exactly as without it.
2. The page shows what it does, since when, what was measured so far and where it will move.
3. Only after the owner's explicit release its entry is removed, the option joins its expert group
   (``web/settings.py``, never the "other" group) and ``tests/fixtures/released_options.json``.
   The option keeps its name, so a saved setting stays.
4. A feature that is not released is removed with its code.

Bug fixes, safety and documentation go straight to their place; a fix that changes the control
noticeably starts here too.  ``tests/test_development.py`` checks the rule for every option.
"""

from __future__ import annotations

import json
import logging
import os
import re
import time
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any, Callable, Dict, List, Optional, Tuple

from . import config
from .i18n import N_, current, num, t


LOGGER = logging.getLogger(__name__)


@dataclass(frozen=True)
class Value:
    option: str                     # key in config.DEFAULTS; its default changes nothing
    low: float                      # allowed range (= the schema in floortwin/config.yaml)
    high: float
    unit: str = ""


@dataclass(frozen=True)
class Feature:
    option: str                     # key in config.DEFAULTS, its default is ``off``
    name: str                       # texts in German inside N_(), translated in locale/en.json
    text: str                       # what it does, in one or two sentences
    since: str                      # version that brought it
    place: str                      # where it goes once released
    measured: str = ""              # results so far
    on: Any = True                  # option value for on ...
    off: Any = False                # ... and off
    values: Tuple[Value, ...] = ()  # numbers that belong to it, edited on its card; they move with it
    switches: Tuple[str, ...] = ()  # yes/no options that belong to it
    group: str = ""                 # tab on the page, "" = the first one
    results: Optional[Callable[[], Optional[Dict[str, Any]]]] = None     # live: {"text", "columns", "rows"}, "more": further tables with a "title"


RESET_DAYS = 14
_TS = re.compile(r'"ts": "([^"]+)"')
_KWH = re.compile(r'"unexplained_kwh": (-?[0-9.]+)')


def balance_results() -> Optional[Dict[str, Any]]:
    """The two parameter sets side by side, on days neither was trained on (``heatbalance``)."""
    from . import heatbalance
    c = heatbalance.comparison()
    if c is None:
        return None
    a, b = c["ordinary"], c["balance"]

    def row(name: str, x: Any, y: Any, digits: int, unit: str) -> List[str]:
        return [name] + ["–" if v is None else f"{num(v, digits)} {unit}" for v in (x, y)]

    rows = [row(t("Wärmeverlust des Hauses"), a["u"], b["u"], 3, "kW/K"),
            row(t("Fehler der Raumtemperatur nach 4 h"), a["mae_4h"], b["mae_4h"], 3, "K"),
            row(t("Fehler der Raumtemperatur nach 24 h"), a["mae_24h"], b["mae_24h"], 3, "K"),
            row(t("Fehler der Wärme im Boden"), a["heat_kw"], b["heat_kw"], 2, "kW")]
    rows += [row(t("Vorlauf bei {a} °C außen", a=k), a["curve"][k], b["curve"][k], 1, "°C") for k in a["curve"]]
    return {"text": t("Mittel aus {n} Nächten, geprüft an Tagen, die beim Lernen fehlten. Kleinere Fehler sind besser.",
                      n=c["nights"]),
            "columns": ["", t("bisher"), t("mit Wärmebilanz")], "rows": rows}


_EXPECTED: Dict[str, Any] = {}


def _expected(path: str, since: float) -> List[Dict[str, float]]:
    """The heat nobody accounts for in the storage plan [kWh/24 h] per cycle, with and without the pattern
    in the observer (0.109.0).  Reads the few numbers out of the line: 14 days of log are 30 MB."""
    out = []
    for name in (path + ".1", path):
        try:
            fh = open(name, encoding="utf-8", errors="replace")
        except OSError:
            continue
        with fh:
            for line in fh:
                kwh, ts = _KWH.search(line), _TS.search(line)
                if kwh and ts:
                    out.append({"ts": datetime.fromisoformat(ts.group(1)).timestamp(), "kwh": float(kwh.group(1)),
                                "new": 1.0 if '"profile_kw"' in line else 0.0})
    return [r for r in out if r["ts"] >= since]


def profile_results() -> Optional[Dict[str, Any]]:
    """How far the heat expected in the storage plan moved within the last day of each way."""
    now = time.time()
    if now - float(_EXPECTED.get("at") or 0.0) > 600.0:
        path = os.path.join(str(config.DATA_DIR), "floortwin_log.jsonl")
        _EXPECTED.update(at=now, rows=_expected(path, now - RESET_DAYS * 86400.0))
    rows = []
    for new, name in ((0.0, t("bisher")), (1.0, t("mit dieser Funktion"))):
        r = [x for x in _EXPECTED["rows"] if x["new"] == new]
        v = [x["kwh"] for x in r if x["ts"] >= r[-1]["ts"] - 86400.0]
        if len(v) > 1:
            rows.append([name, f"{num(min(v), 1)} kWh", f"{num(max(v), 1)} kWh", f"{num(max(v) - min(v), 1)} kWh"])
    if not rows:
        return None
    return {"text": t("Unerklärte Wärme, mit der der Speicherplan für 24 Stunden rechnet, jeweils am letzten Tag mit dieser Einstellung. Ein ruhiger Wert ist besser."),
            "columns": ["", t("kleinster Wert"), t("größter Wert"), t("Schwankung")], "rows": rows}


def pv_results() -> Optional[Dict[str, Any]]:
    """What FloorTwin reads from the configured forecast sensors (0.103.0), also while switched off."""
    from . import location, pvforecast
    from .web import setup
    states = setup.live_states()
    names = pvforecast.split(config.PV_FORECAST_ENTITY)
    if not states or not names:
        return {"text": t("Noch kein Prognose-Sensor eingetragen.") if states else t("Home Assistant ist vom Dashboard aus gerade nicht erreichbar."),
                "columns": [], "rows": []}
    now = datetime.now(location.tz())
    parts, rows = [], []

    def row(name: str, fmt: str, series: Dict[datetime, float]) -> List[str]:
        out = [name, fmt]
        for day in (0, 1):
            d = (now + timedelta(days=day)).date()
            pts = sorted((x.astimezone(location.tz()), w) for x, w in series.items())
            kwh = sum((a[1] + b[1]) / 2.0 * (b[0] - a[0]).total_seconds() / 3.6e6
                      for a, b in zip(pts, pts[1:]) if a[0].date() == d)
            out.append(f"{num(kwh, 1)} kWh" if any(x.date() == d for x, _w in pts) else "–")
        return out

    for e in names:
        p = pvforecast.parse(states.get(e))
        if p is None:
            rows.append([e, t("nicht lesbar"), "–", "–"])
        else:
            parts.append(p)
            rows.append(row(e, t(p.fmt), p.series))
    if len(parts) > 1:
        rows.append(row(t("zusammen"), "", pvforecast.combine(parts)))
    return {"text": t("Das liest FloorTwin aus den eingetragenen Prognose-Sensoren."),
            "columns": [t("Sensor"), t("Format"), t("heute"), t("morgen")], "rows": rows}


def season_results() -> Optional[Dict[str, Any]]:
    """Both ways per calendar month (0.105.0, ``sunseason``), also while switched off."""
    from . import solar, sunseason
    if sum(solar.sizes()) <= 0.0:
        return {"text": t("Trage zuerst die Größe deiner PV ein: Einstellungen → Einrichtung oder Experteneinstellungen → PV- und Wetterprognose."),
                "columns": [], "rows": []}
    found = sunseason.months()
    if not found:
        return None

    def signed(v: float) -> str:
        return ("+" if v >= 0.005 else "") + f"{num(v, 2)} K"

    rows = []
    for key, m in reversed(list(found.items())):
        a, b = m["off"], m["on"]
        rows.append([f"{key[5:]}/{key[:4]}", f"{num(a['mae'], 2)} K", f"{num(b['mae'], 2)} K",
                     signed(a["bias"]), signed(b["bias"])])
    n = sum(m["sunny"] for m in found.values())
    mean = [sum(m[k]["mae"] * m["sunny"] for m in found.values()) / n for k in ("off", "on")]
    rows.append([t("zusammen"), f"{num(mean[0], 2)} K", f"{num(mean[1], 2)} K", "", ""])
    return {"text": t("Fehler der Raumtemperatur in sonnigen Stunden, 8 h voraus. Jeder Monat wird mit dem vorhergesagt, was in den 60 Tagen davor gelernt wurde. Verschiebung: plus = zu warm vorhergesagt."),
            "columns": [t("Monat"), t("Fehler bisher"), t("mit Jahresgang"), t("Verschiebung bisher"), t("mit Jahresgang")],
            "rows": rows}


def estimate_results() -> Optional[Dict[str, Any]]:
    """Estimated sun of the last days next to the measured PV (0.106.0), also while switched off."""
    from . import sunestimate
    d = sunestimate.days()
    if d is None:
        if not sunestimate.source_entity():
            return {"text": t("Trage zuerst eine Wetter-Entität oder einen Helligkeitssensor ein."), "columns": [], "rows": []}
        return None
    pv = any("pv_kwh" in x for x in d["days"])
    expected = any("pv_expected_kwh" in x for x in d["days"])
    rows = []
    for x in reversed(d["days"]):
        day = datetime.fromisoformat(x["day"])
        row = [f"{day.day:02d}.{day.month:02d}.", f"{num(100.0 * x['clear'], 0)} %"]
        if not expected:                             # four columns fit on a phone
            row.append(f"{num(x['sun_kwh'], 1)} kWh")
        for key, on in (("pv_expected_kwh", expected), ("pv_kwh", pv)):
            if on:
                row.append(f"{num(x[key], 1)} kWh" if key in x else "–")
        rows.append(row)
    text = t("Geschätzt aus {e}.", e=d["source"])
    if pv:
        text += " " + (t("Gut ist die Schätzung, wenn erwartete und gemessene PV an jedem Tag ähnlich sind.") if expected
                       else t("Gut ist die Schätzung, wenn Sonne und gemessene PV gemeinsam steigen und fallen."))
        text += " " + t("Deine Regelung nutzt weiter die gemessene PV.")
    return {"text": text, "rows": rows,
            "columns": [t("Tag"), t("Klarer Himmel"), t("PV erwartet") if expected else t("Sonne an den Fenstern")]
            + ([t("PV gemessen")] if pv else [])}


FIRE_ROWS = 8                   # fires shown on the page
_FIRES: Dict[str, Any] = {}


def _fires(path: str) -> List[Dict[str, Any]]:
    """Fires in the cycle log: start, both forecasts of the first cycle and the heat that came after it [kWh]."""
    out: List[Dict[str, Any]] = []
    for name in (path + ".1", path):
        try:
            fh = open(name, encoding="utf-8", errors="replace")
        except OSError:
            continue
        with fh:
            for line in fh:
                if '"burning": true' not in line:
                    continue
                try:
                    r = json.loads(line)
                    fire, ts = r["fire"], datetime.fromisoformat(str(r["ts"])).timestamp()
                    age, kw = float(fire["age_h"]), float(fire["kw"] or 0.0)
                except (ValueError, KeyError, TypeError):
                    continue
                if not out or age < out[-1]["age"]:                  # the age starts again: a new fire
                    out.append({"ts": ts, "last": ts, "kw": kw, "kwh": 0.0, "age": age, "first": age,
                                "plain": fire.get("remaining_plain_kwh"), "ramp": fire.get("remaining_ramp_kwh")})
                f = out[-1]
                f["kwh"] += (f["kw"] + kw) / 2.0 * (ts - f["last"]) / 3600.0
                f.update(last=ts, kw=kw, age=age)
    return [f for f in out if f["plain"] is not None and f["ramp"] is not None and f["first"] < 0.5]


def fire_results() -> Optional[Dict[str, Any]]:
    """Both forecasts at the start of the last fires against the heat that came (0.107.0)."""
    from . import fireplace, location
    if not fireplace.configured():
        return {"text": t("Kein Kaminsensor eingetragen (fireplace_temp_entity)."), "columns": [], "rows": []}
    now = time.time()
    if now - float(_FIRES.get("at") or 0.0) > 600.0:
        _FIRES.update(at=now, fires=_fires(os.path.join(str(config.DATA_DIR), "floortwin_log.jsonl")))
    done = [f for f in _FIRES["fires"] if now - f["last"] > 3600.0 * fireplace.GAP_H]
    if not done:
        return {"text": t("Der Vergleich beginnt mit dem nächsten Feuer."), "columns": [], "rows": []}
    fmt = "%d.%m. %H:%M" if current() == "de" else "%m-%d %H:%M"
    rows = [[datetime.fromtimestamp(f["ts"], location.tz()).strftime(fmt)]
            + [f"{num(f[k], 1)} kWh" for k in ("plain", "ramp", "kwh")] for f in reversed(done[-FIRE_ROWS:])]
    err = [sum(abs(f[k] - f["kwh"]) for f in done) / len(done) for k in ("plain", "ramp")]
    return {"text": t("Erwartete Wärme zu Beginn des Feuers und was danach kam. Mittlerer Fehler aus {n} Feuern: bisher {a} kWh, mit dieser Funktion {b} kWh.",
                      n=len(done), a=num(err[0], 1), b=num(err[1], 1)),
            "columns": [t("Beginn"), t("bisher"), t("neu"), t("gekommen")], "rows": rows}


def _fires_saved() -> List[Dict[str, Any]]:
    from . import stats
    if time.time() - float(_SAVED.get("at") or 0.0) > 600.0:
        _SAVED.update(at=time.time(), fires=stats.summary("day")["fires"])
    return list(reversed(_SAVED["fires"]))[:FIRE_ROWS]


_SAVED: Dict[str, Any] = {}


def _fire_table(text: str, heat: str, el: str, eur: str, rise: bool) -> Dict[str, Any]:
    from . import firesave, location
    if not firesave.configured():
        return {"text": t("Kein Kaminsensor eingetragen (fireplace_temp_entity)."), "columns": [], "rows": []}
    found = [f for f in _fires_saved() if f[heat]]
    if not found:
        return {"text": t("Noch kein Feuer gefunden. FloorTwin liest den Verlauf stündlich."), "columns": [], "rows": []}
    fmt = "%d.%m. %H:%M" if current() == "de" else "%m-%d %H:%M"
    return {"text": text, "columns": [t("Beginn"), t("Anstieg im Speicher") if rise else t("Wärme in den Raum"), t("Wärme gespart"), t("Strom gespart"), t("Geld gespart")],
            "rows": [[datetime.fromtimestamp(f["start"], location.tz()).strftime(fmt), f"{num(f['rise'], 1)} K" if rise else f"{num(f['fire_given_kwh'], 1)} kWh",
                      f"{num(f[heat], 1)} kWh", f"{num(f[el], 1)} kWh", "–" if f[eur] is None else f"{num(f[eur], 2)} €"] for f in found]}


def fire_saving_results() -> Optional[Dict[str, Any]]:
    """What the last fires saved for heating (0.136.0), also while switched off."""
    return _fire_table(t("Die letzten Feuer, nur das Heizen."), "fire_heat_kwh", "fire_el_kwh", "fire_heat_eur", False)


def fire_water_results() -> Optional[Dict[str, Any]]:
    """What the last fires saved for the hot water (0.136.0), also while switched off."""
    from . import firesave
    if firesave.configured() and not firesave.tank_entity():
        return {"text": t("Dafür braucht FloorTwin die Speichertemperatur (dhw_load_temp_entity oder fireplace_water_temp_entity)."), "columns": [], "rows": []}
    return _fire_table(t("Die letzten Feuer, bei denen der Warmwasserspeicher ohne Ladung wärmer wurde."), "fire_dhw_kwh", "fire_dhw_el_kwh", "fire_dhw_eur", True)


def missing_results() -> Optional[Dict[str, Any]]:
    """Error of the room forecast with and without the missing heat (0.121.0), also while switched off."""
    from . import missingheat
    st = missingheat.state()
    if not st.get("day"):
        return None
    if st.get("kw") is None:
        return {"text": t("Noch zu wenig Daten ({h} h von {m} h).", h=num(st.get("hours"), 0), m=num(missingheat.MIN_HOURS, 0)),
                "columns": [], "rows": []}
    text = t("Im Mittel der letzten {d} Tage fehlten dem Modell {kw} kW.", d=missingheat.LEARN_DAYS,
             kw=("+" if st["kw"] > 0 else "") + num(st["kw"], 2))
    if missingheat.in_plan() is not None:
        text += " " + t("Der Plan rechnet damit.")
    elif config.TWO_NODE_MISSING_HEAT:
        text += " " + (t("Der Plan nutzt den Wert nicht, weil die Vorhersage damit nicht zuverlässig besser ist.") if st.get("better") is False
                       else t("Der Plan nutzt den Wert gerade nicht."))
    ev = st.get("eval") or {}
    leads = ev.get("leads") or {}
    if st.get("better") is None:
        text += " " + t("Die Prüfung läuft noch: {a} von {n} Tagen.", a=int(ev.get("days") or 0), n=missingheat.MIN_EVAL_DAYS)
    return {"text": text, "columns": [t("Raumfehler"), t("bisher"), t("mit fehlender Wärme")],
            "rows": [[t("nach {h} h", h=h), f"{num(leads[h]['mae'], 2)} K", f"{num(leads[h]['mae_corr'], 2)} K"]
                     for h in ("6", "12", "24") if leads.get(h)]}


def weather_results() -> Optional[Dict[str, Any]]:
    """What the last check of the walls' delay and the wind found (0.111.0), also while switched off."""
    from . import weatherloss
    r = weatherloss.record()
    if r is None:
        return None
    if r.get("status") != "ok":
        return {"text": t("Noch zu wenige Messwerte: FloorTwin braucht mindestens {n} Tage Heizbetrieb.",
                          n=int(weatherloss.MIN_DAYS)), "columns": [], "rows": []}
    c, plain, why = r["choice"], r["without"], r["why"]
    if r["used"]:
        text = t("FloorTwin nutzt beides, weil die Vorhersage damit nachweislich besser ist.") if c["wind"] and c["lag_h"] else (
            t("FloorTwin nutzt den Wind, weil die Vorhersage damit nachweislich besser ist. Eine Verzögerung hilft hier nicht.") if c["wind"]
            else t("FloorTwin nutzt die Verzögerung, weil die Vorhersage damit nachweislich besser ist. Der Wind bringt hier keinen Vorteil oder es fehlt ein Windsensor."))
        if not config.TWO_NODE_WEATHER_LOSS:
            text = t("Eingeschaltet:") + " " + text
    elif why in ("implausible", "bounds", "disturbance"):
        text = t("FloorTwin nutzt nichts davon, weil die gelernten Werte nicht plausibel sind. Es prüft morgen neu.")
    elif why == "noise":
        text = t("FloorTwin nutzt nichts davon: Der Vorteil ist noch nicht sicher genug. Es prüft jede Woche neu.")
    else:
        text = t("FloorTwin nutzt nichts davon: Die Vorhersage wird in diesem Haus damit nicht besser. Es prüft jede Woche neu.")
    rows = [[t("Verzögerung der Außentemperatur"), "–", f"{num(c['lag_h'], 0)} h" if c["lag_h"] else t("keine")],
            [t("Wärmeverlust durch Wind"), "–", t("{v} W/K je m/s", v=num(1000.0 * c["uw"], 1)) if c["wind"] else t("keiner")]]
    rows += [[name, f"{num(plain[k], 3)} K", f"{num(c[k], 3)} K"]
             for name, k in ((t("Fehler der Raumtemperatur nach 8 h"), "mae_8h"),
                             (t("Fehler der Raumtemperatur nach 24 h"), "mae_24h"))]
    return {"text": text + " " + t("Geprüft mit {n} Tagen, jeweils an Tagen, die beim Lernen fehlten.", n=num(r["days"], 0)),
            "columns": ["", t("bisher"), t("beste gefundene Wahl")], "rows": rows}


LOWERING_ROWS = 10              # lowerings and raises shown on the page, and as many times outside the band


def _signed(v: Any, digits: int, unit: str) -> str:
    v = round(float(v), digits) + 0.0
    return ("+" if v > 0 else "") + f"{num(v, digits)} {unit}"


def _begin(r: Dict[str, Any]) -> str:
    from . import location
    return datetime.fromtimestamp(r["_t"], location.tz()).strftime("%d.%m. %H:%M" if current() == "de" else "%m-%d %H:%M")


def _marks(r: Dict[str, Any]) -> str:
    return ", ".join(name for key, name in (("fire", t("Kamin")), ("airing", t("Lüften"))) if r.get(key))


def _violation_reason(r: Dict[str, Any]) -> str:
    """Why the room left the band, in words for the side it left on."""
    below, why = r["side"] == "below", r.get("why")
    if r["verdict"] == "open":
        return t("Daten fehlen")
    if r["verdict"] == "no":
        return t("volle Heizleistung hätte nicht gereicht") if below else t("auch ohne Heizen zu warm")
    names = {"known": t("der Plan sah es kommen"), "fire": t("Kamin"), "valve_k": t("Rücklaufventile"),
             "start_k": t("Raum am Anfang falsch geschätzt"), "target_k": t("Ziel hat sich verschoben"),
             "heat_k": t("weniger Wärme als geplant") if below else t("mehr Wärme als geplant"),
             "sun_k": t("weniger Sonne als vorhergesagt") if below else t("mehr Sonne als vorhergesagt"),
             "outdoor_k": t("draußen kälter als vorhergesagt") if below else t("draußen wärmer als vorhergesagt")}
    return names.get(why, t("nicht erklärter Vorhersagefehler"))


def violation_table(found: List[Dict[str, Any]], total: Dict[str, Dict[str, Any]]) -> Dict[str, Any]:
    """Times outside the comfort band and whether they could have been avoided."""
    parts = []
    for side, name in (("below", t("unter dem Band")), ("above", t("über dem Band"))):
        s = total[side]
        if s["count"]:
            parts.append(t("{n}-mal {side}, zusammen {h} h, davon {a} h vermeidbar.", n=s["count"], side=name,
                           h=num(s["hours"], 0), a=num(s["avoid_h"], 0)))
    if not parts:
        return {"title": t("Außerhalb des Komfortbands"), "text": t("Bisher keine abgeschlossene Bandverletzung."),
                "columns": [], "rows": []}
    parts.append(t("„Ja“ heißt: Rechtzeitiges Gegensteuern hätte gereicht und der Plan sah es kommen, oder es kam andere Wärme als geplant. Bei „nur mit besserer Vorhersage“ sah der Plan rechtzeitig noch gut aus. „Zum Teil“ heißt: Ganz zu verhindern war es nicht, aber volles Gegensteuern beim Verlassen des Bands hätte mindestens eine Stunde gespart. Vermeidbare Stunden hätten manchmal teuren Strom gekostet."))
    verdicts = {"yes": t("ja"), "forecast": t("nur mit besserer Vorhersage"), "no": t("nein"), "open": t("offen")}

    def verdict(r: Dict[str, Any]) -> str:
        partly = r["verdict"] in ("forecast", "no") and float(r.get("avoid_h") or 0.0) >= 1.0
        return t("zum Teil") if partly else verdicts[r["verdict"]]

    rows = [[_begin(r), t("zu kalt") if r["side"] == "below" else t("zu warm"), f"{num(r['hours'], 1)} h",
             f"{num(r['depth_k'], 2)} K", verdict(r),
             "–" if r.get("avoid_h") is None else f"{num(r['avoid_h'], 1)} h",
             "–" if r.get("react_h") is None else t("{h} h vorher", h=num(r["react_h"], 1)), _violation_reason(r), _marks(r)]
            for r in reversed(found[-LOWERING_ROWS:])]
    return {"title": t("Außerhalb des Komfortbands"), "text": " ".join(parts), "rows": rows,
            "columns": [t("Beginn"), t("Raum"), t("Dauer"), t("größte Abweichung"), t("Vermeidbar?"), t("davon vermeidbar"),
                        t("spätestens reagieren"), t("Grund"), t("Störung")]}


def overshoot_table(found: List[Dict[str, Any]], s: Dict[str, Any]) -> Dict[str, Any]:
    """How far the room still rose after the heating stopped."""
    from . import overshoot
    title = t("Überschwinger nach dem Heizende")
    if not s["count"]:
        return {"title": title, "text": t("Bisher kein abgeschlossenes Heizende."), "columns": [], "rows": []}
    text = t("{n}-mal hörte die Wärmepumpe für mindestens eine Stunde auf zu heizen, ohne Kamin. {m}-mal stieg der Raum danach noch um mindestens 0,03 K, im Mittel aller Heizenden um {a} K, höchstens um {b} K.",
             n=s["count"], m=s["risen"], a=num(s["rise_k"], 2), b=num(s["max_k"], 2))
    if s["extra_k"] is not None:
        text += " " + t("Gegen den Plan beim Heizende waren es im Mittel {c}.", c=_signed(s["extra_k"], 2, "K"))
    listed = [r for r in found if r["rise_k"] >= overshoot.SHOW_K][-LOWERING_ROWS:]
    rows = [[_begin(r), f"{num(r['rise_k'], 2)} K", f"{num(r['hours'], 1)} h",
             "–" if r["planned_k"] is None else f"{num(r['planned_k'], 2)} K",
             "–" if r["extra_k"] is None else _signed(r["extra_k"], 2, "K"), f"{num(r['sun_k'], 2)} K",
             f"{num(r['peak_c'], 2)} °C", _marks(r)] for r in reversed(listed)]
    return {"title": title, "text": text, "rows": rows,
            "columns": [t("Heizende"), t("Anstieg danach"), t("Dauer"), t("laut Plan"), t("mehr als geplant"), t("Beitrag der Sonne"),
                        t("höchster Wert"), t("Störung")]}


def lowering_results() -> Optional[Dict[str, Any]]:
    """The last planned lowerings and raises and what they really cost (0.112.0), the times outside the band (0.116.0)."""
    from . import lowering
    known = lowering.records()
    if not known:
        return {"text": t("Das Protokoll beginnt mit dem Einschalten. Es wertet dann auch die Absenkungen aus, die noch in den gespeicherten Regelzyklen stehen."),
                "columns": [], "rows": []}
    found = [r for r in known if r.get("kind") in ("lowering", "raise")]

    def mean(m: Dict[str, float], digits: int, unit: str) -> str:
        return f"{_signed(m['mean'], digits, unit)} (± {num(m['se'], digits)})"

    s, parts = lowering.summary(), []
    if s["diff_k"]:
        parts.append(t("Mittel aus {n} Absenkungen an {d} Tagen, ohne Kamin: Raum gegen Plan {a}, zusätzliche Wärme {b}. Mit der geplanten Wärme wären es {c}.",
                       n=s["count"], d=s["diff_k"]["days"], a=mean(s["diff_k"], 2, "K"),
                       b=mean(s["extra_kwh"], 1, "kWh"), c=mean(s["at_plan_heat_k"], 2, "K")))
    up = s["raise"]
    if up["diff_k"]:
        parts.append(t("Mittel aus {n} Anhebungen an {d} Tagen, ohne Kamin: Raum gegen Plan {a}, zusätzliche Wärme {b}. Mit der geplanten Wärme wären es {c}.",
                       n=up["count"], d=up["diff_k"]["days"], a=mean(up["diff_k"], 2, "K"),
                       b=mean(up["extra_kwh"], 1, "kWh"), c=mean(up["at_plan_heat_k"], 2, "K")))
    if s["morning"] and s["other"]:
        parts.append(t("Nicht erklärter Fehler 6 Stunden voraus, alle Pläne: zwischen 7 und 11 Uhr {a}, sonst {b}.",
                       a=mean(s["morning"], 2, "K"), b=mean(s["other"], 2, "K")))
    parts.append(t("Minus heißt kälter als geplant."))
    kinds = {"pv": t("Anheben (PV)"), "grid": t("Anheben (günstiger Strom)")}
    rows = [[_begin(r), kinds.get(r.get("source"), t("Absenken")), f"{num(r['hours'], 0)} h",
             _signed(r["diff_k"], 2, "K"), _signed(r["extra_kwh"], 1, "kWh"), _signed(r["at_plan_heat_k"], 2, "K"),
             _signed(r["rest_k"], 2, "K"), _marks(r)] for r in reversed(found[-LOWERING_ROWS:])]
    return {"text": " ".join(parts), "rows": rows,
            "columns": [t("Beginn"), t("Art"), t("Dauer"), t("Raum gegen Plan"), t("Wärme gegen Plan"),
                        t("Raum bei geplanter Wärme"), t("davon nicht erklärt"), t("Störung")],
            "more": [violation_table([r for r in known if r.get("kind") == "violation"], s["violations"]),
                     overshoot_table([r for r in known if r.get("kind") == "overshoot"], s["overshoot"])]}


AIRING_ROWS = 10                # falls shown on the page
AIRING_SAME_S = 3600.0          # falls without a longer break belong together
_FALLS: Dict[str, Any] = {}


def _falls(path: str, since: float) -> List[Dict[str, Any]]:
    """Falls as fast as an airing in the cycle log (``observer.airing_fall``), one entry per fall."""
    out: List[Dict[str, Any]] = []
    for name in (path + ".1", path):
        try:
            fh = open(name, encoding="utf-8", errors="replace")
        except OSError:
            continue
        with fh:
            for line in fh:
                if '"airing_fall"' not in line:
                    continue
                try:
                    r = json.loads(line)
                    f, ts = r["observer"]["airing_fall"], datetime.fromisoformat(str(r["ts"])).timestamp()
                    e = {"ts": ts, "last": ts, "fall": float(f["fall_k"]), "own": float(f["own_k"]), "slow": bool(f["slow"]),
                         "above": bool(f.get("above_model")), "airing": bool(r["observer"].get("airing"))}
                except (ValueError, KeyError, TypeError):
                    continue
                # a fall that is no airing is reported in every cycle; one after it that is an airing takes its place
                if out and ts - out[-1]["last"] <= AIRING_SAME_S and (out[-1]["slow"] or out[-1]["above"]) and not out[-1]["airing"]:
                    if e["slow"] or e["above"]:
                        out[-1]["last"] = ts
                        continue
                    out.pop()
                out.append(e)
    return [e for e in out if e["ts"] >= since]


def airing_results() -> Optional[Dict[str, Any]]:
    """Falls of the room that count as airing, and which of them were only its own slow cooling (0.123.0),
    also while switched off."""
    from . import location
    if float(config.TWO_NODE_AIRING_DROP_K or 0.0) <= 0.0:
        return {"text": t("Die Lüftungserkennung ist ausgeschaltet (two_node_airing_drop_k = 0)."), "columns": [], "rows": []}
    now = time.time()
    if now - float(_FALLS.get("at") or 0.0) > 600.0:
        path = os.path.join(str(config.DATA_DIR), "floortwin_log.jsonl")
        _FALLS.update(at=now, rows=_falls(path, now - RESET_DAYS * 86400.0))
    found = _FALLS["rows"]
    if not found:
        return {"text": t("Der Vergleich beginnt mit dem nächsten schnellen Abfall der Raumtemperatur."), "columns": [], "rows": []}
    fmt = "%d.%m. %H:%M" if current() == "de" else "%m-%d %H:%M"
    return {"text": t("In den letzten {d} Tagen fiel der Raum {n}-mal so schnell wie beim Lüften, {m}-mal davon war es nur langsames Abkühlen. Ob der Raum dabei wirklich gelüftet wurde, weißt nur du.",
                      d=RESET_DAYS, n=len(found), m=sum(e["slow"] for e in found)),
            "columns": [t("Zeit"), t("Abfall"), t("davon schon vorher im Gang"), t("mit dieser Funktion"), t("gewertet als")],
            "rows": [[datetime.fromtimestamp(e["ts"], location.tz()).strftime(fmt), f"{num(e['fall'], 2)} K", f"{num(e['own'], 2)} K",
                      t("Abkühlen") if e["slow"] else t("Lüften"), t("Lüften") if e["airing"] else t("Abkühlen")]
                     for e in reversed(found[-AIRING_ROWS:])]}


def above_model_results() -> Optional[Dict[str, Any]]:
    """Falls of the room that ended above the calculated room, also while switched off."""
    from . import location
    found = airing_results() and _FALLS.get("rows")
    if not found:
        return {"text": t("Der Vergleich beginnt mit dem nächsten schnellen Abfall der Raumtemperatur."), "columns": [], "rows": []}
    above = [e for e in found if e["above"]]
    fmt = "%d.%m. %H:%M" if current() == "de" else "%m-%d %H:%M"
    return {"text": t("In den letzten {d} Tagen fiel der Raum {n}-mal so schnell wie beim Lüften, {m}-mal davon blieb er wärmer als berechnet.",
                      d=RESET_DAYS, n=len(found), m=len(above)),
            "columns": [t("Zeit"), t("Abfall"), t("mit dieser Funktion"), t("gewertet als")] if above else [],
            "rows": [[datetime.fromtimestamp(e["ts"], location.tz()).strftime(fmt), f"{num(e['fall'], 2)} K", t("kein Lüften"),
                      t("Lüften") if e["airing"] else t("kein Lüften")] for e in reversed(above[-AIRING_ROWS:])]}


def floor_line_results() -> Optional[Dict[str, Any]]:
    """The learned smallest frequency over the outdoor temperature beside the set one, also while switched off."""
    from . import floorline, freqlimit, state
    pts = floorline.points()
    if not pts:
        return {"text": t("Noch zu wenige Messwerte: FloorTwin braucht für mindestens zwei Temperaturen je eine Stunde bei kleinster Frequenz."),
                "columns": [], "rows": []}
    fst = state.load().get("freqlimit") or {}
    low, cross = freqlimit.min_hz(), floorline.crossing(float(freqlimit.min_hz()))
    while len(pts) > 1 and pts[-1][1] == pts[-2][1]:                       # the flat end is one row
        pts.pop()
    text = t("Aus dem Verdichterprofil gelernt.")
    if cross is not None:
        text += " " + t("Ab {t} °C läuft die Wärmepumpe von selbst unter {hz} Hz, eingestellt sind {s} °C.", t=num(cross, 1), hz=low,
                        s=num(config.HP_FREQ_LIMIT_LOW_ZONE_ABOVE_C, 1))
    return {"text": text, "columns": [t("Außentemperatur"), t("bisher angenommen"), t("gelernt")],
            "rows": [[t("ab {t} °C", t=num(c, 0)) if c == pts[-1][0] else f"{num(c, 0)} °C", f"{num(freqlimit.set_floor_hz(c, fst), 0)} Hz", f"{num(hz, 0)} Hz"] for c, hz, _ in pts]}


AFTER_ROWS = 8                  # hot water charges shown on the page
AFTER_MAX_H = 3.0               # no heat for longer after a charge: the heat pump stayed off
PRECHARGE_ROWS = 8              # charges shown on the page
_CHARGES: Dict[str, Any] = {}


def _charges(path: str, since: float) -> List[Dict[str, Any]]:
    """Pre-charges of controller C in the cycle log (``C.dhw_precharge``), the last cycle of each."""
    out: List[Dict[str, Any]] = []
    for name in (path + ".1", path):
        try:
            fh = open(name, encoding="utf-8", errors="replace")
        except OSError:
            continue
        with fh:
            for line in fh:
                if '"dhw_precharge"' not in line:
                    continue
                try:
                    r = json.loads(line)
                    e = {"ts": datetime.fromisoformat(str(r["ts"])).timestamp(),
                         **{k: float(r["C"]["dhw_precharge"][k]) for k in ("last_kw", "steady_kw", "last_k", "steady_k")}}
                except (ValueError, KeyError, TypeError):
                    continue
                if out and e["ts"] - out[-1]["ts"] <= 3600.0:
                    out.pop()
                out.append(e)
    return [e for e in out if e["ts"] >= since]


def precharge_results() -> Optional[Dict[str, Any]]:
    """The screed's raise before hot water by the old and by the steady demand (0.130.0), also while switched off."""
    from . import location
    now = time.time()
    if now - float(_CHARGES.get("at") or 0.0) > 600.0:
        path = os.path.join(str(config.DATA_DIR), "floortwin_log.jsonl")
        _CHARGES.update(at=now, rows=_charges(path, now - RESET_DAYS * 86400.0))
    found = _CHARGES["rows"]
    if not found:
        return {"text": t("Der Vergleich beginnt mit dem nächsten Vorheizen von Regler C vor einer geplanten Warmwasserladung. Heizt der Speicherplan, gibt es keines."), "columns": [], "rows": []}
    fmt = "%d.%m. %H:%M" if current() == "de" else "%m-%d %H:%M"

    def cell(e: Dict[str, Any], key: str) -> str:
        return f"{num(e[key + '_k'], 2)} K ({num(e[key + '_kw'], 1)} kW)"

    return {"text": t("Die letzten Vorheizphasen von Regler C, jeweils kurz vor der Ladung. Verglichen wird, um wie viel der Estrich angehoben wird."),
            "columns": [t("Zeit"), t("bisher, Bedarf vor dem Vorheizen"), t("neu, aktueller Bedarf")],
            "rows": [[datetime.fromtimestamp(e["ts"], location.tz()).strftime(fmt), cell(e, "last"), cell(e, "steady")]
                     for e in reversed(found[-PRECHARGE_ROWS:])]}


DELAY_ROWS = 6                  # measured stops shown on the page


def delay_results() -> Optional[Dict[str, Any]]:
    """Learned warm-up and run-on (0.131.0), also while switched off."""
    from . import hpdelay, location, state
    if not config.HP_COMPRESSOR_FREQUENCY_ENTITY:
        return {"text": t("Dafür braucht FloorTwin den Sensor für die Verdichterfrequenz."), "columns": [], "rows": []}
    st = state.load().get("hp_delay") or {}
    warm, stops = st.get("warm") or [], [r for r in st.get("runon") or [] if r.get("min") is not None]
    if not warm and not stops:
        return {"text": t("Die Messung beginnt mit dem nächsten Start oder Stopp des Verdichters."), "columns": [], "rows": []}
    fmt = "%d.%m. %H:%M" if current() == "de" else "%m-%d %H:%M"
    text = t("Aufwärmen vor dem Start: {n} Starts gemessen, FloorTwin rechnet mit {m} min.", n=len(warm), m=num(hpdelay.warm_up_min(st), 0))
    return {"text": text + " " + t("Nachlauf nach dem Abschalten: {n} Stopps gemessen, die letzten stehen in der Tabelle.", n=len(stops)),
            "columns": [t("Zeit"), t("Nachlauf gemessen"), t("aus den Gradminuten berechnet")],
            "rows": [[datetime.fromtimestamp(float(r["at"]), location.tz()).strftime(fmt), f"{num(r['min'], 0)} min",
                      f"{num(r['calc'], 0)} min" if r.get("calc") else "–"] for r in reversed(stops[-DELAY_ROWS:])]}


_CALM: Dict[str, Any] = {}


def _calm_rows(path: str, since: float) -> List[Tuple[float, float, float, bool]]:
    """Cycles of controller C (``C.calm``): time, demand by the raw and by the filtered room, pause kept."""
    out = []
    for name in (path + ".1", path):
        try:
            fh = open(name, encoding="utf-8", errors="replace")
        except OSError:
            continue
        with fh:
            for line in fh:
                if '"calm"' not in line:
                    continue
                try:
                    r = json.loads(line)
                    at, v = datetime.fromisoformat(str(r["ts"])).timestamp(), r["C"]["calm"]
                    if r["C"].get("source") == "C" and at >= since:
                        out.append((at, float(v["raw_kw"]), float(v["calm_kw"]), bool(r["C"].get("pause_held_min"))))
                except (ValueError, KeyError, TypeError):
                    continue
    return out


def calm_results() -> Optional[Dict[str, Any]]:
    """Controller C's demand from cycle to cycle with the raw and with the filtered room (0.131.0), also while off."""
    now = time.time()
    if now - float(_CALM.get("at") or 0.0) > 600.0:
        path = os.path.join(str(config.DATA_DIR), "floortwin_log.jsonl")
        _CALM.update(at=now, rows=_calm_rows(path, now - RESET_DAYS * 86400.0))
    rows = _CALM["rows"]
    pairs = [(a, b) for a, b in zip(rows, rows[1:]) if 0.0 < b[0] - a[0] <= 1800.0]
    if len(pairs) < 6:
        return {"text": t("Der Vergleich beginnt nach einer Stunde, in der Regler C heizt. Heizt der Speicherplan, gibt es keinen."), "columns": [], "rows": []}

    def cells(k: int) -> List[str]:
        steps = [abs(b[k] - a[k]) for a, b in pairs]
        return [f"{num(sum(steps) / len(steps), 2)} kW", f"{num(max(steps), 2)} kW"]

    raw, calm = cells(1), cells(2)
    return {"text": t("Wie stark der Wärmebedarf von Regler C von einer Berechnung zur nächsten springt, aus {n} Berechnungen der letzten {d} Tage. Eine Pause gehalten wurde in {k} davon.",
                      n=len(pairs), d=RESET_DAYS, k=sum(1 for r in rows if r[3])),
            "columns": ["", t("Rohwert des Fühlers"), t("geglättet")],
            "rows": [[t("Änderung im Mittel"), raw[0], calm[0]], [t("größte Änderung"), raw[1], calm[1]]]}


GUARD_ROWS = 8                  # early comfort starts shown on the page


def guard_results() -> Optional[Dict[str, Any]]:
    """When the comfort start with the after-fall would have come (0.113.0), also while switched off."""
    from . import comfortguard, location, state
    st = state.load().get("comfort_start") or {}
    n = len(st.get("falls") or [])
    text = (t("Nach dem Verdichterstart fällt der Raum hier noch um bis zu {k} K, gelernt aus {n} Starts.",
              k=num(comfortguard.after_fall_k(st), 2), n=n) if n >= comfortguard.AFTER_STARTS else
            t("Es rechnet noch mit {k} K Nachfallen, denn gelernt wird erst ab {m} Starts (bisher {n}).",
              k=num(comfortguard.after_fall_k(st), 2), m=comfortguard.AFTER_STARTS, n=n))
    events = st.get("events") or []
    if not events:
        return {"text": text + " " + t("Bisher hätte es keinen früheren Start gegeben."), "columns": [], "rows": []}
    fmt = "%d.%m. %H:%M" if current() == "de" else "%m-%d %H:%M"

    def later(v: Optional[float], at: float) -> str:
        return t("gar nicht") if v is None else t("{n} min später", n=num((v - at) / 60.0, 0))

    rows = [[datetime.fromtimestamp(e["at"], location.tz()).strftime(fmt), f"{num(e['room'], 2)} °C", f"{num(e['low'], 2)} °C",
             f"{num(e['edge'], 2)} °C", later(e.get("usual_at"), e["at"]), later(e["run_at"], e["at"]),
             f"{num(e['min'], 2)} °C"] for e in reversed(events[-GUARD_ROWS:])]
    return {"text": text + " " + t("Zeitpunkte, zu denen der frühere Notstart auslöst. Solange die Funktion aus ist, bleibt es beim bisherigen."),
            "columns": [t("Zeit"), t("Raum"), t("erwarteter Tiefpunkt"), t("Bandgrenze"), t("bisheriger Notstart"),
                        t("Verdichter lief"), t("tiefster Raum")], "rows": rows}


def presence_results() -> Optional[Dict[str, Any]]:
    """What nobody at home costs and whether knowing it helps (0.114.0)."""
    from . import presence
    if not presence.configured():
        return None
    r = presence.record() or {}
    if r.get("status") != "ok":
        text = t("Die Aufzeichnung läuft. FloorTwin prüft jede Nacht, ob die Daten reichen: mindestens {d} Tage und {n} Abwesenheiten von je {h} Stunden oder länger.",
                 d=int(presence.MIN_DAYS), n=presence.MIN_ABSENCES, h=int(presence.MIN_ABSENCE_H))
        if r.get("days") is not None:
            text += " " + t("Bisher sind es {d} Tage und {n} Abwesenheiten.", d=num(r["days"], 0), n=r["absences"])
        return {"text": text, "columns": [], "rows": []}
    if r["used"]:
        text = t("FloorTwin nutzt das Signal, weil die Vorhersage bei leerem Haus damit nachweislich besser ist.")
    elif r["why"] == "implausible":
        text = t("FloorTwin nutzt das Signal nicht, weil die gelernte Wärme nicht plausibel ist. Es prüft jede Nacht neu.")
    elif r["why"] == "noise":
        text = t("FloorTwin nutzt das Signal noch nicht: Der Vorteil ist noch nicht sicher genug. Es prüft jede Nacht neu.")
    else:
        text = t("FloorTwin nutzt das Signal nicht: Die Vorhersage wird damit nicht besser. Es prüft jede Nacht neu.")
    rows = [[t("Fehlende Wärme bei leerem Haus"), "–", f"{num(r['kw'], 2)} kW"]]
    rows += [[name] + ["–" if v is None else f"{num(v, 3)} K" for v in r[k]]
             for name, k in ((t("Fehler nach 8 h, wenn beim Start niemand da ist"), "mae_8h"),
                             (t("Fehler nach 8 h, alle Vorhersagen"), "all_8h"),
                             (t("Fehler der Raumtemperatur nach 24 h"), "mae_24h"))]
    return {"text": text + " " + t("Bisher sind es {d} Tage und {n} Abwesenheiten.", d=num(r["days"], 0), n=r["absences"]),
            "columns": ["", t("ohne Signal"), t("mit Signal")], "rows": rows}


def window_results() -> Optional[Dict[str, Any]]:
    """Heating windows with the usual limit and with the calm control (0.115.0), also while switched off."""
    from . import heatwindow, state
    if not heatwindow.measured():
        return {"text": t("Dafür braucht FloorTwin die Sensoren für die Verdichterfrequenz und die thermische Leistung."), "columns": [], "rows": []}
    rows = [w for w in heatwindow.windows(state.load().get("freqlimit") or {}) if w.get("full")]
    if not rows:
        return {"text": t("Der Vergleich beginnt mit dem ersten Heizfenster zwischen zwei Abtauungen."), "columns": [], "rows": []}
    both = [[w for w in rows if bool(w.get("used")) is u] for u in (False, True)]

    def per_hour(ws: List[Dict[str, Any]], key: str) -> str:
        hours = sum(float(w["minutes"]) for w in ws) / 60.0
        return "–" if hours <= 0 else num(sum(int(w.get(key) or 0) for w in ws) / hours, 1)

    def mean(ws: List[Dict[str, Any]], f: Callable[[Dict[str, Any]], Optional[float]], digits: int, unit: str) -> str:
        v = [x for x in (f(w) for w in ws) if x is not None]
        return "–" if not v else f"{num(sum(v) / len(v), digits)} {unit}"

    def off_length(w: Dict[str, Any]) -> Optional[float]:
        return None if w.get("expected_min") is None else abs(float(w["expected_min"]) - float(w["minutes"]))

    return {"text": t("Bisher {n} Heizfenster gelernt. Kommt eine ähnliche Situation wieder, startet FloorTwin gleich mit der passenden Frequenz. Der Übertrag aus dem Fenster davor zählt beim Lernen nicht mit.", n=len(rows)),
            "columns": ["", t("bisherige Regelung"), t("ruhige Regelung")],
            "rows": [[t("Heizfenster")] + [str(len(ws)) for ws in both],
                     [t("Änderungen der Frequenzgrenze je Heizstunde")] + [per_hour(ws, "changes") for ws in both],
                     [t("Änderungen des Vorlauf-Sollwerts je Heizstunde")] + [per_hour(ws, "sp_changes") for ws in both],
                     [t("Wärme neben dem Plan am Fensterende")] + [mean(ws, lambda w: abs(float(w["miss_kwh"])), 2, "kWh") for ws in both],
                     [t("Fehler der erwarteten Fensterdauer")] + [mean(ws, off_length, 0, "min") for ws in both]]}


def carry_results() -> Optional[Dict[str, Any]]:
    """Missing heat at the end of a heating window and what the next one took over (0.143.0), also while switched off."""
    from . import heatwindow, state
    if not heatwindow.measured():
        return {"text": t("Dafür braucht FloorTwin die Sensoren für die Verdichterfrequenz und die thermische Leistung."), "columns": [], "rows": []}
    rows = [w for w in heatwindow.windows(state.load().get("freqlimit") or {}) if w.get("passed_kwh") is not None and float(w["miss_kwh"]) > 0.0]
    if not rows:
        return {"text": t("Der Vergleich beginnt mit dem ersten Heizfenster, dem am Ende Wärme fehlt."), "columns": [], "rows": []}
    both = [[w for w in rows if bool(w.get("carry_all")) is u] for u in (False, True)]

    def total(ws: List[Dict[str, Any]], f: Callable[[Dict[str, Any]], float]) -> str:
        return "–" if not ws else f"{num(sum(f(w) for w in ws) / len(ws), 2)} kWh"

    return {"text": t("Heizfenster, denen am Ende mit der Abtauung Wärme fehlte, bisher {n}.", n=len(rows)),
            "columns": ["", t("bisher, einmal und höchstens 1 kWh"), t("neu, alles")],
            "rows": [[t("Heizfenster")] + [str(len(ws)) for ws in both],
                     [t("Fehlende Wärme je Fenster")] + [total(ws, lambda w: float(w["miss_kwh"])) for ws in both],
                     [t("davon ins nächste Fenster übernommen")] + [total(ws, lambda w: max(0.0, float(w["passed_kwh"]))) for ws in both]]}


def adapt_results() -> Optional[Dict[str, Any]]:
    """Rest at the end of the heating windows with and without the adaptive length (0.144.0), and what was learned."""
    import time
    from . import heatwindow, state
    if not heatwindow.measured():
        return {"text": t("Dafür braucht FloorTwin die Sensoren für die Verdichterfrequenz und die thermische Leistung."), "columns": [], "rows": []}
    fst = state.load().get("freqlimit") or {}
    rows = [w for w in heatwindow.windows(fst) if w.get("ended_by") == "defrost"]
    if not rows:
        return {"text": t("Der Vergleich beginnt mit dem ersten Heizfenster, das mit einer Abtauung endet."), "columns": [], "rows": []}
    both = [[w for w in rows if bool(w.get("adapt")) is u] for u in (False, True)]

    def rest(ws: List[Dict[str, Any]]) -> str:
        return "–" if not ws else f"{num(sum(abs(float(w['miss_kwh'])) for w in ws) / len(ws), 2)} kWh"

    def near(ws: List[Dict[str, Any]]) -> str:
        return "–" if not ws else f"{num(100.0 * sum(abs(float(w['miss_kwh'])) <= 0.25 for w in ws) / len(ws), 0)} %"

    now, temp = time.time(), float(rows[-1]["temp"])
    share = {k: num(100.0 * heatwindow.length_factor(fst, now, temp, k)["start"], 0) for k in ("dhw", "pause")}
    trend = num(100.0 * heatwindow.length_factor(fst, now, temp, "defrost")["trend"], 0)
    return {"text": t("Gelernte Dauer gegenüber einem gewöhnlichen Fenster: nach Warmwasser {a} %, nach einer Pause {b} %, nach den letzten Fenstern {c} %.",
                      a=share["dhw"], b=share["pause"], c=trend),
            "columns": ["", t("bisher"), t("neu, lernt mit")],
            "rows": [[t("Heizfenster")] + [str(len(ws)) for ws in both],
                     [t("Rest am Fensterende im Mittel")] + [rest(ws) for ws in both],
                     [t("Fenster mit höchstens 0,25 kWh Rest")] + [near(ws) for ws in both]]}


def correction_results() -> Optional[Dict[str, Any]]:
    """The error left by the correction per temperature and per frequency (0.118.0), also while switched off."""
    from . import heatcorr, state
    fst = state.load().get("freqlimit") or {}
    rows = [(name, heatcorr.left(fst, "bin", key), heatcorr.left(fst, "hz", key)) for key, name in heatcorr.ranges()]
    n = sum(int(b["n"]) for _, b, _h in rows if b)
    if not n:
        return {"text": t("Der Vergleich beginnt mit dem ersten Abgleich: 5 ruhige Minuten bei laufendem Verdichter."), "columns": [], "rows": []}

    def cell(r: Optional[Dict[str, float]]) -> str:
        return "–" if not r else t("{a} kW (im Mittel {m})", a=num(r["abs"], 2), m=("+" if r["mean"] >= 0.005 else "") + num(r["mean"], 2))
    return {"text": t("Fehler, der nach der Korrektur bleibt, aus bisher {n} Abgleichen; neuere zählen mehr. Plus heißt: Die Wärmepumpe liefert mehr als erwartet.", n=n),
            "columns": ["", t("bisher, je Temperatur"), t("neu, auch je Frequenz")],
            "rows": [[name, cell(b), cell(h)] for name, b, h in rows if b or h]}


def ctune_results() -> Optional[Dict[str, Any]]:
    """The last weekly tuning of controller C (0.124.0), also while switched off."""
    from . import ctune
    r = ctune.record()
    if r is None:
        return {"text": t("Die erste Auswertung beginnt mit dem nächsten Regelzyklus und dauert einige Minuten."), "columns": [], "rows": []} \
            if config.CASCADE_AUTOTUNE and config.TWO_NODE_FIT_ENABLED else None
    if r.get("status") != "ok":
        return {"text": t("Noch zu wenige Messwerte: FloorTwin braucht mindestens {n} Tage Heizbetrieb.", n=ctune.MIN_DAYS),
                "columns": [], "rows": []}
    now, best, why = r["current"], r["best"], r["why"]
    share = num(100.0 * float(r["gain_share"]), 0)
    if why == "ok" and config.CASCADE_AUTOTUNE:
        text = t("FloorTwin hat neue Werte übernommen: An Tagen, die beim Auswählen nicht mitzählten, regelten sie {p} % besser.", p=share)
    elif why == "ok":
        text = t("Vorschlag: neue Werte. An Tagen, die beim Auswählen nicht mitzählten, regelten sie {p} % besser. Eingeschaltet nutzt FloorTwin sie.", p=share)
    elif why == "noise":
        text = t("Die Werte bleiben: Andere Werte könnten besser sein, der Vorteil ist aber noch nicht sicher genug.")
    else:
        text = t("Die Werte bleiben: Keine andere Kombination regelt dieses Haus deutlich besser.")
    text += " " + t("Nachgespielt mit {n} Heiztagen, FloorTwin prüft jede Woche neu.", n=r["days"])
    if ctune.tuned(r) is None and r.get("options") != [round(v, 4) for v in ctune.options()]:
        text += " " + t("Die Einstellungen von Regler C sind inzwischen geändert, ein neues Ergebnis folgt eingeschaltet in einigen Minuten, sonst nach der nächsten Nacht.")

    return _gains_table(text, now, best)


def cop_results() -> Optional[Dict[str, Any]]:
    """The last tuning of controller C with the electricity counted (``cascade_cop``), also while switched off."""
    from . import ctune
    rec = ctune.record() or {}
    r = rec.get("cop")
    if rec.get("status") == "few_data" and not r:
        return {"text": t("Noch zu wenige Messwerte: FloorTwin braucht mindestens {n} Tage Heizbetrieb.", n=ctune.MIN_DAYS), "columns": [], "rows": []}
    if not r:
        return {"text": t("Noch keine Auswertung. Sie beginnt eingeschaltet mit dem nächsten Regelzyklus, sonst in der Nacht. FloorTwin braucht dafür den gelernten COP je Frequenz."),
                "columns": [], "rows": []}
    now, best, why = r["current"], r["best"], r["why"]
    if why == "ok":
        text = (t("FloorTwin hat neue Werte übernommen:") if config.CASCADE_COP else t("Vorschlag, den FloorTwin eingeschaltet nutzt:")) + " " + \
            t("{p} % weniger Strom, mittlerer Abstand zum Soll {b} statt {a} K.", p=num(100.0 * (1.0 - best["el_kwh"] / max(1e-6, now["el_kwh"])), 1),
              a=num(now["off_k"], 2), b=num(best["off_k"], 2))
    elif why == "noise":
        text = t("Die Werte bleiben: Andere Werte könnten besser sein, der Vorteil ist aber noch nicht sicher genug.")
    else:
        text = t("Die Werte bleiben: Keine andere Kombination regelt dieses Haus deutlich besser.")
    return _gains_table(text + " " + t("Nachgespielt mit {n} Heiztagen, FloorTwin prüft jede Woche neu.", n=rec.get("days") or "–"), now, best)


def _gains_table(text: str, now: Dict[str, Any], best: Dict[str, Any]) -> Dict[str, Any]:
    """Two combinations of controller C's values side by side."""
    def row(name: str, f: Callable[[Dict[str, Any]], str]) -> List[str]:
        return [name, f(now), f(best)]

    power = [row(t("Strom am Tag"), lambda x: f"{num(x['el_kwh'], 1)} kWh")] if "el_kwh" in now else []
    return {"text": text, "columns": ["", t("bisherige Werte"), t("beste Kombination")], "rows": power + [
        row(t("Verstärkung"), lambda x: num(x["values"][0], 1)),
        row(t("Nachstellzeit"), lambda x: f"{num(x['values'][1], 0)} h" if x["values"][1] else t("aus")),
        row(t("Estrichzeit"), lambda x: f"{num(x['values'][2], 1)} h"),
        row(t("Mittlerer Abstand zum Soll"), lambda x: f"{num(x['off_k'], 2)} K"),
        row(t("Starts am Tag"), lambda x: num(x["starts"], 1)),
        row(t("Bewegung des Vorlaufs am Tag"), lambda x: f"{num(x['move_k'], 0)} K")]}


def balance_compare_results() -> Optional[Dict[str, Any]]:
    """Expected and measured effect of every valve change (0.128.0), also while switched off."""
    from . import balance_compare, balance_job
    data = balance_job.load()
    if balance_job.setup_of(data) is None:
        return {"text": t("Trage zuerst deine Räume und Heizkreise ein: Diagnose → Heizkreise."), "columns": [], "rows": []}
    found = balance_compare.comparisons(data)
    if not found:
        return {"text": t("Der Vergleich beginnt, sobald du nach dem Verstellen der Ventile eine neue Ablesung einträgst."), "columns": [], "rows": []}
    rows = []
    for c in found:
        r = c.get("rms") if c["enough"] else None
        rows.append([f"{c['base']} → {c['revision']}", f"{c['nights_before']} / {c['nights_after']}"]
                    + ([f"{num(r[k], 2)} K" for k in ("before", "expected", "after")] if r else ["–"] * 3))
    return {"text": t("Mittlere Abweichung der Räume voneinander, vor und nach jeder Verstellung. Nötig sind je {n} Nächte. Einzelheiten stehen eingeschaltet unter Diagnose → Heizkreise.",
                      n=balance_compare.MIN_NIGHTS),
            "columns": [t("Ventilstand"), t("Nächte"), t("vorher"), t("erwartet"), t("gemessen")], "rows": rows}


_AFTER: Dict[str, Any] = {}


def _after_rows(path: str, since: float) -> List[Dict[str, Any]]:
    """Hot water charges with controller C in the cycle log: its demand before and after, and how long the floor waited."""
    out: List[Dict[str, Any]] = []
    charging = False
    for name in (path + ".1", path):
        try:
            fh = open(name, encoding="utf-8", errors="replace")
        except OSError:
            continue
        with fh:
            for line in fh:
                if '"blocking_setpoint"' not in line and (not out or "wait_min" in out[-1]):
                    charging = False
                    continue
                try:
                    r = json.loads(line)
                    at, bs = datetime.fromisoformat(str(r["ts"])).timestamp(), r.get("blocking_setpoint") or {}
                    if "ahead_kw" in bs:
                        if not charging:
                            out.append({"start": at})
                        out[-1].update(end=at, last=float(bs["last_kw"]), ahead=float(bs["ahead_kw"]))
                        charging = True
                        continue
                    if not out or "wait_min" in out[-1]:
                        continue
                    charging = False
                    heat = ((r.get("C") or {}).get("hp") or {}).get("delivered_kw")
                    if at - out[-1]["end"] > AFTER_MAX_H * 3600.0:
                        out[-1]["wait_min"] = None                          # no heat for hours: it was not wanted
                    elif heat is not None and float(heat) >= 0.3:
                        # the row holds the mean since the cycle before; the first one after the charge is "at once"
                        out[-1]["wait_min"] = max(0.0, (at - out[-1]["end"]) / 60.0 - 2.0 * float(config.CYCLE_INTERVAL_MINUTES))
                except (ValueError, KeyError, TypeError):
                    continue
    return [e for e in out if e["start"] >= since]


def after_dhw_results() -> Optional[Dict[str, Any]]:
    """Controller C's demand before and at the end of each charge (0.132.0), also while switched off."""
    from . import location
    if not config.HP_START_ESTIMATE_ENTITY:
        return {"text": t("Dafür braucht FloorTwin den Sensor mit den Gradminuten der Wärmepumpe (hp_start_estimate_entity)."), "columns": [], "rows": []}
    now = time.time()
    if now - float(_AFTER.get("at") or 0.0) > 600.0:
        path = os.path.join(str(config.DATA_DIR), "floortwin_log.jsonl")
        _AFTER.update(at=now, rows=_after_rows(path, now - RESET_DAYS * 86400.0))
    found = _AFTER["rows"]
    if not found:
        return {"text": t("Der Vergleich beginnt mit der nächsten Warmwasserladung, während Regler C heizt. Heizt der Speicherplan, gibt es keinen."), "columns": [], "rows": []}
    fmt = "%d.%m. %H:%M" if current() == "de" else "%m-%d %H:%M"

    def wait(e: Dict[str, Any]) -> str:
        if "wait_min" not in e:
            return "–"
        if e["wait_min"] is None:
            return t("blieb aus")
        return t("keine") if e["wait_min"] < 5.0 else t("etwa {n} min", n=num(e["wait_min"], 0))

    return {"text": t("Die letzten Warmwasserladungen mit Regler C. Bisher zählt der Bedarf davor, eingeschaltet der Bedarf danach."),
            "columns": [t("Zeit"), t("Bedarf davor"), t("Bedarf danach"), t("Pause bis zur Wärme")],
            "rows": [[datetime.fromtimestamp(e["start"], location.tz()).strftime(fmt), f"{num(e['last'], 1)} kW", f"{num(e['ahead'], 1)} kW", wait(e)]
                     for e in reversed(found[-AFTER_ROWS:])]}


_COURSE: Dict[str, Any] = {}
COLD_K = 0.1


def _course_rows(path: str, since: float) -> Dict[str, Any]:
    """Controller C's demand both ways, and hours and cold hours by who heated and whether the function was on."""
    kw: Dict[str, List[float]] = {"mean_kw": [], "kw": []}
    who: Dict[Tuple[str, bool], Dict[str, float]] = {}
    last: Optional[float] = None
    for name in (path + ".1", path):
        try:
            fh = open(name, encoding="utf-8", errors="replace")
        except OSError:
            continue
        with fh:
            for line in fh:
                if '"course"' not in line:
                    continue
                try:
                    r = json.loads(line)
                    at, c = datetime.fromisoformat(str(r["ts"])).timestamp(), r["C"]
                    course, error = c["course"], float(c["error"])
                except (ValueError, KeyError, TypeError):
                    continue
                hours = min(0.5, max(0.0, (at - last) / 3600.0)) if last is not None else 0.0
                last = at
                if at < since:
                    continue
                if course.get("kw") is not None and course.get("mean_kw") is not None and c.get("source") != "storage":
                    for k in kw:
                        kw[k].append(float(course[k]))
                e = who.setdefault(("storage" if c.get("source") == "storage" else "C", bool(course.get("used"))),
                                   {"hours": 0.0, "cold_h": 0.0, "coldest": 0.0})
                e["hours"] += hours
                e["cold_h"] += hours if error > COLD_K else 0.0
                e["coldest"] = max(e["coldest"], error)
    return {"kw": kw, "who": who}


def course_results() -> Optional[Dict[str, Any]]:
    """The even heat against the average, and the room with both, by who heated (0.141.0)."""
    now = time.time()
    if now - float(_COURSE.get("at") or 0.0) > 600.0:
        path = os.path.join(str(config.DATA_DIR), "floortwin_log.jsonl")
        _COURSE.update(at=now, found=_course_rows(path, now - RESET_DAYS * 86400.0))
    found = _COURSE["found"]
    if not found["who"]:
        return {"text": t("Der Vergleich beginnt mit der nächsten Berechnung."), "columns": [], "rows": []}
    names = {"C": t("Regler C"), "storage": t("Speicherplan")}
    rows = [[names[w], t("an") if on else t("aus"), f"{num(e['hours'], 0)} h", f"{num(e['cold_h'], 1)} h", f"−{num(e['coldest'], 2)} K"]
            for (w, on), e in sorted(found["who"].items())]
    out: Dict[str, Any] = {"text": t("Die letzten 14 Tage, getrennt danach, wer geheizt hat und ob die Funktion an war. Zu kalt heißt: mehr als 0,1 K unter dem Sollwert."),
                           "columns": [t("Regelung"), t("Funktion"), t("Dauer"), t("davon zu kalt"), t("kältester Wert")], "rows": rows}
    a, b = found["kw"]["mean_kw"], found["kw"]["kw"]
    if len(a) >= 6:
        def row(name: str, f: Callable[[List[float]], float], unit: str) -> List[str]:
            return [name, f"{num(f(a), 1)} {unit}", f"{num(f(b), 1)} {unit}"]
        out["more"] = [{"title": t("Wärmebedarf von Regler C"), "text": t("Beide Rechenwege aus denselben Messwerten, in jeder Berechnung nebeneinander."),
                        "columns": ["", t("bisher, Mittelwert"), t("neu, Verlauf")],
                        "rows": [row(t("im Mittel"), lambda v: sum(v) / len(v), "kW"), row(t("höchster Wert"), max, "kW"),
                                 row(t("Zeit ohne Bedarf"), lambda v: 100.0 * sum(1 for x in v if x <= 0.05) / len(v), "%")]}]
    return out


_GAINS: Dict[str, Any] = {}


def _gains_rows(path: str, since: float) -> Dict[Tuple[str, bool], Dict[str, float]]:
    """Hours and cold hours while and after fire or sun, by who heated and whether the function was on (0.145.0)."""
    who: Dict[Tuple[str, bool], Dict[str, float]] = {}
    last: Optional[float] = None
    for name in (path + ".1", path):
        try:
            fh = open(name, encoding="utf-8", errors="replace")
        except OSError:
            continue
        with fh:
            for line in fh:
                if '"after_gains"' not in line:
                    continue
                try:
                    r = json.loads(line)
                    at, c = datetime.fromisoformat(str(r["ts"])).timestamp(), r["C"]
                    g, error = c["after_gains"], float(c["error"])
                except (ValueError, KeyError, TypeError):
                    continue
                hours = min(0.5, max(0.0, (at - last) / 3600.0)) if last is not None else 0.0
                last = at
                if at < since or not g.get("why"):
                    continue
                e = who.setdefault(("storage" if c.get("source") == "storage" else "C", bool(g.get("used"))),
                                   {"hours": 0.0, "cold_h": 0.0, "coldest": 0.0, "cut": 0.0})
                e["hours"] += hours
                e["cold_h"] += hours if error > COLD_K else 0.0
                e["coldest"] = max(e["coldest"], error)
                e["cut"] += 1.0 if c.get("pause_cut") else 0.0
    return who


def after_gains_results() -> Optional[Dict[str, Any]]:
    """The room while and after fire or sun, with and without the function (0.145.0), also while off."""
    now = time.time()
    if now - float(_GAINS.get("at") or 0.0) > 600.0:
        path = os.path.join(str(config.DATA_DIR), "floortwin_log.jsonl")
        _GAINS.update(at=now, who=_gains_rows(path, now - RESET_DAYS * 86400.0))
    who = _GAINS["who"]
    if not who:
        return {"text": t("Der Vergleich beginnt mit dem nächsten Feuer oder dem nächsten sonnigen Tag."), "columns": [], "rows": []}
    names = {"C": t("Regler C"), "storage": t("Speicherplan")}
    return {"text": t("Nur die Zeit mit Kamin oder Sonne und 12 Stunden danach, aus den letzten 14 Tagen. Zu kalt heißt: mehr als 0,1 K unter dem Sollwert. Beim Speicherplan ändert die Funktion nichts, er steht hier zum Vergleich."),
            "columns": [t("Regelung"), t("Funktion"), t("Dauer"), t("davon zu kalt"), t("kältester Wert"), t("Pausen früher beendet")],
            "rows": [[names[w], t("an") if on else t("aus"), f"{num(e['hours'], 0)} h", f"{num(e['cold_h'], 1)} h", f"−{num(e['coldest'], 2)} K", num(e["cut"], 0)]
                     for (w, on), e in sorted(who.items())]}


def snow_results() -> Optional[Dict[str, Any]]:
    """Snow on the modules now and the last times (0.141.0)."""
    from . import location, snowpv
    from .web import data
    if not config.PV_POWER_ENTITY:
        return {"text": t("Dafür braucht FloorTwin den Sensor für die PV-Leistung (pv_power_entity)."), "columns": [], "rows": []}
    if not snowpv.enabled():
        return None
    s = (data.last_cycle() or {}).get("snow_pv")
    if not s:
        return {"text": t("Die Auswertung beginnt mit der nächsten Berechnung."), "columns": [], "rows": []}
    ahead = [h for h, v in enumerate(s.get("hours") or []) if v]
    text = t("Auf den Modulen liegt nach der Rechnung Schnee.") if s.get("covered") else \
        t("In {n} Stunden kommt nach der Vorhersage Schnee auf die Module.", n=ahead[0]) if ahead else t("Auf den Modulen liegt kein Schnee, und für die nächsten 24 Stunden ist keiner vorhergesagt.")
    source = {"radiation": N_("aus der gemessenen Strahlung"), "forecast": N_("aus der PV-Prognose")}.get(str(s.get("source")))
    rows = [[t("Ohne Schnee möglich"), "–" if s.get("possible_kw") is None else f"{num(s['possible_kw'], 2)} kW" + (f" ({t(source)})" if source else "")],
            [t("Stunden mit Schnee in den nächsten 24 Stunden"), str(len(ahead))],
            [t("Anteil des Stroms, der dann noch kommt"), f"{num(100.0 * float(s.get('share') or 0.0), 0)} %"]]
    out: Dict[str, Any] = {"text": text, "columns": [t("Jetzt"), ""], "rows": rows}
    fmt = "%d.%m. %H:%M" if current() == "de" else "%m-%d %H:%M"
    past = snowpv.periods()[:AFTER_ROWS]
    if past:
        out["more"] = [{"title": t("Zeiten mit Schnee auf den Modulen"), "text": t("Aus diesen Zeiten lernt FloorTwin bei Tageslicht nichts über Sonne und PV."),
                        "columns": [t("von"), t("bis")], "rows": [[x.astimezone(location.tz()).strftime(fmt) for x in q] for q in past]}]
    return out


def standstill_results() -> Optional[Dict[str, Any]]:
    """Since when every room sensor has had its value and from when on it counts as standing still (0.134.0), also while
    switched off."""
    from . import location, standstill
    from .web import live
    found = standstill.view(live.states())
    if not found["sensors"]:
        return {"text": t("Dafür braucht FloorTwin einen Raumfühler."), "columns": [], "rows": []}

    def span(h: Optional[float]) -> str:
        return "–" if h is None else t("{n} min", n=num(60.0 * h, 0)) if h < 1.0 else t("{n} h", n=num(h, 1))

    def name(room: str) -> str:
        return room or t("Raumtemperatur")

    def at(ts: Optional[float]) -> str:
        return t("noch nicht") if ts is None else datetime.fromtimestamp(ts, location.tz()).strftime("%d.%m. %H:%M" if current() == "de" else "%m-%d %H:%M")

    out: Dict[str, Any] = {
        "text": t("Stand jetzt. Steht ein Fühler länger still als in der letzten Spalte, zählt er eingeschaltet nicht mehr mit."),
        "columns": [t("Fühler"), t("ohne neuen Wert seit"), t("längster Stillstand in 7 Tagen"), t("steht still ab")],
        "rows": [[name(s["room"]), span(s["hours"]) + (" ⚠" if s["still"] else ""), span(s["longest_h"]), span(s["limit_h"])] for s in found["sensors"]]}
    if found["periods"]:
        out["more"] = [{"title": t("Erkannte Stillstände"), "text": t("Auch aus der Zeit, in der die Funktion ausgeschaltet war."),
                        "columns": [t("Fühler"), t("letzter Wert"), t("neuer Wert"), t("Dauer")],
                        "rows": [[name(p["room"]), at(p["since"]), at(p["until"]), span(p["hours"])] for p in found["periods"][:STILL_ROWS]]}]
    return out


def hvac_results() -> Optional[Dict[str, Any]]:
    """Limits and demand of now with the numbers behind them, and the last changes (0.138.0), also while switched off."""
    from . import hvacdemand, location
    from .web import data
    res = hvacdemand.view(data.last_cycle())
    if not res:
        return None
    if res.get("demand") is None:
        why = {"target": N_("Dafür braucht FloorTwin die Soll-Raumtemperatur."),
               "outdoor": N_("Dafür braucht FloorTwin eine Wetterprognose oder 20 Stunden Messwerte der Außentemperatur."),
               "sun": N_("Dafür braucht FloorTwin eine PV-Prognose oder 20 Stunden Messwerte der PV-Leistung.")}
        return {"text": t(why.get(str(res.get("missing")), why["outdoor"])), "columns": [], "rows": []}
    names = {"heat": N_("heat: heizen"), "neutral": N_("neutral: weder heizen noch kühlen"), "cool": N_("cool: kühlen")}

    def val(v: Any, unit: str) -> str:
        return "–" if v is None else f"{num(v, 1)} {unit}"

    def at(ts: float) -> str:
        return datetime.fromtimestamp(ts, location.tz()).strftime("%d.%m. %H:%M" if current() == "de" else "%m-%d %H:%M")

    out: Dict[str, Any] = {
        "text": t("Jetzt: {d} (seit {s}). Heizgrenze {h}, Kühlstart {c}, Außentemperatur im Mittel {o}.", d=t(names[res["demand"]]),
                  s=at(res["since"]), h=val(res["heating_limit"], "°C"), c=val(res["cooling_start"], "°C"), o=val(res["outdoor_mean"], "°C")),
        "columns": [t("Mittel aus"), t("Außentemperatur"), t("Sonne und andere Wärme")],
        "rows": [[t("den letzten 24 Stunden"), val(res.get("outdoor_last_24h"), "°C"), val(res.get("gains_last_24h_kw"), "kW")],
                 [t("den nächsten 24 Stunden"), val(res.get("outdoor_next_24h"), "°C"), val(res.get("gains_next_24h_kw"), "kW")],
                 [t("unerklärter Wärme mehrerer Tage"), "–", val(res.get("unexplained_kw"), "kW")],
                 [t("Zusammen"), val(res["outdoor_mean"], "°C"), val(res["gains_kw"], "kW")]]}
    past = hvacdemand.changes(res)
    if past:
        out["more"] = [{"title": t("Letzte Wechsel"), "text": t("Auch aus der Zeit, in der die Funktion ausgeschaltet war."),
                        "columns": [t("Zeit"), t("Bereich"), t("Außentemperatur im Mittel"), t("Heizgrenze"), t("Kühlstart")],
                        "rows": [[at(c["t"]), t(names.get(str(c.get("to")), str(c.get("to")))), val(c.get("outdoor"), "°C"),
                                  val(c.get("limit"), "°C"), val(c.get("start"), "°C")] for c in past]}]
    return out


def _c(v: Any, digits: int = 1, unit: str = "°C") -> str:
    return "–" if v is None else f"{num(v, digits)} {unit}"


def _clock(ts: float, day: bool = True) -> str:
    from . import location
    form = ("%d.%m. " if current() == "de" else "%m-%d ") if day else ""
    return datetime.fromtimestamp(ts, location.tz()).strftime(form + "%H:%M")


_COOL_ENDS = {"supply_limit": N_("der Vorlauf erreicht die Untergrenze"), "cool_enough": N_("die Vorhersage braucht keine Kühlung mehr"),
              "lowest_room": N_("der Raum wird sonst zu kühl"), "outdoor": N_("draußen ist es zu kalt für die Wärmepumpe"),
              "battery": N_("der Akku ist leer"), "plan": N_("nach Plan"), "heat_pump": N_("die Wärmepumpe hat selbst aufgehört"),
              "no_start": N_("der Verdichter ist nicht gestartet"), "no_plan": N_("kein Plan, ein Messwert fehlt"),
              "outside_hours": N_("außerhalb der aktiven Zeiten"), "switched_off": N_("Regler ausgeschaltet"),
              "mode_off": N_("kein Kühlbetrieb mehr")}


def cooling_plan_results() -> Optional[Dict[str, Any]]:
    """The cooling plan of now (0.139.0)."""
    from .web import data
    row = data.last_cycle() or {}
    c = row.get("cooling_plan")
    if not c or not config.COOLING_PLAN_ENABLED and not config.COOLING_CONTROL_ENABLED or "t" not in c:
        return None
    gone = {"room": N_("Die Raumtemperatur fehlt."), "target": N_("Die Soll-Raumtemperatur fehlt."),
            "outdoor": N_("Die Außentemperatur fehlt."), "dew_point": N_("Der Taupunkt fehlt seit mehr als 3 Stunden."),
            "model": N_("Das Hausmodell ist noch nicht bereit.")}
    if c.get("missing"):
        return {"text": t("Kein Plan: {w}", w=t(gone.get(c["missing"], c["missing"]))), "columns": [], "rows": []}
    now, start = float(c["t"]), c.get("start_in_h")
    if c["action"] == "none":
        text = t("Es muss nicht gekühlt werden. Der Raum bleibt ohne Kühlung bis {p}.", p=_c(c["peak_passive"]))
    elif c.get("cold_outside"):
        text = t("Der Raum wird ohne Kühlung bis {p} warm. Ein Start ist noch nicht möglich: Draußen ist es der Wärmepumpe zu kalt.", p=_c(c["peak_passive"]))
    elif c.get("blocked"):
        text = t("Der Raum wird ohne Kühlung bis {p} warm. Ein Start ist noch nicht möglich: Der Estrich ist zu kalt oder der Akku zu leer.", p=_c(c["peak_passive"]))
    elif start is None:
        text = t("Die Wärmepumpe kühlt.")
    else:
        end = _clock(now + 3600.0 * (start + float(c["run_h"])))
        text = (t("Jetzt kühlen, voraussichtlich bis {e}.", e=end) if c["action"] in ("start", "run") else
                t("Jetzt aufhören: {w}.", w=t(_COOL_ENDS.get(str(c.get("ends_by")), "nach Plan"))) if c["action"] == "stop" else
                t("Bester Start: {s}, voraussichtlich bis {e}.", s=_clock(now + 3600.0 * start), e=end))
    def begin(hours: Any, soc: Any) -> str:
        return "–" if hours is None else _clock(now + 3600.0 * float(hours)) + ("" if soc is None else ", " + t("Akku {n} %", n=num(soc, 0)))

    rows = [[t("Frühester möglicher Start"), begin(c.get("earliest_in_h"), c.get("soc_earliest"))], [t("Bester Start"), begin(start, c.get("soc_start"))]] \
        if c["action"] in ("wait", "start") and start is not None else []
    if c.get("airing"):
        text += " " + t("Es wird gerade gelüftet, der Plan rechnet mit der Raumtemperatur des Modells weiter.")
    rows += [[t("Wärmster Wert ohne Kühlung"), _c(c.get("peak_passive"))], [t("Wärmster Wert mit Kühlung"), _c(c.get("peak_planned"))],
            [t("Kühlen zwischen"), f"{num(c['lower'], 1)} – {num(c['upper'], 1)} °C"],
            [t("Abstand für die Sicherheit"), t("{s} K nach 24 Stunden, die Vorhersage liegt um {e} K daneben", s=num(c.get("spare_k") or 0.0, 2), e=num(c.get("error_k") or 0.0, 2))],
            [t("Untergrenze für den Vorlauf"), _c(c.get("limit")) + " (" + (t("Taupunkt") if c.get("limit_by") == "dew_point" else t("Wärmepumpe")) + ")"],
            [t("Kleinste Stufe"), t("{k} kW Kälte, {e} kW Strom, {s} K Spreizung", k=num(c["cold_kw"], 1), e=num(c["el_kw"], 2), s=num(c["spread_k"], 1))
             + ("" if c.get("learned_h") else " (" + t("noch nicht gelernt") + ")")],
            [t("Akku"), t("zählt nicht mit") if c.get("soc") is None else t("{n} %, am tiefsten {l} %", n=num(c["soc"], 0), l="–" if c.get("soc_lowest") is None else num(c["soc_lowest"], 0))]]
    out: Dict[str, Any] = {"text": text, "columns": [t("Plan"), ""], "rows": rows}
    path, cool, soc = c.get("room_path") or [], c.get("cool_path") or [], c.get("soc_path") or []
    if path and c["action"] != "none":
        out["more"] = [{"title": t("Die nächsten Stunden"), "text": t("Kühlen: Anteil der letzten drei Stunden."),
                        "columns": [t("Zeit"), t("Raum"), t("Kühlen")] + ([t("Akku")] if soc else []),
                        "rows": [[_clock(now + 3600.0 * (i + 1)), _c(path[i]), f"{num(100.0 * sum(cool[i - 2:i + 1]) / 3.0, 0)} %"]
                                 + ([f"{num(soc[i], 0)} %"] if soc else []) for i in range(2, min(24, len(path)), 3)]}]
    return out


def cooling_control_results() -> Optional[Dict[str, Any]]:
    """What the cooling controller does now and its last switches (0.139.0)."""
    from .web import data
    row = data.last_cycle() or {}
    c = row.get("cooling")
    if not config.COOLING_CONTROL_ENABLED:
        return None
    if not c:
        return {"text": t("Der Regler arbeitet erst, wenn Kühlbetrieb ist."), "columns": [], "rows": []}
    phases = {"run": N_("Die Wärmepumpe kühlt auf kleinster Stufe."), "start": N_("Die Wärmepumpe soll starten."),
              "stop": N_("Die Wärmepumpe soll aufhören."), "idle": N_("Es wird nicht gekühlt."),
              "hot_water": N_("Warmwasser läuft, der Vorlauf-Sollwert bleibt."), "no_supply": N_("Die Vorlauftemperatur fehlt, es wird nichts gesendet.")}
    out: Dict[str, Any] = {
        "text": t(phases.get(c["phase"], c["phase"])) + (" " + t("Gesendet.") if row.get("sent") else " " + t("Nicht gesendet.")),
        "columns": [t("Vorlauf-Sollwert"), t("Untergrenze"), t("Gradminuten")],
        "rows": [[_c(c.get("setpoint")), _c(c.get("limit")), "–" if c.get("gm") is None else num(c["gm"], 0)]]}
    if c.get("log"):
        out["more"] = [{"title": t("Letzte Starts und Stopps"), "text": "", "columns": [t("Zeit"), t("Was"), t("Warum")],
                        "rows": [[_clock(e["t"]), t("Start") if e["on"] else t("Stopp"), t(_COOL_ENDS.get(str(e.get("why")), "nach Plan"))]
                                 for e in reversed(c["log"])]}]
    return out


STILL_ROWS = 10                 # standstills shown on the page

COOLING_TAB = "cooling"

FEATURES: List[Feature] = [
    Feature(option="cooling_plan_enabled", name=N_("Kühlplaner: bester Startzeitpunkt"), group=COOLING_TAB,
            text=N_("Rechnet aus, wann die Kühlung am besten beginnt, damit das Haus nicht überhitzt. Grundlage sind Hausmodell, Außentemperatur, Sonne und Wetterprognose. Der Planer wählt den spätesten Start, mit dem der Raum höchstens 0,3 K (cooling_comfort_band_k) über das Ziel kommt. Über Start und Ende entscheidet die Vorhersage, nicht die aktuelle Raumtemperatur: Gekühlt wird, wenn der Raum in den nächsten 24 Stunden nicht mit genügend Sicherheit (cooling_certainty_pct) unter dieser Grenze bleibt, und der Lauf endet, sobald die gespeicherte Kälte dafür reicht. Wie weit die Vorhersage danebenliegt, lernt FloorTwin in deinem Haus. Als Schutz gibt es eine niedrigste Raumtemperatur, 0,5 K (cooling_precool_k) unter dem Ziel. Das Ziel steht unter Sensoren → Kühlung als „Soll-Raumtemperatur beim Kühlen“. Vor einem Start muss der Estrich warm genug sein, sonst erreicht der Vorlauf bald die Untergrenze und die Wärmepumpe schaltet ab. Gestartet wird erst ab der Außentemperatur, bei der die Wärmepumpe kühlen kann (cooling_min_outdoor_c). Kommt nach einer kühlen Nacht Hitze, kühlt FloorTwin rechtzeitig vorher. Ist ein Taupunktfühler eingetragen (Sensoren → Kühlung), bleibt der Vorlauf darüber. Mit Akku rechnet der Planer den Ladestand aus PV, Hausverbrauch und Kühlung voraus: Gekühlt wird mit übrigem PV-Strom oder aus dem Akku, bis dieser an seiner unteren Grenze ist. Wird der Raum mehr als 0,3 K wärmer als erlaubt, kühlt er trotzdem. Strompreise zählen nicht. Der Planer sendet nichts und rechnet beim Speicherplan wie bei Regler C gleich."),
            since="0.139.0", place=N_("Wärmepumpe & Warmwasser"),
            measured=N_("Nachgerechnet für Juni bis August 2026 in einem Haus, mit 17 °C Untergrenze und einer Vorhersage, die nach 24 Stunden um 0,3 K danebenliegt: 92 statt 153 Starts, Läufe von 7,5 statt 4,2 Stunden, 12 statt 31 % der Zeit über 23,3 °C, höchstens 24,2 statt 25,4 °C, mit 5 % mehr Kälte."),
            values=(Value("cooling_battery_min_soc", 0, 100, "%"), Value("cooling_certainty_pct", 50, 99, "%"), Value("cooling_precool_k", 0, 2, "K"),
                    Value("cooling_start_reserve_k", 0, 5, "K"), Value("cooling_min_outdoor_c", -20, 40, "°C"), Value("cooling_dew_point_reserve_k", 0, 10, "K")),
            switches=("cooling_battery_enabled",), results=cooling_plan_results),
    Feature(option="cooling_control_enabled", name=N_("Kühlregler"), group=COOLING_TAB,
            text=N_("FloorTwin führt die Wärmepumpe im Kühlbetrieb nach dem Kühlplaner, der dafür immer mitrechnet. Gestellt wird der Vorlauf-Sollwert, derselbe Ausgang wie beim Heizen: zum Start unter den Vorlauf, damit die Gradminuten den Startwert erreichen, im Lauf nahe an den Vorlauf für die kleinste Stufe, zum Stopp darüber. Der Sollwert liegt nie unter der Untergrenze. Ist die Betriebsart (heating_control_entity) ein Sensor, der nur zeigt, was die Wärmepumpe gerade macht, entscheidet FloorTwin selbst, wann Kühlbetrieb ist, nach derselben Rechnung wie „Heizgrenze und Kühlstart“. Ein Thermostat oder Schalter gilt dagegen als Vorgabe: Dann arbeitet der Regler nur, wenn er auf Kühlen steht. Die Wärmepumpe selbst muss das Kühlen erlauben. Gesendet wird nur im aktiven Betrieb. Fehlen Raumtemperatur, Außentemperatur oder Taupunkt zu lange, wird nicht gekühlt. Es gibt einen Kühlregler, egal ob beim Heizen der Speicherplan oder Regler C führt."),
            since="0.139.0", place=N_("Wärmepumpe & Warmwasser"),
            measured=N_("Bisher nur in der Simulation geprüft, noch an keiner Wärmepumpe."),
            values=(Value("cooling_gm_start", 10, 1000, "GM"),), results=cooling_control_results),
    Feature(option="hvac_demand_enabled", name=N_("Heizgrenze und Kühlstart"), group=COOLING_TAB,
            text=N_("Drei Sensoren für eine beliebige Wärmepumpe: sensor.floortwin_heating_limit (Heizgrenze), sensor.floortwin_cooling_start (Kühlstart) und sensor.floortwin_hvac_demand mit dem, was jetzt zu tun ist: heat, neutral oder cool. Die Grenzen rechnet FloorTwin aus dem Hausmodell. Viel Sonne senkt beide, trübe Tage heben sie. Außentemperatur und Sonne zählen je zur Hälfte aus den letzten 24 Stunden und aus der Vorhersage für die nächsten 24 Stunden. Ein Bereich gilt mindestens 6 Stunden, und zwischen heat und cool liegt immer neutral. Was deine Wärmepumpe daraus macht, legst du mit einer eigenen Automation fest. Hat sie Einstellungen für Heizgrenze und Kühlstart, kannst du sie unter Sensoren → Wärmepumpe eintragen, dann schreibt FloorTwin die beiden Grenzen im aktiven Betrieb direkt hinein. Den Taupunkt beachtet die Funktion nicht. An der Regelung ändert sie nichts, beim Speicherplan wie bei Regler C."),
            since="0.138.0", place=N_("Einstellungen → Experteneinstellungen → Betrieb"),
            measured=N_("Nachgerechnet mit den Daten eines Hauses von Mai bis November 2026: Die Heizgrenze lag im Monatsmittel zwischen 13,4 und 16,1 °C, der Kühlstart 2 K darüber. Der Bereich wechselte 68-mal. Nur mit der Vergangenheit oder nur mit der Vorhersage wären es 112 Wechsel gewesen."),
            results=hvac_results),
    Feature(option="backup_enabled", name=N_("Automatische Sicherung"),
            text=N_("Eingeschaltet sichert FloorTwin jeden Tag um 4:30 Uhr seine Einstellungen, alles Gelernte und die Statistik, einmal in der Woche auch das Regelprotokoll. Dazu kommt eine Sicherung vor dem ersten Lauf einer neuen Version und vor einem Verlaufsimport. Jede Sicherung wird nach dem Schreiben geprüft. Es bleiben die letzten 7 Tage, 4 Wochen und 12 Monate. Gelingt zwei Tage lang keine, kommt eine Meldung über notify_service. Der Sensor sensor.floortwin_backup zeigt die Zeit der letzten Sicherung. Von Hand sichern und zurückspielen kannst du unten jederzeit, auch ausgeschaltet. An der Regelung ändert die Funktion nichts, beim Speicherplan wie bei Regler C."),
            since="0.137.0", place=N_("Einstellungen"),
            measured=N_("Die Daten eines Hauses nach 7 Wochen ergeben eine Sicherung von 0,8 MB, mit Regelprotokoll bis etwa 6 MB.")),
    Feature(option="fireplace_savings", name=N_("Ersparnis durch den Kamin in der Statistik"),
            text=N_("Heizt der Kamin den Raum, muss die Wärmepumpe weniger heizen. Eingeschaltet zeigt die Seite Statistik je Tag, Monat und Jahr, wie viel Wärme, Strom und Geld das spart. Die Wärme des Kamins kommt aus dem gelernten Kaminmodell. Nicht alles davon ist gespart: Was den Raum über den Sollwert aufheizt, geht verloren, und mehr als das Haus in den 24 Stunden danach braucht, kann der Kamin nicht ersetzen. Beides zieht FloorTwin ab. Der Strom ergibt sich aus der Arbeitszahl der Wärmepumpe in diesen Stunden, das Geld aus ihren Strompreisen. Das gilt beim Speicherplan wie bei Regler C, an der Regelung ändert es nichts."),
            since="0.136.0", place=N_("Statistik"),
            measured=N_("Ein Feuer eines Hauses gab im Median rund 15 kWh in den Raum."),
            results=fire_saving_results),
    Feature(option="fireplace_water_jacket", name=N_("Kamin mit Wassertasche: Warmwasser zählt mit"),
            text=N_("Nur für Kamine mit Wassertasche, die den Warmwasserspeicher mitheizen. Eingeschaltet kommt in der Statistik zur Ersparnis beim Heizen die beim Warmwasser dazu, mit einer Summe in Euro. FloorTwin erkennt sie daran, dass die Speichertemperatur steigt, während der Kamin heiß ist und keine Warmwasserladung läuft. Diese Wärme verkürzt die nächste Ladung oder erspart sie. Gerechnet wird mit dem gelernten Speichervolumen, der Arbeitszahl beim Warmwasser und dem Preis, den Warmwasser in den Tagen davor und danach wirklich gekostet hat. Wärme während einer laufenden Ladung zählt nicht mit, weil sie sich nicht trennen lässt. Bei NIBE ist der Fühler BT6, der Ladefühler. Bei anderen Anlagen passt der Fühler, der an der Stelle sitzt, die der Kamin heizt, oft der untere oder mittlere. Er lässt sich unter Sensoren als „Speichertemperatur für die Wassertasche“ eintragen. Außerdem lernt FloorTwin in dieser Zeit nicht, wie schnell der Speicher abkühlt. Das gilt beim Speicherplan wie bei Regler C. Braucht die Ersparnis durch den Kamin in der Statistik."),
            since="0.136.0", place=N_("Einstellungen → Experteneinstellungen → Warmwasser"),
            measured=N_("Drei Feuer eines Hauses im Dezember: Der Speicher wurde um 11, 10 und 5 K wärmer, das sind bei 400 l etwa 5,3, 4,8 und 2,3 kWh. Ohne Feuer stieg der Fühler höchstens 0,9 K je Stunde, mit Feuer 3 bis 5 K."),
            results=fire_water_results),
    Feature(option="room_sensor_standstill", name=N_("Stehen gebliebene Raumfühler erkennen"),
            text=N_("Ist die Batterie eines Raumfühlers leer, zeigt Home Assistant oft seinen letzten Wert weiter an. FloorTwin regelt dann nach einer Temperatur, die es nicht mehr gibt. Eingeschaltet achtet es darauf, wie lange die Raumtemperatur und die Fühler der Räume von der Seite „Heizkreise“ keinen neuen Wert mehr hatten. Dauert das zu lange, kommt eine Meldung, und der Fühler zählt nicht mehr, bis sich sein Wert wieder ändert. Fehlt so die Raumtemperatur, übernimmt die gelernte Heizkurve, beim Speicherplan wie bei Regler C. Ein einzelner Raum fällt nur aus dem gewichteten Raummittel heraus. Gelernt wird aus dieser Zeit nichts. Zu lange heißt: länger als die Stunden unten und länger als das Doppelte des längsten Stillstands der letzten 7 Tage. So passt sich die Grenze an Fühler mit groben Stufen an. Meldet sich ein Fühler noch, nur immer mit demselben Wert, wartet FloorTwin viermal so lange. Bildet Home Assistant deine Raumtemperatur aus mehreren Fühlern, bewegt sie sich weiter, wenn einer davon stehen bleibt. Dann wird nur dieser eine Raum gemeldet, wenn er auf der Seite „Heizkreise“ steht."),
            since="0.134.0", place=N_("Einstellungen → Experteneinstellungen → Räume und Komfort"),
            measured=N_("Simuliert mit einem Fühler, der einen Tag lang 0,2 K neben dem Raum stehen bleibt: Der Raum lief bis zu 1,0 K (Regler C) und 1,1 K (Speicherplan) vom Sollwert weg, mit der Funktion höchstens 0,24 und 0,31 K. In den Messwerten eines Hauses (13 Fühler, 47 Tage) gab es keinen Fehlalarm, der längste normale Stillstand dauerte 4,2 Stunden."),
            values=(Value("room_sensor_standstill_hours", 3.0, 48.0, "h"),), results=standstill_results),
    Feature(option="hp_freq_limit_floor_line", name=N_("Kleinste Frequenz je Außentemperatur lernen"),
            text=N_("Unter der kleinsten Frequenzgrenze regelt die Wärmepumpe ihre Frequenz selbst, und je kälter es ist, desto höher bleibt sie. Bisher nimmt FloorTwin ab einer eingestellten Außentemperatur immer die eingestellte Mindestfrequenz an. Eingeschaltet lernt es aus dem Verdichterprofil, wie tief die Wärmepumpe bei jeder Außentemperatur wirklich geht. Daraus ergibt sich auch die Außentemperatur, ab der sie unter der Grenze läuft. Die beiden Einstellungen dafür zählen dann nur noch, solange nichts gelernt ist. Der Speicherplan plant dadurch mit der richtigen kleinsten Wärme, Regler C erkennt richtig, wann die kleinste Stufe reicht. Die gesendete Grenze ändert sich dadurch nicht."),
            since="0.133.0", place=N_("Einstellungen → Experteneinstellungen → Verdichter"),
            measured=N_("Gemessen an einem Haus: 20 Hz ab 3 °C, 22 Hz bei 1 °C, 25 Hz bei −1 °C, 28 Hz bei −3 °C und 35 Hz bei −9 °C. Bisher angenommen waren 20 Hz ab 0 °C und 25 Hz bei −9 °C, das sind bis zu 0,2 kW zu wenig bei 0 bis 1 °C und 0,7 kW zu wenig bei −9 °C."),
            results=floor_line_results),
    Feature(option="cascade_after_gains", name=N_("Nach Kamin und Sonne rechtzeitig heizen"),
            text=N_("Heizt der Kamin oder die Sonne, ruht Regler C, und der Estrich kühlt aus. Danach fällt der Raum stundenlang, der Tiefpunkt kommt oft erst am nächsten Morgen. Eingeschaltet zielt Regler C währenddessen und 12 Stunden danach 0,05 K höher, damit der Estrich rechtzeitig wieder warm ist. Als Sonne zählt, was im Mittel von 6 Stunden spürbar Wärme ins Haus bringt. Außerdem endet die kürzeste Heizpause (storage_min_pause_hours, wirkt bei Regler C nur mit „Regler C ruhiger regeln“), sobald die Vorhersage für die nächsten 4 Stunden im Mittel fast die kleinste Heizstufe verlangt. Hast du den Sollwert wegen kalter Morgen erhöht, stell ihn vorher zurück. Der Speicherplan plant mit eigener Reserve. Heizt er, ändert die Funktion nichts."),
            since="0.145.0", place=N_("Einstellungen → Experteneinstellungen → Regler C"),
            measured=N_("Nachgespielt für ein Haus über 20 Tage mit 4 Feuern und 7 Sonnentagen: nach einem Sonnentag nicht mehr über 0,1 K zu kalt, vorher im Mittel 1,0 Stunden. Insgesamt 1,3 statt 2,5 Stunden am Tag zu kalt, dafür 5,9 statt 4,2 Stunden mehr als 0,2 K zu warm. Die Stromkosten bleiben etwa gleich."),
            results=after_gains_results),
    Feature(option="forecast_course", name=N_("Vorausschauend gleichmäßig heizen"),
            text=N_("Die Wärme gleichmäßig verteilen, statt erst zu wenig und dann mit viel Leistung zu heizen. Regler C rechnete bisher mit einem Mittelwert der nächsten 8 Stunden. Brennt jetzt der Kamin, kommt später Sonne oder wird es nachts kälter, verschwindet das in diesem Mittel: Er schaltet zu lange ab und muss am Morgen nachheizen. Eingeschaltet nimmt er den stündlichen Verlauf von Außentemperatur, Sonne, Kamin und übriger Wärme für die nächsten 12 Stunden und fordert die gleichmäßigste Wärme an, die den Raum auf dem Sollwert hält. Der Speicherplan rechnet schon stündlich. Er zielt mit der Funktion während eines Feuers und 12 Stunden danach 0,05 K höher, weil die Kaminwärme am schlechtesten vorherzusagen ist."),
            since="0.141.0", place=N_("Einstellungen → Experteneinstellungen → Regler C"),
            measured=N_("Nachgerechnet für ein Haus. Regler C über 50 Tage mit 16 Feuern: 2,5 bis 2,8 statt 5,1 Stunden am Tag mehr als 0,1 K zu kalt, bei 1 % mehr Strom und 1,3 Stunden am Tag mehr über 0,2 K zu warm. Speicherplan nach 9 Feuern, je 26 Stunden: 0,6 statt 1,3 Stunden zu kalt, Stromkosten 1 % höher."),
            results=course_results),
    Feature(option="pv_snow", name=N_("Schnee auf den PV-Modulen"),
            text=N_("Schnee auf den Modulen hält den Strom auf, nicht die Sonnenwärme im Haus. Meldet die Wetter-Entität Schnee oder sagt sie ihn voraus, rechnet FloorTwin für diese Stunden mit wenig PV-Strom, bis der Schnee nach Temperatur und Sonne getaut ist oder die Module wieder liefern. So werden Heizen und Warmwasser nicht auf PV-Strom gelegt, der nicht kommt. Die Sonnenwärme nimmt FloorTwin so lange aus der gemessenen Strahlung oder aus der PV-Prognose statt aus der PV-Leistung. Aus diesen Stunden lernt es nichts über Sonne und PV. Das wirkt beim Speicherplan wie bei Regler C."),
            since="0.141.0", place=N_("Einstellungen → Experteneinstellungen → PV- und Wetterprognose"),
            measured=N_("Bisher nur in der Simulation geprüft, noch nicht an echtem Schnee."),
            results=snow_results),
    Feature(option="cascade_cop", name=N_("Regler C achtet auf den Stromverbrauch"),
            text=N_("Eine Wärmepumpe braucht bei hoher Frequenz mehr Strom für dieselbe Wärme. Regler C kennt bisher nur die Raumtemperatur: Er pausiert und holt die Wärme danach mit hoher Leistung nach. Eingeschaltet spielt FloorTwin wie bei der Selbstabstimmung jede Woche die letzten 4 Wochen mit 48 Kombinationen seiner Werte nach und zählt dabei auch den Strom. Grundlage ist der COP je Frequenz und Außentemperatur, den FloorTwin jede Nacht weiterlernt und den auch der Speicherplan nutzt, Abtauungen eingerechnet. 1 % weniger Strom zählt so viel wie 0,02 K Abstand zum Soll. Im Mittel darf der Raum dabei höchstens 0,05 K weiter vom Soll abweichen. Die gefundenen Werte gehen denen der Selbstabstimmung vor. Der Strompreis zählt nicht, den berücksichtigt nur der Speicherplan. Heizt der Speicherplan, wirkt die Funktion nur in den Vergleichen mit Regler C."),
            since="0.133.0", place=N_("Einstellungen → Experteneinstellungen → Regler C"),
            measured=N_("Nachgespielt mit 26 Heiztagen eines Hauses: 4 bis 5 % weniger Strom bei gleicher Wärme, kaum noch Starts statt 0,7 am Tag. Der mittlere Abstand zum Soll steigt dafür von knapp 0,09 auf 0,12 K."),
            results=cop_results),
    Feature(option="two_node_airing_not_above_model", name=N_("Nach Besuch und Kochen kein Lüften annehmen"),
            text=N_("Fällt der Raum schnell, hält FloorTwin das für Lüften und nutzt die gemessene Raumtemperatur bis zu eine Stunde lang nicht. Nach Besuch, Kochen oder Sonne fällt der Raum aber auch schnell, weil er vorher ungewöhnlich warm wurde. FloorTwin rechnete dann mit einem zu kalten Raum und heizte zu viel. Eingeschaltet zählt ein Abfall nur als Lüften, wenn der Raum danach kälter ist, als das Modell ihn erwartet. Ist er noch wärmer, fehlt keine Wärme, und die gemessene Temperatur zählt weiter. Das gilt für den Speicherplan und für Regler C."),
            since="0.133.0", place=N_("Einstellungen → Experteneinstellungen → Unerklärte Wärme und Lüften"),
            measured=N_("Nachgerechnet für einen Abend mit Besuch und Raclette: Die gemessenen 22,5 bis 22,7 °C zählten über eine Stunde lang nicht, FloorTwin rechnete mit 22,33 °C. Mit der Funktion sinkt der Wärmebedarf in dieser Zeit von über 5 auf 4,4 bis 2,3 kW, zusammen rund 2,7 kWh. Echtes Lüften am selben Abend wird weiter erkannt."),
            results=above_model_results),
    Feature(option="cascade_after_dhw", name=N_("Nach dem Warmwasser direkt weiterheizen"),
            text=N_("Während einer Warmwasserladung führt FloorTwin die Gradminuten so, dass die Wärmepumpe danach entweder direkt weiterheizt oder ausgeht. Regler C entscheidet das bisher nach seinem Wärmebedarf vor der Ladung. Stand die Heizung da gerade still, geht die Wärmepumpe nach der Ladung aus und muss neu anlaufen, obwohl der Boden inzwischen ausgekühlt ist. Eingeschaltet rechnet Regler C voraus, wie viel Wärme er am Ende der Ladung und in der Stunde danach braucht. Braucht er welche, heizt die Wärmepumpe ohne Pause weiter, bis dahin mit kleinster Leistung. Braucht er keine, geht sie aus, auch wenn vor der Ladung geheizt wurde. Dafür muss FloorTwin die Gradminuten kennen. Der Speicherplan plant die Zeit nach dem Warmwasser schon selbst. Heizt er, ändert die Funktion nichts."),
            since="0.132.0", place=N_("Einstellungen → Experteneinstellungen → Regler C"),
            measured=N_("Nachgerechnet für ein Haus bei 5,9 °C, 2 Stunden Warmwasser nach einer Heizpause: Die Lücke von 50 Minuten entfällt, die höchste Leistung danach sinkt von 3,4 auf 3,0 kW, der Raum bleibt bis zu 0,04 K wärmer. Simuliert über 28 Tage mit einer Ladung am Tag: 0,04 statt 0,5 Verdichterstarts am Tag bei gleicher Wärme."),
            results=after_dhw_results),
    Feature(option="hp_delay_in_plan", name=N_("Start- und Stoppverzögerung einrechnen"),
            text=N_("Zwischen der Entscheidung und der Wärmepumpe liegt Zeit: Bis zum Start müssen erst die Gradminuten fallen und der Verdichter aufwärmen, nach dem Abschalten läuft er weiter, bis die Gradminuten gestiegen sind. Eingeschaltet rechnet der Speicherplan beides mit ein: Er beginnt früher, wenn die Wärme zu einer bestimmten Zeit da sein soll, und schaltet früher ab, weil der Nachlauf noch Wärme bringt. Eine beschlossene Heizpause nimmt er nur zurück, wenn es sich deutlich lohnt oder der Raum zu kalt würde. Beide Zeiten misst FloorTwin selbst, auch ausgeschaltet. Heizt Regler C, wirkt nur das Aufwärmen, und zwar in seiner Selbstabstimmung."),
            since="0.131.0", place=N_("Einstellungen → Experteneinstellungen → Verdichter"),
            measured=N_("Gemessen an einem Haus über 4 Tage: Vom Abschalten bis zum Stillstand vergingen 42 bis 48 min mit zusammen etwa 1,6 kWh Wärme. Vom Start bis zur ersten Wärme vergingen 47 bis 63 min, davon 3 bis 17 min Aufwärmen."),
            results=delay_results),
    Feature(option="cascade_calm", name=N_("Regler C ruhiger regeln"),
            text=N_("Der Raumfühler meldet oft Sprünge von 0,05 K. Bei hoher Verstärkung ändert ein solcher Sprung den Wärmebedarf von Regler C um rund ein halbes Kilowatt und kann die Wärmepumpe sogar abschalten. Eingeschaltet rechnet Regler C mit der geglätteten Raumtemperatur, wie es der Speicherplan schon tut. Außerdem hält er eine Heizpause mindestens so lange durch, wie in den Einstellungen als kürzeste Pause steht (Standard 3 Stunden). Früher heizt er nur, wenn der Raum mehr als 0,05 K unter dem Sollwert liegt oder Warmwasser ansteht. Einen begonnenen Start nimmt er nicht zurück: Bis der Verdichter läuft, bleibt mindestens die kleinste Leistung angefordert, auch wenn der Bedarf für kurze Zeit auf 0 fällt. Heizt der Speicherplan, ändert die Funktion nur dessen Vergleich mit Regler C."),
            since="0.131.0", place=N_("Einstellungen → Experteneinstellungen → Regler C"),
            measured=N_("Beobachtet an einem Haus: Ein Fühlersprung von 0,05 K senkte den Bedarf von 0,97 auf 0,35 kW, geglättet waren es im selben Moment nur 0,01 K. Eine Pause dauerte 1,8 Stunden, danach startete die Wärmepumpe bei 0,2 K zu warmem Raum. Nachgespielt über 28 Tage bewegt sich der Vorlauf damit rund 15 % weniger, der Raum bleibt gleich nah am Sollwert, die Zahl der Starts bleibt etwa gleich."),
            results=calm_results),
    Feature(option="dhw_precharge_steady", name=N_("Vorheizen vor Warmwasser mit aktuellem Bedarf"),
            text=N_("Während einer Warmwasserladung bekommt der Boden keine Wärme. Deshalb hebt Regler C den Estrich in den 3 Stunden davor etwas an. Wie viel, richtet sich bisher nach seinem Wärmebedarf kurz vor diesem Vorheizen, und dieser Wert bleibt bis zur Ladung stehen. Holt Regler C da gerade eine Heizpause nach, heizt er zu viel vor, braucht er da gerade wenig, zu wenig. Eingeschaltet zählt der Bedarf, der den Raum bei der Außentemperatur der nächsten Stunden auf dem Sollwert hält, in jeder Berechnung neu. Der Speicherplan plant das Warmwasser selbst ein. Heizt er, ändert die Funktion nichts."),
            since="0.130.0", place=N_("Einstellungen → Experteneinstellungen → Regler C"),
            measured=N_("Nachgerechnet mit einer Nacht eines Hauses bei 4,8 °C: Nach einer Heizpause hob Regler C den Estrich um 0,46 K an, mit dem aktuellen Bedarf wären es 0,34 K gewesen. Das sind in dieser Stunde etwa 0,3 kW weniger."),
            results=precharge_results),
    Feature(option="balance_compare", name=N_("Abgleich prüfen: vorher und nachher"),
            text=N_("Verstellst du viele Ventile nur ein wenig, geht die Wirkung im Rauschen der Nächte unter. Eingeschaltet schlägt die Seite Heizkreise eine Testverstellung vor: wenige Ventile, dafür so weit, dass sich die Räume messbar bewegen. Trägst du danach die neue Ablesung ein, hält FloorTwin seine Erwartung fest und vergleicht sie mit den Nächten danach, je Raum und je Ventil. Das Wetter rechnet es heraus. Es merkt sich auch, ob in der Nacht der Speicherplan oder Regler C geheizt hat, und vergleicht nur Nächte desselben Reglers, wenn genug davon da sind. An der Regelung ändert das nichts, die Ventile stellst du selbst."),
            since="0.128.0", place=N_("Diagnose → Heizkreise"),
            measured=N_("Nachgerechnet mit 33 Nächten eines Hauses: Eine Verstellung von 15 Ventilen um 7 bis 33 % verschob die Räume rechnerisch höchstens um 0,1 K zueinander, das ließ sich nicht sicher messen. Simuliert mit der Streuung dieses Hauses erkennt der Vergleich eine Testverstellung mit 5 Ventilen nach 7 Nächten in fast allen Fällen, wenn das Modell stimmt, und in etwa 8 von 10 Fällen, wenn die Räume sich stärker ausgleichen als angenommen."),
            results=balance_compare_results),
    Feature(option="cascade_autotune", name=N_("Regler C stimmt sich selbst ab"),
            text=N_("Regler C hat drei feste Einstellungen: wie stark er auf eine Abweichung reagiert (Verstärkung), wie schnell er dauerhafte Abweichungen ausgleicht (Nachstellzeit) und in welcher Zeit der Estrich seinen Sollwert erreichen soll (Estrichzeit). Einmal pro Woche spielt FloorTwin nachts die letzten 4 Wochen mit 48 Kombinationen nach, mit deinem Hausmodell und einer nachgebildeten Wärmepumpe. Beim Einschalten rechnet es gleich mit den vorhandenen Tagen, ab 7 Tagen Heizbetrieb. Bewertet werden der Abstand zum Soll, zu kalte Zeiten, Starts und die Bewegung des Vorlaufs. Eingeschaltet übernimmt FloorTwin eine andere Kombination, wenn sie nachweislich besser ist. Mit dem Speicherplan wirkt das nur, wenn kein Plan da ist, und in dessen Vergleich mit Regler C. Gerechnet wird auch ausgeschaltet. Die Nachbildung passt zu Wärmepumpen, die wie die NIBE über Gradminuten starten und stoppen und ihre Leistung anpassen. Für andere ist das Ergebnis nicht verlässlich."),
            since="0.124.0", place=N_("Einstellungen → Experteneinstellungen → Regler C"),
            measured=N_("Nachgespielt mit 4 Wochen eines Hauses: Die Standardwerte passten dort schon, der Gewinn lag unter 1 %. Mit absichtlich schlechten Startwerten wurde die Regelung 30 bis 53 % besser, in vier simulierten Häusern mit anderem Estrich oder anderer Dämmung 21 bis 23 %."),
            results=ctune_results),
    Feature(option="two_node_airing_own_trend", name=N_("Langsames Abkühlen ist kein Lüften"),
            text=N_("FloorTwin erkennt Lüften daran, dass der Raum schnell fällt. Dann nutzt es die gemessene Raumtemperatur bis zu eine Stunde lang nicht. Kühlt der Raum ohnehin langsam ab, zum Beispiel in einer Heizpause, reicht das bei einer kleinen Schwelle auch schon. Eingeschaltet zieht FloorTwin ab, wie schnell der Raum in den 2 Stunden davor schon fiel. Nur was darüber hinausgeht, zählt als Lüften. Schwelle, Zeitfenster und die Stunde Pause bleiben gleich, und die nächtliche Berechnung des Hausmodells ändert sich nicht."),
            since="0.123.0", place=N_("Einstellungen → Experteneinstellungen → Unerklärte Wärme und Lüften"),
            measured=N_("Nachgespielt mit 45 Tagen eines Hauses und einer Schwelle von 0,07 K in 20 Minuten: 46 statt 63 Erkennungen, bei 0,08 K 32 statt 38. Der Fehler der Raumtemperatur blieb praktisch gleich (0,088 und 0,089 K). Der Gewinn sind weniger Fehlalarme, keine bessere Vorhersage."),
            results=airing_results),
    Feature(option="two_node_missing_heat", name=N_("Fehlende Wärme im Plan"),
            text=N_("FloorTwin lernt die unerklärte Wärme sehr langsam, und einen Teil davon gleicht es unbemerkt in jeder Berechnung aus. Der Plan rechnet deshalb mit zu wenig davon. Eingeschaltet nimmt er den Mittelwert, der dem Modell in den letzten 7 Tagen wirklich fehlte. Dazu gehört das Rücklaufventil: Steht es seit zwei Tagen gleich, rechnet der Plan damit, dass es so bleibt, statt mit dem Mittel aus 14 Tagen. Jeden Tag prüft FloorTwin, ob die Vorhersage damit besser ist. Ist sie es nach 5 Tagen nicht, nutzt es den Wert nicht. Der Notstart und der Regler C rechnen wie bisher."),
            since="0.121.0", place=N_("Einstellungen → Experteneinstellungen → Unerklärte Wärme und Lüften"),
            measured=N_("Nachgespielt mit 11 Tagen eines Hauses: Fehler der Raumtemperatur nach 24 h 0,14 statt 0,16 K, nach 12 h 0,137 statt 0,141 K, nach 6 h gleich. Der Gewinn ist also klein. Nur das Ventil zu berichtigen, war schlechter (0,19 K)."),
            results=missing_results),
    Feature(option="hp_freq_limit_correction_by_hz", name=N_("Profilkorrektur je Frequenz"),
            text=N_("FloorTwin vergleicht die gemessene Wärme mit dem gelernten Verdichterprofil und merkt sich die Abweichung. Bisher gilt ein Wert je 2 °C Außentemperatur für alle Frequenzen. Liefert die Wärmepumpe bei 20 Hz weniger und bei 60 Hz mehr als das Profil, wandert dieser Wert hin und her. Und wird das Profil neu gelernt, bleibt die alte Korrektur stehen, obwohl sie nicht mehr passt. Eingeschaltet lernt FloorTwin die Korrektur auch je Frequenz und rechnet sie bei jedem neuen Profil um. Gelernt wird auch ausgeschaltet."),
            since="0.118.0", place=N_("Einstellungen → Experteneinstellungen → Gradminuten und Abtauung"),
            measured=N_("Nachgespielt mit 13 Tagen eines Hauses: Fehler der erwarteten Wärme 0,08 statt 0,09 kW, bei 20 bis 24 Hz 0,07 statt 0,09 kW. Der Gewinn ist also klein."),
            results=correction_results),
    Feature(option="hp_freq_limit_window", name=N_("Ruhige Regelung je Heizfenster"),
            text=N_("Bisher folgt die Frequenz jeder kleinen Schwankung. Mit dieser Funktion wählt FloorTwin eine Frequenz für das ganze Heizfenster zwischen zwei Abtauungen und ändert sie nur, wenn am Ende mehr als die erlaubte Abweichung fehlt oder zu viel wäre (Standard 0,5 kWh, unten einstellbar). Was übrig bleibt, geht einmal ins nächste Fenster. Aus jedem Fenster lernt FloorTwin Dauer, gelieferte Wärme und Abtauverlust je Außentemperatur, Feuchte und Frequenz, auch aus Fenstern ohne Abtauung. Der Vorlauf-Sollwert bleibt stehen, solange die Gradminuten passen, und vor dem Warmwasser dreht die Wärmepumpe nicht mehr hoch."),
            since="0.115.0", place=N_("Einstellungen → Experteneinstellungen → Gradminuten und Abtauung"),
            measured=N_("Nachgespielt mit 13 Tagen eines Hauses: etwa 10 statt 45 Änderungen der Frequenzgrenze am Tag bei gleicher Wärme. Ohne das Hochdrehen vor dem Warmwasser liegt der Raum danach höchstens 0,03 K tiefer."),
            values=(Value("hp_freq_limit_window_budget_kwh", 0.1, 1.0, "kWh"),), results=window_results),
    Feature(option="hp_freq_limit_window_carry_all", name=N_("Fehlende Wärme ganz nachholen"),
            text=N_("Eine frühe oder lange Abtauung, zum Beispiel bei Schnee, lässt am Ende des Heizfensters Wärme fehlen. Bisher geht davon höchstens 1 kWh ins nächste Fenster, und nur einmal. Was dann noch fehlt, holt FloorTwin erst nach, wenn der Raum kälter wird. Eingeschaltet bleibt alle geplante Wärme, die fehlt, auf dem Konto, bis sie geliefert ist, auch über eine Warmwasserladung von bis zu 3 Stunden hinweg. Mehr als 1,6 kW über den Bedarf geht FloorTwin beim Nachholen nicht, ein großer Rest verteilt sich also auf mehrere Fenster. Zu viel gelieferte Wärme zählt wie bisher. Eine geplante Pause beendet das Konto. Das wirkt beim Speicherplan wie bei Regler C und braucht die ruhige Regelung je Heizfenster."),
            since="0.143.0", place=N_("Einstellungen → Experteneinstellungen → Gradminuten und Abtauung"),
            measured=N_("Nachgerechnet für ein Haus mit kurzen Fenstern und langen Abtauungen wie bei Schnee. Die Nacht zum 2. Januar: Am Morgen fehlten dem Raum 0,03 K weniger. Über 50 Tage mit Regler C bleibt die Zeit mit zu kaltem Raum gleich, weil er selbst nachregelt. In den 5 kältesten Tagen mit dem Speicherplan waren es 3,1 statt 3,8 Stunden am Tag mehr als 0,1 K zu kalt, dafür 0,7 Stunden mehr über 0,2 K zu warm."),
            results=carry_results),
    Feature(option="hp_freq_limit_window_adapt", name=N_("Dauer der Heizfenster lernt mit"),
            text=N_("Im Idealfall ist am Ende jedes Heizfensters kein Rest offen. Kommt die Abtauung früher als erwartet, fehlt Wärme. Eingeschaltet lernt FloorTwin die Dauer schneller: Sind die letzten Fenster kürzer als gelernt, zum Beispiel bei Schnee, erwartet es auch das nächste kürzer. Fenster nach Warmwasser und nach einer Pause lernt es getrennt, denn sie beginnen mit altem Eis und enden oft früher. Läuft der Abtau-Countdown der Wärmepumpe, plant FloorTwin bis 15 statt 30 Minuten vor der Abtauung genau auf ihr Ende hin. Zum Nachholen darf die Wärme bis 2,3 statt 1,6 kW über dem Bedarf liegen. Das wirkt beim Speicherplan wie bei Regler C und braucht die ruhige Regelung je Heizfenster. Am besten zusammen mit „Fehlende Wärme ganz nachholen“ einschalten."),
            since="0.144.0", place=N_("Einstellungen → Experteneinstellungen → Gradminuten und Abtauung"),
            measured=N_("Nachgerechnet für ein Haus mit kurzen Fenstern bei Schnee, jeweils mit „Fehlende Wärme ganz nachholen“. Regler C über 50 Tage: im Mittel 0,35 statt 0,63 kWh Rest je Heizfenster, 74 statt 57 % der Fenster mit höchstens 0,25 kWh Rest, gleicher Stromverbrauch. Speicherplan in den 5 kältesten Tagen: 0,8 statt 1,5 kWh Rest und 1,4 statt 2,9 Stunden am Tag mehr als 0,1 K zu kalt, bei 1 % mehr Strom."),
            results=adapt_results),
    Feature(option="presence_entities", name=N_("Anwesenheit"),
            text=N_("Menschen, Kochen und Geräte heizen mit. Das gelernte Tagesmuster rechnet damit auch dann, wenn niemand da ist. Der Plan hält das Haus dann für zu warm, heizt zu spät und holt es abends mit hoher Leistung nach. Eingeschaltet liest FloorTwin zone.home, also ob jemand zu Hause ist, und lernt, wie viel Wärme bei leerem Haus fehlt. Es nutzt das nur, wenn die Vorhersage damit nachweislich besser wird. In zone.home müssen die Handys aller Bewohner stehen, sonst gilt das Haus zu oft als leer. Aufgezeichnet wird erst ab dem Einschalten. Andere Entitäten trägst du in der Option presence_entities ein."),
            since="0.114.0", place=N_("Einstellungen → Experteneinstellungen → Zusätzliche Sensoren"),
            measured=N_("Nachgespielt mit einem Tag eines Hauses, 6 Stunden niemand da, angenommen 0,6 kW weniger Wärme: Der Plan heizte nachmittags mehr und abends mit 2,2 bis 2,6 statt 2,6 bis 3,8 kW. Über 25 Tage war die Vorhersage nicht besser, damals stand aber nur ein Handy in zone.home. Deshalb prüft FloorTwin selbst, ob es das Signal nutzt."),
            on="zone.home", off="", results=presence_results),
    Feature(option="comfort_start_after_fall", name=N_("Früherer Notstart"),
            text=N_("Der Notstart ruft die Wärmepumpe, bevor der Raum unter das Komfortband fällt. Er rechnet bisher nur bis zum Verdichterstart, aber danach fällt der Raum meist noch weiter, weil die Wärme erst durch den Estrich muss. Eingeschaltet zählen zusätzlich die gemessene Raumtemperatur, wie schnell sie fällt und das gelernte Nachfallen. Die Wärmepumpe startet dann früher, manchmal in einer teuren Stunde. Bei Feuer und beim Lüften gilt nur der bisherige Notstart. Er muss eingeschaltet sein (comfort_start_enabled)."),
            since="0.113.0", place=N_("Einstellungen → Experteneinstellungen → Räume und Komfort"),
            measured=N_("Nachgespielt mit 10 Tagen eines Hauses: 5-mal hätte er früher ausgelöst, bei 4 davon fiel der Raum danach wirklich unter das Band. Nachgerechnet über 25 Tage gab es etwa 8 % weniger Stunden unter dem Band, der Gewinn ist also klein."), results=guard_results),
    Feature(option="lowering_log", name=N_("Absenk-Protokoll"),
            text=N_("In teuren Stunden lässt der Speicherplan den Raum absinken. Weil er alle 10 Minuten neu rechnet, heizt er einen Fehler der Vorhersage unbemerkt weg. Eingeschaltet hält FloorTwin den Plan vom Beginn jeder Absenkung fest und vergleicht ihn einmal am Tag mit dem, was kam: Raum, zusätzliche Wärme und die Ursachen. Dasselbe gilt für Anhebungen mit PV oder günstigem Strom. Außerdem steht hier jede Zeit außerhalb des Komfortbands und ob sie vermeidbar war, und wie weit der Raum nach dem Heizende noch steigt. An der Regelung ändert das nichts."),
            since="0.112.0", place=N_("Diagnose → Modell & Fit"),
            measured=N_("Nachgerechnet mit 12 Tagen eines Hauses, 7 Absenkungen ohne Kamin: Der Raum lag im Mittel 0,01 K unter dem Plan, mit der geplanten Wärme wären es 0,04 K gewesen, einzeln von 0,22 K darunter bis 0,12 K darüber. In 13 Tagen war der Raum 4-mal unter dem Band (26 Stunden, 23 davon vermeidbar) und 9-mal darüber (41 Stunden, 16 davon vermeidbar)."), results=lowering_results),
    Feature(option="two_node_weather_loss", name=N_("Verzögerung der Wände und Wind"),
            text=N_("Eine Änderung der Außentemperatur kommt durch die Wände erst Stunden später innen an, und Wind kostet zusätzlich Wärme. Bisher rechnet FloorTwin mit der Außentemperatur des Augenblicks. Eingeschaltet findet es selbst heraus, wie groß die Verzögerung in deinem Haus ist und ob der Wind zählt. Es nutzt beides nur, wenn die Vorhersage damit nachweislich besser wird, sonst bleibt alles wie bisher. Gelernt wird jede Nacht, auch ausgeschaltet."),
            since="0.111.0", place=N_("Einstellungen → Experteneinstellungen → Modell und Fit"),
            measured=N_("Nachgerechnet mit 40 Tagen eines Hauses: Fehler der Raumtemperatur nach 24 h 0,14 statt 0,19 K, nach 8 h kaum anders. In 14 simulierten Häusern ohne diese Effekte blieb die Funktion jedes Mal ungenutzt, in 8 mit beiden Effekten wurde sie jedes Mal genutzt."),
            results=weather_results),
    Feature(option="fire_forecast_ramp", name=N_("Ruhiger Start der Kaminprognose"),
            text=N_("Aus den ersten Minuten eines Feuers lässt sich kaum ablesen, wie viel Wärme noch kommt. Bisher rechnet FloorTwin den ersten Messwert auf das ganze Feuer hoch, und der Plan springt. Eingeschaltet zählt zu Beginn der gelernte mittlere Verlauf, nach einer Stunde ganz die Messung."),
            since="0.107.0", place=N_("Einstellungen → Experteneinstellungen → Modell und Fit"),
            measured=N_("Nachgerechnet an 23 Feuern eines Hauses: Fehler der erwarteten Restwärme zu Beginn 1,5 statt 6,1 kWh, nach 20 Minuten 1,9 statt 3,7 kWh, ab einer Stunde gleich."),
            results=fire_results),
    Feature(option="sun_without_pv", name=N_("Sonnenwärme ohne PV"),
            text=N_("Für Häuser ohne PV-Anlage: FloorTwin schätzt die Sonne aus Sonnenstand und Bewölkung oder aus einem Helligkeitssensor. Bisher kennt es dort keine Sonne. Die geschätzte Sonne zählt nur als Wärme, nie als Strom. Mit einem PV-Sensor ändert sich nichts."),
            since="0.106.0", place=N_("Einstellungen → Experteneinstellungen → PV- und Wetterprognose"),
            measured=N_("Nachgerechnet mit den Daten eines Hauses im Oktober und November: Fehler der Raumtemperatur in sonnigen Stunden nach 8 h 0,34 K ohne Sonne, 0,22 K mit Wetter, 0,16 K mit Helligkeitssensor, 0,17 K mit PV."),
            results=estimate_results),
    Feature(option="sun_season", name=N_("Jahresgang der Sonnenwärme"),
            text=N_("Im Winter scheint die tiefe Sonne in die Fenster, im Sommer vor allem aufs Dach, auch aufs Norddach. Zur gleichen PV-Leistung gehört dann weniger Wärme im Raum. Bisher lernt FloorTwin das erst über Wochen nach. Eingeschaltet rechnet es den Jahresgang aus Sonnenstand und Größe deiner PV mit ein."),
            since="0.105.0", place=N_("Einstellungen → Experteneinstellungen → Modell und Fit"),
            measured=N_("Nachgerechnet mit den Daten eines Hauses in 8 Monaten: Fehler der Raumtemperatur in sonnigen Stunden nach 8 h 0,16 statt 0,21 K, in keinem Monat schlechter. Für Juni bis Oktober fehlen Daten."),
            results=season_results),
    Feature(option="setup_guide", name=N_("Geführte Einrichtung"),
            text=N_("Führt in sieben Schritten von den Sensoren bis zum Einschalten: mit fertiger Automation aus deinen eigenen Entitäten und einem Umschalter zwischen Schatten und Aktiv, der vorher alles Nötige prüft. Eingeschaltet steht sie oben auf der Seite Einstellungen. An der Regelung ändert sie nichts."),
            since="0.103.0", place=N_("Einstellungen, ganz oben"),
            measured=N_("Im Browser von der leeren Installation bis zum Einschalten durchgespielt, noch nicht mit einem echten Home Assistant.")),
    Feature(option="pv_forecast_formats", name=N_("Weitere PV-Prognosen"),
            text=N_("Liest auch Solcast und Listen mit Zeit und Leistung, nicht nur das Attribut „watts“. Mehrere Sensoren sind möglich, zum Beispiel heute und morgen oder zwei Dachflächen; überlappende Prognosen werden addiert. Mit anderen Sensoren lernt FloorTwin die Korrektur der Prognose neu."),
            since="0.103.0", place=N_("Einstellungen → Experteneinstellungen → PV- und Wetterprognose"),
            measured=N_("Geprüft mit nachgebildeten Sensoren, noch nicht mit einem echten Solcast-Konto."),
            results=pv_results),
    Feature(option="two_node_profile_observer", name=N_("Tagesmuster im Beobachter"),
            text=N_("FloorTwin lernt, zu welcher Uhrzeit das Haus regelmäßig wärmer oder kühler ist als erwartet. Bisher zieht die Vorhersage den Wert der aktuellen Stunde von der unerklärten Wärme ab, obwohl diese ihn kaum enthält. Dadurch ändert sich die eingeplante Wärme mit der Uhrzeit. Eingeschaltet gilt das Muster überall als bekannte Wärme, und die unerklärte Wärme ist nur noch die Abweichung davon."),
            since="0.109.0", place=N_("Einstellungen → Experteneinstellungen → Unerklärte Wärme und Lüften"),
            measured=N_("Nachgerechnet mit 40 Tagen eines Hauses: Fehler der Raumtemperatur nach 12 h 0,143 statt 0,150 K, nach 24 h 0,182 statt 0,188 K. Die eingeplante unerklärte Wärme ändert sich je Stunde um 0,1 statt 0,9 kWh."),
            results=profile_results),
    Feature(option="two_node_fit_heat_balance", name=N_("Wärmebilanz im Fit"),
            text=N_("Das Modell lernt bisher nur aus Vorlauf und Raumtemperatur. Eingeschaltet gilt ein zweiter Parametersatz, der auch zur gemessenen Wärme passt. Er wird jede Nacht mitgelernt, auch ausgeschaltet."),
            since="0.99.0", place=N_("Einstellungen → Experteneinstellungen → Modell und Fit"),
            measured=N_("Nachgerechnet mit den Daten eines Hauses an 11 Stichtagen: Fehler der Raumtemperatur nach 24 h 0,20 statt 0,29 K, nach 4 h gleich. Bei Frost liegt der Vorlauf bis 1 K höher."),
            results=balance_results),
]


def options() -> set:
    return {f.option for f in FEATURES} | {v.option for f in FEATURES for v in f.values} | {s for f in FEATURES for s in f.switches}


def _find(option: str) -> Optional[Feature]:
    return next((f for f in FEATURES if f.option == option), None)


def newest_first() -> List[Feature]:
    """The features by the version they came with, wherever they stand in ``FEATURES`` (0.145.0)."""
    return sorted(FEATURES, key=lambda f: tuple(int(x) for x in f.since.split(".")), reverse=True)


def view() -> Dict[str, Any]:
    """The page's data in the request's language."""
    return {"features": [{"option": f.option, "name": t(f.name), "text": t(f.text), "since": f.since,
                          "place": t(f.place), "measured": t(f.measured) if f.measured else "",
                          "on": getattr(config, f.option.upper(), f.off) != f.off,
                          "values": [_value(v) for v in f.values], "switches": [_switch_view(s) for s in f.switches], "group": f.group,
                          "live": f.results is not None, "results": _results(f)} for f in newest_first()]}


def _value(v: Value) -> Dict[str, Any]:
    from .web import settings
    info = settings._addon_translations(current()).get(v.option) or {}
    return {"option": v.option, "name": settings._plain(info.get("name") or v.option), "help": str(info.get("description") or ""),
            "value": getattr(config, v.option.upper()), "low": v.low, "high": v.high, "unit": v.unit}


def _switch_view(option: str) -> Dict[str, Any]:
    from .web import settings
    info = settings._addon_translations(current()).get(option) or {}
    return {"option": option, "name": settings._plain(info.get("name") or option), "help": str(info.get("description") or ""),
            "on": bool(getattr(config, option.upper()))}


def set_value(body: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    """Store a number of a feature (``{"option": key, "value": number}``); the control uses it from the next cycle."""
    from .web import settings
    body = body if isinstance(body, dict) else {}
    if isinstance(body.get("value"), bool) and any(body.get("option") in f.switches for f in FEATURES):      # 0.139.0
        return settings.expert_save({"values": {body["option"]: body["value"]}})
    v = next((x for f in FEATURES for x in f.values if x.option == body.get("option")), None)
    if v is None:
        return {"ok": False, "message": t("Unbekannte Option.")}
    raw = body.get("value")
    if isinstance(raw, bool) or not isinstance(raw, (int, float)) or not v.low <= raw <= v.high:      # NaN fails, too
        return {"ok": False, "message": t("Bitte eine Zahl von {a} bis {b} eingeben.", a=num(v.low, 1), b=num(v.high, 1))}
    return settings.expert_save({"values": {v.option: raw}})


def _results(f: Feature) -> Optional[Dict[str, Any]]:
    try:
        return f.results() if f.results else None
    except Exception:            # a broken result must not hide the switch
        LOGGER.warning("Results of %s not available", f.option, exc_info=True)
        return None


def switch(body: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    """Switch one feature (``{"option": key, "on": bool}``); the control uses it from the next cycle."""
    from .web import settings
    body = body or {}
    f = _find(str(body.get("option") or ""))
    if f is None or not isinstance(body.get("on"), bool):
        return {"ok": False, "message": t("Unbekannte Option.")}
    res = settings.expert_save({"values": {f.option: f.on if body["on"] else f.off}})
    if res.get("ok"):
        res["message"] = (t("Eingeschaltet – ab dem nächsten Regelzyklus.") if body["on"]
                          else t("Ausgeschaltet – ab dem nächsten Regelzyklus."))
    return res
