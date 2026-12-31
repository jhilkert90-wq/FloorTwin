"""Hot water calibration from the Home Assistant history (0.34.0).

One job learns everything the hot water planning uses, from the last ``CALIB_DAYS`` days:

* the **charges** (start / end from ``dhw_status_entity``; heat and electricity integrated from
  ``thermal_power_entity`` / ``power_consumption_entity`` – since 0.77.0 the positive heat as
  ``heat_kwh`` and the negative heat of defrosts, taken from the floor, as ``floor_kwh``; outdoor;
  load sensor at start and end) –
  they give the heat rate, the DHW COP and the tank volume (``dhw.rate_at`` / ``cop_at`` /
  ``volume_l``);
* the **cooling of the tank** per hour of the day for the load and the top sensor [K/h] (tapping and
  losses, hours with or right after a charge left out) – it predicts when the top sensor falls below
  ``dhw_extra_charge_below_c`` and how much heat a charge needs at its planned start.

It runs in a background thread: once when nothing is calibrated yet, every night at ``NIGHT_TIME``,
and when the dashboard asks (button *Warmwasser kalibrieren*).  The result file is taken over by
the control loop in its next cycle (:func:`merge`), which replaces the learned values.
"""

from __future__ import annotations

import bisect
import json
import logging
import os
import threading
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional

import numpy as np

from . import config, history_overlay

LOGGER = logging.getLogger(__name__)

RESULT_FILE = "dhw_calibration.json"
FLAG_FILE = "dhw_calibrate"
CALIB_DAYS = 30
NIGHT_TIME = (3, 40)            # local; after the nightly fit
RETRY_S = 3600.0
RULES = 2                       # 0.77.0: charges split into tank heat and floor heat – recalibrate once
SETTLE_H = 1.0                  # hours after a charge start that are left out of the cooling
MIN_SAMPLES = 3
DROP_RANGE = (-1.0, 6.0)        # K/h


def _dir() -> str:
    from . import fit
    return fit.data_dir()


def entities() -> Dict[str, str]:
    m = {"dhw": config.DHW_STATUS_ENTITY, "load": config.DHW_LOAD_TEMP_ENTITY, "top": config.DHW_TOP_TEMP_ENTITY,
         "heat_w": config.THERMAL_POWER_ENTITY, "el_w": config.POWER_CONSUMPTION_ENTITY,
         "outdoor": config.OUTDOOR_TEMP_ENTITY, "cpr": config.HP_COMPRESSOR_FREQUENCY_ENTITY}
    return {k: str(v) for k, v in m.items() if v}


def configured() -> bool:
    return bool(config.DHW_PLAN_ENABLED) and "dhw" in entities()


def request() -> None:
    """Dashboard: calibrate in the next cycle."""
    os.makedirs(_dir(), exist_ok=True)
    with open(os.path.join(_dir(), FLAG_FILE), "w", encoding="utf-8") as fh:
        fh.write(datetime.now(timezone.utc).isoformat())


def requested() -> bool:
    return os.path.exists(os.path.join(_dir(), FLAG_FILE))


# -- pure evaluation (testable) ---------------------------------------------------------------
def _held(series: List[tuple], t: float) -> Optional[float]:
    """Last known value at ``t`` (``series`` sorted, values without None)."""
    i = bisect.bisect_right(series, t, key=lambda x: x[0])
    return series[i - 1][1] if i > 0 else None


def _window(series: List[tuple], a: float, b: float) -> List[tuple]:
    i = max(0, bisect.bisect_right(series, a, key=lambda x: x[0]) - 1)
    j = bisect.bisect_left(series, b, key=lambda x: x[0])
    return series[i:j]


def _integrate_kwh(series: List[tuple], a: float, b: float, part: Optional[str] = None) -> Optional[float]:
    from .dhw import integrate
    pts = _window(series, a, b)
    return integrate(pts, a, b, part=part) if pts else None


def _mean(series: List[tuple], a: float, b: float) -> Optional[float]:
    vals = [v for t, v in _window(series, a, b) if a <= t < b]
    if vals:
        return float(np.mean(vals))
    return _held(series, a)


def preheat(cpr: List[tuple], a: float, b: float) -> Dict[str, Any]:
    """Charge [a, b): from standstill ("cold": compressor at 0 Hz at the start), the preheat time until
    the frequency first rises above 0, and the hours the compressor stood before."""
    f0 = _held(cpr, a + 1.0)
    if f0 is None:
        return {}
    if f0 > 0.5:
        return {"cold": False, "preheat_h": 0.0}
    out: Dict[str, Any] = {"cold": True}
    on = next((t for t, v in _window(cpr, a, b) if a <= t < b and v > 0.5), None)
    if on is not None:
        out["preheat_h"] = round((on - a) / 3600.0, 3)
    before = [(t, v) for t, v in _window(cpr, a - 7 * 86400.0, a) if t < a]
    k = next((i for i in range(len(before) - 1, -1, -1) if before[i][1] > 0.5), None)
    if k is not None and k + 1 < len(before):
        out["off_h"] = round((a - before[k + 1][0]) / 3600.0, 2)      # since the compressor stopped
    return out


def evaluate(events: Dict[str, List[tuple]], since: float, until: float) -> Dict[str, Any]:
    """Charges and cooling profiles from history events {key: [(epoch, value)]} over [since, until)."""
    from .blocking import MAX_ON_H
    from .dhw import CHARGE_MIN_MINUTES
    s = {k: sorted((float(t), v) for t, v in (v or []) if t is not None and v is not None)
         for k, v in events.items()}
    dhw_ev = s.get("dhw") or []
    runs, start = [], None
    for t, v in dhw_ev:
        on = bool(v) and v > 0.5
        if on and start is None:
            start = t
        elif not on and start is not None:
            runs.append((start, t))
            start = None
    charges = []
    for a, b in runs:
        if b <= since or a >= until or (b - a) / 60.0 < CHARGE_MIN_MINUTES or (b - a) / 3600.0 > MAX_ON_H:
            continue                                       # 0.133.2: a status that hung for hours is no charge
        c: Dict[str, Any] = {"start": a, "end": b, "hours": round((b - a) / 3600.0, 3), "planned": None,
                             "source": "history"}
        if s.get("heat_w"):                                # 0.77.0: tank heat and the defrosts' floor heat apart
            q = _integrate_kwh(s["heat_w"], a, b, part="pos")
            if q:
                c["heat_kwh"] = round(q, 3)
            fl = _integrate_kwh(s["heat_w"], a, b, part="neg")
            if fl is not None:
                c["floor_kwh"] = round(fl, 3)
        if s.get("el_w"):
            e = _integrate_kwh(s["el_w"], a, b)
            if e:
                c["el_kwh"] = round(e, 3)
        if s.get("outdoor"):
            ta = _mean(s["outdoor"], a, b)
            c["ta"] = None if ta is None else round(ta, 1)
        if s.get("cpr"):                                   # 0.37.0: compressor preheat from standstill
            c.update(preheat(s["cpr"], a, b))
        if s.get("load"):
            c["load_start"] = _held(s["load"], a)
            c["load_end"] = _held(s["load"], b + 300.0)       # the sensor settles a few minutes later
        charges.append(c)
    busy = [(a - 300.0, b + SETTLE_H * 3600.0) for a, b in runs]
    profiles: Dict[str, Any] = {}
    for key in ("load", "top"):
        ser = s.get(key) or []
        if not ser:
            continue
        by_hour: Dict[int, List[float]] = {}
        t = since - since % 3600.0
        while t + 3600.0 <= until:
            a, b = t, t + 3600.0
            t = b
            if any(x < b and y > a for x, y in busy):
                continue
            ta_, tb_ = _held(ser, a), _held(ser, b)
            if ta_ is None or tb_ is None:
                continue
            h = datetime.fromtimestamp(a, tz=timezone.utc).astimezone().hour
            by_hour.setdefault(h, []).append(float(np.clip(ta_ - tb_, *DROP_RANGE)))
        allv = [v for vs in by_hour.values() for v in vs]
        if len(allv) < MIN_SAMPLES:
            continue
        overall = float(np.median(allv))
        profiles[key] = [round(float(np.median(by_hour[h])) if len(by_hour.get(h, [])) >= MIN_SAMPLES
                               else overall, 3) for h in range(24)]
        profiles[key + "_samples"] = len(allv)
    return {"charges": charges, "drop": profiles}


# -- job ---------------------------------------------------------------------------------------
def calibrate(ha_client: Any, now: Optional[datetime] = None, since: Optional[datetime] = None) -> Dict[str, Any]:
    """Learn the DHW behaviour from the history (``CALIB_DAYS``; 0.40.0: from ``since`` after an import).

    0.41.3: without ``since`` the regular run also starts at the applied import, and it sees all
    day classes (summer charges are DHW data too), like the import job."""
    from .fit import import_start
    if since is None:
        s0 = import_start("dhw")
        since = s0.to_pydatetime() if s0 is not None else None
    if "dhw" in history_overlay.separated():              # 0.108.0: Home Assistant alone, the fit window
        since = (now or datetime.now(timezone.utc)) - timedelta(days=int(config.TWO_NODE_FIT_WINDOW_DAYS))
    with history_overlay.area("dhw"), history_overlay.day_classes(history_overlay.ALL_CLASSES):
        return _calibrate(ha_client, now, since)


def _calibrate(ha_client: Any, now: Optional[datetime], since: Optional[datetime]) -> Dict[str, Any]:
    from .fit import parse_history
    now = now or datetime.now(timezone.utc)
    ents = entities()
    end = now
    start = end - timedelta(days=CALIB_DAYS)
    if since is not None:
        start = min(start, since)
    merged: Dict[str, Dict[float, Any]] = {k: {} for k in ents}
    t = start
    while t < end:
        t_end = min(end, t + timedelta(days=1))
        raw = ha_client.get_history_bulk(list(ents.values()), t - timedelta(hours=3), t_end, timeout=300)
        if raw is None:
            return _write({"status": "error", "reason": f"history request failed at {t.isoformat()}"})
        for key, rows in parse_history(raw, ents).items():
            for ts, v in rows:
                merged[key][ts.timestamp()] = v
        t = t_end
    events = {k: sorted(v.items()) for k, v in merged.items()}
    res = evaluate(events, start.timestamp(), end.timestamp())
    out = {"status": "ok", "rules": RULES, "at": now.isoformat(timespec="seconds"), "from": start.isoformat(timespec="seconds"),
           "until": end.isoformat(timespec="seconds"), "days": CALIB_DAYS, **res}
    LOGGER.info("DHW calibration: %d charges, cooling profiles %s (%s .. %s)", len(res["charges"]),
                sorted(k for k in res["drop"] if not k.endswith("_samples")), out["from"], out["until"])
    return _write(out)


def _write(out: Dict[str, Any]) -> Dict[str, Any]:
    os.makedirs(_dir(), exist_ok=True)
    path = os.path.join(_dir(), RESULT_FILE)
    with open(path + ".tmp", "w", encoding="utf-8") as fh:
        json.dump(out, fh, default=float)
    os.replace(path + ".tmp", path)
    return out


def merge(st: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """Control loop: take a finished calibration over (it replaces charges and cooling profiles)."""
    from .dhw import LEARN_KEEP
    path = os.path.join(_dir(), RESULT_FILE)
    try:
        with open(path, encoding="utf-8") as fh:
            res = json.load(fh)
    except (OSError, ValueError):
        return None
    try:
        os.remove(path)
    except OSError:
        pass
    info = {k: res.get(k) for k in ("status", "rules", "at", "from", "until", "days", "reason")}
    if res.get("status") != "ok":
        st["calib"] = dict(st.get("calib") or {}, last_error=info)
        return info
    charges = list(res.get("charges") or [])
    until = datetime.fromisoformat(res["until"]).timestamp() if res.get("until") else 0.0
    charges += [c for c in (st.get("charges") or []) if float(c.get("start") or 0) >= until]   # booked meanwhile
    st["charges"] = charges[-LEARN_KEEP:]
    drop = res.get("drop") or {}
    st["drop"] = {k: v for k, v in drop.items() if not k.endswith("_samples")}
    info.update(charges=len(res.get("charges") or []),
                samples={k[:-8]: v for k, v in drop.items() if k.endswith("_samples")})
    st["calib"] = info
    return info


_LOCK = threading.Lock()
_THREAD: Optional[threading.Thread] = None
_LAST_TRY: Optional[float] = None


def due(st: Dict[str, Any], now_local: datetime) -> bool:
    """Calibration wanted: asked by the dashboard, never done, or the nightly run."""
    if requested():
        return True
    calib = st.get("calib") or {}
    if not calib.get("at") or calib.get("rules") != RULES:
        return True
    last = datetime.fromisoformat(calib["at"]).astimezone(now_local.tzinfo)
    night = now_local.replace(hour=NIGHT_TIME[0], minute=NIGHT_TIME[1], second=0, microsecond=0)
    return now_local >= night and not night <= last <= now_local + timedelta(hours=1)      # or done "in the future"


def maybe_start(ha_client: Any, st: Dict[str, Any], now_local: datetime) -> bool:
    global _THREAD, _LAST_TRY
    if not configured() or (_THREAD is not None and _THREAD.is_alive()) or not due(st, now_local):
        return False
    asked = requested()
    now = now_local.timestamp()
    if not asked and _LAST_TRY is not None and 0.0 <= now - _LAST_TRY < RETRY_S:
        return False
    with _LOCK:
        _LAST_TRY = now
        if asked:
            try:
                os.remove(os.path.join(_dir(), FLAG_FILE))
            except OSError:
                pass

        def _run():
            try:
                calibrate(ha_client)
            except Exception:                    # pragma: no cover - logged, never fatal
                LOGGER.exception("DHW calibration failed")

        _THREAD = threading.Thread(target=_run, name="dhw-calibration", daemon=True)
        _THREAD.start()
    return True


def running() -> bool:
    return _THREAD is not None and _THREAD.is_alive()
