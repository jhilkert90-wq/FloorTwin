"""Read-only view for the Heizkreise page of the web dashboard (0.65.0).

The nightly balancing (``balance_job``) as plain dicts: phase, key figures, recommendation, rooms,
circuits per distributor, nights, revisions and the per-night trend, without pandas.  Since 0.67.0
also the edits: the setup (tables or CSV), a new valve reading, the goal and the night locks;
since 0.70.0 the balancing import and export.
"""

from __future__ import annotations

import functools
import logging
import os
from typing import Any, Callable, Dict, List, Optional, Tuple

from .. import config
from ..i18n import N_, num, t
from .data import _f

LOGGER = logging.getLogger(__name__)

ROLE_DE = {"regulate": N_("regeln"), "low_priority": N_("niedrige Priorität"), "ignore": N_("ignorieren"),
           "passive": N_("passiv")}
GOAL_DE = {"open": N_("möglichst offen"), "balanced": N_("ausgewogen"), "equal": N_("genau angleichen")}
MAX_FLOW_LPM = 30.0          # of one circuit: more is a typing error


def rooms(data: Dict[str, Any], setup: Any) -> List[Dict[str, Any]]:
    summ = data.get("summary") or {}
    out = []
    for r in setup.rooms:
        info = (summ.get("rooms") or {}).get(r.name) or {}
        heat = info.get("heat_w")
        floor_k = None
        cs = setup.circuits_of(r.name)
        if info and heat and cs:
            rl = [summ["circuits"][c.name]["return"] for c in cs if c.name in summ.get("circuits", {})]
            if rl and sum(rl) / len(rl) - info["temp"] > 0.2 and getattr(r, "area_m2", 0) > 0:
                floor_k = heat / (sum(rl) / len(rl) - info["temp"]) / r.area_m2
        area = getattr(r, "area_m2", 0) or 0
        out.append({"name": r.name, "role": t(ROLE_DE.get(r.role, r.role)), "regulate": r.role == "regulate",
                    "temp": _f(info.get("temp")), "bias": _f(info.get("bias")), "bias_rel": _f(info.get("bias_rel")),
                    "trend": t(info["trend"]) if info.get("trend") else None, "heat_w": _f(heat, 0) if heat else None,
                    "w_m2": _f(heat / area, 1) if heat and area else None, "floor_w_m2k": _f(floor_k, 1),
                    "temp_nights": _f(info.get("temp_nights")),
                    "source": (summ.get("room_source") or {}).get(r.name)})
    return out


def room_source(summ: Dict[str, Any]) -> Dict[str, Any]:
    """0.87.2: which room temperatures the balancing uses – the option, what the stored summary
    actually used, and why they differ (``too_few_days`` or ``pending`` until the next evaluation)."""
    option = str(getattr(config, "BALANCE_ROOM_SOURCE", "nights") or "nights")
    used = "room_model" if summ.get("room_source") else "nights"
    note = None
    if option == "room_model" and used == "nights":
        note = "too_few_days" if summ.get("room_source_note") == "too_few_days" else "pending"
    return {"option": option, "used": used, "note": note}


def circuits(data: Dict[str, Any], setup: Any) -> List[Dict[str, Any]]:
    summ = (data.get("summary") or {}).get("circuits") or {}
    out = []
    for d in setup.distributors:
        rows = []
        for c in setup.circuits:
            if c.distributor != d.name:
                continue
            info = summ.get(c.name) or {}
            rows.append({"name": c.name, "room": c.room, "flow_lpm": _f(c.flow_lpm), "fully_open": bool(c.fully_open),
                         "return": _f(info.get("return")), "heat_w": _f(info.get("heat_w"), 0),
                         "w_per_m": _f(info["heat_w"] / c.length_m, 2) if info.get("heat_w") and c.length_m else None})
        out.append({"name": d.name, "circuits": rows})
    return out


def nights(data: Dict[str, Any]) -> List[Dict[str, Any]]:
    ex = data.get("excluded_nights") or {}
    out = []
    for key, n in sorted((data.get("nights") or {}).items(), reverse=True):
        out.append({"night": key, "locked": key in ex, "note": ex.get(key, ""), "revision": n.get("revision"),
                    "source": t("Import") if n.get("source") == "import" else "HA", "valid": bool(n.get("valid")),
                    "reason": t(n["reason"]) if n.get("reason") else "", "quiet_pct": _f((n.get("coverage") or 0) * 100, 0),
                    "energy_pct": _f((n.get("energy_ratio") or 0) * 100, 0) if n.get("energy_ratio") else None,
                    "outdoor": _f(n.get("outdoor"), 1)})
    return out


def trend(data: Dict[str, Any], setup: Any) -> Dict[str, Any]:
    """Each regulated room's deviation from the mean of the regulated rooms, per valid night."""
    ex = data.get("excluded_nights") or {}
    valid = [n for k, n in sorted((data.get("nights") or {}).items()) if n.get("valid") and k not in ex]
    reg = [r.name for r in setup.rooms if r.role == "regulate"]
    series = []
    if len(valid) >= 2 and reg:
        for name in reg:
            ys = []
            for n in valid:
                rr = n.get("rooms") or {}
                vals = [rr[r]["temp"] - n["target"] for r in reg if r in rr]
                ys.append(_f(rr[name]["temp"] - n["target"] - sum(vals) / len(vals), 3) if name in rr and vals else None)
            series.append({"room": name, "values": ys})
    return {"dates": [n.get("date") for n in valid] if series else [], "series": series,
            "revisions": [str(r["since"])[:10] for r in (data.get("revisions") or [])[1:]]}


def pressure_text(data: Dict[str, Any]) -> str:
    pr = data.get("pressure") or {}
    learned = {d: v for d, v in pr.items() if v.get("samples")}
    if not learned:
        return t("Kopplung der Kreise noch nicht gelernt: das Modell nimmt an, dass Öffnen eines Kreises die anderen "
                 "nicht ändert. Lies nach dem Einstellen alle Kreise neu ab (auch die nicht verstellten).")
    parts = [(t("{d}: {pct} % je % mehr Summe (1 Stand)", d=d, pct=_de(-v["eps"] * 100, 0)) if len(v["samples"]) == 1
              else t("{d}: {pct} % je % mehr Summe ({n} Stände)", d=d, pct=_de(-v["eps"] * 100, 0), n=len(v["samples"])))
             for d, v in sorted(learned.items())]
    return t("Kopplung der Kreise gelernt – so viel Durchfluss verlieren die übrigen Kreise eines Verteilers, wenn "
             "die Summe steigt: {parts}.", parts="; ".join(parts))


def _de(v: Any, digits: int = 2) -> str:
    x = _f(v, digits)
    return "–" if x is None else num(x, digits)


def recommendation(data: Dict[str, Any], rev: Optional[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    rec = data.get("recommendation")
    if not rec:
        return None
    if rec.get("balanced"):
        return {"balanced": True, "spread_now": _f(rec.get("spread_now"))}
    if not rev or rec.get("revision") != rev.get("id"):
        return None
    press = rec.get("pressure") or {}
    shown = [c for c in rec.get("circuits") or []
             if c.get("delta") or c.get("note") or (press and abs(c.get("expected", c["new"]) - c["new"]) >= 0.03)]
    pump = rec.get("pump") or {}
    return {
        "balanced": False, "goal": t(GOAL_DE.get(rec.get("goal"), rec.get("goal"))), "goal_key": rec.get("goal"),
        "bottleneck": rec.get("bottleneck"),
        "spread_now": _f(rec.get("spread_now")), "spread_after": _f(rec.get("spread_after")),
        "spread_full": _f(rec.get("spread_full")), "supply_change": _f(rec.get("supply_change")),
        "supply_change_full": _f(rec.get("supply_change_full")), "total_now": _f(rec.get("total_now")),
        "total_after": _f(rec.get("total_after")), "throttled": rec.get("throttled", 0), "opened": rec.get("opened", 0),
        "pressure": bool(press),
        "circuits": [{"circuit": c["circuit"], "room": c.get("room"), "now": _f(c.get("now")), "new": _f(c.get("new")),
                      "delta": _f(c.get("delta")), "expected": _f(c.get("expected", c.get("new"))),
                      "note": t(c["note"]) if c.get("note") else ""} for c in shown],
        "order": list(rec.get("order") or []),
        "rooms": [{"room": r, "now": _f(v.get("now")), "predicted": _f(v.get("predicted"))}
                  for r, v in (rec.get("rooms") or {}).items()],
        "pump": {"advise": bool(pump.get("advise")), "binding": bool(pump.get("binding")),
                 "reason": t(pump["reason"]) if pump.get("reason") else "", "gain_measured": bool(pump.get("gain_measured"))},
    }


MODE_DE = {"storage": N_("Speicherplan"), "C": N_("Regler C"), "mixed": N_("beide im Wechsel"), "unknown": N_("nicht aufgezeichnet")}
ROOM_VERDICT = {"collecting": N_("sammelt noch"), "still": N_("wie erwartet kaum verändert"), "moved": N_("anders verändert als erwartet"),
                "too_small": N_("Erwartung zu klein zum Messen"), "as_expected": N_("wie erwartet"), "stronger": N_("stärker als erwartet"),
                "weaker": N_("schwächer als erwartet"), "no_effect": N_("keine Wirkung messbar"), "opposite": N_("in die andere Richtung")}
VALVE_VERDICT = {"collecting": N_("sammelt noch"), "": "", "too_small": N_("zu klein zum Messen"), "as_read": N_("passt zur Ablesung"),
                 "not_as_read": N_("passt nicht zur Ablesung"), "no_reference": N_("nicht prüfbar: zu wenige unveränderte Kreise")}


def _modes(counts: Dict[str, int]) -> str:
    return ", ".join(f"{t(MODE_DE.get(m, m))} {n}" for m, n in sorted(counts.items())) or "–"


def _compare_text(c: Dict[str, Any]) -> str:
    """The outcome in one or two sentences."""
    if not c["enough"]:
        return t("Es fehlen noch Nächte: vorher {b}, nachher {a}, nötig sind je {n}.", b=c["nights_before"], a=c["nights_after"], n=c["need"])
    r = c["rms"]
    nums = t("Mittlere Abweichung der Räume vom Mittel: vorher {b} K, erwartet {e} K, gemessen {a} ± {se} K.",
             b=num(r["before"], 2), e=num(r["expected"], 2), a=num(r["after"], 2), se=num(r["se"], 2))
    head = {"better": t("Die Räume liegen jetzt näher beieinander."), "worse": t("Die Räume liegen jetzt weiter auseinander."),
            "same": t("Kein sicherer Unterschied."),
            "mode_changed": t("Nicht sicher zuzuordnen, denn vorher und nachher heizte nicht derselbe Regler.")}[c["verdict"]]
    if not c.get("measurable"):
        head += " " + t("Die Verstellung war zu klein oder zu gleichmäßig, um ihre Wirkung zu messen.")
    return f"{head} {nums}"


def _learned_text(c: Dict[str, Any]) -> str:
    le = c.get("learned")
    if not le:
        return ""
    if not le["clear"]:
        return t("Wie gut das Modell die Wirkung trifft, lässt sich daraus noch nicht ablesen.")
    out = t("Von der erwarteten Wirkung kamen {p} ± {s} % an.", p=num(100 * le["share"], 0), s=num(100 * le["se"], 0))
    if le["open_end"]:
        return out + " " + t("Die Räume gleichen sich untereinander stark aus (Kopplung über {k} W/m²K).", k=num(le["coupling_lo"], 0))
    return out + " " + t("Am besten passt eine Kopplung der Räume von {k} W/m²K (möglich: {lo} bis {hi}). Die Empfehlung rechnet mit {g}.",
                         k=num(le["coupling"], 0), lo=num(le["coupling_lo"], 0), hi=num(le["coupling_hi"], 0), g=3)


def _hints(c: Dict[str, Any]) -> List[str]:
    """What makes the comparison less certain."""
    out = []
    if not c["same_mode"]:
        out.append(t("Vorher und nachher heizte nicht derselbe Regler (vorher: {b}; nachher: {a}). Bleib nach dem Verstellen beim selben Regler.",
                     b=_modes(c["count_before"]), a=_modes(c["count_after"])))
    if c.get("valve_changed"):
        out.append(t("Das Rücklaufventil war vorher {b} % und nachher {a} % der Zeit offen.", b=num(100 * c["valve_before"], 0), a=num(100 * c["valve_after"], 0)))
    if c.get("all_read") is False:
        out.append(t("Nach dem Verstellen wurden nicht alle Kreise neu abgelesen."))
    if c.get("rooms") and not c.get("frozen"):
        out.append(t("Die Erwartung ist nachträglich berechnet, denn beim Speichern dieses Stands gab es sie noch nicht."))
    return out


def compare_view(data: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """0.128.0 (under trial): test change and before/after comparison; None while switched off."""
    if not config.BALANCE_COMPARE:
        return None
    from .. import balance_compare as bc
    try:
        test, found = bc.proposal(data), bc.comparisons(data)
    except Exception:                                            # noqa: BLE001 – the page stays usable
        LOGGER.warning("Before/after comparison failed", exc_info=True)
        return {"error": True, "test": None, "states": []}
    now = bc.mode_now()
    # no further test while the last change still gathers nights, or once one has shown what the model is worth
    if found and (not found[0]["enough"] or any((c.get("learned") or {}).get("clear") for c in found)):
        test = None
    if test:
        test = dict(test, mode_text=t(MODE_DE[now]))
    states = [{"revision": c["revision"], "base": c["base"], "since": c["since"], "note": c["note"], "text": _compare_text(c),
               "learned": _learned_text(c), "hints": _hints(c), "verdict": c.get("verdict", "collecting"),
               "nights_before": c["nights_before"], "nights_after": c["nights_after"], "need": c["need"], "enough": c["enough"],
               "modes_before": _modes(c["count_before"]), "modes_after": _modes(c["count_after"]),
               "outdoor_before": c.get("outdoor_before"), "outdoor_after": c.get("outdoor_after"),
               "spread": c.get("spread"), "rms": c.get("rms"), "supply": c.get("supply"), "supply_expected": c.get("supply_expected"),
               "rooms": [dict(r, text=t(ROOM_VERDICT[r["verdict"]])) for r in c["rooms"]],
               "circuits": [{"circuit": r["circuit"], "room": r["room"], "before": r["before"], "after": r["after"], "implied": r.get("implied"),
                             "verdict": r.get("verdict", ""), "text": t(VALVE_VERDICT[r.get("verdict", "")]) if r.get("verdict") else ""}
                            for r in c["circuits"] if r["turned"]]} for c in found]
    return {"test": test, "states": states}


def circuits_view() -> Dict[str, Any]:
    from .. import balance_job as bj
    try:
        data = bj.load()
        setup = bj.setup_with_revision(data)
    except Exception:                                            # noqa: BLE001 – a broken store
        LOGGER.warning("balance store unreadable", exc_info=True)
        return {"configured": False, "error": True}
    if setup is None:
        return {"configured": False, "edit": edit_view(data)}
    rev = bj.current_revision(data) or {}
    summ = data.get("summary") or {}
    return {
        "configured": True, "phase": bj.phase(data), "revision": rev.get("id"), "since": rev.get("since"),
        "last_run": data.get("last_run"), "run_requested": os.path.exists(bj.flag_path()),
        "summary": {"nights": summ.get("nights"), "spread": _f(summ.get("spread")), "mean_bias": _f(summ.get("mean_bias")),
                    "energy_pct": _f((summ.get("energy_ratio") or 0) * 100, 0) if summ.get("energy_ratio") else None},
        "recommendation": recommendation(data, rev), "pressure_text": pressure_text(data),
        "rooms": rooms(data, setup), "distributors": circuits(data, setup), "nights": nights(data),
        "trend": trend(data, setup), "room_source": room_source(summ),
        "revisions": [{"id": r["id"], "since": r.get("since"), "note": r.get("note", ""),
                       "sum_lpm": _f(sum((r.get("flows") or {}).values()))} for r in reversed(data.get("revisions") or [])],
        "settle_hours": bj.SETTLE_HOURS, "compare": compare_view(data),
        "edit": edit_view(data),
        "transfer": transfer_view(data, setup),
    }


# ---------------------------------------------------------------------------- 0.67.0: editing
def _records(df: Any) -> List[Dict[str, Any]]:
    out = []
    for rec in df.to_dict("records"):
        out.append({k: (None if isinstance(v, float) and v != v else (v.item() if hasattr(v, "item") else v))
                    for k, v in rec.items()})
    return out


def edit_view(data: Dict[str, Any]) -> Dict[str, Any]:
    """What the edit forms of the Heizkreise page need: the setup tables, the settings, the reading
    form, the goal and the night locks."""
    from .. import balance
    from .. import balance_csv as bc
    from .. import balance_job as bj
    setup = bj.setup_of(data)
    work = bj.setup_with_revision(data)
    rev = bj.current_revision(data) or {}
    rec = data.get("recommendation") or {}
    by = {c["circuit"]: c for c in rec.get("circuits", [])} if rec.get("revision") == rev.get("id") else {}
    reading = [{"Kreis": c.name, "Raum": c.room, "bisher": _f(c.flow_lpm),
                "verstellt": bool(by.get(c.name, {}).get("delta")),
                "abgelesen": _f(by.get(c.name, {}).get("expected", by.get(c.name, {}).get("new", c.flow_lpm))),
                "voll offen": bool(c.fully_open)} for c in (work.circuits if work else [])]
    goal = str(data.get("goal") or balance.DEFAULT_GOAL)
    return {
        "first": not data.get("revisions"),
        "columns": {"rooms": bc.ROOM_COLS, "circuits": bc.CIRCUIT_COLS, "dists": bc.DIST_COLS},
        "roles": list(bc.ROLE_DE.values()),
        "rooms": _records(bc.rooms_frame(setup)), "circuits": _records(bc.circuits_frame(setup)),
        "dists": _records(bc.dists_frame(setup)),
        "settings": {"pump_speed_pct": setup.pump_speed_pct if setup else None,
                     "pump_speed_max_pct": setup.pump_speed_max_pct if setup else None,
                     "pump_flow_gain": setup.pump_flow_gain if setup else None,
                     "night_start": setup.night_start if setup else "00:00",
                     "night_end": setup.night_end if setup else "06:00"},
        "backfill_days": bj.BACKFILL_DAYS,
        "reading": reading,
        "goal": goal, "goals": [{"key": k, "label": t(GOAL_DE[k]), "help": t(bc.GOAL_HELP[k])} for k in GOAL_DE],
    }


def _edit(change: Callable[..., Dict[str, Any]]) -> Callable[..., Dict[str, Any]]:
    """0.133.1: one change of the store at a time (:func:`floortwin.balance_job.editing`)."""
    @functools.wraps(change)
    def alone(*args: Any, **kwargs: Any) -> Dict[str, Any]:
        from .. import balance_job as bj
        with bj.editing():
            return change(*args, **kwargs)
    return alone


def _load() -> Tuple[Any, Dict[str, Any]]:
    from .. import balance_job as bj
    return bj, bj.load()


def setup_from_body(body: Dict[str, Any]) -> Tuple[Any, List[str], Dict[str, Any]]:
    """(setup, problems, since) from the edited tables; raises ValueError on a wrong shape."""
    import pandas as pd
    from .. import balance_csv as bc
    tables = {}
    for key, cols in (("rooms", bc.ROOM_COLS), ("circuits", bc.CIRCUIT_COLS), ("dists", bc.DIST_COLS)):
        rows = body.get(key)
        if not isinstance(rows, list) or not all(isinstance(r, dict) for r in rows):
            raise ValueError(f"{key}: Tabelle erwartet")
        tables[key] = pd.DataFrame([{c: r.get(c) for c in cols} for r in rows], columns=cols)
    s = body.get("settings") if isinstance(body.get("settings"), dict) else {}
    extra = {"pump_speed_pct": bc._num(s.get("pump_speed_pct")) or None,
             "pump_speed_max_pct": bc._num(s.get("pump_speed_max_pct")) or None,
             "pump_flow_gain": bc._num(s.get("pump_flow_gain")) or None,
             "night_start": bc._time(s.get("night_start") or "00:00", "00:00"),
             "night_end": bc._time(s.get("night_end") or "06:00", "06:00")}
    setup = bc.setup_from_frames(tables["rooms"], tables["circuits"], tables["dists"], extra)
    return setup, setup.validate(), {"since": bc._date(body.get("since") or "")}


@_edit
def save_setup(body: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    from datetime import datetime, timezone
    try:
        setup, problems, extra = setup_from_body(body or {})
    except ValueError as exc:
        return {"ok": False, "message": t("Ungültige Eingabe: {exc}.", exc=exc)}
    if not setup.rooms or not setup.circuits:
        return {"ok": False, "message": t("Mindestens ein Raum und ein Heizkreis.")}
    if problems:
        return {"ok": False, "message": " ".join(problems)}
    bj, data = _load()
    since = None
    if not data.get("revisions") and extra["since"]:
        since = datetime.combine(extra["since"], datetime.min.time()).astimezone(timezone.utc)
    bj.save_setup(data, setup, since)
    bj.save(data)
    bj.request_run()
    return {"ok": True, "message": t("Gespeichert. Die Nächte werden im nächsten Regelzyklus ausgewertet (≤ 10 min).")}


def parse_csv(text: str) -> Dict[str, Any]:
    """CSV import for the editor: tables and settings, nothing stored."""
    from .. import balance_csv as bc
    try:
        imp = bc.parse_setup_csv(str(text or "").encode("utf-8"))
    except Exception as exc:                                     # noqa: BLE001 – malformed file
        return {"ok": False, "message": t("CSV konnte nicht gelesen werden: {exc}", exc=exc)}
    out: Dict[str, Any] = {"ok": True}
    done = []
    for key, label in (("rooms", N_("{n} Räume")), ("dists", N_("{n} Verteiler")), ("circuits", N_("{n} Heizkreise"))):
        if imp.get(key) is not None:
            out[key] = _records(imp[key])
            done.append(t(label, n=len(imp[key])))
    st = dict(imp.get("settings") or {})
    if "since" in st:
        st["since"] = st["since"].isoformat()
    out["settings"] = st
    if st:
        done.append(t("Einstellungen"))
    out["message"] = (t("Aus der CSV übernommen: {done}. Prüfen und dann „Einrichtung speichern“.", done=", ".join(done))
                      if done else t("In der CSV wurde nichts gefunden."))
    return out


def setup_csv() -> str:
    from .. import balance_csv as bc
    bj, data = _load()
    setup = bj.setup_of(data)
    if setup is None:
        from .. import balance
        setup = balance.Setup()
    return bc.setup_to_csv(setup)


@_edit
def set_goal(body: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    goal = str((body or {}).get("goal") or "")
    if goal not in GOAL_DE:
        return {"ok": False, "message": t("Unbekanntes Ziel.")}
    bj, data = _load()
    if bj.setup_of(data) is None:
        return {"ok": False, "message": t("Erst die Einrichtung speichern.")}
    data["goal"] = goal
    bj.refresh_recommendation(data)
    bj.save(data)
    return {"ok": True, "message": t("Ziel „{goal}“ – Empfehlung neu gerechnet.", goal=t(GOAL_DE[goal]))}


@_edit
def set_locks(body: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    locks = (body or {}).get("locks")
    if not isinstance(locks, list):
        return {"ok": False, "message": t("Ungültige Eingabe.")}
    bj, data = _load()
    known = set((data.get("nights") or {}).keys())
    for item in locks:
        if not isinstance(item, dict) or str(item.get("night")) not in known:
            return {"ok": False, "message": t("Unbekannte Nacht.")}
    for item in locks:
        bj.set_excluded(data, str(item["night"]), bool(item.get("locked")), str(item.get("note") or "")[:200])
    bj.refresh_recommendation(data)
    bj.save(data)
    return {"ok": True, "message": t("Gespeichert – Mittelwerte und Empfehlung sind neu gerechnet.")}


@_edit
def new_reading(body: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    body = body or {}
    rows = body.get("rows")
    bj, data = _load()
    setup = bj.setup_with_revision(data)
    if setup is None:
        return {"ok": False, "message": t("Erst die Einrichtung speichern.")}
    names = {c.name for c in setup.circuits}
    if not isinstance(rows, list) or {str((r or {}).get("Kreis")) for r in rows if isinstance(r, dict)} != names:
        return {"ok": False, "message": t("Die Ablesung muss jeden Heizkreis genau einmal enthalten.")}
    flows, fully, adjusted = {}, [], []
    for r in rows:
        try:
            v = float(str(r.get("abgelesen")).replace(",", "."))
        except (TypeError, ValueError):
            return {"ok": False, "message": t("Kreis {name}: Durchfluss fehlt.", name=r.get("Kreis"))}
        if not v > 0:
            return {"ok": False, "message": t("Kreis {name}: Durchfluss muss > 0 sein.", name=r.get("Kreis"))}
        if v > MAX_FLOW_LPM:
            return {"ok": False, "message": t("Kreis {name}: mehr als {max} l/min sind für einen Heizkreis nicht möglich.",
                                              name=r.get("Kreis"), max=f"{MAX_FLOW_LPM:.0f}")}
        flows[str(r["Kreis"])] = v
        if r.get("voll offen"):
            fully.append(str(r["Kreis"]))
        if r.get("verstellt"):
            adjusted.append(str(r["Kreis"]))
    new = bj.new_revision(data, flows, fully, note=str(body.get("note") or "")[:200], adjusted=adjusted,
                          all_read=bool(body.get("all_read")))
    bj.save(data)
    return {"ok": True, "message": t("Stand {id} gespeichert. Einschwingen {h} h, danach wird wieder beobachtet.",
                                     id=new["id"], h=bj.SETTLE_HOURS)}


# ---------------------------------------------------------------------------- 0.70.0: import / export
def _day(ts: Any) -> str:
    from datetime import datetime
    try:
        return datetime.fromtimestamp(float(ts)).strftime("%d.%m.%Y")
    except (TypeError, ValueError):
        return ""


def transfer_view(data: Dict[str, Any], setup: Any) -> Dict[str, Any]:
    """The CSV history import of the heating circuits (files, series, mapping, status) and the
    export state – what the old page's "Import und Export" showed."""
    from datetime import datetime
    from .. import balance_import as bi
    from .. import location
    from . import jobs
    labels = bi.targets(setup)
    files = [{"key": f["key"], "name": f["name"], "source": f["source"], "mb": _f(f["bytes"] / 1e6, 2),
              "use": bool(f["use"])} for f in bi.list_files()]
    analysis = bi.load_analysis() or {}
    mapping = bi.load_mapping(analysis) if analysis.get("series") else {}
    series = []
    for r in analysis.get("series") or []:
        m = mapping.get(r["id"]) or {}
        ent = m.get("entity") or ""
        series.append({"id": r["id"], "use": bool(m.get("use")) and ent in labels, "entity": ent if ent in labels else "",
                       "unit": r.get("unit") or "", "from": _day(r["from"]), "to": _day(r["to"]),
                       "points": r["points"], "min": _f(r.get("min")), "max": _f(r.get("max")),
                       "files": ", ".join(r.get("files") or [])})
    man = bi.load_manifest() or {}
    ents = man.get("entities") or {}
    manifest = None
    if ents:
        manifest = {"count": len(ents), "of": len(labels), "from": _day(min(v["from"] for v in ents.values())),
                    "to": _day(max(v["to"] for v in ents.values())), "left": data.get("import_left"),
                    "missing": [f"{lab} ({e})" for e, lab in labels.items() if e not in ents]}
    since = None
    revs = data.get("revisions") or []
    if revs:
        try:
            since = datetime.fromisoformat(revs[0]["since"]).astimezone(location.tz()).date().isoformat()
        except (KeyError, TypeError, ValueError):
            since = None
    raw = jobs.state("balance_raw")
    return {"files": files, "series": series, "targets": [[e, lab] for e, lab in labels.items()],
            "analysed_at": analysis.get("analysed_at"), "manifest": manifest, "since": since,
            "raw": {"running": raw.get("running"), "ok": raw.get("ok"), "message": raw.get("message"),
                    "ready": jobs.payload("balance_raw") is not None}}


def _setup_or_error() -> Tuple[Any, Any, Optional[Dict[str, Any]]]:
    from .. import balance_job as bj
    data = bj.load()
    setup = bj.setup_with_revision(data)
    if setup is None:
        return data, None, {"ok": False, "message": t("Erst die Heizkreise einrichten.")}
    return data, setup, None


def import_select(body: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    from .. import balance_import as bi
    key = str((body or {}).get("key") or "")
    if key not in {f["key"] for f in bi.list_files()}:
        return {"ok": False, "message": t("Datei nicht gefunden.")}
    sel = bi.load_selection()
    sel[key] = bool((body or {}).get("use"))
    bi.save_selection(sel)
    return {"ok": True, "message": ""}


def import_delete(body: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    from .. import balance_import as bi
    name = str((body or {}).get("name") or "")
    if name not in {f["name"] for f in bi.list_files() if f["source"] == "upload"}:
        return {"ok": False, "message": t("Datei nicht gefunden (Dateien aus dem Datenimport-Ordner werden hier nie gelöscht).")}
    bi.remove_file(name)
    return {"ok": True, "message": t("{name} gelöscht.", name=name)}


def import_analyse() -> Dict[str, Any]:
    from .. import balance_import as bi
    _data, setup, err = _setup_or_error()
    if err:
        return err
    if not any(f["use"] for f in bi.list_files()):
        return {"ok": False, "message": t("Keine Datei ausgewählt.")}
    try:
        res = bi.analyse(setup)
    except Exception as exc:                                     # noqa: BLE001 – shown, never fatal
        LOGGER.warning("Heating-circuit import analysis failed", exc_info=True)
        return {"ok": False, "message": t("Einlesen fehlgeschlagen: {exc}", exc=exc)}
    from .settings import unreadable
    return {"ok": True, "message": t("{n} Reihen in {files} Dateien gefunden.", n=len(res["series"]), files=len(res["layouts"]))
            + unreadable(res["layouts"])}


def import_apply(body: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    from .. import balance_import as bi
    from .. import balance_job as bj
    _data, setup, err = _setup_or_error()
    if err:
        return err
    analysis = bi.load_analysis() or {}
    ids = {r["id"] for r in analysis.get("series") or []}
    if not ids:
        return {"ok": False, "message": t("Erst die Dateien einlesen.")}
    labels = bi.targets(setup)
    given = (body or {}).get("mapping")
    if not isinstance(given, dict):
        return {"ok": False, "message": t("Zuordnung fehlt.")}
    mapping = {}
    for sid in ids:
        m = given.get(sid) if isinstance(given.get(sid), dict) else {}
        ent = str(m.get("entity") or "")
        if ent and ent not in labels:
            return {"ok": False, "message": t("Unbekannter Fühler für {sid}: {ent}", sid=sid, ent=ent)}
        mapping[sid] = {"use": bool(m.get("use")) and bool(ent), "entity": ent}
    man = bi.apply(mapping)
    bj.request_run()
    return {"ok": True, "message": t("{n} Fühler übernommen – die Nächte erscheinen mit dem nächsten Regelzyklus unter „Nächte“ "
                                     "(bis zu 60 je Lauf).", n=len(man["entities"]))}


def import_clear() -> Dict[str, Any]:
    from .. import balance_import as bi
    bi.clear()
    return {"ok": True, "message": t("Import zurückgenommen.")}


@_edit
def set_since(body: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    from datetime import date
    from .. import balance_job as bj
    data, _setup, err = _setup_or_error()
    if err:
        return err
    try:
        day = date.fromisoformat(str((body or {}).get("since") or ""))
    except ValueError:
        return {"ok": False, "message": t("Datum fehlt oder ist ungültig.")}
    try:
        bj.set_initial_since(data, day)
    except ValueError as exc:
        return {"ok": False, "message": str(exc)}
    bj.refresh_recommendation(data)
    bj.save(data)
    bj.request_run()
    return {"ok": True, "message": t("Gespeichert – betroffene Nächte werden mit dem nächsten Regelzyklus ausgewertet.")}


def export_zip() -> bytes:
    from .. import balance_job as bj
    from ..balance_csv import export_zip as build
    return build(bj.load())


def _raw_export() -> tuple:
    from .. import balance_import as bi
    from .. import balance_job as bj
    from ..balance_csv import export_zip as build
    from ..ha import create_ha_client
    data = bj.load()
    raw = bj.raw_nights(bi.wrap(create_ha_client()), data)
    return True, t("ZIP mit Rohdaten bereit ({n} Nächte).", n=len(raw)), build(data, raw)


def start_raw_export() -> Dict[str, Any]:
    from . import jobs
    _data, _setup, err = _setup_or_error()
    if err:
        return err
    return jobs.start("balance_raw", _raw_export, t("Lese die Nächte aus dem Home-Assistant-Verlauf – dauert je "
                                                    "Nacht einige Sekunden."))
