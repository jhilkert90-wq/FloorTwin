"""Hot water (DHW) in the plan (0.33.0).

FloorTwin plans one DHW charge per day inside a window (``dhw_window_start`` – ``dhw_window_end``)
at the cheapest time and announces it with a "go" output that the owner's own automation turns
into a start of the heat pump's hot water (relay, Node-RED, service call …).

* **Demand:** the first charge of a day is mandatory (it is planned in the window whatever it
  costs) as long as the tank needs at least ``MIN_HEAT_KWH``; an extra charge is allowed while
  fewer than ``dhw_max_charges_per_day`` ran and the top sensor is below
  ``dhw_extra_charge_below_c``.  Every charge longer than ``CHARGE_MIN_MINUTES`` counts, also one
  started by hand or by the heat pump itself.
* **Energy:** heat = volume × 1.163 Wh/(l·K) × (``dhw_target_c`` − load sensor).  Duration =
  heat ÷ learned mean heat rate (defrosts and tapping during the charge included), electricity =
  heat ÷ learned DHW COP; both per outdoor temperature.  The volume is learned as well
  (heat ÷ rise of the load sensor), starting from ``dhw_volume_l``.
* **Defrosts during a charge (0.77.0):** the heat pump takes the defrost heat from the floor, not
  from the tank.  A charge's ``heat_kwh`` is the positive heat only (into the tank) and
  ``floor_kwh`` the negative heat (≤ 0, taken from the screed); the whole electricity, the
  defrosts' included, belongs to the charge.  The DHW COP is a line over the outdoor temperature
  whose slope is at least ``COP_SLOPE_RANGE[0]``, so a colder hour always costs more electricity
  per kWh in the tank; the plan adds the electricity to heat the floor's share back
  (``floor_draw_kw`` ÷ heating COP) to each start.
* **Go:** on at the planned start, held for at least ``dhw_go_minutes``; a new plan never takes it
  back.  If DHW starts within that time, go stays on until DHW ends; otherwise it goes off.  A tank that
  still needs heat gets another charge later (0.131.0, ``RETRY_H``, again after each failure, until the window
  ends or a charge ran, whoever started it); with the top sensor at or above ``dhw_extra_charge_below_c`` the
  charge counts as "no demand" (an extra charge may still follow).  Only when FloorTwin controls (``mode: active``, legacy add-on stopped).
* **Planning:** the storage plan (when it controls) chooses the start inside its MILP and moves the
  floor heat around it; otherwise the cheapest start is chosen here and controller C raises its
  screed target before the charge (``precharge_k``) so the floor rides through it.
* **Manual charge (0.61.0):** the dashboard button "Weitere Ladung heute planen" asks for one more
  charge today once the mandatory one is done.  It is planned like the mandatory charge (cheapest
  start, whatever it costs) but only inside today's window; it ignores the extra-charge threshold
  and ``dhw_max_charges_per_day``.  Day state ``manual``: pending → done / no_demand / expired /
  cancelled.
"""

from __future__ import annotations

import logging
import os
from datetime import date, datetime, timedelta, timezone
from typing import Any, Dict, List, Optional, Sequence, Tuple

import numpy as np

from . import config
from .i18n import t

LOGGER = logging.getLogger(__name__)

WH_PER_L_K = 1.163
CHARGE_MIN_MINUTES = 5.0       # shorter DHW runs do not count as a charge
MIN_HEAT_KWH = 0.5             # below this the tank needs no charge
DEFAULT_RATE_KW = 5.0          # mean heat into the tank while charging (owner data: median 5.5 kW)
DEFAULT_COP = (2.9, 0.1)       # COP = a + b · outdoor (owner data: 3.2 median, 2.3–2.6 below 0 °C)
COP_RANGE = (1.5, 5.0)
COP_SLOPE_RANGE = (0.03, 0.2)  # 0.77.0: COP per K outdoor – colder is always dearer
COP_LINE_MAX = 120             # the line uses the newest this many charges
COP_PAIR_MIN_K = 2.0           # pairs of charges closer than this in outdoor give no slope
COP_MIN_HEAT_KWH = 0.5         # 0.77.0: shorter charges (a few minutes) do not teach the COP
RATE_RANGE = (1.0, 15.0)
DEFAULT_HEAT_KWH = 4.5         # without a load sensor and without learned charges
LEARN_KEEP = 2000              # 0.43.2: the whole imported history (was 40: "40 Ladungen gelernt")
NEAR_MAX = 60                  # medians use the newest this many charges (near the outdoor temperature)
LEARN_MIN = 3
NEAR_K = 4.0                   # charges within ±4 K outdoor are "similar"
MIN_RISE_K = 5.0               # volume is learned only from charges that raised the load sensor ≥ 5 K
DUR_RANGE_H = (0.1, 4.0)
PRECHARGE_LEAD_H = 3.0         # controller C pre-charges the screed in the hours before a charge
PRECHARGE_MAX_K = 1.0
KEEP_DAYS = 10
GAP_MAX_H = 0.5                # 0.95.1: a charge that ended after a longer gap between cycles is not learned
SETTLE_H = 1.0                 # the tank sensors settle this long after a charge (not used for cooling)
DROP_DAYS = 5.0                # online cooling: EWMA over about 5 days of the same hour
DROP_RANGE = (-1.0, 6.0)       # K/h
DEFAULT_PREHEAT_H = 0.75       # compressor preheat from standstill, unknown outdoor temperature (owner: 45 min in winter)
PREHEAT_RANGE_H = (0.0, 1.5)
PREHEAT_MIN_VALID_H = 10 / 60  # 0.44.0: a shorter "preheat" is a direct (manual) compressor start – not learned
PREHEAT_PRIOR = ((0.0, 0.75), (20.0, 0.25))   # owner: 45 min in winter; valid summer samples 9–18 min
KEEP_EUR = 0.05                # the start chosen before stays unless another is this much cheaper
QUARTER_START_H = 4.0          # 0.39.0: starts on quarter hours in the next hours, full hours beyond
QUARTER_MIN_GAP_H = 10.0 / 60.0  # a later start at least one cycle after the first possible one
KEEP_MATCH_S = 300.0           # a candidate within 5 min of the start chosen before is "the same start"
LOCK_H = 0.5                   # 0.55.2: a start chosen this close ahead no longer moves (the hourly plan
                               # always found a start split over two hours 5–7 ct cheaper than "now")

RETRY_H = 2.0                  # 0.131.0: another charge is planned from this long after a go without a charge ...
RETRY_MIN_H = 1.0              # ... or sooner, down to this, to fit before the window ends

MANUAL_FLAG = "dhw_manual"             # 0.61.0: dashboard asks for one more charge today
MANUAL_CANCEL_FLAG = "dhw_manual_cancel"

FORMATS = {"on_off": ("on", "off"), "true_false": ("true", "false"), "1_0": ("1", "0")}


def enabled() -> bool:
    return bool(config.DHW_PLAN_ENABLED) and bool(config.DHW_STATUS_ENTITY)


# -- learned values ----------------------------------------------------------------------
def _charges(st: Dict[str, Any]) -> List[Dict[str, Any]]:
    return [c for c in (st.get("charges") or []) if isinstance(c, dict)]


def _near(st: Dict[str, Any], ta: Optional[float], key) -> Optional[float]:
    vals = [(c.get("ta"), key(c)) for c in _charges(st)]
    vals = [(t, v) for t, v in vals if v is not None and np.isfinite(v)]
    return _median_near(vals, ta)


def _median_near(vals: List[tuple], ta: Optional[float]) -> Optional[float]:
    """Median of (outdoor, value) pairs (oldest first): the newest ``NEAR_MAX`` within ±``NEAR_K``
    of ``ta``, else the newest ``NEAR_MAX`` overall (0.43.2: old charges must not hide a change)."""
    if len(vals) < LEARN_MIN:
        return None
    if ta is not None:
        near = [v for t, v in vals if t is not None and abs(float(t) - float(ta)) <= NEAR_K]
        if len(near) >= LEARN_MIN:
            return float(np.median(near[-NEAR_MAX:]))
    return float(np.median([v for _, v in vals][-NEAR_MAX:]))


def _charging_h(c: Dict[str, Any]) -> Optional[float]:
    """Hours the compressor really charged (0.37.0: without the preheat from standstill)."""
    if not c.get("hours"):
        return None
    h = float(c["hours"]) - float(c.get("preheat_h") or 0.0)
    return h if h > 0.05 else None


def rate_at(st: Dict[str, Any], ta: Optional[float]) -> float:
    """Mean heat into the tank while the compressor charges [kW] (defrosts and tapping included,
    the preheat before a charge from standstill not, since 0.37.0)."""
    v = _near(st, ta, lambda c: c["heat_kwh"] / _charging_h(c) if c.get("heat_kwh") and _charging_h(c) else None)
    return float(np.clip(v if v is not None else DEFAULT_RATE_KW, *RATE_RANGE))


def preheat_known() -> bool:
    """The compressor frequency tells when a charge from standstill really starts (0.37.0)."""
    return bool(config.HP_COMPRESSOR_FREQUENCY_ENTITY)


def preheat_at(st: Dict[str, Any], ta: Optional[float]) -> float:
    """Time from DHW on to the compressor start of a charge from standstill [h] (0.37.0).

    The NIBE heats its compressor before it starts; the owner sees about 45 min in winter.  Learned
    from the compressor frequency: median of the valid charges from standstill within ±``NEAR_K``
    (0.44.0: a preheat under ``PREHEAT_MIN_VALID_H`` is a compressor started by hand and does not
    count), else :func:`preheat_prior`; 0 without a frequency entity (then the preheat stays inside
    the learned duration as before)."""
    if not preheat_known():
        return 0.0
    near = _preheat_near(st, ta)
    v = float(np.median(near[-NEAR_MAX:])) if len(near) >= LEARN_MIN else preheat_prior(ta)
    return float(np.clip(v, *PREHEAT_RANGE_H))


def preheat_prior(ta: Optional[float]) -> float:
    """Owner's preheat from standstill [h] while too few valid charges are near ``ta`` (0.44.0):
    45 min at 0 °C and below, linear to 15 min at 20 °C and above."""
    if ta is None:
        return DEFAULT_PREHEAT_H
    (t0, h0), (t1, h1) = PREHEAT_PRIOR
    return float(np.interp(float(ta), [t0, t1], [h0, h1]))


def _preheat_samples(st: Dict[str, Any]) -> Tuple[List[tuple], int]:
    """Valid (outdoor, preheat h) of charges from standstill, and how many were direct starts
    (preheat shorter than ``PREHEAT_MIN_VALID_H``: the compressor was started by hand)."""
    vals, direct = [], 0
    for c in _charges(st):
        if not c.get("cold") or c.get("preheat_h") is None:
            continue
        if float(c["preheat_h"]) < PREHEAT_MIN_VALID_H:
            direct += 1
        else:
            vals.append((c.get("ta"), float(c["preheat_h"])))
    return vals, direct


def _preheat_near(st: Dict[str, Any], ta: Optional[float]) -> List[float]:
    vals, _ = _preheat_samples(st)
    if ta is None:
        return [v for _, v in vals]
    return [v for t, v in vals if t is not None and abs(float(t) - float(ta)) <= NEAR_K]


def _cop_samples(st: Dict[str, Any]) -> List[tuple]:
    out = []
    for c in _charges(st):
        h, e, t = c.get("heat_kwh"), c.get("el_kwh"), c.get("ta")
        if h is None or e is None or t is None or float(h) < COP_MIN_HEAT_KWH or float(e) < 0.1:
            continue
        v = float(h) / float(e)
        if np.isfinite(v) and 1.0 <= v <= 8.0:
            out.append((float(t), v))
    return out[-COP_LINE_MAX:]


def cop_line(st: Dict[str, Any]) -> Dict[str, Any]:
    """DHW COP = a + b · outdoor (0.77.0).  b is the Theil–Sen slope over pairs of charges at least
    ``COP_PAIR_MIN_K`` apart, clipped to ``COP_SLOPE_RANGE`` (so a colder hour always costs more);
    a is the median of COP − b · outdoor.  Until 0.76 the median of the charges within ±4 K was
    used: one or two charges with defrosts or tapping could make a colder hour look cheaper."""
    vals = _cop_samples(st)
    if len(vals) < LEARN_MIN:
        return {"a": DEFAULT_COP[0], "b": DEFAULT_COP[1], "n": len(vals), "from_data": False}
    t = np.array([v[0] for v in vals])
    y = np.array([v[1] for v in vals])
    dt = t[None, :] - t[:, None]
    dy = y[None, :] - y[:, None]
    mask = np.triu(np.abs(dt) >= COP_PAIR_MIN_K, 1)
    b = float(np.median(dy[mask] / dt[mask])) if mask.sum() >= LEARN_MIN else DEFAULT_COP[1]
    b = float(np.clip(b, *COP_SLOPE_RANGE))
    a = float(np.median(y - b * t))
    return {"a": a, "b": b, "n": len(vals), "from_data": True}


def cop_at(st: Dict[str, Any], ta: Optional[float]) -> float:
    line = cop_line(st)
    return float(np.clip(line["a"] + line["b"] * (float(ta) if ta is not None else 0.0), *COP_RANGE))


def floor_draw_kw(st: Dict[str, Any], ta: Optional[float]) -> float:
    """Mean heat the defrosts of a charge take from the floor per charging hour [kW] (0.77.0).

    The mean, not the median: most charges have no defrost.  Only charges measured with the split
    (``floor_kwh`` known) count; 0 until ``LEARN_MIN`` of them are near ``ta``."""
    vals = [(c.get("ta"), -float(c["floor_kwh"]) / _charging_h(c)) for c in _charges(st)
            if c.get("floor_kwh") is not None and _charging_h(c) and c.get("ta") is not None]
    near = [v for t, v in vals if ta is None or abs(float(t) - float(ta)) <= NEAR_K][-NEAR_MAX:]
    if len(near) < LEARN_MIN:
        return 0.0
    return float(max(0.0, np.mean(near)))


def volume_l(st: Dict[str, Any]) -> float:
    vals = []
    for c in _charges(st):
        rise = (c.get("load_end") or 0.0) - (c.get("load_start") or 0.0) if c.get("load_end") is not None \
            and c.get("load_start") is not None else 0.0
        if c.get("heat_kwh") and rise >= MIN_RISE_K:
            vals.append(c["heat_kwh"] * 1000.0 / (WH_PER_L_K * rise))
    if len(vals) >= LEARN_MIN:
        return float(np.clip(np.median(vals[-NEAR_MAX:]), 50.0, 2000.0))
    return float(config.DHW_VOLUME_L)


def heat_needed(st: Dict[str, Any], load_temp: Optional[float]) -> float:
    """Heat to bring the tank to the target [kWh]."""
    if load_temp is None:
        learned = [c["heat_kwh"] for c in _charges(st) if c.get("heat_kwh")]
        return float(np.median(learned[-NEAR_MAX:])) if len(learned) >= LEARN_MIN else DEFAULT_HEAT_KWH
    return max(0.0, volume_l(st) * WH_PER_L_K * (float(config.DHW_TARGET_C) - float(load_temp)) / 1000.0)


def learned(st: Dict[str, Any], ta: Optional[float]) -> Dict[str, Any]:
    n = len(_charges(st))
    vals, direct = _preheat_samples(st)
    near = len(_preheat_near(st, ta))
    line = cop_line(st)
    return {"charges_learned": n, "rate_kw": round(rate_at(st, ta), 2), "cop": round(cop_at(st, ta), 2),
            "cop_slope": round(line["b"], 3), "cop_from": line["n"],
            "floor_draw_kw": round(floor_draw_kw(st, ta), 3),
            "volume_l": round(volume_l(st)), "from_data": n >= LEARN_MIN,
            "preheat_min": round(60.0 * preheat_at(st, ta)),
            "preheat_learned_from": near if near >= LEARN_MIN else 0,
            "preheat_valid": len(vals), "preheat_direct": direct}


# -- cooling of the tank (0.34.0) ---------------------------------------------------------------
def learn_drop(st: Dict[str, Any], now: float, load: Optional[float], top: Optional[float], dhw_on: bool) -> None:
    """Online cooling per hour of the day [K/h] for the load and the top sensor (between charges)."""
    last = st.get("last_temps") or {}
    st["last_temps"] = {"t": now, "load": load, "top": top, "dhw": bool(dhw_on)}
    busy = float(st.get("busy_until") or 0.0)
    if dhw_on or last.get("dhw") or st.get("run") or not last.get("t") or float(last["t"]) < busy:
        return
    dt = (now - float(last["t"])) / 3600.0
    if not 1.0 / 30.0 <= dt <= 0.75:
        return
    h = _local(now - dt * 1800.0).hour
    a = min(1.0, dt / DROP_DAYS)
    drop = st.setdefault("drop", {})
    for key, v_now, v_last in (("load", load, last.get("load")), ("top", top, last.get("top"))):
        if v_now is None or v_last is None:
            continue
        rate = float(np.clip((float(v_last) - float(v_now)) / dt, *DROP_RANGE))
        prof = drop.get(key)
        if not isinstance(prof, list) or len(prof) != 24:
            prof = [None] * 24
        prof[h] = rate if prof[h] is None else (1.0 - a) * float(prof[h]) + a * rate
        drop[key] = prof


def _profile(st: Dict[str, Any], key: str) -> Optional[List[float]]:
    prof = (st.get("drop") or {}).get(key)
    if not isinstance(prof, list) or len(prof) != 24:
        return None
    known = [float(v) for v in prof if v is not None]
    if not known:
        return None
    fill = float(np.median(known))
    return [float(v) if v is not None else fill for v in prof]


def predict(st: Dict[str, Any], key: str, value: Optional[float], now: float, hours: float) -> Optional[float]:
    """Sensor value ``hours`` ahead from the learned cooling (unchanged without a profile)."""
    if value is None:
        return None
    prof = _profile(st, key)
    if prof is None or hours <= 0:
        return float(value)
    t, v, step = 0.0, float(value), 0.25
    while t < hours - 1e-9:
        d = min(step, hours - t)
        v -= max(0.0, prof[_local(now + t * 3600.0).hour]) * d
        t += d
    return v


def cross_h(st: Dict[str, Any], value: Optional[float], now: float, threshold: float,
            max_h: float) -> Optional[float]:
    """Hours until the top sensor falls below ``threshold`` (0 = already), None if not within ``max_h``."""
    if value is None:
        return None
    if float(value) < threshold:
        return 0.0
    t = 0.25
    while t <= max_h + 1e-9:
        v = predict(st, "top", value, now, t)
        if v is not None and v < threshold:
            return round(t, 2)
        t += 0.25
    return None


# -- days and window ---------------------------------------------------------------------
def _hm(spec: str, default: str):
    try:
        h, m = (int(x) for x in str(spec or default).strip().split(":")[:2])
        if h == 24:                                # "24:00" is midnight, not 23:00
            return 0, 0
        return min(23, max(0, h)), min(59, max(0, m))
    except (TypeError, ValueError):
        h, m = (int(x) for x in default.split(":"))
        return h, m


def _at(day: date, h: int, m: int, tz) -> datetime:
    """``day`` at h:m local.  A fixed offset (``astimezone()`` of now) or None means the process's
    zone: 0.95.1 takes its offset on that date, so the window keeps its clock time on the day of a
    daylight-saving change (before, the offset of now moved it by an hour until the change)."""
    if tz is None or isinstance(tz, timezone):
        return datetime(day.year, day.month, day.day, h, m).astimezone()
    return datetime(day.year, day.month, day.day, h, m, tzinfo=tz)


def window(day: date, tz) -> tuple:
    hs, ms = _hm(config.DHW_WINDOW_START, "06:00")
    he, me = _hm(config.DHW_WINDOW_END, "18:00")
    ws = _at(day, hs, ms, tz)
    we = _at(day, he, me, tz)
    if we <= ws:                                   # window over midnight
        we = _at(day + timedelta(days=1), he, me, tz)
    return ws, we


def _local(t: float) -> datetime:
    return datetime.fromtimestamp(t, tz=timezone.utc).astimezone()


def service_day(local: datetime) -> date:
    """The day whose hot-water window counts at ``local``: with a window over midnight (22:00–06:00) the early
    hours still belong to the evening before, else it is the calendar day."""
    before = local.date() - timedelta(days=1)
    return before if local < window(before, local.tzinfo)[1] else local.date()


def _flag(name: str) -> str:
    from . import fit
    return os.path.join(fit.data_dir(), name)


def request_manual(cancel: bool = False) -> None:
    """Dashboard: ask for (or take back) one more charge today; the next cycle takes it."""
    path = _flag(MANUAL_CANCEL_FLAG if cancel else MANUAL_FLAG)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(datetime.now(timezone.utc).isoformat())


def manual_requested() -> bool:
    return os.path.exists(_flag(MANUAL_FLAG))


def manual_state(d: Dict[str, Any], now: Optional[datetime] = None) -> Dict[str, Any]:
    """Whether "Weitere Ladung heute planen" may be pressed, and why not (0.61.0; moved here in
    0.65.0 so the web dashboard and the old one share it). ``d`` is the log row's ``dhw`` block."""
    now = now or datetime.now(timezone.utc)
    try:
        ws, we = (datetime.fromisoformat(d[k]) for k in ("window_start", "window_end"))
    except (KeyError, TypeError, ValueError):
        return {"can": False, "why": t("Warmwasserfenster unbekannt.")}
    if d.get("manual") == "pending":
        return {"can": False, "pending": True, "why": ""}
    if not ws <= now < we:
        return {"can": False, "why": t("nur im Warmwasserfenster ({a}–{b})", a=f"{ws.astimezone():%H:%M}", b=f"{we.astimezone():%H:%M}")}
    if not d.get("mandatory_done"):
        return {"can": False, "why": t("die Pflichtladung ist heute noch nicht gelaufen")}
    if d.get("kind") or d.get("status") in ("running", "go", "planned"):
        return {"can": False, "why": t("es ist bereits eine Ladung geplant oder aktiv")}
    return {"can": True, "why": ""}


def take_manual_request(st: Dict[str, Any], now: float) -> Optional[str]:
    """Cycle: turn the dashboard flags into today's ``manual`` state; returns what happened."""
    out = None
    for name, cancel in ((MANUAL_FLAG, False), (MANUAL_CANCEL_FLAG, True)):
        path = _flag(name)
        if not os.path.exists(path):
            continue
        try:
            os.remove(path)
        except OSError:
            pass
        local = _local(now)
        day = service_day(local)
        ds = day_state(st, day.isoformat())
        if cancel:
            if ds.get("manual") == "pending":
                ds["manual"] = "cancelled"
                LOGGER.info("DHW: manual charge taken back")
                out = "cancelled"
            continue
        ws, we = window(day, local.tzinfo)
        if not ws <= local < we:
            LOGGER.info("DHW: manual charge requested outside today's window (%s–%s) – ignored",
                        ws.strftime("%H:%M"), we.strftime("%H:%M"))
            out = "outside_window"
        elif ds.get("manual") == "pending":
            out = "pending"
        else:
            ds["manual"] = "pending"
            LOGGER.info("DHW: manual charge requested – planned at the cheapest start until %s", we.strftime("%H:%M"))
            out = "requested"
    return out


def day_state(st: Dict[str, Any], day: str) -> Dict[str, Any]:
    days = st.setdefault("days", {})
    for k in sorted(days)[:-KEEP_DAYS]:
        days.pop(k, None)
    return days.setdefault(day, {"charges": 0, "mandatory_done": False, "extra_done": False})


def demand(st: Dict[str, Any], now: float, load_temp: Optional[float], top_temp: Optional[float]) -> Dict[str, Any]:
    """Which charge is due: ``kind`` mandatory / extra / None, with its window and heat."""
    local = _local(now)
    this = day = service_day(local)
    ws, we = window(day, local.tzinfo)
    if local >= we:                                # today's window is over: tomorrow's charge
        day = day + timedelta(days=1)
        ws, we = window(day, local.tzinfo)
    ahead = (this + timedelta(days=1)).isoformat()
    for key in [k for k in st.get("days") or {} if k > ahead]:      # booked while the clock was ahead: not done yet
        st["days"].pop(key)
    ds = day_state(st, day.isoformat())
    heat = heat_needed(st, load_temp)
    kind, reason, extra_from = None, "done", None
    today = day_state(st, this.isoformat())
    for key, old in st["days"].items():
        if key < day.isoformat() and old.get("manual") == "pending":             # its window is over
            old["manual"] = "expired"
            LOGGER.info("DHW: manual charge not started before the window ended – expired")
    if not ds["mandatory_done"]:
        kind, reason = ("mandatory", "mandatory_open") if heat >= MIN_HEAT_KWH else (None, "tank_warm")
    elif ds.get("manual") == "pending":                                # 0.61.0: dashboard button
        kind, reason = ("manual", "manual_requested") if heat >= MIN_HEAT_KWH else (None, "tank_warm")
    elif ds["charges"] < int(config.DHW_MAX_CHARGES_PER_DAY) and not ds["extra_done"] and day == this:
        # 0.34.0: the top sensor's learned cooling says when it falls below the threshold
        left_h = (we - local).total_seconds() / 3600.0
        extra_from = cross_h(st, top_temp, now, float(config.DHW_EXTRA_CHARGE_BELOW_C), left_h)
        if extra_from is not None:
            heat_then = heat_needed(st, predict(st, "load", load_temp, now, extra_from))
            if heat_then >= MIN_HEAT_KWH:
                kind = "extra"
                reason = "extra_top_low" if extra_from <= 0 else "extra_predicted"
    return {"kind": kind, "reason": reason, "day": day.isoformat(), "window_start": ws, "window_end": we,
            "heat_kwh": round(heat, 3), "extra_from_h": extra_from,
            "charges_today": int(today["charges"]), "manual": today.get("manual")}


# -- charges (start / end from the status sensor) -------------------------------------------
def track(st: Dict[str, Any], now: float, dhw_on: bool, load_temp: Optional[float], outdoor: Optional[float],
          ha: Any = None, freq: Optional[float] = None, known: bool = True) -> Optional[str]:
    """Follow the DHW status; returns "start" / "end" on a change.

    ``freq`` (0.37.0): compressor frequency now – a charge that starts with the compressor at 0 Hz
    is "cold" (from standstill); the first cycle with a frequency above 0 ends its preheat.
    ``known`` (0.108.2): False while the status has been unavailable for longer than it is held, 0.133.2: or hangs on
    "on" – a charge then ends without a known end."""
    run = st.get("run")
    cpr_on = freq is not None and freq > 0.5
    last_seen = (st.get("last_temps") or {}).get("t")      # the previous cycle (learn_drop runs after)
    if dhw_on and not run:
        heat = heat_needed(st, load_temp)
        st["busy_until"] = None
        cold = None if freq is None else not cpr_on
        pre = preheat_at(st, outdoor) if cold else 0.0
        last_on = st.get("cpr_last_on")
        st["run"] = {"start": now, "load_start": load_temp, "ta": outdoor,
                     "planned": bool(st.get("go")),
                     "expected_h": round(pre + heat / rate_at(st, outdoor), 3), "cold": cold,
                     "cpr_on": now if cpr_on else None,
                     "off_h": round((now - float(last_on)) / 3600.0, 2) if cold and last_on else None}
        LOGGER.info("DHW started (%s%s): load sensor %s °C, expected %.2f kWh, about %.0f min",
                    "go" if st["run"]["planned"] else "not planned",
                    ", from standstill: compressor preheat about %.0f min" % (60.0 * pre) if cold else "",
                    load_temp, heat, 60.0 * st["run"]["expected_h"])
        if cpr_on:
            st["cpr_last_on"] = now
        return "start"
    if cpr_on:
        st["cpr_last_on"] = now
    if dhw_on and run and cpr_on and not run.get("cpr_on"):
        run["cpr_on"] = now
        LOGGER.info("DHW: compressor started after %.0f min of preheat", (now - float(run["start"])) / 60.0)
    if not dhw_on and run:
        st["run"] = None
        st["busy_until"] = now + SETTLE_H * 3600.0
        minutes = (now - float(run["start"])) / 60.0
        if minutes < CHARGE_MIN_MINUTES:
            LOGGER.info("DHW ended after %.1f min – too short to count as a charge", minutes)
            return "end"
        day = service_day(_local(float(run["start"]))).isoformat()
        ds = day_state(st, day)
        ds["charges"] += 1
        st["retry"] = None                         # 0.131.0: the missed charge has been made up for
        if ds["mandatory_done"] and ds.get("manual") == "pending":
            ds["manual"] = "done"                  # 0.61.0: a charge by hand fulfils it as well
        elif ds["mandatory_done"]:
            ds["extra_done"] = ds["charges"] >= int(config.DHW_MAX_CHARGES_PER_DAY) or ds["extra_done"]
        ds["mandatory_done"] = True
        if not known:
            LOGGER.info("DHW status unavailable or on for too long – charge counted, not learned")
            return "end"
        if last_seen is not None and now - float(last_seen) > GAP_MAX_H * 3600.0:
            # 0.95.1: the charge ended while FloorTwin or Home Assistant was away – its end is unknown,
            # and the history up to now may hold floor heating after it: counted, not learned
            LOGGER.info("DHW ended during a gap of %.0f min – counted, not learned", (now - float(last_seen)) / 60.0)
            return "end"
        charge = {"start": float(run["start"]), "end": now, "hours": round(minutes / 60.0, 3),
                  "ta": run.get("ta"), "load_start": run.get("load_start"), "load_end": load_temp,
                  "planned": run.get("planned"), "cold": run.get("cold"), "off_h": run.get("off_h")}
        if run.get("cold") is False:
            charge["preheat_h"] = 0.0
        elif run.get("cold") and run.get("cpr_on"):
            charge["preheat_h"] = round((float(run["cpr_on"]) - float(run["start"])) / 3600.0, 3)
        charge.update(measure(ha, float(run["start"]), now))
        st.setdefault("charges", []).append(charge)
        st["charges"] = st["charges"][-LEARN_KEEP:]
        LOGGER.info("DHW charge ended: %.0f min, heat %s kWh, electricity %s kWh, load sensor %s → %s °C",
                    minutes, charge.get("heat_kwh"), charge.get("el_kwh"), run.get("load_start"), load_temp)
        return "end"
    return None


def measure(ha: Any, start: float, end: float) -> Dict[str, Any]:
    """Heat and electricity of a charge from the HA history (thermal / electric power in W)."""
    out: Dict[str, Any] = {}
    ents = {k: e for k, e in (("heat_kwh", config.THERMAL_POWER_ENTITY),
                              ("el_kwh", config.POWER_CONSUMPTION_ENTITY)) if e}
    if ha is None or not ents or not hasattr(ha, "get_history_bulk"):
        return out
    try:
        raw = ha.get_history_bulk(list(ents.values()), datetime.fromtimestamp(start - 900, tz=timezone.utc),
                                  datetime.fromtimestamp(end, tz=timezone.utc), timeout=20) or []
    except Exception:
        LOGGER.debug("DHW history unavailable", exc_info=True)
        return out
    by_entity: Dict[str, list] = {}
    for series in raw:
        for row in series or []:
            eid = row.get("entity_id") or (series[0].get("entity_id") if series else None)
            try:
                t = datetime.fromisoformat(str(row.get("last_changed") or row.get("last_updated"))
                                           .replace("Z", "+00:00")).timestamp()
                by_entity.setdefault(eid, []).append((t, float(row.get("state"))))
            except (TypeError, ValueError):
                continue
    for key, eid in ents.items():
        pts = by_entity.get(eid) or []
        if key == "heat_kwh":                       # 0.77.0: tank heat and the defrosts' floor heat apart
            pos, neg = integrate(pts, start, end, part="pos"), integrate(pts, start, end, part="neg")
            if pos is not None and pos > 0:
                out["heat_kwh"] = round(pos, 3)
            if neg is not None:
                out["floor_kwh"] = round(neg, 3)
            continue
        kwh = integrate(pts, start, end)
        if kwh is not None and kwh > 0:
            out[key] = round(kwh, 3)
    return out


def integrate(points: Sequence[tuple], start: float, end: float, part: Optional[str] = None) -> Optional[float]:
    """kWh of a power series in W held between changes, over [start, end).

    ``part`` (0.77.0): "pos" integrates only the positive values, "neg" only the negative ones."""
    if part == "pos":
        points = [(ts, max(0.0, v)) for ts, v in points]
    elif part == "neg":
        points = [(ts, min(0.0, v)) for ts, v in points]
    pts = sorted(points)
    if not pts or end <= start:
        return None
    total, cur = 0.0, None
    for ts, v in pts:
        if ts <= start:
            cur = v
    t_prev = start
    for ts, v in pts:
        if ts <= start:
            continue
        if ts >= end:
            break
        if cur is not None:
            total += cur * (ts - t_prev)
        cur, t_prev = v, ts
    if cur is not None:
        total += cur * (end - t_prev)
    return total / 3.6e6


# -- planning ------------------------------------------------------------------------------
def occupancy(start_h: float, dur_h: float, H: int) -> List[float]:
    """Share of each plan hour (block h = [now+h, now+h+1)) taken by a charge."""
    out = []
    for h in range(H):
        out.append(round(max(0.0, min(h + 1.0, start_h + dur_h) - max(float(h), start_h)), 4))
    return out


def prepare(st: Dict[str, Any], now: float, dem: Dict[str, Any], ta_hourly: Sequence[float], H: int,
            dhw_on: bool, load_temp: Optional[float], running: Optional[bool] = None,
            heat_cop: Optional[Sequence[float]] = None) -> Dict[str, Any]:
    """Fixed DHW (running / go issued) and the start candidates of the due charge for the plan.

    0.37.0: with the compressor frequency known, a charge from standstill first preheats the
    compressor (``preheat_at``): the floor is blocked for that time too, but no heat goes into the
    tank.  Each start then has two candidates – "warm" (compressor already running, only allowed
    where the plan runs the floor right before) and "cold" (from standstill: preheat + charge and a
    compressor start).  Starts lie on full clock hours (plus the first possible start), so the same
    start keeps its time from one cycle to the next; the start chosen before (``st["choice"]``) is
    marked ``kept`` and the plan only leaves it for a clearly cheaper one.

    ``heat_cop`` (0.77.0): heating COP per plan hour.  Each candidate gets ``floor_el_kwh``: the
    electricity to heat back what its defrosts take from the floor (``floor_draw_kw`` ÷ heating
    COP); :func:`candidate_cost` adds it to the charge."""
    ta = [float(v) for v in ta_hourly] or [0.0]

    def t_at(h: float) -> float:
        return ta[min(len(ta) - 1, max(0, int(h)))]

    def el_of(occ: Sequence[float], rate: float) -> List[float]:
        return [round(o * rate / cop_at(st, t_at(k)), 4) if o > 0 else 0.0 for k, o in enumerate(occ)]

    hc = [float(v) for v in (heat_cop or []) if v is not None and float(v) > 0.5]

    def floor_el_of(occ: Sequence[float]) -> List[float]:
        if not hc:
            return [0.0] * len(occ)
        return [round(o * floor_draw_kw(st, t_at(k)) / hc[min(len(hc) - 1, k)], 4) if o > 0 else 0.0
                for k, o in enumerate(occ)]

    out: Dict[str, Any] = {"fixed_occ": [0.0] * H, "fixed_el_kwh": [0.0] * H, "candidates": [],
                           "kind": dem.get("kind"), "reason": dem.get("reason")}
    run, go = st.get("run"), st.get("go")
    rate0 = rate_at(st, t_at(0))

    def fixed(pre: float, charge: float, **info) -> Dict[str, Any]:
        occ = occupancy(0.0, pre + charge, H)
        heat_occ = occupancy(pre, charge, H)
        out.update(fixed_occ=occ, fixed_heat_occ=heat_occ, fixed_el_kwh=el_of(heat_occ, rate0),
                   fixed_rate_kw=round(rate0, 3), preheat_h=round(pre, 3), **info)
        return out

    if dhw_on and run:
        elapsed = (now - float(run["start"])) / 3600.0
        pre_rest = 0.0
        if run.get("cold") and not run.get("cpr_on"):        # still preheating: the charge has not begun
            pre_rest = max(5.0 / 60.0, preheat_at(st, run.get("ta")) - elapsed)
        if load_temp is not None and config.DHW_LOAD_TEMP_ENTITY:
            rest = heat_needed(st, load_temp) / rate0
        else:
            rest = float(run.get("expected_h") or 0.0) - elapsed - pre_rest
        rest = float(np.clip(rest, 5.0 / 60.0, DUR_RANGE_H[1]))
        return fixed(pre_rest, rest, running=True, remaining_h=round(pre_rest + rest, 3),
                     preheating=bool(pre_rest > 0))
    if go:                                          # go issued, the heat pump has not switched yet
        dur = float(np.clip(dem["heat_kwh"] / rate0, *DUR_RANGE_H))
        pre = 0.0 if running else preheat_at(st, t_at(0))
        return fixed(pre, dur, go=True, duration_h=round(pre + dur, 3))
    if not dem.get("kind"):
        return out
    now_dt = datetime.fromtimestamp(now, tz=timezone.utc)
    ws_h = (dem["window_start"] - now_dt).total_seconds() / 3600.0
    we_h = (dem["window_end"] - now_dt).total_seconds() / 3600.0
    first = max(0.0, ws_h)
    if dem.get("kind") == "extra" and dem.get("extra_from_h"):
        first = max(first, float(dem["extra_from_h"]))   # not before the top sensor is below the threshold
    again = retry(st, dem.get("day"))
    if again:                                       # 0.131.0: a go without a charge – not at once again
        at_h = (float(again["at"]) - now) / 3600.0
        dur0 = float(np.clip(dem["heat_kwh"] / rate0, *DUR_RANGE_H)) + (0.0 if running else preheat_at(st, t_at(0)))
        first = max(first, min(at_h, max(at_h - (RETRY_H - RETRY_MIN_H), we_h - dur0)))
    if first >= H or first >= we_h:
        return out
    local = _local(now)
    frac = (local.minute * 60 + local.second) / 3600.0      # hours since the last full clock hour
    # 0.39.0: quarter-hour starts in the next QUARTER_START_H hours (15-min prices), full clock
    # hours beyond; the start is re-planned every cycle, so it gets finer as it comes closer
    grid = sorted({k / 4.0 for k in range(1, int(QUARTER_START_H * 4) + 1)} | {float(k) for k in range(1, H + 2)})
    starts = [first] + [k - frac for k in grid if k - frac > first + QUARTER_MIN_GAP_H and k - frac < H
                        and (k - frac <= QUARTER_START_H + 1e-6 or abs(k - round(k)) < 1e-9)]
    keep = (st.get("choice") or {}).get("start")
    cands = []
    for s in starts:
        rate = rate_at(st, t_at(s))
        # 0.34.0: heat at the start, from the learned cooling of the load sensor
        heat = heat_needed(st, predict(st, "load", load_temp, now, s)) if load_temp is not None else dem["heat_kwh"]
        dur = float(np.clip(heat / rate, *DUR_RANGE_H))
        if s > first and s + dur > we_h + 1e-6:
            break
        pre = preheat_at(st, t_at(s))
        kept = keep is not None and (abs(now + s * 3600.0 - float(keep)) <= KEEP_MATCH_S
                                     or (s == first and float(keep) <= now + KEEP_MATCH_S))   # 0.55.2: arrived
        base = {"start_h": round(s, 4), "heat_kwh": round(heat, 3), "charge_h": round(dur, 3)}
        if kept:
            base["kept"] = True
        occ = occupancy(s, dur, H)
        if pre > 0:
            warm = dict(base, variant="warm", duration_h=round(dur, 3), occ=occ, heat_occ=occ,
                        el_kwh=el_of(occ, rate), floor_el_kwh=floor_el_of(occ), preheat_h=0.0)
            if running and s <= 1e-6:
                warm["warm_now"] = True             # 0.39.1: compressor runs now – no preheat
            cands.append(warm)
            occ_c = occupancy(s, pre + dur, H)
            heat_c = occupancy(s + pre, dur, H)
            cands.append(dict(base, variant="cold", duration_h=round(pre + dur, 3), occ=occ_c, heat_occ=heat_c,
                              el_kwh=el_of(heat_c, rate), floor_el_kwh=floor_el_of(heat_c), preheat_h=round(pre, 3)))
        else:
            cands.append(dict(base, duration_h=round(dur, 3), occ=occ, el_kwh=el_of(occ, rate),
                              floor_el_kwh=floor_el_of(occ)))
        if s + dur >= we_h - 1e-6:                  # no later start fits: this one is the last
            break
    if keep is not None and float(keep) - now <= LOCK_H * 3600.0 and any(c.get("kept") for c in cands):
        cands = [c for c in cands if c.get("kept")]          # 0.55.2: locked
        out["locked"] = True
    out["candidates"] = cands
    return out


def _overlap(a: float, b: float, lo: float, hi: float) -> float:
    return max(0.0, min(b, hi) - max(a, lo))


def candidate_cost(cand: Dict[str, Any], prices: Sequence[float], surplus: Sequence[float],
                   feed_in: float, prices_q: Optional[Sequence[float]] = None) -> float:
    """Electricity cost of a charge [€]; PV surplus of the occupied time counts at the feed-in tariff.

    ``prices_q`` (0.39.0): price per 15-min slot from now.  The charge's electricity of each block
    (``el_kwh``) is spread over the quarters it charges in, so a start at :45 pays the quarters it
    really uses.

    0.77.0: ``floor_el_kwh`` – the electricity to heat back what the charge's defrosts take from the
    floor – is paid at the hour's price as well (heating electricity, after the charge)."""
    floor = 0.0
    for k, el in enumerate(cand.get("floor_el_kwh") or []):
        if el > 0 and k < len(prices):
            floor += float(prices[k]) * float(el)
    if prices_q:
        start = float(cand.get("start_h") or 0.0)
        pre = float(cand.get("preheat_h") or 0.0)
        charge = float(cand.get("charge_h") or cand.get("duration_h") or 0.0)
        a, b = start + pre, start + pre + charge
        heat_occ = cand.get("heat_occ") or cand["occ"]
        cost = 0.0
        for k, el in enumerate(cand["el_kwh"]):
            if el <= 0 or heat_occ[k] <= 0:
                continue
            per_h = float(el) / float(heat_occ[k])              # electricity per charging hour in block k
            sur = max(0.0, float(surplus[k] if k < len(surplus) else 0.0))
            for qi in range(4):
                lo = k + qi * 0.25
                share = _overlap(a, b, lo, lo + 0.25)
                if share <= 0:
                    continue
                e = per_h * share
                pv = min(e, sur * share)            # 0.95.1: PV of the charging minutes only, not the preheat
                idx = 4 * k + qi
                pr = float(prices_q[idx]) if idx < len(prices_q) else float(prices[k] if k < len(prices) else 0.0)
                cost += pr * (e - pv) + feed_in * pv
        return cost + floor
    cost = floor
    for k, el in enumerate(cand["el_kwh"]):
        if el <= 0 or k >= len(prices):
            continue
        occ = (cand.get("heat_occ") or cand["occ"])[k]          # 0.95.1: the charging part of the hour
        pv = min(el, max(0.0, float(surplus[k] if k < len(surplus) else 0.0)) * occ)
        cost += float(prices[k]) * (el - pv) + feed_in * pv
    return cost


def cheapest(prep: Dict[str, Any], prices: Sequence[Optional[float]], surplus: Sequence[float],
             prices_q: Optional[Sequence[float]] = None, runs: Optional[Sequence[bool]] = None) -> Optional[int]:
    """Index of the cheapest start with controller C.  ``runs`` (0.141.0): the compressor runs in that hour from now,
    by controller C's forecast.  A charge right after such an hour is no start from standstill; before, every later
    charge paid one, so "now" nearly always looked cheapest while the heat pump was running."""
    def warm(c: Dict[str, Any]) -> bool:
        h = int(float(c["start_h"]) - 1e-6)
        return bool(c.get("warm_now") or (c["start_h"] > 1e-6 and runs is not None and h < len(runs) and runs[h]))

    cands = prep.get("candidates") or []
    if not cands:
        return None
    known = [float(p) for p in prices if p is not None]
    fill = float(np.mean(known)) if known else 0.30
    pr = [float(p) if p is not None else fill for p in prices]
    costs = [candidate_cost(c, pr, surplus, float(config.FEED_IN_TARIFF_EUR_KWH), prices_q)
             - (KEEP_EUR if c.get("kept") else 0.0)
             + (1e6 if c.get("variant") == "warm" and not warm(c) else 0.0)
             # 0.39.1: from standstill costs a compressor start, as in the plan (U_j)
             + (float(config.STORAGE_START_COST_EUR) if c.get("variant") == "cold" else 0.0)
             for c in cands]
    # 0.141.0: among equally cheap starts the first one, not the one the rounding of the electricity per hour favours
    return next(i for i, v in enumerate(costs) if v <= min(costs) + 0.001)


def ranked(prep: Dict[str, Any], prices: Sequence[Optional[float]], surplus: Sequence[float],
           now: float, n: int = 3, prices_q: Optional[Sequence[float]] = None) -> List[Dict[str, Any]]:
    """The ``n`` cheapest starts (cost of the charge alone, cold variant) for the log (0.37.0)."""
    known = [float(p) for p in prices if p is not None]
    fill = float(np.mean(known)) if known else 0.30
    pr = [float(p) if p is not None else fill for p in prices]
    rows = []
    for c in prep.get("candidates") or []:
        if c.get("variant") == "warm" and not c.get("warm_now"):
            continue
        if c.get("variant") == "cold" and any(w.get("warm_now") and w["start_h"] == c["start_h"]
                                              for w in prep.get("candidates") or []):
            continue                                 # 0.39.1: the compressor runs – show the warm start
        t = _local(now + float(c["start_h"]) * 3600.0).strftime("%H:%M")
        rows.append({"start": t, "eur": round(candidate_cost(c, pr, surplus, float(config.FEED_IN_TARIFF_EUR_KWH), prices_q), 3),
                     "kept": bool(c.get("kept"))})
    return sorted(rows, key=lambda r: r["eur"])[:n]


def precharge_k(start_h: Optional[float], duration_h: float, power_kw: float, cs: float) -> float:
    """Screed target raise for controller C before a planned charge [K]."""
    if start_h is None or start_h <= 0 or start_h > PRECHARGE_LEAD_H or cs <= 0:
        return 0.0
    return float(min(PRECHARGE_MAX_K, max(0.0, duration_h * max(0.0, power_kw)) / cs))


def precharge_kw(last_kw: float, steady_kw: float) -> float:
    """Heat the floor misses during the charge [kW].

    ``last_kw``: controller C's demand right before the pre-charge began.  It holds for up to 3 h, although it may
    come from catching up after a pause.  ``dhw_precharge_steady`` (0.130.0, under trial): the demand that holds
    the target at the outdoor temperature and gains of the next hours, new in every cycle."""
    return float(steady_kw) if config.DHW_PRECHARGE_STEADY else float(last_kw)


# -- go output ------------------------------------------------------------------------------
def retry(st: Dict[str, Any], day: Optional[str]) -> Optional[Dict[str, Any]]:
    """The missed charge of ``day`` (0.131.0): ``since`` first go, ``at`` earliest next start, ``n`` goes in vain."""
    r = st.get("retry")
    return r if isinstance(r, dict) and r.get("day") == day and r.get("at") else None


def go_step(st: Dict[str, Any], now: float, dhw_on: bool, start_now: bool, dem: Dict[str, Any], allowed: bool,
            load_temp: Optional[float] = None, top_temp: Optional[float] = None) -> Optional[str]:
    """Advance the go output; returns an event ("go", "done", "retry", "no_demand") or None."""
    g = st.get("go")
    if g:
        if dhw_on:
            g["seen_on"] = True
        if g.get("seen_on") and not dhw_on:
            st["go"] = None
            return "done"
        if not g.get("seen_on") and now - float(g["since"]) >= float(config.DHW_GO_MINUTES) * 60.0:
            st["go"] = None
            day = g.get("day") or service_day(_local(now)).isoformat()
            if heat_needed(st, load_temp) >= MIN_HEAT_KWH and (top_temp is None or float(top_temp) < float(config.DHW_EXTRA_CHARGE_BELOW_C)):
                before = retry(st, day) or {}
                st["retry"] = {"day": day, "since": before.get("since") or g["since"], "at": now + RETRY_H * 3600.0,
                               "n": int(before.get("n") or 0) + 1}
                LOGGER.warning("DHW go ended after %s min without a charge although the tank needs heat (load %s, top %s °C) – "
                               "another %s charge is planned from %s on", config.DHW_GO_MINUTES, load_temp, top_temp,
                               g.get("kind"), _local(st["retry"]["at"]).strftime("%H:%M"))
                return "retry"
            st["retry"] = None
            ds = day_state(st, day)
            if g.get("kind") == "manual":
                ds["manual"] = "no_demand"
            else:
                ds["extra_done" if g.get("kind") == "extra" else "mandatory_done"] = True
            LOGGER.info("DHW go ended after %s min without a charge – no demand (%s)", config.DHW_GO_MINUTES,
                        g.get("kind"))
            return "no_demand"
        return None
    if start_now and allowed and not dhw_on and dem.get("kind"):
        st["go"] = {"since": now, "kind": dem["kind"], "day": dem["day"], "seen_on": False}
        LOGGER.info("DHW go: %s charge, %.2f kWh", dem["kind"], dem["heat_kwh"])
        return "go"
    return None


def go_value(on: bool) -> str:
    on_v, off_v = FORMATS.get(str(config.DHW_GO_FORMAT), FORMATS["on_off"])
    return on_v if on else off_v
