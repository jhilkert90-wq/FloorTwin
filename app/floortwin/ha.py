"""Lean Home Assistant REST client for FloorTwin."""

from __future__ import annotations

import json
import logging
import math
import os
from datetime import datetime
from typing import Any, Dict, List, Optional

import requests

from . import units

LOGGER = logging.getLogger(__name__)


def _json_safe(value: Any) -> Any:
    if isinstance(value, dict):
        return {str(k): _json_safe(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_json_safe(v) for v in value]
    if hasattr(value, "item"):           # numpy scalar
        try:
            value = value.item()
        except Exception:
            pass
    if isinstance(value, float) and not math.isfinite(value):
        return None
    return value


def format_state(value: Any, round_digits: Optional[int] = 1) -> str:
    """State text of a sensor: rounded floats, ``unknown`` for None / nan / inf (0.56.0)."""
    if isinstance(value, float) and not math.isfinite(value):
        return "unknown"
    if isinstance(value, float) and round_digits is not None:
        return f"{round(value, round_digits):.{round_digits}f}"
    return "unknown" if value is None else str(_json_safe(value))


class HAClient:
    def __init__(self, url: str, token: str, timeout: float = 10.0):
        self.url = url.rstrip("/")
        self.timeout = timeout
        self.headers = {"Authorization": f"Bearer {token}", "Content-Type": "application/json"}

    # -- config (0.78.0: language) ---------------------------------------------
    def get_config(self) -> Optional[Dict[str, Any]]:
        """Home Assistant's core config (``language``, ``time_zone`` …); None on errors."""
        try:
            resp = requests.get(f"{self.url}/api/config", headers=self.headers, timeout=self.timeout)
            return resp.json() if resp.ok else None
        except Exception:
            return None

    # -- states -------------------------------------------------------------
    def get_all_states(self) -> Dict[str, Any]:
        """All states as {entity_id: state object}; raises on network errors."""
        resp = requests.get(f"{self.url}/api/states", headers=self.headers, timeout=self.timeout)
        resp.raise_for_status()
        return {e["entity_id"]: e for e in resp.json()}

    def get_entity(self, entity_id: str) -> Optional[Dict[str, Any]]:
        """One state object (cheap poll between cycles, 0.33.0); None if unknown or unreachable."""
        try:
            resp = requests.get(f"{self.url}/api/states/{entity_id}", headers=self.headers, timeout=self.timeout)
            if resp.status_code == 404:
                return None
            resp.raise_for_status()
            data = resp.json()
            return data if isinstance(data, dict) else None
        except (requests.RequestException, ValueError):
            return None

    @staticmethod
    def get_state(entity_id: str, states: Optional[Dict[str, Any]], is_binary: bool = False) -> Any:
        if not entity_id or not states:
            return None
        data = states.get(entity_id)
        if data is None:
            return None
        state = data.get("state")
        if state in (None, "unknown", "unavailable", ""):
            return None
        if is_binary:
            return str(state).lower() in ("on", "true", "1", "heat", "open")
        try:
            value = float(state)
        except (TypeError, ValueError):
            return state
        if not math.isfinite(value):                    # 0.95.1: "nan" / "inf" from a template = no value
            return None
        unit = units.unit_of(data)
        if not units.possible(entity_id, value, unit):  # −127 °C, 70 °C in the living room: no value
            return None
        return units.convert(entity_id, value, unit)     # 0.79.0: kW, °F, l/h …

    def set_state(self, entity_id: str, value: Any, attributes: Optional[Dict[str, Any]] = None,
                  round_digits: Optional[int] = 1) -> bool:
        state = format_state(value, round_digits)
        payload = {"state": state, "attributes": _json_safe(attributes or {})}
        try:
            resp = requests.post(f"{self.url}/api/states/{entity_id}", headers=self.headers,
                                 json=payload, timeout=self.timeout)
            resp.raise_for_status()
            return True
        except requests.RequestException as exc:
            LOGGER.warning("Setting %s failed: %s", entity_id, exc)
            return False

    def entity_exists(self, entity_id: str) -> Optional[bool]:
        """0.89.0: True / False (HA answers 404), None when Home Assistant is not reachable."""
        try:
            resp = requests.get(f"{self.url}/api/states/{entity_id}", headers=self.headers, timeout=self.timeout)
        except requests.RequestException:
            return None
        if resp.status_code == 404:
            return False
        return True if resp.ok else None

    def last_reported(self, entity_id: str) -> Optional[float]:
        """When the entity last sent its state, also the same one again (0.134.0); None = not known.

        Only a template tells it: ``/api/states`` keeps the time of the last change of the state or its attributes."""
        try:
            resp = requests.post(f"{self.url}/api/template", headers=self.headers, timeout=self.timeout,
                                 json={"template": "{{ states[%s].last_reported.timestamp() }}" % json.dumps(entity_id)})
            resp.raise_for_status()
            return float(resp.text)
        except (requests.RequestException, ValueError):      # gone, or Home Assistant before 2024.4
            return None

    def delete_state(self, entity_id: str) -> bool:
        """``DELETE /api/states/<id>`` (0.88.0): drops a state written over REST, so an MQTT entity
        with a unique ID can take over the same entity id."""
        try:
            resp = requests.delete(f"{self.url}/api/states/{entity_id}", headers=self.headers, timeout=self.timeout)
            return resp.status_code in (200, 404)
        except requests.RequestException as exc:
            LOGGER.warning("Removing %s failed: %s", entity_id, exc)
            return False

    # -- services -----------------------------------------------------------
    def set_number(self, entity_id: str, value: float) -> bool:
        """``number.set_value`` / ``input_number.set_value`` (0.45.0, frequency limit control).
        No ``return_response``: these services return nothing and HA refuses the parameter."""
        domain = entity_id.split(".", 1)[0]
        try:
            resp = requests.post(f"{self.url}/api/services/{domain}/set_value", headers=self.headers,
                                 json={"entity_id": entity_id, "value": value}, timeout=self.timeout)
            resp.raise_for_status()
            return True
        except requests.RequestException as exc:
            LOGGER.warning("Setting %s to %s failed: %s", entity_id, value, exc)
            return False

    def call_service(self, domain: str, service: str, body: Dict[str, Any], timeout: float = 15.0) -> None:
        """A service without an answer (push notifications); HA refuses ``return_response`` for these."""
        resp = requests.post(f"{self.url}/api/services/{domain}/{service}", headers=self.headers, json=body, timeout=timeout)
        resp.raise_for_status()

    def _service(self, domain: str, service: str, body: Dict[str, Any], timeout: float = 15.0) -> Any:
        resp = requests.post(f"{self.url}/api/services/{domain}/{service}", headers=self.headers,
                             json=body, timeout=timeout, params={"return_response": "true"})
        resp.raise_for_status()
        return resp.json().get("service_response", {})

    def call_tibber_get_prices(self, start: str, end: str) -> Optional[List[Dict[str, Any]]]:
        try:
            svc = self._service("tibber", "get_prices", {"start": start, "end": end})
        except Exception as exc:
            LOGGER.warning("tibber.get_prices failed: %s", exc)
            return None
        homes = svc.get("prices", svc) if isinstance(svc, dict) else None
        if not isinstance(homes, dict) or not homes:
            return None
        first = next(iter(homes.values()))
        return first if isinstance(first, list) else None

    def _weather_scale(self, weather_entity: str) -> Any:
        """Converter of the forecast's temperatures to °C: a home in °F gets its forecast in °F."""
        unit = ((self.get_entity(weather_entity) or {}).get("attributes") or {}).get("temperature_unit")
        return units.converter("temperature", unit) or (lambda v: v)

    def get_hourly_forecast(self, weather_entity: str, n: int) -> List[float]:
        """Hourly outdoor temperature forecast (next n hours), gaps filled."""
        if not weather_entity:
            return []
        try:
            svc = self._service("weather", "get_forecasts",
                                {"entity_id": [weather_entity], "type": "hourly"}, timeout=10.0)
            entries = svc[weather_entity]["forecast"]
        except Exception as exc:
            LOGGER.debug("Weather forecast unavailable: %s", exc)
            return []
        temps = [e.get("temperature") if isinstance(e, dict) else None for e in entries[:n]]
        scale = self._weather_scale(weather_entity)
        temps = [scale(float(t)) if isinstance(t, (int, float)) else None for t in temps]
        last = next((t for t in temps if t is not None), None)
        if last is None:
            return []
        out = []
        for t in temps:
            last = last if t is None else t
            out.append(last)
        while len(out) < n:
            out.append(out[-1])
        return out

    def get_hourly_forecast_points(self, weather_entity: str, n: int) -> List[tuple]:
        """Hourly forecast as ``(epoch seconds or None, temperature)`` pairs (next n entries)."""
        if not weather_entity:
            return []
        try:
            svc = self._service("weather", "get_forecasts",
                                {"entity_id": [weather_entity], "type": "hourly"}, timeout=10.0)
            entries = svc[weather_entity]["forecast"]
        except Exception as exc:
            LOGGER.debug("Weather forecast unavailable: %s", exc)
            return []
        out = []
        scale = self._weather_scale(weather_entity)
        for e in entries[:n]:
            if not isinstance(e, dict) or not isinstance(e.get("temperature"), (int, float)):
                continue
            ts = None
            try:
                ts = datetime.fromisoformat(str(e.get("datetime")).replace("Z", "+00:00")).timestamp()
            except (TypeError, ValueError):
                ts = None
            out.append((ts, scale(float(e["temperature"]))))
        return out

    def get_hourly_forecast_humidity(self, weather_entity: str, n: int) -> List[tuple]:
        """Hourly relative humidity forecast as ``(epoch seconds, %)`` pairs (0.28.0)."""
        if not weather_entity:
            return []
        try:
            svc = self._service("weather", "get_forecasts",
                                {"entity_id": [weather_entity], "type": "hourly"}, timeout=10.0)
            entries = svc[weather_entity]["forecast"]
        except Exception as exc:
            LOGGER.debug("Weather forecast unavailable: %s", exc)
            return []
        out = []
        for e in entries[:n]:
            if not isinstance(e, dict) or not isinstance(e.get("humidity"), (int, float)):
                continue
            try:
                ts = datetime.fromisoformat(str(e.get("datetime")).replace("Z", "+00:00")).timestamp()
            except (TypeError, ValueError):
                continue
            out.append((ts, float(e["humidity"])))
        return out

    def get_hourly_forecast_wind(self, weather_entity: str, n: int) -> List[tuple]:
        """Hourly wind speed forecast as ``(epoch seconds, m/s)`` pairs (0.76.0; the weather entity's
        ``wind_speed_unit`` is converted)."""
        if not weather_entity:
            return []
        try:
            svc = self._service("weather", "get_forecasts",
                                {"entity_id": [weather_entity], "type": "hourly"}, timeout=10.0)
            entries = svc[weather_entity]["forecast"]
        except Exception as exc:
            LOGGER.debug("Weather forecast unavailable: %s", exc)
            return []
        from .wind import factor, unit_of
        f = factor(unit_of(self.get_entity(weather_entity), "wind_speed_unit") or "km/h")
        out = []
        for e in entries[:n]:
            if not isinstance(e, dict) or not isinstance(e.get("wind_speed"), (int, float)):
                continue
            try:
                ts = datetime.fromisoformat(str(e.get("datetime")).replace("Z", "+00:00")).timestamp()
            except (TypeError, ValueError):
                continue
            out.append((ts, max(0.0, float(e["wind_speed"]) * f)))
        return out

    def get_hourly_forecast_sky(self, weather_entity: str, n: int) -> List[tuple]:
        """Hourly ``(epoch seconds, condition, cloud coverage % or None)`` of the forecast (0.106.0)."""
        if not weather_entity:
            return []
        try:
            svc = self._service("weather", "get_forecasts",
                                {"entity_id": [weather_entity], "type": "hourly"}, timeout=10.0)
            entries = svc[weather_entity]["forecast"]
        except Exception as exc:
            LOGGER.debug("Weather forecast unavailable: %s", exc)
            return []
        out = []
        for e in entries[:n]:
            try:
                ts = datetime.fromisoformat(str(e.get("datetime")).replace("Z", "+00:00")).timestamp()
            except (TypeError, ValueError, AttributeError):
                continue
            out.append((ts, e.get("condition"), e.get("cloud_coverage")))
        return out

    def get_state_history(self, entity_id: str, start_time: datetime, end_time: Optional[datetime] = None,
                          timeout: float = 120) -> Optional[List[tuple]]:
        """History of one entity with its attributes: ``(timestamp, state, attributes)`` (0.106.0)."""
        params = {"filter_entity_id": entity_id, "significant_changes_only": "false"}
        if end_time is not None:
            params["end_time"] = end_time.isoformat()
        try:
            resp = requests.get(f"{self.url}/api/history/period/{start_time.isoformat()}",
                                headers=self.headers, params=params, timeout=timeout)
            resp.raise_for_status()
            data = resp.json()
        except (requests.RequestException, ValueError) as exc:
            LOGGER.warning("HA state history request failed: %s", exc)
            return None
        return [(rec.get("last_updated") or rec.get("last_changed"), rec.get("state"), rec.get("attributes") or {})
                for history in (data if isinstance(data, list) else []) for rec in history or []
                if rec.get("last_updated") or rec.get("last_changed")]

    def get_attribute_history(self, entity_id: str, attribute: str, start_time: datetime,
                              end_time: Optional[datetime] = None, timeout: float = 120) -> Optional[List[tuple]]:
        """History of one attribute (e.g. the weather entity's ``humidity``) as ``(timestamp, value)``."""
        params = {"filter_entity_id": entity_id, "significant_changes_only": "false"}
        if end_time is not None:
            params["end_time"] = end_time.isoformat()
        try:
            resp = requests.get(f"{self.url}/api/history/period/{start_time.isoformat()}",
                                headers=self.headers, params=params, timeout=timeout)
            resp.raise_for_status()
            data = resp.json()
        except (requests.RequestException, ValueError) as exc:
            LOGGER.warning("HA attribute history request failed: %s", exc)
            return None
        out = []
        for history in data if isinstance(data, list) else []:
            for rec in history or []:
                v = (rec.get("attributes") or {}).get(attribute)
                ts = rec.get("last_updated") or rec.get("last_changed")
                if isinstance(v, (int, float)) and ts:
                    out.append((ts, float(v)))
        return out

    # -- history ------------------------------------------------------------
    def get_history_bulk(self, entity_ids: List[str], start_time: datetime,
                         end_time: Optional[datetime] = None,
                         timeout: float = 120) -> Optional[List[List[Dict[str, Any]]]]:
        params = {"filter_entity_id": ",".join(entity_ids), "minimal_response": "",
                  "no_attributes": "", "significant_changes_only": "false"}
        if end_time is not None:
            params["end_time"] = end_time.isoformat()
        try:
            resp = requests.get(f"{self.url}/api/history/period/{start_time.isoformat()}",
                                headers=self.headers, params=params, timeout=timeout)
            resp.raise_for_status()
            data = resp.json()
            return units.convert_history(data, self.unit_of) if isinstance(data, list) else None
        except requests.RequestException as exc:
            LOGGER.warning("HA history request failed: %s", exc)
            return None

    def unit_of(self, entity_id: str) -> Any:
        """Current ``unit_of_measurement`` of an entity (cached; history carries no attributes)."""
        cache = self.__dict__.setdefault("_units", {})
        if entity_id not in cache:
            state = self.get_entity(entity_id)
            unit = units.unit_of(state)
            if unit is None and (state or {}).get("state") in (None, "unavailable", "unknown"):
                return None                              # not known yet: asked again next time
            cache[entity_id] = unit
        return cache[entity_id]


def create_ha_client() -> HAClient:
    """Client for the Supervisor proxy (add-on) or HASS_URL/HASS_TOKEN."""
    from .history_overlay import HistoryOverlay
    token = os.environ.get("SUPERVISOR_TOKEN")
    if token:
        client = HAClient("http://supervisor/core", token)
    else:
        client = HAClient(os.environ.get("HASS_URL", "http://localhost:8123"), os.environ.get("HASS_TOKEN", ""))
    # 0.40.0: imported InfluxDB history laid over the history requests (passes through without one)
    return HistoryOverlay(client)
