"""Small emulator of a heat pump led by degree minutes (0.124.0), for replays of controller C.

What a replay with "the wanted heat arrives" leaves out, minute by minute:

* the degree minutes (GM) add ``supply − setpoint``; the compressor starts and stops at the heat pump's own values
  (:func:`limits`: sensor, else options);
* before a start the compressor warms up (``warm_min``, 0.131.0, :mod:`floortwin.hpdelay`);
* between its smallest and largest heat it follows the frequency limit (``hp_freq_limit_enabled``), without one
  the depth of the degree minutes, like a heat pump left alone;
* while hot water is made the floor gets nothing and the degree minutes stand still;
* the supply follows the heat within a few minutes.

Defrosts are not single events here: the caller gives net heat limits, so their loss is in the heat.
"""

from __future__ import annotations

from typing import Any, Dict, Optional

GM_START = -200.0            # a usual start value, while neither the sensor nor the option tells it
GM_ABOVE_STOP = 100.0        # the degree minutes rise at most this far above the stop
SUPPLY_TAU_MIN = 5.0         # supply towards screed + heat / conductance
IDLE_ABOVE_K = 0.3           # supply above the screed while only the pump runs
RISE_KW_PER_MIN = 0.1        # the compressor speeds up and slows down this fast


def limits(seen: Optional[Dict[str, Any]] = None) -> Dict[str, float]:
    """Start, stop and aux difference: as the sensor last told them (``seen``, state ``hp_gm``), else the options."""
    from .hpdrive import gm_limits
    got = gm_limits({"gm_start": (seen or {}).get("start"), "gm_stop": (seen or {}).get("stop"),
                     "gm_aux_start_difference": (seen or {}).get("aux")})
    start = GM_START if got["start"] is None else float(got["start"])
    stop = float(got["stop"] or 0.0)
    return {"start": start, "stop": stop if stop > start else 0.0, "aux": float(got["aux"] or 0.0)}


class HeatPump:
    def __init__(self, supply: float, running: bool = True, gm: Optional[Dict[str, float]] = None,
                 now: Optional[float] = None, q: float = 0.0, warm_min: float = 0.0):
        g = gm or limits()
        self.start, self.stop, self.aux = float(g["start"]), float(g["stop"]), float(g["aux"])
        self.gm = float(now) if now is not None else self.start if running else self.stop
        self.warm_min, self.warmed = float(warm_min), 0.0
        self.running, self.supply, self.q, self.starts = running, float(supply), float(q) if running else 0.0, 0

    def est(self) -> Dict[str, Any]:
        """What the sensor ``hp_start_estimate_entity`` would tell."""
        return {"status": "running" if self.running else "waiting", "gm_now": self.gm, "gm_start": self.start,
                "gm_stop": self.stop, "gm_aux": self.aux, "supply": self.supply, "minutes_to_start": None}

    def after_hot_water(self, minutes: float, wanted: bool, q_min: float) -> None:
        """A charge of ``minutes`` ends (0.132.0, ``cascade_after_dhw``): the degree minutes were led to just below the
        start (``wanted``) or up above the stop.  With degree minutes below the stop the compressor, which runs for the
        hot water, goes straight on heating: no new start, no warm-up."""
        from .hpdrive import dhw_gm_push, dhw_gm_target
        target = dhw_gm_target(self.start, self.aux)["target"] if wanted else self.stop + GM_ABOVE_STOP
        for _ in range(int(minutes)):
            self.gm -= dhw_gm_push(self.gm - target)
        self.running, self.warmed = self.gm < self.stop, 0.0
        self.q = max(self.q, q_min) if self.running else 0.0

    def minutes(self, n: int, setpoint: float, screed: float, kw_per_k: float, q_min: float, q_max: float,
                cap_kw: float, blocked: bool = False) -> float:
        """Run ``n`` minutes with one setpoint; the mean heat into the floor [kW]."""
        if blocked:                                       # hot water: nothing for the floor
            return 0.0
        floor = self.start - max(50.0, self.aux)
        half = (self.start + self.stop) / 2.0             # above this the smallest stage is enough
        total = 0.0
        for _ in range(n):
            self.gm = min(self.stop + GM_ABOVE_STOP, max(floor, self.gm + self.supply - setpoint))
            if self.running and self.gm > self.stop:
                self.running, self.q = False, 0.0
            elif not self.running and self.gm <= self.start:
                if self.warmed >= self.warm_min:
                    self.running, self.starts, self.q, self.warmed = True, self.starts + 1, q_min, 0.0
                self.warmed += 0.0 if self.running else 1.0
            elif not self.running:
                self.warmed = 0.0
            if self.running:
                share = min(1.0, max(0.0, (half - self.gm) / (half - floor)))
                want = max(q_min, min(q_min + (q_max - q_min) * share, q_max, cap_kw))
                self.q += min(RISE_KW_PER_MIN, max(-RISE_KW_PER_MIN, want - self.q))
            goal = screed + (self.q / kw_per_k if self.running else IDLE_ABOVE_K)
            self.supply += (goal - self.supply) / SUPPLY_TAU_MIN
            total += self.q
        return total / n
