"""Measurements and Kalman observer of the two-node model.

State ``[T_room, T_screed, q_dist]``: the room temperature is measured, the
return temperature measures the screed while the heat pump heats the floor,
``q_dist`` is a slowly adapting unexplained heat [kW].  The observer is driven
by the measured heat into the floor (interval mean from the HA history, DHW
minutes = 0, defrost negative).

Taken over from the legacy shadow (src/two_node_shadow.py) without the legacy
comparison parts; prediction tracking keeps the accuracy of the P3b room
prediction for the published outlet.
"""

from __future__ import annotations

import logging
import math
import time
from dataclasses import dataclass, fields
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Sequence, Tuple

import numpy as np

from . import config, gains, solar
from . import model as tn

LOGGER = logging.getLogger(__name__)

LEADS_H = (1.0, 2.0, 4.0, 8.0)
MAX_GAP_S = 2 * 3600.0           # longer pauses restart the observer
FIRE_ON_SHARE = 0.05               # 0.80.0: fireplace share above this counts as burning
AIRING_AFTER_FIRE_H = 2.0          # 0.80.0: no airing detection within this time after a fire
OBS_KEEP_S = 9.5 * 3600.0
TREND_H = 2.0                 # 0.123.0: hours before the airing window from which the room's own trend is taken …
TREND_MIN = 4                 # … with at least this many readings …
TREND_MIN_SPAN_S = 3600.0     # … over at least this long; less: no trend is known, every fall counts as before
TREND_PAIR_S = 1200.0         # … from pairs of readings at least this far apart
SETTLE_S = 3.0 * 3600.0       # 0.97.0: after a (re)start or new parameters the corrections are not logged
REPLAY_H = 336.0              # 0.108.1: log hours recomputed with a new parameter set (0.109.0: 14 days, was 72 h) …
REPLAY_MIN_H = 12.0           # … and the least that is enough
REPLAY_FREE_H = 168.0         # 0.109.0: from this length on the start value of the disturbance is forgotten …
REPLAY_START_KW = 0.1         # … because the filter starts at least this unsure of it
STATS_KEEP_S = 48 * 3600.0
MAX_OBS_GAP_S = 45 * 60.0
DAYLIGHT = 0.1                # 0.108.2: sine of the sun's height from which a silent PV sensor is an outage
NEW_SENSOR_DIST_KW = 0.1      # 0.108.2: error of the disturbance after another sensor; 0.3 took an airing for heat
HEAT_UNKNOWN_KW = 2.0         # 0.108.2: how far the heat may be from the assumed one while nothing measures it
SIGMA_ROOM = 0.02                # room sensor noise [K]
SIGMA_RETURN = 0.3               # return temperature as screed measurement [K]
Q_ROOM = 0.005                   # process noise per 10 min [K]
Q_SCREED = 0.02                  # process noise per 10 min [K]


def num(value: Any) -> Optional[float]:
    try:
        v = float(value)
    except (TypeError, ValueError):
        return None
    return v if math.isfinite(v) else None


def rnd(value: Any, digits: int = 3) -> Optional[float]:
    v = num(value)
    return None if v is None else round(v, digits)


def iso(epoch: float) -> str:
    return datetime.fromtimestamp(epoch, tz=timezone.utc).isoformat(timespec="seconds")


def params_from_config(flow_lpm: Optional[float] = None) -> tn.TwoNodeParams:
    p = tn.TwoNodeParams(
        cr=float(config.TWO_NODE_CR), cs=float(config.TWO_NODE_CS),
        r=float(config.TWO_NODE_R), u=float(config.TWO_NODE_U),
        gpv=float(config.TWO_NODE_GPV), bl=float(config.TWO_NODE_BL),
        gfp=float(config.TWO_NODE_GFP), q0=float(config.TWO_NODE_Q0),
        s0=float(config.TWO_NODE_S0), eta=float(config.TWO_NODE_ETA),
        kv=float(getattr(config, "TWO_NODE_KV", 0.0) or 0.0),
        dpv=float(getattr(config, "TWO_NODE_DPV", 0.0) or 0.0),
        uw=float(getattr(config, "TWO_NODE_UW", 0.0) or 0.0),
        flow_lpm=float(config.TWO_NODE_FLOW_LPM),
        p_max=float(config.TWO_NODE_P_MAX_KW),
    )
    return p.with_flow(flow_lpm)


def active_params(flow_lpm: Optional[float] = None) -> tuple:
    """(params, source) according to ``two_node_params_source``."""
    if str(config.TWO_NODE_PARAMS_SOURCE) == "auto":
        from . import fit

        auto = fit.load_auto_params()
        if auto is not None:
            return _fire(auto.with_flow(flow_lpm)), "auto"
    return _fire(params_from_config(flow_lpm)), "config"


def _fire(p):
    """0.35.0: with a fireplace temperature sensor the learned heat replaces gfp."""
    from . import fireplace
    try:
        return fireplace.params(p)
    except Exception:            # pragma: no cover - never block the cycle
        return p


# ---------------------------------------------------------------------------
# Measurements
# ---------------------------------------------------------------------------
@dataclass
class Measurement:
    room: Optional[float]
    outdoor: Optional[float]
    outlet: Optional[float]
    inlet: Optional[float]
    power_kw: Optional[float]     # heat into the floor loop (DHW -> 0, a defrost during DHW negative)
    flow_lpm: Optional[float]
    pv_kw: float
    sun: float
    fireplace: float
    dhw: bool
    fire_temp: Optional[float] = None   # fireplace temperature (0.35.0); fireplace = its heat share
    valve: float = 0.0                  # 0.42.0: effective open share of the switched circuits (0.53.0)
    valve_ret_k: Optional[float] = None  # 0.53.0: shift of the return by the open circuits [K]
    valve_open: Optional[List[float]] = None  # 0.53.0: 1 / 0 per switched circuit (for the dashboard)
    wind: Optional[float] = None        # 0.76.0: wind speed [m/s] (None = no sensor)
    sun_est_kw: Optional[float] = None  # 0.106.0: estimated sun without a PV sensor (heat, never electricity)
    outdoor_lag: Optional[float] = None  # 0.111.0: outdoor temperature as the walls pass it on (set by the cycle)
    away: Optional[float] = None         # 0.114.0: 1 = nobody at home, None = unknown or not read
    presence_kw: Optional[float] = None  # 0.114.0: heat against a usual day at this hour, None = not used
    missing: Optional[List[str]] = None  # 0.108.2: configured inputs without a value now ("heat", "pv")

    @property
    def sun_kw(self) -> float:
        """What the model's sun heat is computed from: the PV power, without PV the estimate."""
        return self.pv_kw if self.sun_est_kw is None else self.sun_est_kw

    @property
    def heating_floor(self) -> bool:
        """The return stands for the screed: floor heating, no DHW.  Since 0.53.0 also while a
        switched circuit flows (its shift is taken off, see :meth:`Observer.observe`)."""
        return (not self.dhw and self.outlet is not None and self.inlet is not None
                and self.outlet - self.inlet >= tn.floor_min_spread_k())

    def as_log(self) -> Dict[str, Any]:
        out = {"room": rnd(self.room), "outdoor": rnd(self.outdoor, 2), "outlet": rnd(self.outlet, 2),
                "inlet": rnd(self.inlet, 2), "power_kw": rnd(self.power_kw), "pv_kw": rnd(self.pv_kw),
                "sun": self.sun, "fireplace": rnd(self.fireplace, 3), "dhw": self.dhw,
                "fire_temp": rnd(self.fire_temp, 1), "valve": self.valve, "valve_ret_k": rnd(self.valve_ret_k, 3),
                "valve_open": self.valve_open, "wind": rnd(self.wind, 1)}
        if self.sun_est_kw is not None:
            out["sun_est_kw"] = rnd(self.sun_est_kw)
        if self.outdoor_lag is not None:
            out["outdoor_lag"] = rnd(self.outdoor_lag, 2)
        if self.away is not None:
            out["away"] = self.away
        if self.presence_kw is not None:
            out["presence_kw"] = rnd(self.presence_kw)
        if self.missing:
            out["missing"] = list(self.missing)
        return out


def logged_sun_kw(meas: Dict[str, Any]) -> Optional[float]:
    """:attr:`Measurement.sun_kw` of a logged measurement."""
    est = num(meas.get("sun_est_kw"))
    return num(meas.get("pv_kw")) if est is None else est


def _missing(now: Optional[float], power: Optional[float], dhw: bool, pv: Optional[float]) -> List[str]:
    """0.108.2: the configured heat inputs that have no value now.

    What they would have measured is not unexplained heat, so the observer keeps its disturbance meanwhile
    (:meth:`Observer.observe`).  A silent PV sensor counts only by daylight: many inverters sleep at night."""
    out = []
    if power is None and not dhw and (config.THERMAL_POWER_ENTITY
                                      or (config.OUTLET_TEMP_ENTITY and config.INLET_TEMP_ENTITY)):
        out.append("heat")
    if pv is None and config.PV_POWER_ENTITY and not solar.estimated() \
            and float(solar.position(time.time() if now is None else now)[0]) > DAYLIGHT:
        out.append("pv")
    return out


def read_measurement(ha: Any, states: Dict[str, Any], now: Optional[float] = None) -> Measurement:
    def val(entity: str) -> Optional[float]:
        return num(ha.get_state(entity, states)) if entity else None

    def flag(entity: str) -> bool:
        return bool(ha.get_state(entity, states, is_binary=True)) if entity else False

    outlet, inlet = val(config.OUTLET_TEMP_ENTITY), val(config.INLET_TEMP_ENTITY)
    flow = val(config.FLOW_RATE_ENTITY)
    dhw = flag(config.DHW_STATUS_ENTITY)
    power_w = val(config.THERMAL_POWER_ENTITY)
    if power_w is not None:
        power = power_w / 1000.0
    elif outlet is not None and inlet is not None:
        # 0.98.0: a measured flow of 0 is no heat (before, 0 fell back to the fixed flow)
        power = max(0.0, float(config.TWO_NODE_FLOW_LPM) if flow is None else flow) * tn.kj_per_l_k() / 60.0 * (outlet - inlet)
    else:
        power = None
    if dhw and power is not None:
        power = min(0.0, power)          # 0.77.0: a defrost during DHW takes its heat from the floor
    pv = val(config.PV_POWER_ENTITY)
    fire_temp = val(config.FIREPLACE_TEMP_ENTITY)
    if fire_temp is not None:            # 0.35.0: heat share from the temperature, on/off only as backup
        from . import fireplace
        fire = float(fireplace.share(fire_temp, fireplace.t0_of()))
    else:
        fire = 1.0 if flag(config.FIREPLACE_STATUS_ENTITY) else 0.0
    return Measurement(
        room=val(config.INDOOR_TEMP_ENTITY), outdoor=val(config.OUTDOOR_TEMP_ENTITY),
        outlet=outlet, inlet=inlet, power_kw=power, flow_lpm=flow,
        pv_kw=max(0.0, pv) / 1000.0 if pv is not None else 0.0,
        sun=1.0 if flag(config.SUN_PROTECTION_ENTITY) else 0.0,
        fireplace=fire,
        dhw=dhw, fire_temp=fire_temp, **_valve_state(ha, states), wind=_wind_now(ha, states),
        missing=_missing(now, power, dhw, pv) or None,
    )


def _wind_now(ha: Any, states: Dict[str, Any]) -> Optional[float]:
    from . import wind
    return wind.now_ms(ha, states) if wind.configured() else None


def _valve_state(ha: Any, states: Dict[str, Any]) -> Dict[str, Any]:
    from . import valves
    if not valves.configured():
        return {"valve": 0.0, "valve_ret_k": None, "valve_open": None}
    opened = valves.open_states(ha, states)
    return {"valve": valves.effective_now(opened), "valve_ret_k": valves.return_shift(opened), "valve_open": opened}


def _return_shift(m: "Measurement") -> float:
    if m.valve_ret_k is not None:
        return float(m.valve_ret_k)
    if m.valve <= 0.0:
        return 0.0
    from . import valves
    return valves.return_shift(share=m.valve)


def _hold(events: List[tuple], t: float) -> Optional[float]:
    """Zero-order hold value at epoch ``t`` (None before the first event)."""
    value = None
    for ts, v in events:
        if ts > t:
            break
        value = v
    return value


def _valve_hold_s() -> float:
    from .valves import HOLD_S
    return HOLD_S


def _valve_sigma_factor() -> float:
    from .valves import VALVE_SIGMA_FACTOR
    return VALVE_SIGMA_FACTOR


def disturbance_series(dist_kw: float, slow_kw: Optional[float], n: int,
                       profile_now: float = 0.0) -> np.ndarray:
    """Disturbance per step (0.41.3): the slow part (what has lasted for hours) stays over the whole
    horizon, the rest fades with ``two_node_disturbance_decay_hours``.  Owner's log 2026-12-04:
    −0.9 kW all day, but every plan let it fade within 3 h and expected the room too warm.

    ``profile_now`` (0.43.0): the daily gain profile's value now.  It is already in the estimate,
    and the forecast adds the profile per step itself, so it is taken out here first."""
    dist_kw = float(dist_kw) - float(profile_now or 0.0)
    slow = 0.0 if slow_kw is None or not math.isfinite(slow_kw) else float(slow_kw)
    if float(config.TWO_NODE_DISTURBANCE_SLOW_HOURS or 0.0) <= 0:
        slow = 0.0
    if slow * dist_kw <= 0:                         # only a slow part with the same sign as now
        slow = 0.0
    elif abs(slow) > abs(dist_kw):
        slow = dist_kw
    return slow + (dist_kw - slow) * disturbance_profile(n)


def disturbance_profile(n: int) -> np.ndarray:
    """Weight of the current disturbance estimate per simulation step."""
    tau = float(config.TWO_NODE_DISTURBANCE_DECAY_HOURS or 0.0)
    if tau <= 0:
        return np.ones(n)
    return np.exp(-((np.arange(n) + 0.5) * tn.STEP_H) / tau)


def own_fall_k_per_h(obs: Sequence[Sequence[float]], end: float) -> float:
    """How fast the room was already falling in the ``TREND_H`` hours before ``end`` [K/h], never negative (0.123.0).

    The median slope over all pairs of readings: one step or one odd reading in these hours does not decide it."""
    q = np.array([o for o in obs if end - TREND_H * 3600.0 - 90.0 <= o[0] <= end + 90.0], dtype=float)
    if len(q) < TREND_MIN or q[-1, 0] - q[0, 0] < TREND_MIN_SPAN_S:
        return 0.0
    i, j = np.triu_indices(len(q), 1)
    dt = q[j, 0] - q[i, 0]
    far = dt >= TREND_PAIR_S
    return max(0.0, -3600.0 * float(np.median((q[j, 1] - q[i, 1])[far] / dt[far])))


# ---------------------------------------------------------------------------
# Observer
# ---------------------------------------------------------------------------
class Observer:
    """Kalman filter with prediction tracking.  ``state`` is a plain dict."""

    def __init__(self, state: Optional[Dict[str, Any]] = None):
        # 0.109.0 (``two_node_profile_observer``): coefficients of the daily pattern (``gains``) that is known
        # heat for the filter; the disturbance is then the deviation from it.  Set by the cycle, never saved.
        self.profile: Optional[np.ndarray] = None
        self._fall: Optional[Dict[str, Any]] = None      # 0.123.0: a fall as fast as an airing in this cycle, for the log
        self.state = self.fresh()
        if isinstance(state, dict):
            for key in self.state:
                if key in state:
                    self.state[key] = state[key]
            for key in ("obs", "pending", "stats"):      # imported / old states may lack them
                if not isinstance(self.state.get(key), list):
                    self.state[key] = []

    @staticmethod
    def fresh() -> Dict[str, Any]:
        return {"t": None, "x": None, "P": None, "last_input": None, "dist_slow": 0.0, "valve_t": None,
                "dip": None, "rt_skip": False, "obs": [], "pending": [], "stats": [], "settle_t": None,
                # 0.108.2: kept over a restart too – without fire_t the room's fall after a fire was airing
                "fire_t": None, "dip_ended": False, "dip_timeout": False,
                # 0.111.0: {"h": time constant, "v": outdoor temperature behind the walls}, None without a delay
                "outdoor_lag": None}

    @property
    def in_dip(self) -> bool:
        """An airing dip is going on (0.43.0): the room reading is not used."""
        return isinstance(self.state.get("dip"), dict)

    @property
    def ready(self) -> bool:
        return self.state.get("x") is not None

    @property
    def x(self) -> List[float]:
        return list(self.state["x"])

    @property
    def slow_dist(self) -> float:
        """Slow mean of the disturbance [kW] (0.41.3, ``two_node_disturbance_slow_hours``)."""
        v = num(self.state.get("dist_slow"))
        return float(v) if v is not None else 0.0

    def age_s(self, now: float) -> Optional[float]:
        t = self.state.get("t")
        return None if t is None else now - float(t)

    @property
    def outdoor_lag(self) -> Optional[float]:
        lag = self.state.get("outdoor_lag")
        return num(lag.get("v")) if isinstance(lag, dict) else None

    def set_outdoor_lag(self, p: tn.TwoNodeParams, value: float) -> None:
        self.state["outdoor_lag"] = {"h": float(p.lag_h), "v": float(value)}

    def _follow_outdoor(self, p: tn.TwoNodeParams, outdoor: Optional[float], dt_h: float) -> Optional[float]:
        """Move the delayed outdoor temperature on by ``dt_h`` (0.111.0)."""
        if p.lag_h <= 0.0:
            self.state["outdoor_lag"] = None
            return None
        v = self.outdoor_lag
        if outdoor is not None:
            v = float(tn.lagged([outdoor], p.lag_h, v, max(0.0, dt_h))[0])
        if v is not None:
            self.set_outdoor_lag(p, v)
        return v

    def _matrices(self, p: tn.TwoNodeParams, dt_h: float, wind_ms: float = 0.0):
        # 0.79.0: the wind loss −uw·wind·(room − outdoor) also depends on the room (Jacobian term)
        uw = float(getattr(p, "uw", 0.0) or 0.0) * max(0.0, float(wind_ms or 0.0))
        a = np.array([
            [-(1 / p.r + p.u + uw) / p.cr, 1 / (p.r * p.cr), 1 / p.cr],
            [1 / (p.r * p.cs), -1 / (p.r * p.cs), 0.0],
            [0.0, 0.0, 0.0],
        ])
        f = np.eye(3) + a * dt_h
        scale = dt_h / tn.STEP_H
        q = np.diag([Q_ROOM ** 2, Q_SCREED ** 2, float(config.TWO_NODE_DISTURBANCE_SIGMA_KW) ** 2]) * scale
        return f, q

    def reset(self, now: float, m: Measurement, p: tn.TwoNodeParams) -> bool:
        if m.room is None:
            return False
        if m.inlet is not None and m.heating_floor:
            screed, var = m.inlet - _return_shift(m) + p.s0, 0.5 ** 2
        else:
            ta = m.outdoor if m.outdoor is not None else 5.0
            screed, var = tn.steady_state(p, m.room, ta, p.q0)["slab"], 2.0 ** 2
        # 0.79.0: the slow mean of the disturbance is a property of the house, not of the filter
        # state – a restart after a gap (add-on / HA restart, sensor outage) starts from it instead
        # of 0, which made the plan too optimistic (same failure as after a new fit set, 0.78.2)
        slow = float(np.clip(self.slow_dist, -3.0, 3.0))
        last = num(self.state.get("t"))
        self._follow_outdoor(p, m.outdoor, 0.0 if last is None else (now - last) / 3600.0)
        self.state.update(t=float(now), x=[float(m.room), float(screed), slow], dist_slow=slow,
                          P=np.diag([SIGMA_ROOM ** 2, var, 0.3 ** 2]).tolist(), last_input=m.as_log(),
                          settle_t=float(now))
        LOGGER.info("Observer (re)started: room %.2f °C, screed %.2f °C, disturbance %+.2f kW", m.room, screed, slow)
        return True

    def _sound(self) -> bool:
        """0.133.1: a NaN in the state would stay in it for good."""
        try:
            x, cov = np.array(self.state["x"], dtype=float), np.array(self.state["P"], dtype=float)
        except (KeyError, TypeError, ValueError):
            return False
        return x.shape == (3,) and cov.shape == (3, 3) and bool(np.isfinite(x).all() and np.isfinite(cov).all()) \
            and isinstance(self.state.get("t"), (int, float))

    def observe(self, now: float, m: Measurement, p: tn.TwoNodeParams,
                interval_power_kw: Optional[float] = None) -> Dict[str, Any]:
        if self.ready and not self._sound():
            LOGGER.warning("Observer: broken values in its state – started again")
            self.state.update(self.fresh())
        last_t = self.state.get("t")
        if not self.ready or last_t is None or now - last_t > MAX_GAP_S or now < last_t:
            ok = self.reset(now, m, p)
            self._record_obs(now, m)
            return {"status": "restarted" if ok else "no_room_temperature"}
        if now - last_t < 1.0:
            return {"status": "duplicate"}
        x = np.array(self.state["x"], dtype=float)
        cov = np.array(self.state["P"], dtype=float)
        inp = self.state.get("last_input") or {}
        ta = num(inp.get("outdoor"))
        ta = ta if ta is not None else (m.outdoor if m.outdoor is not None else 5.0)
        power, source = num(interval_power_kw), "interval_mean"
        if power is None:
            power, source = num(inp.get("power_kw")), "held_reading"
        # 0.108.2: an input was missing during this interval – its heat must not become unexplained heat
        gone = [k for k in (inp.get("missing") or []) if k != "heat"]
        if power is None and "heat" in (inp.get("missing") or []):
            gone.append("heat")
        valve_prev = num(inp.get("valve")) or 0.0
        if "heat" in gone:                            # assumed: as much as the floor gives off, the screed keeps
            power = max(0.0, (x[1] - x[0]) / p.r)
        else:                                         # 0.42.0: less the heat a return valve takes from the loop
            power = (power if power is not None else 0.0) - p.kv * valve_prev
        gain = float(tn.gains_kw(p, logged_sun_kw(inp) or 0.0, inp.get("sun", 0.0), inp.get("fireplace", 0.0),
                                 afternoon_share=tn.afternoon(last_t), season=solar.season(last_t)))
        if p.uw > 0 and num(inp.get("wind")) is not None:        # 0.76.0: wind heat loss
            gain += float(tn.wind_gain(p, num(inp.get("wind")), x[0], ta))
        gain += num(inp.get("presence_kw")) or 0.0               # 0.114.0: nobody at home (or somebody, unusually)
        remaining = (now - last_t) / 3600.0
        while remaining > 1e-9:
            dt = min(tn.STEP_H, remaining)
            f, q = self._matrices(p, dt, num(inp.get("wind")) or 0.0)
            pattern = gains.value_at(self.profile, now - (remaining - 0.5 * dt) * 3600.0)
            behind = self._follow_outdoor(p, ta, dt)
            walls = 0.0 if behind is None else float(tn.lag_gain(p, behind, ta))
            tr, ts = tn.step(p, x[0], x[1], ta, gain + pattern + walls + x[2], power, dt)
            x = np.array([tr, ts, x[2]])
            cov = f @ cov @ f.T + q
            remaining -= dt
        predicted = x.copy()
        room_ok = self._room_usable(now, m, num(inp.get("room")), float(predicted[0]))
        rows, z, r_diag = [], [], []
        if m.valve > 0.0 or valve_prev > 0.0:
            self.state["valve_t"] = float(now)
        vt = num(self.state.get("valve_t"))
        # 0.53.0: the return stays the screed measurement while a circuit flows (owner: its cold
        # return lowers the water of all rooms) – shifted by the learned effect, with a wider error
        return_ok = m.heating_floor
        switching = vt is not None and now - vt <= _valve_hold_s()
        shift = _return_shift(m) if return_ok else 0.0
        if room_ok:
            rows.append([1.0, 0.0, 0.0]); z.append(m.room); r_diag.append(SIGMA_ROOM ** 2)
        dist_before = x[2]
        if return_ok:
            sig = SIGMA_RETURN * (_valve_sigma_factor() if switching else 1.0)
            rows.append([0.0, 1.0, 0.0]); z.append(m.inlet - shift + p.s0); r_diag.append(sig ** 2)
        innovation = None
        if rows:
            h = np.array(rows)
            s = h @ cov @ h.T + np.diag(r_diag)
            k = cov @ h.T @ np.linalg.inv(s)
            innovation = np.array(z) - h @ x
            x = x + k @ innovation
            cov = (np.eye(3) - k @ h) @ cov
            cov = 0.5 * (cov + cov.T)
        timed_out, self.state["dip_timeout"] = bool(self.state.get("dip_timeout")), False
        if self.in_dip or timed_out or gone:          # 0.43.0: airing is no heat the model lacks
            x[2] = dist_before
        if "heat" in gone:                            # less and less sure of the screed: the room, then the
            cov[1, 1] = (math.sqrt(max(0.0, cov[1, 1]))                     # return correct it, not the disturbance
                         + HEAT_UNKNOWN_KW * (now - last_t) / 3600.0 / p.cs) ** 2
        elif gone and room_ok and not self.in_dip:    # sunshine nobody measured: the room as measured, or its
            x[0] = float(m.room)                      # lag became unexplained heat after the outage
            cov[0, :], cov[:, 0] = 0.0, 0.0
            cov[0, 0] = SIGMA_ROOM ** 2
        if not self.in_dip and self.state.get("dip_ended"):
            self.state["dip_ended"] = False
            if m.room is not None:
                x[0] = float(m.room)                  # back on the measured room after the dip
                cov[0, :] = 0.0
                cov[:, 0] = 0.0
                cov[0, 0] = SIGMA_ROOM ** 2
        x[2] = float(np.clip(x[2], -3.0, 3.0))
        # 0.97.0: the heat this correction stands for [kW] – logged only (floortwin.missingheat)
        dt_all = (now - last_t) / 3600.0
        settle_t = num(self.state.get("settle_t"))
        settled = (settle_t is None or now - settle_t > SETTLE_S) and not gone
        # 0.108.2: followed with the default while the option is 0, or a value of days ago came back with it
        tau = float(config.TWO_NODE_DISTURBANCE_SLOW_HOURS or 0.0) \
            or float(config.DEFAULTS["two_node_disturbance_slow_hours"])
        slow = self.slow_dist
        if not self.in_dip and not gone:
            a = 1.0 - math.exp(-((now - last_t) / 3600.0) / tau)
            slow += a * (x[2] - slow)
        self.state.update(t=float(now), x=x.tolist(), P=cov.tolist(), last_input=m.as_log(), dist_slow=slow)
        self._record_obs(now, m)
        return {"status": "ok", "power_kw": None if "heat" in gone else rnd(power),
                "power_source": source, **({"input_missing": gone} if gone else {}),
                "screed_measured": bool(return_ok), "room_measured": bool(room_ok or timed_out),
                "valve_return_corr_k": rnd(shift, 3) if return_ok and (switching or shift) else None,
                "airing": self.in_dip,
                **({"airing_fall": self._fall} if self._fall else {}),
                "innovation_room": rnd(innovation[0], 4) if innovation is not None and room_ok else None,
                "corr_screed_kw": rnd(p.cs * (x[1] - predicted[1]) / dt_all, 4) if settled else None,
                "corr_room_kw": rnd(p.cr * (x[0] - predicted[0]) / dt_all, 4) if settled else None,
                "corr_h": rnd(dt_all, 4)}

    @staticmethod
    def _above_model(room: float, expected: Optional[float]) -> bool:
        """The room is at least as warm as the model expects: whatever made it fall, no heat is missing
        (``two_node_airing_not_above_model``, under trial)."""
        return bool(config.TWO_NODE_AIRING_NOT_ABOVE_MODEL) and expected is not None and room >= expected

    def _room_usable(self, now: float, m: Measurement, last_room: Optional[float], expected: Optional[float] = None) -> bool:
        """Whether the room reading corrects the state (0.43.0).

        * Airing: the room fell by ``two_node_airing_drop_k`` within ``two_node_airing_window_min``
          (0.46.0; one hour before – the slow cooling after a sunny afternoon then counted; the floor
          heating and the loss to outside cannot lower the room that fast).  Until it is back within ``DIP_RECOVER_K`` of the
          value before, or for at most one hour (0.76.2; was three), the room is not used and the
          disturbance is kept, so the plan expects the room to come back instead of heating against
          the dip.  A loss still there after an hour is real heat: the observer then takes the measured
          room again (the disturbance keeps its value from before the dip).
          0.123.0 (``two_node_airing_own_trend``, under trial): what the room was already falling before the
          window (:func:`own_fall_k_per_h`) is taken off the fall first.  Logged also while switched off.
          ``two_node_airing_not_above_model`` (under trial): a fall that ends above ``expected``, the room the
          model carries on, is no airing: guests or cooking warmed the room first (31 Dec 2026: the room was held
          at 22.33 °C for over an hour while 22.5 to 22.7 °C were measured).  An airing under way ends there, too.
        * Template dropout: a single jump of ``RT_JUMP_K`` against the last reading is skipped
          once; if the next reading confirms it, it is used.
        """
        from . import data as tdd

        self._fall = None
        if m.room is None:
            return False
        drop_k = float(getattr(config, "TWO_NODE_AIRING_DROP_K", 0.0) or 0.0)
        dip = self.state.get("dip")
        if isinstance(dip, dict):
            ref, t0 = float(dip["ref"]), float(dip["t0"])
            timeout = now - t0 >= tdd.OBSERVER_DIP_MAX_STEPS * 600.0 - 90.0
            if m.room >= ref - tdd.DIP_RECOVER_K or timeout or drop_k <= 0 or self._above_model(m.room, expected):
                self.state["dip"] = None
                self.state["dip_ended"] = True
                LOGGER.info("Observer: airing over (room %.2f °C, before %.2f °C%s)", m.room, ref,
                            "; not back after an hour – measured room taken" if timeout else "")
                if timeout and drop_k > 0:
                    # 0.76.2: take the measured room as it is (below), without letting the step into
                    # the disturbance – the airing loss is not a lasting heat deficit
                    self.state["dip_timeout"] = True
                    return False
                return True
            return False
        if float(m.fireplace or 0.0) > FIRE_ON_SHARE:
            self.state["fire_t"] = float(now)
        fire_t = self.state.get("fire_t")
        after_fire = fire_t is not None and now - float(fire_t) <= AIRING_AFTER_FIRE_H * 3600.0
        if drop_k > 0 and not after_fire:
            # 0.80.0: not while a fire burns or within 2 h after it – the room then falls fast as the
            # fire's heat leaves (owner: 3 of 16 airing starts in 14 days came after a fire)
            window_s = tdd.window_steps() * 600.0 + 90.0          # one 10-min cycle late still counts
            recent = [o[1] for o in self.state["obs"] if 0.0 <= now - o[0] <= window_s]
            fall = max(recent) - m.room if recent else 0.0
            airing = bool(recent) and fall >= drop_k
            if airing:
                own = own_fall_k_per_h(self.state["obs"], now - window_s) * tdd.window_steps() / 6.0
                slow = fall - own < drop_k
                self._fall = {"fall_k": rnd(fall), "own_k": rnd(own), "slow": slow}
                airing = not (slow and config.TWO_NODE_AIRING_OWN_TREND)
            if airing and expected is not None and m.room >= expected:
                self._fall["above_model"] = True          # logged while switched off, too
                airing = not self._above_model(m.room, expected)
            if airing:
                self.state["dip"] = {"ref": float(max(recent)), "t0": float(now)}
                self.state["rt_skip"] = False
                LOGGER.info("Observer: airing detected (room %.2f °C, %.2f °C within %.0f min)", m.room,
                            max(recent), window_s / 60.0)
                return False
        if (last_room is not None and abs(m.room - last_room) >= tdd.RT_JUMP_K
                and not self.state.get("rt_skip")):
            self.state["rt_skip"] = True
            return False
        self.state["rt_skip"] = False
        return True

    def rebase(self, reason: str, dist_kw: float = 0.0) -> bool:
        """Forget the disturbance estimate (e.g. after a parameter change).

        The disturbance compensated the errors of the previous parameter set (or
        of the legacy observer it was imported from); with new parameters it
        starts again at ``dist_kw`` with a wide variance so it adapts quickly.
        0.78.2: ``dist_kw`` is the mean disturbance the fit replayed for the new set
        on the newest hours (0 if unknown).  Room and screed estimates are kept.
        """
        if not self.ready:
            return False
        x = list(self.state["x"])
        old = x[2]
        dist_kw = float(dist_kw) if dist_kw is not None and math.isfinite(dist_kw) else 0.0
        x[2] = dist_kw
        cov = np.array(self.state["P"], dtype=float)
        cov[2, :] = 0.0
        cov[:, 2] = 0.0
        cov[2, 2] = 0.3 ** 2
        self.state.update(x=x, P=cov.tolist(), dist_slow=dist_kw, settle_t=self.state.get("t"),
                          rebased={"reason": reason, "old_dist_kw": rnd(old, 3), "start_kw": rnd(dist_kw, 3)})
        LOGGER.info("Observer: disturbance reset from %+.2f kW to %+.2f kW (%s)", old, dist_kw, reason)
        return True

    def new_sensor(self, m: Measurement, p: tn.TwoNodeParams, which: str) -> bool:
        """Another sensor for the ``room`` or the ``return`` (0.108.2): its reading holds from now on.

        Before, a sensor that reads 0.5 K more was heat from nowhere, and the lasting part was wrong for days.
        Now the difference of the two readings moves the room or the screed, and the disturbance takes over what
        this difference means for the model's heat (floor to room, loss) – the house needs the same as before.
        Only the part of the moment: the lasting part follows, so a sensor that is warmer for an hour (sun)
        leaves nothing behind.  False while the new sensor has no value (the caller tries again)."""
        new = m.room if which == "room" else m.inlet
        if not self.ready or new is None:
            return False
        room, screed, dist = (float(v) for v in self.state["x"])
        inp = dict(self.state.get("last_input") or {})
        cov = np.array(self.state["P"], dtype=float)
        if which == "room":
            last = num(inp.get("room"))                       # an airing goes on with the new sensor
            d = float(new) - (room if last is None else last)
            room, dist = room + d, dist + d * (1.0 / p.r + p.u)
            inp["room"] = rnd(new)
            dip = self.state.get("dip")
            self.state.update(obs=[[t, v + d] for t, v in self.state["obs"]], pending=[], last_input=inp,
                              dip=dict(dip, ref=float(dip["ref"]) + d) if isinstance(dip, dict) else dip)
        elif m.heating_floor:                                 # only then the return measures the screed
            d = float(new) - _return_shift(m) + p.s0 - screed
            screed, dist = screed + d, dist - d / p.r
        cov[2, :], cov[:, 2] = 0.0, 0.0
        cov[2, 2] = NEW_SENSOR_DIST_KW ** 2
        self.state.update(x=[room, screed, float(np.clip(dist, -3.0, 3.0))], P=cov.tolist(),
                          settle_t=self.state.get("t"))
        LOGGER.info("Observer: another %s sensor – its reading holds from now on (room %.2f °C, screed %.2f °C, "
                    "disturbance %+.2f kW)", which, room, screed, dist)
        return True

    def transfer(self, old: tn.TwoNodeParams, new: tn.TwoNodeParams, reason: str) -> bool:
        """Carry the disturbance over to a new parameter set (0.99.0, ``two_node_disturbance_keep``);
        since 0.108.1 only where :meth:`replay` has too little log.

        :meth:`rebase` threw it away at every change, also when only the learned fire heat moved from
        2.240 to 2.239 kW (28 times in 14 days on the owner's log).  Keeping the number is wrong too:
        it is what the *old* set leaves unexplained, so it takes over the difference of the two sets.
        The screed moves with ``s0``, because it is read from the return as return + s0.

        0.108.1: only the *lasting* difference (loss, screed to room, s0, base load, wind).  A new heat of
        the fire or the sun counts only while it burns or shines: learned at 0.87 of a fire it had put
        −0.58 kW into the slow part, and the plan expected that loss for the whole day (11 kWh)."""
        if not self.ready:
            return False
        room, screed, dist = (float(v) for v in self.state["x"])
        inp = self._relearned_fire(self.state.get("last_input") or {})
        ta = num(inp.get("outdoor"))
        ta = 5.0 if ta is None else ta

        def lasting(p: tn.TwoNodeParams, ts: float) -> float:
            q = (ts - room) / p.r - p.u * (room - ta) + p.q0
            if num(inp.get("wind")) is not None:
                q += float(tn.wind_gain(p, num(inp.get("wind")), room, ta))
            return q

        moved = screed + new.s0 - old.s0
        diff = lasting(old, screed) - lasting(new, moved)
        kept = float(np.clip(dist + diff, -3.0, 3.0))
        slow = float(np.clip(self.slow_dist + diff, -3.0, 3.0))
        self.state.update(x=[room, moved, kept], dist_slow=slow, last_input=inp)
        if max(abs(diff), abs(new.gfp - old.gfp), abs(new.gpv - old.gpv)) > 0.05:
            # a real change: the corrections after it are not logged
            self.state["settle_t"] = self.state.get("t")
        LOGGER.info("Observer: disturbance carried over from %+.2f kW to %+.2f kW (%s)", dist, kept, reason)
        return True

    @staticmethod
    def _relearned_fire(meas: Dict[str, Any]) -> Dict[str, Any]:
        """A logged measurement with the fire's heat share of today's t0 (the heat and t0 are learned together)."""
        from . import fireplace
        temp = num(meas.get("fire_temp"))
        if temp is None or not fireplace.configured():
            return dict(meas)
        return dict(meas, fireplace=rnd(float(fireplace.share(temp, fireplace.t0_of())), 3))

    def replay(self, rows: List[Dict[str, Any]], old: tn.TwoNodeParams, new: tn.TwoNodeParams,
               reason: str, sets: Sequence[Tuple[float, tn.TwoNodeParams]] = ()) -> Optional[float]:
        """The disturbance the new set would have now, had it been in charge all along (0.108.1).

        ``rows``: the logged cycles of the last ``REPLAY_H`` hours (``planeval.read_rows``).  A second
        filter starts from the oldest row's state (:meth:`transfer`) and runs through the same
        measurements and heat with the new set.  So it does not matter whether the change comes while
        the floor heats, a fire burns or the sun shines.  ``sets`` (0.108.2): (time, set) of the changes
        before, because after two changes the oldest row's state is not that of ``old``.

        0.109.0: the filter is slow by design (its error is about 0.035 kW), so after 72 h still 55 % of the
        first row's disturbance was left: owner's log 23.12.2026, +0.26 kW instead of +0.03 kW.  Now the rows
        reach back 14 days, and from ``REPLAY_FREE_H`` on the filter starts at least ``REPLAY_START_KW`` unsure
        (a start 0.4 kW off: 0.01 kW left; with 72 h the wider start only made the result noisy).

        Returns the hours replayed, None without enough log (the caller then uses :meth:`transfer`)."""
        t_now = num(self.state.get("t"))
        if not self.ready or t_now is None:
            return None
        rows = [r for r in rows if r["_t"] <= t_now + 1.0 and num((r.get("meas") or {}).get("room")) is not None
                and all(num((r.get("state") or {}).get(k)) is not None for k in ("room", "screed", "dist_kw"))]
        if len(rows) < 2 or rows[-1]["_t"] - rows[0]["_t"] < REPLAY_MIN_H * 3600.0 or t_now - rows[-1]["_t"] > 1800.0:
            return None
        # 0.108.2: hours with another source of the sun (PV sensor or estimate) are in another unit
        # (0.141.0: the sun behind snow on the modules is in the unit of the PV sensor)
        source = [num((r.get("meas") or {}).get("sun_est_kw")) is not None and not r.get("snow_pv") for r in rows]
        other = [i for i, s in enumerate(source) if s != source[-1]]
        if other:
            rows = rows[other[-1] + 1:]
            if len(rows) < 2 or rows[-1]["_t"] - rows[0]["_t"] < REPLAY_MIN_H * 3600.0:
                return None
        while (rows[0].get("observer") or {}).get("airing") and len(rows) > 2:      # a dip's start is not logged
            rows.pop(0)
        first = rows[0]
        st = first["state"]
        last = old                                   # (not logged: before the first change that is)

        def in_charge(t: float) -> tn.TwoNodeParams:
            return next((p for since, p in reversed(sets) if since <= t + 1.0), sets[0][1] if sets else last)

        old = in_charge(first["_t"])
        # as sure of the disturbance as the filter was then: after a restart it still learned fast
        cov = np.array(self.state["P"], dtype=float)
        sd = num(st.get("sd_dist"))
        if t_now - first["_t"] >= REPLAY_FREE_H * 3600.0:
            sd = max(sd or math.sqrt(max(0.0, cov[2, 2])), REPLAY_START_KW)
        if sd is not None and sd > 0 and cov[2, 2] > 0:
            scale = np.diag([1.0, 1.0, sd / math.sqrt(cov[2, 2])])
            cov = scale @ cov @ scale
        slow = num(st.get("dist_slow_kw"))
        sim = Observer()
        sim.profile = self.profile
        sim.state.update(t=first["_t"], x=[float(st["room"]), float(st["screed"]), float(st["dist_kw"])],
                         P=cov.tolist(), last_input=first["meas"],
                         dist_slow=float(slow if slow is not None else st["dist_kw"]))
        known = {f.name for f in fields(Measurement)}
        quiet, LOGGER.disabled = LOGGER.disabled, True       # airings and restarts of days ago are no news
        try:
            sim.transfer(old, new, reason)
            valve = num(first["meas"].get("valve")) or 0.0
            for r in rows[1:]:
                meas = self._relearned_fire(r["meas"])
                m = Measurement(**{"flow_lpm": new.flow_lpm, **{k: v for k, v in meas.items() if k in known}})
                kw = num((r.get("observer") or {}).get("power_kw"))      # logged without the valve's share
                sim.observe(r["_t"], m, new, kw + in_charge(r["_t"]).kv * valve if kw is not None else None)
                valve = m.valve or 0.0
        finally:
            LOGGER.disabled = quiet
        x, was = sim.state["x"], float(self.state["x"][2])
        self.state.update(x=[float(self.state["x"][0]), float(x[1]), float(x[2])], P=sim.state["P"],
                          dist_slow=sim.slow_dist, last_input=sim.state["last_input"],
                          outdoor_lag=sim.state["outdoor_lag"])
        if abs(float(x[2]) - was) > 0.05:          # a real change: the corrections after it are not logged
            self.state["settle_t"] = t_now
        hours = (rows[-1]["_t"] - first["_t"]) / 3600.0
        LOGGER.info("Observer: disturbance recomputed over %.0f h with the new set: %+.2f kW to %+.2f kW, "
                    "lasting part %+.2f kW (%s)", hours, was, float(x[2]), sim.slow_dist, reason)
        return hours

    def dist_sd(self) -> Optional[float]:
        return math.sqrt(max(0.0, self.state["P"][2][2])) if self.state.get("P") else None

    def screed_sd(self) -> Optional[float]:
        cov = self.state.get("P")
        return math.sqrt(max(0.0, cov[1][1])) if cov else None

    # -- prediction tracking -------------------------------------------------
    def _record_obs(self, now: float, m: Measurement) -> None:
        if m.room is not None:
            obs = self.state["obs"] = [o for o in self.state["obs"] if o[0] <= now]      # the clock was set back
            if not obs or now > obs[-1][0]:
                obs.append([float(now), float(m.room)])
        cutoff = now - OBS_KEEP_S
        self.state["obs"] = [o for o in self.state["obs"] if o[0] >= cutoff]

    def _interp(self, ts: float) -> Optional[float]:
        obs = self.state["obs"]
        for a, b in zip(obs, obs[1:]):
            if a[0] <= ts <= b[0]:
                if b[0] - a[0] > MAX_OBS_GAP_S:
                    return None
                f = (ts - a[0]) / (b[0] - a[0]) if b[0] > a[0] else 1.0
                return a[1] + f * (b[1] - a[1])
        return None

    def add_prediction(self, now: float, outlet: float, leads: Dict[str, float]) -> None:
        self.state["pending"].append({"ts": float(now), "outlet": rnd(outlet, 2),
                                      "pred": {k: rnd(v, 4) for k, v in leads.items()},
                                      "open": list(leads)})
        self.state["pending"] = self.state["pending"][-80:]

    def resolve(self, now: float) -> List[Dict[str, Any]]:
        rows, keep = [], []
        for pend in self.state["pending"]:
            still = []
            for lead in pend["open"]:
                due = pend["ts"] + float(lead) * 3600.0
                if now < due:
                    still.append(lead)
                    continue
                actual = self._interp(due)
                if actual is None and now - due <= MAX_OBS_GAP_S:
                    still.append(lead)
                    continue
                pred = num(pend["pred"].get(lead))
                err = actual - pred if actual is not None and pred is not None else None
                rows.append({"type": "resolved", "ts": iso(due), "made_ts": iso(pend["ts"]),
                             "lead_h": float(lead), "outlet": pend.get("outlet"), "actual": rnd(actual),
                             "p3b": pred, "e_p3b": rnd(err, 4)})
                if err is not None:
                    self.state["stats"].append([due, float(lead), err])
            if still:
                pend["open"] = still
                keep.append(pend)
        self.state["pending"] = keep[-80:]
        cutoff = now - STATS_KEEP_S
        self.state["stats"] = [s for s in self.state["stats"] if s[0] >= cutoff]
        return rows

    def accuracy(self) -> Dict[str, Any]:
        out: Dict[str, Any] = {}
        for lead in LEADS_H:
            errs = [abs(s[2]) for s in self.state["stats"] if s[1] == lead and s[2] is not None]
            out[f"mae_{lead:g}h"] = rnd(float(np.mean(errs)), 4) if errs else None
            out[f"n_{lead:g}h"] = len(errs)
        return out
