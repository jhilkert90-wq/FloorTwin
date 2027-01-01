"""Background job behind the dashboard's "Übernehmen" / "Import entfernen" buttons (0.40.0).

The dashboard only writes a flag file (``import/apply.flag``: ``apply`` or ``remove``); the control
loop calls :func:`maybe_start`, which runs the steps in a thread:

1. build the applied import from the saved mapping (or remove it), then find where Home Assistant's own
   values begin – they come first – and compare both (0.106.1, :mod:`floortwin.import_ha`);
2. relearn the profiles from the whole import (compressor, defrost, COP map, DHW with all days,
   fireplace); every day counts the same (0.41.0);
3. (0.108.0) an area separated from the import (``influx_import.AREAS``) relearns from Home Assistant
   alone, within the fit window; action ``areas`` relearns only the areas whose choice changed;
4. last (the fit run also updates the profiles, so it must not overlap step 2): ask the fit for a store rebuild and the window comparison (60 days against all heating days).

Each step's result goes to ``import/status.json`` for the page.
"""

from __future__ import annotations

import logging
import os
import threading
import time
from datetime import datetime, timezone
from typing import Any, Callable, Dict, List, Optional, Tuple

from . import influx_import as ii
from .i18n import N_

LOGGER = logging.getLogger(__name__)

RETRY_S = 3600.0               # 0.108.0: next try for an area whose relearn failed
CUT_OFF = N_("Das Add-on wurde zweimal mitten im Lauf neu gestartet. Den Import bitte erneut anwenden.")
FLAG = "apply.flag"
STATUS = "status.json"
_THREAD: Optional[threading.Thread] = None
_LAST_TRY: Optional[float] = None
FIRE_TARGETS = ("fireplace_temp_entity",)
STATS_TARGETS = ("thermal_power_entity", "power_consumption_entity", "outdoor_temp_entity")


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
                                        "days_heating", "days_not_suitable", "hours_removed") if k in res}
    return {"result": str(res)[:200]}


def _all_ok(res: Any) -> bool:
    return not (isinstance(res, dict) and res.get("status") == "error")


def _fireplace(ha_client: Any, forget: Optional[float]) -> Any:
    """Read the fireplace's history again; ``forget``: first drop the fires until then (the import's)."""
    from . import fireplace, firesave
    if forget is not None and fireplace.configured():
        fireplace.forget_import(forget)
    if firesave.configured():                            # the next hourly update of the statistics reads it again
        firesave.forget_import(forget if forget is not None else 0.0)
    return fireplace.fetch(ha_client, reset=True)


def _statistics(ha_client: Any, since: Optional[datetime]) -> Any:
    """Fill the statistics from the import again (``since``), or drop the hours it gave."""
    from . import history_overlay, stats
    if not stats.configured():
        return {"status": "skipped", "reason": "statistics not configured"}
    if since is not None:
        return stats.exclusive(lambda: stats.update(ha_client, since=since))
    end = history_overlay.import_ends(STATS_TARGETS)
    return {"status": "ok"} if end is None else stats.exclusive(lambda: stats.forget_import(end))


def _profiles(ha_client: Any, since_of: Callable[[str], Optional[datetime]], forget_fires: Optional[float]
              ) -> List[Tuple[str, str, Callable[[], Any]]]:
    """(area, step, relearn) of the calculations that keep their own memory."""
    from . import copmap_job, dfprofile, dhw_calib, history_overlay, hpprofile
    hp = since_of("heat_pump")

    def dhw() -> Any:
        with history_overlay.day_classes(history_overlay.ALL_CLASSES):   # summer charges count too
            return dhw_calib.calibrate(ha_client, since=since_of("dhw"))

    return [("heat_pump", "hpprofile", lambda: hpprofile.update(ha_client, since=hp, reset=True)),
            ("heat_pump", "dfprofile", lambda: dfprofile.update(ha_client, since=hp, reset=True)),
            ("heat_pump", "copmap", lambda: copmap_job.relearn(ha_client, since=hp)),
            ("dhw", "dhw_calib", dhw),
            ("fireplace", "fireplace", lambda: _fireplace(ha_client, forget_fires))]


def areas_open() -> bool:
    """0.108.0: the applied import does not match the owner's choice (option switched, choice changed), or an
    area still has to relearn."""
    from . import history_overlay
    st = history_overlay._state()
    if not st:
        return False
    man = st["manifest"]
    if set(man.get("separated") or ()) != set(ii.wanted_separated()):
        return True
    return bool(man.get("pending")) and (_LAST_TRY is None or time.time() - _LAST_TRY >= RETRY_S)


def run_areas(ha_client: Any, step: Callable[[str, Callable[[], Any]], Any]) -> bool:
    """Serve the import to the wanted areas only and relearn those that changed; whether all of it worked.

    The rest is not touched: a heat pump that keeps the import keeps its profiles as they are."""
    from . import fit, history_overlay
    man = ii.load_manifest()
    if not man:
        return False
    if "ha" not in man:                                  # where Home Assistant begins decides what is dropped
        from . import import_ha
        step("ha", lambda: import_ha.update(ha_client))
    want = set(ii.wanted_separated())
    changed = (want ^ set(man.get("separated") or ())) | set(man.get("pending") or ())
    ii.update_manifest(separated=[a for a in ii.AREAS if a in want], pending=[a for a in ii.AREAS if a in changed])
    first = man.get("from")

    def since_of(name: str) -> Optional[datetime]:
        return None if name in want or not first else datetime.fromtimestamp(float(first), tz=timezone.utc)

    pv = "pv" in changed and history_overlay.PV_TARGET in (man.get("targets") or {})
    fires = history_overlay.import_ends(FIRE_TARGETS) if "fireplace" in want else None
    todo = [(name, fn, {area}) for area, name, fn in _profiles(ha_client, since_of, fires) if area in changed]
    if "statistics" in changed or (pv and "statistics" not in want):
        todo.append(("stats", lambda: _statistics(ha_client, since_of("statistics")), {"statistics", "pv"}))
    if "house" in changed or pv:
        todo.append(("fit", lambda: (fit.request_rebuild(), None if "house" in want else fit.request_compare(),
                                     {"status": "ok"})[-1], {"house", "pv"}))
    elif "fireplace" in changed:
        todo.append(("fit", lambda: (fit.request_run(), {"status": "ok"})[1], {"fireplace"}))
    failed: set = set()
    for name, fn, areas in todo:
        if not step(name, fn):
            failed |= areas & changed
    ii.update_manifest(pending=[a for a in ii.AREAS if a in failed])
    return not failed


def run(ha_client: Any, action: str = "apply", again: bool = False) -> Dict[str, Any]:
    """Apply (or remove) the import and relearn everything, or only the changed areas; returns the status.
    ``again``: the second try after a restart of the add-on in the middle of it."""
    global _LAST_TRY
    from . import fit, history_overlay
    _LAST_TRY = time.time()
    status: Dict[str, Any] = {"state": "running", "action": action, "started": _now(), "steps": []}
    if again:
        status["again"] = True
    spath = os.path.join(ii.import_dir(), STATUS)
    ii._write_json(spath, status)

    def step(name: str, fn: Callable[[], Any]) -> Any:
        try:
            res = fn()
            ok = _all_ok(res)
            status["steps"].append(dict(_short(res), step=name, ok=ok))
        except Exception as exc:                         # one step failing never stops the others
            LOGGER.warning("History import step %s failed", name, exc_info=True)
            res = None
            status["steps"].append({"step": name, "ok": False, "reason": str(exc)})
        ii._write_json(spath, status)
        return res

    def done() -> Dict[str, Any]:
        status.update(state="done", finished=_now(),
                      ok=all(s.get("ok") for s in status["steps"]))
        ii._write_json(spath, status)
        LOGGER.info("History import %s finished: %s", action,
                    ", ".join(f"{s['step']}={'ok' if s.get('ok') else 'failed'}" for s in status["steps"]))
        return status

    def ok_step(name: str, fn: Callable[[], Any]) -> bool:
        step(name, fn)
        return bool(status["steps"][-1]["ok"])

    if action == "areas":
        run_areas(ha_client, ok_step)
        return done()
    since: Optional[datetime] = None
    fires = history_overlay.import_ends(FIRE_TARGETS)    # the fires of the import that goes or is replaced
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
    sep = set((ii.load_manifest() or {}).get("separated") or ())      # as built; a choice made since follows as "areas"
    for _area, name, fn in _profiles(ha_client, lambda a: None if a in sep else since, fires):
        step(name, fn)
    if "statistics" in sep:
        step("stats", lambda: _statistics(ha_client, None))
    # last: the fit run also updates the profiles incrementally, so it must not overlap the relearn
    step("fit", lambda: (fit.request_rebuild(), fit.request_compare() if action == "apply" else None,
                         {"status": "ok"})[-1])
    return done()


def _cut_off() -> Optional[str]:
    """0.133.1: the action of a job that a restart of the add-on cut off in the middle; it runs once more.  Before, the
    page said "running" for good and what was still to be learned from the import was left out.  Cut off a second time
    it counts as failed, so that a job the computer cannot finish does not come back after every restart."""
    st = load_status()
    if _THREAD is not None or not isinstance(st, dict) or st.get("state") != "running":
        return None
    if not st.get("again"):
        return str(st.get("action") or "apply")
    steps = st.get("steps") if isinstance(st.get("steps"), list) else []
    st.update(state="error", finished=_now(), ok=False, steps=steps + [{"step": "restart", "ok": False, "reason": CUT_OFF}])
    ii._write_json(os.path.join(ii.import_dir(), STATUS), st)
    return None


def maybe_start(ha_client: Any) -> bool:
    """Control loop: start the job when the dashboard asked for it, and again after a restart cut it off."""
    global _THREAD
    from . import fit
    if running():
        return False
    path = flag_path()
    asked = os.path.exists(path)
    cut = None if asked else _cut_off()
    if not (asked or cut or areas_open()) or fit.running():   # 0.108.0: the fit writes the same profiles
        return False
    action = cut or "areas"
    if asked:
        try:
            with open(path, encoding="utf-8") as fh:
                action = fh.read().strip() or "apply"
            os.remove(path)
        except OSError:
            return False
    if action not in ("apply", "remove", "areas"):
        action = "apply"
    if asked and action != "areas":
        from . import backup
        backup.before_import()
    _THREAD = threading.Thread(target=run, args=(ha_client, action, True) if cut else (ha_client, action), name="history-import", daemon=True)
    _THREAD.start()
    return True
