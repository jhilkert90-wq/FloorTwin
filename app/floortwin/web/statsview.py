"""Statistik page (0.75.0): energy, costs and performance factors per day, month and year."""

from __future__ import annotations

import threading
import time
from typing import Any, Dict, Tuple
from ..i18n import t

_CACHE: Dict[str, Tuple[float, Dict[str, Any]]] = {}
_LOCK = threading.Lock()
CACHE_S = 60.0


def view(period: Any = "day") -> Dict[str, Any]:
    from .. import i18n, stats
    p = str(period or "day")
    p = p if p in stats.PERIODS else "day"
    now = time.time()
    key = f"{i18n.current()}|{p}"                         # 0.78.0: one cache per language
    with _LOCK:
        hit = _CACHE.get(key)
        if hit and 0.0 <= now - hit[0] < CACHE_S:
            return hit[1]
    out = stats.summary(p)
    with _LOCK:
        _CACHE[key] = (now, out)
    return out


def relearn() -> Dict[str, Any]:
    from .. import stats
    if not stats.configured():
        return {"ok": False, "message": t("Für die Statistik werden Wärme-, Strom- und Außentemperatur-Entität benötigt.")}
    try:
        stats.request_relearn()
    except OSError as exc:
        return {"ok": False, "message": t("Konnte die Neuberechnung nicht anfordern: {exc}", exc=exc)}
    with _LOCK:
        _CACHE.clear()
    return {"ok": True, "message": t("Angefordert – FloorTwin rechnet die Statistik im nächsten Zyklus aus dem "
                                     "ganzen Verlauf neu (im Hintergrund, einige Minuten).")}
