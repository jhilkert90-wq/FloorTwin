"""Room-by-room hydraulic balancing of the floor-heating circuits (phase 1: pure core).

See ``plans/HYDRAULIC_BALANCING.md``.  Nothing here talks to Home Assistant or
writes files: the caller hands in a resampled frame and gets plain dicts back,
so the daily job, the dashboard and the tests share one implementation.

Physics (per circuit ``c`` in room ``r``)::

    Q_c   = c_p * q_c * (VL - RL_c)                 heat delivered (measured)
    K_c   = Q_c / (RL_c - T_r)                      floor -> room conductance
    1/G_c = 1/(c_p * q_c) + 1/K_c                   water side and floor side in series
    Q_c   = G_c * (VL - T_r)                        (used to predict a new flow)

Room response with a coupling ``g`` [W/m²K] to the mean of the modelled rooms::

    (H_r + g*A_r) * (T_r - T_r0) = Q_r - Q_r0 + g*A_r * (Tm - Tm0)

``H_r = Q_r0 / (T_r0 - Ta)`` is the room's loss.  The heat-pump controller
holds the mean of the regulated rooms, so the supply is solved for that mean
and the optimiser only moves the rooms *relative to each other*.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any, Dict, List, Optional, Tuple

import numpy as np
import pandas as pd
from .i18n import N_, num, t

CP_W = 4.186 / 60.0 * 1000.0          # W per (l/min * K), water


def cp_w() -> float:
    """W per (l/min · K) of the configured heat carrier (0.80.0, option ``heat_carrier``)."""
    from .model import kj_per_l_k
    return kj_per_l_k() / 60.0 * 1000.0
ROLES = ("regulate", "low_priority", "ignore", "passive")
FLOW_STEP = 0.05                       # flow meter resolution [l/min]

# Night trend criteria: slope of the room *relative to the mean of the rooms* [K/h]
TREND_FLAT = 0.02
TREND_STRONG = 0.05
MIN_COVERAGE = 0.6
LOW_PRIORITY_HEADROOM_K = 0.5          # low-priority rooms: warmer by up to this, if flow is left
FIRE_LOOKBACK_H = 3.0
# 0.49.0: goal of the balancing = weight of throttling a circuit below today's flow (relative,
# squared) against the room spread [K²]. Owner 2026-12-08: the exact balance throttled every
# circuit (12.75 → 10.1 l/min, supply +0.9 K) because the coldest rooms were already fully open –
# keep the circuits as open as possible instead.
GOALS = {"open": 1.0, "balanced": 0.3, "equal": 0.0}
DEFAULT_GOAL = "open"
# 0.51.0: ``equal`` is almost scale-free (the controller holds the mean via the supply, so only the
# flow ratios decide), so a second stage keeps the circuits as open as possible at the exact
# balance: weighted RMS room deviation at most this much above the stage-1 minimum [K].
EQUAL_RMS_TOL_K = 0.005


# ---------------------------------------------------------------------------
# Setup (edited in the dashboard, stored as JSON)
# ---------------------------------------------------------------------------
def _minute(text: Any) -> Optional[int]:
    """Minute of the day of "HH:MM", None when it is no time of day."""
    try:
        hour, minute = (int(x) for x in str(text).split(":"))
    except ValueError:
        return None
    return 60 * hour + minute if 0 <= hour <= 23 and 0 <= minute <= 59 else None


@dataclass
class Room:
    name: str
    entity: str = ""                    # room temperature sensor
    role: str = "regulate"              # regulate | low_priority | ignore | passive
    area_m2: float = 0.0
    target_offset_k: float = 0.0        # target = room target entity + offset
    weight: float = 1.0                 # low_priority: weight of "a bit warmer if flow is left"


@dataclass
class Circuit:
    name: str
    room: str
    distributor: str = ""
    return_entity: str = ""
    length_m: float = 0.0
    flow_lpm: float = 0.0               # current reading
    fully_open: bool = False            # ticked by the owner: cannot be raised
    min_flow_lpm: float = 0.3
    max_flow_lpm: float = 3.0


@dataclass
class Distributor:
    name: str
    supply_entity: str = ""


@dataclass
class Setup:
    rooms: List[Room] = field(default_factory=list)
    circuits: List[Circuit] = field(default_factory=list)
    distributors: List[Distributor] = field(default_factory=list)
    pump_speed_pct: Optional[float] = None       # current constant speed
    pump_speed_max_pct: Optional[float] = None   # last resort
    # Measured flow gain of the fully open circuits at the max speed (e.g. 1.10 = +10 %).
    # Without it the gain is estimated as max/now speed (turbulent circuits, flat pump curve).
    pump_flow_gain: Optional[float] = None
    night_start: str = "00:00"
    night_end: str = "06:00"

    @classmethod
    def from_dict(cls, d: Dict[str, Any]) -> "Setup":
        d = dict(d or {})
        return cls(rooms=[Room(**r) for r in d.pop("rooms", [])],
                   circuits=[Circuit(**c) for c in d.pop("circuits", [])],
                   distributors=[Distributor(**x) for x in d.pop("distributors", [])],
                   **{k: v for k, v in d.items() if k in cls.__dataclass_fields__})

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)

    def room(self, name: str) -> Optional[Room]:
        return next((r for r in self.rooms if r.name == name), None)

    def circuits_of(self, room: str) -> List[Circuit]:
        return [c for c in self.circuits if c.room == room]

    def night(self, day: pd.Timestamp) -> Tuple[pd.Timestamp, pd.Timestamp]:
        """Start and end of the night that ends on ``day`` (its local midnight).  A window over midnight begins the
        evening before (0.133.1: 22:00 to 06:00 never gave a valid night)."""
        start, end = _minute(self.night_start) or 0, _minute(self.night_end) or 0
        first = day if start < end else (day - pd.Timedelta(hours=12)).normalize()
        return first + pd.Timedelta(minutes=start), day + pd.Timedelta(minutes=end)

    def validate(self) -> List[str]:
        """Plausibility messages (shown on the dashboard, in its language); empty = fine."""
        msgs: List[str] = []
        names = [r.name for r in self.rooms]
        if len(set(names)) != len(names):
            msgs.append(t("Raumnamen sind nicht eindeutig."))
        for rows, text in ((self.circuits, N_("Die Namen der Heizkreise sind nicht eindeutig.")),
                           (self.distributors, N_("Die Namen der Verteiler sind nicht eindeutig."))):
            if len({x.name for x in rows}) != len(rows):               # 0.133.1
                msgs.append(t(text))
        if self.rooms and not any(r.role == "regulate" for r in self.rooms):
            msgs.append(t("Mindestens ein Raum braucht die Rolle „regeln“."))
        start, end = _minute(self.night_start), _minute(self.night_end)
        if start is None or end is None or start == end:
            msgs.append(t("Das Nachtfenster braucht zwei verschiedene Uhrzeiten, zum Beispiel 22:00 und 06:00."))
        dists = {d.name for d in self.distributors}
        for r in self.rooms:
            if r.role not in ROLES:
                msgs.append(t("Raum {name}: unbekannte Rolle {role}.", name=r.name, role=repr(r.role)))
            if r.role != "passive" and not self.circuits_of(r.name) and r.role != "ignore":
                msgs.append(t("Raum {name}: kein Heizkreis – Rolle 'passive' wählen.", name=r.name))
            if r.role in ("regulate", "low_priority") and not r.entity:
                msgs.append(t("Raum {name}: kein Temperaturfühler.", name=r.name))
        for c in self.circuits:
            if c.room not in names:
                msgs.append(t("Kreis {name}: Raum {room} gibt es nicht.", name=c.name, room=repr(c.room)))
            if not c.return_entity:
                msgs.append(t("Kreis {name}: kein Rücklauffühler.", name=c.name))
            if c.distributor not in dists:
                msgs.append(t("Kreis {name}: Verteiler {dist} gibt es nicht.", name=c.name, dist=repr(c.distributor)))
            if c.length_m <= 0 or c.flow_lpm <= 0:
                msgs.append(t("Kreis {name}: Länge und Durchfluss müssen > 0 sein.", name=c.name))
            room = self.room(c.room)
            if room and room.area_m2 > 0 and c.length_m > 0:
                pass  # length vs area is shown as information on the page, not as an error
        for d in self.distributors:
            if not d.supply_entity:
                msgs.append(t("Verteiler {name}: kein Vorlauffühler.", name=d.name))
        return msgs


# ---------------------------------------------------------------------------
# One night
# ---------------------------------------------------------------------------
def _slope(hours: np.ndarray, values: np.ndarray) -> Optional[float]:
    ok = np.isfinite(values)
    if ok.sum() < 4 or np.ptp(hours[ok]) < 0.5:
        return None
    return float(np.polyfit(hours[ok], values[ok], 1)[0])


def trend_label(slope: Optional[float]) -> str:
    if slope is None:
        return N_("unbekannt")
    if abs(slope) <= TREND_FLAT:
        return N_("waagrecht")
    return N_("fällt") if slope < 0 else N_("steigt")


def trend_weight(slope_last: Optional[float]) -> float:
    """Weight of a room-night: settled rooms count fully, still drifting ones less."""
    if slope_last is None:
        return 0.0
    s = abs(slope_last)
    return 1.0 if s <= TREND_FLAT else (0.5 if s <= TREND_STRONG else 0.25)


def night_record(frame: pd.DataFrame, setup: Setup, target: float) -> Dict[str, Any]:
    """Evaluate one night window.

    ``frame``: the night window only, regular time index (local time), one column per
    entity id of the setup plus ``outdoor`` (°C), ``pth_kw`` (heat pump thermal power),
    and optional booleans ``dhw``, ``fire`` (the fire column may start earlier than
    the window; the first ``FIRE_LOOKBACK_H`` hours before the window are then used).
    """
    out: Dict[str, Any] = {"valid": False, "reason": "", "rooms": {}, "circuits": {}}
    if frame is None or frame.empty:
        out["reason"] = N_("keine Daten")
        return out
    start = pd.Timestamp(frame.index[0])
    fire_before = False
    if "fire" in frame:
        fire_before = bool(frame["fire"].fillna(False).astype(bool).any())
    win = frame
    if "window" in frame:                                # caller marked the window
        win = frame[frame["window"].astype(bool)]
        start = pd.Timestamp(win.index[0]) if len(win) else start
    if fire_before:
        out["reason"] = N_("Kamin in der Nacht oder in den Stunden davor")
        return out

    needed = [c.return_entity for c in setup.circuits] + [d.supply_entity for d in setup.distributors]
    missing = [e for e in needed if e not in win]
    if missing:
        out["reason"] = t("fehlende Sensoren: {list}", list=", ".join(sorted(missing)[:5]))
        return out

    # Defrosts stay in: the floor loop keeps circulating and the energy balance needs them.
    ok = win[needed].notna().all(axis=1)
    if "dhw" in win:
        ok &= ~win["dhw"].fillna(False).astype(bool)
    coverage = float(ok.mean()) if len(ok) else 0.0
    out["coverage"] = round(coverage, 3)
    if coverage < MIN_COVERAGE:
        out["reason"] = t("nur {pct} % ruhige Messwerte (Warmwasser/Lücken)", pct=f"{100 * coverage:.0f}")
        return out
    v = win[ok]
    hours = ((v.index - start).total_seconds() / 3600.0).to_numpy()
    last = hours >= hours.max() - 2.0                     # last two hours of the window
    end = hours >= hours.max() - 1.0                      # last hour: the value used

    dist = {d.name: d.supply_entity for d in setup.distributors}
    vl_all = v[[d.supply_entity for d in setup.distributors]].mean(axis=1)
    q_sum = 0.0
    for c in setup.circuits:
        vl = v[dist.get(c.distributor, setup.distributors[0].supply_entity)]
        heat = cp_w() * c.flow_lpm * (vl - v[c.return_entity])
        out["circuits"][c.name] = {"heat_w": float(heat.mean()), "return": float(v[c.return_entity].mean())}
        q_sum += float(heat.mean())

    reg = [r for r in setup.rooms if r.role == "regulate" and r.entity in v and v[r.entity].notna().mean() > 0.5]
    rel_base = v[[r.entity for r in reg]].sub([target + r.target_offset_k for r in reg], axis=1).mean(axis=1) \
        if reg else pd.Series(0.0, index=v.index)
    for r in setup.rooms:
        if not r.entity or r.entity not in v or v[r.entity].notna().mean() < MIN_COVERAGE:
            continue
        tv = v[r.entity]
        rel = tv - (target + r.target_offset_k) - rel_base
        s_all, s_last = _slope(hours, rel.to_numpy()), _slope(hours[last], rel.to_numpy()[last])
        rec = {"temp": float(tv[end].mean()) if tv[end].notna().any() else float(tv.mean()), "temp_mean": float(tv.mean()),
               "slope": _slope(hours, tv.to_numpy()), "slope_rel": s_all, "slope_rel_last": s_last,
               "trend": trend_label(s_last), "weight": trend_weight(s_last)}
        cs = setup.circuits_of(r.name)
        if cs:
            rec["heat_w"] = float(sum(out["circuits"][c.name]["heat_w"] for c in cs))
        out["rooms"][r.name] = rec

    out.update(valid=True, supply=float(vl_all.mean()),
               outdoor=float(v["outdoor"].mean()) if "outdoor" in v else None,
               mean_slope=_slope(hours, rel_base.to_numpy() + target),
               heat_sum_w=q_sum)
    if "pth_kw" in v and v["pth_kw"].mean() > 0.2:
        out["energy_ratio"] = float(q_sum / (v["pth_kw"].mean() * 1000.0))
    return out


# ---------------------------------------------------------------------------
# Several nights of one revision
# ---------------------------------------------------------------------------
def summarize(nights: List[Dict[str, Any]], setup: Setup, target: float) -> Dict[str, Any]:
    """Weighted means over the valid nights, absolute bias and bias to the room mean."""
    valid = [n for n in nights if n.get("valid")]
    out: Dict[str, Any] = {"nights": len(valid), "rooms": {}, "circuits": {}}
    if not valid:
        return out
    for c in setup.circuits:
        vals = [n["circuits"][c.name] for n in valid if c.name in n["circuits"]]
        out["circuits"][c.name] = {k: float(np.mean([x[k] for x in vals])) for k in ("heat_w", "return")}
    for r in setup.rooms:
        recs = [n["rooms"][r.name] for n in valid if r.name in n["rooms"]]
        if not recs:
            continue
        w = np.array([x["weight"] for x in recs], float)
        temps = np.array([x["temp"] for x in recs], float)
        temp = float(np.average(temps, weights=w)) if w.sum() > 0 else float(temps.mean())
        room = {"temp": temp, "target": target + r.target_offset_k,
                "bias": temp - (target + r.target_offset_k), "weight_sum": float(w.sum()),
                "trend": max(set(x["trend"] for x in recs), key=[x["trend"] for x in recs].count)}
        cs = setup.circuits_of(r.name)
        if cs:
            room["heat_w"] = float(sum(out["circuits"][c.name]["heat_w"] for c in cs))
        out["rooms"][r.name] = room
    reg = [out["rooms"][r.name]["bias"] for r in setup.rooms
           if r.role == "regulate" and r.name in out["rooms"]]
    mean_bias = float(np.mean(reg)) if reg else 0.0
    out["mean_bias"] = mean_bias
    for room in out["rooms"].values():
        room["bias_rel"] = room["bias"] - mean_bias
    out["spread"] = float(np.ptp([out["rooms"][r.name]["bias"] for r in setup.rooms
                                  if r.role == "regulate" and r.name in out["rooms"]])) if reg else 0.0
    out["supply"] = float(np.mean([n["supply"] for n in valid]))
    outdoor = [n["outdoor"] for n in valid if n.get("outdoor") is not None]
    out["outdoor"] = float(np.mean(outdoor)) if outdoor else None
    ratios = [n["energy_ratio"] for n in valid if n.get("energy_ratio")]
    out["energy_ratio"] = float(np.mean(ratios)) if ratios else None
    return out


def with_room_temps(summary: Dict[str, Any], setup: Setup, temps: Dict[str, Dict[str, Any]]) -> Dict[str, Any]:
    """0.87.0: the summary with the rooms' temperatures taken from ``temps`` (daily means from the
    room models, :func:`floortwin.rooms.balance_temps`); bias, bias to the mean and spread anew.

    Only rooms the nights know (their heat is needed) are replaced; ``room_source`` says which."""
    out = dict(summary)
    out["rooms"] = {k: dict(v) for k, v in (summary.get("rooms") or {}).items()}
    src: Dict[str, str] = {}
    for name, room in out["rooms"].items():
        tv = temps.get(name)
        if tv and tv.get("temp") is not None:
            room["temp_nights"] = room["temp"]
            room["temp"] = float(tv["temp"])
            room["bias"] = room["temp"] - room["target"]
            src[name] = str(tv.get("source") or "day")
        else:
            src[name] = "nights"
    reg = [out["rooms"][r.name]["bias"] for r in setup.rooms if r.role == "regulate" and r.name in out["rooms"]]
    mean_bias = float(np.mean(reg)) if reg else 0.0
    out["mean_bias"] = mean_bias
    for room in out["rooms"].values():
        room["bias_rel"] = room["bias"] - mean_bias
    out["spread"] = float(np.ptp(reg)) if reg else 0.0
    out["room_source"] = src
    return out


# ---------------------------------------------------------------------------
# Room model and recommendation
# ---------------------------------------------------------------------------
class RoomModel:
    """Steady-state room temperatures for given circuit flows and supply (see module doc)."""

    def __init__(self, setup: Setup, summary: Dict[str, Any], coupling: float = 3.0):
        self.setup = setup
        self.g = float(coupling)
        self.vl0 = float(summary["supply"])
        ta = summary.get("outdoor")
        ta = float(ta) if ta is not None else 0.0
        self.rooms: List[str] = []
        self.t0, self.q0, self.h, self.area = {}, {}, {}, {}
        self.kc: Dict[str, float] = {}
        self.flow0 = {c.name: c.flow_lpm for c in setup.circuits}
        for r in setup.rooms:
            cs = setup.circuits_of(r.name)
            info = summary["rooms"].get(r.name)
            if not cs or not info or r.role == "passive":
                continue
            t0 = info["temp"]
            for c in cs:
                ci = summary["circuits"][c.name]
                dt = ci["return"] - t0
                self.kc[c.name] = ci["heat_w"] / dt if dt > 0.2 and ci["heat_w"] > 0 else float("nan")
            self.rooms.append(r.name)
            self.t0[r.name] = t0
            self.q0[r.name] = info["heat_w"]
            self.h[r.name] = max(1.0, info["heat_w"] / max(1.0, t0 - ta))
            self.area[r.name] = max(1.0, r.area_m2)
        # circuits with an implausible return (RL ≈ room): median conductance per metre
        per_m = [self.kc[c.name] / c.length_m for c in setup.circuits
                 if c.name in self.kc and np.isfinite(self.kc[c.name]) and c.length_m > 0]
        med = float(np.median(per_m)) if per_m else 0.5
        for c in setup.circuits:
            if c.name in self.kc and not np.isfinite(self.kc[c.name]):
                self.kc[c.name] = med * max(1.0, c.length_m)
        self.res = {r: self.q0[r] - self._gt(r, self.flow0) * (self.vl0 - self.t0[r]) for r in self.rooms}

    def _gt(self, room: str, flows: Dict[str, float]) -> float:
        return float(sum(1.0 / (1.0 / (cp_w() * max(1e-3, flows[c.name])) + 1.0 / self.kc[c.name])
                         for c in self.setup.circuits_of(room)))

    def temps(self, flows: Dict[str, float], supply: float) -> Dict[str, float]:
        t = dict(self.t0)
        tm0 = float(np.mean(list(self.t0.values())))
        for _ in range(200):
            tm = float(np.mean(list(t.values())))
            new = {}
            for r in self.rooms:
                gt, gc = self._gt(r, flows), self.g * self.area[r]
                new[r] = (gt * supply + self.res[r] - self.q0[r] + (self.h[r] + gc) * self.t0[r]
                          + gc * (tm - tm0)) / (gt + self.h[r] + gc)
            if max(abs(new[r] - t[r]) for r in self.rooms) < 1e-7:
                return new
            t = new
        return t

    def solve_supply(self, flows: Dict[str, float], rooms: List[str], mean: float) -> float:
        """Supply that keeps the mean of ``rooms`` (what the controller does)."""
        lo, hi = self.vl0 - 15.0, self.vl0 + 15.0
        f = lambda v: float(np.mean([self.temps(flows, v)[r] for r in rooms])) - mean  # noqa: E731
        for _ in range(60):
            mid = 0.5 * (lo + hi)
            if f(mid) > 0:
                hi = mid
            else:
                lo = mid
        return 0.5 * (lo + hi)


def _split(setup: Setup, room: str) -> Dict[str, float]:
    """How a room's total flow is shared by its circuits: by length; rooms with a fully
    open circuit keep today's shares (a length split could need more than "open")."""
    cs = setup.circuits_of(room)
    if any(c.fully_open for c in cs):
        tot = sum(c.flow_lpm for c in cs)
        return {c.name: c.flow_lpm / tot for c in cs}
    tot = sum(c.length_m for c in cs)
    return {c.name: c.length_m / tot for c in cs}


def apply_pressure(setup: Setup, settings: Dict[str, float], eps: Optional[Dict[str, float]],
                   q0: float) -> Dict[str, float]:
    """Actual flows for valve ``settings`` (flows read at today's total ``q0``) when the distributor
    pressure falls with the total flow (0.50.0): every circuit of distributor d changes by
    ``eps[d]`` × the relative change of the total (eps ≤ 0, learned from the readings, see
    :func:`floortwin.balance_job.learn_pressure`).  Linear, solved for the total:
    Q = (X − A·Q0) / (1 − A) with X = Σ settings, A = Σ eps_d·x_c / Q0.  eps all 0 → identity."""
    if not eps or q0 <= 0 or not any(float(v or 0.0) for v in eps.values()):
        return dict(settings)
    dist = {c.name: c.distributor for c in setup.circuits}
    e = {c: float(eps.get(dist.get(c, ""), 0.0) or 0.0) for c in settings}
    x_sum = float(sum(settings.values()))
    a = sum(e[c] * q for c, q in settings.items()) / q0
    total = (x_sum - a * q0) / (1.0 - a)
    rel = (total - q0) / q0
    return {c: q * (1.0 + e[c] * rel) for c, q in settings.items()}


def _today_split(setup: Setup, room: str) -> Dict[str, float]:
    """Today's shares of a room's circuits (0.49.0: no circuit of a room throttled for another)."""
    cs = setup.circuits_of(room)
    tot = sum(c.flow_lpm for c in cs)
    if tot <= 0:
        return _split(setup, room)
    return {c.name: c.flow_lpm / tot for c in cs}


def _round(v: float) -> float:
    return round(round(v / FLOW_STEP) * FLOW_STEP, 2)


def optimise(setup: Setup, summary: Dict[str, Any], *, coupling: float = 3.0,
             speed_factor: float = 1.0, caps: bool = True, goal: str = DEFAULT_GOAL,
             pressure: Optional[Dict[str, float]] = None, as_open: bool = True) -> Dict[str, Any]:
    """Flows that make the rooms equal relative to their targets (full step, unrounded).

    ``goal`` (0.49.0, :data:`GOALS`): ``equal`` balances exactly (every room on the mean, even if
    all other circuits must be throttled for a fully open cold one); since 0.51.0 in two stages:
    the minimal spread first, then, within :data:`EQUAL_RMS_TOL_K` of it, the flows that throttle
    least (the spread hardly depends on the level of the flows, the supply makes up for it;
    ``as_open=False`` stops after the first stage); ``balanced`` and ``open``
    weigh throttling a circuit below today's flow against the spread – ``open`` keeps the circuits
    as open as possible and accepts a remaining spread.  Throttling does not give the other
    circuits more water (constant Δp, see below), so there is no cap on the total; a low-priority
    room is never opened beyond today's flow (its wish only keeps it from being throttled).  With
    ``equal`` a room's flow is shared by length, otherwise by today's shares (no throttling of one
    circuit of a room for another).

    ``pressure`` (0.50.0): per distributor the learned share by which its circuits lose flow when
    the total rises (:func:`apply_pressure`); the variables stay the valve settings (what the
    meters show at today's total), the rooms see the actual flows.  Returned as ``flows``
    (settings) and ``actual``.

    ``speed_factor`` scales all flows, caps and the total.  NIBE VVM 500 GP1 runs on the flat
    part of its curve here (0.21 l/s of 0.7; IHB DE 2321-1 p. 33), so the distributor acts
    like a constant pressure source: Δp ∝ speed², a turbulent (fully open, ≥ 1.2 l/min)
    circuit gains ∝ speed, a laminar low-flow circuit up to ∝ speed² – the latter are free
    variables here and are throttled back by the optimiser anyway.
    """
    from scipy.optimize import minimize

    model = RoomModel(setup, summary, coupling)
    rooms = {r.name: r for r in setup.rooms}
    free = [r.name for r in setup.rooms if r.name in model.rooms and r.role in ("regulate", "low_priority")]
    fixed = {c.name: c.flow_lpm * speed_factor for c in setup.circuits if c.room not in free}
    reg = [r.name for r in setup.rooms if r.role == "regulate" and r.name in model.rooms]
    target = {r: summary["rooms"][r]["target"] for r in model.rooms}
    mean_now = float(np.mean([model.t0[r] - target[r] for r in reg]))
    lam = float(GOALS.get(goal, GOALS[DEFAULT_GOAL]))
    shares = {r: (_split(setup, r) if goal == "equal" else _today_split(setup, r)) for r in free}

    def flows_of(x):
        q = dict(fixed)
        for i, r in enumerate(free):
            for c, s in shares[r].items():
                q[c] = x[i] * s
        return q

    bounds = []
    for r in free:
        lo = max(c.min_flow_lpm / shares[r][c.name] for c in setup.circuits_of(r))
        hi = min((c.flow_lpm * speed_factor if ((caps and c.fully_open) or rooms[r].role == "low_priority")
                  else c.max_flow_lpm * speed_factor) / shares[r][c.name] for c in setup.circuits_of(r))
        bounds.append((lo, max(lo, hi)))
    x0 = [min(max(sum(c.flow_lpm for c in setup.circuits_of(r)) * speed_factor, b[0]), b[1])
          for r, b in zip(free, bounds)]
    q_ref = {c.name: c.flow_lpm * speed_factor for c in setup.circuits}
    q0 = float(sum(q_ref.values()))

    def actual(q):
        return apply_pressure(setup, q, pressure, q0)

    wsum = sum(rooms[r].weight for r in reg) or 1.0

    def spread_cost(t):
        mean = float(np.mean([t[r] - target[r] for r in reg]))
        return sum(rooms[r].weight * (t[r] - target[r] - mean) ** 2 for r in reg)

    def wish_cost(t):
        # low priority: no target, only "up to HEADROOM warmer than now" as a weak wish
        return sum(rooms[r].weight * max(0.0, model.t0[r] + LOW_PRIORITY_HEADROOM_K - t[r]) ** 2
                   for r in model.rooms if rooms[r].role == "low_priority")

    def throttle_cost(q):                             # throttling below today's flow costs
        return sum(max(0.0, (q_ref[c] - q[c]) / q_ref[c]) ** 2 for c in q if q_ref[c] > 0)

    def objective(z, lam_=lam, with_spread=True):
        q, vl = flows_of(z[:-1]), z[-1]
        t = model.temps(actual(q), vl)
        cost = (spread_cost(t) if with_spread else 0.0) + wish_cost(t)
        if lam_ > 0:
            cost += lam_ * throttle_cost(q)
        return cost + 1e-4 * sum((q[c] - q_ref[c]) ** 2 for c in q)

    cons = [{"type": "eq", "fun": lambda z: float(np.mean([model.temps(actual(flows_of(z[:-1])), z[-1])[r] - target[r]
                                                           for r in reg])) - mean_now}]
    zb = bounds + [(model.vl0 - 15, model.vl0 + 15)]
    res = minimize(objective, x0 + [model.vl0], bounds=zb,
                   constraints=cons, method="SLSQP", options={"maxiter": 500, "ftol": 1e-10})
    stage = 1
    if goal == "equal" and reg and as_open:
        # 0.51.0: as open as possible at (almost) the minimal spread
        rms1 = float(np.sqrt(spread_cost(model.temps(actual(flows_of(res.x[:-1])), res.x[-1])) / wsum))
        limit = (rms1 + EQUAL_RMS_TOL_K) ** 2 * wsum
        cons2 = cons + [{"type": "ineq", "fun": lambda z: limit - spread_cost(
            model.temps(actual(flows_of(z[:-1])), z[-1]))}]
        res2 = minimize(lambda z: objective(z, GOALS["open"], False), x0 + [model.vl0], bounds=zb,
                        constraints=cons2, method="SLSQP", options={"maxiter": 500, "ftol": 1e-10})
        if res2.success and spread_cost(model.temps(actual(flows_of(res2.x[:-1])), res2.x[-1])) <= limit * 1.01:
            res, stage = res2, 2
    q = flows_of(res.x[:-1])
    return {"flows": q, "actual": actual(q), "supply": float(res.x[-1]), "ok": bool(res.success), "model": model,
            "reg": reg, "mean_now": mean_now, "target": target, "goal": goal, "pressure": pressure, "q0": q0,
            "stage": stage}


def _predict(model: RoomModel, flows: Dict[str, float], reg: List[str], target: Dict[str, float],
             mean_now: float) -> Dict[str, Any]:
    vl = model.solve_supply(flows, reg, mean_now + float(np.mean([target[r] for r in reg])))
    t = model.temps(flows, vl)
    rel = [t[r] - target[r] for r in reg]
    return {"temps": t, "supply": vl, "spread": float(np.ptp(rel)) if rel else 0.0}


def recommend(setup: Setup, summary: Dict[str, Any], *, coupling: float = 3.0,
              damping: float = 0.5, goal: str = DEFAULT_GOAL,
              pressure: Optional[Dict[str, float]] = None) -> Dict[str, Any]:
    """Damped, rounded recommendation per circuit plus the pump check (``goal``: :data:`GOALS`).

    Returns ``circuits`` (now / new / delta / fully_open / note), ``rooms`` (now / predicted),
    ``supply_change``, ``spread_now``, ``spread_after``, ``order`` and ``pump``.
    """
    goal = goal if goal in GOALS else DEFAULT_GOAL
    full = optimise(setup, summary, coupling=coupling, goal=goal, pressure=pressure)
    model, reg, target, mean_now = full["model"], full["reg"], full["target"], full["mean_now"]
    now = {c.name: c.flow_lpm for c in setup.circuits}
    step: Dict[str, float] = {}
    for c in setup.circuits:
        raw = now[c.name] + damping * (full["flows"][c.name] - now[c.name])
        new = _round(raw)
        if c.fully_open:
            new = min(new, now[c.name])
        if abs(new - now[c.name]) < FLOW_STEP - 1e-9:
            new = now[c.name]
        step[c.name] = max(c.min_flow_lpm, new)
    pred_now = _predict(model, now, reg, target, mean_now)
    end = apply_pressure(setup, step, pressure, full["q0"])          # 0.50.0: what the meters show at the end
    pred = _predict(model, end, reg, target, mean_now)
    pred_full = _predict(model, full["actual"], reg, target, mean_now)

    circuits = []
    for c in setup.circuits:
        d = step[c.name] - now[c.name]
        note = ""
        if c.fully_open and full["flows"][c.name] >= now[c.name] - 0.01 and c.room in model.rooms:
            # GP1 works on the flat part of its curve: throttling the others hardly raises
            # the distributor pressure, so more flow only comes from a higher pump speed.
            note = N_("voll offen – mehr nur über die Pumpendrehzahl")
        circuits.append({"circuit": c.name, "room": c.room, "now": now[c.name], "new": step[c.name],
                         "expected": round(float(end[c.name]), 2),
                         "delta": round(float(d), 2), "optimum": round(float(full["flows"][c.name]), 3),
                         "fully_open": c.fully_open, "note": note})
    # 0.95.3: the coldest regulated room whose circuits are all fully open limits the balance – with
    # ``equal`` the others can only be throttled (owner 2026-12-20: K2, 15 circuits less)
    capped = [r for r in reg if all(x["note"] for x in circuits if x["room"] == r)
              and any(x["room"] == r for x in circuits)]
    bottleneck = min(capped, key=lambda r: model.t0[r] - target[r], default=None)
    if bottleneck is not None and model.t0[bottleneck] - target[bottleneck] >= mean_now:
        bottleneck = None                                             # not colder than the mean: no limit
    order = ([x["circuit"] for x in sorted(circuits, key=lambda x: x["delta"]) if x["delta"] < 0]
             + [x["circuit"] for x in sorted(circuits, key=lambda x: -x["delta"]) if x["delta"] > 0])
    rooms = {r: {"now": float(model.t0[r]), "predicted": float(pred["temps"][r]), "target": float(target[r])}
             for r in model.rooms}
    out = {"circuits": circuits, "rooms": rooms, "order": order, "damping": damping, "coupling": coupling,
           "goal": goal, "bottleneck": bottleneck, "throttled": sum(1 for x in circuits if x["delta"] < 0),
           "opened": sum(1 for x in circuits if x["delta"] > 0),
           "supply_now": pred_now["supply"], "supply_after": pred["supply"],
           "supply_change": pred["supply"] - pred_now["supply"],
           "spread_now": pred_now["spread"], "spread_after": pred["spread"],
           "spread_full": pred_full["spread"], "supply_change_full": pred_full["supply"] - pred_now["supply"],
           "total_now": sum(now.values()), "total_after": float(sum(end.values())),
           "pressure": {k: v for k, v in (pressure or {}).items() if v},
           "pump": pump_check(setup, summary, full, pred_now, coupling)}
    return out


def pump_check(setup: Setup, summary: Dict[str, Any], full: Dict[str, Any], pred_now: Dict[str, Any],
               coupling: float) -> Dict[str, Any]:
    """Is a higher pump speed worth it?  Only when fully open circuits bind and the
    balance then needs a clearly higher supply or leaves a spread (last resort)."""
    res: Dict[str, Any] = {"advise": False, "reason": ""}
    s0, smax = setup.pump_speed_pct, setup.pump_speed_max_pct
    binding = [c.name for c in setup.circuits if c.fully_open and full["flows"][c.name] >= c.flow_lpm - 0.01]
    res["binding"] = binding
    if not binding:
        res["reason"] = N_("kein voll offener Kreis begrenzt den Abgleich")
        return res
    model, reg, target, mean_now = full["model"], full["reg"], full["target"], full["mean_now"]
    capped = _predict(model, full["actual"], reg, target, mean_now)
    res["capped"] = {"spread": capped["spread"], "supply_change": capped["supply"] - pred_now["supply"]}
    if not s0 or not smax or smax <= s0:
        res["reason"] = N_("keine höhere Pumpenstufe angegeben")
        return res
    gain = float(setup.pump_flow_gain) if setup.pump_flow_gain else smax / s0
    res["gain"], res["gain_measured"] = gain, bool(setup.pump_flow_gain)
    faster = optimise(setup, summary, coupling=coupling, speed_factor=gain, goal=full.get("goal", DEFAULT_GOAL),
                      pressure=full.get("pressure"))
    fast = _predict(faster["model"], faster["actual"], reg, target, mean_now)
    res["faster"] = {"speed_pct": smax, "spread": fast["spread"], "supply_change": fast["supply"] - pred_now["supply"]}
    gain_supply = res["capped"]["supply_change"] - res["faster"]["supply_change"]
    gain_spread = res["capped"]["spread"] - res["faster"]["spread"]
    if res["capped"]["spread"] > 0.2 and gain_spread >= 0.1:
        res.update(advise=True, reason=t("mit {pct} % bleibt {k} K weniger Spreizung", pct=f"{smax:.0f}", k=num(gain_spread, 2)))
    elif res["capped"]["supply_change"] > 1.0 and gain_supply >= 0.5:
        res.update(advise=True, reason=t("mit {pct} % braucht der Abgleich {k} K weniger Vorlauf", pct=f"{smax:.0f}", k=num(gain_supply, 1)))
    else:
        res["reason"] = N_("lohnt nicht: der Abgleich gelingt auch mit der jetzigen Stufe")
    return res
