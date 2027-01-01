"""Read-only view for the Warmwasser page of the web dashboard (0.65.0).

The newest ``row["dhw"]`` block (``dhw.summary``) plus the tank history from the cycle log.
The notes are German source texts, translated by :mod:`floortwin.i18n`.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any, Dict, List, Optional

from .. import config
from . import live
from .data import _f, dhw_window, last_cycle, newest_plan, recent_cycles
from .hp import clamp_hours
from ..i18n import N_, num, t

MANUAL_DE = {"pending": N_("Weitere Ladung angefordert"), "done": N_("weitere Ladung erledigt"),
             "no_demand": N_("weitere Ladung: Wärmepumpe hat nicht geladen (kein Bedarf)"),
             "expired": N_("weitere Ladung nicht mehr im Fenster gestartet"),
             "cancelled": N_("Anforderung zurückgenommen")}


def _hm(ts: Any) -> Optional[str]:
    try:
        return datetime.fromisoformat(str(ts)).astimezone().strftime("%H:%M")
    except (TypeError, ValueError):
        return None


def _n(v: Any, digits: int = 0) -> str:
    x = _f(v, digits)
    return "–" if x is None else num(x, digits)


def notes(d: Dict[str, Any], bs: Optional[Dict[str, Any]] = None) -> List[str]:
    """Extra sentences on the charge (start from standstill, preheating, held go, GM steering)."""
    out = []
    if d.get("from_standstill"):
        out.append(t("Die Ladung startet die Wärmepumpe aus dem Stillstand – im Plan als Verdichterstart gerechnet")
                   + (t(", mit etwa {n} min Vorwärmung ohne Wärme", n=_n(d.get("preheat_min"))) if d.get("preheat_min") else "")
                   + ".")
    if d.get("preheating"):
        out.append(t("Der Verdichter wärmt vor (Frequenz 0) – die eigentliche Ladung hat noch nicht begonnen."))
    if d.get("hold") == "confirm":
        out.append(t("Start jetzt zum ersten Mal gewählt – das Go folgt, wenn der nächste Zyklus es bestätigt."))
    again = d.get("retry")
    if again:                                                       # 0.131.0
        out.append(t("Die Wärmepumpe hat auf das Go um {since} nicht geladen, obwohl der Speicher Wärme braucht. FloorTwin plant "
                     "ab {at} eine weitere Ladung, falls bis dahin keine läuft.", since=_hm(again.get("since")) or "–", at=_hm(again.get("at")) or "–"))
        if int(again.get("n") or 0) >= 2:
            out.append(t("Das waren schon {n} Versuche ohne Ladung. Bitte sieh an der Wärmepumpe nach, ob ein Alarm ansteht.", n=again["n"]))
    if bs and bs.get("phase") == "gm_steer":
        out.append(t("Gradminuten-Führung: GM {gm} → Ziel {target}, damit die Wärmepumpe nach dem Warmwasser ohne "
                     "neuen Start weiterheizt.", gm=_n(bs.get("gm_now")), target=_n(bs.get("target"))))
    return out


def dhw_view(hours: float = 48.0) -> Dict[str, Any]:
    if not getattr(config, "DHW_PLAN_ENABLED", False):
        return {"enabled": False}
    from .. import dhw as dhw_mod
    from .. import dhw_calib
    rows = recent_cycles(clamp_hours(hours, 48.0))
    newest = live.overlay(rows[-1] if rows else last_cycle())       # 0.120.0: the tank's temperatures now
    now_point = live.point(rows)
    d = dict((newest or {}).get("dhw") or {})
    if not d:
        return {"enabled": True, "available": False}
    hist = []
    for r in rows + ([now_point] if now_point else []):
        dd = r.get("dhw") or {}
        hist.append({"t": r.get("ts"), "top": _f(dd.get("top_temp"), 1), "load": _f(dd.get("load_temp"), 1),
                     "charging": bool((r.get("meas") or {}).get("dhw")), "go": dd.get("status") == "go"})
    plan_row = newest_plan(rows)                                    # 0.134.0: none once the heating curve has taken over
    ms = dhw_mod.manual_state(d)
    keys = ("status", "reason", "planned_start", "duration_h", "heat_kwh", "el_kwh", "load_temp", "top_temp",
            "window_start", "window_end", "charges_today", "charges_learned", "from_data", "rate_kw", "cop",
            "volume_l", "calibrated_at", "calibration_running", "mandatory_done", "manual", "source", "kind",
            "extra_from_h", "cooling_k_per_h")
    return {
        "enabled": True, "available": True, "ts": (newest or {}).get("ts"), "dhw": {k: d.get(k) for k in keys},
        "manual_state": ms, "manual_requested": dhw_mod.manual_requested(),
        "manual_text": t(MANUAL_DE[d.get("manual")]) if d.get("manual") in MANUAL_DE else None, "calibration_requested": dhw_calib.requested(),
        "notes": notes(d, (newest or {}).get("blocking_setpoint")), "history": hist,
        "window": dhw_window(plan_row, newest), "go_entity": getattr(config, "DHW_GO_ENTITY", ""),
        "go_minutes": getattr(config, "DHW_GO_MINUTES", None), "extra_below_c": _f(getattr(config, "DHW_EXTRA_CHARGE_BELOW_C", None), 0),
        "mode": getattr(config, "MODE", None), "planned_hm": _hm(d.get("planned_start")),
    }
