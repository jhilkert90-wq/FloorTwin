"""Texts and limits of the Speicher page of the web dashboard (0.68.0, ``web/storage.py``).

The user-facing texts are written in German and translated by :mod:`floortwin.i18n`.
"""

from __future__ import annotations

from typing import Any, Dict, Optional, Sequence

from .i18n import N_, dec, t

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

MODE_OFF = N_("Ausgeschaltet – die Preis-/PV-Offsets und Strompreise wirken dann nicht. Mit `storage_mode: shadow` "
            "plant FloorTwin, wann geheizt werden sollte, und zeigt die erwartete Ersparnis – ohne die Regelung "
            "zu ändern; mit `active` regelt der Plan.")
MODE_SHADOW = N_("Shadow: der Plan wird nur berechnet und angezeigt. Regler C hält das Ziel ohne Preis-/PV-Offsets; "
               "die Offsets sind nur das Band des Plans.")
NO_PLAN_REASON = {6: N_("die Heizung ist aus"), 9: N_("Kühlbetrieb"), 4: N_("Fühler fehlen"),
                  3: N_("Home Assistant nicht erreichbar")}


def mode_active(floortwin_mode: str) -> str:
    return (t("Aktiv: der Vorlauf folgt dem Plan") + ("" if floortwin_mode == "active" else
            t(" (FloorTwin selbst ist im Shadow-Modus – nichts wird gesendet)")) + t(". Die Preis-/PV-Offsets "
            "verschieben das Ziel nicht, sie sind das Band. Ohne gültigen Plan hält Regler C das Ziel ohne Offsets."))


def no_plan_text(status: Any) -> str:
    reason = t(NO_PLAN_REASON.get(status, N_("der Beobachter ist noch nicht bereit oder es läuft noch eine ältere Version")))
    return t("Noch kein Plan – {reason}. Der Planer rechnet in jedem Zyklus der Heizperiode "
             "(auch während Warmwasser/Abtauen), sobald der Beobachter bereit ist.", reason=reason)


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
        return t("Kleinste und größte Leistung je Stunde aus dem Verdichterprofil bei der vorhergesagten "
                "Außentemperatur, **netto nach Abtauen** (Abtauprofil, Seite Wärmepumpe): damit rechnet der "
                "Planer. „Brutto“ ist die höchste gehaltene Frequenz ohne Abtauverluste – so viel liefert der "
                "Verdichter, während er heizt; im Mittel über die Abtauzyklen kommt nur „netto“ an.")
    if source.startswith("profile"):
        return t("Kleinste und größte Leistung je Stunde aus dem Verdichterprofil bei der vorhergesagten "
                 "Außentemperatur (Seite Wärmepumpe).")
    return ""


COP_SOURCE = {"defrost_profile": N_(" (Netto-COP aus den Abtaudaten je Frequenz)"),
              "mixed": N_(" (bei Frost Netto-COP aus den Abtaudaten, sonst COP-Kennlinie)"),
              "cop_line": N_(" (COP-Kennlinie)")}


def price_source_text(source: Sequence[str], line: Optional[Dict[str, Any]] = None) -> str:
    """Where the plan's prices come from (0.31.0)."""
    def _de(v, digits):
        return dec(f"{round(float(v or 0.0), digits):g}")
    n = {k: list(source).count(k) for k in ("tibber", "forecast", "pattern", "mean")}
    from . import price as _price
    src = _price.price_source()
    parts = [t("{n} h Tibber", n=n["tibber"]) if src == "tibber"
             else t("{n} h vom Preissensor {entity}", n=n["tibber"], entity=src)]
    if n["forecast"]:
        line = line or {}
        sign = "+" if float(line.get("offset") or 0) >= 0 else "−"
        ct = _de(abs(float(line.get("offset") or 0)) * 100, 1)
        how = {"linear": t("umgerechnet mit {f} × Prognose {sign} {ct} ct", f=_de(line.get("factor"), 3), sign=sign, ct=ct),
               "offset": t("Prognose {sign} {ct} ct", sign=sign, ct=ct)}.get(
            line.get("method"), t("Prognose ohne Umrechnung (noch zu wenig gemeinsame Stunden)"))
        parts.append(t("{n} h Börsenprognose ({how}, gelernt aus {pairs} h)", n=n["forecast"], how=how,
                       pairs=line.get("pairs", 0)))
    if n["pattern"]:
        parts.append(t("{n} h Preisverlauf vom Vortag", n=n["pattern"]))
    if n["mean"]:
        parts.append(t("{n} h Mittelwert der bekannten Preise", n=n["mean"]))
    return t("Preise: ") + ", ".join(parts) + t(". Gestrichelt = geschätzt, bis Tibber die Preise für morgen "
                                                "liefert (ab 13 Uhr alle 5 Minuten abgefragt).")
