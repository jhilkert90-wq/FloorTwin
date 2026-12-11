"""Read-only view for the Heizkreise page of the web dashboard (0.65.0).

The nightly balancing (``balance_job``) as plain dicts: phase, key figures, recommendation, rooms,
circuits per distributor, nights, revisions and the per-night trend.  The same numbers as the old
page (``dashboard/balance_page.py``), without pandas.  Editing the setup, entering a new valve
reading, locking nights, import and export stay in the old dashboard for now.
"""

from __future__ import annotations

import logging
import os
from typing import Any, Dict, List, Optional

from .data import _f

LOGGER = logging.getLogger(__name__)

ROLE_DE = {"regulate": "regeln", "low_priority": "niedrige Priorität", "ignore": "ignorieren", "passive": "passiv"}
GOAL_DE = {"open": "möglichst offen", "balanced": "ausgewogen", "equal": "genau angleichen"}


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
        out.append({"name": r.name, "role": ROLE_DE.get(r.role, r.role), "regulate": r.role == "regulate",
                    "temp": _f(info.get("temp")), "bias": _f(info.get("bias")), "bias_rel": _f(info.get("bias_rel")),
                    "trend": info.get("trend"), "heat_w": _f(heat, 0) if heat else None,
                    "w_m2": _f(heat / area, 1) if heat and area else None, "floor_w_m2k": _f(floor_k, 1)})
    return out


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
                    "source": "Import" if n.get("source") == "import" else "HA", "valid": bool(n.get("valid")),
                    "reason": n.get("reason") or "", "quiet_pct": _f((n.get("coverage") or 0) * 100, 0),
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
        return ("Kopplung der Kreise noch nicht gelernt: das Modell nimmt an, dass Öffnen eines Kreises die anderen "
                "nicht ändert. Lies nach dem Einstellen alle Kreise neu ab (auch die nicht verstellten).")
    parts = [f"{d}: {_de(-v['eps'] * 100, 0)} % je % mehr Summe ({len(v['samples'])} Stand"
             f"{'' if len(v['samples']) == 1 else 'e'})" for d, v in sorted(learned.items())]
    return ("Kopplung der Kreise gelernt – so viel Durchfluss verlieren die übrigen Kreise eines Verteilers, wenn "
            "die Summe steigt: " + "; ".join(parts) + ".")


def _de(v: Any, digits: int = 2) -> str:
    x = _f(v, digits)
    return "–" if x is None else f"{x:.{digits}f}".replace(".", ",").replace("-", "−")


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
        "balanced": False, "goal": GOAL_DE.get(rec.get("goal"), rec.get("goal")),
        "spread_now": _f(rec.get("spread_now")), "spread_after": _f(rec.get("spread_after")),
        "spread_full": _f(rec.get("spread_full")), "supply_change": _f(rec.get("supply_change")),
        "supply_change_full": _f(rec.get("supply_change_full")), "total_now": _f(rec.get("total_now")),
        "total_after": _f(rec.get("total_after")), "throttled": rec.get("throttled", 0), "opened": rec.get("opened", 0),
        "pressure": bool(press),
        "circuits": [{"circuit": c["circuit"], "room": c.get("room"), "now": _f(c.get("now")), "new": _f(c.get("new")),
                      "delta": _f(c.get("delta")), "expected": _f(c.get("expected", c.get("new"))),
                      "note": c.get("note") or ""} for c in shown],
        "order": list(rec.get("order") or []),
        "rooms": [{"room": r, "now": _f(v.get("now")), "predicted": _f(v.get("predicted"))}
                  for r, v in (rec.get("rooms") or {}).items()],
        "pump": {"advise": bool(pump.get("advise")), "binding": bool(pump.get("binding")),
                 "reason": pump.get("reason") or "", "gain_measured": bool(pump.get("gain_measured"))},
    }


def circuits_view() -> Dict[str, Any]:
    from .. import balance_job as bj
    try:
        data = bj.load()
        setup = bj.setup_with_revision(data)
    except Exception:                                            # noqa: BLE001 – a broken store
        LOGGER.warning("balance store unreadable", exc_info=True)
        return {"configured": False, "error": True}
    if setup is None:
        return {"configured": False}
    rev = bj.current_revision(data) or {}
    summ = data.get("summary") or {}
    return {
        "configured": True, "phase": bj.phase(data), "revision": rev.get("id"), "since": rev.get("since"),
        "last_run": data.get("last_run"), "run_requested": os.path.exists(bj.flag_path()),
        "summary": {"nights": summ.get("nights"), "spread": _f(summ.get("spread")), "mean_bias": _f(summ.get("mean_bias")),
                    "energy_pct": _f((summ.get("energy_ratio") or 0) * 100, 0) if summ.get("energy_ratio") else None},
        "recommendation": recommendation(data, rev), "pressure_text": pressure_text(data),
        "rooms": rooms(data, setup), "distributors": circuits(data, setup), "nights": nights(data),
        "trend": trend(data, setup),
        "revisions": [{"id": r["id"], "since": r.get("since"), "note": r.get("note", ""),
                       "sum_lpm": _f(sum((r.get("flows") or {}).values()))} for r in reversed(data.get("revisions") or [])],
        "settle_hours": bj.SETTLE_HOURS,
    }
