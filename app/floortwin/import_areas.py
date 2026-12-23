"""Areas of the history import (0.108.0): what the owner keeps from the CSV files and what is separated.

A sensor such as the heat output feeds the house model *and* the heat pump's profiles, so the choice is made
per calculation, not per column (``influx_import.AREAS``).  The choice stands in the mapping; the job
(:func:`floortwin.import_job.run_areas`) applies it, writes it to the manifest and relearns the changed areas.
This module only describes the areas for the pages: name, what it covers, source and amount of data.
"""

from __future__ import annotations

import os
import time
from datetime import datetime
from typing import Any, Dict, List, Optional

from . import config
from . import history_overlay as ho
from . import influx_import as ii
from .i18n import N_, current, num, t

NAMES = {"house": N_("Hausmodell"), "pv": N_("PV"), "heat_pump": N_("Wärmepumpe"), "dhw": N_("Warmwasser"),
         "fireplace": N_("Kamin"), "statistics": N_("Statistik")}
TEXTS = {
    "house": N_("Hausfit, Tagesmuster der unerklärten Wärme, Raummodelle, Rücklauf-Ventil und Verlauf des Sonnenschutzes."),
    "pv": N_("Die PV-Leistung aus der CSV, überall. Ohne sie zählen diese Tage auch nicht für den Hausfit, denn dann ist unbekannt, ob die Sonne schien."),
    "heat_pump": N_("Verdichterprofil, Abtauung und COP-Kennfeld."),
    "dhw": N_("Dauer der Ladungen und Abkühlung des Speichers."),
    "fireplace": N_("Verlauf, Energie und Uhrzeiten der Feuer und die Kaminleistung."),
    "statistics": N_("Wärme und Strom vergangener Monate. Wirkt nicht auf die Regelung."),
}
# the sensors an area cannot do without: they decide since when Home Assistant alone would be enough
TARGETS = {
    "house": ("indoor_temp_entity", "outdoor_temp_entity", "outlet_temp_entity", "inlet_temp_entity",
              "thermal_power_entity"),
    "pv": ("pv_power_entity",),
    "heat_pump": ("hp_compressor_frequency_entity", "thermal_power_entity", "power_consumption_entity",
                  "outdoor_temp_entity"),
    "dhw": ("dhw_status_entity", "dhw_load_temp_entity", "dhw_top_temp_entity"),
    "fireplace": ("fireplace_temp_entity", "fireplace_status_entity"),
    "statistics": ("thermal_power_entity", "power_consumption_entity", "outdoor_temp_entity"),
}


def _date(ts: float) -> str:
    return datetime.fromtimestamp(ts).strftime("%d.%m.%Y" if current() == "de" else "%Y-%m-%d")


def _amount(area: str) -> Optional[str]:
    """What the area has learned from so far."""
    if area == "house":
        from . import fit
        meta = fit._read_json(os.path.join(fit.data_dir(), fit.META_FILE)) or {}
        return None if not meta.get("rows") else t("{n} Tage im Speicher des Fits", n=num(meta["rows"] / 144.0, 0))
    if area == "heat_pump":
        from . import dfprofile, hpprofile
        hours, cycles = float(hpprofile.load().get("minutes") or 0.0) / 60.0, float(dfprofile.load().get("cycles") or 0.0)
        return t("{h} Betriebsstunden, {n} Abtauungen", h=num(hours, 0), n=num(cycles, 0)) if hours or cycles else None
    if area == "dhw":
        from .web import data
        row = data.last_cycle_with(lambda r: (r.get("dhw") or {}).get("charges_learned") is not None)
        n = ((row or {}).get("dhw") or {}).get("charges_learned")
        return None if n is None else t("{n} Ladungen", n=num(n, 0))
    if area == "fireplace":
        from . import fireplace
        n = len(fireplace.load().get("fires") or []) if fireplace.configured() else 0
        return t("{n} Feuer", n=n) if n else None
    if area == "statistics":
        from . import stats
        hours = stats.load().get("hours") or {}
        return t("{n} Tage", n=len({k[:10] for k in hours})) if hours else None
    return None


def _source(area: str, st: Dict[str, Any], off: bool) -> str:
    known = [r for r in ((tg, ho._range(st, tg)) for tg in TARGETS[area] if tg in st["arrays"]) if r[1]]
    if not known:
        return t("nicht im Import – nur Home Assistant")
    first = min(r[0] for _tg, r in known)
    ends = [h for h in (ho._handover(st, tg) for tg, _r in known) if h != float("inf")]
    if not off:
        text = t("CSV ab {a}", a=_date(first))
        return text + (t(", Home Assistant ab {b}", b=_date(max(ends))) if ends else "")
    begin = max(ends + [time.time() - 86400.0 * int(config.TWO_NODE_FIT_WINDOW_DAYS)])
    return t("nur Home Assistant, ab {b}", b=_date(begin))


def view() -> Optional[Dict[str, Any]]:
    """The checklist: every area with the choice (``keep``), what is applied now, its source and amount."""
    st = ho._state()
    if not st or not config.IMPORT_AREAS:
        return None
    man = st["manifest"]
    want, off, pending = set(ii.wanted_separated()), set(man.get("separated") or ()), set(man.get("pending") or ())
    rows: List[Dict[str, Any]] = []
    for a in ii.AREAS:
        rows.append({"key": a, "name": t(NAMES[a]), "text": t(TEXTS[a]), "keep": a not in want,
                     "imported": any(tg in st["arrays"] for tg in TARGETS[a]),
                     "source": _source(a, st, a in off), "amount": _amount(a),
                     "open": a in pending or (a in want) != (a in off)})
    return {"rows": rows, "open": any(r["open"] for r in rows), "window_days": int(config.TWO_NODE_FIT_WINDOW_DAYS)}


def results() -> Optional[Dict[str, Any]]:
    """The card on the page "Entwicklung"."""
    if not ho._state():
        return {"text": t("Es ist kein Import übernommen."), "columns": [], "rows": []}
    v = view()
    if v is None:
        return {"text": t("Ausgeschaltet nutzen alle Bereiche den Import."), "columns": [], "rows": []}
    return {"text": t("Auswählen unter Einstellungen → Alte Messwerte importieren."),
            "columns": [t("Bereich"), t("Quelle"), t("Gelernt aus")],
            "rows": [[r["name"], r["source"] + (t(" (wird noch gelernt)") if r["open"] else ""), r["amount"] or "–"]
                     for r in v["rows"]]}
