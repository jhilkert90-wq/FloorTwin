"""Small emulator of a heat pump led by degree minutes (0.124.0), for replays of controller C.

What a replay with "the wanted heat arrives" leaves out, minute by minute:

* the degree minutes (GM) add ``supply − setpoint``; the compressor starts at ``GM_START`` and stops above 0;
* between its smallest and largest heat it follows the frequency limit (``hp_freq_limit_enabled``), without one
  the depth of the degree minutes, like a heat pump left alone;
* while hot water is made the floor gets nothing and the degree minutes stand still;
* the supply follows the heat within a few minutes.

Defrosts are not single events here: the caller gives net heat limits, so their loss is in the heat.
"""

from __future__ import annotations

from typing import Any, Dict

from . import config

GM_START = -200.0            # a usual start value; the live one is a sensor the nightly run does not read
GM_MAX = 100.0
SUPPLY_TAU_MIN = 5.0         # supply towards screed + heat / conductance
IDLE_ABOVE_K = 0.3           # supply above the screed while only the pump runs
RISE_KW_PER_MIN = 0.1        # the compressor speeds up and slows down this fast


class HeatPump:
    def __init__(self, supply: float, running: bool = True):
        self.gm = GM_START if running else 0.0
        self.running, self.supply, self.q, self.starts = running, float(supply), 0.0, 0

    def est(self) -> Dict[str, Any]:
        """What the sensor ``hp_start_estimate_entity`` would tell."""
        return {"status": "running" if self.running else "waiting", "gm_now": self.gm, "gm_start": GM_START,
                "gm_stop": 0.0, "supply": self.supply, "minutes_to_start": None}

    def minutes(self, n: int, setpoint: float, screed: float, kw_per_k: float, q_min: float, q_max: float,
                cap_kw: float, blocked: bool = False) -> float:
        """Run ``n`` minutes with one setpoint; the mean heat into the floor [kW]."""
        if blocked:                                       # hot water: nothing for the floor
            return 0.0
        floor = GM_START - max(50.0, float(config.HP_GM_AUX_START_DIFFERENCE))
        total = 0.0
        for _ in range(n):
            self.gm = min(GM_MAX, max(floor, self.gm + self.supply - setpoint))
            if self.running and self.gm > 0.0:
                self.running, self.q = False, 0.0
            elif not self.running and self.gm <= GM_START:
                self.running, self.starts, self.q = True, self.starts + 1, q_min
            if self.running:
                share = min(1.0, max(0.0, (GM_START / 2.0 - self.gm) / (GM_START / 2.0 - floor)))
                want = max(q_min, min(q_min + (q_max - q_min) * share, q_max, cap_kw))
                self.q += min(RISE_KW_PER_MIN, max(-RISE_KW_PER_MIN, want - self.q))
            goal = screed + (self.q / kw_per_k if self.running else IDLE_ABOVE_K)
            self.supply += (goal - self.supply) / SUPPLY_TAU_MIN
            total += self.q
        return total / n
