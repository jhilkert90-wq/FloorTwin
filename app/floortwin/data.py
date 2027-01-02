"""Data layer for identifying the two-node model (P3b).

Shared by the CSV fit script, the nightly Home Assistant ingest and the nightly
fit, so every source is turned into the same 10-minute grid with the same rules:

* everything in UTC, value = mean over (t - 10 min, t]
* ``P``  heat into the floor loop [kW]: thermal power, negative while defrosting; while DHW is
  active only its negative part (a defrost during a charge takes its heat from the floor, 0.77.0)
* ``heating``  floor loop heated (supply - return >= 1 K and no DHW)
* ``fireplace`` / ``sun``  share of the interval the flag was on
* ``ok``  interval has enough measurements for room, outdoor, supply, return
  and power

Grid columns: RT, AT, VLT, RLT, P, PV (W), sun, fireplace, dhw, heating, ok.
"""

from __future__ import annotations

from dataclasses import replace
from typing import Callable, Dict, Iterable, List, Optional, Sequence, Tuple

import numpy as np
import pandas as pd

from . import model as tn
from . import location, solar

GRID = "10min"
DATA_RULES_VERSION = 2          # 2 (0.77.0): defrost heat during DHW counts for the floor
GRID_COLUMNS = ["RT", "AT", "VLT", "RLT", "P", "PV", "sun", "fireplace", "dhw", "heating", "ok", "valve", "wind"]
LEADS = np.array([6, 12, 18, 24, 36, 48])  # steps (1, 2, 3, 4, 6, 8 h)
HORIZON = 48
WARMUP = 72  # 12 h screed observer before each window
AIRING_AFTER_FIRE_STEPS = 12  # 0.80.0: 2 h after a fire no airing dip starts
START_LOOKBACK = 72  # 0.79.0: steps back to the last heating row for the warm-up start
# s0 is not fitted by least squares: the predictions barely depend on it (the
# screed start value is forgotten during the 12-h warm-up), while the observer
# uses RLT + s0 as a screed measurement.  It is estimated separately so that
# the observer is consistent with the fitted model (fit.estimate_s0).
FIT_NAMES = ["cr", "cs", "r", "u", "gpv", "bl", "q0", "eta", "kv", "dpv", "uw"]
FIT_LB = {"cr": 0.5, "cs": 0.5, "r": 0.05, "u": 0.02, "gpv": 0.0, "bl": 0.0,
          "q0": -2.0, "s0": -4.0, "eta": 0.05, "gfp": 0.0, "kv": 0.0, "dpv": -3.0, "uw": 0.0}
FIT_UB = {"cr": 80.0, "cs": 80.0, "r": 10.0, "u": 0.6, "gpv": 5.0, "bl": 1.0,
          "q0": 2.0, "s0": 4.0, "eta": 1.0, "gfp": 15.0, "kv": 4.0, "dpv": 3.0, "uw": 0.05}
# Scale of a "normal" parameter change for the regularisation towards a prior.
PRIOR_SCALE = {"cr": 5.0, "cs": 1.0, "r": 0.2, "u": 0.02, "gpv": 0.2, "bl": 0.1,
               "q0": 0.2, "s0": 0.5, "eta": 0.1, "gfp": 1.0, "kv": 0.3, "dpv": 0.2, "uw": 0.005}
PARAM_KEYS = ["cr", "cs", "r", "u", "gpv", "bl", "gfp", "q0", "s0", "eta", "kv", "dpv", "uw"]
# Keys a stored parameter set may lack (sets before 0.42.0 / 0.43.0 / 0.76.0); they keep the base value.
NEW_PARAM_KEYS = ("kv", "dpv", "uw")
MIN_WIND_SHARE = 0.5      # 0.76.0: uw is fitted once this share of the training steps has a wind value
MIN_WIND_MS = 0.5         # ... and the wind was not calm all the time (mean above this, m/s)
MIN_VALVE_HOURS = 20.0    # 0.43.0: kv is fitted once the valves were open this long in training
MAX_VALVE_SHARE = 0.5     # 0.43.2: ... and not when they were open most of the time (kv ~ q0)
MIN_SUN_SHARE = 0.05      # 0.43.0: dpv only when both halves of the day have this share of sunny steps
SUNNY_KW = 0.5            # a step counts as sunny above this PV power [kW]
# Airing (0.43.0): the room falls faster than the slow floor heating can explain
DIP_LOOKBACK = 6          # steps (60 min) for the fall
DIP_RECOVER_K = 0.05      # the dip ends once the room is back within this of the value before it
DIP_MAX_STEPS = 18        # ... or after 3 h (then the loss was real) – the fit's window filter
# 0.76.2: the live observer goes back to the measured room after 1 h (owner's log: 7 of 10 dips
# never came back and ran the full 3 h while the plan used a room up to 0.26 K too warm)
OBSERVER_DIP_MAX_STEPS = 6
# Room template dropouts (0.43.0): a jump that comes back within 30 min
RT_JUMP_K = 0.15
RT_JUMP_STEPS = 3
MIN_KNOWN_SHARE = 0.5
STATUS_HOLD_MIN = 30      # 0.108.2: an unavailable hot-water status keeps its last value this long
PV_GAP_W = 200.0          # 0.108.2: a gap of the PV sensor next to this much power hides sunshine


def grid_columns() -> List[str]:
    """Store columns: :data:`GRID_COLUMNS` plus ``valve_<i>`` per switched circuit when there are
    several (0.53.0; one circuit is the column ``valve``)."""
    from . import valves
    n = len(valves.entities())
    return GRID_COLUMNS + ([f"valve_{i}" for i in range(n)] if n > 1 else [])


def utc(t) -> pd.Timestamp:
    t = pd.Timestamp(t)
    return t.tz_localize("UTC") if t.tzinfo is None else t.tz_convert("UTC")


def grid_index(start, end) -> pd.DatetimeIndex:
    """10-min labels (interval ends) of the complete intervals inside (start, end]."""
    # interval (L - 10 min, L] must start at or after ``start``
    first = utc(start).ceil(GRID) + pd.Timedelta(GRID)
    return pd.date_range(first, utc(end).floor(GRID), freq=GRID)


def finalize(g: pd.DataFrame) -> pd.DataFrame:
    """Derived columns shared by all sources."""
    g = g.copy()
    for col in ("sun", "fireplace", "dhw", "valve"):
        g[col] = g[col].fillna(0.0) if col in g else 0.0
    g["heating"] = (((g.VLT - g.RLT) >= tn.floor_min_spread_k()) & (g.dhw < 0.5)).astype(float)
    if "ok" not in g:
        g["ok"] = g[["RT", "AT", "P", "VLT", "RLT"]].notna().all(axis=1)
    g["ok"] = g["ok"].astype(bool) & g[["RT", "AT", "P", "VLT", "RLT", "PV"]].notna().all(axis=1)
    return g


# ---------------------------------------------------------------------------
# Home Assistant state changes -> grid
# ---------------------------------------------------------------------------
def events_to_minutes(
    events: Sequence[Tuple[pd.Timestamp, Optional[float]]], start, end,
) -> pd.Series:
    """Zero-order hold of state changes, sampled every minute in [start, end).

    ``None`` / NaN (unavailable) holds as NaN until the next valid state.
    """
    minutes = pd.date_range(utc(start).floor("min"), utc(end).ceil("min"), freq="1min", inclusive="left")
    if not len(events):
        return pd.Series(np.nan, index=minutes)
    ev = pd.Series(
        [np.nan if v is None else float(v) for _, v in events],
        index=pd.DatetimeIndex([utc(t) for t, _ in events]),
    ).sort_index()
    ev = ev[~ev.index.duplicated(keep="last")]
    pos = ev.index.searchsorted(minutes, side="right") - 1
    vals = np.where(pos >= 0, ev.to_numpy()[np.clip(pos, 0, None)], np.nan)
    return pd.Series(vals, index=minutes)


def minutes_to_grid(series: pd.Series, index: pd.DatetimeIndex) -> Tuple[pd.Series, pd.Series]:
    """10-min mean of minute samples in (t-10, t] and share of valid minutes."""
    shifted = series.copy()
    shifted.index = shifted.index + pd.Timedelta("1min")   # minute m covers (m, m+1]
    mean = shifted.resample(GRID, label="right", closed="right").mean().reindex(index)
    share = shifted.notna().resample(GRID, label="right", closed="right").mean().reindex(index)
    return mean, share.fillna(0.0)


def _after_first(events: Sequence[Tuple[pd.Timestamp, Optional[float]]], index: pd.DatetimeIndex) -> np.ndarray:
    """Minutes from the first state change on: before it the sensor did not exist, which is no outage."""
    if not len(events):
        return np.zeros(len(index), dtype=bool)
    return np.asarray(index >= min(utc(t) for t, _ in events))


def _hangs(status: pd.Series) -> pd.Series:
    """0.133.2: minutes of a hot-water status that stays on for longer than any charge takes (a helper nobody switched
    back).  The heat pump heated the floor in there, or not: not known, so not learned from."""
    from .blocking import MAX_ON_H
    on = status > 0.5
    return on & (on.groupby((on != on.shift()).cumsum()).transform("size") > MAX_ON_H * 60.0)


def pv_gaps(pv: pd.Series) -> pd.Series:
    """Minutes without a PV reading that hide sunshine (0.108.2): by daylight, with ``PV_GAP_W`` or more
    right before or after the gap.  Inverters that sleep at night or in the dusk are no gap."""
    gone = pv.isna()
    if not gone.any():
        return gone
    beside = np.fmax(pv.ffill().to_numpy(dtype=float), pv.bfill().to_numpy(dtype=float))
    light = np.asarray(solar.position(np.array([t.timestamp() for t in pv.index]))[0]) > 0.1
    return gone & (np.nan_to_num(beside, nan=0.0) >= PV_GAP_W) & light


def grid_from_events(
    events: Dict[str, Sequence[Tuple[pd.Timestamp, Optional[float]]]], start, end,
) -> pd.DataFrame:
    """Build the grid from HA state changes.

    ``events`` keys: room, outdoor, outlet, inlet, power_w, pv_w and optional
    dhw, fireplace, sun (0/1).  Power is in W like the sensors.  Without power_w (no heat meter,
    0.98.0) the heat is flow × (supply − return), with ``flow`` [l/min] or the option
    ``two_node_flow_lpm`` while the flow is unknown – as :func:`observer.read_measurement`.
    """
    idx = grid_index(start, end)
    lo = idx[0] - pd.Timedelta(GRID) if len(idx) else utc(start)
    hi = idx[-1] if len(idx) else utc(end)
    m = {k: events_to_minutes(v, lo, hi) for k, v in events.items()}
    dhw_min = m.get("dhw")
    dhw_gone = None
    if dhw_min is not None:                      # 0.108.2: an outage in mid-charge is not "off"
        dhw_min = dhw_min.ffill(limit=STATUS_HOLD_MIN)
        dhw_min = m["dhw"] = dhw_min.mask(_hangs(dhw_min))
        dhw_gone = dhw_min.isna() & _after_first(events["dhw"], dhw_min.index)
    if "power_w" in m:
        power = m["power_w"] / 1000.0
    else:
        from . import config
        fixed = float(config.TWO_NODE_FLOW_LPM)
        flow = m["flow"].fillna(fixed).clip(lower=0.0) if "flow" in m else fixed
        power = flow * tn.kj_per_l_k() / 60.0 * (m["outlet"] - m["inlet"])
    if dhw_min is not None:
        power = power.where(~(dhw_min.fillna(0.0) > 0.5) | (power < 0), 0.0)
        power = power.mask(dhw_gone & (power > 0.0))          # floor or tank? not known, not learned from
    g = pd.DataFrame(index=idx)
    shares = []
    for col, key in (("RT", "room"), ("AT", "outdoor"), ("VLT", "outlet"), ("RLT", "inlet")):
        g[col], share = minutes_to_grid(m[key], idx)
        shares.append(share)
    g["P"], share = minutes_to_grid(power, idx)
    shares.append(share)
    pv, _ = minutes_to_grid(m["pv_w"].clip(lower=0.0), idx) if "pv_w" in m else (pd.Series(0.0, index=idx), None)
    g["PV"] = pv.fillna(0.0)
    if "pv_w" in m:                              # 0.108.2: 0 kW in the sunshine teaches a wrong sun heat
        hidden, _ = minutes_to_grid(pv_gaps(m["pv_w"]).astype(float), idx)
        g.loc[hidden.to_numpy(dtype=float) > 1.0 - MIN_KNOWN_SHARE, "PV"] = np.nan
    for col in ("dhw", "fireplace", "sun", "wind"):
        if col in m:
            g[col], _ = minutes_to_grid(m[col], idx)
    keys = sorted((k for k in m if k.startswith("valve") and k[5:].isdigit()), key=lambda k: int(k[5:]))
    valves = [m[k].fillna(0.0) for k in keys]
    if valves:                                   # 0.42.0: any return valve open
        g["valve"], _ = minutes_to_grid(pd.concat(valves, axis=1).max(axis=1).clip(0.0, 1.0), idx)
    if len(valves) > 1:                          # 0.53.0: each switched circuit on its own
        for k, v in zip(keys, valves):
            g[f"valve_{k[5:]}"], _ = minutes_to_grid(v.clip(0.0, 1.0), idx)
    g["ok"] = np.all([s.to_numpy() >= MIN_KNOWN_SHARE for s in shares], axis=0)
    return finalize(g)


# ---------------------------------------------------------------------------
# Windows / simulation
# ---------------------------------------------------------------------------
def window_starts(g: pd.DataFrame, t_from, t_to, with_fireplace=False, every=3) -> np.ndarray:
    """Start indices with complete data; fireplace windows only if requested.

    ``with_fireplace=False`` excludes windows touching a fireplace period
    (3 h before start to end of horizon), ``True`` returns only those.
    """
    bad = ~g["ok"].to_numpy(dtype=bool)
    fire = g.fireplace.to_numpy() > 0
    dip = g["dip"].to_numpy(dtype=bool) if "dip" in g else np.zeros(len(g), dtype=bool)
    times = g.index
    i0 = max(int(np.searchsorted(times, utc(t_from))), WARMUP + 18)
    i1 = min(int(np.searchsorted(times, utc(t_to))), len(g) - HORIZON - 1)
    out = []
    for i in range(i0, i1, every):
        if bad[i - WARMUP:i + HORIZON + 1].any():
            continue
        # contiguous 10-min grid required (store may have holes)
        if times[i + HORIZON] - times[i - WARMUP] != pd.Timedelta(GRID) * (HORIZON + WARMUP):
            continue
        if dip[i - DIP_LOOKBACK:i + HORIZON + 1].any():     # 0.43.0: airing in or just before the window
            continue
        if fire[i - 18:i + HORIZON + 1].any() == with_fireplace:
            out.append(i)
    return np.array(out, dtype=int)


def repair_rt_dropouts(rt: np.ndarray, jump_k: float = RT_JUMP_K, steps: int = RT_JUMP_STEPS) -> np.ndarray:
    """Replace short room jumps by a line (0.43.0).

    The room mean is a template over several sensors; when one drops out for a moment the mean
    jumps by 0.15–0.2 K and comes back.  A jump of at least ``jump_k`` that returns to within a
    third of it after at most ``steps`` rows is interpolated.
    """
    rt = np.asarray(rt, dtype=float).copy()
    n = len(rt)
    i = 1
    while i < n - 1:
        a = rt[i - 1]
        d = rt[i] - a
        if not (np.isfinite(a) and np.isfinite(d)) or abs(d) < jump_k:
            i += 1
            continue
        done = False
        for j in range(i, min(i + steps, n - 1)):
            b = rt[j + 1]
            if np.isfinite(b) and abs(b - a) <= abs(d) / 3.0:
                seg = rt[i:j + 1]
                if np.all(np.sign(seg - a) == np.sign(d)):
                    rt[i:j + 1] = a + (b - a) * np.arange(1, j - i + 2) / (j - i + 2)
                    i = j + 1
                    done = True
                break
        if not done:
            i += 1
    return rt


def window_steps(window_min: Optional[float] = None) -> int:
    """Grid rows (10 min) of the airing window (0.46.0, ``two_node_airing_window_min``)."""
    if window_min is None:
        from . import config
        window_min = float(getattr(config, "TWO_NODE_AIRING_WINDOW_MIN", 60) or 60)
    return int(max(1, min(DIP_LOOKBACK, round(float(window_min) / 10.0))))


def dip_mask(rt: np.ndarray, drop_k: float, steps: Optional[int] = None,
             fire: Optional[np.ndarray] = None) -> np.ndarray:
    """Rows of an airing dip (0.43.0).

    The floor heating cannot lower the room by ``drop_k`` within an hour (it needs ~8 h for 0.2 K)
    and neither can the loss to outside (about 0.1 K/h with no heat at all), so such a fall is
    airing or a door left open.  The dip lasts until the room is back within ``DIP_RECOVER_K`` of
    the value before it, at most ``DIP_MAX_STEPS`` rows.  ``drop_k`` <= 0: off.  ``steps``: rows
    the fall may take (0.46.0, default from ``two_node_airing_window_min``; 6 = one hour as before).
    ``fire`` (0.80.0): fireplace share per row; no dip starts while it burns or within
    ``AIRING_AFTER_FIRE_STEPS`` after it (the room falls fast as the fire's heat leaves).
    """
    rt = np.asarray(rt, dtype=float)
    n = len(rt)
    out = np.zeros(n, dtype=bool)
    look = window_steps() if steps is None else int(max(1, steps))
    if drop_k <= 0 or n <= look:
        return out
    blocked = np.zeros(n, dtype=bool)
    if fire is not None and len(fire) == n:
        burning = np.nan_to_num(np.asarray(fire, dtype=float), nan=0.0) > 0.05
        last = np.where(burning, np.arange(n), -10 ** 9)
        last = np.maximum.accumulate(last)
        blocked = np.arange(n) - last <= AIRING_AFTER_FIRE_STEPS
    i = look
    while i < n:
        if blocked[i]:
            i += 1
            continue
        prev = rt[i - look:i]
        prev = prev[np.isfinite(prev)]
        if not np.isfinite(rt[i]) or not len(prev) or prev.max() - rt[i] < drop_k:
            i += 1
            continue
        ref = prev.max()
        j = i
        while j < n and j - i < DIP_MAX_STEPS and not (np.isfinite(rt[j]) and rt[j] >= ref - DIP_RECOVER_K):
            out[j] = True
            j += 1
        i = j + 1
    return out


def pv_outage(g: pd.DataFrame) -> np.ndarray:
    """Rows of days on which the PV sensor stayed at 0 from morning to evening (0.105.0).

    The grid stores a missing PV reading as 0, because many inverters go silent at night.  A whole day at
    0 is an outage or snow on the modules, not a day without sun: the fits must not learn from it."""
    if "PV" not in g or not len(g):
        return np.zeros(len(g), dtype=bool)
    from . import snowpv                                         # 0.141.0: single hours with snow, by the weather
    return _dark_days(g) | snowpv.mask(g.index)


def _dark_days(g: pd.DataFrame) -> np.ndarray:
    pv = np.nan_to_num(g["PV"].to_numpy(dtype=float), nan=0.0)
    if not (pv > 0.0).any():                                     # no PV at all
        return np.zeros(len(g), dtype=bool)
    t = np.array([x.timestamp() for x in g.index])
    day = np.floor((t + 3600.0 * location.longitude() / 15.0) / 86400.0).astype(int)
    day -= day.min()
    light = np.bincount(day, weights=(solar.position(t)[0] > 0.1).astype(float))
    seen = np.bincount(day, weights=(pv > 0.0).astype(float))
    return ((light >= 12) & (seen == 0))[day]                    # at least 2 h of daylight in the grid


def prepare(g: pd.DataFrame, drop_k: float, steps: Optional[int] = None) -> pd.DataFrame:
    """Grid for fits (0.43.0): room dropouts repaired, airing rows flagged (column ``dip``).

    ``steps``: rows the fall may take (0.60.0: the fit uses a fixed hour, ``DIP_LOOKBACK``)."""
    if g.empty:
        return g.assign(dip=False)
    rt = repair_rt_dropouts(g["RT"].to_numpy(dtype=float))
    fire = g["fireplace"].to_numpy(dtype=float) if "fireplace" in g else None
    out = g.assign(RT=rt, dip=dip_mask(rt, drop_k, steps, fire))
    if "ok" in out:
        out["ok"] = out["ok"].astype(bool) & ~pv_outage(g)
    return out


class Windows:
    """Arrays for many start windows (axis 0 = window, axis 1 = step)."""

    def __init__(self, g: pd.DataFrame, starts: np.ndarray):
        def take(col, off, n):
            a = g[col].to_numpy(float)
            return np.stack([a[i + off:i + off + n] for i in starts]) if len(starts) else np.empty((0, n))

        self.starts = starts
        self.t0 = np.array([g.index[i].timestamp() for i in starts]) if len(starts) else np.empty(0)
        self.rt0 = g.RT.to_numpy(float)[starts] if len(starts) else np.empty(0)
        self.obs = take("RT", 1, HORIZON)[:, LEADS - 1]
        self.ta = take("AT", 1, HORIZON)
        self.pv = take("PV", 1, HORIZON) / 1000.0
        self.sun = take("sun", 1, HORIZON)
        times = np.array([t.timestamp() for t in g.index])
        pm = tn.afternoon(times)
        yearly = solar.season(times)                       # 0.105.0
        self.season = np.stack([yearly[i + 1:i + 1 + HORIZON] for i in starts]) if len(starts) else np.empty((0, HORIZON))
        self.pm = np.stack([pm[i + 1:i + 1 + HORIZON] for i in starts]) if len(starts) else np.empty((0, HORIZON))
        self.fire = take("fireplace", 1, HORIZON)
        self.outlet = take("VLT", 1, HORIZON)
        self.heating = take("heating", 1, HORIZON)
        if "valve" not in g:
            g = g.assign(valve=0.0)
        self.valve = take("valve", 1, HORIZON)
        # 0.76.0: wind [m/s] (unknown = calm) and the measured room at the start of each step
        self._outdoor = (times, g.AT.to_numpy(float), {})      # 0.111.0: for lag_gain
        self.wind = np.nan_to_num(take("wind", 1, HORIZON), nan=0.0) if "wind" in g else np.zeros_like(self.ta)
        self.rt_prev = take("RT", 0, HORIZON)
        self.w_valve = take("valve", -WARMUP + 1, WARMUP)
        self.w_p = take("P", -WARMUP + 1, WARMUP)
        self.w_rt = take("RT", -WARMUP + 1, WARMUP)
        # 0.79.0: the return only measures the screed while the loop runs; the warm-up starts from
        # the last heating row (at most START_LOOKBACK back), cooled towards the room since then
        i0 = starts - WARMUP if len(starts) else np.empty(0, dtype=int)
        rlt = g.RLT.to_numpy(float)
        heat = np.nan_to_num(g["heating"].to_numpy(float), nan=0.0) > 0.5 if "heating" in g else np.ones(len(g), bool)
        last = np.where(heat & np.isfinite(rlt), np.arange(len(g)), -1)
        last = np.maximum.accumulate(last) if len(last) else last
        j = last[i0] if len(i0) else np.empty(0, dtype=int)
        ok = (j >= 0) & (i0 - j <= START_LOOKBACK)
        self.w_rlt0 = np.where(ok, rlt[np.maximum(j, 0)], np.nan) if len(i0) else np.empty(0)
        self.w_age_h = np.where(ok, (i0 - j) * tn.STEP_H, np.nan) if len(i0) else np.empty(0)
        self.w_rt_start = g.RT.to_numpy(float)[i0] if len(i0) else np.empty(0)

    def lag_gain(self, p: tn.TwoNodeParams, n: int = HORIZON) -> "np.ndarray | float":
        """:func:`floortwin.model.lag_gain` per window and step (0.111.0), 0 without a delay."""
        if p.lag_h <= 0.0 or not len(self):
            return 0.0
        times, at, cache = self._outdoor
        key = (float(p.lag_h), n)
        if key not in cache:
            dt = np.diff(times, prepend=times[0] - tn.STEP_H * 3600.0) / 3600.0
            diff = np.nan_to_num(tn.lagged(at, p.lag_h, dt_h=dt) - at, nan=0.0)
            cache.clear()                             # a search tries many, one is enough to keep
            cache[key] = np.stack([diff[i + 1:i + 1 + n] for i in self.starts])
        return p.u * cache[key]

    def __len__(self):
        return len(self.starts)


def screed_at_start(p: tn.TwoNodeParams, w: Windows) -> np.ndarray:
    """Screed at the end of the warm-up.  Start: return + s0 of the last heating row, relaxed towards
    the room with the screed's time constant R·Cs for the hours since (0.79.0: before, a standing
    loop's return – pipe water cooling towards the room – was taken as the screed); no heating row
    within ``START_LOOKBACK``: the room temperature."""
    tau = max(1e-6, float(p.r) * float(p.cs))
    rel = np.exp(-np.nan_to_num(w.w_age_h, nan=0.0) / tau)
    ts = np.where(np.isfinite(w.w_rlt0), w.w_rt_start + (w.w_rlt0 + p.s0 - w.w_rt_start) * rel, w.w_rt_start)
    for k in range(WARMUP):
        ts = ts + tn.STEP_H * (w.w_p[:, k] - p.kv * w.w_valve[:, k] - (ts - w.w_rt[:, k]) / p.r) / p.cs
    return ts


def predict(p: tn.TwoNodeParams, w: Windows, extra_gain: Optional[np.ndarray] = None) -> np.ndarray:
    gain = tn.gains_kw(p, w.pv, w.sun, w.fire, afternoon_share=w.pm, season=w.season) + w.lag_gain(p)
    if extra_gain is not None:
        gain = gain + extra_gain
    # 0.79.0: the wind loss at the predicted room (before: the measured one – future information)
    tr, _ = tn.simulate(p, w.rt0, screed_at_start(p, w), w.ta, gain,
                        outlet=w.outlet, heating=w.heating, valve=w.valve, wind=w.wind)
    return tr[:, LEADS - 1]


BLOCK_H = HORIZON * tn.STEP_H      # 0.79.0: windows starting within one horizon share their prediction period


def window_blocks(w: "Windows", block_h: float = BLOCK_H) -> np.ndarray:
    """Block number per window (0.79.0): starts within the same ``block_h`` hours predict the same
    period, so their errors are not independent – statistics treat each block as one sample."""
    if not len(w):
        return np.empty(0, dtype=int)
    return np.floor((w.t0 - w.t0.min()) / (block_h * 3600.0)).astype(int)


def paired_gain(w: "Windows", pred_cur: np.ndarray, pred_new: np.ndarray, lead: int = 3) -> Tuple[float, float, int]:
    """Mean gain |err_cur| − |err_new| at ``LEADS[lead]`` (4 h) [K], its standard error from the
    block means and the number of blocks (0.79.0).  Standard error inf with fewer than 2 blocks."""
    if not len(w):
        return 0.0, float("inf"), 0
    d = np.abs(w.obs[:, lead] - pred_cur[:, lead]) - np.abs(w.obs[:, lead] - pred_new[:, lead])
    b = window_blocks(w)
    means = np.array([d[b == k].mean() for k in np.unique(b)])
    se = float(means.std(ddof=1) / np.sqrt(len(means))) if len(means) > 1 else float("inf")
    return float(d.mean()), se, int(len(means))


def metrics(pred: np.ndarray, obs: np.ndarray) -> Dict[str, Tuple[float, float]]:
    err = obs - pred
    if not len(err):
        return {f"{l / 6:g}h": (float("nan"), float("nan")) for l in LEADS}
    return {f"{l / 6:g}h": (float(np.abs(err[:, k]).mean()), float(err[:, k].mean()))
            for k, l in enumerate(LEADS)}


# ---------------------------------------------------------------------------
# Fit
# ---------------------------------------------------------------------------
def fit(
    train: Windows,
    base: tn.TwoNodeParams,
    fire: Optional[Windows] = None,
    prior: Optional[tn.TwoNodeParams] = None,
    prior_weight: float = 0.0,
    fixed: Iterable[str] = (),
    x0: Optional[tn.TwoNodeParams] = None,
    extra: Optional[Callable[[tn.TwoNodeParams], np.ndarray]] = None,
) -> tn.TwoNodeParams:
    """Least squares on multi-step prediction errors.

    ``prior`` + ``prior_weight`` pull poorly identified directions towards the
    prior (penalty per parameter = weight * sqrt(N) * change / PRIOR_SCALE);
    ``fixed`` parameters keep the value of ``base``; ``x0`` is the start point
    (warm start), default the previous best guess.  ``extra`` (0.99.0): function of the parameter
    set that returns further residuals (``floortwin.heatbalance``).
    """
    from scipy.optimize import least_squares

    fixed = set(fixed)
    names = [n for n in FIT_NAMES if n not in fixed]
    start = x0 or base
    x_init = [min(FIT_UB[n] - 1e-6, max(FIT_LB[n] + 1e-6, getattr(start, n))) for n in names]
    def penalty(p: tn.TwoNodeParams, keys, n_res: int) -> List[float]:
        # weighted by the size of the data set the parameters are fitted on
        if prior is None or prior_weight <= 0:
            return []
        w = prior_weight * np.sqrt(max(1, n_res))
        return [w * (getattr(p, k) - getattr(prior, k)) / PRIOR_SCALE[k] for k in keys]

    def res(theta):
        p = replace(base, **dict(zip(names, theta)), gfp=0.0)
        parts = [(train.obs - predict(p, train)).ravel(), penalty(p, names, train.obs.size)]
        if extra is not None:
            parts.append(extra(replace(p, gfp=base.gfp)))
        return np.concatenate(parts)

    sol = least_squares(res, x_init, bounds=([FIT_LB[n] for n in names], [FIT_UB[n] for n in names]),
                        diff_step=1e-3, max_nfev=300)
    p = replace(base, **dict(zip(names, map(float, sol.x))), gfp=0.0)
    if fire is not None and len(fire) and "gfp" not in fixed:
        g0 = min(FIT_UB["gfp"] - 1e-6, max(1e-6, start.gfp))

        def res_f(th):
            q = replace(p, gfp=float(th[0]))
            return np.concatenate([(fire.obs - predict(q, fire)).ravel(), penalty(q, ["gfp"], fire.obs.size)])

        sol_f = least_squares(res_f, [g0], bounds=([0.0], [FIT_UB["gfp"]]))
        p = replace(p, gfp=float(sol_f.x[0]))
    elif "gfp" in fixed:
        p = replace(p, gfp=base.gfp)
    return p


def standard_errors(train: Windows, p: tn.TwoNodeParams, names: Iterable[str]) -> Dict[str, float]:
    """Standard error of each parameter from the Jacobian of the prediction errors (0.59.0).

    Gauss-Newton covariance ``(JᵀJ)⁺ · σ²`` at ``p``; the prior rows are left out, so this is what
    the data alone say.  Owner's grid (60 days): cr, u 3 %, gpv 5 %, cs, r 9 % – q0, kv, dpv about
    ±0.05 kW around values near 0.
    """
    names = list(names)
    if not names or not len(train):
        return {}
    r0 = (train.obs - predict(p, train)).ravel()
    jac = np.empty((r0.size, len(names)))
    for j, n in enumerate(names):
        v = getattr(p, n)
        h = 1e-3 * max(abs(v), 0.01)
        if v + h > FIT_UB[n]:
            h = -h
        jac[:, j] = ((train.obs - predict(replace(p, **{n: v + h}), train)).ravel() - r0) / h
    dof = max(1, r0.size - len(names))
    seen = np.linalg.norm(jac, axis=0) > 1e-12          # a parameter without effect is not determined
    out = {n: float("inf") for n, s in zip(names, seen) if not s}
    if seen.any():
        js = jac[:, seen]
        bread = np.linalg.pinv(js.T @ js)
        # 0.79.0: cluster-robust ("sandwich") covariance over 8-h blocks of windows – the windows
        # overlap 16-fold and the leads of one window are correlated, so the plain Gauss-Newton
        # covariance (independent residuals) was several times too small
        blk = np.repeat(window_blocks(train), r0.size // len(train))
        ids = np.unique(blk)
        if len(ids) >= 2:
            meat = np.zeros((js.shape[1], js.shape[1]))
            for k in ids:
                s = js[blk == k].T @ r0[blk == k]
                meat += np.outer(s, s)
            cov = bread @ meat @ bread * len(ids) / (len(ids) - 1)
        else:
            cov = bread * float(r0 @ r0) / dof
        out.update({n: float(np.sqrt(max(0.0, c))) for n, c in zip([n for n, s in zip(names, seen) if s],
                                                                    np.diag(cov))})
    return out


def at_bounds(p: tn.TwoNodeParams, names: Iterable[str]) -> List[str]:
    hits = []
    for n in names:
        v, lo, hi = getattr(p, n), FIT_LB[n], FIT_UB[n]
        tol = 1e-3 * max(1.0, abs(hi - lo))
        if v <= lo + tol or v >= hi - tol:
            hits.append(n)
    return hits


def eigen_time_constants(p: tn.TwoNodeParams) -> List[float]:
    a = np.array([[-(1 / p.r + p.u) / p.cr, 1 / (p.r * p.cr)],
                  [1 / (p.r * p.cs), -(1 / p.r + p.kw) / p.cs]])
    return sorted(float(t) for t in -1 / np.linalg.eigvals(a).real)


def heating_curve(p: tn.TwoNodeParams, target: float = 22.3, temps=(-10, 0, 10)) -> Dict[int, float]:
    return {ta: float(tn.steady_state(p, target, ta, p.q0)["outlet"]) for ta in temps}
