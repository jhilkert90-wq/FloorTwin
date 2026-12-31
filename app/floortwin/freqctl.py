"""Fast frequency loop (0.47.0): every minute between the 10-min cycles.

The 10-min cycle was too slow for the compressor (night of 2026-12-08: a defrost every ~50 min,
the cap changed almost every cycle and the frequency lagged one cycle behind – one comparison all
night, no smallest frequency learned).  The main loop polls every 15 s anyway; this loop reads
three live sensors (compressor frequency, thermal power, evaporator) once a minute and

* **detects the smallest frequency live** – settled at least ``FLOOR_ABOVE_HZ`` above a low cap,
  that frequency is the floor at this °C at once (whole Hz); following a cap below the stored floor
  lowers it;
* **trims the cap to the measured heat** – settled at the cap, the gap between the wanted and the
  measured heat (4-min mean) moves a trim [kW]; the cap for wanted + trim is written (≤ 4 Hz per
  step, one step per 4 min).  The trim is dropped after a defrost (the ice is gone; the icing
  factor from the evaporator takes over) and on a new start;
* **leaves the 20–25 Hz range** (0.48.0, low mode: the NIBE sets the frequency, FloorTwin only the
  shallow GM) – settled at the lowest cap with the measured heat more than the deadband below the
  wanted heat: it writes a cap above the lowest one and the next cycles decide in cap mode (deep
  GM) for ``freqlimit.LOW_BLOCK_MIN``;
  no smallest frequency is learned in this range (0.111.1), the set one holds;
* **learns from settled minutes** – one sample per 5 settled minutes (instant heat with instant
  evaporator gap) for the icing slope and the per-bin offset.

Phases: not running → reset; defrost (heat < 0 or blocking) → trim 0; after a defrost the NIBE
runs at its max regardless of the cap until the frequency is back at the cap for 2 min; the first
20 min after a start (start programme) are left alone; settled = frequency within ±1 Hz for 5 min.

The function is pure (no HA calls): :meth:`floortwin.cycle.FloorTwin.freq_tick` reads the sensors,
calls :func:`tick` and writes the cap it returns.
"""

from __future__ import annotations

import logging
from typing import Any, Dict, List, Optional

import numpy as np

from . import freqlimit

LOGGER = logging.getLogger(__name__)

TICK_S = 60.0               # one tick per minute
BUFFER_MIN = 20.0           # minutes kept in the ring buffer
SETTLE_MIN = 5.0            # settled: frequency within ±STEADY_HZ for this long (return ΔT lags 3–5 min)
STEADY_HZ = 1.0
MEAN_MIN = 4.0              # heat mean for the trim
START_MIN = 20.0            # NIBE start programme
RECOVER_TICKS = 2           # after a defrost: back at the cap for this many ticks
RECOVER_MAX_MIN = 25.0      # ... or at most this long
FLOOR_ABOVE_HZ = 2.5        # settled this much above the cap = it cannot go lower (it overshoots by 1–2 Hz)
FLOOR_CAP_RANGE_HZ = 15.0   # only caps up to min + this teach the floor
LOOSE_HZ = 10.0             # 0.119.0: this far above a limit in force = the heat pump does something of its own (its
                            # smallest frequency in frost lies up to 8 Hz above the limit)
CAP_SINCE_MIN = 2.0         # the cap must be in force this long
FLOOR_CAP_SINCE_MIN = 10.0  # 0.55.1: ... and this long before a frequency above it is a floor (the settled
                            # window reached back before a just-lowered cap: false floors 32/36/33 Hz)
TRIM_DEADBAND_KW = 0.2
TRIM_MAX_KW = 2.5
TRIM_EVERY_MIN = 4.0
TRIM_STEP_HZ = 4
SAMPLE_EVERY_MIN = 5.0
OFFSET_WEIGHT = 0.1         # per 5-min sample (the 10-min learning used 0.2 per 20-min block)
OFFSET_DEADBAND_KW = 0.15


def _ctl(st: Dict[str, Any]) -> Dict[str, Any]:
    return st.setdefault("ctl", {})


def _window(buf: List[List[float]], now: float, minutes: float) -> List[List[float]]:
    return [b for b in buf if now - b[0] <= minutes * 60.0 + 1.0]


def settled(buf: List[List[float]], now: float, minutes: float = SETTLE_MIN) -> Optional[List[List[float]]]:
    """The samples of the last ``minutes`` when the frequency stayed within ±``STEADY_HZ`` and the
    buffer covers the whole span; else None."""
    win = _window(buf, now, minutes)
    if len(win) < max(3, int(minutes) - 1) or now - win[0][0] < (minutes - 1.5) * 60.0:
        return None
    f = [b[1] for b in win]
    if max(f) - min(f) > 2 * STEADY_HZ:
        return None
    return win


REJECT_LOG_MIN = 60.0        # 0.87.3: one log entry per rejected bin and hour


def _log_rejected(st: Dict[str, Any], now: float, entry: Dict[str, Any]) -> None:
    """Log an implausible floor (0.87.3), at most once per bin within ``REJECT_LOG_MIN``."""
    log = list(st.get("log") or [])
    if any(e.get("kind") == "floor_rejected" and e.get("temp_c") == entry["temp_c"]
           and now - float(e.get("at") or 0) < REJECT_LOG_MIN * 60.0 for e in log[-20:] if isinstance(e, dict)):
        return
    LOGGER.info("Frequency loop: implausible smallest frequency ignored %s", entry)
    st["log"] = freqlimit._keep(log, dict(entry, kind="floor_rejected", at=round(now)), freqlimit.LOG_KEEP)


def tick(st: Dict[str, Any], now: float, *, ctx: Dict[str, Any], freq: Optional[float],
         power_kw: Optional[float], evap: Optional[float],
         prof: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """One minute.  ``st`` is the frequency-limit state (``state["freqlimit"]``), ``ctx`` the last
    cycle's decision: ``status``, ``mode``, ``hz`` (cap in force), ``cap_since``, ``wanted_kw``,
    ``temp``, ``sending``, ``blocking``.  Returns ``phase`` and, when something happened, ``floor``,
    ``sample``, ``cap`` (the cap to write) and ``trim_kw``."""
    c = _ctl(st)
    out: Dict[str, Any] = {}
    f = None if freq is None else float(round(float(freq)))
    running = f is not None and f > 5.0
    buf = [b for b in (c.get("buf") or []) if 0.0 <= now - b[0] <= BUFFER_MIN * 60.0]      # nothing from the future
    if not running:
        c.update(buf=[], run_since=None, recovering=False)
        st["trim_kw"] = 0.0
        out["phase"] = "off"
        return out
    if c.get("run_since") is None or float(c["run_since"]) > now:
        c["run_since"] = float(now)
        st["trim_kw"] = 0.0                                   # a new start: no trim from the last run
    cap = ctx.get("hz")
    if ctx.get("blocking") or (power_kw is not None and power_kw < 0.0):
        c.update(buf=[], recovering=True, defrost_at=float(now), back_ticks=0)
        st["trim_kw"] = 0.0
        out["phase"] = "defrost"
        return out
    if c.get("recovering"):
        back = cap is not None and f <= float(cap) + 1.0
        c["back_ticks"] = int(c.get("back_ticks") or 0) + 1 if back else 0
        if c["back_ticks"] >= RECOVER_TICKS or now - float(c.get("defrost_at") or now) > RECOVER_MAX_MIN * 60.0:
            c.update(recovering=False, buf=[])
            buf = []
        else:
            c["buf"] = []
            out["phase"] = "after_defrost"
            return out
    gap = None if evap is None or ctx.get("temp") is None else float(ctx["temp"]) - float(evap)
    buf.append([float(now), f, None if power_kw is None else float(power_kw), gap])
    c["buf"] = buf[-int(BUFFER_MIN) - 2:]
    if now - float(c["run_since"]) < START_MIN * 60.0:
        out["phase"] = "start"
        return out
    loose = (ctx.get("status") == "limiting" and cap is not None and f > float(cap) + LOOSE_HZ
             and now - float(ctx.get("cap_since") or now) >= FLOOR_CAP_SINCE_MIN * 60.0)
    if loose:
        out["loose"] = True
    win = settled(c["buf"], now)
    if win is None:
        out["phase"] = "settling"
        return out
    out["phase"] = "settled"
    temp = ctx.get("temp")
    if temp is None or ctx.get("status") not in ("limiting", "shadow"):
        return out
    temp = float(temp)
    f_med = float(np.median([b[1] for b in win]))
    cap_ok = (ctx.get("status") == "limiting" and cap is not None
              and now - float(ctx.get("cap_since") or now) >= CAP_SINCE_MIN * 60.0)
    # -- floor --------------------------------------------------------------------------------
    for k in freqlimit.implausible_floors(st.get("floor") or {}):   # 0.87.3: repair a stored bin
        _log_rejected(st, now, {"temp_c": int(k), "floor_hz": int(st["floor"].pop(k))})
    after_defrost = (c.get("defrost_at") is not None
                     and now - float(c["defrost_at"]) < freqlimit.DEFROST_RECOVERY_MIN * 60.0)
    freqlimit.drop_set_floors(st)
    if cap_ok and f_med <= float(cap) + 0.5 and not after_defrost \
            and float(cap) <= freqlimit.min_hz() + FLOOR_CAP_RANGE_HZ:
        freqlimit.note_at_cap(st, temp, now, f_med)                         # 0.87.3: it can go this low here
    # 0.111.1: in the 20–25 Hz range the set minimum holds, nothing is learned
    learns = ctx.get("mode") != "low" and not freqlimit.floor_is_set(temp)
    if cap_ok and learns and not after_defrost and float(cap) <= freqlimit.min_hz() + FLOOR_CAP_RANGE_HZ:
        fl = st.setdefault("floor", {})
        k = freqlimit._fkey(temp)
        old = fl.get(k)
        new = None
        if f_med >= float(cap) + FLOOR_ABOVE_HZ:
            if now - float(ctx.get("cap_since") or now) >= FLOOR_CAP_SINCE_MIN * 60.0:
                new = int(round(f_med))
                if not freqlimit.floor_plausible(fl, temp, new) or freqlimit.recently_at_cap(st, temp, now, new):  # 0.87.3
                    _log_rejected(st, now, {"temp_c": int(k), "floor_hz": new, "freq_hz": new, "cap_hz": int(cap)})
                    new = None
        elif old is not None and f_med <= float(cap) + 0.5 and float(cap) < float(old):
            new = int(max(float(cap), freqlimit.min_hz()))
        if new is not None and new != old:
            fl[k] = int(new)
            out["floor"] = {"temp_c": int(k), "floor_hz": int(new), "freq_hz": int(round(f_med)), "cap_hz": int(cap)}
            st["last_floor"] = dict(out["floor"], at=float(now))
            st["log"] = freqlimit._keep(list(st.get("log") or []), dict(out["floor"], kind="floor", at=round(now)),
                                        freqlimit.LOG_KEEP)
    pw = [b[2] for b in win if b[2] is not None]
    if not pw:
        return out
    # -- learning sample -------------------------------------------------------------------------
    base = freqlimit.heat_at(f_med, temp, st, prof)
    gaps = [b[3] for b in win if b[3] is not None]
    g = float(np.mean(gaps)) if gaps else None
    if base and base > 0.3 and not (loose and ctx.get("window")) and now - float(c.get("last_sample") or 0.0) >= SAMPLE_EVERY_MIN * 60.0:
        p = float(np.mean(pw))
        c["last_sample"] = float(now)
        if g is not None:
            freqlimit._learn_ice(st, temp, g, p / base - 1.0, now=now)
        fac = freqlimit.ice_factor(st, temp, g)
        err = p / fac - base
        changed, off = freqlimit.learn_offset(st, f_med, temp, err, OFFSET_WEIGHT, OFFSET_DEADBAND_KW, prof)
        sample = {"freq_hz": int(round(f_med)), "temp_c": round(temp, 1), "measured_kw": round(p, 3),
                  "predicted_kw": round(base * fac, 3), "error_kw": round(err, 3), "changed": changed,
                  "ice_factor": round(fac, 3)}
        if changed:
            sample["offset_kw"] = off
        st["last_learn"] = dict(sample, at=float(now))
        st["log"] = freqlimit._keep(list(st.get("log") or []),
                                    dict(sample, kind="heat", at=round(now), offset_now_kw=off,
                                         ice_slope=round(freqlimit.ice_slope(st), 4)), freqlimit.LOG_KEEP)
        out["sample"] = sample
    if ctx.get("window"):                                      # 0.115.0: the window's account corrects, not the minute
        return out
    # -- low mode (0.48.0): back to the cap when the NIBE at the lowest cap gives too little --------
    wanted = ctx.get("wanted_kw")
    if ctx.get("mode") == "low":
        if not cap_ok or wanted is None or f_med < float(cap) - STEADY_HZ:
            return out
        recent = [b[2] for b in _window(win, now, MEAN_MIN) if b[2] is not None]
        if not recent or float(wanted) - float(np.mean(recent)) <= TRIM_DEADBAND_KW:
            return out
        fac = freqlimit.ice_factor(st, temp, g)
        r = freqlimit.hz_for_heat(float(wanted) / fac, temp, st, prof)
        want = int(np.clip(int(r["hz"]) if r else int(cap) + TRIM_STEP_HZ,
                           int(cap) + 1, int(cap) + TRIM_STEP_HZ))
        st["low_block_until"] = float(now) + freqlimit.LOW_BLOCK_MIN * 60.0
        st["last_mode"] = "cap"
        c["last_trim"] = float(now)
        out.update(mode_switch="cap", cap=int(np.clip(want, freqlimit.min_hz(), freqlimit.max_hz())),
                   error_kw=round(float(wanted) - float(np.mean(recent)), 3))
        return out
    # -- trim -------------------------------------------------------------------------------------
    if ctx.get("mode") != "cap" or wanted is None or not cap_ok or abs(f_med - float(cap)) > STEADY_HZ:
        return out
    if now - float(c.get("last_trim") or 0.0) < TRIM_EVERY_MIN * 60.0:
        return out
    recent = [b[2] for b in _window(win, now, MEAN_MIN) if b[2] is not None]
    if not recent:
        return out
    e = float(wanted) - float(np.mean(recent))
    if abs(e) <= TRIM_DEADBAND_KW:
        return out
    old_trim = float(st.get("trim_kw") or 0.0)
    trim = float(np.clip(old_trim + e, -TRIM_MAX_KW, TRIM_MAX_KW))
    fac = freqlimit.ice_factor(st, temp, g)
    r = freqlimit.hz_for_heat((float(wanted) + trim) / fac, temp, st, prof)
    if r is None:
        return out
    want = int(np.clip(int(r["hz"]), int(cap) - TRIM_STEP_HZ, int(cap) + TRIM_STEP_HZ))
    want = int(np.clip(want, freqlimit.min_hz(), freqlimit.max_hz()))
    need = int(r["hz"]) - int(cap)
    if want != int(r["hz"]) and need:            # step limited: only the part of the error that was applied
        trim = old_trim + (trim - old_trim) * (want - int(cap)) / need
    st["trim_kw"] = round(trim, 3)
    c["last_trim"] = float(now)
    out["trim_kw"] = st["trim_kw"]
    out["error_kw"] = round(e, 3)
    if want != int(cap):
        out["cap"] = want
    return out
