"""Views and actions for the "Einstellungen" page of the web dashboard (0.67.0).

- Einrichtung: start values from house data (``wizard``) with a live preview that writes nothing,
  and "Übernehmen" (options through the Supervisor, ``two_node_params_source = auto``);
- Datenimport: the files, the analysis, the column mapping, the job status and the manifest
  (``influx_import`` / ``import_job``); 0.94.0: one upload for everything – FloorTwin's own fit grid
  is recognised and goes to the nightly fit's start data (``seed/``);
- the "Vergessen abschalten" hint of the COP map.

Uploads arrive as the raw request body (``application/octet-stream``) and are streamed to disk by
the server; this module only checks names and stores the file.
"""

from __future__ import annotations

import logging
import math
import os
import re
from collections import Counter
from typing import Any, Dict, List, Optional, Tuple

from .. import config, i18n
from .data import _f, last_cycle
from .model import auto_params
from ..i18n import N_, t

LOGGER = logging.getLogger(__name__)

# key, label, kind, limits (min, max, step) or None, help  – the same fields as the old page
FIELDS: List[Tuple[str, str, str, Optional[Tuple[float, float, float]], str]] = [
    ("heat_load_kw", N_("Heizlast bei NAT (kW)"), "num", (1.0, 40.0, 0.5), N_("Aus der Heizlastberechnung (ganzes Haus).")),
    ("nat_c", N_("Norm-Außentemperatur NAT (°C)"), "num", (-25.0, 0.0, 1.0), N_("Auslegungstemperatur des Standorts, z. B. −12 °C.")),
    ("design_indoor_c", N_("Raumtemperatur der Heizlastberechnung (°C)"), "num", (16.0, 24.0, 0.5),
     N_("Meist 20 °C – nicht die heutige Soll-Raumtemperatur.")),
    ("heated_area_m2", N_("Beheizte Wohnfläche (m²)"), "num", (20.0, 1000.0, 5.0), ""),
    ("floor_area_m2", N_("Fläche mit Fußbodenheizung (m²)"), "num", (10.0, 1000.0, 5.0), ""),
    ("screed_cm", N_("Estrichdicke (cm)"), "num", (2.0, 12.0, 0.5), N_("Zementestrich über den Rohren, üblich 4,5–7 cm.")),
    ("covering", N_("Bodenbelag (überwiegend)"), "sel", None, ""),
    ("construction", N_("Bauweise"), "sel", None, N_("Holzständerhäuser mit Estrichböden sind thermisch schwerer, als man denkt.")),
    ("hp_kw", N_("Nennwärmeleistung der Wärmepumpe (kW)"), "num", (1.0, 40.0, 0.5), ""),
    ("flow_lpm", N_("Durchfluss Heizkreis (l/min)"), "num", (2.0, 60.0, 0.5), ""),
    ("fireplace_kw", N_("Kamin-Nennleistung (kW, 0 = keiner)"), "num", (0.0, 20.0, 0.5), ""),
    ("glazing", N_("Fensterflächen Richtung Sonne"), "sel", None, ""),
    ("pv_south_kwp", N_("PV nach Süd, Ost und West (kWp)"), "num", (0.0, 200.0, 0.1), N_("0 = keine PV. Nur die Module, die dein PV-Sensor misst. Daraus und aus der Jahreszeit folgt, wie viel Sonnenwärme zu 1 kW PV gehört.")),
    ("pv_north_kwp", N_("PV nach Nord (kWp)"), "num", (0.0, 200.0, 0.1), N_("Bringt im Winter wenig, im Sommer fast so viel wie ein Süddach.")),
]
WZ_PARAMS = ("u", "cs", "r", "cr", "gpv", "gfp", "q0", "s0", "eta", "flow_lpm", "p_max_kw")
UPLOAD_MAX_BYTES = 1 << 30           # 1 GB per file
IMPORT_EXT = (".csv", ".gz", ".zip", ".txt")
SEED_EXT = (".gz", ".csv")


def _choices() -> Dict[str, List[str]]:
    from .. import wizard
    return {"covering": list(wizard.COVERINGS), "construction": list(wizard.CONSTRUCTION),
            "glazing": list(wizard.GLAZING)}


def house(values: Optional[Dict[str, Any]]) -> Any:
    """``HouseData`` from form values; numbers are clamped to the field limits, unknown choices
    fall back to the default, unknown keys are ignored."""
    from .. import wizard
    base = wizard.house_defaults()
    values = values if isinstance(values, dict) else {}
    choices = _choices()
    for key, _label, kind, limits, _help in FIELDS:
        if key not in values:
            continue
        v = values[key]
        if kind == "num":
            try:
                x = float(str(v).replace(",", "."))
            except (TypeError, ValueError):
                continue
            if x != x:
                continue
            base[key] = min(max(x, limits[0]), limits[1])
        elif str(v) in choices[key]:
            base[key] = str(v)
    return wizard.HouseData(**base)


def wizard_form() -> Dict[str, Any]:
    from .. import wizard
    defaults = wizard.house_defaults()
    choices = _choices()
    return {"fields": [{"key": k, "label": t(label), "kind": kind, "min": lim[0] if lim else None,
                        "max": lim[1] if lim else None, "step": lim[2] if lim else None, "help": t(hlp) if hlp else "",
                        "options": choices.get(k),
                        "option_labels": [t(o) for o in choices[k]] if k in choices else None, "default": defaults[k]} for k, label, kind, lim, hlp in FIELDS],
            "has_fitted": bool(auto_params())}


def _current_model() -> Any:
    from .. import model as tn
    from .model import config_params
    cp = config_params()
    return tn.TwoNodeParams(**{k: v for k, v in cp.items() if k in ("cr", "cs", "r", "u", "gpv", "bl", "gfp", "q0", "s0", "eta")},
                            flow_lpm=float(config.TWO_NODE_FLOW_LPM), p_max=float(config.TWO_NODE_P_MAX_KW))


def wizard_preview(values: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    """The old page's tables and charts for these house data; writes nothing."""
    from .. import report as rep
    from .. import wizard
    h = house(values)
    new = wizard.estimate(h)
    p_new, p_cur = wizard.to_model(new), _current_model()
    auto = auto_params() or {}
    rows = []
    for k in WZ_PARAMS:
        info = rep.PARAM_INFO.get(k, ({"flow_lpm": N_("Durchfluss"), "p_max_kw": N_("WP-Leistung max.")}.get(k, k),
                                      {"flow_lpm": "l/min", "p_max_kw": "kW"}.get(k, ""), ""))
        rows.append({"key": k, "name": t(info[0]), "unit": info[1], "new": new[k],
                     "current": _f(getattr(config, f"TWO_NODE_{k.upper()}"), 4),
                     "fit": _f(auto[k], 4) if k in auto else None})
    target = float((last_cycle() or {}).get("target") or 21.0)
    c_new, c_cur = wizard.heating_curve(p_new, target), wizard.heating_curve(p_cur, target)
    s_new, s_cur = wizard.step_room(p_new), wizard.step_room(p_cur)
    r2 = lambda xs, d=2: [None if x is None else _f(x, d) for x in xs]          # noqa: E731
    return {"house": h.__dict__, "params": rows, "has_fitted": bool(auto),
            "checks": [{"name": t(c["Prüfung"]), "value": i18n.dec(c["Wert"]), "usual": t(c["üblich"]), "ok": c["ok"] == "✓"}
                       for c in wizard.checks(p_new, h)],
            "target": _f(target, 1),
            "curve": {"outdoor": [float(x) for x in c_new["outdoor"]], "supply_new": r2(c_new["supply"], 1),
                      "supply_cur": r2(c_cur["supply"], 1), "load_new": r2(c_new["load_kw"]), "load_cur": r2(c_cur["load_kw"])},
            "step": {"hours": r2(s_new["hours"]), "new": r2(s_new["room_k"], 3), "cur": r2(s_cur["room_k"], 3)}}


def wizard_apply(body: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    from .. import supervisor
    from .. import wizard
    h = house((body or {}).get("house"))
    new = wizard.estimate(h)
    # 0.56.0: also "auto", so the nightly fit takes over from these start values once it has run
    ok, msg = supervisor.save_options(dict(wizard.to_options(new), two_node_params_source="auto",
                                       **{k: getattr(h, k) for k in wizard.PV_OPTIONS}))
    if ok:
        config.load()
    return {"ok": bool(ok), "message": msg}


# ---------------------------------------------------------------------------- data import
def _month_classes(day_classes: Dict[str, str]) -> Dict[str, Any]:
    names = {"heating": N_("Heiztage"), "cooling": N_("Kühltage"), "neutral": N_("neutral"), "not_suitable": N_("neutral")}
    count: Counter = Counter()
    for day, cls in day_classes.items():
        count[(str(day)[:7], names.get(cls, "neutral"))] += 1
    months = sorted({m for m, _ in count})
    return {"months": months,
            "series": [{"name": t(n), "values": [count.get((m, n), 0) for m in months]}
                       for n in (N_("Heiztage"), N_("Kühltage"), N_("neutral"))]}


def import_view() -> Dict[str, Any]:
    from .. import import_job
    from .. import influx_import as ii
    from ..import_texts import DERIVE, LABELS, STEP_DE, _dt, check_texts, option_label
    analysis = ii.load_analysis() or {}
    mapping = ii.load_mapping() if analysis.get("series") else {}
    assign = mapping.get("assign") or {}
    series = []
    for r in analysis.get("series") or []:
        a = assign.get(r["id"]) or {}
        series.append({"id": r["id"], "unit": r.get("unit") or "", "from": _dt(r.get("from")), "to": _dt(r.get("to")),
                       "points": r.get("points"), "gaps": r.get("gaps"), "outliers": r.get("outliers"),
                       "target": a.get("target") if a.get("target") in ii.TARGETS else "",
                       "factor": float(a.get("factor") or 1.0),
                       "weight": float(a.get("weight") if a.get("weight") is not None else 1.0)})
    status = import_job.load_status()
    man = ii.load_manifest()
    out: Dict[str, Any] = {
        "files": ii.list_files(), "series": series,
        "targets": [{"key": tg, "label": option_label(tg)} for tg in ii.TARGETS],
        "derive": [{"key": k, "label": t(v), "on": bool((mapping.get("derive") or {}).get(k, True))} for k, v in DERIVE.items()],
        "rt_method": mapping.get("rt_method", "mean"), "heating_only": bool(mapping.get("heating_only", True)),
        "valve": dict(ii.VALVE_DEFAULTS, **(mapping.get("valve") or {})),
        "saved_at": (mapping.get("saved_at") or "")[:16].replace("T", " "),
        "has_valve_option": bool(ii.option_entity("return_valve_entities")),
        "apply_requested": os.path.exists(import_job.flag_path()),
        "status": None, "manifest": None,
        "cop_half_life_days": float(config.COP_HALF_LIFE_DAYS or 0),
        "seed_files": _seed_files(),
    }
    if status:
        out["status"] = {"state": t({"requested": N_("angefordert"), "running": N_("läuft"), "done": N_("fertig"),
                                     "error": N_("Fehler")}.get(status.get("state"), status.get("state") or "")),
                         "steps": [{"step": t(STEP_DE.get(s["step"], s["step"])), "ok": bool(s.get("ok")),
                                    "note": t(str(s.get("reason") or ""))} for s in status.get("steps", [])]}
    if man:
        vinfo = (man.get("targets") or {}).get("return_valve_entities") or {}
        valve = None
        if vinfo.get("open_share") is not None:
            ag = vinfo.get("agreement") or {}
            valve = {"open_pct": _f(100 * vinfo["open_share"], 0),
                     "mostly_open": float(vinfo["open_share"]) > ii.VALVE_MOSTLY_OPEN,
                     "cold_c": float((mapping.get("valve") or {}).get("cold_c", ii.VALVE_DEFAULTS["cold_c"])),
                     "agreement": {"hours": _f(ag["minutes"] / 60, 0), "agree_pct": _f(100 * ag["agree"], 0),
                                   "open_real_pct": _f(100 * ag["open_real"], 0),
                                   "open_derived_pct": _f(100 * ag["open_derived"], 0)} if ag else None}
        ha = man.get("ha") or {}                          # 0.106.1: from here on Home Assistant itself
        ha = {tg: float(h["from"]) for tg, h in ha.items()
              if h.get("from") and h.get("entity") == ii.option_entity(tg)}
        out["manifest"] = {
            "from": _dt(man.get("from")), "to": _dt(man.get("to")), "days_heating": man.get("days_heating", 0),
            "days_cooling": man.get("days_cooling", 0), "days_neutral": man.get("days_neutral", 0),
            "targets": [{"name": t(LABELS.get(tg, tg)), "entity": info.get("entity") or "", "from": _dt(info.get("from")),
                         "to": _dt(info.get("to")), "points": info.get("points"),
                         "ha_from": _dt(ha[tg]) if tg in ha else "",
                         "source": t(info["derived_from"]) if info.get("derived_from") else ", ".join(info.get("columns") or []),
                         "outliers": info.get("outliers", 0)} for tg, info in sorted((man.get("targets") or {}).items())],
            "ha_known": "ha" in man, "check": check_texts(man.get("check") or {}),
            "valve": valve, "months": _month_classes(man.get("day_classes") or {})}
        from .. import import_areas
        out["manifest"]["areas"] = import_areas.view()
    return out


def _seed_dir() -> str:
    from .. import fit as tf
    return os.path.join(tf.data_dir(), "seed")


def _seed_files() -> List[Dict[str, Any]]:
    from .. import influx_import as ii
    return ii.list_files(_seed_dir())


def mapping_from_body(body: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """Validate the mapping the page sends; None when it does not fit the stored analysis."""
    from .. import influx_import as ii
    analysis = ii.load_analysis() or {}
    ids = {r["id"] for r in analysis.get("series") or []}
    raw = body.get("assign")
    if not ids or not isinstance(raw, dict):
        return None
    assign: Dict[str, Dict[str, Any]] = {}
    for sid, a in raw.items():
        if sid not in ids or not isinstance(a, dict):
            return None
        tg = a.get("target") or None
        if tg is not None and tg not in ii.TARGETS:
            return None
        try:
            factor = float(a.get("factor", 1.0) or 1.0)
            weight = float(a.get("weight", 1.0) if a.get("weight") is not None else 1.0)
        except (TypeError, ValueError):
            return None
        if not (0 <= factor < math.inf and 0 <= weight < math.inf):          # NaN fails, too
            return None
        assign[sid] = {"target": tg, "factor": factor, "weight": weight}
    for sid in ids - set(assign):
        assign[sid] = {"target": None, "factor": 1.0, "weight": 1.0}
    derive_in = body.get("derive") if isinstance(body.get("derive"), dict) else {}
    valve = dict(ii.VALVE_DEFAULTS)
    for k, v in (body.get("valve") or {}).items() if isinstance(body.get("valve"), dict) else []:
        if k in valve:
            try:
                valve[k] = type(ii.VALVE_DEFAULTS[k])(float(v))
            except (TypeError, ValueError, OverflowError):
                return None
    return {"assign": assign, "rt_method": "median" if body.get("rt_method") == "median" else "mean",
            "derive": {k: bool(derive_in.get(k, True)) for k in ("defrost", "fireplace", "dhw", "thermal", "valve")},
            "heating_only": bool(body.get("heating_only", True)), "valve": valve}


def import_save(body: Optional[Dict[str, Any]], apply: bool = False) -> Dict[str, Any]:
    from .. import import_job
    from .. import influx_import as ii
    m = mapping_from_body(body or {})
    if m is not None:
        m["separated"] = ii.load_mapping().get("separated") or []          # 0.108.0: chosen in its own list
    if m is None:
        return {"ok": False, "message": t("Zuordnung passt nicht zur Analyse – bitte neu analysieren.")}
    if apply and not (body or {}).get("confirm"):
        return {"ok": False, "message": t("Bitte „Ja, alle Berechnungen neu lernen“ anhaken.")}
    ii.save_mapping(m)
    if apply:
        import_job.request_apply("apply")
        return {"ok": True, "message": t("Übernahme angefordert – der Regelzyklus baut den Import auf und lernt alles neu.")}
    return {"ok": True, "message": t("Zuordnung gespeichert.")}


def import_remove() -> Dict[str, Any]:
    from .. import import_job
    from .. import influx_import as ii
    if not ii.load_manifest():
        return {"ok": False, "message": t("Es ist kein Import übernommen.")}
    import_job.request_apply("remove")
    return {"ok": True, "message": t("Entfernen angefordert.")}


def import_areas_save(body: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    """0.108.0: keep or separate the import per area; the control loop relearns what changed."""
    from .. import import_job
    from .. import influx_import as ii
    keep = (body or {}).get("keep")
    if not config.IMPORT_AREAS:
        return {"ok": False, "message": t("Die Auswahl je Bereich ist in den Experteneinstellungen ausgeschaltet (import_areas).")}
    if not isinstance(keep, list) or not set(map(str, keep)) <= set(ii.AREAS):
        return {"ok": False, "message": t("Unbekannter Bereich.")}
    if not ii.load_manifest():
        return {"ok": False, "message": t("Es ist kein Import übernommen.")}
    ii.save_separated(a for a in ii.AREAS if a not in keep)
    if not import_job.areas_open():
        return {"ok": True, "message": t("Keine Änderung.")}
    import_job.request_apply("areas")
    return {"ok": True, "message": t("Auswahl gespeichert. Nur die geänderten Bereiche lernen jetzt neu.")}


def import_analyse() -> Dict[str, Any]:
    from .. import influx_import as ii
    if not ii.list_files():
        return {"ok": False, "message": t("Noch keine Dateien.")}
    try:
        res = ii.analyse()
    except Exception as exc:                                     # noqa: BLE001 – shown, never fatal
        LOGGER.warning("History import analysis failed", exc_info=True)
        return {"ok": False, "message": t("Analyse fehlgeschlagen: {exc}", exc=exc)}
    return {"ok": True, "message": t("{n} Spalten in {files} Dateien gefunden.", n=len(res["series"]), files=len(res["layouts"]))
            + unreadable(res["layouts"])}


def unreadable(layouts: Dict[str, str]) -> str:
    """0.133.1: the files that were left out (before, one broken file stopped the reading of all)."""
    from ..influx_import import UNREADABLE
    names = sorted(n for n, layout in layouts.items() if layout == UNREADABLE)
    return " " + t("Nicht lesbar: {names}.", names=", ".join(names)) if names else ""


def remove_file(body: Optional[Dict[str, Any]], seed: bool = False) -> Dict[str, Any]:
    from .. import influx_import as ii
    name = str((body or {}).get("name") or "")
    folder = _seed_dir() if seed else None
    if not name or name not in {f["name"] for f in ii.list_files(folder)}:
        return {"ok": False, "message": t("Datei nicht gefunden.")}
    ii.remove_file(name, folder)
    return {"ok": True, "message": t("{name} gelöscht.", name=name)}


def forget_off() -> Dict[str, Any]:
    from .. import supervisor
    ok, msg = supervisor.save_options({"cop_half_life_days": 0.0})
    if ok:
        config.load()
    return {"ok": bool(ok), "message": msg}


def upload_target(kind: str, name: str) -> Optional[Tuple[str, str]]:
    """(folder, safe file name) for an upload, or None when the kind or extension is not allowed."""
    from .. import influx_import as ii
    base = os.path.basename(str(name or "")).strip()
    if not base or base.startswith("."):
        return None
    if kind == "import" and base.lower().endswith(IMPORT_EXT):
        return ii.files_dir(), base
    if kind == "seed" and base.lower().endswith(SEED_EXT):
        return _seed_dir(), base
    if kind == "balance" and base.lower().endswith(IMPORT_EXT):      # 0.70.0: heating-circuit history
        from .. import balance_import as bi
        return bi.files_dir(), base
    return None


def place_upload(kind: str, folder: str, name: str) -> str:
    """0.94.0: after an upload – FloorTwin's own fit grid (``two_node_seed.csv.gz``) uploaded as an
    import goes to the nightly fit's ``seed/`` folder.  Returns what happens next (a sentence)."""
    from .. import influx_import as ii
    if kind == "seed":
        return t("Übernahme beim nächsten Fit.")
    if kind == "balance":
        return t("Jetzt „Dateien einlesen“.")
    path = os.path.join(folder, name)
    if ii.file_layout(path) != "fit_grid":
        return t("Jetzt „Analysieren“.")
    low = name.lower()
    if low.endswith(".zip"):
        return t("Das ist ein Fit-Raster in einem ZIP – bitte als .csv oder .csv.gz hochladen.")
    if low.endswith((".csv", ".csv.gz")):
        target = name
    elif low.endswith(".gz"):
        target = name[:-3] + ".csv.gz"            # the fit reads ``seed/*.csv*``
    else:
        target = name + ".csv"
    os.makedirs(_seed_dir(), exist_ok=True)
    os.replace(path, os.path.join(_seed_dir(), target))
    return t("Erkannt als Fit-Raster: liegt bei den Startdaten und wird beim nächsten Fit übernommen.")


# ---------------------------------------------------------------------------- who controls (0.124.0)
# ``storage_mode`` could only be changed in Home Assistant's configuration tab; the owner did not find it.
CONTROL_MODES: List[Tuple[str, str, str]] = [
    ("active", N_("Speicherplan"),
     N_("FloorTwin verschiebt das Heizen in günstige und sonnige Stunden und hält den Raum im Komfortband. Regler C springt nur ein, wenn kein Plan da ist.")),
    ("shadow", N_("Regler C"),
     N_("FloorTwin hält die Raumtemperatur gleichmäßig auf dem Soll, ohne auf Strompreis und PV-Strom zu achten. Der Speicherplan rechnet weiter mit und zeigt, was er tun würde.")),
    ("off", N_("Regler C ohne Speicherplan"),
     N_("Wie Regler C, aber der Speicherplan wird gar nicht berechnet und es werden keine Strompreise abgerufen.")),
]


def control_view() -> Dict[str, Any]:
    """Storage plan or controller C, and the values controller C works with."""
    from .. import ctune
    mode = str(config.STORAGE_MODE)
    kp, ti, slab = ctune.gains()
    values = t("Regler C arbeitet mit Verstärkung {kp}, Nachstellzeit {ti} h und Estrichzeit {slab} h", kp=i18n.num(kp, 1),
               ti=i18n.num(ti, 0), slab=i18n.num(slab, 1))
    rec = ctune.record()
    own = bool(config.CASCADE_AUTOTUNE) and ctune.tuned(rec) is not None
    thrifty = bool(config.CASCADE_COP) and ctune.with_cop(rec) is not None
    return {"mode": mode, "sending": str(config.MODE) == "active",
            "modes": [{"key": k, "label": t(label), "text": t(text)} for k, label, text in CONTROL_MODES],
            "values": values + (t(" (mit Blick auf den Strom abgestimmt).") if thrifty else t(" (selbst abgestimmt).") if own else ".")}


def set_control(body: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    """``{"mode": "active" | "shadow" | "off"}`` – stored as the option ``storage_mode``."""
    from .. import supervisor
    mode = (body or {}).get("mode") if isinstance(body, dict) else None
    if mode not in [k for k, _l, _t in CONTROL_MODES]:
        return {"ok": False, "message": t("Nichts geändert.")}
    ok, msg = supervisor.save_options({"storage_mode": mode})
    if ok:
        config.load()
    return {"ok": bool(ok), "message": msg}


# ---------------------------------------------------------------------------- expert options (0.81.0)
# Home Assistant's configuration tab shows only ``config.BASIC``; every other option is optional
# there and edited here.  0.102.0: (group, often used, fine tuning) – every expert option stands in
# exactly one group (``tests/test_settings_expert.py``); the page shows the fine tuning collapsed.
# 0.113.1: grouped by what an option acts on, not by the module that reads it; the groups stand under areas.
EXPERT_AREAS: List[Tuple[str, List[Tuple[str, Tuple[str, ...], Tuple[str, ...]]]]] = [
    (N_("Raum und Vorlauf"), [
        (N_("Räume und Komfort"),
         ("price_expensive_offset_k", "price_cheap_offset_k", "pv_offset_k", "comfort_start_enabled",
          "comfort_start_after_fall", "room_control_mode", "room_control_max_shift_k", "room_sensor_standstill"),
         ("room_sensor_standstill_hours", "storage_comfort_reserve_k", "storage_reserve_k_per_k", "storage_comfort_weight", "balance_room_source", "balance_compare")),
        (N_("Regler C"),
         ("cascade_autotune", "cascade_cop", "cascade_kp", "cascade_ti_hours", "cascade_slab_hours", "dhw_precharge_steady", "cascade_calm", "cascade_after_dhw", "cascade_after_gains", "forecast_course"),
         ("cascade_i_zone_k",)),
        (N_("Vorlauf"),
         ("deadband_k", "max_step_up_k", "max_step_down_k"),
         ("outlet_round_digits", "off_margin_k", "hp_off_below_supply_k", "hp_heat_feedback_k_per_kwh", "grace_minutes",
          "fallback_room_missing_min")),
    ]),
    (N_("Wärmepumpe"), [
        (N_("Verdichter"),
         ("hp_freq_limit_enabled", "hp_freq_limit_min_hz", "hp_freq_limit_max_hz",
          "hp_freq_limit_floor_line", "hp_freq_limit_low_zone_above_c", "hp_freq_limit_low_min_hz", "hp_min_heat_kw", "two_node_p_max_kw", "storage_min_run_hours", "storage_min_pause_hours", "hp_delay_in_plan",
          "storage_start_cost_eur", "hp_start_max_delay_min"),
         ("hp_freq_limit_entity", "storage_heat_limits_from_profile",
          "storage_ramp_kw_per_h", "heating_min_thermal_power_kw")),
        (N_("Gradminuten und Abtauung"),
         ("hp_gm_start", "hp_gm_stop", "hp_gm_aux_start_difference", "hp_freq_limit_gm_target"),
         ("hp_freq_limit_low_gm_tolerance", "hp_gm_no_step_limit", "hp_freq_limit_window", "hp_freq_limit_window_budget_kwh", "hp_freq_limit_window_carry_all", "hp_freq_limit_window_adapt", "hp_freq_limit_correction_by_hz", "storage_defrost_net_heat", "storage_defrost_due",
          "storage_defrost_marginal_cost", "storage_cop_from_defrost_profile", "defrost_recovery_grace_minutes")),
        (N_("Warmwasser"),
         ("dhw_window_start", "dhw_window_end", "dhw_target_c", "dhw_volume_l", "dhw_max_charges_per_day",
          "dhw_extra_charge_below_c", "fireplace_water_jacket"),
         ("dhw_default_daily_kwh", "dhw_go_entity", "dhw_go_format", "dhw_go_minutes")),
        (N_("Kühlung"),
         ("cooling_comfort_band_k", "cooling_clamp_min_abs", "cooling_plan_enabled", "cooling_control_enabled", "cooling_battery_enabled",
          "cooling_battery_min_soc", "cooling_dew_point_reserve_k"),
         ("cooling_certainty_pct", "cooling_precool_k", "cooling_start_reserve_k", "cooling_min_outdoor_c", "cooling_gm_start", "cooling_shutdown_margin_k", "cooling_min_power_kw", "cooling_min_thermal_power_kw")),
    ]),
    (N_("Speicherplan und Strom"), [
        (N_("Speicherplan"),
         ("storage_max_screed_c", "storage_horizon_hours"),
         ("storage_objective", "storage_cost_tolerance_pct", "storage_smoothing_eur_per_kw",
          "storage_plan_change_eur_per_kwh", "storage_deviation_cost_eur_per_kwh", "storage_cop_per_k")),
        (N_("Strompreis und Haushalt"),
         ("fixed_price_eur_kwh", "fireplace_savings", "household_power_offset_kw", "battery_capacity_kwh", "battery_charge_max_kw"),
         ("price_window_hours", "price_cache_refresh_minutes")),
        (N_("PV- und Wetterprognose"),
         ("pv_south_kwp", "pv_north_kwp", "pv_forecast_profile", "pv_forecast_shift_min", "pv_snow", "outdoor_forecast_bias_correction"),
         ("outdoor_forecast_bias_decay_hours",)),
        (N_("Stromprognose und COP"),
         ("heat_forecast_enabled", "heat_forecast_horizon_hours", "heat_forecast_include_dhw", "cop_half_life_days"),
         ("profile_half_life_days", "cop_start_intercept", "cop_start_slope", "cop_min_value", "cop_max_value",
          "cop_min_hours_per_bin", "cop_bin_width_k", "cop_max_bin_weight_share", "standby_default_kw",
          "hp_expected_power_fallback_kw", "hp_power_min_on_w", "hp_power_min_samples", "hp_power_window_hours")),
    ]),
    (N_("Hausmodell"), [
        (N_("Modell und Fit"),
         ("two_node_params_source", "two_node_fit_enabled", "two_node_fit_time", "two_node_fit_window_days",
          "two_node_fit_use_import", "import_areas", "two_node_flow_lpm", "heat_carrier", "fireplace_duration_hours"),
         ("two_node_fit_validation_days", "two_node_fit_max_step", "two_node_fit_heat_balance", "two_node_weather_loss",
          "lowering_log", "two_node_horizon_hours", "floor_min_spread_k")),
        (N_("Unerklärte Wärme und Lüften"),
         ("two_node_gain_profile", "disturbance_forecast"),
         ("two_node_profile_observer", "two_node_disturbance_keep", "two_node_missing_heat", "two_node_disturbance_sigma_kw",
          "two_node_disturbance_decay_hours", "two_node_disturbance_slow_hours", "two_node_airing_drop_k",
          "two_node_airing_window_min", "two_node_airing_own_trend", "two_node_airing_not_above_model", "two_node_fit_airing_drop_k")),
        (N_("Modellwerte"),
         ("two_node_cr", "two_node_cs", "two_node_r", "two_node_u"),
         ("two_node_uw", "two_node_gpv", "two_node_dpv", "two_node_bl", "two_node_gfp", "two_node_q0", "two_node_s0",
          "two_node_eta", "two_node_kv")),
    ]),
    (N_("System"), [
        (N_("Betrieb"),
         ("cycle_interval_minutes", "active_hours", "notify_service"),
         ("backup_enabled", "hvac_demand_enabled", "legacy_lock_minutes", "data_dir")),
        (N_("Zusätzliche Sensoren"),                      # easier with the picker in "Einrichtung prüfen"
         ("wind_speed_entity", "irradiance_entity", "sun_protection_entity", "return_valve_entities", "household_power_entity",
          "presence_entities",
          "battery_soc_entity", "price_forecast_entity", "dhw_load_temp_entity", "dhw_top_temp_entity",
          "hp_supply_setpoint_entity", "hp_compressor_frequency_entity", "hp_start_estimate_entity"),
         ("fireplace_status_entity", "fireplace_water_temp_entity", "disinfection_status_entity", "dhw_boost_heater_entity",
          "hp_evaporator_temperature_entity", "hp_time_to_defrost_entity", "hp_source_temperature_entity",
          "hp_freq_limit_control_entity", "heating_limit_control_entity", "cooling_start_control_entity", "hp_freq_limit_switch_entity", "target_indoor_temp_cooling_entity",
          "cooling_dew_point_entity", "cooling_gm_entity")),
        ("MQTT",
         ("mqtt_discovery", "mqtt_host", "mqtt_port", "mqtt_username", "mqtt_password"),
         ("mqtt_discovery_prefix",)),
    ]),
]
EXPERT_GROUPS = [g for _area, groups in EXPERT_AREAS for g in groups]
OTHER_GROUP = N_("Sonstiges")                             # only for an option without a group (a test forbids it)
_TR_CACHE: Dict[str, Dict[str, Any]] = {}


def _addon_translations(lang: str) -> Dict[str, Any]:
    """Names and help texts of the options (``floortwin/translations``; in the image next to the package)."""
    if lang in _TR_CACHE:
        return _TR_CACHE[lang]
    here = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    for folder in (os.path.join(here, "addon_translations"),
                   os.path.join(here, "..", "..", "floortwin", "translations")):
        try:
            import yaml                               # 0.88.1: a missing library must not break the card
            with open(os.path.join(folder, f"{lang}.yaml"), encoding="utf-8") as fh:
                _TR_CACHE[lang] = (yaml.safe_load(fh) or {}).get("configuration") or {}
                return _TR_CACHE[lang]
        except (OSError, ValueError, ImportError) as exc:
            if isinstance(exc, ImportError):
                LOGGER.warning("Option names unavailable: %s", exc)
                break
            continue
    _TR_CACHE[lang] = {}
    return _TR_CACHE[lang]


def _group_of(key: str) -> str:
    for name, common, fine in EXPERT_GROUPS:
        if key in common or key in fine:
            return name
    return OTHER_GROUP


def _plain(name: Any) -> str:
    """Option name without the ``[Group]`` of Home Assistant's flat list; the page has groups."""
    return re.sub(r"^\[[^\]]*\]\s*", "", str(name))


def _kind(default: Any, key: str = "") -> str:
    if key in config.SECRET_OPTIONS:
        return "password"
    return "bool" if isinstance(default, bool) else "int" if isinstance(default, int) else \
        "float" if isinstance(default, float) else "text"


def expert_view() -> Dict[str, Any]:
    """The expert options grouped, with name, help, current value, default and whether it is saved."""
    from .. import development, supervisor
    trial = development.options()                        # 0.98.0: shown on the page "Entwicklung"
    saved = supervisor.read_options()
    tr = _addon_translations(i18n.current())
    groups: Dict[str, List[Dict[str, Any]]] = {}
    listed = [k for _n, common, fine in EXPERT_GROUPS for k in common + fine]
    often = {k for _n, common, _f in EXPERT_GROUPS for k in common}
    for key in sorted(config.DEFAULTS, key=lambda k: listed.index(k) if k in listed else len(listed)):
        default = config.DEFAULTS[key]
        if key in config.BASIC or key in trial:
            continue
        info = tr.get(key) or {}
        value = getattr(config, key.upper(), default)
        changed = value != default
        if key in config.SECRET_OPTIONS:                 # 0.88.0: only whether it is set
            value = ""
        groups.setdefault(_group_of(key), []).append({
            "key": key, "name": _plain(info.get("name") or key), "fine": key not in often, "help": str(info.get("description") or ""),
            "kind": _kind(default, key), "value": value, "default": default,
            "changed": changed, "saved": key in saved})
    order = [g[0] for g in EXPERT_GROUPS] + [OTHER_GROUP]
    area = {g[0]: name for name, members in EXPERT_AREAS for g in members}
    out = [{"name": t(n), "area": t(area.get(n, OTHER_GROUP)), "options": groups[n]} for n in order if n in groups]
    n_saved_default = sum(1 for g in out for o in g["options"] if o["saved"] and not o["changed"])
    from .. import mqtt
    return {"groups": out, "count": sum(len(g["options"]) for g in out), "saved_defaults": n_saved_default,
            "mqtt": mqtt.status()}


def expert_save(body: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    """Save changed expert options (``{"values": {key: value}}``), typed like their defaults."""
    from .. import supervisor
    values = (body or {}).get("values") if isinstance(body, dict) else None
    if not isinstance(values, dict) or not values:
        return {"ok": False, "message": t("Nichts geändert.")}
    changes = {}
    for key, raw in values.items():
        if key not in config.DEFAULTS or key in config.BASIC:
            continue
        default = config.DEFAULTS[key]
        if key in config.SECRET_OPTIONS and not str(raw or "").strip():
            continue                                     # empty password field: keep the stored one
        if isinstance(default, (int, float)) and not isinstance(default, bool) and isinstance(raw, str):
            try:
                raw = float(raw.strip().replace(",", "."))
            except ValueError:
                return {"ok": False, "message": t("{key}: keine Zahl.", key=key)}
        lo, hi = config.LIMITS.get(key, (-math.inf, math.inf))
        if isinstance(default, (int, float)) and not isinstance(default, bool) and isinstance(raw, (int, float)):
            if not math.isfinite(raw):
                return {"ok": False, "message": t("{key}: keine Zahl.", key=key)}
            if not lo <= raw <= hi:
                return {"ok": False, "message": t("{key}: Bitte eine Zahl von {a} bis {b} eingeben.", key=key, a=lo, b=hi)}
        changes[key] = config._coerce(default, config.typed(key, raw))
    if not changes:
        return {"ok": False, "message": t("Nichts geändert.")}
    for low, high in config.PAIRS:
        if (low in changes or high in changes) and changes.get(low, getattr(config, low.upper())) > changes.get(high, getattr(config, high.upper())):
            return {"ok": False, "message": t("{low} darf nicht größer sein als {high}.", low=low, high=high)}
    ok, msg = supervisor.save_options(changes)
    if ok:
        config.load()
    return {"ok": bool(ok), "message": msg, "saved": sorted(changes)}


def expert_cleanup() -> Dict[str, Any]:
    """Drop every saved expert option that equals its default, so Home Assistant hides it again."""
    from .. import supervisor
    saved = supervisor.read_options()
    drop = [k for k, v in saved.items() if k in config.DEFAULTS and k not in config.BASIC
            and config._coerce(config.DEFAULTS[k], config.typed(k, v)) == config.DEFAULTS[k]]
    if not drop:
        return {"ok": True, "message": t("Keine gespeicherten Standardwerte – nichts aufzuräumen."), "removed": 0}
    keep = {k: v for k, v in saved.items() if k not in drop}
    ok, msg = supervisor.replace_options(keep)
    if ok:
        config.load()
        msg = t("{n} Expertenoptionen mit Standardwert entfernt; Home Assistant blendet sie aus.", n=len(drop))
    return {"ok": bool(ok), "message": msg, "removed": len(drop) if ok else 0}
