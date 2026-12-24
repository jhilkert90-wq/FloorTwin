"""Two-node (room + screed) grey-box model "P3b".

Energy balance in kW / kWh / K::

    Cs * dTs/dt = P - (Ts - Tr) / R
    Cr * dTr/dt = (Ts - Tr) / R - U * (Tr - Ta) + gains

    gains = (gpv + dpv * afternoon) * PV_kW * (1 - bl * sun_protection) + gfp * fireplace + q0 + qd

``afternoon`` (0.43.0) is 1 after solar noon (``location.solar_noon_utc_h()``, 0.79.0): windows facing east and west
do not turn the same PV power into the same room heat.

``P`` is the heat delivered into the floor loop.  The state observer uses the
measured thermal power; planning uses the heating circuit:
``P = eta * m_cp * max(0, outlet - Ts)`` (capped at ``p_max``) while the heat
pump heats.  ``Ts`` is the effective screed temperature; while the loop
circulates the return temperature is ``Ts - s0``.

The model was identified on 1 Oct - 30 Nov 2026 data (fit on October to
10 Nov, validated 10-30 Nov).  It is about seven times slower than the legacy
trajectory model and matches the measured response: +2 K supply raises the
room by +0.2 K only after ~8 h.  Defaults = output of
scripts/fit_two_node_from_csv.py on that data.

Everything here is pure (no Home Assistant / config access in the maths) and
works with scalars and numpy arrays (time on the last axis), so the CSV fit
script, the live observer and the shadow controllers share one implementation.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, replace
from typing import Any, Dict, Optional, Tuple

import numpy as np

from . import location

STEP_H = 10.0 / 60.0
# Solar noon before 0.79.0 (Central Europe); now location.solar_noon_utc_h() from HA's longitude,
# with this value as the fallback.
SOLAR_NOON_UTC_H = 11.5
# Specific heat of water [kJ/(kg K)] / 60 s -> kW per (l/min * K)
_KW_PER_LPM_K = 4.186 / 60.0
# 0.80.0: volumetric heat of the heat carrier relative to water (propylene glycol mixtures at ~30 °C)
HEAT_CARRIER_FACTOR = {"water": 1.0, "glycol_25": 0.96, "glycol_35": 0.93}


def kj_per_l_k() -> float:
    """Heat per litre and K of the heating water [kJ/(l·K)] (option ``heat_carrier``)."""
    from . import config
    return 4.186 * HEAT_CARRIER_FACTOR.get(str(getattr(config, "HEAT_CARRIER", "water") or "water"), 1.0)


def floor_min_spread_k() -> float:
    """Supply − return needed before the return counts as a screed measurement (option, ≥ 0.3 K)."""
    from . import config
    return max(0.3, float(getattr(config, "FLOOR_MIN_SPREAD_K", 1.0) or 1.0))


@dataclass(frozen=True)
class TwoNodeParams:
    """Physical parameters of the two-node model."""

    # defaults = config.DEFAULTS (fit 2026-10-01..12-01, fireplace BT53 >= 55 °C)
    cr: float = 28.7465      # room / building capacity [kWh/K]
    cs: float = 6.0639       # screed capacity [kWh/K]
    r: float = 0.7862        # screed -> room resistance [K/kW]
    u: float = 0.1278        # heat loss to outside [kW/K]
    gpv: float = 1.0263      # room heat per kW PV [kW/kW]
    bl: float = 0.3765       # share of PV heat removed by sun protection
    gfp: float = 4.4685      # fireplace heat into the room [kW]
    q0: float = -0.1322      # internal gains [kW]
    s0: float = -0.41        # return -> screed offset for the observer (observer consistency) [K]
    eta: float = 1.0        # loop effectiveness (Kw = eta * m_cp)
    kv: float = 0.0         # heat taken from the floor loop while a return valve is open [kW] (0.42.0)
    dpv: float = 0.0        # extra room heat per kW PV after solar noon [kW/kW] (0.43.0)
    uw: float = 0.0         # extra heat loss per K indoor-outdoor and m/s wind [kW/(K·m/s)] (0.76.0)
    lag_h: float = 0.0      # time constant of the walls: the loss follows the outdoor temperature this late [h] (0.111.0)
    sun_ref: float = 0.0    # solar.season() the gpv stands for; 0 = gpv is the same all year (0.105.0)
    flow_lpm: float = 13.2  # heating circuit flow [l/min]
    p_max: float = 8.0      # maximum heat pump output [kW]

    @property
    def m_cp(self) -> float:
        return max(0.0, self.flow_lpm) * kj_per_l_k() / 60.0

    @property
    def kw(self) -> float:
        """Water -> screed conductance [kW/K]."""
        return self.eta * self.m_cp

    def with_flow(self, flow_lpm: Optional[float]) -> "TwoNodeParams":
        try:
            flow = float(flow_lpm)
        except (TypeError, ValueError):
            return self
        if not np.isfinite(flow) or flow <= 0.5:
            return self
        return replace(self, flow_lpm=flow)

    def valid(self) -> bool:
        return all(
            np.isfinite(v) for v in asdict(self).values()
        ) and min(self.cr, self.cs, self.r, self.u) > 0

    def as_dict(self) -> Dict[str, float]:
        return {k: float(v) for k, v in asdict(self).items() if k not in ("sun_ref", "lag_h") or v}

    def with_sun_ref(self, ref: float) -> "TwoNodeParams":
        """The same sun heat with ``gpv`` and ``dpv`` standing for another season (0.105.0)."""
        if ref == self.sun_ref:
            return self
        f = ref / self.sun_ref if ref > 0 and self.sun_ref > 0 else 1.0
        return replace(self, gpv=self.gpv * f, dpv=self.dpv * f, sun_ref=ref)


# ---------------------------------------------------------------------------
# Building blocks
# ---------------------------------------------------------------------------
def gains_kw(
    p: TwoNodeParams,
    pv_kw: Any = 0.0,
    sun_protection: Any = 0.0,
    fireplace: Any = 0.0,
    disturbance_kw: Any = 0.0,
    afternoon_share: Any = 0.0,
    season: Any = 1.0,
) -> Any:
    """Non-HVAC heat into the room [kW].  ``afternoon_share``: 1 after solar noon (see
    :func:`afternoon`), so the PV gain is ``gpv + dpv``.  ``season``: ``solar.season`` at the same
    times (0.105.0), used only by a set with ``sun_ref``."""
    pv = np.asarray(pv_kw, dtype=float)
    if p.sun_ref > 0.0:
        pv = pv * np.asarray(season, dtype=float) / p.sun_ref
    return (
        (p.gpv + p.dpv * np.asarray(afternoon_share, dtype=float)) * pv
        * (1.0 - p.bl * np.asarray(sun_protection, dtype=float))
        + p.gfp * np.asarray(fireplace, dtype=float)
        + p.q0
        + np.asarray(disturbance_kw, dtype=float)
    )


def afternoon(epoch_s: Any) -> Any:
    """1.0 after solar noon, 0.0 before (UTC epoch seconds, scalar or array)."""
    hours = (np.asarray(epoch_s, dtype=float) / 3600.0) % 24.0
    return (hours >= location.solar_noon_utc_h()).astype(float)     # 0.79.0: HA longitude


def wind_gain(p: TwoNodeParams, wind_ms: Any, room: Any, outdoor: Any) -> Any:
    """Room heat [kW, ≤ 0] the wind takes on top of ``u`` (0.76.0): ``−uw · wind · (room − outdoor)``.

    Infiltration and the outer surfaces lose more with wind; the owner's sensor data (Oct–Nov 2026)
    gave about +0.08 kW per m/s at a typical 18 K.  Missing wind (NaN) counts as calm."""
    w = np.nan_to_num(np.asarray(wind_ms, dtype=float), nan=0.0)
    return -p.uw * np.maximum(0.0, w) * (np.asarray(room, dtype=float) - np.asarray(outdoor, dtype=float))


def lagged(values: Any, lag_h: float, start: Optional[float] = None, dt_h: Any = STEP_H) -> np.ndarray:
    """The outdoor temperature as the walls pass it on (0.111.0): first order with the time constant ``lag_h``.

    ``values[k]`` holds during step ``k`` of ``dt_h`` hours (scalar or per step); the result is the value at its
    end.  A missing value (NaN) keeps the state.  ``start`` None: the first known value."""
    x = np.asarray(values, dtype=float)
    if lag_h <= 0.0:
        return x.copy()
    share = 1.0 - np.exp(-np.broadcast_to(np.asarray(dt_h, dtype=float), x.shape) / float(lag_h))
    y = float("nan") if start is None else float(start)
    out = np.empty(x.shape)
    for k, (v, a) in enumerate(zip(x.tolist(), share.tolist())):
        if v == v:                                    # not NaN
            y = y + a * (v - y) if y == y else v
        out[k] = y
    return out


def lag_gain(p: TwoNodeParams, outdoor_lagged: Any, outdoor: Any) -> Any:
    """Room heat [kW] that turns the loss ``u · (room − outdoor)`` into ``u · (room − lagged outdoor)`` (0.111.0).

    As a gain, so everything that needs the real outdoor temperature (COP, defrost, compressor limits) keeps it."""
    return p.u * (np.asarray(outdoor_lagged, dtype=float) - np.asarray(outdoor, dtype=float))


def planned_power(p: TwoNodeParams, outlet: Any, ts: Any, heating: Any = 1.0) -> Any:
    """Heat into the floor loop for a supply setpoint (planning model)."""
    power = p.kw * np.maximum(0.0, np.asarray(outlet, dtype=float) - ts)
    return np.minimum(power, p.p_max) * np.asarray(heating, dtype=float)


def step(
    p: TwoNodeParams, tr: Any, ts: Any, ta: Any, gain: Any, power: Any,
    dt_h: float = STEP_H,
) -> Tuple[Any, Any]:
    """One explicit Euler step (stable: fastest time constant ~2 h >> 10 min)."""
    q = (ts - tr) / p.r
    ts_new = ts + dt_h * (power - q) / p.cs
    tr_new = tr + dt_h * (q - p.u * (tr - ta) + gain) / p.cr
    return tr_new, ts_new


def simulate(
    p: TwoNodeParams,
    tr0: Any,
    ts0: Any,
    ta: Any,
    gain: Any,
    outlet: Any = None,
    power: Any = None,
    heating: Any = 1.0,
    dt_h: float = STEP_H,
    valve: Any = None,
    wind: Any = None,
) -> Tuple[np.ndarray, np.ndarray]:
    """Simulate room and screed; arrays have time on the last axis.

    ``wind`` (0.79.0): wind speed per step [m/s]; its loss (:func:`wind_gain`) is taken at the
    simulated room temperature (before, callers passed it at the measured room).

    ``valve`` (0.42.0): open share of the return valves per step; ``kv · valve`` leaves the screed
    (a basement circuit takes it from the floor loop).

    Either ``power`` (measured heat into the loop) or ``outlet`` (supply
    setpoint, planning model) drives the screed.  Returns the temperatures
    *after* each step.
    """
    ta = np.asarray(ta, dtype=float)
    gain = np.broadcast_to(np.asarray(gain, dtype=float), ta.shape)
    n = ta.shape[-1]
    if power is not None:
        power = np.broadcast_to(np.asarray(power, dtype=float), ta.shape)
    else:
        outlet = np.broadcast_to(np.asarray(outlet, dtype=float), ta.shape)
        heating = np.broadcast_to(np.asarray(heating, dtype=float), ta.shape)
    sink = (None if valve is None or p.kv == 0.0
            else p.kv * np.broadcast_to(np.asarray(valve, dtype=float), ta.shape))
    wind_a = (None if wind is None or not p.uw
              else np.broadcast_to(np.nan_to_num(np.asarray(wind, dtype=float), nan=0.0), ta.shape))
    tr = np.asarray(tr0, dtype=float).copy()
    ts = np.asarray(ts0, dtype=float).copy()
    out_r = np.empty(ta.shape)
    out_s = np.empty(ta.shape)
    for k in range(n):
        pk = (
            power[..., k] if power is not None
            else planned_power(p, outlet[..., k], ts, heating[..., k])
        )
        if sink is not None:
            pk = pk - sink[..., k]
        g = gain[..., k]
        if wind_a is not None:
            g = g + wind_gain(p, wind_a[..., k], tr, ta[..., k])
        tr, ts = step(p, tr, ts, ta[..., k], g, pk, dt_h)
        out_r[..., k] = tr
        out_s[..., k] = ts
    return out_r, out_s


# ---------------------------------------------------------------------------
# Steady state
# ---------------------------------------------------------------------------
def steady_state(
    p: TwoNodeParams, target: float, ta: float, gain: float, sink: float = 0.0
) -> Dict[str, float]:
    """Screed temperature, loop power and supply that hold ``target``.

    ``sink`` [kW] (0.92.3): heat the return valves take from the floor loop (``kv · valve``).  The
    loop must deliver it on top, but it never reaches the room, so the screed stays where the
    room's heat flow puts it."""
    power = p.u * (target - ta) - gain + float(sink)
    ts = target + (power - float(sink)) * p.r
    outlet = ts + max(0.0, power) / p.kw if p.kw > 0 else float("nan")
    return {"power_kw": power, "slab": ts, "outlet": outlet}


def step_response(
    p: TwoNodeParams, d_outlet: float, ta: float = 0.0, tr0: float = 22.2,
    hours: float = 24.0,
) -> np.ndarray:
    """Room temperature change after a supply step from steady state."""
    ss = steady_state(p, tr0, ta, p.q0)
    n = int(round(hours / STEP_H))
    ta_arr = np.full(n, ta)
    base, _ = simulate(p, tr0, ss["slab"], ta_arr, p.q0, outlet=ss["outlet"])
    moved, _ = simulate(p, tr0, ss["slab"], ta_arr, p.q0, outlet=ss["outlet"] + d_outlet)
    return moved - base


def hourly_to_steps(values_hourly: Any, n_steps: int, step_h: float = STEP_H) -> np.ndarray:
    """Interpolate an hourly series (index 0 = now) onto the simulation grid.

    Step ``k`` describes the interval ending at ``(k + 1) * step_h``; values
    beyond the last hour are held.
    """
    vals = np.asarray(values_hourly, dtype=float)
    if vals.size == 0:
        return np.zeros(n_steps)
    if vals.size == 1:
        return np.full(n_steps, float(vals[0]))
    t = (np.arange(n_steps) + 0.5) * step_h
    return np.interp(t, np.arange(vals.size), vals)
