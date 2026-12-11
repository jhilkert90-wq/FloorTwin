"""Status extras of the web dashboard (0.69.0).

What the old status page showed below "Jetzt": the switched circuits (return valves, room
thermostats), the daily profile of the unexplained heat with the airing detection, what was
learned about the fireplace, and the glossary.  The texts come from ``status_texts`` (shared with
the Streamlit page).
"""

from __future__ import annotations

import os
from typing import Any, Dict, Optional

from .. import config
from .. import status_texts as tx
from .data import _f, last_cycle
from .model import _clean, auto_params


def valves_view(row: Dict[str, Any]) -> Dict[str, Any]:
    from .. import valves
    if not valves.configured():
        return {"configured": False}
    kv = float((auto_params() or {}).get("kv", config.TWO_NODE_KV) or 0.0)
    prof = valves.load_profile() or {}
    share = prof.get("hourly_share") or []
    return {"configured": True, "lines": tx.valve_lines(row.get("meas") or {}, prof, kv, valves.entities()),
            "hourly_pct": [_f(100 * float(v), 0) for v in share] if len(share) == 24 else []}


def gains_view(row: Dict[str, Any]) -> Dict[str, Any]:
    from .. import gains
    airing = bool((row.get("observer") or {}).get("airing"))
    prof = gains.load_profile() if gains.enabled() else None
    lines = []
    if airing:
        lines.append("Gerade wird **gelüftet** (Raum in einer Stunde deutlich gefallen): Der Einbruch zählt nicht als "
                     "Wärmeverlust, die Vorhersage erwartet, dass der Raum zurückkommt.")
    if prof and prof.get("active"):
        lines.append(f"Unerklärte Wärme schwankt über den Tag um **{float(prof.get('range_kw') or 0.0):.2f} kW** "
                     f"und wird in den Vorhersagen berücksichtigt (Vorhersagefehler 4 h auf den Prüftagen "
                     f"{prof.get('val_mae_4h_without')} → {prof.get('val_mae_4h')} K; Stunden in UTC).")
    elif prof:
        lines.append(f"Tagesprofil gelernt ({float(prof.get('range_kw') or 0.0):.2f} kW Schwankung), bringt auf den "
                     f"Prüftagen aber keinen Vorteil ({prof.get('val_mae_4h_without')} → {prof.get('val_mae_4h')} K) "
                     "– wird nicht verwendet.")
    hourly = (prof or {}).get("hourly_kw") or []
    return {"airing": airing, "has_profile": bool(prof), "active": bool(prof and prof.get("active")),
            "lines": lines, "hourly_kw": [_f(v, 3) for v in hourly] if len(hourly) == 24 else []}


def fire_status(row: Dict[str, Any]) -> Dict[str, Any]:
    from .. import fireplace
    from .. import fit as tf
    if not fireplace.configured():
        return {"configured": False}
    learned = fireplace.load()
    now = dict(row.get("fire") or {})
    if not now and (row.get("meas") or {}).get("fire_temp") is not None:
        now = {"temp": row["meas"]["fire_temp"]}
    k = learned.get("k")
    curve = []
    if k is not None:
        curve = [[_f(i * fireplace.STEP_H, 2), _f(v * float(k), 2)] for i, v in enumerate(fireplace.curve(learned))]
    at = learned.get("learned_at")
    note = ((f"Zuletzt gelernt: {str(at)[:16].replace('T', ' ')} UTC." if at else "Noch nicht gelernt.")
            + f" Automatisch jede Nacht mit dem Fit ({config.TWO_NODE_FIT_TIME} Uhr)."
            + ("" if config.TWO_NODE_FIT_ENABLED else " Der nächtliche Fit ist aus (two_node_fit_enabled)."))
    return {"configured": True, "lines": tx.fire_text(now, learned), "curve": curve, "note": note,
            "requested": os.path.exists(tf.flag_file())}


def status_extras(row: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    row = row if row is not None else (last_cycle() or {})
    return _clean({"valves": valves_view(row), "gains": gains_view(row), "fire": fire_status(row),
                   "glossary": list(tx.GLOSSARY)})


def fire_relearn() -> Dict[str, Any]:
    """The old "Kamin neu lernen": start the nightly fit now (it relearns the fireplace first)."""
    from .model import request_fit
    r = request_fit()
    if r.get("ok"):
        r["message"] = "Angefordert – läuft im nächsten Zyklus im Hintergrund (einige Minuten)."
    return r
