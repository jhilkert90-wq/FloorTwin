"""Persistent FloorTwin state (one JSON file, written atomically)."""

from __future__ import annotations

import json
import logging
import os
from typing import Any, Dict

from . import config

LOGGER = logging.getLogger(__name__)
STATE_FILE = "floortwin_state.json"
VERSION = 1


def path() -> str:
    return os.path.join(str(config.DATA_DIR), STATE_FILE)


def _default(obj: Any) -> Any:
    if hasattr(obj, "item"):
        return obj.item()
    if hasattr(obj, "tolist"):
        return obj.tolist()
    return str(obj)


def load() -> Dict[str, Any]:
    try:
        with open(path(), encoding="utf-8") as fh:
            data = json.load(fh)
        if isinstance(data, dict) and data.get("version") == VERSION:
            return data
    except FileNotFoundError:
        pass
    except (OSError, ValueError) as exc:
        LOGGER.warning("State file unreadable (%s) – starting fresh", exc)
    return {"version": VERSION}


def save(data: Dict[str, Any]) -> None:
    data["version"] = VERSION
    target = path()
    os.makedirs(os.path.dirname(target) or ".", exist_ok=True)
    tmp = target + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(data, fh, default=_default)
    os.replace(tmp, target)
