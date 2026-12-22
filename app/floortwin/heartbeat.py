"""Sign of life of the control loop (0.98.0) for the Supervisor's watchdog.

The loop touches ``heartbeat`` in the data folder before and after every cycle – also after a cycle
that failed or could not reach Home Assistant, because a restart of the add-on would not help then.
``/api/health`` answers 503 once the file has not changed for :func:`limit_s`; the Supervisor
restarts the add-on after two such answers when its *Watchdog* switch is on.

The age is counted from the last change the web process has seen, on the monotonic clock: a clock
that jumps (a Raspberry Pi without a battery clock) or an old file after a restart is no alarm.
"""

from __future__ import annotations

import logging
import os
import time
from typing import Any, Dict, Optional

from . import config

LOGGER = logging.getLogger(__name__)
FILE = "heartbeat"
MIN_LIMIT_S = 45 * 60.0          # longer than any single cycle with its request timeouts


def _path() -> str:
    return os.path.join(str(config.DATA_DIR), FILE)


def beat() -> None:
    """Control loop: still running."""
    try:
        os.makedirs(str(config.DATA_DIR), exist_ok=True)
        with open(_path(), "w", encoding="utf-8") as fh:
            fh.write(repr(time.time()))
    except OSError as exc:
        LOGGER.warning("Heartbeat not written: %s", exc)


def limit_s() -> float:
    return max(MIN_LIMIT_S, 4.0 * 60.0 * float(getattr(config, "CYCLE_INTERVAL_MINUTES", 10) or 10))


class Watch:
    """The web process' view of the heartbeat."""

    def __init__(self, now: Optional[float] = None) -> None:
        self.value = self._read()
        self.seen = time.monotonic() if now is None else now

    @staticmethod
    def _read() -> Optional[str]:
        try:
            with open(_path(), encoding="utf-8") as fh:
                return fh.read()
        except OSError:
            return None

    def check(self, now: Optional[float] = None) -> Dict[str, Any]:
        now = time.monotonic() if now is None else now
        value = self._read()
        if value != self.value:
            self.value, self.seen = value, now
        age = max(0.0, now - self.seen)
        return {"ok": age <= limit_s(), "loop_silent_s": round(age), "limit_s": round(limit_s())}
