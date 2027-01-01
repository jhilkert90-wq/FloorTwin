"""Backups of FloorTwin and restoring them (0.137.0, automatic ones under trial: ``backup_enabled``).

A backup is a ZIP with the saved options, everything FloorTwin learned or the owner typed in, and a manifest
(``backup.json``: version, time, reason, size and checksum of every file).  Everything in the data folder is taken except
what :func:`part_of` leaves out, so a new data file is in the backup by itself.

* **Folder:** ``/share/floortwin``.  It stays when the add-on is removed, so a new installation finds the backups.
* **When:** once a day after the nightly fit, about weekly with the cycle log, before the first run of another version and
  before a history import (all with ``backup_enabled``); before every restore and on the dashboard's button always.
* **Restoring:** the dashboard only leaves a request.  The control loop starts itself again, and the restore runs before
  anything else has read the old data: check the file, back up the present state, options (the Supervisor may refuse them,
  then nothing has changed), files.  A restore that is cut off runs again at the next start.
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import shutil
import threading
import time
import zipfile
from datetime import datetime, timezone
from typing import Any, Dict, Iterator, List, Optional, Tuple

from . import config
from .i18n import N_, t

LOGGER = logging.getLogger(__name__)

SHARE = "/share"
FORMAT = 1
MANIFEST = "backup.json"
OPTIONS = "options.json"
DATA = "data/"
REQUEST_FILE = "backup_restore.json"       # the dashboard asks for a restore
STATUS_FILE = "backup_status.json"
AUTO_TIME = (4, 30)                        # after the nightly fit (two_node_fit_time, 03:15)
LOG_EVERY_DAYS = 6.5                       # the cycle log only about once a week
RETRY_S = 3600.0
WARN_S = 2 * 86400.0
MAX_FILE = 200 * 1024 * 1024               # one file in a backup; FloorTwin's own are far smaller
MAX_TOTAL = 1024 * 1024 * 1024
MAX_TRIES = 3
NAME = re.compile(r"^floortwin_(\d{8}_\d{6})_(auto|manual|update|restore|import|upload)(?:_\d+)?\.zip$")
KINDS = {"auto": N_("automatisch"), "manual": N_("von Hand"), "update": N_("vor einem Update"), "restore": N_("vor dem Zurückspielen"),
         "import": N_("vor einem Verlaufsimport"), "upload": N_("hochgeladen")}
PARTS = ("all", "settings", "learned")

SETTINGS_FILES = {"balance.json", "rooms_weights.json", "rooms_offsets.json", "setup_guide.json", "import/mapping.json",
                  "balance_import/mapping.json", "balance_import/selection.json"}
HISTORY_FILES = {"stats_hours.json", "stats_plan_hours.json", "valve_hours.json", "fire_hours.json", "lowering_log.jsonl",
                 "presence_history.json", "fireplace_temp.csv", "rooms_grid.csv.gz", "two_node_data/grid.csv.gz",
                 "two_node_data/store_meta.json", "two_node_data/fit_history.jsonl"}
LOG_FILES = {"floortwin_log.jsonl", "floortwin_log.jsonl.1"}
# made anew within minutes, or true only for this installation
SKIP_FILES = {REQUEST_FILE, STATUS_FILE, "live.json", "language.json", "location.json", "health.json", "mqtt_status.json",
              "mqtt_entities.json", "import/status.json", "import/analysis.json", "balance_import/analysis.json"}
SKIP_DIRS = ("backups/", "import/files/", "import/series/", "balance_import/files/", "two_node_data/seed/")
SKIP_EXT = (".tmp", ".bak", ".failed", ".log", ".flag")
# what the heating was doing at that moment; the control starts as after a long standstill
MOMENT = ("blocking", "blocking_reasons", "blocking_end", "blocking_phase", "last_calc", "last_sent", "run_since", "run_seen_off",
          "plan_prev", "plan_q_applied", "fire", "fire_run", "fire_temp_last", "fire_t0", "status_last", "status_hangs", "inputs_last",
          "last_good", "last_outdoor", "controller")
MOMENT_DHW = ("go", "run", "busy_until", "choice", "retry")
MOMENT_COOLING = ("drive", "run", "room", "dew")

_LOCK = threading.Lock()
_THREAD: Optional[threading.Thread] = None
_LAST_TRY = {"t": 0.0}
_SEEN: Dict[Tuple[str, int, int], Dict[str, Any]] = {}


class BackupError(Exception):
    """A text for the owner; ``key`` is German and translated where it is shown."""

    def __init__(self, key: str, **args: Any):
        super().__init__(key)
        self.key, self.args_ = key, args

    def text(self) -> str:
        return t(self.key, **self.args_)


# ---------------------------------------------------------------------------- folder and files
def folder() -> str:
    extra = os.environ.get("FLOORTWIN_BACKUP_DIR")
    if extra:
        return extra
    return os.path.join(SHARE, "floortwin") if os.path.isdir(SHARE) else os.path.join(str(config.DATA_DIR), "backups")


def _data(*names: str) -> str:
    return os.path.join(str(config.DATA_DIR), *names)


def part_of(rel: str) -> Optional[str]:
    """``settings``, ``learned``, ``history`` or ``log`` for a file of the data folder, None: not in a backup."""
    base = rel.rsplit("/", 1)[-1]
    if rel in LOG_FILES:
        return "log"
    if rel in SKIP_FILES or rel.startswith((".",) + SKIP_DIRS) or "/." in rel or "." not in base or base.endswith(SKIP_EXT):
        return None                                     # without an extension: requests of the dashboard, sign of life
    return "settings" if rel in SETTINGS_FILES else "history" if rel in HISTORY_FILES else "learned"


def _files() -> Iterator[Tuple[str, str]]:
    """(path in the data folder, part) of everything that belongs into a backup."""
    root = str(config.DATA_DIR)
    for base, dirs, names in os.walk(root):
        dirs.sort()
        for name in sorted(names):
            path = os.path.join(base, name)
            rel = os.path.relpath(path, root).replace(os.sep, "/")
            part = part_of(rel)
            if part and not os.path.islink(path):
                yield rel, part


def _read_json(path: str) -> Dict[str, Any]:
    try:
        with open(path, encoding="utf-8") as fh:
            data = json.load(fh)
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _write_json(path: str, data: Dict[str, Any]) -> None:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path + ".tmp", "w", encoding="utf-8") as fh:
        json.dump(data, fh, indent=1)
        fh.flush()
        os.fsync(fh.fileno())
    os.replace(path + ".tmp", path)


def status() -> Dict[str, Any]:
    return _read_json(_data(STATUS_FILE))


def _note(**changes: Any) -> None:
    try:
        _write_json(_data(STATUS_FILE), {**status(), **changes})
    except OSError:
        LOGGER.warning("Backup status not written", exc_info=True)


def _iso(ts: float) -> str:
    return datetime.fromtimestamp(ts, tz=timezone.utc).isoformat(timespec="seconds")


def _ts(text: Any) -> Optional[float]:
    try:
        return datetime.fromisoformat(str(text)).timestamp()
    except ValueError:
        return None


# ---------------------------------------------------------------------------- making one
def create(kind: str = "manual", log: bool = True, now: Optional[float] = None, version: str = "", spare: str = "") -> Dict[str, Any]:
    """Write one backup, read it again and return its entry of :func:`entries`.  ``spare``: a backup that is not
    removed as an old one.  Raises :class:`BackupError`."""
    from . import __version__, supervisor
    now = time.time() if now is None else now
    with _LOCK:
        target = folder()
        stamp = datetime.fromtimestamp(now).astimezone().strftime("%Y%m%d_%H%M%S")
        name, n = f"floortwin_{stamp}_{kind}.zip", 1
        while os.path.exists(os.path.join(target, name)):
            n += 1
            name = f"floortwin_{stamp}_{kind}_{n}.zip"
        path = os.path.join(target, name)
        manifest: Dict[str, Any] = {"format": FORMAT, "version": version or __version__, "created": _iso(now), "kind": kind,
                                    "log": False, "files": {}, "unreadable": [], "left_out": []}
        try:
            os.makedirs(target, exist_ok=True)
            with zipfile.ZipFile(path + ".tmp", "w", zipfile.ZIP_DEFLATED) as zf:
                options = {k: v for k, v in supervisor.read_options().items() if k not in config.SECRET_OPTIONS}
                _add(zf, manifest, OPTIONS, json.dumps(options, indent=1).encode("utf-8"))
                for rel, part in _files():
                    if part == "log":
                        if not log:
                            continue
                        manifest["log"] = True
                    _add_file(zf, manifest, rel)
                zf.writestr(MANIFEST, json.dumps(manifest, indent=1))
            check(path + ".tmp")
            os.replace(path + ".tmp", path)
        except OSError as exc:
            _remove(path + ".tmp")
            raise BackupError(N_("Sicherung nicht geschrieben: {e}"), e=str(exc)) from exc
        except BackupError:
            _remove(path + ".tmp")
            raise
    LOGGER.info("Backup written: %s (%d files, %.1f MB)", path, len(manifest["files"]), os.path.getsize(path) / 1e6)
    if manifest["unreadable"]:
        LOGGER.warning("Backup: not readable as JSON: %s", ", ".join(manifest["unreadable"]))
    else:                                               # with broken data the older backups may be the only good ones
        prune(spare)
    return _entry(name) or {"name": name}


def _add(zf: zipfile.ZipFile, manifest: Dict[str, Any], name: str, data: bytes) -> None:
    zf.writestr(name, data)
    manifest["files"][name] = {"size": len(data), "sha256": hashlib.sha256(data).hexdigest()}


def _add_file(zf: zipfile.ZipFile, manifest: Dict[str, Any], rel: str) -> None:
    path = _data(*rel.split("/"))
    try:
        if os.path.getsize(path) > MAX_FILE:
            manifest["left_out"].append(rel)
            return
        fh = open(path, "rb")
    except FileNotFoundError:                            # replaced or removed since the folder was listed
        return
    digest, size = hashlib.sha256(), 0
    with fh, zf.open(DATA + rel, "w") as out:            # a part at a time: the cycle log has up to 40 MB
        while True:
            chunk = fh.read(1 << 20)
            if not chunk:
                break
            digest.update(chunk)
            size += len(chunk)
            out.write(chunk)
    manifest["files"][DATA + rel] = {"size": size, "sha256": digest.hexdigest()}
    if rel.endswith(".json"):
        try:
            with open(path, encoding="utf-8") as text:
                json.load(text)
        except (OSError, ValueError):
            manifest["unreadable"].append(rel)


def _remove(path: str) -> None:
    try:
        os.remove(path)
    except OSError:
        pass


# ---------------------------------------------------------------------------- reading one
def manifest_of(path: str) -> Dict[str, Any]:
    """The manifest; raises :class:`BackupError` for a file that is no backup of FloorTwin."""
    try:
        with zipfile.ZipFile(path) as zf:
            if zf.getinfo(MANIFEST).file_size > 4 * 1024 * 1024:
                raise ValueError("manifest too large")
            m = json.loads(zf.read(MANIFEST))
        if not (isinstance(m, dict) and isinstance(m.get("files"), dict) and isinstance(m.get("format"), int) and _version(m.get("version"))):
            raise ValueError("no manifest")
        return m
    except (OSError, KeyError, ValueError, zipfile.BadZipFile, RuntimeError, NotImplementedError) as exc:
        raise BackupError(N_("Das ist keine Sicherung von FloorTwin, oder die Datei ist beschädigt.")) from exc


def _version(text: Any) -> Optional[Tuple[int, ...]]:
    m = re.match(r"^(\d+)\.(\d+)\.(\d+)", str(text or ""))
    return tuple(int(x) for x in m.groups()) if m else None


def check(path: str) -> Dict[str, Any]:
    """The manifest of a backup whose files are all there, unchanged and allowed."""
    m = manifest_of(path)
    damaged = BackupError(N_("Die Sicherung ist beschädigt und wird nicht verwendet."))
    try:
        with zipfile.ZipFile(path) as zf:
            infos = {i.filename: i for i in zf.infolist()}
            if set(infos) != set(m["files"]) | {MANIFEST} or len(infos) != len(zf.infolist()) or sum(i.file_size for i in infos.values()) > MAX_TOTAL:
                raise damaged
            for name, want in m["files"].items():
                if name != OPTIONS and not _allowed(name):
                    raise damaged
                digest = hashlib.sha256()
                with zf.open(name) as fh:
                    for chunk in iter(lambda: fh.read(1 << 20), b""):
                        digest.update(chunk)
                if digest.hexdigest() != want["sha256"]:
                    raise damaged
    except (OSError, KeyError, ValueError, TypeError, AttributeError, zipfile.BadZipFile, RuntimeError, NotImplementedError, EOFError) as exc:
        raise damaged from exc
    except Exception as exc:                             # zlib.error and whatever a broken archive brings
        if isinstance(exc, BackupError):
            raise
        raise damaged from exc
    return m


def _allowed(name: str) -> bool:
    """A file of the data folder that belongs into a backup; nothing that leads out of the folder."""
    rel = name[len(DATA):] if name.startswith(DATA) else ""
    steps = rel.split("/")
    return bool(rel) and "\\" not in rel and "\0" not in rel and not any(s in ("", ".", "..") for s in steps) and part_of(rel) is not None


def _entry(name: str) -> Optional[Dict[str, Any]]:
    path = os.path.join(folder(), name)
    found = NAME.match(name)
    if not found:
        return None
    try:
        st = os.stat(path)
        size, mark = st.st_size, (path, st.st_mtime_ns, st.st_size)
        m = _SEEN.get(mark) or manifest_of(path)
    except (BackupError, OSError):
        return {"name": name, "kind": found.group(2), "ok": False, "t": None, "version": "", "size": None, "log": False}
    if len(_SEEN) > 200:
        _SEEN.clear()
    _SEEN[mark] = m = {k: m.get(k) for k in ("created", "version", "log", "unreadable")}       # a written backup never changes
    return {"name": name, "kind": found.group(2), "ok": True, "t": _ts(m.get("created")), "version": str(m["version"]), "size": size,
            "log": bool(m.get("log")), "unreadable": list(m.get("unreadable") or [])}


def entries() -> List[Dict[str, Any]]:
    """Every backup in the folder, newest first."""
    try:
        names = os.listdir(folder())
    except OSError:
        return []
    found = [e for e in map(_entry, names) if e]
    return sorted(found, key=lambda e: (e["t"] or 0.0, e["name"]), reverse=True)


def path_of(name: Any) -> Optional[str]:
    """The path of a backup in the folder, None for any other name."""
    name = str(name or "")
    path = os.path.join(folder(), name)
    return path if NAME.match(name) and os.path.isfile(path) else None


def delete(name: Any) -> bool:
    path = path_of(name)
    if path is None:
        return False
    os.remove(path)
    return True


def prune(spare: str = "") -> List[str]:
    """Remove old backups: of the automatic ones stay the newest 7, the newest 4 with the cycle log and the first of each of
    the last 12 months; 3 from before updates and 3 from before a restore or import.  Those made by hand or uploaded stay."""
    good = [e for e in entries() if e["ok"] and e["t"] is not None]
    auto = [e for e in good if e["kind"] == "auto"]
    keep = {e["name"] for e in auto[:7]} | {e["name"] for e in [e for e in auto if e["log"]][:4]}
    months: Dict[str, str] = {}
    for e in auto:                                       # newest first: the last one written is the month's first
        months[datetime.fromtimestamp(e["t"]).astimezone().strftime("%Y-%m")] = e["name"]
    keep |= {months[k] for k in sorted(months)[-12:]}
    keep |= {e["name"] for e in [e for e in good if e["kind"] == "update"][:3]}
    keep |= {e["name"] for e in [e for e in good if e["kind"] in ("restore", "import")][:3]}
    gone = [e["name"] for e in good if e["kind"] in ("auto", "update", "restore", "import") and e["name"] not in keep | {spare}]
    for name in gone:
        _remove(os.path.join(folder(), name))
    for name in os.listdir(folder()) if os.path.isdir(folder()) else []:      # left by a run that was cut off
        path = os.path.join(folder(), name)
        if name.startswith("floortwin_") and name.endswith(".tmp") and os.path.exists(path) and time.time() - os.path.getmtime(path) > 86400.0:
            _remove(path)
    return gone


def take_upload(path: str) -> str:
    """An uploaded file becomes a backup of the folder; returns its name.  The file is removed when it is none."""
    try:
        m = check(path)
        _not_newer(m)
        stamp = datetime.fromtimestamp(_ts(m.get("created")) or time.time()).astimezone().strftime("%Y%m%d_%H%M%S")
        name, n = f"floortwin_{stamp}_upload.zip", 1
        while os.path.exists(os.path.join(folder(), name)):
            n += 1
            name = f"floortwin_{stamp}_upload_{n}.zip"
        os.replace(path, os.path.join(folder(), name))
        return name
    finally:
        _remove(path)


def _not_newer(m: Dict[str, Any]) -> None:
    from . import __version__
    if m["format"] > FORMAT or _version(m["version"]) > _version(__version__):
        raise BackupError(N_("Die Sicherung stammt aus der neueren Version {v}. Bitte zuerst FloorTwin aktualisieren."), v=m["version"])


# ---------------------------------------------------------------------------- control loop
def running() -> bool:
    return _THREAD is not None and _THREAD.is_alive()


def due(now: float) -> Optional[Dict[str, Any]]:
    """``{"log": bool}`` when today's automatic backup is missing."""
    local = datetime.fromtimestamp(now).astimezone()
    if not config.BACKUP_ENABLED or (local.hour, local.minute) < AUTO_TIME:
        return None
    auto = [e for e in entries() if e["ok"] and e["kind"] == "auto" and e["t"] is not None and e["t"] <= now + 3600.0]
    if auto and datetime.fromtimestamp(auto[0]["t"]).astimezone().date() == local.date():
        return None
    with_log = [e["t"] for e in auto if e["log"]]
    return {"log": not with_log or now - with_log[0] >= LOG_EVERY_DAYS * 86400.0}


def _automatic(ha: Any, log: bool, now: float) -> None:
    try:
        create("auto", log=log, now=now)
        _note(error=None, failing_since=None, told=False)
    except Exception as exc:                             # noqa: BLE001 - told below, never fatal
        LOGGER.warning("Automatic backup failed: %s", exc, exc_info=not isinstance(exc, BackupError))
        err = exc if isinstance(exc, BackupError) else BackupError(N_("Sicherung nicht geschrieben: {e}"), e=f"{type(exc).__name__}: {exc}")
        st = status()
        since = st.get("failing_since") or _iso(now)
        tell = not st.get("told") and now - (_ts(since) or now) >= WARN_S
        _note(error={"key": err.key, "args": err.args_, "at": _iso(now)}, failing_since=since, told=bool(st.get("told") or tell))
        if tell:
            from . import health
            health.notify(ha, t("Seit zwei Tagen gelingt keine Sicherung von FloorTwin: {e}", e=err.text()))


def maybe_start(ha: Any, now: float) -> bool:
    """Once per cycle: today's backup in the background, not while the nightly fit or an import writes."""
    global _THREAD
    if not config.BACKUP_ENABLED or running() or 0.0 <= now - _LAST_TRY["t"] < RETRY_S:
        return False
    from . import fit, import_job
    if fit.running() or import_job.running():
        return False
    todo = due(now)
    if todo is None:
        return False
    _LAST_TRY["t"] = now
    _THREAD = threading.Thread(target=_automatic, args=(ha, todo["log"], now), name="backup", daemon=True)
    _THREAD.start()
    return True


def publish(pub: Any) -> None:
    """Sensor with the time of the newest good backup, for an own warning in Home Assistant."""
    if not config.BACKUP_ENABLED:
        return
    good = [e for e in entries() if e["ok"] and e["t"] is not None]
    last = good[0] if good else None
    pub.own("sensor.floortwin_backup", _iso(last["t"]) if last else None,
            {"backups": len(good), "size_mb": round(last["size"] / 1e6, 2) if last else None, "failed": bool(status().get("error"))}, digits=None)


def before_import() -> None:
    """A history import changes what was learned for weeks."""
    if config.BACKUP_ENABLED:
        try:
            create("import", log=False)
        except Exception:                                # noqa: BLE001 - the import was asked for
            LOGGER.warning("No backup before the history import", exc_info=True)


# ---------------------------------------------------------------------------- restoring
def request_restore(name: Any, part: str = "all") -> None:
    """Dashboard: check the file, then ask the control loop.  Raises :class:`BackupError`."""
    path = path_of(name)
    if path is None or part not in PARTS:
        raise BackupError(N_("Sicherung nicht gefunden."))
    _not_newer(check(path))
    _write_json(_data(REQUEST_FILE), {"name": str(name), "part": part, "at": _iso(time.time()), "tries": 0})


def requested() -> bool:
    return os.path.exists(_data(REQUEST_FILE))


def ready() -> bool:
    """A restore waits and no run that writes the same files is at work."""
    if not requested():
        return False
    from . import fit, import_job
    return not (fit.running() or import_job.running() or running())


def at_start() -> Optional[Dict[str, Any]]:
    """Before the control loop reads anything: a requested restore, else the backup before another version's first run."""
    from . import __version__
    if requested():
        return _restore()
    before = status().get("version")
    if before != __version__:
        if before and config.BACKUP_ENABLED:
            try:
                create("update", log=False, version=str(before))
            except Exception:                            # noqa: BLE001 - heating matters more
                LOGGER.warning("No backup before the first run of %s", __version__, exc_info=True)
        _note(version=__version__)
    return None


def _restore() -> Dict[str, Any]:
    from . import __version__
    path = _data(REQUEST_FILE)
    req = _read_json(path)
    name, part, tries = str(req.get("name") or ""), str(req.get("part") or "all"), int(req.get("tries") or 0)
    result: Dict[str, Any] = {"name": name, "part": part, "at": _iso(time.time())}
    try:
        source = path_of(name)
        if source is None or part not in PARTS:
            raise BackupError(N_("Sicherung nicht gefunden."))
        if tries >= MAX_TRIES:
            raise BackupError(N_("Das Zurückspielen wurde mehrmals unterbrochen."))
        m = check(source)
        _not_newer(m)
        if not req.get("before"):                        # not again after a restart in the middle
            req["before"] = create("restore", log=True, spare=name)["name"]
        req["tries"] = tries + 1
        _write_json(path, req)
        result.update(ok=True, before=req["before"], version=m["version"], created=m.get("created"), **_put_back(source, m, part))
        LOGGER.info("Backup %s restored (%s); the state before is in %s", name, part, req["before"])
    except BackupError as exc:
        result.update(ok=False, before=req.get("before"), error={"key": exc.key, "args": exc.args_})
        LOGGER.warning("Backup %s not restored: %s", name, exc.text())
    except Exception as exc:                             # noqa: BLE001 - the heating has to go on
        result.update(ok=False, before=req.get("before"), error={"key": N_("Sicherung nicht zurückgespielt: {e}"), "args": {"e": f"{type(exc).__name__}: {exc}"}})
        LOGGER.warning("Backup %s not restored", name, exc_info=True)
    _remove(path)
    _note(restored=result, version=__version__)
    return result


def _put_back(source: str, m: Dict[str, Any], part: str) -> Dict[str, Any]:
    wanted = {"all": ("settings", "learned", "history", "log"), "settings": ("settings",), "learned": ("learned",)}[part]
    new = _data(".restore")
    shutil.rmtree(new, ignore_errors=True)
    rels = []
    try:
        with zipfile.ZipFile(source) as zf:
            for name in m["files"]:
                if name == OPTIONS or part_of(name[len(DATA):]) not in wanted:
                    continue
                rel = name[len(DATA):]
                target = os.path.join(new, *rel.split("/"))
                os.makedirs(os.path.dirname(target), exist_ok=True)
                with zf.open(name) as src, open(target, "wb") as out:
                    shutil.copyfileobj(src, out, 1 << 20)
                rels.append(rel)
            options = json.loads(zf.read(OPTIONS)) if OPTIONS in m["files"] and part != "learned" else None
        _forget_moment(os.path.join(new, "floortwin_state.json"))
        out: Dict[str, Any] = {"files": len(rels)}
        if isinstance(options, dict):
            out.update(_put_options(options))            # first: the Supervisor may refuse them, then nothing has changed
        for rel in rels:
            target = _data(*rel.split("/"))
            os.makedirs(os.path.dirname(target), exist_ok=True)
            os.replace(os.path.join(new, *rel.split("/")), target)
        kept = set(rels) | set(m.get("left_out") or [])
        for rel, p in list(_files()):                    # made after the backup: does not belong to that state
            if p in wanted and rel not in kept and (p != "log" or m.get("log")):
                _remove(_data(*rel.split("/")))
        if "floortwin_state.json" in rels:               # the second copy of the state that was replaced
            _remove(_data("floortwin_state.json.bak"))
        return out
    finally:
        shutil.rmtree(new, ignore_errors=True)


def _put_options(options: Dict[str, Any]) -> Dict[str, Any]:
    """The options of the backup in place of the present ones.  Password, data folder and, unless FloorTwin already
    controls, the shadow mode stay: a new installation must not send before its sensors were checked."""
    from . import supervisor
    now = supervisor.read_options()
    options = config.renamed(options)
    out = {k: v for k, v in options.items() if k in config.DEFAULTS and k not in config.SECRET_OPTIONS and k != "data_dir"}
    unknown = sorted(set(options) - set(config.DEFAULTS))
    for k in config.BASIC:                               # required in the add-on's schema
        out.setdefault(k, now.get(k, config.DEFAULTS[k]))
    out.update({k: now[k] for k in (*config.SECRET_OPTIONS, "data_dir") if k in now})
    held = str(out.get("mode")) == "active" and str(now.get("mode")) != "active"
    if held:
        out["mode"] = "shadow"
    ok, message = supervisor.replace_options(out)
    if not ok:
        raise BackupError(N_("Die Einstellungen wurden nicht angenommen, es wurde nichts geändert. {e}"), e=message)
    config.load()
    return {"options": len(out), "unknown": unknown, "shadow": held}


def _forget_moment(path: str) -> None:
    if not os.path.exists(path):
        return
    data = _read_json(path)
    if not data:
        return                                           # unreadable: state.load goes on without it
    for key in MOMENT:
        data.pop(key, None)
    if isinstance(data.get("dhw"), dict):
        for key in MOMENT_DHW:
            data["dhw"].pop(key, None)
    if isinstance(data.get("cooling"), dict):
        for key in MOMENT_COOLING:
            data["cooling"].pop(key, None)
    if isinstance(data.get("observer"), dict):
        data["observer"].update(x=None)                  # starts anew, with what is known of the unexplained heat
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(data, fh)
