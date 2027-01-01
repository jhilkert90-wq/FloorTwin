"""The card "Sicherung" (0.137.0): on the page *Entwicklung*, and on *Einstellungen* while FloorTwin is not set up yet."""

from __future__ import annotations

import logging
import os
from datetime import datetime
from typing import Any, Dict, List, Optional, Tuple

from .. import backup, config
from ..i18n import N_, current, num, t

LOGGER = logging.getLogger(__name__)

PART_NAMES = {"all": N_("alles"), "settings": N_("nur Einstellungen"), "learned": N_("nur Gelerntes")}


def _when(ts: Optional[float]) -> str:
    if ts is None:
        return "–"
    from .. import location
    return datetime.fromtimestamp(ts, location.tz()).strftime("%d.%m.%Y %H:%M" if current() == "de" else "%Y-%m-%d %H:%M")


def _text(err: Any) -> str:
    return t(str(err.get("key") or ""), **(err.get("args") or {})) if isinstance(err, dict) else ""


def _missing() -> Optional[List[str]]:
    """Entities FloorTwin reads that Home Assistant does not know; None: not reachable."""
    from .. import health
    from . import setup
    states = setup.live_states()
    return None if not states else [f"{e} ({role})" for e, role in health.inputs() if e not in states]


def _restored(r: Any) -> Optional[Dict[str, Any]]:
    if not isinstance(r, dict):
        return None
    when = _when(backup._ts(r.get("at")))
    if not r.get("ok"):
        return {"ok": False, "text": t("Zurückspielen am {t} nicht gelungen: {e}", t=when, e=_text(r.get("error")))}
    parts = [t("Zurückgespielt am {t}: {part} aus der Sicherung vom {c}.", t=when, part=t(PART_NAMES.get(r.get("part"), "alles")),
               c=_when(backup._ts(r.get("created")))),
             t("Der Stand davor liegt in {name}.", name=r.get("before") or "–")]
    if r.get("unknown"):
        parts.append(t("Nicht mehr vorhandene Optionen: {names}.", names=", ".join(r["unknown"])))
    if r.get("shadow") and config.MODE != "active":
        parts.append(t("FloorTwin läuft im Modus „shadow“ und sendet nichts. Stelle mode auf „active“, wenn alle Fühler da sind."))
    return {"ok": True, "text": " ".join(parts), "missing": _missing()}


def view() -> Dict[str, Any]:
    st = backup.status()
    return {"on": bool(config.BACKUP_ENABLED), "folder": backup.folder(), "own_folder": backup.folder().startswith(str(config.DATA_DIR)),
            "fresh": not str(config.INDOOR_TEMP_ENTITY or "").strip(), "pending": backup.requested(),
            "error": _text(st.get("error")), "restored": _restored(st.get("restored")),
            "parts": [[k, t(v)] for k, v in PART_NAMES.items()],
            "list": [{"name": e["name"], "ok": e["ok"], "when": _when(e["t"]), "kind": t(backup.KINDS[e["kind"]]), "version": e["version"],
                      "mb": None if e["size"] is None else num(e["size"] / 1e6, 1), "log": e["log"]} for e in backup.entries()]}


def _failed(exc: Exception) -> Dict[str, Any]:
    if isinstance(exc, backup.BackupError):
        return {"ok": False, "message": exc.text()}
    LOGGER.warning("Backup action failed", exc_info=True)
    return {"ok": False, "message": t("Sicherung nicht geschrieben: {e}", e=f"{type(exc).__name__}: {exc}")}


def now(_body: Any = None) -> Dict[str, Any]:
    try:
        e = backup.create("manual", log=True)
    except Exception as exc:                             # noqa: BLE001 - told on the page
        return _failed(exc)
    return {"ok": True, "message": t("Gesichert und geprüft: {name} ({mb} MB).", name=e["name"], mb=num((e.get("size") or 0) / 1e6, 1))}


def restore(body: Any) -> Dict[str, Any]:
    body = body if isinstance(body, dict) else {}
    try:
        backup.request_restore(body.get("name"), str(body.get("part") or ""))
    except Exception as exc:                             # noqa: BLE001
        return _failed(exc)
    return {"ok": True, "message": t("Sicherung geprüft. FloorTwin startet in den nächsten Sekunden neu und spielt sie zurück. Läuft gerade der nächtliche Fit, wartet es darauf.")}


def remove(body: Any) -> Dict[str, Any]:
    name = (body if isinstance(body, dict) else {}).get("name")
    try:
        ok = backup.delete(name)
    except OSError as exc:
        return {"ok": False, "message": str(exc)}
    return {"ok": ok, "message": t("{name} gelöscht.", name=name) if ok else t("Sicherung nicht gefunden.")}


def upload_target(name: str) -> Tuple[str, str]:
    return backup.folder(), f"floortwin_upload_{os.getpid()}_{abs(hash(name)) % 10 ** 8}.tmp"


def place(folder: str, name: str) -> str:
    """Raises :class:`backup.BackupError` for a file that is no usable backup."""
    return t("Geprüft und in die Liste aufgenommen als {name}.", name=backup.take_upload(os.path.join(folder, name)))
