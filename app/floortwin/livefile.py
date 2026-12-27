"""What the minute loop knows between two cycles, for the dashboard (``live.json``, 0.120.0).

The cycle log has a row every ten minutes and the state file is written with it.  The limit that the minute
controller trims and the account of the running heating window change every minute; :func:`write` puts them into a
small file, :func:`read` gives them back while they are fresh.  Display only: the control never reads the file.
"""

from __future__ import annotations

import json
import logging
import os
from typing import Any, Dict, Optional

from . import config

LOGGER = logging.getLogger(__name__)
LIVE_FILE = "live.json"
MAX_AGE_S = 180.0


def path() -> str:
    return os.path.join(str(config.DATA_DIR), LIVE_FILE)


def write(now: float, st: Dict[str, Any], ctx: Dict[str, Any], tick: Dict[str, Any]) -> None:
    """After a minute tick: limit in force, state of the minute controller and the heating window's account."""
    w = st.get("window") or {}
    data = {"at": float(now), "hz": ctx.get("hz"), "status": ctx.get("status"), "mode": ctx.get("mode"),
            "tick": tick, "window": {"t": w.get("t"), "cur": w.get("cur")}}
    try:
        tmp = path() + ".tmp"
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump(data, fh, default=float)
        os.replace(tmp, path())
    except (OSError, TypeError, ValueError):
        LOGGER.debug("Live file not written", exc_info=True)


def read(now: float) -> Optional[Dict[str, Any]]:
    """The newest values, None when there are none of the last three minutes."""
    try:
        with open(path(), encoding="utf-8") as fh:
            data = json.load(fh)
        return data if -60.0 <= now - float(data["at"]) <= MAX_AGE_S else None
    except (OSError, ValueError, TypeError, KeyError):
        return None
