"""Fake Home Assistant with an optional simulated house (two-node model)."""

from datetime import datetime, timezone

from floortwin import model as tn
from floortwin.ha import HAClient


class FakeHA:
    def __init__(self, values=None):
        self.values = dict(values or {})
        self.attrs = {}
        self.written = {}
        self.history = []
        self.fail = False
        self.forecast = []
        self.changed = {}          # entity -> ISO last_changed (default: now)

    def get_all_states(self):
        if self.fail:
            raise ConnectionError("down")
        now = datetime.now(timezone.utc).isoformat()
        out = {}
        for k, v in self.values.items():
            out[k] = {"entity_id": k, "state": v if isinstance(v, str) else str(v),
                      "attributes": dict(self.attrs.get(k, {})), "last_updated": now,
                      "last_changed": self.changed.get(k, now)}
        for k, (v, a) in self.written.items():
            out.setdefault(k, {"entity_id": k, "state": str(v), "attributes": dict(a), "last_updated": now})
        return out

    get_state = staticmethod(HAClient.get_state)

    def set_state(self, entity_id, value, attributes=None, round_digits=1):
        self.written[entity_id] = (value, dict(attributes or {}))
        return True

    def set_number(self, entity_id, value):
        self.numbers = getattr(self, "numbers", []) + [(entity_id, value)]
        self.values[entity_id] = value
        return True

    def get_history_bulk(self, entity_ids, start, end=None, timeout=120):
        return None

    def get_hourly_forecast(self, entity, n):
        return list(self.forecast[:n])

    def call_tibber_get_prices(self, start, end):
        return None


BASE = {
    "climate.hp": "heat", "input_number.target": 22.3, "sensor.room": 22.3, "sensor.outdoor": 0.0,
    "sensor.supply": 28.0, "sensor.return": 25.0, "sensor.pth": 2500.0, "binary_sensor.dhw": "off",
    "binary_sensor.defrost": "off", "binary_sensor.fire": "off", "sensor.pv": 0.0,
}


class House:
    """Plant: the two-node model driven by the setpoint FloorTwin writes."""

    def __init__(self, ha, p=None, room=22.3, outdoor=0.0, target=22.3):
        self.ha, self.p = ha, p or tn.TwoNodeParams()
        self.outdoor, self.gain = outdoor, self.p.q0
        ss = tn.steady_state(self.p, room, outdoor, self.gain)
        self.tr, self.ts = room, ss["slab"]
        self.power = max(0.0, ss["power_kw"])
        ha.values.update(BASE)
        ha.values["input_number.target"] = target
        self._write()

    def setpoint(self):
        v = self.ha.written.get("sensor.ml_vorlauftemperatur")
        return float(v[0]) if v else 28.0

    def advance(self, minutes=10, extra_gain=0.0):
        dt = minutes / 60.0
        power = float(tn.planned_power(self.p, self.setpoint(), self.ts))
        self.tr, self.ts = tn.step(self.p, self.tr, self.ts, self.outdoor, self.gain + extra_gain, power, dt)
        self.power = power
        self._write()

    def _write(self):
        p = self.p
        heating = self.power > 0.05
        ret = self.ts - p.s0
        supply = ret + self.power / p.m_cp if heating else ret
        self.ha.values.update({"sensor.room": round(self.tr, 2), "sensor.return": round(ret, 2),
                               "sensor.supply": round(supply, 2), "sensor.pth": round(self.power * 1000, 1),
                               "sensor.outdoor": self.outdoor})
