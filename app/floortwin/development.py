"""Features under trial (0.98.0) – the dashboard page *Entwicklung*.

The way of every new feature:

1. It starts here: an expert option whose default is ``off``, plus an entry in :data:`FEATURES`.
   Switched off, FloorTwin computes exactly as without it.
2. The page shows what it does, since when, what was measured so far and where it will move.
3. Only after the owner's explicit release its entry is removed, the option joins its expert group
   (``web/settings.py``, never the "other" group) and ``tests/fixtures/released_options.json``.
   The option keeps its name, so a saved setting stays.
4. A feature that is not released is removed with its code.

Bug fixes, safety and documentation go straight to their place; a fix that changes the control
noticeably starts here too.  ``tests/test_development.py`` checks the rule for every option.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Dict, List, Optional

from . import config
from .i18n import t


@dataclass(frozen=True)
class Feature:
    option: str                     # key in config.DEFAULTS, its default is ``off``
    name: str                       # texts in German inside N_(), translated in locale/en.json
    text: str                       # what it does, in one or two sentences
    since: str                      # version that brought it
    place: str                      # where it goes once released
    measured: str = ""              # results so far
    on: Any = True                  # option value for on ...
    off: Any = False                # ... and off


FEATURES: List[Feature] = []


def options() -> set:
    return {f.option for f in FEATURES}


def _find(option: str) -> Optional[Feature]:
    return next((f for f in FEATURES if f.option == option), None)


def view() -> Dict[str, Any]:
    """The page's data in the request's language."""
    return {"features": [{"option": f.option, "name": t(f.name), "text": t(f.text), "since": f.since,
                          "place": t(f.place), "measured": t(f.measured) if f.measured else "",
                          "on": getattr(config, f.option.upper(), f.off) != f.off} for f in FEATURES]}


def switch(body: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    """Switch one feature (``{"option": key, "on": bool}``); the control uses it from the next cycle."""
    from .web import settings
    body = body or {}
    f = _find(str(body.get("option") or ""))
    if f is None or not isinstance(body.get("on"), bool):
        return {"ok": False, "message": t("Unbekannte Option.")}
    res = settings.expert_save({"values": {f.option: f.on if body["on"] else f.off}})
    if res.get("ok"):
        res["message"] = (t("Eingeschaltet – ab dem nächsten Regelzyklus.") if body["on"]
                          else t("Ausgeschaltet – ab dem nächsten Regelzyklus."))
    return res
