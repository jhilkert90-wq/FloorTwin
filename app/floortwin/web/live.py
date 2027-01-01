"""Live values for the pages (0.120.0, owner: "always the live data, not snapshots of the cycle").

:func:`row` gives the newest cycle row with everything that is measured replaced by its value in Home Assistant now:
temperatures, heat, PV, frequency, degree minutes, hot water, defrost and its countdown.  The limit in force and the
account of the running heating window come from the minute loop (:mod:`floortwin.livefile`).  What only a cycle works
out (plan, targets, screed, reasons) stays, and ``ts`` stays the cycle's time; ``live["ts"]`` is the time of the
values.  Without Home Assistant the row is the logged one.
"""

from __future__ import annotations

import logging
import time
from datetime import datetime, timezone
from typing import Any, Dict, Optional

from .. import blocking, config, dfprofile, livefile, standstill
from ..ha import HAClient
from ..hpdrive import read_start_estimate
from ..hpprofile import RUNNING_HZ
from ..observer import num, read_measurement
from .data import current, last_cycle

LOGGER = logging.getLogger(__name__)
MEASURED = ("room", "outdoor", "outlet", "inlet", "power_kw", "flow_lpm", "fire_temp", "wind")


def states() -> Optional[Dict[str, Any]]:
    from .setup import live_states
    return live_states()


def row() -> Optional[Dict[str, Any]]:
    """The newest cycle with the values of now."""
    return overlay(last_cycle())


def current_live() -> tuple:
    """:func:`data.current` with the values of now."""
    r, prev = current()
    return overlay(r), prev


def overlay(r: Optional[Dict[str, Any]], now: Optional[float] = None) -> Optional[Dict[str, Any]]:
    if not r:
        return r
    sts = states()
    if not sts:
        return r
    try:
        return _overlay(r, sts, time.time() if now is None else float(now))
    except Exception:                                            # noqa: BLE001 - the logged row is always right
        LOGGER.warning("Live values failed", exc_info=True)
        return r


def value(sts: Dict[str, Any], entity: str) -> Optional[float]:
    return num(HAClient.get_state(entity, sts)) if entity else None


def _overlay(r: Dict[str, Any], sts: Dict[str, Any], now: float) -> Dict[str, Any]:
    out = dict(r)
    if isinstance(r.get("status_hangs"), dict):                  # 0.133.2: the control takes these as off
        sts = {**sts, **{e: dict(sts.get(e) or {}, state="off") for e in r["status_hangs"]}}
    sts = {**sts, **{e: dict(sts.get(e) or {}, state="unavailable") for e in standstill.left_out(r)}}         # 0.134.0
    m = read_measurement(HAClient, sts, now)
    meas = dict(r.get("meas") or {})
    for k in MEASURED:
        if getattr(m, k) is not None:
            meas[k] = getattr(m, k)
    if value(sts, config.PV_POWER_ENTITY) is not None:
        meas["pv_kw"] = m.pv_kw
    if config.SUN_PROTECTION_ENTITY and HAClient.get_state(config.SUN_PROTECTION_ENTITY, sts, is_binary=True) is not None:
        meas["sun"] = m.sun
    known = {e for e in config.blocking_entities() if HAClient.get_state(e, sts, is_binary=True) is not None}
    if config.DHW_STATUS_ENTITY in known:
        meas["dhw"] = m.dhw
    out["meas"] = meas
    if known:
        logged = r.get("blocking") or []
        logged = logged if isinstance(logged, list) else [logged]
        out["blocking"] = (blocking.blocking_reasons(HAClient, sts) + [e for e in logged if e not in known]) or None

    hz = value(sts, config.HP_COMPRESSOR_FREQUENCY_ENTITY)
    hz = None if hz is None else int(round(hz))
    est = read_start_estimate(sts) or {}
    out["live"] = {"ts": datetime.fromtimestamp(now, tz=timezone.utc).isoformat(timespec="seconds"), "hz": hz,
                   "gm": est.get("gm_now"), "gm_start": est.get("gm_start"),
                   "defrost": config.DEFROST_STATUS_ENTITY in (out["blocking"] or [])
                   if config.DEFROST_STATUS_ENTITY in known else None}
    df = dfprofile.live(sts)
    if df:
        out["defrost_live"] = df
    hp = (r.get("C") or {}).get("hp")
    if hp:
        hp = dict(hp, **{k: est[k] for k in ("gm_now", "gm_start") if est.get(k) is not None})
        if hp.get("phase") == "waiting_for_start" and (hz or 0) > RUNNING_HZ:
            hp["phase"] = "running"
        out["C"] = dict(r["C"], hp=hp)
    dhw = r.get("dhw")
    if dhw:
        temps = {"top_temp": value(sts, config.DHW_TOP_TEMP_ENTITY), "load_temp": value(sts, config.DHW_LOAD_TEMP_ENTITY)}
        out["dhw"] = dict(dhw, **{k: v for k, v in temps.items() if v is not None})
    fire = r.get("fire")
    if fire and not fire.get("held") and m.fire_temp is not None:
        out["fire"] = dict(fire, temp=m.fire_temp)
    if r.get("freqlimit"):
        out["freqlimit"] = _freqlimit(r, hz, meas.get("power_kw"), df or {}, now)
    return out


def _freqlimit(r: Dict[str, Any], hz: Optional[int], power_kw: Optional[float], df: Dict[str, Any],
               now: float) -> Dict[str, Any]:
    fl = dict(r["freqlimit"])
    if hz is not None:
        fl["freq_now_hz"] = hz
    if power_kw is not None:
        fl["delivered_kw"] = round(float(power_kw), 3)
    minute = _minute(r, now)
    if not minute:
        return fl
    fl["tick"] = minute.get("tick") or fl.get("tick")
    if fl.get("status") == "limiting" and minute.get("status") == "limiting" and minute.get("hz") is not None:
        fl["hz"], fl["mode"] = int(minute["hz"]), minute.get("mode") or fl.get("mode")
        if (minute.get("tick") or {}).get("trim_kw") is not None:
            fl["trim_kw"] = minute["tick"]["trim_kw"]
    if fl.get("window"):
        fl["window"] = _window(dict(fl["window"]), (minute.get("window") or {}).get("cur"), df, float(minute["at"]))
    return fl


def _minute(r: Dict[str, Any], now: float) -> Optional[Dict[str, Any]]:
    """The minute loop's values, only when they are newer than the cycle."""
    data = livefile.read(now)
    try:
        return data if data and float(data["at"]) >= datetime.fromisoformat(str(r.get("ts"))).timestamp() else None
    except ValueError:
        return None


def _window(w: Dict[str, Any], cur: Optional[Dict[str, Any]], df: Dict[str, Any], at: float) -> Dict[str, Any]:
    """The heating window's paragraph: length so far, account and time to the defrost as they are now."""
    if not cur or cur.get("losing"):
        return w
    elapsed = max(0.0, at - float(cur["start"])) / 60.0
    w.update(elapsed_min=round(elapsed), miss_kwh=round(float(cur["miss"]), 2))
    if w.get("minutes") is not None:
        left = df.get("minutes_to_defrost")
        w["countdown"] = left is not None
        w["minutes"] = round(elapsed + float(left)) if left is not None else max(int(w["minutes"]), round(elapsed))
    return w


def window_state(fst: Dict[str, Any], now: Optional[float] = None) -> Dict[str, Any]:
    """The frequency limit's state with the running heating window as of the last minute."""
    data = livefile.read(time.time() if now is None else float(now))
    live, w = (data or {}).get("window") or {}, fst.get("window") or {}
    if live.get("t") is None or float(live["t"]) < float(w.get("t") or 0.0):
        return fst
    return dict(fst, window=dict(w, t=live["t"], cur=live.get("cur")))


def point(rows: list) -> Optional[Dict[str, Any]]:
    """The newest of ``rows`` as a row of now, so that the charts reach the present; None without live values."""
    r = overlay(rows[-1]) if rows else None
    return dict(r, ts=r["live"]["ts"]) if r and r.get("live") else None


def rooms_now(block: Dict[str, Any], entities: Dict[str, str]) -> Dict[str, Any]:
    """The room block with the measured temperatures of now; means and errors move by the same amount.  The smoothed
    values, which the control uses, stay those of the cycle."""
    sts = states()
    per = block.get("rooms") or {}
    if not sts or not per:
        return block
    out, moved, weights = dict(block, rooms=dict(per)), 0.0, 0.0
    for name, r in per.items():
        weight = float(r.get("weight") or 0.0)
        now, old = value(sts, entities.get(name) or ""), r.get("temp")
        weights += weight
        if now is None or old is None:
            continue
        step = now - float(old)
        moved += weight * step
        new = {"temp": round(now, 3)}
        if r.get("error_k") is not None:
            new["error_k"] = round(float(r["error_k"]) + step, 3)
        out["rooms"][name] = dict(r, **new)
    ref = value(sts, config.INDOOR_TEMP_ENTITY)
    if ref is not None and block.get("reference") is not None:
        out["reference"] = ref
    for k in ("weighted_mean", "weighted_error_k"):
        if weights > 0 and block.get(k) is not None:
            out[k] = round(float(block[k]) + moved / weights, 3)
    return out


def sensors(view: Dict[str, Any]) -> Dict[str, Any]:
    """Diagnose → Sensoren: the state column as it is now; outages stay those of the last check."""
    sts = states()
    if not sts:
        return view
    rows = []
    for r in view.get("rows") or []:
        s = sts.get(r["entity"]) or {}
        a = s.get("attributes") or {}
        rows.append(dict(r, state=str(s["state"])[:40], unit=a.get("unit_of_measurement")) if s.get("state") is not None else r)
    return dict(view, rows=rows)
