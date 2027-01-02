"""What controller C will do in the next hours (0.125.0), for the displays while it is in charge.

The storage plan's own "controller C" line (``baseline_heat_kw``) is a cost comparison: heat of any size, no
degree minutes.  In charge, controller C drives a heat pump with a smallest output that runs on or pauses, so the
forecast runs the control on the emulator (:func:`ctune.simulate`) from the state of this cycle.  It steers
nothing.
"""

from __future__ import annotations

from typing import Any, Dict, List, Optional, Sequence

import numpy as np

from . import config, ctune, dfprofile, heatwindow, hpdrive, hpprofile, hpsim
from . import model as tn

HOURS = 24
PER_H = int(round(1.0 / tn.STEP_H))
RUNNING_KW = 0.05


def _steps(values: Any, n: int, fill: float = 0.0) -> np.ndarray:
    a = np.asarray(fill if values is None else values, dtype=float)
    if a.ndim == 0 or len(a) == 0:
        return np.full(n, float(a) if a.ndim == 0 else fill)
    return a[:n] if len(a) >= n else np.concatenate([a, np.full(n - len(a), a[-1])])


def blocked_steps(occ: Optional[Sequence[Any]], n: int) -> np.ndarray:
    """Hot water per step from its share of every hour (at the hour's start)."""
    out = np.zeros(n)
    for h, share in enumerate(occ or []):
        a = h * PER_H
        out[a:min(n, a + int(round(float(share or 0.0) * PER_H)))] = 1.0
    return out


def charge_steps(choice: Optional[Dict[str, Any]], n: int) -> np.ndarray:
    """Hot water per step from the planned charge (``start_h``, ``duration_h``), at its own time."""
    out = np.zeros(n)
    if choice and choice.get("start_h") is not None and choice.get("duration_h"):
        a = max(0, int(round(float(choice["start_h"]) * PER_H)))
        out[a:min(n, a + max(1, int(round(float(choice["duration_h"]) * PER_H))))] = 1.0
    return out


def min_heat(outdoor: np.ndarray, usual: np.ndarray, fst: Optional[Dict[str, Any]], now: float) -> np.ndarray:
    """The smallest heat per step (0.131.0): the compressor's own, less what the defrosts of the heating windows so far
    took.  ``usual``: with the defrost profile's loss, which counts full defrost cycles only (1.9 instead of 2.1 kW)."""
    if not (config.STORAGE_HEAT_LIMITS_FROM_PROFILE and hpprofile.configured() and dfprofile.configured()):
        return usual
    temps, back = np.unique(np.round(outdoor), return_inverse=True)
    lim = hpprofile.heat_limits([float(v) for v in temps]) or {}
    gross, hz = lim.get("min_kw"), lim.get("f_min_hz")
    if not gross or not hz:
        return usual
    low = [float(np.mean(usual[back == i])) for i in range(len(temps))]
    return np.array([heatwindow.net_kw(fst or {}, now, float(t), float(hz[i]), max(float(gross[i]), low[i]), low[i])
                     for i, t in enumerate(temps)])[back]


def run(p: tn.TwoNodeParams, *, room: float, screed: float, target: Any, ta: Any, known: Any, true: Any,
        valve: Any = None, blocked: Any = None, state: Optional[Dict[str, Any]] = None,
        est: Optional[Dict[str, Any]] = None, supply: Optional[float] = None, running: bool = False,
        delivered: Optional[float] = None, setpoint: Optional[float] = None,
        precharge: Optional[Dict[str, float]] = None, warm_min: float = 0.0, now: float = 0.0,
        fst: Optional[Dict[str, Any]] = None, lift: Any = None) -> Dict[str, Any]:
    """Hourly forecast from now: ``heat_kw``, ``room_end_of_hour``, ``screed_end_of_hour``, ``supply`` (the mean
    setpoint while heating, None in a pause), ``outdoor``, ``target``, and ``starts``.

    ``known``: heat gains controller C expects; ``true``: the ones the room will get (with the missing heat).
    ``precharge`` (0.130.0): the planned hot water charge the screed is raised for (``start_h``, ``duration_h``, ``last_kw``).
    ``warm_min`` (0.131.0): the compressor's warm-up before a start, ``fst``: the frequency limit's state with the heating windows.
    ``lift`` (0.145.0): how much higher controller C aims per step after fire and sun; ``target`` stays the plain one."""
    n = min(HOURS * PER_H, len(np.atleast_1d(ta)))
    n -= n % PER_H
    outdoor = _steps(ta, n)
    lo, hi = ctune._heat_limits(outdoor, p)
    lo = np.minimum(min_heat(outdoor, lo, fst, now), hi - 0.1)
    limits = hpsim.limits({k: (est or {}).get(f"gm_{k}") for k in ("start", "stop", "aux")})
    heat = float(delivered or 0.0)
    hp = hpsim.HeatPump(supply if supply is not None else screed + 1.0, running, limits, (est or {}).get("gm_now"),
                        q=float(np.clip(heat, lo[0], hi[0])), warm_min=warm_min)
    d = ctune.Replay(ta=outdoor, known=_steps(known, n), true=_steps(true, n), dist=np.zeros(n), slow=np.zeros(n),
                     fire=np.zeros(n), dhw=_steps(blocked, n), sink=p.kv * _steps(valve, n), q_min=lo, q_max=hi,
                     count=np.ones(n, dtype=bool), target=_steps(target, n), gm=limits)
    r = ctune.simulate(d, p, ctune.gains(), begin={"room": room, "screed": screed, "hp": hp, "state": state,
                                                   "base": setpoint, "heat": heat, "now": now, "precharge": precharge,
                                                   "lift": None if lift is None else _steps(lift, n),
                                                   "gm_known": (est or {}).get("gm_now") is not None})

    def hourly(a: np.ndarray) -> np.ndarray:
        return a.reshape(-1, PER_H)

    def end(key: str, last: float) -> List[float]:
        return [round(float(v), 2) for v in np.append(r[key][PER_H::PER_H], last)]

    q, sp = hourly(r["heat"]), hourly(r["setpoint"])
    return {"heat_kw": [round(float(v), 3) for v in q.mean(axis=1)],
            "room_end_of_hour": end("room", r["end"][0]), "screed_end_of_hour": end("screed", r["end"][1]),
            "supply": [round(float(s[h > RUNNING_KW].mean()), 1) if (h > RUNNING_KW).any() else None
                       for h, s in zip(q, sp)],
            "outdoor": [round(float(v), 1) for v in hourly(outdoor).mean(axis=1)],
            "target": [round(float(v), 2) for v in hourly(np.asarray(d.target))[:, 0]],
            "starts": int(r["starts"].sum())}


def remember_gm(state: Dict[str, Any], states: Dict[str, Any]) -> None:
    """The heat pump's own degree-minute values, for the nightly replay which reads no sensor."""
    st = (states or {}).get(str(config.HP_START_ESTIMATE_ENTITY or "")) or {}
    a = st.get("attributes") or {}
    seen = {k: hpdrive._num(a.get(n)) for k, n in (("start", "gm_start"), ("stop", "gm_stop"),
                                                 ("aux", "gm_aux_start_difference"))}
    seen = {k: v for k, v in seen.items() if v is not None}
    if seen:
        state["hp_gm"] = seen
