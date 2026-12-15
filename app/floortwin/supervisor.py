"""Write add-on options from the dashboard ("Übernehmen").

The options are stored by the Home Assistant Supervisor
(``POST /addons/self/options``, needs ``hassio_api``), so they survive restarts
and show up on the configuration page.  The merged options are also written to
the options file the control loop reads; ``config.reload_if_changed`` picks
them up in the next cycle without a restart.  Without a Supervisor (tests,
development) only the options file is written.
"""

from __future__ import annotations

import json
import logging
import os
from typing import Any, Dict, Tuple

import requests

from . import config
from .i18n import N_, t

LOGGER = logging.getLogger(__name__)
SUPERVISOR_URL = os.environ.get("FLOORTWIN_SUPERVISOR_URL", "http://supervisor")


def _read_options(path: str) -> Dict[str, Any]:
    try:
        with open(path, encoding="utf-8") as fh:
            return json.load(fh) or {}
    except (OSError, ValueError):
        return dict(getattr(config, "OPTIONS", {}) or {})


def save_options(changes: Dict[str, Any]) -> Tuple[bool, str]:
    """Merge ``changes`` into the add-on options. Returns (ok, message)."""
    options = _read_options(config.OPTIONS_FILE)
    options.update(changes)
    return replace_options(options)


def read_options() -> Dict[str, Any]:
    """The saved add-on options (what the user set; missing keys use the defaults)."""
    return _read_options(config.OPTIONS_FILE)


def replace_options(options: Dict[str, Any]) -> Tuple[bool, str]:
    """Write the whole option set (0.81.0: also to drop expert values). Returns (ok, message)."""
    path = config.OPTIONS_FILE
    token = os.environ.get("SUPERVISOR_TOKEN")
    if token:
        try:
            resp = requests.post(f"{SUPERVISOR_URL}/addons/self/options", json={"options": options},
                                 headers={"Authorization": f"Bearer {token}"}, timeout=15)
        except requests.RequestException as exc:
            return False, t("Supervisor nicht erreichbar: {e}", e=exc)
        if resp.status_code >= 300:
            try:
                msg = resp.json().get("message") or resp.text
            except ValueError:
                msg = resp.text
            return False, t("Supervisor lehnt die Optionen ab: {msg}", msg=msg)
    try:
        with open(path + ".tmp", "w", encoding="utf-8") as fh:
            json.dump(options, fh, indent=2)
        os.replace(path + ".tmp", path)
    except OSError as exc:
        if not token:
            return False, t("Optionsdatei nicht schreibbar: {e}", e=exc)
        LOGGER.warning("Options file not written (%s); the Supervisor has the new options", exc)
    return True, t("Übernommen – FloorTwin nutzt die Werte ab dem nächsten Zyklus.")
