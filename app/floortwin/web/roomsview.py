"""Diagnose → Räume (0.84.0): room models and the weighted room mean (:mod:`floortwin.rooms`).

* ``rooms_view`` – mode, the newest cycle's room block, the room model quality, the weights and
  the course of the weighted mean against the reference over the last hours;
* ``save_weights`` / ``set_mode`` – the page's two actions.

Everything lives on its own page; the other pages are unchanged.
"""

from __future__ import annotations

import logging
from typing import Any, Dict, List, Optional

from .. import config, rooms
from ..i18n import t
from .data import _f, last_cycle_with, recent_cycles

LOGGER = logging.getLogger(__name__)

MODES = ("off", "shadow", "active")
MAX_POINTS = 400


def _history(hours: float) -> Dict[str, List[Any]]:
    out: Dict[str, List[Any]] = {"ts": [], "reference": [], "weighted_mean": [], "target": [], "target_ref": []}
    rows = [r for r in recent_cycles(hours) if isinstance(r.get("rooms"), dict) and r["rooms"].get("status") == "ok"]
    step = max(1, len(rows) // MAX_POINTS)
    for r in rows[::step]:
        b = r["rooms"]
        out["ts"].append(r.get("ts"))
        for k in ("reference", "weighted_mean", "target", "target_ref"):
            out[k].append(_f(b.get(k)))
    return out


def rooms_view(hours: float = 48.0) -> Dict[str, Any]:
    model = rooms.load_model()
    setup = rooms.setup_rooms()
    stored = rooms.load_weights()
    row = last_cycle_with(lambda r: isinstance(r.get("rooms"), dict), max_rows=12)
    live = (row or {}).get("rooms") or {}
    per_live = live.get("rooms") or {}
    mrooms = model.get("rooms") or {}
    table = []
    for r in setup:
        m = mrooms.get(r.name) or {}
        lv = per_live.get(r.name) or {}
        table.append({
            "name": r.name, "entity": r.entity, "role": r.role,
            "weight": float(stored.get(r.name, rooms.default_weight(r))),
            "weight_default": rooms.default_weight(r), "offset_k": _f(getattr(r, "target_offset_k", 0.0)),
            "temp": _f(lv.get("temp")), "d": _f(lv.get("d"), 3), "d_1h": _f(lv.get("d_1h"), 3),
            "d_3h": _f(lv.get("d_3h"), 3),
            "model": {k: m.get(k) for k in ("status", "tau_h", "fire_k_per_h", "pv_k_per_h_kw", "heat_k_per_h_kw",
                                             "out_k_per_h_k", "mae3h_model", "mae3h_const", "val_starts",
                                             "accepted", "mean_d")} if m else None,
        })
    return {
        "mode": rooms.mode(), "modes": list(MODES), "max_shift_k": float(config.ROOM_CONTROL_MAX_SHIFT_K),
        "configured": bool(setup),
        "live": {k: live.get(k) for k in ("status", "target", "reference", "weighted_mean", "target_ref",
                                          "shift_k", "shift_1h_k", "shift_3h_k", "limited", "weight_sum")}
        if live else None,
        "live_ts": (row or {}).get("ts"),
        "fitted_at": model.get("fitted_at"), "ingest": model.get("ingest"),
        "rooms": table, "history": _history(hours),
    }


def save_weights(body: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    """``{"weights": {room: weight}}`` – 0 … 5; rooms not listed keep their weight."""
    raw = (body or {}).get("weights") if isinstance(body, dict) else None
    if not isinstance(raw, dict) or not raw:
        return {"ok": False, "message": t("Nichts geändert.")}
    names = {r.name for r in rooms.setup_rooms()}
    w = rooms.load_weights()
    for name, v in raw.items():
        if name not in names:
            continue
        try:
            w[name] = float(str(v).strip().replace(",", "."))
        except ValueError:
            return {"ok": False, "message": t("{key}: keine Zahl.", key=name)}
    rooms.save_weights(w)
    return {"ok": True, "message": t("Gewichte gespeichert – sie gelten ab dem nächsten Regelzyklus.")}


def set_mode(body: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    """``{"mode": "off" | "shadow" | "active"}`` – stored as the option ``room_control_mode``."""
    from . import settings
    mode = str((body or {}).get("mode") or "") if isinstance(body, dict) else ""
    if mode not in MODES:
        return {"ok": False, "message": t("Nichts geändert.")}
    return settings.expert_save({"values": {"room_control_mode": mode}})
