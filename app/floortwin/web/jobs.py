"""Background jobs of the web dashboard (0.70.0).

The buttons that read the Home Assistant history (learn the compressor or the defrost profile, the
balancing export with raw nights) take from seconds to minutes – longer than a request should
block.  Each runs in a daemon thread of the web process, one at a time per name; the page polls
``GET /api/jobs``.  A job function returns ``(ok, message)`` or ``(ok, message, payload)``; a payload
(e.g. ZIP bytes) stays on the server and is served by its own route.
"""

from __future__ import annotations

import contextvars
import threading
from datetime import datetime, timezone
from typing import Any, Callable, Dict, Optional
from ..i18n import N_, t

_JOBS: Dict[str, Dict[str, Any]] = {}
_PAYLOAD: Dict[str, Any] = {}
_LOCK = threading.Lock()


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def state(name: str) -> Dict[str, Any]:
    with _LOCK:
        return dict(_JOBS.get(name) or {"running": False, "ok": None, "message": "", "started": None,
                                        "finished": None})


def states() -> Dict[str, Dict[str, Any]]:
    with _LOCK:
        return {k: dict(v) for k, v in _JOBS.items()}


def payload(name: str) -> Optional[Any]:
    with _LOCK:
        return _PAYLOAD.get(name)


def _run(name: str, fn: Callable[[], Any]) -> None:
    ok, msg, data = False, "", None
    try:
        res = fn()
        ok, msg = bool(res[0]), str(res[1])
        data = res[2] if len(res) > 2 else None
    except Exception as exc:                            # noqa: BLE001 – shown on the page
        ok, msg = False, t("Fehlgeschlagen: {e}", e=exc)
    with _LOCK:
        _JOBS[name].update(running=False, ok=ok, message=msg, finished=_now())
        if data is not None:
            _PAYLOAD[name] = data


def start(name: str, fn: Callable[[], Any], started_text: str) -> Dict[str, Any]:
    with _LOCK:
        if (_JOBS.get(name) or {}).get("running"):
            return {"ok": False, "message": t("Läuft schon.")}
        _JOBS[name] = {"running": True, "ok": None, "message": "", "started": _now(), "finished": None}
    ctx = contextvars.copy_context()                  # 0.78.0: the job's messages in the request's language
    threading.Thread(target=ctx.run, args=(_run, name, fn), name=f"floortwin-{name}", daemon=True).start()
    return {"ok": True, "message": started_text}


def clear() -> None:
    """For tests."""
    with _LOCK:
        _JOBS.clear()
        _PAYLOAD.clear()
