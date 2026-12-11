"""Texts and limits of the storage page shared by both dashboards (0.68.0).

Moved out of ``dashboard/app.py`` so the web dashboard (``web/storage.py``) can use them without
Streamlit.  The user-facing texts are German, as the dashboard.
"""

from __future__ import annotations

from typing import Any, Dict, Optional, Sequence

# widget key → (band key of storage.plan, config attribute, option name)
SIM_KEYS = {"sim_expensive_k": ("expensive_k", "PRICE_EXPENSIVE_OFFSET_K", "price_expensive_offset_k"),
            "sim_cheap_k": ("cheap_k", "PRICE_CHEAP_OFFSET_K", "price_cheap_offset_k"),
            "sim_pv_k": ("pv_k", "PV_OFFSET_K", "pv_offset_k"),
            "sim_comfort_weight": ("comfort_weight", "STORAGE_COMFORT_WEIGHT", "storage_comfort_weight"),
            "sim_smoothing": ("smoothing", "STORAGE_SMOOTHING_EUR_PER_KW", "storage_smoothing_eur_per_kw"),
            "sim_start_cost": ("start_cost", "STORAGE_START_COST_EUR", "storage_start_cost_eur"),
            "sim_min_run": ("min_run_hours", "STORAGE_MIN_RUN_HOURS", "storage_min_run_hours"),
            "sim_plan_change": ("plan_change", "STORAGE_PLAN_CHANGE_EUR_PER_KWH", "storage_plan_change_eur_per_kwh"),
            "sim_deviation": ("deviation_cost", "STORAGE_DEVIATION_COST_EUR_PER_KWH",
                              "storage_deviation_cost_eur_per_kwh")}

COMFORT_MAX = 0.5          # €/(K·h): above this the plan practically never goes below the target
SMOOTHING_MAX = 0.2        # €/kW, as the option schema (0.55.0: was 0.02 and cut the 0.03 default)

# band key → (min, max, step) of the simulation inputs (the old page's number inputs)
BAND_LIMITS = {"expensive_k": (0.0, 2.0, 0.05), "cheap_k": (0.0, 2.0, 0.05), "pv_k": (0.0, 2.0, 0.05),
               "comfort_weight": (0.0, COMFORT_MAX, 0.01), "smoothing": (0.0, SMOOTHING_MAX, 0.001),
               "start_cost": (0.0, 1.0, 0.05), "min_run_hours": (0.0, 8.0, 1.0),
               "plan_change": (0.0, 0.2, 0.01), "deviation_cost": (0.0, 0.2, 0.01)}

MODE_OFF = ("Ausgeschaltet – die Preis-/PV-Offsets und Strompreise wirken dann nicht. Mit `storage_mode: shadow` "
            "plant FloorTwin, wann geheizt werden sollte, und zeigt die erwartete Ersparnis – ohne die Regelung "
            "zu ändern; mit `active` regelt der Plan.")
MODE_SHADOW = ("Shadow: der Plan wird nur berechnet und angezeigt. Regler C hält das Ziel ohne Preis-/PV-Offsets; "
               "die Offsets sind nur das Band des Plans.")
NO_PLAN_REASON = {6: "die Heizung ist aus", 9: "Kühlbetrieb", 4: "Fühler fehlen", 3: "Home Assistant nicht erreichbar"}


def mode_active(floortwin_mode: str) -> str:
    return ("Aktiv: der Vorlauf folgt dem Plan" + ("" if floortwin_mode == "active" else
            " (FloorTwin selbst ist im Shadow-Modus – nichts wird gesendet)") + ". Die Preis-/PV-Offsets "
            "verschieben das Ziel nicht, sie sind das Band. Ohne gültigen Plan hält Regler C das Ziel ohne Offsets.")


def no_plan_text(status: Any) -> str:
    reason = NO_PLAN_REASON.get(status, "der Beobachter ist noch nicht bereit oder es läuft noch eine ältere Version")
    return (f"Noch kein Plan – {reason}. Der Planer rechnet in jedem Zyklus der Heizperiode "
            "(auch während Warmwasser/Abtauen), sobald der Beobachter bereit ist.")


def limit(band_key: str, value: Any) -> float:
    """Clamp one band value to the simulation limits (min run hours as a whole number)."""
    lo, hi, _ = BAND_LIMITS[band_key]
    try:
        v = float(value)
    except (TypeError, ValueError):
        v = lo
    if v != v:
        v = lo
    v = min(max(v, lo), hi)
    return float(int(round(v))) if band_key == "min_run_hours" else v


def heat_limits_text(source: Optional[str]) -> str:
    source = str(source or "")
    if source.startswith("profile+defrost"):
        return ("Kleinste und größte Leistung je Stunde aus dem Verdichterprofil bei der vorhergesagten "
                "Außentemperatur, **netto nach Abtauen** (Abtauprofil, Seite Wärmepumpe): damit rechnet der "
                "Planer. „Brutto“ ist die höchste gehaltene Frequenz ohne Abtauverluste – so viel liefert der "
                "Verdichter, während er heizt; im Mittel über die Abtauzyklen kommt nur „netto“ an.")
    if source.startswith("profile"):
        return ("Kleinste und größte Leistung je Stunde aus dem Verdichterprofil bei der vorhergesagten "
                "Außentemperatur (Seite Wärmepumpe).")
    return ""


COP_SOURCE = {"defrost_profile": " (Netto-COP aus den Abtaudaten je Frequenz)",
              "mixed": " (bei Frost Netto-COP aus den Abtaudaten, sonst COP-Kennlinie)",
              "cop_line": " (COP-Kennlinie)"}


def price_source_text(source: Sequence[str], line: Optional[Dict[str, Any]] = None) -> str:
    """Where the plan's prices come from (0.31.0)."""
    def _de(v, digits):
        return f"{round(float(v or 0.0), digits):g}".replace(".", ",")
    n = {k: list(source).count(k) for k in ("tibber", "forecast", "pattern", "mean")}
    parts = [f"{n['tibber']} h Tibber"]
    if n["forecast"]:
        line = line or {}
        how = {"linear": f"umgerechnet mit {_de(line.get('factor'), 3)} × Prognose "
                         f"{'+' if float(line.get('offset') or 0) >= 0 else '−'} "
                         f"{_de(abs(float(line.get('offset') or 0)) * 100, 1)} ct",
               "offset": f"Prognose {'+' if float(line.get('offset') or 0) >= 0 else '−'} "
                         f"{_de(abs(float(line.get('offset') or 0)) * 100, 1)} ct"}.get(
            line.get("method"), "Prognose ohne Umrechnung (noch zu wenig gemeinsame Stunden)")
        parts.append(f"{n['forecast']} h Börsenprognose ({how}, gelernt aus {line.get('pairs', 0)} h)")
    if n["pattern"]:
        parts.append(f"{n['pattern']} h Preisverlauf vom Vortag")
    if n["mean"]:
        parts.append(f"{n['mean']} h Mittelwert der bekannten Preise")
    return "Preise: " + ", ".join(parts) + ". Gestrichelt = geschätzt, bis Tibber die Preise für morgen " \
        "liefert (ab 13 Uhr alle 5 Minuten abgefragt)."
