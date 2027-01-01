"""A house in summer with a heat pump that cools by its degree minutes (like a NIBE), minute by minute."""
import math
from datetime import datetime, timezone

from floortwin import config, cycle
from floortwin import model as tn

from .fake_ha import BASE, FakeHA

T0 = datetime(2027, 7, 5, 4, 0, tzinfo=timezone.utc).timestamp()
SUPPLY = "sensor.ml_vorlauftemperatur"


class SummerHA(FakeHA):
    """With a weather forecast that knows the days to come."""

    def get_hourly_forecast_points(self, entity, n):
        return [(T0 - 7200.0 + 3600.0 * h, self.outdoor_at(T0 - 7200.0 + 3600.0 * h)) for h in range(24 * 8)]


class CoolHouse:
    GM_START, LIMIT = 100.0, 17.0

    def __init__(self, room=23.0, mean=23.0, swing=7.0, pv_peak=7.0, **options):
        opts = {"target_indoor_temp_cooling_entity": "input_number.cool", "cooling_clamp_min_abs": self.LIMIT,
                "hp_compressor_frequency_entity": "sensor.hz", "cooling_gm_entity": "sensor.gm", "power_consumption_entity": "sensor.el",
                "openweathermap_temp_entity": "weather.home", "pv_forecast_entity": "sensor.pvfc", "cooling_control_enabled": True, **options}
        for k, v in opts.items():
            config.set_option(k, v)
        self.p = tn.TwoNodeParams()
        self.mean, self.swing, self.pv_peak = mean, swing, pv_peak
        self.ha = SummerHA(dict(BASE, **{"climate.hp": "cool", "input_number.cool": 23.0, "weather.home": "sunny"}))
        self.ha.outdoor_at = self.outdoor
        self.ha.attrs["sensor.pvfc"] = {"watts": {datetime.fromtimestamp(T0 - 14400 + 900 * i, tz=timezone.utc).isoformat():
                                                  1000.0 * self.pv(T0 - 14400 + 900 * i) for i in range(4 * 24 * 6)}}
        self.ha.values["sensor.pvfc"] = 1
        self.ft, self.now = cycle.FloorTwin(self.ha), T0
        self.tr, self.ts, self.gm, self.supply = room, room, 0.0, room
        self.hz, self.run_min, self.starts, self.runs, self.dhw = 0.0, 0, 0, [], False
        self.rows, self.rooms = [], []
        self._write()
        self.ft.observer.state.update(t=T0 - 600, x=[room, room, 0.0], P=[[4e-4, 0, 0], [0, 0.05, 0], [0, 0, 1e-4]])

    def outdoor(self, ts):
        return self.mean + self.swing * math.cos((ts / 3600.0 - 14.0) / 24.0 * 2 * math.pi)

    def pv(self, ts):
        return self.pv_peak * max(0.0, math.cos((ts / 3600.0 % 24 - 11.5) / 15.0 * math.pi)) if abs(ts / 3600.0 % 24 - 11.5) < 7.5 else 0.0

    def minute(self):
        p, sp = self.p, self.ha.written.get(SUPPLY)
        sp = float(sp[0]) if sp and sp[0] is not None else 25.0
        cold = 0.0
        if self.hz and not self.dhw:
            self.run_min += 1
            self.hz = 40.0 if self.run_min <= 12 else 20.0
            cold = 2.2 if self.hz == 20.0 else 3.4
            goal = self.ts - cold / p.kw
            self.supply += (goal - self.supply) / 5.0
            if self.supply <= self.LIMIT or self.gm <= 0.0:
                self._stop()
        else:
            self.supply += ((48.0 if self.dhw else self.ts) - self.supply) / 8.0
        if not self.dhw:
            self.gm = max(-300.0, min(1000.0, self.gm + self.supply - sp))
            if not self.hz and self.gm >= self.GM_START:
                self.hz, self.run_min, self.starts = 40.0, 0, self.starts + 1
        self.cold = cold
        gain = float(tn.gains_kw(p, self.pv(self.now), 0.0, 0.0, 0.0, afternoon_share=tn.afternoon(self.now)))
        self.tr, self.ts = tn.step(p, self.tr, self.ts, self.outdoor(self.now), gain, -cold, 1.0 / 60.0)
        self.now += 60.0

    def _stop(self):
        self.runs.append(self.run_min / 60.0)
        self.hz = 0.0

    def _write(self, cold=0.0):
        self.ha.values.update({
            "sensor.room": round(self.tr, 2), "sensor.outdoor": round(self.outdoor(self.now), 1), "sensor.pv": 1000.0 * self.pv(self.now),
            "sensor.supply": round(self.supply, 1), "sensor.return": round(self.supply + cold / self.p.m_cp, 1),
            "sensor.pth": -1000.0 * cold, "sensor.hz": self.hz, "sensor.gm": round(self.gm, 1), "sensor.el": 400.0 if self.hz else 20.0,
            "binary_sensor.dhw": "on" if self.dhw else "off"})

    def cycle(self):
        self._write(getattr(self, "cold", 0.0))
        self.rows.append(self.ft.run_cycle(self.now))
        for _ in range(10):
            self.minute()
            self.rooms.append(self.tr)
        return self.rows[-1]

    def hours(self, h):
        for _ in range(int(h * 6)):
            self.cycle()
        return self
