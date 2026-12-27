"""Status extras of the web dashboard (0.69.0).

What the old status page showed below "Jetzt": the switched circuits (return valves, room
thermostats), the daily profile of the unexplained heat with the airing detection, what was
learned about the fireplace, and the glossary.  The texts come from ``status_texts``.
"""

from __future__ import annotations

import logging
import os
from typing import Any, Dict, Optional

from .. import config
from .. import status_texts as tx
from . import live
from .data import _f
from .model import _clean, auto_params
from ..i18n import dec, num, t

LOGGER = logging.getLogger(__name__)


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
        lines.append(t("Gerade wird **gelüftet** (Raum in einer Stunde deutlich gefallen): Der Einbruch zählt nicht als "
                       "Wärmeverlust, die Vorhersage erwartet, dass der Raum zurückkommt."))
    if prof and prof.get("active"):
        lines.append(t("Unerklärte Wärme schwankt über den Tag um **{kw} kW** und wird in den Vorhersagen "
                       "berücksichtigt (Vorhersagefehler 4 h auf den Prüftagen {a} → {b} K; Stunden in UTC).",
                       kw=num(prof.get("range_kw") or 0.0, 2), a=dec(prof.get("val_mae_4h_without")),
                       b=dec(prof.get("val_mae_4h"))))
    elif prof:
        lines.append(t("Tagesprofil gelernt ({kw} kW Schwankung), bringt auf den Prüftagen aber keinen Vorteil "
                       "({a} → {b} K) – wird nicht verwendet.", kw=num(prof.get("range_kw") or 0.0, 2),
                       a=dec(prof.get("val_mae_4h_without")), b=dec(prof.get("val_mae_4h"))))
    hourly = (prof or {}).get("hourly_kw") or []
    return {"airing": airing, "has_profile": bool(prof), "active": bool(prof and prof.get("active")),
            "lines": lines, "hourly_kw": [_f(v, 3) for v in hourly] if len(hourly) == 24 else []}


def profiles_view() -> Dict[str, Any]:
    """0.95.0: the sun protection's learned daily course and the learned household per hour."""
    from .. import household, sunprofile
    out: Dict[str, Any] = {"sun_pct": [], "house_kw": []}
    if sunprofile.configured():
        share = (sunprofile.load_profile() or {}).get("hourly_share") or []
        if len(share) == 24 and any(v is not None for v in share):
            out["sun_pct"] = [None if v is None else _f(100 * float(v), 0) for v in share]
    if household.configured():
        try:
            from .. import state as state_store
            prof = (state_store.load() or {}).get(household.STATE_KEY) or {}
        except Exception:                             # noqa: BLE001 - the page works without it
            prof = {}
        kw, n = prof.get("kw") or [], prof.get("n") or []
        if len(kw) == 24 and len(n) == 24:
            out["house_kw"] = [_f(v, 2) if int(c) >= household.MIN_SAMPLES else None for v, c in zip(kw, n)]
            out["house_fixed_kw"] = _f(config.HOUSEHOLD_POWER_OFFSET_KW, 2)
    return out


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
    note = ((t("Zuletzt gelernt: {at} UTC.", at=str(at)[:16].replace("T", " ")) if at else t("Noch nicht gelernt."))
            + t(" Automatisch jede Nacht mit dem Fit ({time} Uhr).", time=config.TWO_NODE_FIT_TIME)
            + ("" if config.TWO_NODE_FIT_ENABLED else t(" Der nächtliche Fit ist aus (two_node_fit_enabled).")))
    return {"configured": True, "lines": tx.fire_text(now, learned), "curve": curve, "note": note,
            "requested": os.path.exists(tf.flag_file())}


def status_extras(row: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    row = row if row is not None else (live.row() or {})
    from .storage import comfort_view
    try:
        comfort = comfort_view(7)                     # 0.93.0: the overview's "im Band"
    except Exception:  # pragma: no cover - the overview works without it
        LOGGER.warning("Comfort figure failed", exc_info=True)
        comfort = None
    try:                                              # 0.94.0: open setup items on the overview
        from .setup import summary
        from .storage import _cached
        setup = _cached(("setup",), summary)
    except Exception:  # pragma: no cover - the overview works without it
        LOGGER.warning("Setup check failed", exc_info=True)
        setup = None
    return _clean({"valves": valves_view(row), "gains": gains_view(row), "fire": fire_status(row),
                   "profiles": profiles_view(),
                   "glossary": [t(g) for g in tx.GLOSSARY], "comfort": comfort, "setup": setup})


def fire_relearn() -> Dict[str, Any]:
    """The old "Kamin neu lernen": start the nightly fit now (it relearns the fireplace first)."""
    from .model import request_fit
    r = request_fit()
    if r.get("ok"):
        r["message"] = t("Angefordert – läuft im nächsten Zyklus im Hintergrund (einige Minuten).")
    return r
