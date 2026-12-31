"""Persistent FloorTwin state (one JSON file, written atomically)."""

from __future__ import annotations

import json
import logging
import os
import shutil
import time
from typing import Any, Dict, Optional

from . import config

LOGGER = logging.getLogger(__name__)
STATE_FILE = "floortwin_state.json"
VERSION = 1
BACKUP = ".bak"
FAILED = ".failed"                 # a state every cycle failed with, set aside by :func:`set_aside`
BACKUP_EVERY_S = 3.0 * 3600.0


def path() -> str:
    return os.path.join(str(config.DATA_DIR), STATE_FILE)


def _default(obj: Any) -> Any:
    if hasattr(obj, "item"):
        return obj.item()
    if hasattr(obj, "tolist"):
        return obj.tolist()
    return str(obj)


def fresh() -> Dict[str, Any]:
    return {"version": VERSION}


def _read(name: str) -> Optional[Dict[str, Any]]:
    with open(name, encoding="utf-8") as fh:
        data = json.load(fh)
    return data if isinstance(data, dict) and data.get("version") == VERSION else None


def load_copy() -> Optional[Dict[str, Any]]:
    """The second copy (at most a few hours old), None without a usable one."""
    try:
        return _read(path() + BACKUP)
    except (OSError, ValueError):
        return None


def load() -> Dict[str, Any]:
    try:
        return _read(path()) or fresh()
    except FileNotFoundError:
        return fresh()
    except (OSError, ValueError) as exc:          # cut off by a power failure
        data = load_copy()
        LOGGER.warning("State file unreadable (%s) – %s", exc, "starting fresh" if data is None else "its copy is used")
        return data or fresh()


def set_aside() -> None:
    """Keep the stored state under another name, for the search for the fault."""
    try:
        shutil.copyfile(path(), path() + FAILED)
    except OSError:
        LOGGER.debug("State not set aside", exc_info=True)


def _write(target: str, text: str) -> None:
    """Whole or not at all: without fsync a power failure can leave an empty file after the rename."""
    with open(target + ".tmp", "w", encoding="utf-8") as fh:
        fh.write(text)
        fh.flush()
        os.fsync(fh.fileno())
    os.replace(target + ".tmp", target)


def save(data: Dict[str, Any]) -> None:
    data["version"] = VERSION
    target = path()
    os.makedirs(os.path.dirname(target) or ".", exist_ok=True)
    text = json.dumps(data, default=_default)
    _write(target, text)
    try:                                          # what was learned for weeks: a second copy, renewed now and then
        age = time.time() - os.path.getmtime(target + BACKUP)
    except OSError:
        age = None
    if age is None or not 0.0 <= age < BACKUP_EVERY_S:
        _write(target + BACKUP, text)
