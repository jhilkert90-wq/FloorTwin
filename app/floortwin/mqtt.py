"""Own sensors via MQTT discovery (0.88.0).

A state written with ``POST /api/states`` never enters Home Assistant's entity registry: HA shows
"this entity has no unique ID" and its settings (name, area, unit, icon) cannot be changed. MQTT
discovery creates real entities with a unique ID, grouped under one device "FloorTwin".

Broker: the options ``mqtt_host`` / ``mqtt_port`` / ``mqtt_username`` / ``mqtt_password`` when the
host is set (an external broker), else the Supervisor's MQTT service (Mosquitto add-on), else none:
the sensors stay on REST.  Only ``sensor.*`` ids of FloorTwin's own sensors come here
(``outputs.Publisher.own``); the shared ``sensor.ml_heating_*`` stay on REST (legacy contract).

On the first discovery of an entity, a state that was written over REST under the same id (it
carries the ``unique_id`` attribute) is removed first, so the MQTT entity keeps the id and does not
become ``…_2``.
"""

from __future__ import annotations

import json
import logging
import os
import threading
import time
from typing import Any, Dict, List, Optional, Tuple

import requests

from . import __version__, config

LOGGER = logging.getLogger(__name__)

BASE = "floortwin"
AVAIL_TOPIC = f"{BASE}/status"
STATIC_META = ("unique_id", "friendly_name", "icon", "unit_of_measurement", "device_class", "state_class")
ENTITIES_FILE = "mqtt_entities.json"
STATUS_FILE = "mqtt_status.json"    # 0.92.1: the control loop reports the link for the dashboard process
STATUS_EVERY_S = 300.0              # rewritten on a change, else at most this often
STATUS_STALE_S = 900.0              # older reports read as "unknown" (at least 2.5 cycles)
CONNECT_WAIT_S = 5.0
RETRY_S = 600.0                     # a failed broker lookup or connection is retried after this long
DEFAULT_ENTITY_ID_FROM = (2025, 10)  # HA: ``default_entity_id`` replaces ``object_id``

_LOCK = threading.Lock()
_LINK: Optional["Link"] = None
_LAST_FAIL: Dict[str, float] = {}
_SVC_CACHE: Dict[str, Any] = {}
_OWNER = False                      # True in the process that called get() (the control loop)
_REPORTED: Dict[str, Any] = {}      # last status written to STATUS_FILE, with its time
CLIENT_FACTORY: Any = None          # tests: a callable returning a fake paho client


# ---------------------------------------------------------------------------- broker
def _supervisor_service() -> Optional[Dict[str, Any]]:
    token = os.environ.get("SUPERVISOR_TOKEN")
    if not token:
        return None
    from .supervisor import SUPERVISOR_URL
    try:
        resp = requests.get(f"{SUPERVISOR_URL}/services/mqtt", headers={"Authorization": f"Bearer {token}"},
                            timeout=5)
        if not resp.ok:
            return None
        data = (resp.json() or {}).get("data") or {}
    except (requests.RequestException, ValueError):
        return None
    if not data.get("host"):
        return None
    return {"host": str(data["host"]), "port": int(data.get("port") or 1883),
            "username": str(data.get("username") or ""), "password": str(data.get("password") or ""),
            "ssl": bool(data.get("ssl")), "source": "supervisor"}


def broker(ignore_switch: bool = False) -> Optional[Dict[str, Any]]:
    """Connection settings, or None (MQTT off or no broker)."""
    if not ignore_switch and not bool(getattr(config, "MQTT_DISCOVERY", True)):
        return None
    host = str(getattr(config, "MQTT_HOST", "") or "").strip()
    if host:
        return {"host": host, "port": int(getattr(config, "MQTT_PORT", 1883) or 1883),
                "username": str(getattr(config, "MQTT_USERNAME", "") or ""),
                "password": str(getattr(config, "MQTT_PASSWORD", "") or ""), "ssl": False, "source": "options"}
    now = time.time()
    if now - _SVC_CACHE.get("at", -RETRY_S) >= RETRY_S:    # looked up at most every 10 min
        _SVC_CACHE.update(at=now, svc=_supervisor_service())
    return _SVC_CACHE.get("svc")


def _signature(b: Optional[Dict[str, Any]]) -> Tuple[Any, ...]:
    if not b:
        return ()
    return (b["host"], b["port"], b["username"], b["password"], b["ssl"], _prefix())


def _prefix() -> str:
    return str(getattr(config, "MQTT_DISCOVERY_PREFIX", "homeassistant") or "homeassistant").strip("/")


# ---------------------------------------------------------------------------- sent entities
def _entities_path() -> str:
    return os.path.join(str(config.DATA_DIR), ENTITIES_FILE)


def _load_sent() -> List[str]:
    try:
        with open(_entities_path(), encoding="utf-8") as fh:
            data = json.load(fh)
        return [str(x) for x in data.get("config_topics", [])]
    except (OSError, ValueError, AttributeError):
        return []


def _save_sent(topics: List[str]) -> None:
    try:
        os.makedirs(str(config.DATA_DIR), exist_ok=True)
        with open(_entities_path(), "w", encoding="utf-8") as fh:
            json.dump({"config_topics": sorted(set(topics))}, fh)
    except OSError as exc:
        LOGGER.warning("MQTT: could not store the entity list: %s", exc)


# ---------------------------------------------------------------------------- helpers
def _version_tuple(text: Any) -> Optional[Tuple[int, int]]:
    try:
        parts = str(text).split(".")
        return int(parts[0]), int(parts[1])
    except (IndexError, ValueError):
        return None


def _name(meta: Dict[str, Any], object_id: str) -> str:
    """Entity name inside the device "FloorTwin" (HA puts the device name in front)."""
    name = str(meta.get("friendly_name") or "").strip()
    for lead in ("FloorTwin ", "FloorTwin"):
        if name.startswith(lead):
            name = name[len(lead):].strip()
            break
    return name or object_id


# 0.100.0: sensors that keep their last value while the add-on is stopped: the learned heating curve is
# needed exactly then.  Their messages are retained, so they also survive a restart of Home Assistant.
OUTLIVES = {"sensor.floortwin_heating_curve"}


def discovery_config(entity_id: str, meta: Dict[str, Any], ha_version: Any = None) -> Dict[str, Any]:
    """The retained discovery payload of one sensor."""
    oid = entity_id.split(".", 1)[-1]
    cfg: Dict[str, Any] = {
        "name": _name(meta, oid),
        "unique_id": str(meta.get("unique_id") or f"floortwin_{oid}"),
        "state_topic": f"{BASE}/{oid}/state",
        "json_attributes_topic": f"{BASE}/{oid}/attributes",
        "availability_topic": AVAIL_TOPIC,
        "device": {"identifiers": ["floortwin"], "name": "FloorTwin", "manufacturer": "FloorTwin",
                   "model": "Home Assistant add-on", "sw_version": __version__},
        "origin": {"name": "FloorTwin", "sw": __version__, "url": "https://github.com/jhilkert90-wq/FloorTwin"},
    }
    for key in ("icon", "unit_of_measurement", "device_class", "state_class"):
        if meta.get(key):
            cfg[key] = meta[key]
    if entity_id in OUTLIVES:
        del cfg["availability_topic"]
    ver = _version_tuple(ha_version)
    if ver is not None and ver < DEFAULT_ENTITY_ID_FROM:
        cfg["object_id"] = oid
    else:
        cfg["default_entity_id"] = entity_id
    return cfg


def state_payload(value: Any, digits: Optional[int]) -> str:
    from .ha import format_state
    text = format_state(value, digits)
    return "None" if text == "unknown" else text   # MQTT sensor: payload "None" = unknown


def attributes_payload(meta: Dict[str, Any]) -> str:
    from .ha import _json_safe
    return json.dumps(_json_safe({k: v for k, v in meta.items() if k not in STATIC_META}), ensure_ascii=False)


# ---------------------------------------------------------------------------- link
class Link:
    """One MQTT connection with its discovery bookkeeping."""

    def __init__(self, settings: Dict[str, Any]):
        self.settings = settings
        self.signature = _signature(settings)
        self.prefix = _prefix()
        self.connected = threading.Event()
        self.sent: Dict[str, str] = {}          # config topic → payload sent on this connection
        self.migrated: set = set()
        self.ha_version: Any = None
        self.version_checked = False
        self.topics = _load_sent()
        self.client = self._make_client()

    def _make_client(self) -> Any:
        if CLIENT_FACTORY is not None:
            client = CLIENT_FACTORY()
        else:
            import paho.mqtt.client as paho
            client = paho.Client(paho.CallbackAPIVersion.VERSION2, client_id=f"floortwin-{os.getpid()}")
        if self.settings.get("username"):
            client.username_pw_set(self.settings["username"], self.settings.get("password") or None)
        if self.settings.get("ssl"):
            client.tls_set()
        client.will_set(AVAIL_TOPIC, "offline", qos=1, retain=True)
        client.on_connect = self._on_connect
        client.on_disconnect = self._on_disconnect
        return client

    def start(self) -> bool:
        try:
            self.client.connect_async(self.settings["host"], int(self.settings["port"]), keepalive=60)
            self.client.loop_start()
        except Exception as exc:                 # noqa: BLE001 - any socket/DNS error
            LOGGER.warning("MQTT: connecting to %s:%s failed: %s", self.settings["host"], self.settings["port"], exc)
            return False
        return self.connected.wait(CONNECT_WAIT_S)

    def stop(self) -> None:
        try:
            if self.connected.is_set():
                self.client.publish(AVAIL_TOPIC, "offline", qos=1, retain=True)
            self.client.loop_stop()
            self.client.disconnect()
        except Exception:                        # noqa: BLE001
            pass
        self.connected.clear()

    # paho callbacks (VERSION2 signatures; extra arguments tolerated)
    def _on_connect(self, client: Any, userdata: Any, flags: Any, reason_code: Any, *args: Any) -> None:
        if getattr(reason_code, "is_failure", False) or (isinstance(reason_code, int) and reason_code != 0):
            LOGGER.warning("MQTT: broker %s refused the connection: %s", self.settings["host"], reason_code)
            return
        LOGGER.info("MQTT: connected to %s:%s (%s)", self.settings["host"], self.settings["port"],
                    self.settings.get("source"))
        self.sent.clear()                        # resend the configs on every new connection
        client.publish(AVAIL_TOPIC, "online", qos=1, retain=True)
        self.connected.set()

    def _on_disconnect(self, client: Any, userdata: Any, *args: Any) -> None:
        self.connected.clear()
        if _LINK is self:
            _report(live(), force=True)

    # publishing
    def _ok(self, info: Any) -> bool:
        rc = getattr(info, "rc", info)
        return rc in (0, None)

    def _migrate(self, ha: Any, entity_id: str) -> None:
        """Remove a REST-written state under this id once (it has the ``unique_id`` attribute)."""
        if entity_id in self.migrated:
            return
        self.migrated.add(entity_id)
        try:
            st = ha.get_entity(entity_id)
        except Exception:                        # noqa: BLE001
            st = None
        if isinstance(st, dict) and "unique_id" in (st.get("attributes") or {}):
            LOGGER.info("MQTT: removing the REST state of %s, the MQTT entity takes over its id", entity_id)
            try:
                ha.delete_state(entity_id)
            except Exception:                    # noqa: BLE001
                pass

    def _version(self, ha: Any) -> Any:
        if not self.version_checked:
            self.version_checked = True
            try:
                self.ha_version = (ha.get_config() or {}).get("version")
            except Exception:                    # noqa: BLE001
                self.ha_version = None
        return self.ha_version

    def publish_sensor(self, ha: Any, entity_id: str, value: Any, meta: Dict[str, Any],
                       digits: Optional[int]) -> bool:
        if not self.connected.is_set():
            return False
        oid = entity_id.split(".", 1)[-1]
        topic = f"{self.prefix}/sensor/{BASE}/{oid}/config"
        cfg = json.dumps(discovery_config(entity_id, meta, self._version(ha)), ensure_ascii=False, sort_keys=True)
        if self.sent.get(topic) != cfg:
            self._migrate(ha, entity_id)
            if not self._ok(self.client.publish(topic, cfg, qos=1, retain=True)):
                return False
            self.sent[topic] = cfg
            if topic not in self.topics:
                self.topics.append(topic)
                _save_sent(self.topics)
        ok = self._ok(self.client.publish(f"{BASE}/{oid}/attributes", attributes_payload(meta), qos=0, retain=True))
        ok = self._ok(self.client.publish(f"{BASE}/{oid}/state", state_payload(value, digits), qos=0, retain=True)) and ok
        return ok

    def clear_all(self) -> int:
        """Empty retained configs for every entity sent before: Home Assistant removes them."""
        n = 0
        for topic in list(self.topics):
            if self._ok(self.client.publish(topic, "", qos=1, retain=True)):
                n += 1
        self.topics = []
        self.sent.clear()
        _save_sent([])
        return n


# ---------------------------------------------------------------------------- module API
def get() -> Optional[Link]:
    """The connected link, (re)built when the options changed; None → write over REST.

    Also reports the result to ``STATUS_FILE``: the dashboard runs in another process (run.sh)
    and never holds the link itself."""
    global _OWNER
    _OWNER = True
    link = _get()
    _report(live())
    return link


def _get() -> Optional[Link]:
    global _LINK
    with _LOCK:
        settings = broker()
        sig = _signature(settings)
        if _LINK is not None and _LINK.signature != sig:
            if not settings:
                n = _LINK.clear_all() if not bool(getattr(config, "MQTT_DISCOVERY", True)) else 0
                if n:
                    LOGGER.info("MQTT: discovery off, %d entities removed from Home Assistant", n)
            _LINK.stop()
            _LINK = None
        if settings is None:
            if not bool(getattr(config, "MQTT_DISCOVERY", True)) and _load_sent():
                _clear_leftovers()
            return None
        if _LINK is None:
            if time.time() - _LAST_FAIL.get(str(sig), 0.0) < RETRY_S:
                return None
            link = Link(settings)
            if not link.start():
                LOGGER.warning("MQTT: no connection to %s:%s – sensors stay on REST, retry in %d min",
                               settings["host"], settings["port"], int(RETRY_S // 60))
                link.stop()
                _LAST_FAIL[str(sig)] = time.time()
                return None
            _LINK = link
        return _LINK


def _clear_leftovers() -> None:
    """After a restart with discovery off: connect once to remove the entities sent before."""
    if time.time() - _LAST_FAIL.get("clear", 0.0) < RETRY_S:
        return
    _LAST_FAIL["clear"] = time.time()
    settings = broker(ignore_switch=True)
    if not settings:
        return
    link = Link(settings)
    if link.start():
        n = link.clear_all()
        LOGGER.info("MQTT: discovery off, %d entities removed from Home Assistant", n)
    link.stop()


def live() -> Dict[str, Any]:
    """The link as this process sees it."""
    link = _LINK
    if link is not None and link.connected.is_set():
        return {"via": "mqtt", "host": link.settings["host"], "port": link.settings["port"],
                "source": link.settings.get("source"), "entities": len(link.topics)}
    return {"via": "rest", "enabled": bool(getattr(config, "MQTT_DISCOVERY", True)),
            "host": str(getattr(config, "MQTT_HOST", "") or "")}


def _status_path() -> str:
    return os.path.join(str(config.DATA_DIR), STATUS_FILE)


def _report(st: Dict[str, Any], force: bool = False) -> None:
    """Write the status for the dashboard on a change, else at most every STATUS_EVERY_S."""
    now = time.time()
    if not force and _REPORTED.get("st") == st and now - _REPORTED.get("at", 0.0) < STATUS_EVERY_S:
        return
    try:
        os.makedirs(str(config.DATA_DIR), exist_ok=True)
        tmp = _status_path() + ".tmp"
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump(dict(st, at=now), fh)
        os.replace(tmp, _status_path())
        _REPORTED.update(st=dict(st), at=now)
    except OSError as exc:
        LOGGER.warning("MQTT: could not store the status: %s", exc)


def _stale_s() -> float:
    cycle = float(getattr(config, "CYCLE_INTERVAL_MINUTES", 10) or 10) * 60.0
    return max(STATUS_STALE_S, 2.5 * cycle)


def status() -> Dict[str, Any]:
    """How the own sensors reach Home Assistant.

    In the control loop (which owns the link) the live state; in the dashboard process the
    report the control loop wrote, or ``via: "unknown"`` when there is none or it is old."""
    if _OWNER or _LINK is not None:
        return live()
    try:
        with open(_status_path(), encoding="utf-8") as fh:
            data = json.load(fh)
        at = float(data.get("at", 0.0))
    except (OSError, ValueError, TypeError, AttributeError):
        return {"via": "unknown"}
    age = max(0.0, time.time() - at)
    if age > _stale_s() or data.get("via") not in ("mqtt", "rest"):
        return {"via": "unknown", "age_s": round(age)}
    out = {k: v for k, v in data.items() if k != "at"}
    out["age_s"] = round(age)
    return out


def reset() -> None:
    """Tests: drop the link and the retry timers."""
    global _LINK, _OWNER
    _OWNER = False
    _REPORTED.clear()
    with _LOCK:
        if _LINK is not None:
            _LINK.stop()
        _LINK = None
        _LAST_FAIL.clear()
        _SVC_CACHE.clear()
