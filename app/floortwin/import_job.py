"""Background job behind the dashboard's "Übernehmen" / "Import entfernen" buttons (0.40.0).

The dashboard only writes a flag file (``import/apply.flag``: ``apply`` or ``remove``); the control
loop calls :func:`maybe_start`, which runs the steps in a thread:

1. build the applied import from the saved mapping (or remove it), then find where Home Assistant's own
   values begin – they come first – and compare both (0.106.1, :mod:`floortwin.import_ha`);
2. relearn the profiles from the whole import (compressor, defrost, COP map, DHW with all days,
   fireplace); every day counts the same (0.41.0);
3. last (the fit run also updates the profiles, so it must not overlap step 2): ask the fit for a store rebuild and the window comparison (60 days against all heating days).

Each step's result goes to ``import/status.json`` for the page.
"""

from __future__ import annotations

import logging
import os
import threading
from datetime import datetime, timezone
from typing import Any, Callable, Dict, List, Optional, Tuple

from . import influx_import as ii

LOGGER = logging.getLogger(__name__)

FLAG = "apply.flag"
STATUS = "status.json"
_THREAD: Optional[threading.Thread] = None


def flag_path() -> str:
    return os.path.join(ii.import_dir(), FLAG)


def request_apply(action: str = "apply") -> None:
    """Dashboard: ask the control loop to apply (or remove) the import."""
    os.makedirs(ii.import_dir(), exist_ok=True)
    with open(flag_path(), "w", encoding="utf-8") as fh:
        fh.write(action)
    ii._write_json(os.path.join(ii.import_dir(), STATUS),
                   {"state": "requested", "action": action, "at": _now(), "steps": []})


def load_status() -> Optional[Dict[str, Any]]:
    return ii._read_json(os.path.join(ii.import_dir(), STATUS))


def running() -> bool:
    return _THREAD is not None and _THREAD.is_alive()


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _short(res: Any) -> Dict[str, Any]:
    if isinstance(res, dict):
        return {k: res.get(k) for k in ("status", "reason", "days", "minutes", "points", "targets",
                                        "days_heating", "days_not_suitable") if k in res}
    return {"result": str(res)[:200]}


def run(ha_client: Any, action: str = "apply") -> Dict[str, Any]:
    """Apply (or remove) the import and relearn everything; returns the status."""
    from . import copmap_job, dfprofile, dhw_calib, fireplace, fit, hpprofile
    status: Dict[str, Any] = {"state": "running", "action": action, "started": _now(), "steps": []}
    spath = os.path.join(ii.import_dir(), STATUS)

    def step(name: str, fn: Callable[[], Any]) -> Any:
        try:
            res = fn()
            ok = not (isinstance(res, dict) and res.get("status") == "error")
            status["steps"].append(dict(_short(res), step=name, ok=ok))
        except Exception as exc:                         # one step failing never stops the others
            LOGGER.warning("History import step %s failed", name, exc_info=True)
            res = None
            status["steps"].append({"step": name, "ok": False, "reason": str(exc)})
        ii._write_json(spath, status)
        return res

    since: Optional[datetime] = None
    if action == "remove":
        step("remove", lambda: (ii.remove_applied(), {"status": "ok"})[1])
    else:
        res = step("build", ii.build)
        if not isinstance(res, dict) or res.get("status") != "ok":
            status.update(state="error", finished=_now())
            ii._write_json(spath, status)
            return status
        from . import import_ha
        step("ha", lambda: import_ha.update(ha_client))
        if res.get("from"):
            since = datetime.fromtimestamp(float(res["from"]), tz=timezone.utc)
    from . import history_overlay

    def dhw_all_days() -> Any:
        with history_overlay.day_classes(history_overlay.ALL_CLASSES):   # summer charges count too
            return dhw_calib.calibrate(ha_client, since=since)

    jobs: List[Tuple[str, Callable[[], Any]]] = [
        ("hpprofile", lambda: hpprofile.update(ha_client, since=since, reset=True)),
        ("dfprofile", lambda: dfprofile.update(ha_client, since=since, reset=True)),
        ("copmap", lambda: copmap_job.relearn(ha_client, since=since)),
        ("dhw_calib", dhw_all_days),
        ("fireplace", lambda: fireplace.fetch(ha_client, reset=True)),
    ]
    for name, fn in jobs:
        step(name, fn)
    # last: the fit run also updates the profiles incrementally, so it must not overlap the relearn
    step("fit", lambda: (fit.request_rebuild(), fit.request_compare() if action == "apply" else None,
                         {"status": "ok"})[-1])
    status.update(state="done", finished=_now(),
                  ok=all(s.get("ok") for s in status["steps"]))
    ii._write_json(spath, status)
    LOGGER.info("History import %s finished: %s", action,
                ", ".join(f"{s['step']}={'ok' if s.get('ok') else 'failed'}" for s in status["steps"]))
    return status


def maybe_start(ha_client: Any) -> bool:
    """Control loop: start the job when the dashboard asked for it."""
    global _THREAD
    path = flag_path()
    if running() or not os.path.exists(path):
        return False
    try:
        with open(path, encoding="utf-8") as fh:
            action = fh.read().strip() or "apply"
        os.remove(path)
    except OSError:
        return False
    if action not in ("apply", "remove"):
        action = "apply"
    _THREAD = threading.Thread(target=run, args=(ha_client, action), name="history-import", daemon=True)
    _THREAD.start()
    return True
