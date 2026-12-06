"""Dashboard page "Datenimport": InfluxDB history import (German UI, 0.40.0).

Files → Analysieren → assign a sensor of the configuration to each column → Speichern (keep the
settings) / Übernehmen (the control loop builds the import and relearns everything, see
:mod:`floortwin.import_job`).
"""

from __future__ import annotations

from datetime import datetime
from typing import Any, Dict, List

import pandas as pd
import streamlit as st

from floortwin import config
from floortwin import import_job
from floortwin import influx_import as ii

# German names of the targets (the add-on image has no translations folder)
LABELS: Dict[str, str] = {
    "indoor_temp_entity": "Raumtemperatur",
    "outdoor_temp_entity": "Außentemperatur",
    "outlet_temp_entity": "Vorlauftemperatur",
    "inlet_temp_entity": "Rücklauftemperatur",
    "flow_rate_entity": "Durchfluss",
    "thermal_power_entity": "Wärmeleistung",
    "power_consumption_entity": "Stromaufnahme Wärmepumpe",
    "pv_power_entity": "PV-Leistung",
    "hp_compressor_frequency_entity": "Verdichterfrequenz",
    "hp_source_temperature_entity": "Quellentemperatur (BT28)",
    "hp_evaporator_temperature_entity": "Verdampfer (BT16)",
    "hp_time_to_defrost_entity": "Zeit bis Abtauung",
    "defrost_status_entity": "Abtauung an/aus",
    "dhw_status_entity": "Warmwasser an/aus",
    "dhw_load_temp_entity": "Warmwasser-Ladetemperatur",
    "dhw_top_temp_entity": "Warmwasser oben",
    "disinfection_status_entity": "Desinfektion an/aus",
    "fireplace_status_entity": "Kamin an/aus",
    "fireplace_temp_entity": "Kamintemperatur",
    "sun_protection_entity": "Sonnenschutz",
    "return_valve_entities": "Rücklauf-Ventil",
    "openweathermap_temp_entity#humidity": "Wetter-Luftfeuchte",
    "helper:dhw_heat": "Hilfsspalte: WW-Wärmeleistung",
    "helper:heating_heat": "Hilfsspalte: Heiz-Wärmeleistung",
    "helper:cooling_heat": "Hilfsspalte: Kühlleistung",
    "helper:basement_temp": "Hilfsspalte: Kellertemperatur (→ Rücklauf-Ventil)",
}
NONE = "— nicht übernehmen —"
DERIVE = {"defrost": "Abtauung aus negativer Wärmeleistung bzw. BT16 ableiten",
          "fireplace": "Kamin an/aus aus der Kamintemperatur ableiten",
          "dhw": "Warmwasser an/aus aus der WW-Wärmeleistung ableiten",
          "thermal": "Wärmeleistung aus den Hilfsspalten (Heizen + WW) bilden",
          "valve": "Rücklauf-Ventil aus der Kellertemperatur ableiten (kalt oder schneller Abfall = offen)"}
STEP_DE = {"build": "Aufbereiten", "remove": "Entfernen", "fit": "Fit (Neuaufbau angefordert)",
           "hpprofile": "Verdichterprofil", "dfprofile": "Abtauprofil", "copmap": "COP-Kennfeld",
           "dhw_calib": "Warmwasser-Kalibrierung", "fireplace": "Kamin"}


def option_label(target: str) -> str:
    """'Raumtemperatur – sensor.rt_mittelwert' for a target."""
    name = LABELS.get(target, target)
    if target.startswith("helper:"):
        return name
    ent = ii.option_entity(target)
    if "#" in target:
        ent = f"{ent} ({target.split('#')[1]})" if ent else ""
    return f"{name} – {ent}" if ent else f"{name} – (nicht konfiguriert)"


def _dt(ts: Any) -> str:
    try:
        return datetime.fromtimestamp(float(ts)).strftime("%d.%m.%Y")
    except (TypeError, ValueError):
        return ""


def _render_files() -> None:
    st.subheader("1 · Dateien")
    st.caption("InfluxDB-1.x-CSV (auch .csv.gz / .zip, InfluxDB-2-CSV und breite Tabellen). Große CSV-Dateien "
               "am besten vorher zippen (≈ 10× kleiner); bis 1 GB je Datei möglich, sonst per Samba nach "
               "`addon_configs/<slug>/floortwin/import/files` kopieren.")
    up = st.file_uploader("CSV-Dateien hochladen", accept_multiple_files=True,
                          type=["csv", "gz", "zip", "txt"], key="imp_upload")
    if up:
        seen = st.session_state.setdefault("imp_seen", set())
        for f in up:
            if (f.name, f.size) not in seen:
                ii.save_upload(f.name, f)
                seen.add((f.name, f.size))
    files = ii.list_files()
    if not files:
        st.info("Noch keine Dateien.")
        return
    for f in files:
        c1, c2 = st.columns([5, 1])
        c1.write(f"`{f['name']}` – {f['bytes'] / 1e6:.1f} MB")
        if c2.button("Löschen", key=f"imp_del_{f['name']}"):
            ii.remove_file(f["name"])
            st.rerun()
    if st.button("Analysieren", type="primary", key="imp_analyse"):
        with st.spinner("Dateien werden gelesen und analysiert …"):
            try:
                res = ii.analyse()
                st.success(f"{len(res['series'])} Spalten in {len(res['layouts'])} Dateien gefunden.")
            except Exception as exc:                     # shown, never fatal for the dashboard
                st.error(f"Analyse fehlgeschlagen: {exc}")


def _editor_frame(analysis: Dict[str, Any], mapping: Dict[str, Any]) -> pd.DataFrame:
    rows = []
    for r in analysis["series"]:
        a = (mapping.get("assign") or {}).get(r["id"]) or {}
        tg = a.get("target")
        rows.append({"Serie": r["id"], "Einheit": r.get("unit") or "", "Von": _dt(r["from"]), "Bis": _dt(r["to"]),
                     "Punkte": r["points"], "Lücken": r["gaps"], "Ausreißer": r["outliers"],
                     "Sensor": option_label(tg) if tg in ii.TARGETS else NONE,
                     "Faktor": float(a.get("factor") or 1.0),
                     "Gewicht": float(a.get("weight", 1.0) if a.get("weight") is not None else 1.0)})
    return pd.DataFrame(rows)


def _render_mapping() -> None:
    analysis = ii.load_analysis()
    if not analysis or not analysis.get("series"):
        return
    st.subheader("2 · Spalten zuordnen")
    st.caption("Nur Spalten mit Sensor werden übernommen. Faktor rechnet die Einheit um (z. B. kW → W = 1000). "
               "Gewicht gilt nur, wenn mehrere Spalten auf Raumtemperatur liegen (wie im HA-Template, "
               "z. B. Flur OG doppelt).")
    mapping = ii.load_mapping()
    choices = [NONE] + [option_label(t) for t in ii.TARGETS]
    back = {option_label(t): t for t in ii.TARGETS}
    df = st.data_editor(
        _editor_frame(analysis, mapping), hide_index=True, use_container_width=True, key="imp_editor",
        disabled=["Serie", "Einheit", "Von", "Bis", "Punkte", "Lücken", "Ausreißer"],
        column_config={"Sensor": st.column_config.SelectboxColumn("Sensor", options=choices, required=True),
                       "Faktor": st.column_config.NumberColumn("Faktor", min_value=0.0, step=0.001),
                       "Gewicht": st.column_config.NumberColumn("Gewicht", min_value=0.0, step=0.5)})
    assign = {row["Serie"]: {"target": back.get(row["Sensor"]), "factor": float(row["Faktor"] or 1.0),
                             "weight": float(row["Gewicht"]) if pd.notna(row["Gewicht"]) else 1.0}
              for _, row in df.iterrows()}
    n_rt = sum(1 for a in assign.values() if a["target"] == ii.ROOM_TARGET)
    rt_method = mapping.get("rt_method", "mean")
    if n_rt >= 2:
        sel = st.radio(f"Raumtemperatur aus {n_rt} Räumen zusammenfassen", ["Mittelwert", "Median"],
                       index=0 if rt_method == "mean" else 1, horizontal=True, key="imp_rt")
        rt_method = "mean" if sel == "Mittelwert" else "median"
    n_keller = sum(1 for a in assign.values() if a["target"] == "helper:basement_temp")
    n_valve = sum(1 for a in assign.values() if a["target"] == "return_valve_entities")
    if n_keller:
        st.info("Die Kellertemperatur wird als Ersatz für das Rücklauf-Ventil verwendet: offen, solange der Keller "
                "unter der Grenze ist oder nach einem schnellen Abfall (Lüften), bis er wieder warm ist."
                + (" Wo die Ventil-Spalte Daten hat, gilt sie; davor die Kellertemperatur." if n_valve else ""))
    elif ii.option_entity("return_valve_entities") and not n_valve:
        st.caption("Tipp: Eine Kellertemperatur-Spalte (z. B. RT_Keller) kann als „Hilfsspalte: Kellertemperatur“ "
                   "die fehlende Ventil-Historie ersetzen.")
    valve_cfg = dict(ii.VALVE_DEFAULTS, **(mapping.get("valve") or {}))
    with st.expander("Ersatzsensoren und Filter"):
        derive = {k: st.checkbox(txt, value=bool((mapping.get("derive") or {}).get(k, True)), key=f"imp_d_{k}")
                  for k, txt in DERIVE.items()}
        if n_keller:
            c1, c2, c3 = st.columns(3)
            valve_cfg["cold_c"] = c1.number_input("Ventil offen unter (°C)", 5.0, 30.0,
                                                  float(valve_cfg["cold_c"]), 0.5, key="imp_v_cold")
            valve_cfg["hyst_k"] = c1.number_input("Zu ab Grenze + (K)", 0.0, 2.0,
                                                  float(valve_cfg["hyst_k"]), 0.1, key="imp_v_hyst")
            valve_cfg["drop_k"] = c2.number_input("Lüften: Abfall ab (K)", 0.1, 5.0,
                                                  float(valve_cfg["drop_k"]), 0.1, key="imp_v_drop")
            valve_cfg["drop_min"] = int(c2.number_input("… innerhalb (min)", 5, 180,
                                                        int(valve_cfg["drop_min"]), 5, key="imp_v_dmin"))
            valve_cfg["max_min"] = int(c3.number_input("Lüften: höchstens offen (min)", 30, 720,
                                                       int(valve_cfg["max_min"]), 30, key="imp_v_max"))
        heating_only = st.checkbox("Heizberechnungen nur mit Heiztagen (Kühltage bleiben gespeichert)",
                                   value=bool(mapping.get("heating_only", True)), key="imp_heat")
    new = {"assign": assign, "rt_method": rt_method, "derive": derive, "heating_only": heating_only,
           "valve": valve_cfg}
    if mapping.get("saved_at"):
        st.caption(f"Zuletzt gespeichert: {mapping['saved_at'][:16].replace('T', ' ')} UTC")
    c1, c2, c3 = st.columns(3)
    if c1.button("Speichern", key="imp_save"):
        ii.save_mapping(new)
        st.success("Zuordnung gespeichert.")
    confirm = c2.checkbox("Ja, alle Berechnungen neu lernen", key="imp_confirm")
    if c2.button("Übernehmen", type="primary", disabled=not confirm, key="imp_apply"):
        ii.save_mapping(new)
        import_job.request_apply("apply")
        st.success("Übernahme angefordert – der Regelzyklus baut den Import auf und lernt alles neu.")
    if ii.load_manifest() and c3.button("Import entfernen", key="imp_remove"):
        import_job.request_apply("remove")
        st.success("Entfernen angefordert.")


def _render_result() -> None:
    status = import_job.load_status()
    man = ii.load_manifest()
    if not status and not man:
        return
    st.subheader("3 · Übernommen")
    if status:
        state = {"requested": "angefordert", "running": "läuft", "done": "fertig", "error": "Fehler"}.get(
            status.get("state"), status.get("state"))
        st.write(f"Status: **{state}**")
        rows: List[Dict[str, Any]] = [{"Schritt": STEP_DE.get(s["step"], s["step"]),
                                       "ok": "✓" if s.get("ok") else "✗",
                                       "Hinweis": s.get("reason") or ""} for s in status.get("steps", [])]
        if rows:
            st.dataframe(pd.DataFrame(rows), hide_index=True, use_container_width=True)
    if man:
        st.write(f"Zeitraum {_dt(man.get('from'))} – {_dt(man.get('to'))}: {man.get('days_heating', 0)} Heiztage, "
                 f"{man.get('days_cooling', 0)} Kühltage, {man.get('days_neutral', 0)} neutrale Tage.")
        rows = []
        for tg, info in sorted((man.get("targets") or {}).items()):
            rows.append({"Sensor": LABELS.get(tg, tg), "Entität": info.get("entity") or "",
                         "Von": _dt(info.get("from")), "Bis": _dt(info.get("to")), "Punkte": info.get("points"),
                         "Quelle": info.get("derived_from") or ", ".join(info.get("columns") or []),
                         "Ausreißer": info.get("outliers", 0)})
        st.dataframe(pd.DataFrame(rows), hide_index=True, use_container_width=True)
        vinfo = (man.get("targets") or {}).get("return_valve_entities") or {}
        if vinfo.get("open_share") is not None:
            line = f"Rücklauf-Ventil aus der Kellertemperatur: im Mittel {100 * vinfo['open_share']:.0f} % offen."
            ag = vinfo.get("agreement")
            if ag:
                line += (f" Abgleich mit der Ventil-Spalte ({ag['minutes'] / 60:.0f} h gemeinsam): "
                         f"{100 * ag['agree']:.0f} % gleich, offen {100 * ag['open_real']:.0f} % (echt) "
                         f"gegen {100 * ag['open_derived']:.0f} % (abgeleitet).")
            st.caption(line)
            if float(vinfo["open_share"]) > ii.VALVE_MOSTLY_OPEN:
                st.warning("Das Ventil ist laut Kellertemperatur meist offen. Dann lässt sich der Abzweig nicht von "
                           "der Grundwärme trennen und wird im Fit festgehalten – bitte die Grenze "
                           f"({float((ii.load_mapping().get('valve') or {}).get('cold_c', 20.0)):g} °C) prüfen.")
        days = man.get("day_classes") or {}
        if days:
            s = pd.Series(days)
            s.index = pd.to_datetime(s.index)
            tab = s.groupby([s.index.strftime("%Y-%m"), s.values]).size().unstack(fill_value=0)
            tab = tab.rename(columns={"heating": "Heiztage", "cooling": "Kühltage", "neutral": "neutral",
                                      "not_suitable": "neutral"})
            st.caption("Tage je Monat")
            st.bar_chart(tab)


def _render_forgetting() -> None:
    """Owner 2026-12-05: heat pump and house unchanged, so all data count the same."""
    if float(config.COP_HALF_LIFE_DAYS or 0) <= 0:
        return
    st.info(f"Das COP-Kennfeld vergisst alte Daten noch (Halbwertszeit {float(config.COP_HALF_LIFE_DAYS):g} Tage). "
            "Bei unveränderter Wärmepumpe und unverändertem Haus können alle Daten gleich zählen.")
    if st.button("Vergessen abschalten", key="imp_forget"):
        from floortwin import supervisor
        ok, msg = supervisor.save_options({"cop_half_life_days": 0.0})
        (st.success if ok else st.error)(msg)


def render() -> None:
    st.header("Datenimport (InfluxDB)")
    _render_forgetting()
    _render_files()
    _render_mapping()
    _render_result()
