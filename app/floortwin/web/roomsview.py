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
    offs = rooms.load_offsets()
    row = last_cycle_with(lambda r: isinstance(r.get("rooms"), dict), max_rows=12)
    live = (row or {}).get("rooms") or {}
    per_live = live.get("rooms") or {}
    mrooms = model.get("rooms") or {}
    target = _f(live.get("target"))
    table = []
    for r in setup:
        m = mrooms.get(r.name) or {}
        lv = per_live.get(r.name) or {}
        table.append({
            "name": r.name, "entity": r.entity, "role": r.role,
            "weight": float(stored.get(r.name, rooms.default_weight(r))),
            "weight_default": rooms.default_weight(r),
            "offset_k": float(offs.get(r.name, rooms.default_offset(r))), "offset_default": rooms.default_offset(r),
            "room_target": _f(target + float(offs.get(r.name, rooms.default_offset(r)))) if target is not None else None,
            "error_k": _f(lv.get("error_k"), 3),
            "temp": _f(lv.get("temp")), "d": _f(lv.get("d"), 3), "d_1h": _f(lv.get("d_1h"), 3),
            "d_3h": _f(lv.get("d_3h"), 3),
            "model": {k: m.get(k) for k in ("status", "tau_h", "fire_k_per_h", "pv_k_per_h_kw", "heat_k_per_h_kw",
                                             "out_k_per_h_k", "mae3h_model", "mae3h_const", "val_starts",
                                             "pv_split", "pv_am_k_per_h_kw",
                                             "accepted", "mean_d")} if m else None,
        })
    return {
        "mode": rooms.mode(), "modes": list(MODES), "max_shift_k": float(config.ROOM_CONTROL_MAX_SHIFT_K),
        "configured": bool(setup),
        "max_offset_k": rooms.MAX_OFFSET_K,
        "live": {k: live.get(k) for k in ("status", "target", "reference", "weighted_mean", "weighted_error_k", "target_ref",
                                          "shift_k", "shift_1h_k", "shift_3h_k", "limited", "weight_sum")}
        if live else None,
        "live_ts": (row or {}).get("ts"),
        "fitted_at": model.get("fitted_at"), "ingest": model.get("ingest"),
        "rooms": table, "history": _history(hours),
    }


def _merge(raw: Any, names: set, into: Dict[str, float]) -> Optional[str]:
    for name, v in (raw or {}).items():
        if name not in names or v is None or str(v).strip() == "":
            continue
        try:
            into[name] = float(str(v).strip().replace(",", ".").replace("−", "-"))
        except ValueError:
            return name
    return None


def save_weights(body: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    """``{"weights": {room: 0 … 5}, "offsets": {room: −2 … +2 K}}``; rooms not listed keep theirs."""
    body = body if isinstance(body, dict) else {}
    rw, ro = body.get("weights"), body.get("offsets")
    if not (isinstance(rw, dict) and rw) and not (isinstance(ro, dict) and ro):
        return {"ok": False, "message": t("Nichts geändert.")}
    names = {r.name for r in rooms.setup_rooms()}
    w, o = rooms.load_weights(), rooms.load_offsets()
    bad = _merge(rw if isinstance(rw, dict) else {}, names, w) or _merge(ro if isinstance(ro, dict) else {}, names, o)
    if bad:
        return {"ok": False, "message": t("{key}: keine Zahl.", key=bad)}
    rooms.save_weights(w)
    rooms.save_offsets(o)
    return {"ok": True, "message": t("Gewichte und Offsets gespeichert – sie gelten ab dem nächsten Regelzyklus.")}


def set_mode(body: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    """``{"mode": "off" | "shadow" | "active"}`` – stored as the option ``room_control_mode``."""
    from . import settings
    mode = str((body or {}).get("mode") or "") if isinstance(body, dict) else ""
    if mode not in MODES:
        return {"ok": False, "message": t("Nichts geändert.")}
    return settings.expert_save({"values": {"room_control_mode": mode}})
