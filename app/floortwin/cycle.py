"""One FloorTwin control cycle.

Order: read states -> climate mode -> observer (always) -> blocking / grace ->
target + price offset -> controller C (or emergency curve) -> safety chain ->
publish -> log -> save.  ``mode: shadow`` computes everything but only writes
``sensor.floortwin_*``; ``mode: active`` also writes the shared sensors and
the outlet setpoint, unless the legacy add-on is still running.
"""

from __future__ import annotations

import json
import math
import logging
import os
import time
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, Iterable, List, Optional

import numpy as np

from . import aftergains, backup, balance_job, import_job, blocking, comfortguard, copmap_job, building, cforecast, config, ctune, dfprofile, freqctl, freqlimit, hpdelay, hvacdemand, hpdrive, hpprofile, hpsim, controller, cooldrive, cooling, coolplan, defrostdue, fit, fireplace, firesave, forecast, foresight, heatwindow, livefile, loadforecast, loosefix, outputs, dhw, dhw_calib, pricefill, presence, pricing, rooms, storage
from . import model as tn
from . import gains, health, household, lowering, missingheat, snowpv, solar, standstill, stats, sunestimate, units
from . import state as state_store
from .ha import _json_safe
from .observer import LEADS_H, MAX_GAP_S, REPLAY_H, Observer, active_params, iso, num, read_measurement, rnd
from .price import get_hp_power_tracker

PLAN_OFF_KW = 0.05               # planned heat below this = no heat (outlet below the screed)
PLAN_PREV_MAX_H = 2.0            # an older previous plan is not used for the plan-change cost
AFTER_DHW_H = 0.5                # heat planned up to this long after the expected DHW end counts
DHW_RATE_MIN_OCC = 0.1          # 0.73.1: a planned charge taking this share of hour 0 → drive the rate
PLAN_FOLLOW_SHARE = 0.5        # 0.59.0: share of (plan − C) the prediction expects the heat pump to deliver
LOGGER = logging.getLogger(__name__)


def _first(v: Any) -> Optional[float]:
    """The first element of a plan list, or None."""
    try:
        return None if not v or v[0] is None else float(v[0])
    except (TypeError, ValueError):
        return None


LOG_FILE = "floortwin_log.jsonl"
LOG_MAX_BYTES = 20 * 1024 * 1024
RERUN_AFTER_S = 60.0                     # 0.89.0: retry / probe interval after an outage
STATUS_HOLD_S = 1800.0                   # 0.108.2: an unavailable status keeps its last value this long
OUTDOOR_HOLD_S = 6 * 3600.0              # 0.92.3: the last outdoor value stands in for this long (0.133.1: longer with a room value)
CAP_HOLD_S = 1800.0                      # 0.133.1: an outage shorter than this keeps the frequency cap
ERROR_CYCLES = 3                         # 0.133.1: failed cycles in a row before the push message and the cap's release


def _json_default(obj: Any) -> Any:
    if isinstance(obj, (np.bool_,)):
        return bool(obj)
    if hasattr(obj, "item"):
        return obj.item()
    return str(obj)


def in_active_hours(spec: str, now_local: datetime) -> bool:
    """``"08:00-20:00"`` (may wrap midnight); empty = always."""
    spec = (spec or "").strip()
    if not spec:
        return True
    try:
        a, b = spec.split("-", 1)
        ha, ma = (int(x) for x in a.strip().split(":"))
        hb, mb = (int(x) for x in b.strip().split(":"))
    except ValueError:
        return True
    t, start, end = now_local.hour * 60 + now_local.minute, ha * 60 + ma, hb * 60 + mb
    if start == end:            # "08:00-08:00" = the whole day
        return True
    return start <= t < end if start < end else (t >= start or t < end)



def _wind_now(p: tn.TwoNodeParams, m: Any) -> float:
    """Wind heat loss now [kW, ≤ 0] (0.76.0); 0 without wind, room or outdoor temperature."""
    w = getattr(m, "wind", None)
    if not p.uw or w is None or m.room is None or m.outdoor is None:
        return 0.0
    return float(tn.wind_gain(p, w, m.room, m.outdoor))


def _walls_now(p: tn.TwoNodeParams, m: Any) -> float:
    """Heat [kW] the walls' delay of the outdoor temperature stands for now (0.111.0)."""
    if p.lag_h <= 0 or m.outdoor_lag is None or m.outdoor is None:
        return 0.0
    return float(tn.lag_gain(p, m.outdoor_lag, m.outdoor))


class _Active:
    """Publisher stand-in for the minute loop: it only writes while the last cycle was sending."""
    active = True


class FloorTwin:
    def __init__(self, ha: Any):
        self.ha = ha
        self.room_shift = None                       # 0.84.0: per-step target shift (room_control_mode active)
        self.aim_k = 0.0                             # 0.145.0: controller C aims so much higher after fire and sun
        os.makedirs(str(config.DATA_DIR), exist_ok=True)
        self.defrost_due_kwh = 0.0                   # 0.110.0: heat the next defrost will take
        self.plan_now: Optional[Dict[str, Any]] = None     # valid storage plan of this cycle
        self._by_plan = True                                 # 0.126.0: the storage plan asks for the heat, not controller C
        self.plan_missing: Optional[str] = None              # why there is none (storage_mode active)
        self._delivered: Optional[float] = None
        self.dhw_prep: Optional[Dict[str, Any]] = None       # hot water this cycle (0.33.0)
        self.dhw_el: Optional[List[float]] = None
        self.dhw_choice: Optional[Dict[str, Any]] = None
        self._defrost_on = False
        self._win_hist: tuple = (None, [])                  # 0.115.0: lengths of earlier heating windows
        self._fl_ctx: Optional[Dict[str, Any]] = None        # 0.47.0: last cycle's cap decision for freq_tick
        self._fl_tick_t = 0.0
        self._fl_tick: Optional[Dict[str, Any]] = None
        self._last_status: Optional[int] = None              # 0.89.0: fast re-publish after outages
        self._failed = 0                                     # 0.133.1: cycles in a row that ended with an error
        self._still: Dict[str, Dict[str, Any]] = {}          # 0.134.0: the room sensors that stand still in this cycle
        self._last_t = 0.0
        self._last_sent = False
        self._probe_t = 0.0
        self.log_path = os.path.join(str(config.DATA_DIR), LOG_FILE)
        try:
            self._use_state(state_store.load())
        except Exception:                                    # noqa: BLE001 - else the add-on could not start any more
            LOGGER.warning("Stored state not usable – its copy or an empty one is used", exc_info=True)
            state_store.set_aside()
            try:
                self._use_state(state_store.load_copy() or state_store.fresh())
            except Exception:                                # noqa: BLE001 - broken, too
                self._use_state(state_store.fresh())

    def _use_state(self, state: Dict[str, Any]) -> None:
        """Go on with this stored state (at the start and in :meth:`_other_state`)."""
        self.state = state
        self.observer = Observer(self.state.get("observer"))
        self.load = self.state.setdefault("load_forecast", {})
        # expected heat pump power survives restarts (PV offset does not jump to the fallback)
        saved = self.state.get("hp_power_samples")
        restored = get_hp_power_tracker().load(saved) if saved else 0
        forecast.FIRE_STATE.clear()
        forecast.FIRE_STATE.update(self.state.get("fire") or {})
        forecast.FIRE_RUN.clear()
        forecast.FIRE_RUN.update(self.state.get("fire_run") or {})
        if restored:
            LOGGER.info("Expected heat pump power: %d samples restored", restored)
        self.ctrl = self.state.setdefault("controller", {})
        if not self.state.get("i_zone_reset"):
            # one-time (0.12.0): drop an integral wound up before the integral zone existed
            old_i = float(self.ctrl.get("i") or 0.0)
            if abs(old_i) > 1e-9:
                LOGGER.info("Controller C: integral %.2f K·h reset once (integral zone introduced)", old_i)
            self.ctrl["i"] = 0.0
            self.state["i_zone_reset"] = True
        if not self.state.get("hp_corr_reset_0262"):
            # one-time (0.26.2): drop a heat pump correction wound up by the run floor before 0.26.1
            hp = self.ctrl.setdefault("hp", {})
            if abs(float(hp.get("corr") or 0.0)) > 1e-9:
                LOGGER.info("Heat pump: correction %.2f K reset once (run-floor wind-up fixed)", float(hp["corr"]))
            hp["corr"] = 0.0
            self.state["hp_corr_reset_0262"] = True

    # -- helpers --------------------------------------------------------------
    def _log(self, row: Dict[str, Any]) -> None:
        try:
            if os.path.exists(self.log_path) and os.path.getsize(self.log_path) > LOG_MAX_BYTES:
                os.replace(self.log_path, self.log_path + ".1")
            with open(self.log_path, "a", encoding="utf-8") as fh:
                fh.write(json.dumps(_json_safe(row), default=_json_default) + "\n")      # NaN is no JSON
        except OSError:
            LOGGER.debug("Log write failed", exc_info=True)
        try:                                     # 0.75.0: price, controller C and target per hour
            entries = []
            if config.ELECTRICITY_PRICE_ENABLED:
                from .price import get_price_optimizer
                entries = get_price_optimizer().hourly_entries()
            stats.on_cycle(row, float(getattr(self, "_now", time.time())), entries, self.log_path)
        except Exception:
            LOGGER.debug("Statistics hour not recorded", exc_info=True)
        try:                                     # 0.103.0: other forecast sensors: learn again
            from . import pvforecast
            pvforecast.note_source(float(getattr(self, "_now", time.time())))
        except Exception:
            LOGGER.debug("PV forecast source not noted", exc_info=True)
        try:                                     # 0.80.0: PV forecast time shift, once a day
            from . import pvshift
            pvshift.maybe_learn(self.log_path, float(getattr(self, "_now", time.time())))
        except Exception:
            LOGGER.debug("PV forecast shift not learned", exc_info=True)
        try:                                     # 0.96.0: PV forecast factor per clock hour, once a day
            from . import pvprofile
            pvprofile.maybe_learn(self.log_path, float(getattr(self, "_now", time.time())))
        except Exception:
            LOGGER.debug("PV forecast profile not learned", exc_info=True)
        try:                                     # 0.97.0: missing heat, once a day, logged only
            missingheat.maybe_learn(self.log_path, float(getattr(self, "_now", time.time())))
        except Exception:
            LOGGER.debug("Missing heat not learned", exc_info=True)
        try:                                     # 0.112.0: planned lowerings against what followed, once a day
            lowering.maybe_update(self.log_path, float(getattr(self, "_now", time.time())))
        except Exception:
            LOGGER.warning("Lowering log not updated", exc_info=True)

    def _heat_limits(self, outdoor_h, states: Dict[str, Any], net: bool = True,
                     humidity=None) -> Optional[Dict[str, Any]]:
        """Per-hour min/max heat from the learned compressor profile (None = options).

        ``net`` (0.28.0): with ``storage_defrost_net_heat`` and a learned defrost profile the
        limits are what arrives over whole defrost cycles (``humidity`` per hour)."""
        if not config.STORAGE_HEAT_LIMITS_FROM_PROFILE or not hpprofile.configured():
            return None
        temps = [float(v) for v in outdoor_h]
        if config.HP_SOURCE_TEMPERATURE_ENTITY:          # ground source: no brine forecast, keep it
            brine = num(self.ha.get_state(config.HP_SOURCE_TEMPERATURE_ENTITY, states))
            if brine is None:
                return None
            temps = [brine] * len(temps)
        try:
            lim = hpprofile.heat_limits(temps)
        except Exception:
            LOGGER.debug("Compressor profile limits failed", exc_info=True)
            return None
        if lim and freqlimit.enabled(self.ha, states):
            try:                                         # 0.44.0: smallest heat at the lowest reachable Hz
                lim = freqlimit.adjust_limits(lim, temps, self.state.setdefault("freqlimit", {}))
            except Exception:
                LOGGER.debug("Frequency-limit heat limits failed", exc_info=True)
        if lim and net and self._defrost_net():
            try:
                hum = list(humidity) if humidity is not None else [None] * len(temps)
                lim = dfprofile.net_limits(temps, hum, lim)
                lim["humidity"] = [None if v is None else round(float(v)) for v in hum]
            except Exception:
                LOGGER.debug("Defrost net limits failed", exc_info=True)
        return lim

    @staticmethod
    def _defrost_net() -> bool:
        return bool(config.STORAGE_DEFROST_NET_HEAT) and dfprofile.configured() and dfprofile.calibrated()

    def _min_heat_now(self, outdoor: Optional[float], states: Dict[str, Any]) -> Optional[float]:
        """Smallest continuous heat now from the compressor profile (None = hp_min_heat_kw), 0.26.3."""
        if outdoor is None:
            return None
        lim = self._heat_limits([float(outdoor)], states, net=False)     # the compressor's own minimum
        return float(lim["min_kw"][0]) if lim and lim.get("min_kw") else None

    def _source_temp(self, outdoor: Optional[float], states: Dict[str, Any]) -> Optional[float]:
        if config.HP_SOURCE_TEMPERATURE_ENTITY:
            return num(self.ha.get_state(config.HP_SOURCE_TEMPERATURE_ENTITY, states))
        return outdoor

    def _freq_now(self, states: Dict[str, Any]) -> Optional[float]:
        if not config.HP_COMPRESSOR_FREQUENCY_ENTITY:
            return None
        return num(self.ha.get_state(config.HP_COMPRESSOR_FREQUENCY_ENTITY, states))

    def _freqlimit(self, pub, row: Dict[str, Any], now: float, states: Dict[str, Any], *, demand_kw: float,
                   temp: Optional[float], dhw_on: bool, blocked: bool, hold: bool = False,
                   why: Optional[str] = None, net_kw: Optional[float] = None,
                   max_kw: Optional[float] = None, idle: bool = False) -> Dict[str, Any]:
        """Compressor frequency limit (0.44.0): learn, decide, publish; returns the decision.

        ``net_kw`` (0.115.0): the planned heat that has to arrive, defrosts included – for the account of the
        heating window (:mod:`floortwin.heatwindow`); None = not planned for heating.
        ``idle`` (0.133.1): FloorTwin controls nothing now – one release, see :meth:`_free_frequency`."""
        st = self.state.setdefault("freqlimit", {})
        if not idle:
            st.pop("idle_since", None)
        on = freqlimit.enabled(self.ha, states)
        freq = self._freq_now(states)
        evap = None
        if freq is not None and freq > 5.0 and config.HP_EVAPORATOR_TEMPERATURE_ENTITY:
            evap = num(self.ha.get_state(config.HP_EVAPORATOR_TEMPERATURE_ENTITY, states))
        try:
            if hpprofile.configured():
                freqlimit.fit_correction(st)         # the correction per frequency follows a relearned profile
        except Exception:
            LOGGER.debug("Correction per frequency failed", exc_info=True)
        try:
            loosefix.once(st, self.log_path)             # 0.119.0: old values, one time
        except Exception:
            LOGGER.warning("One-time correction of the learned values failed", exc_info=True)
        held = st.get("held") or {}
        cap = None                                   # 0.46.0: the cap in force since the last cycle
        if st.get("last_status") == "limiting" and held.get("hz") is not None \
                and now - float(held.get("since") or now) >= 300.0:
            cap = float(held["hz"])
        try:
            if heatwindow.enabled() and not blocked and cap is not None and freq is not None and freq > cap + freqctl.LOOSE_HZ:
                st["learn"], learned = {"t": float(now), "blocked": "freq_change"}, None   # 0.119.0: it ignores the limit
            else:
                learned = freqlimit.learn(st, now, freq, self._delivered, temp, blocked, why=why, evap=evap, cap=cap)
            if learned:
                LOGGER.info("Frequency limit learned: %s", learned)
        except Exception:
            LOGGER.debug("Frequency-limit learning failed", exc_info=True)
        held = st.get("held") or {}
        if hold and on and pub.active and held.get("hz") is not None:
            info = {"enabled": True, "hz": int(held["hz"]), "mode": None, "status": "held", "reason": "defrost"}
        else:
            f_low = None
            try:
                if temp is not None and hpprofile.configured():
                    lim = hpprofile.heat_limits([float(temp)])
                    f_low = (lim or {}).get("f_min_hz", [None])[0]
                info = freqlimit.decide(st, now, on=on, sending=bool(pub.active), demand_kw=float(demand_kw),
                                        temp=temp, dhw_on=dhw_on, f_low=f_low, evap=evap,
                                        window=self._window(st, now, net_kw, temp, max_kw, states))
            except Exception:
                LOGGER.warning("Frequency limit failed – released", exc_info=True)
                info = {"enabled": on, "hz": freqlimit.max_hz(), "mode": None, "status": "error"}
        if idle and on:
            info["reason"] = "inactive"
        st["last_status"] = info.get("status")
        info["freq_now_hz"] = None if freq is None else int(round(float(freq)))     # 0.46.0: for the charts
        info["delivered_kw"] = None if self._delivered is None else round(float(self._delivered), 3)
        try:
            info.update(freqlimit.track(st, now, info))      # 0.82.2: why it runs above the limit
        except Exception:
            LOGGER.debug("Frequency-limit tracking failed", exc_info=True)
        if on:
            try:
                info["learn"] = freqlimit.learn_status(st, now)
            except Exception:
                LOGGER.debug("Frequency-limit learning status failed", exc_info=True)
        try:
            info.update(self._freqlimit_control(pub, states, info, now, on and not idle))
        except Exception:
            LOGGER.warning("Frequency limit control entity failed", exc_info=True)
        held = st.get("held") or {}
        self._fl_ctx = {"enabled": bool(on), "status": info.get("status"), "mode": info.get("mode"),
                        "hz": info.get("hz"), "cap_since": held.get("since") if held.get("hz") == info.get("hz") else now,
                        "window": bool(info.get("window")), "dhw": bool(dhw_on), "rh": self._humidity_now(),
                        "net_kw": net_kw if net_kw is not None or not hold else (self._fl_ctx or {}).get("net_kw"),
                        "wanted_kw": info.get("wanted_kw"), "temp": temp, "sending": bool(pub.active),
                        "blocking": bool(blocked and why in ("dhw", "defrost")) or bool(hold),
                        "attrs": {k: v for k, v in info.items() if k not in ("hz", "learn")}}
        if idle:                                       # the minute loop pauses: a cooling floor is no defrost
            self._fl_ctx = self._fl_tick = None
        if self._fl_tick:
            info["tick"] = self._fl_tick
        if on or config.HP_FREQ_LIMIT_ENABLED or info.get("control_written"):
            row["freqlimit"] = info
            try:
                pub.own(str(config.HP_FREQ_LIMIT_ENTITY), int(info["hz"]),
                        {k: v for k, v in info.items() if k != "hz"}, digits=None)
            except Exception:
                LOGGER.debug("Frequency limit publish failed", exc_info=True)
        return info

    def _free_frequency(self, pub, row: Dict[str, Any], now: float, states: Dict[str, Any], outdoor: Optional[float],
                        dhw_on: bool, outage: bool = False) -> None:
        """0.133.1: heating off, cooling, or a sensor away – the heat pump gets its full frequency range back.

        Before, the last cap stayed in it for as long as that lasted, and the next hot-water charge ran at the
        smallest frequency.  Released once, then the setting is left alone.  An ``outage`` keeps the cap for
        ``CAP_HOLD_S``: most are over sooner."""
        st = self.state.setdefault("freqlimit", {})
        since = st["idle_since"] = min(float(st.get("idle_since") or now), now)
        if outage and now - since < CAP_HOLD_S:
            return
        try:
            self._freqlimit(pub, row, now, states, demand_kw=0.0, temp=self._source_temp(outdoor, states), dhw_on=dhw_on,
                            blocked=True, why="dhw" if dhw_on else "inactive", idle=True)
        except Exception:
            LOGGER.warning("Frequency limit not released", exc_info=True)

    def _humidity_now(self) -> Optional[float]:
        """Outdoor humidity of the current plan hour [%]."""
        v = _first((self.plan_now or {}).get("humidity"))
        return None if v is None else float(v)

    def _window(self, st: Dict[str, Any], now: float, net_kw: Optional[float], temp: Optional[float],
                max_kw: Optional[float], states: Optional[Dict[str, Any]] = None):
        """The heating window's plan for :func:`freqlimit.decide` (0.115.0), None = the usual limit."""
        if not heatwindow.enabled() or net_kw is None or net_kw <= 0.0 or temp is None:
            return None

        def hz_for(kw: float) -> float:
            r = freqlimit.hz_for_heat(kw, float(temp), st)
            return float(r["hz"]) if r else float(freqlimit.min_hz())

        def run() -> Dict[str, Any]:
            held = (st.get("held") or {}).get("hz")
            held_kw = freqlimit.heat_at(float(held), float(temp), st) \
                if held is not None and st.get("held_mode") == "cap" else None
            return heatwindow.plan(st, now, net_kw=float(net_kw), temp=float(temp), rh=self._humidity_now(), hz_for=hz_for,
                                   max_kw=max_kw, held_kw=held_kw, history=self._window_history(),
                                   countdown=self._countdown(states or {}), by_plan=self._by_plan)
        return run

    @staticmethod
    def _countdown(states: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        """The heat pump's countdown to the next defrost for the heating window, None without its sensor or a value."""
        ent = config.HP_TIME_TO_DEFROST_ENTITY
        if not ent or num((states.get(ent) or {}).get("state")) is None:
            return None
        return {"minutes": (dfprofile.live(states) or {}).get("minutes_to_defrost"),
                "start": dfprofile.thresholds().get("countdown_start_min")}

    def _window_history(self) -> list:
        """Lengths of the earlier heating windows from the defrost history, read once per nightly update."""
        try:
            stamp = os.path.getmtime(dfprofile._path())
        except OSError:
            return []
        if self._win_hist[0] != stamp:
            self._win_hist = (stamp, heatwindow.history_minutes(dfprofile.load().get("events") or []))
        return self._win_hist[1]

    def freq_tick(self, now: float) -> Optional[Dict[str, Any]]:
        """The minute loop of the frequency limit (0.47.0, :mod:`floortwin.freqctl`), called from the
        main loop's 15-s poll: read frequency, thermal power and evaporator, learn the floor and the
        icing from settled minutes, and write a trimmed cap while FloorTwin sends."""
        ctx = self._fl_ctx
        if not ctx or not ctx.get("enabled") or not config.HP_COMPRESSOR_FREQUENCY_ENTITY:
            return None
        if 0.0 <= now - self._fl_tick_t < freqctl.TICK_S - 1.0:       # negative: the clock was set back
            return None
        self._fl_tick_t = float(now)
        ents = [e for e in (config.HP_COMPRESSOR_FREQUENCY_ENTITY, config.THERMAL_POWER_ENTITY, config.HP_START_ESTIMATE_ENTITY,
                            config.HP_EVAPORATOR_TEMPERATURE_ENTITY, config.HP_FREQ_LIMIT_CONTROL_ENTITY) if e]
        if hasattr(self.ha, "get_entity"):
            states = {e: s for e in ents for s in [self.ha.get_entity(e)] if s}
        else:
            states = self.ha.get_all_states()
        freq = num(self.ha.get_state(config.HP_COMPRESSOR_FREQUENCY_ENTITY, states))
        pw = num(self.ha.get_state(config.THERMAL_POWER_ENTITY, states)) if config.THERMAL_POWER_ENTITY else None
        evap = None
        if freq is not None and freq > 5.0 and config.HP_EVAPORATOR_TEMPERATURE_ENTITY:
            evap = num(self.ha.get_state(config.HP_EVAPORATOR_TEMPERATURE_ENTITY, states))
        st = self.state.setdefault("freqlimit", {})
        res = freqctl.tick(st, now, ctx=ctx, freq=freq, power_kw=None if pw is None else pw / 1000.0, evap=evap)
        self._see_delay(now, states, freq, bool(ctx.get("dhw")) or res.get("phase") in ("defrost", "after_defrost"))
        try:                                           # 0.115.0: the account of the heating window, also while off
            if heatwindow.measured() and freq is not None:         # a sensor without a value is no pause
                temp = ctx.get("temp")
                base = freqlimit.heat_at(freq, float(temp), st) if temp is not None and res.get("phase") == "settled" else None
                heatwindow.minute(st, now, phase=res["phase"], freq=freq, power_kw=None if pw is None else pw / 1000.0,
                                  net_kw=ctx.get("net_kw"), base_kw=base, temp=temp, rh=ctx.get("rh"),
                                  hz=ctx.get("hz") if ctx.get("status") == "limiting" else None,
                                  dhw=bool(ctx.get("dhw")), used=bool(ctx.get("window")),
                                  setpoint=num(self.state.get("last_sent")), loose=bool(res.get("loose")))
        except Exception:
            LOGGER.warning("Account of the heating window failed", exc_info=True)
        cap = res.get("cap")
        if cap is not None and ctx.get("sending") and ctx.get("status") == "limiting":
            st["held"] = {"hz": int(cap), "since": float(now)}
            ctx.update(hz=int(cap), cap_since=float(now))
            if res.get("mode_switch"):                 # 0.48.0: left the 20–25 Hz range
                ctx["mode"] = res["mode_switch"]
                ctx["attrs"] = dict(ctx.get("attrs") or {}, mode_switch=res["mode_switch"])
            res.update(self._freqlimit_control(_Active(), states, {"hz": int(cap)}, now, True))
            try:
                attrs = dict(ctx.get("attrs") or {}, trim_kw=res.get("trim_kw"), tick=res)
                outputs.Publisher(self.ha, False).own(str(config.HP_FREQ_LIMIT_ENTITY), int(cap), attrs,
                                                      digits=None)
            except Exception:
                LOGGER.debug("Frequency limit publish (tick) failed", exc_info=True)
            LOGGER.info("Frequency loop: cap %s Hz%s (trim %+.2f kW, missing %+.2f kW)", cap,
                        " – heat short at the lowest cap, back to the cap" if res.get("mode_switch") else "",
                        float(res.get("trim_kw") or 0.0), float(res.get("error_kw") or 0.0))
        if res.get("floor"):
            LOGGER.info("Frequency loop: smallest frequency learned %s", res["floor"])
        self._fl_tick = dict(res, at=float(now))
        livefile.write(now, st, ctx, self._fl_tick)       # 0.120.0: for the dashboard, between two cycles
        return res

    def _see_delay(self, now: float, states: Dict[str, Any], freq: Optional[float], blocked: bool) -> None:
        """0.131.0: learn the warm-up before a start and the run-on after a stop (:mod:`floortwin.hpdelay`)."""
        try:
            hpdelay.observe(self.state.setdefault("hp_delay", {}), now, freq, hpdrive.read_start_estimate(states), blocked)
        except Exception:
            LOGGER.warning("Learning the heat pump's delays failed", exc_info=True)

    def _hvac_demand(self, pub, p: tn.TwoNodeParams, m: Any, states: Dict[str, Any], now: float, x: Any, row: Dict[str, Any]) -> None:
        """0.138.0: see :mod:`floortwin.hvacdemand`.  Every cycle in every climate and storage mode; changes nothing in the control."""
        st = self.state.setdefault("hvac_demand", {})
        gain = None
        if m.outdoor is not None and "pv" not in (m.missing or []):
            gain = float(tn.gains_kw(p, m.sun_kw, m.sun, 0.0, 0.0, afternoon_share=tn.afternoon(now), season=solar.season(now))) \
                + gains.value_at(self.observer.profile, now) + _wind_now(p, m) + _walls_now(p, m)
        res = hvacdemand.update(st, now, p, m, self.ha, states, num(self.ha.get_state(config.TARGET_INDOOR_TEMP_ENTITY, states)),
                                num(self.ha.get_state(config.TARGET_INDOOR_TEMP_COOLING_ENTITY, states))
                                if config.TARGET_INDOOR_TEMP_COOLING_ENTITY else None, gain,
                                x[2] if x and not self.observer.in_dip else None, self.observer.slow_dist)
        row["hvac_demand"] = res
        written = hvacdemand.write(self.ha, st, states, res, now, pub.active, not outputs.legacy_active(states))
        if written:
            row["hvac_written"] = written
        hvacdemand.publish(pub, st, res)
        if config.HVAC_DEMAND_ENABLED:
            LOGGER.info("Limits: heating below %s °C, cooling above %s °C, outdoor mean %s °C → %s", res.get("heating_limit"),
                        res.get("cooling_start"), res.get("outdoor_mean"), res.get("demand") or f"unknown ({res.get('missing')} missing)")

    def _freqlimit_control(self, pub, states: Dict[str, Any], info: Dict[str, Any], now: float,
                           on: bool) -> Dict[str, Any]:
        """Set ``hp_freq_limit_control_entity`` to the cap (0.45.0).

        Only while FloorTwin sends (active, no legacy lock), only when the entity differs from the
        target (clamped to its min / max / step); switched off: one release write of the max, then
        the entity is left alone (a manual setting stays)."""
        ent = str(config.HP_FREQ_LIMIT_CONTROL_ENTITY or "")
        if not ent:
            return {}
        st = self.state.setdefault("freqlimit", {})
        out: Dict[str, Any] = {"control_entity": ent}
        data = (states or {}).get(ent) or {}
        cur = num(data.get("state"))
        out["control_state"] = cur
        a = data.get("attributes") or {}
        target = float(info["hz"])
        lo, hi, step = num(a.get("min")), num(a.get("max")), num(a.get("step"))
        if hi is not None:
            target = min(target, hi)
        if lo is not None:
            target = max(target, lo)
        if step and step > 0:
            base = lo if lo is not None else 0.0
            target = base + round((target - base) / step) * step
        target = round(target, 3)
        last = st.get("control_written") or {}
        if not on and (not last or last.get("release")):
            out["control_skipped"] = "switched_off"
            return out
        # 0.133.1: from active back to shadow the own cap (untouched since) must not stay in the heat pump
        own = bool(last and not last.get("release") and cur is not None and abs(cur - float(last.get("value") or 0.0)) < 0.5)
        back = own and str(config.MODE) != "active" and not outputs.legacy_active(states)
        if not pub.active and not back:
            out["control_skipped"] = f"shadow – would write {target:g}"
            return out
        if cur is None and (not on or back):
            out["control_skipped"] = "unavailable"       # tried again next cycle: the release happens only once
            return out
        if cur is not None and abs(cur - target) < 0.5:
            out["control_skipped"] = "unchanged"
            if not on or back:
                last["release"] = True
            return out
        if self.ha.set_number(ent, int(target) if float(target).is_integer() else target):
            st["control_written"] = {"value": target, "at": float(now), "release": bool(not on or back)}
            out["control_written"] = target
            LOGGER.info("Frequency limit: %s set to %g Hz%s", ent, target, " (released)" if not on or back else "")
        else:
            out["control_skipped"] = "error"
        return out

    def _max_heat_now(self, outdoor: Optional[float], states: Dict[str, Any]) -> Optional[float]:
        """Largest continuous heat now from the compressor profile, gross (None = unknown), 0.37.1."""
        if outdoor is None:
            return None
        lim = self._heat_limits([float(outdoor)], states, net=False)
        return float(lim["max_kw"][0]) if lim and lim.get("max_kw") else None

    def _params_used(self) -> Optional[tn.TwoNodeParams]:
        """The parameter set of the last cycle (0.99.0), None if it is not known."""
        old = self.state.get("params_used")
        try:
            p = tn.TwoNodeParams(**old) if isinstance(old, dict) else None
        except (TypeError, ValueError):
            return None
        return p if p is not None and p.valid() else None

    def _other_params_changed(self, p: tn.TwoNodeParams) -> bool:
        """0.108.2: a new value of a parameter the signature leaves out, or a new t0 of the fire.  They change
        the unexplained heat like the others.  The signature stays as it is: without
        ``two_node_disturbance_keep`` a new one starts the disturbance at 0."""
        t0 = round(float(fireplace.t0_of()), 1) if fireplace.configured() else None
        known, self.state["fire_t0"] = self.state.get("fire_t0"), t0
        before = self._params_used()
        if not config.TWO_NODE_DISTURBANCE_KEEP or before is None or not self.observer.ready:
            return False
        return (known is not None and t0 is not None and known != t0) \
            or any(round(getattr(before, k), 4) != round(getattr(p, k), 4) for k in ("kv", "dpv", "uw"))

    def _log_params(self, p: tn.TwoNodeParams, now: float) -> None:
        """0.108.2: which set was in charge from when on, for the hours :meth:`_replay_observer` looks back."""
        used = dict(p.as_dict(), flow_lpm=float(tn.TwoNodeParams().flow_lpm))      # the flow changes every cycle
        log = self.state.get("params_log") or []
        if not log or log[-1]["params"] != used:
            log = log + [{"t": float(now), "params": used}]
        old = [i for i, e in enumerate(log) if float(e["t"]) <= now - REPLAY_H * 3600.0]
        self.state["params_log"] = log[old[-1]:] if old else log

    def _hold_status(self, states: Dict[str, Any], now: float) -> List[str]:
        """0.108.2: an on/off sensor that is unavailable keeps its last value for ``STATUS_HOLD_S`` (in
        ``states``, so everything that reads it sees the same).  Before, ten minutes without the hot-water
        status ended the charge and began a second one.  Returns the entities held."""
        last, held = self.state.setdefault("status_last", {}), []
        for e in dict.fromkeys(config.blocking_entities() + [config.FIREPLACE_STATUS_ENTITY]):
            if not e:
                continue
            v = self.ha.get_state(e, states, is_binary=True)
            if v is not None:
                last[e] = {"on": bool(v), "t": float(now)}
            elif e in last and 0.0 <= now - float(last[e]["t"]) <= STATUS_HOLD_S:
                states[e] = dict(states.get(e) or {"entity_id": e}, state="on" if last[e]["on"] else "off")
                held.append(e)
        return held

    def _hanging(self) -> List[str]:
        """0.133.2: the status entities that hung in the last cycle."""
        v = self.state.get("status_hangs")
        return [str(e) for e in v] if isinstance(v, list) else []

    def _ignore_hanging(self, states: Dict[str, Any], now: float, row: Dict[str, Any]) -> None:
        """0.133.2: a hot-water or defrost status that has been on for hours counts as off (in ``states``, so everything
        that reads it sees the same) until it really is off once, see :func:`floortwin.blocking.hanging`."""
        on = {e: self.ha.get_state(e, states, is_binary=True) for e in dict.fromkeys(config.blocking_entities())}
        before, hangs = self._hanging(), blocking.hanging(self.state, now, on)
        for e, hours in hangs.items():
            if e not in before:
                LOGGER.warning("%s has been on for %.1f h, longer than any charge or defrost – FloorTwin goes on without it", e, hours)
        self.state["status_hangs"] = sorted(hangs)
        if hangs:
            _as_off(states, hangs)
            row["status_hangs"] = {e: round(h, 1) for e, h in hangs.items()}

    def _standing_still(self, states: Dict[str, Any], now: float, row: Dict[str, Any]) -> Dict[str, Dict[str, Any]]:
        """0.134.0: the room sensors that have shown an old value for hours (:mod:`floortwin.standstill`), also while
        ``room_sensor_standstill`` is off: then they are only logged."""
        try:
            found = standstill.update(self.state, self.ha, states, now)
        except Exception:
            LOGGER.warning("Room sensors not checked for a standstill", exc_info=True)
            return {}
        if found:
            row["standstill"] = {e: dict(f, since=iso(f["since"]), hours=round((now - f["since"]) / 3600.0, 1)) for e, f in found.items()}
        return found

    def _without_standing_still(self, states: Dict[str, Any], found: Dict[str, Dict[str, Any]]) -> None:
        """They count as missing (in ``states``, so everything that reads them sees the same): the learned heating curve
        takes over at once, a single room leaves the weighted mean."""
        for e in standstill.left_out({"standstill": found}):
            states[e] = dict(states.get(e) or {"entity_id": e}, state="unavailable")

    def _hold_inputs(self, states: Dict[str, Any], now: float, row: Dict[str, Any]) -> None:
        """0.133.1: target or heating control without a value for ``fallback_room_missing_min`` – go on with the last one
        (in ``states``, so the plan and controller C see the same).  Before, nothing was sent for as long as it
        lasted, and the heat pump kept its last setpoint, in frost also the "off" of a pause."""
        limit = float(config.FALLBACK_ROOM_MISSING_MIN or 0)
        last = self.state.get("inputs_last")
        last = last if isinstance(last, dict) else {}
        keep = {}
        for e, what in ((config.HEATING_CONTROL_ENTITY, "mode"), (config.TARGET_INDOOR_TEMP_ENTITY, "target"),
                        (config.TARGET_INDOOR_TEMP_COOLING_ENTITY, "target")):
            if not e:
                continue
            if self.ha.get_state(e, states) is not None:
                keep[e] = {"state": states[e].get("state"), "unit": units.unit_of(states[e]), "t": float(now)}
                continue
            old = last.get(e)
            if not old:
                continue
            keep[e] = old = dict(old, t=min(float(old["t"]), now))
            missing_min = (now - old["t"]) / 60.0
            if limit > 0 and missing_min >= limit:
                states[e] = {"entity_id": e, "state": old["state"], "attributes": {"unit_of_measurement": old["unit"]}}
                row.setdefault("inputs_held", {})[what] = {"entity": e, "value": old["state"], "age_min": round(missing_min)}
                LOGGER.warning("%s has had no value for %.0f min – going on with the last one (%s)", e, missing_min, old["state"])
        self.state["inputs_last"] = keep

    def _note_sensors(self, m: Any, p: tn.TwoNodeParams, now: float, row: Dict[str, Any]) -> None:
        """0.108.2: another room or return sensor – :meth:`Observer.new_sensor`.  The first cycle after the
        update only notes them; a new sensor without a value is taken over once it has one."""
        ents = {"room": str(config.INDOOR_TEMP_ENTITY or ""), "return": str(config.INLET_TEMP_ENTITY or "")}
        known = self.state.get("sensor_entities")
        known = known if isinstance(known, dict) else {}
        for k, e in ents.items():
            if e and known.get(k) and known[k] != e:
                if self.observer.ready and not self.observer.new_sensor(m, p, k):
                    continue
                self.state["sensor_since"] = float(now)
                row.setdefault("new_sensor", []).append(k)
                if k == "room":
                    self.state.pop("rooms_live", None)      # deviations from the old reference
            if e:
                known[k] = e
        self.state["sensor_entities"] = known

    def _replay_observer(self, old: tn.TwoNodeParams, new: tn.TwoNodeParams, reason: str) -> Optional[float]:
        """:meth:`Observer.replay` over the cycle log (0.108.1); None = not enough log."""
        from . import planeval
        t = num(self.observer.state.get("t"))
        if t is None:
            return None
        try:
            since = max(t - REPLAY_H * 3600.0, num(self.state.get("sensor_since")) or 0.0)    # 0.108.2: this sensor only
            rows = planeval.read_rows(self.log_path, since=datetime.fromtimestamp(since, tz=timezone.utc),
                                      keys=("meas", "state", "observer"))
            sets = [(float(e["t"]), tn.TwoNodeParams(**e["params"])) for e in self.state.get("params_log") or []]
            return self.observer.replay(rows, old, new, reason, sets)
        except Exception:
            LOGGER.warning("Recomputing the unexplained heat failed", exc_info=True)
            return None

    def _start_walls(self, p: tn.TwoNodeParams, m: Any, now: float) -> None:
        """0.111.0: the outdoor temperature behind the walls for a new delay, from the logged outdoor temperatures;
        without a log the walls are taken as settled at the outdoor temperature of now."""
        if p.lag_h <= 0 or m.outdoor is None:
            return
        have = self.observer.state.get("outdoor_lag")
        if isinstance(have, dict) and abs(float(have.get("h") or 0.0) - p.lag_h) < 1e-6:
            return
        value = float(m.outdoor)
        try:
            from . import planeval
            rows = planeval.read_rows(self.log_path, keys=("meas",),
                                      since=datetime.fromtimestamp(now - 5.0 * p.lag_h * 3600.0, tz=timezone.utc))
            seen = [(r["_t"], num((r.get("meas") or {}).get("outdoor"))) for r in rows]
            seen = [(ts, v) for ts, v in seen if v is not None and ts < now]
            if seen:
                dt = np.diff([ts for ts, _v in seen] + [now]) / 3600.0       # each value holds until the next one
                value = float(tn.lagged([v for _ts, v in seen], p.lag_h, dt_h=dt)[-1])
        except Exception:
            LOGGER.warning("Outdoor temperature behind the walls not read from the log", exc_info=True)
        self.observer.set_outdoor_lag(p, value)

    def _save(self) -> None:
        self.state["observer"] = self.observer.state
        self.state["controller"] = self.ctrl
        self.state["load_forecast"] = self.load
        self.state["hp_power_samples"] = get_hp_power_tracker().dump()
        self.state["fire"] = dict(forecast.FIRE_STATE)
        self.state["fire_run"] = dict(forecast.FIRE_RUN)
        try:
            state_store.save(self.state)
        except OSError:
            LOGGER.warning("State save failed", exc_info=True)

    def _finish(self, row: Dict[str, Any], pub: outputs.Publisher, code: int,
                attrs: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        row["status"] = code
        self.state["last_good"] = float(getattr(self, "_now", time.time()))
        try:
            pub.status(code, attrs)
        except Exception:
            LOGGER.warning("Status not published", exc_info=True)
        self._log(row)
        self._save()
        return row

    def _actual_outlet(self, states: Dict[str, Any], m: Any, sending: bool,
                       published: Optional[float]) -> tuple:
        """(outlet, source) the heating really runs with – controller "A" of the comparison (0.57.0).

        Sending: FloorTwin's own setpoint in HA.  Shadow: the heat pump's own supply setpoint
        (``hp_supply_setpoint_entity``), else the legacy add-on's outlet only while it really runs
        (a stale ``sensor.ml_vorlauftemperatur`` is ignored), else the measured supply while the
        floor loop heats.  Shadow needs nothing from the legacy add-on."""
        if sending:
            return published, "floortwin"
        if config.HP_SUPPLY_SETPOINT_ENTITY:
            v = num(self.ha.get_state(config.HP_SUPPLY_SETPOINT_ENTITY, states))
            if v is not None:
                return v, "hp_setpoint"
        if published is not None and outputs.legacy_active(states):
            return published, "legacy"
        heating = m is not None and m.outlet is not None and (
            m.heating_floor or (m.inlet is None and m.power_kw is not None and m.power_kw > 0.3 and not m.dhw))
        if heating:
            return m.outlet, "measured_supply"
        return None, None

    # -- main ------------------------------------------------------------------
    def _room_missing(self, now: float, m: Any, target: Optional[float], row: Dict[str, Any]) -> bool:
        """0.92.3: True when the room sensor has been missing for ``fallback_room_missing_min`` and
        the model heating curve should be sent (target and outdoor known).  Before, nothing was sent
        and the heat pump kept the last supply setpoint for as long as the sensor was away.
        0.134.0: a sensor that stands still has been missing since its last new value, so the curve comes at once."""
        if m.room is not None:
            self.state.pop("room_missing_since", None)
            return False
        still = self._still.get(str(config.INDOOR_TEMP_ENTITY)) or {}
        since = float(still["since"] if still.get("does") == "curve" else self.state.setdefault("room_missing_since", float(now)))
        missing_min = (now - since) / 60.0
        limit = float(config.FALLBACK_ROOM_MISSING_MIN or 0)
        if limit <= 0 or (missing_min < limit and not still.get("does")) or target is None or m.outdoor is None:
            return False
        row["room_fallback"] = {"missing_min": round(missing_min), "since": iso(since), **({"still": True} if still.get("does") else {})}
        LOGGER.warning("Room temperature missing for %.0f min – sending the model heating curve", missing_min)
        return True

    def run_cycle(self, now: Optional[float] = None) -> Dict[str, Any]:
        now = float(now if now is not None else time.time())
        row: Dict[str, Any] = {}
        try:
            row = self._run_cycle(now)
            self._failed = 0
            self.state.pop("failed_since", None)
        except Exception as exc:                 # noqa: BLE001 - shown, reported and tried again next cycle
            LOGGER.exception("Cycle failed")
            other = self._other_state(now) if self._failed + 1 == ERROR_CYCLES else None
            row = self._cycle_failed(now, exc) if other is None else other
        finally:
            self._last_status = row.get("status") if isinstance(row, dict) else None
            self._last_sent = bool(isinstance(row, dict) and row.get("sent"))
            self._last_t = now
            self._probe_t = now
        return row

    def _other_state(self, now: float) -> Optional[Dict[str, Any]]:
        """0.133.1: one broken value in the stored state would end every cycle with an error, for good.

        After ``ERROR_CYCLES`` of them the cycle runs with the copy of the state, then with an empty one, and what works
        stays.  When both fail, the state is not the reason and stays as it is (None)."""
        old = self.state
        state_store.set_aside()
        for name, state in (("copy", state_store.load_copy()), ("empty", state_store.fresh())):
            if state is None:
                continue
            try:
                self._use_state(state)
                row = self._run_cycle(now)
            except Exception:                    # noqa: BLE001 - the next one, or the old one again
                LOGGER.info("The cycle fails with the %s state as well", name)
                continue
            self._failed = 0
            row["state_replaced"] = name
            LOGGER.warning("The stored state made every cycle fail – going on with %s", "its copy" if name == "copy" else "an empty one")
            return row
        self._use_state(old)
        return None

    def _cycle_failed(self, now: float, exc: Exception) -> Dict[str, Any]:
        """0.133.1: the cycle ended with an error, so no setpoint was computed.  Before, only the add-on's log knew: the
        status stayed "OK" while the heat pump kept an old setpoint.

        The status says so and keeps ``last_updated`` of the last good cycle: the automation then takes over with the
        heating curve.  After ``ERROR_CYCLES`` in a row a push message goes out and the frequency cap is released."""
        self._failed += 1
        text = f"{type(exc).__name__}: {exc}"[:200]
        row: Dict[str, Any] = {"type": "cycle", "ts": iso(now), "mode": config.MODE, "status": outputs.STATE_ERROR, "error": text}
        try:
            since = float(self.state.setdefault("failed_since", float(now)))
            states = self.ha.get_all_states()
            pub = outputs.Publisher(self.ha, str(config.MODE) == "active" and not outputs.legacy_active(states))
            good = num(self.state.get("last_good"))
            pub.status(outputs.STATE_ERROR, {"error": text, "since": iso(since), "failed_cycles": self._failed},
                       at=since if good is None else good)
            if self._failed >= ERROR_CYCLES:
                dhw_on = bool(self.ha.get_state(config.DHW_STATUS_ENTITY, states, is_binary=True)) if config.DHW_STATUS_ENTITY else False
                self._free_frequency(pub, row, now, states, num(self.ha.get_state(config.OUTDOOR_TEMP_ENTITY, states)), dhw_on)
            if self._failed == ERROR_CYCLES:
                health.cycles_failed(self.ha, self._failed, text)
        except Exception:                        # noqa: BLE001 - Home Assistant is probably away, too
            LOGGER.warning("The error could not be reported", exc_info=True)
        self._log(row)
        return row

    def _run_cycle(self, now: float) -> Dict[str, Any]:
        self._now = now
        if config.reload_if_changed():          # options changed (e.g. "Übernehmen" in the dashboard)
            LOGGER.info("Options file changed – options reloaded without restart")
        now_local = datetime.fromtimestamp(now).astimezone()
        want_active = str(config.MODE) == "active"
        # Outside active_hours FloorTwin keeps writing, but only the model's
        # heating curve (controller C is not in charge, its integral is frozen).
        outside_hours = want_active and not in_active_hours(config.ACTIVE_HOURS, now_local)
        pub = outputs.Publisher(self.ha, want_active)
        row: Dict[str, Any] = {"type": "cycle", "ts": iso(now), "mode": config.MODE}
        row_rebased = None
        if outside_hours:
            row["outside_active_hours"] = True
        try:
            states = self.ha.get_all_states()
        except Exception as exc:
            LOGGER.warning("Home Assistant not reachable: %s", exc)
            row.update(status=outputs.STATE_NETWORK, error=str(exc))
            health.ha_unreachable(now)               # 0.89.0: an event once it is back
            self._log(row)
            return row
        # 0.56.0: the legacy lock comes first – the off / cooling / blocking / missing paths
        # below also publish (status, blocking setpoint) and must not write while it runs.
        self._still = still = self._standing_still(states, now, row)
        try:                                     # 0.89.0: sensor health, outage notifications
            row["health"] = health.update(self.ha, states, now, pub, self._hanging(), still)
            health.maybe_start_history(self.ha, now)
        except Exception:
            LOGGER.warning("Sensor health check failed", exc_info=True)
        self._without_standing_still(states, still)          # after the check, which must see the sensor as it is
        if pub.active and outputs.legacy_active(states):
            LOGGER.warning("Legacy add-on still active – FloorTwin does not send (stop the legacy add-on)")
            pub.active = False
            row["legacy_lock"] = True

        if config.TWO_NODE_FIT_ENABLED:
            try:
                fit.maybe_start(now_local)
            except Exception:
                LOGGER.debug("Fit scheduler failed", exc_info=True)
        try:                                     # COP map from the history: once, or when asked (0.24.0)
            merged = copmap_job.merge(self.load)
            if merged:
                LOGGER.info("COP map rebuilt from the history: %s", merged)
            copmap_job.maybe_start(self.ha, self.load)
        except Exception:
            LOGGER.warning("COP map history job failed", exc_info=True)
        try:                                     # history import: apply / remove when asked (0.40.0)
            import_job.maybe_start(self.ha)
        except Exception:
            LOGGER.warning("History import job not started", exc_info=True)
        try:                                     # compressor profile: learn the old history once (0.24.0)
            hpprofile.maybe_backfill(self.ha)
        except Exception:
            LOGGER.debug("Compressor profile backfill not started", exc_info=True)
        try:                                     # defrost profile: learn the old history once (0.28.0)
            if not hpprofile.running_backfill():
                dfprofile.maybe_backfill(self.ha)
        except Exception:
            LOGGER.debug("Defrost profile backfill not started", exc_info=True)
        try:                                     # 0.75.0: measured energy per hour for the statistics
            if not hpprofile.running_backfill() and not dfprofile.running_backfill():
                stats.maybe_update(self.ha, now)
        except Exception:
            LOGGER.debug("Statistics update not started", exc_info=True)
        try:                                     # hydraulic balancing: once a day after the night
            balance_job.maybe_start(self.ha, now_local)
        except Exception:
            LOGGER.warning("Hydraulic balancing evaluation failed", exc_info=True)
        try:                                     # 0.137.0 (under trial): today's backup
            backup.maybe_start(self.ha, now)
            backup.publish(pub)
        except Exception:
            LOGGER.warning("Backup not started", exc_info=True)

        self._hold_inputs(states, now, row)
        if config.HEATING_CONTROL_ENTITY:
            raw_mode = self.ha.get_state(config.HEATING_CONTROL_ENTITY, states)
            mode = config.climate_mode(raw_mode)
        else:                                    # 0.56.0: no heating control entity = always heating
            raw_mode, mode = None, "heating"
        if mode in ("heating", "cooling"):
            self.state["last_active_mode"] = mode
        # 0.108.2: after the sensor check above, which must see the outage
        status_before = dict((self.state.get("status_last") or {}).get(config.DHW_STATUS_ENTITY) or {})
        held = self._hold_status(states, now)
        if held:
            row["status_held"] = held
        self._ignore_hanging(states, now, row)
        dhw_hangs = config.DHW_STATUS_ENTITY in self._hanging()
        m = read_measurement(self.ha, states, now)
        if solar.estimated():                    # 0.106.0: no PV sensor – the sun from the sky
            est = sunestimate.now_kw(states, now)
            m.sun_est_kw = est["kw"]
            row["sun_estimate"] = {"clearness": rnd(est["clearness"], 2), "source": est["source"]}
        if m.outdoor is None:                    # 0.56.0: outdoor sensor missing – the forecast's "now"
            m.outdoor = forecast.outdoor_now(self.ha, datetime.fromtimestamp(now, tz=timezone.utc))
            row["outdoor_from_forecast"] = m.outdoor is not None
        last_out = self.state.get("last_outdoor") or {}
        if m.outdoor is None and last_out.get("t") is not None \
                and (now - float(last_out["t"]) <= OUTDOOR_HOLD_S or m.room is not None):
            # 0.92.3: neither sensor nor forecast – the last value.  0.133.1: with a room temperature for as long as it
            # takes (an empty sensor battery): the room corrects what is wrong with it, a frozen setpoint does not
            m.outdoor = float(last_out["value"])
            row["outdoor_held"] = {"value": m.outdoor, "age_min": round((now - float(last_out["t"])) / 60.0)}
        elif m.outdoor is not None and not row.get("outdoor_from_forecast"):
            self.state["last_outdoor"] = {"value": float(m.outdoor), "t": float(now)}
        if snowpv.enabled():                     # 0.141.0: snow on the PV modules
            try:
                self._snow_on_pv(m, states, now, row)
            except Exception:                    # noqa: BLE001 - the PV counts as before
                snowpv.NOW.clear()
                LOGGER.warning("Snow on the PV modules not checked", exc_info=True)
        p, p_source = active_params(m.flow_lpm)
        self._hold_fire_temp(m, now, row)              # 0.74.1: sensor unavailable → last value
        fire_info = None
        if m.fire_temp is not None:                    # 0.35.0: follow the fire by its temperature
            try:
                fireplace.track(forecast.FIRE_RUN, now, m.fire_temp)
                fire_info = fireplace.summary(forecast.FIRE_RUN, now, m.fire_temp)
                if row.get("fire_temp_held"):          # 0.74.1: estimated, the sensor is unavailable
                    fire_info.update(held=True, held_since=row["fire_temp_held"]["since"],
                                     last_temp=row["fire_temp_held"]["last_temp"])
            except Exception:
                LOGGER.warning("Fireplace tracking failed", exc_info=True)
        signature = [p_source] + [round(getattr(p, k), 4) for k in ("cr", "cs", "r", "u", "gpv", "bl", "gfp", "q0", "s0", "eta")]
        if p.sun_ref:
            signature.append(round(p.sun_ref, 4))         # 0.105.0
        if p.lag_h:
            signature.append([round(p.lag_h, 2), round(p.uw, 4)])      # 0.111.0
        self._note_sensors(m, p, now, row)
        if presence.configured():                             # 0.114.0: nobody at home (under trial)
            try:
                presence.begin(now)
                m.away = presence.away_now(states)
                m.presence_kw = presence.heat_kw(m.away, now)
            except Exception:
                LOGGER.warning("Presence not used", exc_info=True)
        self.observer.profile = gains.observer_coef()         # 0.109.0: None unless switched on
        others = self._other_params_changed(p)
        if self.state.get("params_signature") != signature or others:
            reason = ("first start / legacy import" if self.state.get("params_signature") is None
                      else "parameter set changed")
            start = 0.0
            before = self._params_used()
            # 0.105.0: switching the sun heat's yearly course is no new set – nothing to start again
            # (0.108.2: without the flow, which is measured anew every cycle)
            only_sun = before is not None and replace(before, sun_ref=p.sun_ref, flow_lpm=p.flow_lpm) == p
            if (config.TWO_NODE_DISTURBANCE_KEEP or only_sun) and before is not None and self.observer.ready:
                old_dist = self.observer.x[2]        # 0.99.0: carried over instead of reset
                hours = self._replay_observer(before, p, reason)     # 0.108.1: as if p had been in charge
                if hours is None:
                    self.observer.transfer(before, p, reason)
                row["observer_transfer"] = {"from": rnd(old_dist, 3), "to": rnd(self.observer.x[2], 3),
                                            "hours": rnd(hours, 1)}
                self.state["params_signature"] = signature
        elif config.TWO_NODE_DISTURBANCE_KEEP and not self.state.get("dist_replay_01090"):
            # one-time (0.108.1): a change during a fire or sunshine had put its heat into the lasting part;
            # again with 0.109.0, because the 72 h of 0.108.1 kept half of the value they started from
            old_dist = self.observer.x[2] if self.observer.ready else None
            hours = self._replay_observer(p, p, "once after the update")
            if hours is not None:
                row["observer_transfer"] = {"from": rnd(old_dist, 3), "to": rnd(self.observer.x[2], 3),
                                            "hours": rnd(hours, 1)}
        self.state["dist_replay_01090"] = True
        self.state.pop("dist_replay_01081", None)
        if self.state.get("params_signature") != signature:
            if p_source == "auto" and self.state.get("params_signature") is not None:
                from . import fit as tf          # 0.78.2: start from the disturbance the new set needs
                start = tf.auto_dist_start()
            if self.observer.rebase(reason, start):
                row_rebased = reason if not start else f"{reason}, start {start:+.2f} kW"
            self.state["params_signature"] = signature
        self._start_walls(p, m, now)
        self.state["params_used"] = p.as_dict()
        self._log_params(p, now)
        if p_source == "auto" and fit.set_name() != "ordinary":
            row["params_set"] = fit.set_name()       # 0.99.0: the set fitted with the heat balance, 0.111.0: weather
        LOGGER.debug("Inputs: room=%s outdoor=%s supply=%s return=%s heat=%s kW pv=%.2f kW sun=%s fire=%s dhw=%s "
                     "mode=%s (%s=%r) params=%s %s", m.room, m.outdoor, m.outlet, m.inlet, m.power_kw, m.pv_kw, m.sun,
                     m.fireplace, m.dhw, mode, config.HEATING_CONTROL_ENTITY, raw_mode, p_source, signature[1:])
        reasons = blocking.blocking_reasons(self.ha, states)
        is_blocking, grace = blocking.update(self.state, now, reasons)
        if mode == "off" and (is_blocking or grace):
            # e.g. the operating-mode sensor shows hot water during DHW: still the heating season
            mode = self.state.get("last_active_mode", "heating")
            row["mode_during_blocking"] = str(raw_mode)
            LOGGER.info("Climate mode: %s reports %r during %s – treated as %s", config.HEATING_CONTROL_ENTITY,
                        raw_mode, "blocking" if is_blocking else "grace", mode)

        if config.COOLING_CONTROL_ENABLED and coolplan.wanted(mode, raw_mode, self.state.get("hvac_demand") or {},
                                                               coolplan.state(self.state), now, m):
            row["cooling_decided"] = str(raw_mode)        # 0.139.0: the sensor shows what the heat pump does, FloorTwin decides
            mode = self.state["last_active_mode"] = "cooling"
        if mode == "cooling":                         # 0.139.0: cold is negative, whatever the sensor says
            m.power_kw = coolplan.signed_kw(coolplan.state(self.state), m, self._freq_now(states))
        # observer – every cycle
        last_t = self.observer.state.get("t")
        dhw_unknown = None                            # 0.108.2: status unavailable – what it was before
        if last_t and status_before and float(last_t) - float(status_before["t"]) <= STATUS_HOLD_S:
            dhw_unknown = bool(status_before["on"])
        energies = loadforecast.interval_energies(self.ha, float(last_t), now, dhw_unknown, no_dhw=dhw_hangs) if last_t else None
        ip = energies["heat_mean_kw"] if energies else None
        if mode == "cooling" and ip is not None and not m.dhw and coolplan.state(self.state).get("unsigned"):
            ip = m.power_kw if abs(ip) < 0.1 else -abs(ip) if m.outlet is None or m.inlet is None or m.outlet < m.inlet + 0.5 else ip
        delivered = ip if ip is not None else m.power_kw          # heat into the floor since the last cycle
        self._delivered = delivered
        if energies:                                  # measured energy of the interval (plan vs reality)
            row["energy"] = {k: rnd(float(energies.get(k) or 0.0), 4) for k in
                             ("heat_kwh", "el_heat_kwh", "el_kwh", "heat_hours", "hours")}
        # defrost as a ± energy balance (every cycle, also while blocked)
        defrost_on = bool(config.DEFROST_STATUS_ENTITY and config.DEFROST_STATUS_ENTITY in (reasons or []))
        self._defrost_on = defrost_on
        if m.dhw:
            self.ctrl["pause_since"] = None               # 0.131.0: hot water ends controller C's pause
        if config.HP_COMPRESSOR_FREQUENCY_ENTITY and not (self._fl_ctx or {}).get("enabled"):      # else every minute
            self._see_delay(now, states, num(self.ha.get_state(config.HP_COMPRESSOR_FREQUENCY_ENTITY, states)), bool(m.dhw or defrost_on))
        try:
            dfr = hpdrive.defrost_update(self.ctrl.setdefault("hp", {}), now, defrost_on, energies,
                                         (now - float(last_t)) / 3600.0 if last_t else 0.0,
                                         now_local.date().isoformat())
        except Exception:
            LOGGER.warning("Defrost balance failed", exc_info=True)
            dfr = {"open": False}
        if dfr.get("open") or dfr.get("closed"):
            row["defrost"] = dfr
            LOGGER.info("Defrost balance: %s – taken %.2f kWh, returned %.2f kWh, wanted %.2f kW → balance %+.2f kWh%s",
                        "open (%.0f min, %d defrost(s))" % (dfr.get("minutes", 0), dfr.get("defrosts", 1))
                        if dfr.get("open") else dfr.get("closed"), dfr.get("taken_kwh", 0.0),
                        dfr.get("returned_kwh", 0.0), dfr.get("wanted_kw", 0.0), dfr.get("balance_kwh", 0.0),
                        "; %.2f kWh not repaid in time (controller C replaces it via the screed)" % dfr["rest_kwh"] if dfr.get("rest_kwh") else "")
        prev_supply = num((self.observer.state.get("last_input") or {}).get("outlet"))   # interval start
        obs_info = self.observer.observe(now, m, p, ip)
        m.outdoor_lag = self.observer.outdoor_lag
        if energies and last_t:
            sup = [v for v in (prev_supply, m.outlet) if v is not None]
            loadforecast.learn(self.load, float(last_t), now, energies, m.outdoor, mode,
                               supply_c=sum(sup) / len(sup) if sup else None)
        for res in self.observer.resolve(now):
            self._log(res)
        x = self.observer.x if self.observer.ready else None
        if fire_info:
            row["fire"] = fire_info
        if (m.fireplace or 0.0) > 0.02:
            self.state["fire_seen"] = float(now)          # 0.141.0: the plan aims higher after a fire
        try:
            self._after_gains(p, m, states, now)          # also during hot water and while off
        except Exception:                                 # noqa: BLE001 - controller C then aims at the target
            self.aim_k = 0.0
            LOGGER.warning("Sun and fire of the last hours failed", exc_info=True)
        row.update(climate=mode, params_source=p_source, meas=m.as_log(), observer=obs_info,
                   state={"room": rnd(x[0]), "screed": rnd(x[1]), "dist_kw": rnd(x[2], 4),
                          "dist_slow_kw": rnd(self.observer.slow_dist, 4),
                          "sd_screed": rnd(self.observer.screed_sd(), 3),
                          "sd_dist": rnd(self.observer.dist_sd(), 4),
                          **({} if self.observer.profile is None            # 0.109.0: known heat besides dist_kw
                             else {"profile_kw": rnd(gains.value_at(self.observer.profile, now), 4)})} if x else None,
                   blocking=reasons or None, grace=grace,
                   published_outlet=num(self.ha.get_state(config.TARGET_OUTLET_TEMP_ENTITY, states)))
        if mode == "heating" and self.state.pop("cooling_was_sent", False):
            row["published_outlet"] = self.state["last_sent"] = None    # 0.139.0: no step limit from a setpoint for cooling
        row["missing_heat_kw"] = missingheat.current_kw()        # 0.97.0; in the plan: storage.missing_heat_kw
        # building heat load at the target (every cycle, every mode)
        try:
            b_mode = "cooling" if mode == "cooling" else "heating"
            b_entity = (config.TARGET_INDOOR_TEMP_COOLING_ENTITY or config.TARGET_INDOOR_TEMP_ENTITY) \
                if b_mode == "cooling" else config.TARGET_INDOOR_TEMP_ENTITY
            gain_now = float(tn.gains_kw(p, m.sun_kw, m.sun, m.fireplace, x[2] if x else 0.0,
                                         afternoon_share=tn.afternoon(now), season=solar.season(now))) \
                + gains.value_at(self.observer.profile, now) + _wind_now(p, m) + _walls_now(p, m) \
                + (m.presence_kw or 0.0)
            b = building.publish(pub, p, num(self.ha.get_state(b_entity, states)), m.outdoor, b_mode,
                                 gain_now, p_source)
            if b is not None:
                row["building_load_kw"] = rnd(b, 3)
        except Exception:
            LOGGER.warning("Building load sensor failed", exc_info=True)
        try:                                     # 0.100.0: for the automation while FloorTwin is silent
            building.publish_curve(pub, p, num(self.ha.get_state(config.TARGET_INDOOR_TEMP_ENTITY, states)),
                                   m.outdoor, p_source)
        except Exception:
            LOGGER.warning("Heating curve sensor failed", exc_info=True)
        try:                                     # 0.138.0 (under trial): heating limit, cooling start, demand – computed also while off
            self._hvac_demand(pub, p, m, states, now, x, row)
        except Exception:
            LOGGER.warning("Heating limit and cooling start failed", exc_info=True)
        try:                                     # 0.139.0 (under trial): when to cool; learns the heat pump's cooling also while off
            self._cooling_plan(pub, p, m, x, states, now, mode, defrost_on, row)
        except Exception:
            row.pop("cooling_plan", None)
            LOGGER.warning("Cooling plan failed", exc_info=True)
        a_out, a_src = self._actual_outlet(states, m, pub.active, row.get("published_outlet"))
        row["A"] = {"outlet": a_out, "source": a_src}
        if config.HP_SUPPLY_SETPOINT_ENTITY:     # 0.94.0: does the heat pump follow? (setup check)
            row["hp_setpoint"] = rnd(num(self.ha.get_state(config.HP_SUPPLY_SETPOINT_ENTITY, states)), 1)
        if household.configured():              # 0.95.0: household per hour of day for the PV surplus
            house_w = num(self.ha.get_state(config.HOUSEHOLD_POWER_ENTITY, states))
            if house_w is not None:
                hp_w = num(self.ha.get_state(config.POWER_CONSUMPTION_ENTITY, states)) \
                    if config.POWER_CONSUMPTION_ENTITY else None
                house_kw = household.without_heat_pump(house_w, hp_w)
                row["meas"]["house_kw"] = rnd(house_kw, 3)
                household.update(self.state, datetime.fromtimestamp(now, tz=timezone.utc), house_kw)
        if row_rebased:
            row["observer_rebased"] = row_rebased
        if x is not None:
            LOGGER.info("Observer: room %.2f °C, screed %.2f °C (±%.2f), unexplained heat %+.2f kW, heat in %s kW (%s)",
                        x[0], x[1], self.observer.screed_sd() or 0.0, x[2],
                        obs_info.get("power_kw"), obs_info.get("power_source", obs_info.get("status")))
        self.plan_now = None
        self.plan_missing = "observer not ready" if x is None or (self.observer.age_s(now) or 0) > MAX_GAP_S \
            else ("indoor temperature missing" if m.room is None else None)
        try:                                          # evaporator / countdown (0.28.0)
            dl = dfprofile.live(states)
            if dl:
                row["defrost_live"] = dl
        except Exception:
            LOGGER.debug("Defrost live values failed", exc_info=True)
        try:                                          # outdoor forecast bias (0.27.0)
            # 0.108.2: never from a value that is the forecast itself or an old one
            measured = None if row.get("outdoor_from_forecast") or row.get("outdoor_held") else m.outdoor
            ob = forecast.update_bias(measured, datetime.fromtimestamp(now, tz=timezone.utc))
            if ob:
                row["outdoor_bias"] = dict(ob, applied_h1_k=rnd(forecast.bias_k(1.0), 2))
        except Exception:
            LOGGER.debug("Outdoor bias failed", exc_info=True)
        try:                                          # hot water: charges, demand, candidates (0.33.0)
            self._dhw_prepare(now, states, m)
        except Exception:
            self.dhw_prep = None
            LOGGER.warning("DHW planning failed", exc_info=True)
        try:                                          # 0.110.0: heat the next defrost will take
            self._defrost_due(now, last_t, states, m, x, row)
        except Exception:
            self.defrost_due_kwh = 0.0
            LOGGER.warning("Heat due for the next defrost failed", exc_info=True)
        self.room_shift = None                        # 0.84.0: weighted room mean (rooms.py)
        if mode == "heating" and x is not None and m.room is not None and rooms.mode() != "off":
            try:
                self._room_control(pub, now, states, m, x, row)
            except Exception:
                LOGGER.warning("Room control failed", exc_info=True)
        # Storage plan in every heating-season cycle (also during DHW/defrost and grace):
        # it only needs the observer state, the target and the forecasts.
        if (str(config.STORAGE_MODE) != "off" and mode == "heating" and x is not None and m.room is not None
                and (self.observer.age_s(now) or 0) <= MAX_GAP_S):
            target_now = num(self.ha.get_state(config.TARGET_INDOOR_TEMP_ENTITY, states))
            if target_now is not None:
                try:
                    self._storage_plan(pub, now, states, p, m, x, target_now, row)
                except Exception as exc:
                    self.plan_missing = f"planner error: {type(exc).__name__}"
                    LOGGER.warning("Storage planner failed", exc_info=True)
            else:
                self.plan_missing = "target temperature missing"
                LOGGER.info("Storage plan: no target temperature – skipped")
        # after the plan: the forecast contains the planned heat only when the plan really controls
        # (storage active, FloorTwin sends: mode active, inside active_hours, legacy add-on stopped)
        plan_controls = bool(self.storage_active() and self.plan_now is not None and want_active
                             and not outside_hours and not outputs.legacy_active(states))
        row["load_forecast_from_plan"] = plan_controls
        try:
            self._dhw_decide(pub, now, states, m, row,
                             allowed=want_active and not outputs.legacy_active(states))
        except Exception:
            LOGGER.warning("DHW decision failed", exc_info=True)
        if config.HEAT_FORECAST_ENABLED:
            try:
                self._load_forecast(pub, now, states, mode, p, m, x, row, plan_controls)
            except Exception:
                LOGGER.warning("Load forecast failed", exc_info=True)

        if mode == "off":
            no_mode = bool(config.HEATING_CONTROL_ENTITY and raw_mode is None)
            self._free_frequency(pub, row, now, states, m.outdoor, bool(m.dhw), outage=no_mode)
            if no_mode:
                # 0.89.0: unavailable / unknown is a missing sensor, not "heating off" (nothing is sent)
                row["missing"] = [str(config.HEATING_CONTROL_ENTITY)]
                return self._finish(row, pub, outputs.STATE_MISSING_SENSORS, {"missing": row["missing"]})
            if coolplan.state(self.state).get("drive"):
                return self._cooling_control(row, pub, m, states, over=True)
            return self._finish(row, pub, outputs.STATE_OFF)
        if mode == "cooling":
            self._free_frequency(pub, row, now, states, m.outdoor, bool(m.dhw))
            return self._cooling(row, pub, p, m, states)
        if is_blocking:
            extra = {"blocking_reasons": reasons}
            try:
                self._blocking_setpoint(pub, row, states, m, x, extra, p)
            except Exception:
                LOGGER.warning("Setpoint during blocking failed", exc_info=True)
            if m.dhw and x is not None and not (self.storage_active() and self.plan_now):
                self._c_forecast_dhw(row, p, m, x, states, now)
            return self._finish(row, pub, outputs.STATE_BLOCKING, extra)

        target = num(self.ha.get_state(config.TARGET_INDOOR_TEMP_ENTITY, states))
        room_fallback = self._room_missing(now, m, target, row)          # 0.92.3
        if (target is None or m.room is None or m.outdoor is None) and not room_fallback:
            missing = [e or n for e, n, v in ((config.TARGET_INDOOR_TEMP_ENTITY, "target_indoor_temp_entity", target),
                                              (config.INDOOR_TEMP_ENTITY, "indoor_temp_entity", m.room),
                                              (config.OUTDOOR_TEMP_ENTITY, "outdoor_temp_entity", m.outdoor))
                       if v is None]
            self._free_frequency(pub, row, now, states, m.outdoor, bool(m.dhw), outage=True)
            row["missing"] = missing                             # 0.133.1: the pages name them
            return self._finish(row, pub, outputs.STATE_MISSING_SENSORS, {"missing": missing})

        price_info: Dict[str, Any] = {}
        try:
            price_info = pricing.current_info(
                self.ha, mode, power_w=num(self.ha.get_state(config.POWER_CONSUMPTION_ENTITY, states)),
                thermal_kw=m.power_kw, pv_now_w=m.pv_kw * 1000.0, dhw=m.dhw,
                defrost=bool(defrost_on or dfr.get("open")),     # recovery not yet repaid: no sample
                now=datetime.fromtimestamp(now, tz=timezone.utc))
        except Exception:
            LOGGER.warning("Expected power / price info failed", exc_info=True)
        # The price/PV offsets never shift the target directly (owner's decision, 0.13.0): they are
        # only the comfort band of the storage planner – used by the shadow plan, and executed by
        # storage_mode active.  Without a valid plan controller C holds the plain target.
        use_plan = self.storage_active() and self.plan_now is not None
        offset = 0.0
        price_info["band_source"] = "storage_plan" if use_plan else "not_applied"
        if self.storage_active() and not use_plan:
            row["storage_fallback"] = self.plan_missing or "no plan"
            LOGGER.warning("Storage active but no valid plan this cycle (%s) – controller C on the plain target",
                           row["storage_fallback"])
        target_eff = target
        if self.room_shift is not None and len(self.room_shift):        # 0.84.0: room_control_mode active
            target_eff = target + float(self.room_shift[0])
        if price_info.get("power"):
            pw = price_info["power"]
            LOGGER.info("Target %.2f °C (price/PV offsets are only the storage band: −%.2f / +%.2f grid / +%.2f PV K; "
                        "storage_mode %s%s); expected HP + household %.2f kW (%s)", target,
                        float(config.PRICE_EXPENSIVE_OFFSET_K), float(config.PRICE_CHEAP_OFFSET_K),
                        float(config.PV_OFFSET_K), config.STORAGE_MODE,
                        ", plan executed" if use_plan else "", pw["total_kw"], pw["source"])
        row.update(target=rnd(target, 2), target_offset=rnd(offset, 3), target_eff=rnd(target_eff, 2))

        bounds = (float(config.CLAMP_MIN_ABS), float(config.CLAMP_MAX_ABS))
        # Baseline for step limit and grace: when FloorTwin sends, the value
        # that really reaches the heat pump (current state of the setpoint
        # entity, whoever wrote it); in shadow its own previous calculation.
        if pub.active:
            base = num(row.get("published_outlet"))
            base = base if base is not None else num(self.state.get("last_sent"))
        else:
            base = num(self.state.get("last_calc"))
        horizon_h = max(2, int(config.TWO_NODE_HORIZON_HOURS))
        ready = x is not None and (self.observer.age_s(now) or 0) <= MAX_GAP_S and not room_fallback
        ta = gain = None
        if ready:
            ta, gain = forecast.horizon_inputs(p, m, self.ha, states, horizon_h, disturbance_kw=x[2],
                                               disturbance_slow_kw=self.observer.slow_dist,
                                               now=datetime.fromtimestamp(now, tz=timezone.utc))
            valve = forecast.valve_steps(p, m, horizon_h, datetime.fromtimestamp(now, tz=timezone.utc))
            n_ff = max(1, min(len(ta), int(round(2 * ctune.gains()[2] / tn.STEP_H))))
            ta_ff, gain_ff = float(np.mean(ta[:n_ff])), float(np.mean(gain[:n_ff]))
            sink_ff = forecast.sink_mean_kw(p, valve, 0, n_ff)                           # 0.92.3
            steady_kw = float(tn.steady_state(p, target_eff + (0.0 if use_plan else self.aim_k), ta_ff, gain_ff, sink_ff)["power_kw"])
            boost = 0.0 if use_plan else self._dhw_precharge(p, steady_kw)
            room_c = float(x[0]) if config.CASCADE_CALM and x[0] is not None else m.room      # 0.131.0: as the storage plan
            goal = target_eff + (0.0 if use_plan else self.aim_k)                          # 0.145.0: higher after fire and sun
            before = dict(self.ctrl)
            c = controller.cascade(p, self.ctrl, now, room_c, goal, x[1], ta_ff, gain_ff,
                                   freeze=bool(grace or m.fireplace or outside_hours or use_plan or boost > 0),
                                   bounds=bounds, slab_boost=boost,
                                   sink_ff=sink_ff)
            if use_plan:
                self.ctrl["pause_since"] = self.ctrl["start_wanted"] = None      # the plan keeps its own pauses
            else:
                if x[0] is not None:                           # both ways, for the page "Entwicklung"
                    other = controller.cascade(p, before, now, m.room if config.CASCADE_CALM else float(x[0]), goal, x[1], ta_ff,
                                               gain_ff, freeze=bool(grace or m.fireplace or outside_hours or boost > 0),
                                               bounds=bounds, slab_boost=boost, sink_ff=sink_ff)["power_kw"]
                    both_kw = (other, c["power_kw"]) if config.CASCADE_CALM else (c["power_kw"], other)
                    c["calm"] = {"raw_kw": rnd(both_kw[0], 2), "calm_kw": rnd(both_kw[1], 2)}
                low = self._min_heat_now(m.outdoor, states)
                low = float(config.HP_MIN_HEAT_KW if low is None else low)
                if boost <= 0:                                 # 0.141.0: by the course of the forecast; off: for its page only
                    by_course = dict(c)
                    try:
                        foresight.apply(p, by_course, room_c, float(x[1]), goal, ta, gain,
                                        0.0 if valve is None else p.kv * np.asarray(valve, dtype=float), low, self._max_heat_now(m.outdoor, states))
                        c.update(by_course if foresight.enabled() else {"course": by_course["course"]})
                    except Exception:                          # noqa: BLE001 - the average decides then
                        LOGGER.warning("Demand by the course of the forecast failed", exc_info=True)
                self._go_on_after_dhw(p, c, m, x, states, now)
                turning = self._compressor_runs(states, delivered)
                controller.keep_start(p, c, self.ctrl, now, turning, x[1], low)
                needed = aftergains.soon((c.get("course") or {}).get("heat_kw"), low)                # 0.145.0
                controller.calm_pause(p, c, self.ctrl, now, room_c, goal, x[1], boost, needed=aftergains.enabled() and needed)
                if c.get("pause_cut"):
                    LOGGER.info("Controller C: the pause ends early, the forecast asks for heat (%.2f kW)", c["power_kw"])
                controller.start_wanted(c, self.ctrl, now, turning)
                if c.get("pause_held_min"):
                    LOGGER.info("Controller C: the pause goes on for %s min (demand %.2f kW)", c["pause_held_min"], c["power_wanted_kw"])
            c.setdefault("course", {})["used"] = foresight.enabled()
            c["error"] = rnd(target_eff - room_c)                         # against the target itself, for every page
            c["after_gains"] = {"used": aftergains.enabled(), "why": aftergains.why(self.state.get("after_gains") or {}, now), "aim_k": 0.0 if use_plan else self.aim_k}
            both = None if use_plan else self._dhw_precharge_both(p, steady_kw)
            if both:
                c["dhw_precharge"] = both                 # 0.130.0: by either demand, for the page "Entwicklung"
            if boost > 0:
                c["dhw_precharge_k"] = rnd(boost, 2)
                LOGGER.info("Controller C: screed target +%.2f K before the planned hot water charge", boost)
            else:
                self.ctrl["power_kw_last"] = c.get("power_kw")
            raw, source, code = float(c["outlet_raw"]), "C", outputs.STATE_OK
            if use_plan:
                raw, source = self._plan_outlet(p, x[1], c), "storage"
            # 0.16.0: adapt the outlet to the heat pump's degree-minute logic (start, stages, off)
            est = hpdrive.read_start_estimate(states)
            cforecast.remember_gm(self.state, states)
            c["outlet_model"] = rnd(raw, 2)
            max_now = self._max_heat_now(m.outdoor, states)
            want = 0.0 if c.get("off") else float(c.get("power_kw") or 0.0)
            self._by_plan = bool(use_plan)
            fl = self._freqlimit(pub, row, now, states, demand_kw=min(want, max_now) if max_now is not None else want,
                                 temp=self._source_temp(m.outdoor, states), dhw_on=bool(m.dhw),
                                 blocked=bool(m.dhw), why="dhw",    # 0.46.0: not the whole defrost balance
                                 net_kw=None if c.get("off") else num(c.get("plan_net_kw") if use_plan else c.get("power_kw")),
                                 max_kw=max_now)
            lag = freqlimit.lagging(fl)     # 0.61.2: compressor below the cap – pull the GM faster
            raw, hp_info = hpdrive.drive(raw, float(c.get("power_kw") or 0.0), bool(c.get("off")),
                                         supply=m.outlet, est=est, delivered_kw=delivered,
                                         st=self.ctrl.setdefault("hp", {}), now=now,
                                         frozen=bool(outside_hours),
                                         plan_heat_kw=self._plan_for_drive("heat_kw") if use_plan and self.plan_now else None,
                                         plan_min_kw=self._plan_for_drive("min_heat_kw_h") if use_plan and self.plan_now else None,
                                         min_heat_kw=self._min_heat_now(m.outdoor, states),
                                         max_heat_kw=max_now, freq_mode=fl.get("mode"),
                                         gm_target=freqlimit.gm_target(est, fl["mode"], lagging=lag)
                                         if fl.get("mode") else None, freq_lagging=lag,
                                         push_to=float(config.CLAMP_MAX_ABS) if use_plan and self.comfort_push()
                                         else None,                       # 0.83.0: comfort start
                                         setpoint=base if fl.get("window") else None)
            hpdelay.decided(self.state.setdefault("hp_delay", {}), now, None if m.dhw else hp_info.get("phase"),
                            hpdelay.raw_run_on_min(est, m.outlet, max(bounds[0], raw)))                 # 0.131.0
            hp_info["defrost"] = dfr
            hp_info["defrost_today"] = dict(self.ctrl.get("hp", {}).get("defrost_day") or {})
            c.update(outlet_raw=rnd(raw, 2), hp=hp_info)
            if hp_info.get("phase") not in (None, "frozen"):
                LOGGER.info("Heat pump: %s – wanted %.2f kW, delivered %s kW%s → outlet %.1f °C (model %.1f °C)",
                            hp_info["phase"], hp_info["demand_kw"], hp_info.get("delivered_kw"),
                            "" if not est else ", GM %s (start %s), %s min to start" % (
                                est.get("gm_now"), est.get("gm_start"), hp_info.get("minutes_to_start",
                                                                                     est.get("minutes_to_start"))),
                            raw, c["outlet_model"])
            pv_fc = forecast.pv_hourly_w(states, 6, datetime.fromtimestamp(now, tz=timezone.utc))
            pv_raw = forecast.pv_hourly_w(states, 6, datetime.fromtimestamp(now, tz=timezone.utc), raw=True)
            fire_t = None if m.fire_temp is not None else forecast.fireplace_times(
                states, datetime.fromtimestamp(now, tz=timezone.utc))
            if fire_info and fire_info.get("burning"):
                c.update(fireplace_elapsed_h=fire_info.get("age_h"), fireplace_remaining_h=fire_info.get("remaining_h"),
                         fireplace_kw=fire_info.get("kw"), fireplace_remaining_kwh=fire_info.get("remaining_kwh"))
                LOGGER.info("Fireplace: %.1f °C → %s kW, burning for %s h, about %s kWh in %s h more (learned course)",
                            m.fire_temp, fire_info.get("kw"), fire_info.get("age_h"),
                            fire_info.get("remaining_kwh"), fire_info.get("remaining_h"))
            if fire_t:
                c.update(fireplace_elapsed_h=rnd(fire_t["elapsed_h"], 2), fireplace_remaining_h=rnd(fire_t["remaining_h"], 2))
                LOGGER.info("Fireplace: burning for %.1f h, assumed %.1f h more (fireplace_duration_hours %.1f h)",
                            fire_t["elapsed_h"], fire_t["remaining_h"], float(config.FIREPLACE_DURATION_HOURS))
            c.update(observer_room=rnd(x[0]), screed=rnd(x[1]), dist_kw=rnd(x[2], 3), pv_now_kw=rnd(m.pv_kw),
                     pv_forecast_w=[round(v) for v in pv_fc], pv_shift_min=_pv_shift(),
                     pv_forecast_raw_w=[round(v) for v in pv_raw], outdoor_now=m.outdoor,
                     ff_hours=rnd(n_ff * tn.STEP_H, 2))
            LOGGER.info("Controller C: target %.2f (offset %+.2f), room %.2f → error %+.2f K; feed-forward %.1f h: "
                        "outdoor %.1f °C, gains %.2f kW (PV now %.2f kW, forecast %s W, unexplained %+.2f kW) → "
                        "screed steady %.1f °C%s, target %.1f °C (now %.1f °C, I %+.2f K) → heat %.2f kW → outlet %.1f °C%s",
                        target_eff, offset, m.room, c["error"], n_ff * tn.STEP_H, c["ta_ff"], c["gain_ff"], m.pv_kw,
                        [round(v) for v in pv_fc[:5]] or "none", x[2], c["slab_steady"],
                        " (gains exceed losses – the heat pump can only heat, so no heat needed)"
                        if c["slab_steady"] is not None and c["slab_steady"] <= target_eff else "",
                        c["slab_target"], x[1],
                        c["i_part"] or 0.0, c["power_kw"], c["outlet_raw"], " (no heat needed)" if c["off"] else "")
            if not pv_fc and config.PV_FORECAST_ENTITY:
                LOGGER.warning("PV forecast %s has no forecast FloorTwin can read – PV is only taken as measured now",
                               config.PV_FORECAST_ENTITY)
        if (outside_hours or not ready) and "freqlimit" not in row:
            self._freqlimit(pub, row, now, states, demand_kw=0.0, temp=self._source_temp(m.outdoor, states),
                            dhw_on=bool(m.dhw), blocked=True, why="dhw" if m.dhw else "inactive")
        if outside_hours or not ready:
            gain_now = float(tn.gains_kw(p, m.sun_kw, m.sun, m.fireplace, afternoon_share=tn.afternoon(now),
                                         season=solar.season(now))) \
                + _wind_now(p, m) + _walls_now(p, m)
            raw = controller.emergency_curve(p, target_eff, m.outdoor, gain_now)
            c = dict(c) if ready else {}
            c.update(outlet_c=c.get("outlet_raw"), outlet_raw=rnd(raw, 2))
            source = ("curve_outside_hours" if outside_hours else "room_missing" if room_fallback else "fallback")
            code = outputs.STATE_FALLBACK
        if True:
            # 0.19.1: the grace period after DHW/defrost no longer holds the old setpoint – the heat
            # pump drive decides (stop at once when no heat is wanted, normal drive otherwise)
            if grace:
                code = outputs.STATE_GRACE
            # start push while the compressor stands: a higher setpoint only speeds up the degree
            # minutes, so the upward step limit does not apply (it would delay the start)
            phase = (c.get("hp") or {}).get("phase")
            surplus = hpdrive.too_much(c.get("hp") or {})
            gm_down = bool(config.HP_GM_NO_STEP_LIMIT) and hpdrive.gm_pulled_down(c.get("hp") or {})
            free = hpdrive.step_limit_free(phase, raw, base, surplus=surplus, gm_down=gm_down)
            final = controller.finalize(raw, None if free else base, bounds)
            if free:
                final["steps"] = final["steps"] + ["start_push" if phase == "waiting_for_start" else
                                                   "gm_direct" if phase == "running" and raw > base else
                                                   "stage_down" if phase == "running" else "gm_direct"]
            if (c.get("hp") or {}).get("comfort_start"):
                final["steps"] = final["steps"] + ["comfort_start"]
        outlet = float(final["outlet"])
        c.update(outlet=outlet, steps=final["steps"], source=source)
        row["C"] = c
        LOGGER.info("Outlet: raw %s °C → %.1f °C (%s; safety chain: %s; baseline %s; %s)", c.get("outlet_raw"), outlet,
                    source, ",".join(final["steps"]) or "none", base,
                    "sent" if pub.active else ("not sent: legacy add-on active" if row.get("legacy_lock")
                                               else "not sent: shadow"))

        pred4 = None
        if ready:
            n = len(ta)

            est_now = hpdrive.read_start_estimate(states)
            running_now = hpdrive.is_running(est_now, delivered)
            gain_pred, valve_pred = gain, valve
            along_plan = pub.active and source == "storage"
            now_utc = datetime.fromtimestamp(now, tz=timezone.utc)
            if along_plan and not forecast.carry_in_plan():
                # 0.97.0: the room prediction along the storage plan expects what the plan expects
                gain_pred = gain - forecast.disturbance_steps(n, x[2], self.observer.slow_dist, now_utc)
            elif along_plan and missingheat.in_plan() is not None:                # 0.121.0
                gain_pred = gain - forecast.disturbance_steps(n, x[2], self.observer.slow_dist, now_utc) \
                    + forecast.plan_disturbance_steps(p, n, x[2], self.observer.slow_dist, now_utc)
                valve_pred = forecast.valve_steps(p, m, horizon_h, now_utc, plan=True)

            def leads_for(value: float) -> Dict[str, float]:
                # no heat until the compressor starts (degree minutes), then the planning model
                heating = np.ones(n)
                if not running_now:
                    wait = hpdrive.minutes_to_start(est_now, m.outlet, value)
                    if wait is not None:
                        heating[:min(n, int(math.ceil(wait / (tn.STEP_H * 60.0))) if math.isfinite(wait) else n)] = 0.0
                tr, ts_ = tn.simulate(p, m.room, x[1], ta, gain_pred, outlet=np.full(n, value), heating=heating,
                                      valve=valve_pred)
                path = heat_path if value == outlet else None
                k1 = int(round(1.0 / tn.STEP_H))
                if path is not None and n > k1:
                    # 0.59.0: after the first hour the room follows the planned heat, not a
                    # constant outlet (owner's logs: 8-h MAE 0.21 → 0.12 K, bias +0.07 → 0.00 K)
                    tr2, _ = tn.simulate(p, tr[k1 - 1], ts_[k1 - 1], ta[k1:], gain_pred[k1:],
                                         power=path[k1:n] * heating[k1:],
                                         valve=None if valve_pred is None else valve_pred[k1:n])
                    tr = np.concatenate([tr[:k1], tr2])
                return {f"{lead:g}": float(tr[int(round(lead / tn.STEP_H)) - 1])
                        for lead in LEADS_H if int(round(lead / tn.STEP_H)) <= n}

            if source == "C":
                self._c_forecast(row, p, m, x, states, now_utc, est_now, running_now, delivered, outlet)
            heat_path = self._heat_path(n, source, row.get("c_forecast")) if pub.active else None
            row["pred_path"] = None if heat_path is None else ("plan" if source == "storage" else "C")
            leads = leads_for(outlet)
            pred4 = leads.get("4")
            row["pred"] = {k: rnd(v) for k, v in leads.items()}
            # Accuracy is checked for the outlet that really reaches the heat
            # pump: FloorTwin's own when it sends, otherwise the legacy one.
            sent = outlet if pub.active else num((row.get("A") or {}).get("outlet"))
            if sent is not None:
                tracked = leads if sent == outlet else leads_for(sent)
                self.observer.add_prediction(now, sent, tracked)
                row["pred_tracked_outlet"] = rnd(sent, 2)

        self.state["last_calc"] = outlet
        if pub.active:
            self.state["last_sent"] = outlet
        row["sent"] = bool(pub.active and config.TARGET_OUTLET_TEMP_ENTITY)
        self._publish(pub, row, p_source, x, m, outlet, c, pred4, price_info, target_eff)
        extra = {"outlet": outlet, "target": rnd(target_eff, 2), "controller": source,
                 "legacy_lock": row.get("legacy_lock", False)}
        if self.storage_active():
            extra["storage_plan"] = ("executed" if source == "storage" else
                                     f"not executed: {row['storage_fallback']}" if row.get("storage_fallback")
                                     else f"not executed: {source}")
        return self._finish(row, pub, code, extra)

    def _go_on_after_dhw(self, p: Any, c: Dict[str, Any], m: Any, x: Any, states: Dict[str, Any], now: float) -> None:
        """0.132.0 (``cascade_after_dhw``): the charge just ended with the heat pump led to go on.  Controller C wants no
        heat yet but within the hour: the smallest heat until then, instead of a stop and a new start."""
        since = self.ctrl.get("after_dhw")
        if since is None:
            return
        left = controller.AFTER_DHW_H - (now - float(since)) / 3600.0
        if not config.CASCADE_AFTER_DHW or left <= 0.0:
            self.ctrl["after_dhw"] = None
        elif c["off"]:
            soon = self._c_demand_ahead(p, m, x, states, 0.0, left)
            if soon is None or soon < PLAN_OFF_KW:
                self.ctrl["after_dhw"] = None
                return
            low = self._min_heat_now(m.outdoor, states)
            controller.go_on(p, c, float(x[1]), float(config.HP_MIN_HEAT_KW if low is None else low))
            LOGGER.info("Controller C: heating goes on after the hot water with %.2f kW (%.2f kW wanted within %.0f min)",
                        c["power_kw"], soon, 60.0 * left)

    def _snow_on_pv(self, m: Any, states: Dict[str, Any], now: float, row: Dict[str, Any]) -> None:
        """0.141.0 (``pv_snow``): less electricity expected from covered modules, the sun's heat from elsewhere."""
        ta = forecast.outdoor_hourly(self.ha, snowpv.HOURS, m.outdoor, datetime.fromtimestamp(now, tz=timezone.utc))
        found = snowpv.update(self.state.setdefault("snow_pv", {}), states, now, None if "pv" in (m.missing or []) else m.pv_kw,
                              m.outdoor, ta, forecast.conditions())
        snowpv.remember(now, found["covered"])
        m.sun_est_kw = found.pop("sun_kw")
        row["snow_pv"] = found

    def _compressor_runs(self, states: Dict[str, Any], delivered: Optional[float]) -> bool:
        freq = self._freq_now(states)
        return freq > 5.0 if freq is not None else bool(delivered is not None and delivered >= 0.3)

    # -- outputs ---------------------------------------------------------------
    def _publish(self, pub, row, p_source, x, m, outlet, c, pred4, price_info, target_eff) -> None:
        digits = int(config.OUTLET_ROUND_DIGITS)
        acc = self.observer.accuracy()
        attrs_c = {k: v for k, v in c.items() if k not in ("outlet",)}
        try:                                     # 0.133.1: first and on its own – nothing else may keep it back
            pub.shared(config.TARGET_OUTLET_TEMP_ENTITY, outlet, digits=digits)
        except Exception:
            LOGGER.warning("Setpoint not published", exc_info=True)
        try:
            pub.own("sensor.floortwin_outlet", outlet, {"target": rnd(target_eff, 2), "sent": pub.active,
                                                        "actual_outlet": (row.get("A") or {}).get("outlet"),
                                                        "actual_outlet_source": (row.get("A") or {}).get("source"),
                                                        "params_source": p_source}, digits=digits)
            pub.own("sensor.floortwin_controller", c.get("slab_target"), attrs_c)
            if x is not None:
                pub.shared("sensor.ml_heating_two_node_slab_temp", x[1], {
                    "room_estimate": rnd(x[0]), "disturbance_kw": rnd(x[2], 4),
                    "return_temp": m.inlet, "heat_into_floor_kw": m.power_kw, "params_source": p_source})
            if pred4 is not None:
                pub.shared("sensor.ml_heating_two_node_predicted_indoor", pred4,
                           {"leads": row.get("pred"), "outlet": outlet})
            pub.shared("sensor.ml_heating_two_node_outlet_cascade", outlet, attrs_c)
            if acc.get("mae_4h") is not None:
                pub.shared("sensor.ml_heating_two_node_mae", acc["mae_4h"], acc, digits=3)
            self._publish_fit(pub)
            self._publish_price(pub, price_info)
        except Exception:
            LOGGER.warning("Not every sensor was published", exc_info=True)

    def _publish_fit(self, pub) -> None:
        status = fit.status()
        if not status:
            return
        f = status.get("fit") or {}
        auto = fit.auto_info()
        value = auto.get("val_mae_4h")
        if value is None:
            value = (f.get("val_mae_new") or {}).get("4h", 0.0)
        pub.shared("sensor.ml_heating_two_node_fit", value, {
            "last_run": status.get("finished_at"), "last_status": f.get("status"),
            "last_reasons": f.get("reasons"), "store_rows": status.get("store_rows"),
            "store_from": status.get("store_from"), "store_to": status.get("store_to"),
            "auto_params": auto.get("params"), "auto_accepted_at": auto.get("accepted_at"),
        }, digits=3)

    @staticmethod
    def _publish_price(pub, info: Dict[str, Any]) -> None:
        """Expected power and target offset: own sensors always, legacy-named ones when active."""
        if not info:
            return
        power = info.get("power") or {}
        if power:
            p_attrs = {"source": power.get("source"), "heat_pump_power_kw": rnd(power.get("hp_kw"), 3),
                       "household_power_offset_kw": power.get("household_kw"), "sample_count": power.get("samples"),
                       "window_hours": config.HP_POWER_WINDOW_HOURS, "fallback_kw": config.HP_EXPECTED_POWER_FALLBACK_KW}
            pub.own("sensor.floortwin_hp_expected_power", power.get("total_kw"), p_attrs, digits=3)
            pub.shared("sensor.ml_heating_hp_expected_power", power.get("total_kw"), p_attrs, digits=3)
        # the offsets are only the storage band (0.13.0): the legacy offset sensor stays at 0 (contract);
        # 0.56.0: the always-0 sensor.floortwin_target_offset is gone
        parts = {"source": info.get("band_source", "not_applied"), "applied": False,
                 "storage_mode": str(config.STORAGE_MODE),
                 "note": "the offsets are only the storage planner's comfort band",
                 "band_low_k": -float(config.PRICE_EXPENSIVE_OFFSET_K),
                 "band_grid_high_k": float(config.PRICE_CHEAP_OFFSET_K), "band_pv_high_k": float(config.PV_OFFSET_K),
                 "price_level": info.get("price_level"), "prices_available": bool(info.get("prices")),
                 "price_status": info.get("price_status", "ok" if info.get("prices") else "off")}
        pub.shared("sensor.ml_heating_cost_offset", 0.0, parts, digits=2)
        if info.get("prices"):
            pub.shared("sensor.ml_heating_price_effective", info.get("p_eff_now"), {
                "grid_price_eur_kwh": rnd(info.get("p_grid_now"), 4), "pv_share": rnd(info.get("pv_share_now"), 3),
                "feed_in_tariff_eur_kwh": config.FEED_IN_TARIFF_EUR_KWH,
                "window_mean_eur_kwh": rnd(info.get("p_eff_mean"), 4), "window_min_eur_kwh": rnd(info.get("p_eff_min"), 4),
                "window_max_eur_kwh": rnd(info.get("p_eff_max"), 4)}, digits=4)
            pub.shared("sensor.ml_heating_price_level", info.get("p_grid_now"), {
                "price_level": info.get("price_level"), "target_offset": 0.0}, digits=4)
            pub.shared("sensor.ml_heating_price_window_hours", info.get("hours"), {
                "lookahead_hours": config.PRICE_WINDOW_HOURS}, digits=0)

    # -- screed as storage (phase 2: shadow) -------------------------------------
    def _storage_plan(self, pub, now, states, p, m, x, target, row) -> None:
        hours = max(6, int(config.STORAGE_HORIZON_HOURS))
        now_dt = datetime.fromtimestamp(now, tz=timezone.utc)
        if config.ELECTRICITY_PRICE_ENABLED:
            # the price cache is otherwise filled later in the cycle (target offset):
            # without this the first plan after a restart would use the flat price
            try:
                from .price import get_price_optimizer
                get_price_optimizer().refresh_prices_if_needed(self.ha)
            except Exception:
                LOGGER.debug("Price refresh for the storage plan failed", exc_info=True)
        # 0.97.0: the plan does not expect the unexplained heat of now to go on (option)
        ta, gain = forecast.horizon_inputs(p, m, self.ha, states, hours, disturbance_kw=x[2],
                                           disturbance_slow_kw=self.observer.slow_dist, now=now_dt,
                                           carry=forecast.carry_in_plan(), plan=True)
        unexplained = None                                # 0.108.1: why the plan needs more or less than the curve
        if forecast.carry_in_plan():
            steps = forecast.plan_disturbance_steps(p, len(ta), x[2], self.observer.slow_dist, now_dt)
            unexplained = float(np.sum(steps[:int(round(24.0 / tn.STEP_H))])) * tn.STEP_H
        # 0.30.0: the plan starts from the observer's filtered room – the raw sensor's 0.01-K steps and
        # jumps of up to 0.06 K moved the next hours by kilowatts from one cycle to the next
        room = float(x[0]) if x is not None and x[0] is not None else m.room
        # 0.110.0: without the heat the next defrost will take, both runs start from the average path
        screed = float(x[1])
        if config.STORAGE_DEFROST_DUE and self.defrost_due_kwh > 0 and p.cs > 0:
            screed -= self.defrost_due_kwh / float(p.cs)
        valve = forecast.valve_steps(p, m, hours, now_dt, plan=True)                     # 0.92.3: at the screed
        shift = None
        if self.room_shift is not None and len(self.room_shift):        # 0.84.0: weighted room mean
            shift = [round(float(v), 3) for v in self.room_shift[:len(ta)]]
        # 0.95.5: the baseline ("ohne Speicher", savings) holds the same shifted target as the plan
        base = loadforecast.simulate_heat(p, room, screed, ta, gain, target, float(self.ctrl.get("i") or 0.0),
                                          (float(config.CLAMP_MIN_ABS), float(config.CLAMP_MAX_ABS)), valve=valve,
                                          target_shift=shift)
        curve = loadforecast.cop_curve(self.load, now_dt)
        cop = [loadforecast.cop_at(curve, t) for t in storage.hourly_means(ta, hours)]
        filled = None
        if config.ELECTRICITY_PRICE_ENABLED:
            # 0.31.0: hours beyond Tibber's prices from the exchange forecast (learned line) or the
            # pattern 24 h earlier instead of the mean of the known prices
            try:
                filled = pricefill.plan_prices(now_dt, hours, states, self.state)
            except Exception:
                LOGGER.warning("Price fill failed; missing hours use the mean", exc_info=True)
        prices = filled["prices"] if filled else storage.hourly_prices(now_dt, hours)
        surplus = storage.hourly_pv_surplus_kw(states, now_dt, hours, m.pv_kw, self.state)
        running = hpdrive.is_running(hpdrive.read_start_estimate(states), self._delivered,
                                     defrost=self._defrost_on)
        run_left = self._run_hours_left(now, running)
        prev = self.state.get("plan_prev") or {}
        # the comfort start is the safety net: it always counts a loss of now (0.97.0)
        gain_now = gain
        if not forecast.carry_in_plan():
            gain_now = gain + forecast.disturbance_steps(len(gain), x[2], self.observer.slow_dist, now_dt)
        elif missingheat.in_plan() is not None:           # 0.121.0
            gain_now = gain - steps + forecast.disturbance_steps(len(gain), x[2], self.observer.slow_dist, now_dt)
        hold = self._comfort_start(now, p, m, x, ta, gain_now, target + (shift[0] if shift else 0.0), running,
                                   states, prev, row)
        elapsed = (now - float(prev.get("t") or 0.0)) / 3600.0
        prev_heat = storage.shift_plan(prev["heat_kw"], elapsed, hours) \
            if prev.get("heat_kw") and 0.0 <= elapsed <= PLAN_PREV_MAX_H else None
        supply_fit = loadforecast.cop_supply_fit(self.load, now_dt)           # phase 6: learned COP vs supply
        loss = [loadforecast.supply_loss_per_k(supply_fit, c) for c in cop]
        hum = forecast.humidity_hourly(hours, now_dt)[:hours]                  # 0.28.0: defrost profile
        limits = self._heat_limits(storage.hourly_means(ta, hours), states, humidity=hum)   # 0.26.0
        self.plan_args = dict(room=room, screed=screed, ta=ta, gain=gain, target=target,
                              prices=prices, pv_surplus_kw=surplus, cop=cop, baseline_heat=base,
                              running_now=running, cop_per_k=loss, heat_limits=limits,
                              prev_heat=prev_heat, run_hours_left=run_left,
                              prices_q=storage.quarter_prices(now_dt, hours, prices),    # 0.39.0
                              heat_now_kw=self._heat_now(now, storage.hourly_means(ta, 1), hum) if running and self._delivered is not None
                              and self._delivered > 0 else None,                       # 0.82.0: soft start
                              start_hold=bool(hold),                                   # 0.83.0
                              target_shift=shift,                                      # 0.84.0
                              ta_sigma_k=forecast.sigma_k(),                           # 0.91.0
                              valve=valve,                                             # 0.92.3
                              fire_lift_k=foresight.fire_lift_k(now, self.state.get("fire_seen")))      # 0.141.0
        kmin = _first((limits or {}).get("min_kw"))
        delays = hpdelay.for_plan(self.state.get("hp_delay"), now, running=running, est=hpdrive.read_start_estimate(states),
                                  supply=m.outlet, screed=float(x[1]), dhw=bool(m.dhw or (self.dhw_prep or {}).get("dhw_on")),
                                  setpoint=float(x[1]) + float(config.HP_MIN_HEAT_KW if kmin is None else kmin) / (p.kw or 1.0),
                                  waited_min=(now - float(prev.get("announced_at") or now)) / 60.0)      # 0.131.0
        row["hp_delay"] = {**hpdelay.summary(self.state.get("hp_delay")), **delays, "used": bool(config.HP_DELAY_IN_PLAN)}
        if config.HP_DELAY_IN_PLAN:
            self.plan_args.update(delays)
        result = storage.plan(p, dhw=self.dhw_prep, **self.plan_args)
        # inputs of this plan for the dashboard's what-if simulation (0.18.0)
        storage.save_inputs(dict(ts=now_dt.isoformat(timespec="seconds"), params=p.as_dict(), room=room,
                                 screed=screed, ta=[float(v) for v in ta], gain=[float(v) for v in gain],
                                 target=float(target), prices=list(prices), pv_surplus_kw=list(surplus),
                                 cop=[float(v) for v in cop], baseline_heat=[float(v) for v in base],
                                 running_now=bool(running), cop_per_k=loss, heat_limits=limits,
                                 prev_heat=prev_heat, run_hours_left=run_left,
                                 prices_q=self.plan_args["prices_q"], heat_now_kw=self.plan_args["heat_now_kw"],
                                 start_hold=bool(hold), target_shift=shift,
                                 ta_sigma_k=self.plan_args["ta_sigma_k"], fire_lift_k=self.plan_args["fire_lift_k"], **(delays if config.HP_DELAY_IN_PLAN else {}),
                                 valve=None if valve is None else [round(float(v), 3) for v in valve],
                                 price_source=filled["source"] if filled else None,
                                 dhw={k: (self.dhw_prep or {}).get(k) for k in ("fixed_occ", "fixed_el_kwh", "fixed_rate_kw",
                                                                                "fixed_heat_occ", "candidates")}
                                 if self.dhw_prep else None))
        if result.get("status") in ("ok", "band_violated"):         # 0.36.0: planned fireplace heat
            fire_kw = forecast.fire_steps(m, states, len(ta), now_dt) * float(p.gfp)
            result["fire_kw"] = [round(float(v), 2) for v in storage.hourly_means(fire_kw, hours)]
            result.update(storage.fire_saving(result))              # 0.73.1: the fireplace heat is free
            # 0.76.1: the gross PV forecast for the charts (the plan itself uses the surplus)
            result["pv_kw"] = [round(v, 2) for v in storage.hourly_pv_kw(states, now_dt, hours, m.pv_kw)]
        if filled and result.get("status") in ("ok", "band_violated"):
            result["prices_known_hours"] = filled["tibber_hours"]
            result["price_source"] = filled["source"]
            result["price_fit"] = filled["line"]
        LOGGER.info(storage.summary_line(result))
        if result.get("status") not in ("ok", "band_violated"):
            row["storage"] = {"status": result.get("status")}
            self.plan_missing = f"solver: {result.get('status')} ({result.get('message', '')})"
            return
        self.plan_now = result
        self._add_gross_supply(result, p)
        wants = result["heat_kw"][0] >= PLAN_OFF_KW or bool(result.get("start_now"))     # 0.131.0: the start delay may fill the hour
        withdrawn = bool(prev.get("start_announced") and not running and not wants)
        announced = (not running) and wants
        est_plan = hpdrive.read_start_estimate(states) or {}
        self.state["plan_prev"] = {"t": now, "heat_kw": result["heat_kw"], "start_announced": announced,
                                   # 0.83.0: where the degree minutes stood when the start was announced
                                   "announced_at": (prev.get("announced_at") if prev.get("start_announced")
                                                    else now) if announced else None,
                                   "gm_at_announce": (prev.get("gm_at_announce") if prev.get("start_announced")
                                                      else est_plan.get("gm_now")) if announced else None}
        keys = ("status", "savings_eur", "savings_eur_per_day", "plan_cost_eur", "baseline_cost_eur",
                "band_violation_kh", "below_band_k", "reserve_used_kh",
                "prices_known_hours", "solve_ms", "solver", "plan_starts",
                "plan_longest_run_h", "baseline_starts", "baseline_longest_run_h", "min_heat_kw",
                "start_cost_eur", "min_run_hours", "min_pause_hours", "heat_limits_source", "running_now",
                "plan_change_kwh", "plan_change_eur_per_kwh", "run_hours_left", "track_c_hours",
                "fire_heat_kwh", "fire_el_kwh", "fire_saving_eur",
                "curve_heat_kwh", "curve_valve_kwh", "curve_el_kwh", "curve_cost_eur", "savings_vs_curve_eur",
                "stored_diff_kwh", "stored_diff_eur",              # 0.106.2
                "band")                                            # 0.109.1: the limits in force, for the export
        row["storage"] = {k: result.get(k) for k in keys}
        row["storage"]["start_withdrawn"] = withdrawn
        row["storage"]["unexplained_kwh"] = rnd(unexplained, 2)
        row["storage"]["missing_heat_kw"] = missingheat.in_plan()       # 0.121.0: None = the observer's disturbance
        if hold:
            row["storage"]["start_hold"] = hold
        if result.get("price_source"):
            row["storage"]["price_source"] = result["price_source"][:24]
            row["storage"]["price_fit"] = result["price_fit"]
        row["storage"].update({k: result[k][:24] for k in ("heat_kw", "baseline_heat_kw", "heat_pv_kw", "price",
                                                           "pv_surplus_kw", "room_end_of_hour", "screed_end_of_hour",
                                                           "baseline_room_end_of_hour",
                                                           "baseline_screed_end_of_hour", "supply_expected",
                                                           "baseline_supply_expected", "supply_gross_expected",
                                                           "min_heat_kw_h",
                                                           "max_heat_kw_h", "outdoor", "cop")})
        for k in ("defrost_factor_min_h", "defrost_factor_max_h", "gross_max_heat_kw_h", "humidity",
                  "fire_kw", "dhw_heat_kw", "dhw_occ", "curve_heat_kw", "pv_kw",
                  "target_shift_k"):                       # 0.111.3: the charts draw the band with it
            if result.get(k):
                row["storage"][k] = result[k][:24]
        if valve is not None:                          # 0.112.0: expected open share per hour (lowering log)
            row["storage"]["valve_share"] = [round(float(v), 3) for v in
                                             np.asarray(valve[:24 * storage.STEPS_PER_H], dtype=float)
                                             .reshape(-1, storage.STEPS_PER_H).mean(axis=1)]
        if result.get("dhw_start_h") is not None:      # 0.36.0: the dashboard shades the charge from here
            row["storage"]["dhw_start_h"] = result["dhw_start_h"]
        try:                                           # 0.72.0: the compressor frequency each hour needs
            hz = freqlimit.plan_freqs(result["heat_kw"][:24], (result.get("outdoor") or [])[:24],
                                      (result.get("humidity") or [])[:24],
                                      (self.state.get("freqlimit") or {}), off_kw=PLAN_OFF_KW,
                                      occ=None if heatwindow.enabled() else (result.get("dhw_occ") or [])[:24])
            if any(v is not None for v in hz):
                row["storage"]["freq_hz"] = hz
                row["storage"]["freq_hz_rate"] = True   # 0.73.1: hot-water hours at their rate
                result["freq_hz"] = hz
        except Exception:                              # noqa: BLE001 – display only, never stops the cycle
            LOGGER.warning("Plan frequencies failed", exc_info=True)
        attrs = {k: v for k, v in result.items()}
        attrs.update(storage_mode=str(config.STORAGE_MODE), generated_at=now_dt.isoformat(timespec="seconds"),
                     starts=[(now_dt + timedelta(hours=h)).astimezone().isoformat(timespec="minutes")
                             for h in range(result["hours"])])
        pub.own(outputs.STORAGE_PLAN_ENTITY, result["heat_kw"][0], attrs, digits=2)

    # -- hot water (0.33.0) -------------------------------------------------------
    def _dhw_hours(self) -> int:
        return max(6, int(config.STORAGE_HORIZON_HOURS))

    def _dhw_prepare(self, now: float, states: Dict[str, Any], m) -> None:
        self.dhw_prep = self.dhw_el = self.dhw_choice = None
        if not dhw.enabled():
            return
        st = self.state.setdefault("dhw", {})
        try:                                          # 0.34.0: calibration from the history
            info = dhw_calib.merge(st)
            if info:
                LOGGER.info("DHW calibration taken over: %s", info)
            dhw_calib.maybe_start(self.ha, st, datetime.fromtimestamp(now, tz=timezone.utc).astimezone())
        except Exception:
            LOGGER.warning("DHW calibration failed", exc_info=True)
        dhw_on = bool(self.ha.get_state(config.DHW_STATUS_ENTITY, states, is_binary=True))
        load_t = num(self.ha.get_state(config.DHW_LOAD_TEMP_ENTITY, states)) if config.DHW_LOAD_TEMP_ENTITY else None
        top_t = num(self.ha.get_state(config.DHW_TOP_TEMP_ENTITY, states)) if config.DHW_TOP_TEMP_ENTITY else None
        freq = num(self.ha.get_state(config.HP_COMPRESSOR_FREQUENCY_ENTITY, states)) \
            if config.HP_COMPRESSOR_FREQUENCY_ENTITY else None
        dhw.track(st, now, dhw_on, load_t, m.outdoor, ha=self.ha, freq=freq,
                  known=self.ha.get_state(config.DHW_STATUS_ENTITY, states, is_binary=True) is not None
                  and config.DHW_STATUS_ENTITY not in self._hanging())
        fired = firesave.heats_tank(getattr(m, "fire_temp", None), bool(getattr(m, "fireplace", 0.0)), load_t)
        dhw.learn_drop(st, now, load_t, top_t, dhw_on or fired)                   # 0.136.0: not the tank's own cooling
        ended = dhw.go_step(st, now, dhw_on, False, {}, False, load_t, top_t)      # hold / end a go issued before
        manual_event = dhw.take_manual_request(st, now)         # 0.61.0: dashboard button
        dem = dhw.demand(st, now, load_t, top_t)
        if manual_event:
            dem["manual_event"] = manual_event
        H = self._dhw_hours()
        now_dt = datetime.fromtimestamp(now, tz=timezone.utc)
        ta_h = forecast.outdoor_hourly(self.ha, H, m.outdoor, now_dt)
        running = (freq > 0.5) if freq is not None else hpdrive.is_running(
            hpdrive.read_start_estimate(states), self._delivered, defrost=self._defrost_on)
        try:                                          # 0.77.0: heating COP to price the defrosts' floor heat
            curve = loadforecast.cop_curve(self.load, now_dt)
            heat_cop = [loadforecast.cop_at(curve, t) for t in ta_h[:H]]
        except Exception:
            LOGGER.debug("Heating COP for the DHW plan unavailable", exc_info=True)
            heat_cop = None
        prep = dhw.prepare(st, now, dem, ta_h, H, dhw_on, load_t, running=running, heat_cop=heat_cop)
        prep.update(dhw_on=dhw_on, load_temp=load_t, top_temp=top_t, demand=dem, outdoor=m.outdoor,
                    compressor_hz=freq, event=ended)
        self.dhw_prep = prep

    def _c_runs(self, now: float) -> Optional[List[bool]]:
        """0.141.0: the compressor runs in the hours from now, by the last forecast of controller C; None = not known."""
        st = self.state.get("c_runs") or {}
        age_h = (now - float(st.get("t") or 0.0)) / 3600.0
        if not st.get("on") or not 0.0 <= age_h < 1.5:
            return None
        return [bool(v) for v in st["on"]][int(round(age_h)):]

    def _dhw_decide(self, pub, now: float, states: Dict[str, Any], m, row: Dict[str, Any], allowed: bool) -> None:
        prep = self.dhw_prep
        if not prep:
            return
        st = self.state.setdefault("dhw", {})
        dem = prep["demand"]
        H = self._dhw_hours()
        now_dt = datetime.fromtimestamp(now, tz=timezone.utc)
        cands = prep.get("candidates") or []
        idx, source = None, None
        plan = self.plan_now or {}
        if cands and self.storage_active() and plan.get("dhw_index") is not None:
            idx, source = int(plan["dhw_index"]), "storage_plan"
        elif cands:
            if plan.get("price"):
                prices, surplus = plan["price"], plan.get("pv_surplus_kw") or [0.0] * H
            else:
                prices = [None] * H
                if config.ELECTRICITY_PRICE_ENABLED:
                    try:
                        prices = pricefill.plan_prices(now_dt, H, states, self.state)["prices"]
                    except Exception:
                        LOGGER.debug("DHW prices failed", exc_info=True)
                surplus = storage.hourly_pv_surplus_kw(states, now_dt, H, m.pv_kw, self.state)
            idx, source = dhw.cheapest(prep, prices, surplus,
                                       storage.quarter_prices(now_dt, H, prices), runs=self._c_runs(now)), "cheapest"
        choice = cands[idx] if idx is not None else None
        start_now = bool(choice and choice["start_h"] <= 1e-6)
        hold = None
        if cands:
            try:                                         # 0.37.0: the cheapest starts in the log
                top = dhw.ranked(prep, plan.get("price") or [None] * H, plan.get("pv_surplus_kw") or [0.0] * H, now,
                                 prices_q=(getattr(self, "plan_args", None) or {}).get("prices_q"))
                row["dhw_candidates"] = top
                LOGGER.info("DHW starts (charge alone): %s; chosen %s (%s)",
                            ", ".join("%s %.2f €%s" % (r["start"], r["eur"], " (kept)" if r["kept"] else "")
                                      for r in top),
                            (now_dt + timedelta(hours=float(choice["start_h"]))).astimezone().strftime("%H:%M")
                            if choice else None, source)
            except Exception:
                LOGGER.debug("DHW ranking failed", exc_info=True)
        if start_now:
            later = [c for c in cands if c["start_h"] > 1e-6 and c.get("variant") != "warm"]
            prev_start = (st.get("choice") or {}).get("start")
            # 0.37.0: go only when "now" was already chosen before (or the planned time arrived) –
            # a single cycle's flip to "now" is not enough; the last possible start goes at once.
            # The band is weighed when the plan picks the start; within dhw.LOCK_H it stays (0.55.2)
            if later and (prev_start is None or float(prev_start) > now + dhw.KEEP_MATCH_S):
                hold = "confirm"
                start_now = False
                row.setdefault("dhw_hold", hold)
                LOGGER.info("DHW go held: start now chosen for the first time – confirmed in the next cycle")
        if choice and not prep.get("dhw_on") and not st.get("go"):
            if hold == "confirm":
                st["choice"] = {"start": now, "at": now}
            elif not start_now:
                st["choice"] = {"start": now + float(choice["start_h"]) * 3600.0, "at": now}
        elif not cands:
            st["choice"] = None
        event = dhw.go_step(st, now, bool(prep["dhw_on"]), start_now, dem, allowed, prep.get("load_temp"), prep.get("top_temp"))
        event = event or prep.get("event")
        if event == "go":
            st["choice"] = None
        if event == "go":                                # the plan below still shows it as the chosen start
            LOGGER.info("DHW go issued (%s)", source)
        go_on = bool(st.get("go")) and allowed
        if prep.get("fixed_el_kwh") and any(prep["fixed_el_kwh"]):
            el = list(prep["fixed_el_kwh"])
        elif choice:
            el = list(choice["el_kwh"])
        else:
            el = [0.0] * H
        self.dhw_el = el
        self.dhw_choice = dict(choice or {}, source=source)
        ta0 = m.outdoor
        lr = dhw.learned(st, ta0)
        start_iso = (now_dt + timedelta(hours=float(choice["start_h"]))).astimezone().isoformat(timespec="minutes") \
            if choice else None
        deadline_h = max(1, int(round((dem["window_end"] - now_dt).total_seconds() / 3600.0)))
        status = ("running" if prep["dhw_on"] else "go" if st.get("go") else
                  "planned" if choice else "no_demand")
        attrs = {"status": status, "kind": dem.get("kind"), "reason": dem.get("reason"),
                 "planned_start": start_iso, "duration_h": choice.get("duration_h") if choice else
                 prep.get("remaining_h", prep.get("duration_h")), "heat_kwh": dem.get("heat_kwh"),
                 "el_kwh": round(sum(el), 3), "source": source, "would_go": bool(st.get("go")) or start_now,
                 "window_start": dem["window_start"].isoformat(timespec="minutes"),
                 "window_end": dem["window_end"].isoformat(timespec="minutes"),
                 "charges_today": dem.get("charges_today"), "load_temp": prep.get("load_temp"),
                 "top_temp": prep.get("top_temp"), "go_since": iso(st["go"]["since"]) if st.get("go") else None,
                 "total_wh": int(round(sum(el) * 1000.0)), "deadline_hours": deadline_h, "ttl_minutes": 30,
                 "extra_from_h": dem.get("extra_from_h"), "manual": dem.get("manual"),
                 "manual_event": dem.get("manual_event"), "mandatory_done": bool(
                     dhw.day_state(st, dhw.service_day(dhw._local(now)).isoformat())["mandatory_done"]),
                 "from_standstill": plan.get("dhw_from_standstill") if source == "storage_plan" else None,
                 "calibrated_at": (st.get("calib") or {}).get("at"),
                 "calibration_running": dhw_calib.running(),
                 "cooling_k_per_h": {k: [None if v is None else round(float(v), 2) for v in prof]
                                     for k, prof in (st.get("drop") or {}).items() if isinstance(prof, list)},
                 "hold": hold, "preheating": prep.get("preheating"), "compressor_hz": prep.get("compressor_hz"),
                 "el_kwh_per_hour": [round(v, 3) for v in el[:24]], **lr}
        again = dhw.retry(st, dem.get("day"))
        attrs["retry"] = {"since": iso(again["since"]), "at": iso(again["at"]), "n": again["n"]} if again else None
        row["dhw"] = {k: v for k, v in attrs.items() if k != "el_kwh_per_hour"}
        if event:
            row["dhw"]["event"] = event
        try:
            pub.own(str(config.DHW_GO_ENTITY), dhw.go_value(go_on), attrs, digits=None)
        except Exception:
            LOGGER.debug("DHW go publish failed", exc_info=True)

    def _dhw_planned(self) -> Optional[Dict[str, float]]:
        """The planned charge controller C pre-charges the screed for: ``start_h``, ``duration_h`` and
        ``last_kw``, its demand before the pre-charge began."""
        ch = self.dhw_choice or {}
        prep = self.dhw_prep or {}
        if not ch.get("start_h") or prep.get("dhw_on") or (self.state.get("dhw") or {}).get("go"):
            return None
        return {"start_h": float(ch["start_h"]), "duration_h": float(ch.get("duration_h") or 0.0),
                "last_kw": float(self.ctrl.get("power_kw_last") or 0.0)}

    def _dhw_precharge(self, p, steady_kw: float) -> float:
        ch = self._dhw_planned()
        return 0.0 if ch is None else dhw.precharge_k(ch["start_h"], ch["duration_h"],
                                                      dhw.precharge_kw(ch["last_kw"], steady_kw), float(p.cs))

    def _dhw_precharge_both(self, p, steady_kw: float) -> Optional[Dict[str, float]]:
        """The raise by the demand before the pre-charge and by the steady one; None outside the lead time."""
        ch = self._dhw_planned()
        if ch is None or ch["start_h"] > dhw.PRECHARGE_LEAD_H:
            return None
        last, steady = (dhw.precharge_k(ch["start_h"], ch["duration_h"], kw, float(p.cs)) for kw in (ch["last_kw"], steady_kw))
        return {"last_kw": rnd(ch["last_kw"], 2), "steady_kw": rnd(steady_kw, 2), "last_k": rnd(last, 2), "steady_k": rnd(steady, 2)}

    # -- heat pump load forecast (EOS Connect) ---------------------------------
    def _load_forecast(self, pub, now, states, mode, p, m, x, row, plan_controls: bool = False) -> None:
        horizon = int(config.HEAT_FORECAST_HORIZON_HOURS)
        target = num(self.ha.get_state(config.TARGET_INDOOR_TEMP_ENTITY, states))
        ta = gain = valve = None
        if x is not None and mode == "heating":
            ta, gain = forecast.horizon_inputs(p, m, self.ha, states, horizon, disturbance_kw=x[2],
                                               disturbance_slow_kw=self.observer.slow_dist,
                                               now=datetime.fromtimestamp(now, tz=timezone.utc),
                                               carry=forecast.carry_in_plan(), plan=True)    # 0.97.0: like the plan
            valve = forecast.valve_steps(p, m, horizon, datetime.fromtimestamp(now, tz=timezone.utc), plan=True)
        outdoor = forecast.outdoor_hourly(self.ha, horizon, m.outdoor, datetime.fromtimestamp(now, tz=timezone.utc))
        value, attrs = loadforecast.build(
            self.load, datetime.fromtimestamp(now, tz=timezone.utc), p=p,
            room=m.room if m.room is not None else (x[0] if x else None),
            screed=x[1] if x else None, ta=ta, gain=gain, target=target,
            integral_kh=float(self.ctrl.get("i") or 0.0), climate_mode=mode, outdoor_hourly=outdoor,
            heat_plan_kw=self.plan_now["heat_kw"] if plan_controls and self.plan_now else None,
            el_plan_kwh=[g + v for g, v in zip(self.plan_now["el_grid_kwh"], self.plan_now["el_pv_kwh"])]
            if plan_controls and self.plan_now else None,
            dhw_el_kwh=self.dhw_el, valve=valve)
        row["load_forecast"] = {"slot0": value, "next24h": round(sum(attrs["forecast_total_el_kwh"][:24]), 3),
                                "cop_calibrated": attrs["cop_calibrated"]}
        cop = attrs["cop_curve"]
        LOGGER.info("Load forecast: this hour %.2f kWh (measured %.2f), next 24 h %.1f kWh (heat %.1f kWh th, DHW %.1f, "
                    "standby %.1f); COP %.2f + %.3f·T (%s, %s samples)", value, attrs["current_hour_measured_kwh"],
                    row["load_forecast"]["next24h"], sum(attrs["forecast_heat_th_kwh"][:24]),
                    sum(attrs["forecast_dhw_el_kwh"][:24]), sum(attrs["forecast_standby_el_kwh"][:24]),
                    float(cop["intercept"]), float(cop["slope"]), "learned" if attrs["cop_calibrated"] else "start curve",
                    cop.get("samples"))
        # Always FloorTwin's own sensor, in shadow and in active mode (the legacy
        # sensor.ml_heating_wp_load_forecast is never written).
        pub.own(outputs.LOAD_FORECAST_ENTITY, value, attrs, digits=4)

    def _after_gains(self, p: tn.TwoNodeParams, m: Any, states: Dict[str, Any], now: float) -> None:
        """0.145.0: remember sun and fire (also while off) and set how much higher controller C aims now."""
        st = self.state.setdefault("after_gains", {})
        sun = forecast.sun_heat_steps(p, m, states, 1, datetime.fromtimestamp(now, tz=timezone.utc))
        aftergains.remember(st, now, float(sun[0]), (m.fireplace or 0.0) > 0.02)
        k = float(aftergains.lift(p, st, now, sun)[0])
        self.aim_k = k if aftergains.enabled() else 0.0

    def _aim_ahead(self, p: tn.TwoNodeParams, m: Any, states: Dict[str, Any], n: int) -> np.ndarray:
        """How much higher controller C aims per step from now on (0.145.0), 0 while off."""
        if not aftergains.enabled():
            return np.zeros(n)
        at = datetime.fromtimestamp(float(self._now), tz=timezone.utc)
        return aftergains.lift(p, dict(self.state.get("after_gains") or {}), float(self._now), forecast.sun_heat_steps(p, m, states, n, at),
                               forecast.fire_steps(m, states, n, at))

    def _c_demand_ahead(self, p: Any, m: Any, x: Any, states: Dict[str, Any], start_h: float, window_h: float) -> Optional[float]:
        """Controller C's demand from ``start_h`` to ``window_h`` later when no heat comes until then (0.132.0)."""
        target = num(self.ha.get_state(config.TARGET_INDOOR_TEMP_ENTITY, states))
        if p is None or x is None or target is None or m.outdoor is None:
            return None
        now = datetime.fromtimestamp(float(self._now), tz=timezone.utc)
        hours = int(math.ceil(start_h + window_h + max(2.0 * ctune.gains()[2], foresight.HOURS if foresight.enabled() else 0.0))) + 1
        ta, gain = forecast.horizon_inputs(p, m, self.ha, states, hours, disturbance_kw=x[2],
                                           disturbance_slow_kw=self.observer.slow_dist, now=now)
        valve = forecast.valve_steps(p, m, hours, now)
        shift = float(self.room_shift[0]) if self.room_shift is not None and len(self.room_shift) else 0.0
        aim = float(self._aim_ahead(p, m, states, 1)[0])                                   # 0.145.0
        return controller.demand_ahead(p, self.ctrl, float(x[0]), float(x[1]), target + shift + aim, ta, gain,
                                       0.0 if valve is None else p.kv * np.asarray(valve, dtype=float),
                                       start_h=start_h, window_h=window_h)

    def _heat_after_dhw(self, p: Any = None, m: Any = None, x: Any = None, states: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        """Heat wanted right after the running hot water charge (0.37.0).

        Storage active: the planned floor heat from the hour the charge is expected to end up to
        ``AFTER_DHW_H`` later; otherwise controller C's last demand before the blocking, or with ``cascade_after_dhw``
        (0.132.0, under trial) the one it will have when the charge ends (:func:`controller.demand_ahead`)."""
        prep = self.dhw_prep or {}
        end_h = float(prep.get("remaining_h") or 0.0)
        if self.storage_active() and self.plan_now:
            heat = list(self.plan_now.get("heat_kw") or [])
            # the end is uncertain (preheat, tapping): the hour it is expected in and the next half hour
            k, k2 = int(np.floor(end_h + 1e-9)), int(np.floor(end_h + AFTER_DHW_H + 1e-9))
            after = max([float(v or 0.0) for v in heat[k:k2 + 1]] or [0.0])
            return {"kw": after, "source": "storage", "end_h": rnd(end_h, 2)}
        last = float(self.ctrl.get("hp", {}).get("last_demand_kw") or 0.0)
        out: Dict[str, Any] = {"kw": last, "source": "C", "end_h": rnd(end_h, 2)}
        try:                                               # both ways, for the page "Entwicklung"
            soon = self._c_demand_ahead(p, m, x, states or {}, end_h, controller.AFTER_DHW_H)
        except Exception:
            LOGGER.warning("Demand of controller C after hot water failed", exc_info=True)
            soon = None
        if soon is not None:
            ahead = bool(config.CASCADE_AFTER_DHW)
            out.update(last_kw=last, ahead_kw=soon, ahead=ahead, kw=soon if ahead else last)
        return out

    @staticmethod
    def gm_target(gm_start: float, aux: Optional[float] = None) -> Dict[str, float]:
        """GM to reach during hot water: just below gm_start, safely above the heat pump's floor."""
        return hpdrive.dhw_gm_target(gm_start, float(config.HP_GM_AUX_START_DIFFERENCE) if aux is None else float(aux))

    def _defrost_due(self, now: float, last_t, states: Dict[str, Any], m, x, row: Dict[str, Any]) -> None:
        """Heat still due for the next defrost (0.110.0, ``defrostdue``): booked and logged always,
        used by the plan with ``storage_defrost_due``."""
        self.defrost_due_kwh = 0.0
        if x is None or m.outdoor is None or not self._defrost_net() or not config.DEFROST_STATUS_ENTITY:
            return
        freq = self._freq_now(states)
        rh = (forecast.humidity_hourly(1, datetime.fromtimestamp(now, tz=timezone.utc)) or [None])[0]
        run = freq is not None and freq > 5.0
        factor = dfprofile.net_factor(freq, float(m.outdoor), rh) if run else None
        loss = dfprofile.cycle_loss_kwh(freq, float(m.outdoor), rh) if run else None
        st = self.state.setdefault("defrost_due", {})
        self.defrost_due_kwh = defrostdue.update(
            st, (now - float(last_t)) / 3600.0 if last_t else 0.0, self._delivered, defrost=self._defrost_on,
            running=run or bool(m.dhw), factor=factor, cycle_loss_kwh=loss)
        row["defrost_due"] = {"kwh": rnd(self.defrost_due_kwh, 3), "used": bool(config.STORAGE_DEFROST_DUE),
                              **({"at_start_kwh": st.get("at_start_kwh")} if self._defrost_on else {})}

    def _resume_setpoint(self, base: Optional[float], m) -> Optional[float]:
        """Supply the plan expects now, for a defrost that began with an "off" setpoint (0.110.0)."""
        plan = self.plan_now or {}
        for key in ("supply_gross_expected", "supply_expected"):
            v = num((plan.get(key) or [None])[0])
            if v is not None:
                return max(v, base if base is not None else v)
        return m.outlet if base is None else base

    def _blocking_setpoint(self, pub, row, states, m, x, extra: Dict[str, Any], p: Any = None) -> None:
        """During DHW / defrost: show the heat pump what FloorTwin wants (0.19.1).

        The NIBE keeps counting degree minutes against the last requested supply while it makes hot
        water; the heating water cools, so a held setpoint drove the GM from −157 to −300 in 80 min
        and the heat pump then heated hard although nobody wanted heat.  Now:
        * no heat wanted (plan or controller C): screed − ``off_margin_k`` – the GM rise above 0 and
          the heat pump does not go on heating the floor afterwards;
        * hot water and heat wanted after it (0.37.0, ``gm_steer``): the GM are steered to just below
          gm_start (``gm_target``) – at the end of the charge the heat pump sees negative GM and goes
          straight on heating instead of stopping and starting again 40 min later.  Setpoint =
          measured supply + (GM − target) / ``DHW_GM_MIN`` (the GM change by setpoint − supply per
          minute), at most ±``DHW_GM_MAX_K``; during a defrost inside the charge it is held;
        * heat wanted, no GM known: the measured heating supply – GM-neutral;
        * heat wanted again, but "off" was sent before the defrost (0.110.0, ``hp_gm_no_step_limit``): the
          supply the plan expects, so the GM do not go on rising to the stop;
        * heat wanted, defrost only: the setpoint from before the defrost stays – the supply falls
          fast (down towards clamp_min) and recovers right after; following it would leave a low
          setpoint behind and let the GM rise after the defrost.
        """
        hp = self.ctrl.setdefault("hp", {})
        reasons = set(extra.get("blocking_reasons") or [])
        dhw_on = bool((self.dhw_prep or {}).get("dhw_on")) or bool(m.dhw) or \
            bool(config.DHW_STATUS_ENTITY and config.DHW_STATUS_ENTITY in reasons)
        after = None
        if dhw_on:
            after = self._heat_after_dhw(p, m, x, states)
            demand, src = max(0.0, after["kw"]), after["source"] + "_after_dhw"
        elif self.storage_active() and self.plan_now:
            demand, src = max(0.0, float(self.plan_now["heat_kw"][0])), "storage"
        else:
            demand, src = float(hp.get("last_demand_kw") or 0.0), "C"
        off = demand < PLAN_OFF_KW
        defrost_only = bool(config.DEFROST_STATUS_ENTITY) and reasons <= {config.DEFROST_STATUS_ENTITY}
        defrost_now = bool(config.DEFROST_STATUS_ENTITY and config.DEFROST_STATUS_ENTITY in reasons)
        if pub.active and outputs.legacy_active(states):
            pub.active = False
            row["legacy_lock"] = True
        base = num(row.get("published_outlet")) if pub.active else num(self.state.get("last_calc"))
        self._freqlimit(pub, row, float(getattr(self, "_now", time.time())), states, demand_kw=0.0 if dhw_on else demand,
                        temp=self._source_temp(m.outdoor, states), dhw_on=dhw_on, blocked=True,
                        hold=not dhw_on, why="dhw" if dhw_on else "defrost")
        est = hpdrive.read_start_estimate(states) if dhw_on and not off else None
        gm_now, gm_start = (est or {}).get("gm_now"), (est or {}).get("gm_start")
        gm: Dict[str, Any] = {}
        if off:
            phase = "off"
            raw = (float(x[1]) - float(config.OFF_MARGIN_K)) if x else (
                m.outlet - float(config.OFF_MARGIN_K) if m.outlet is not None else None)
        elif defrost_only and config.HP_GM_NO_STEP_LIMIT and src == "storage" and hp.get("last_demand_kw") == 0.0:
            # 0.110.0: the setpoint from before is an "off" (screed − margin) and the plan wants heat again:
            # holding it let the GM go on rising towards the stop (owner 2026-12-24 09:57)
            phase, raw = "defrost_resume", self._resume_setpoint(base, m)
        elif defrost_only:
            phase, raw = "hold_defrost", base
        elif dhw_on and gm_now is not None and gm_start is not None and m.outlet is not None:
            phase = "gm_steer"
            gm = dict(self.gm_target(gm_start, hpdrive.aux_difference(est)), gm_now=gm_now, gm_start=gm_start, supply=m.outlet)
            gap = float(gm_now) - gm["target"]
            if defrost_now and base is not None and self.state.get("blocking_phase") == "gm_steer":
                raw, gm["held"] = base, "defrost"
            else:
                push = hpdrive.dhw_gm_push(gap)
                raw = float(m.outlet) + push
                gm["push_k"] = rnd(push, 2)
        else:
            phase, raw = "gm_neutral", m.outlet
        if raw is None:
            return
        bounds = (float(config.CLAMP_MIN_ABS), float(config.CLAMP_MAX_ABS))
        # shutting down / steering the GM: no step limit
        free = (phase == "off" and base is not None and raw < base) or phase in ("gm_steer", "defrost_resume")
        final = controller.finalize(raw, None if free else base, bounds)
        outlet = float(final["outlet"])
        info = {"phase": phase, "demand_kw": rnd(demand, 3), "demand_source": src,
                "raw": rnd(raw, 2), "outlet": outlet, "steps": final["steps"]}
        if after is not None:
            info["dhw_end_h"] = after.get("end_h")
            if "last_kw" in after:                         # 0.132.0: by either demand, for the page "Entwicklung"
                info.update(last_kw=rnd(after["last_kw"], 2), ahead_kw=rnd(after["ahead_kw"], 2))
                self.ctrl["after_dhw"] = float(getattr(self, "_now", time.time())) if after["ahead"] and not off else None
        if gm:
            info.update({k: (rnd(v, 1) if isinstance(v, float) else v) for k, v in gm.items()})
        self.state["blocking_phase"] = phase
        row["blocking_setpoint"] = info
        extra["blocking_setpoint"] = info["phase"]
        extra["outlet"] = outlet
        self.state["last_calc"] = outlet
        if pub.active:
            self.state["last_sent"] = outlet
        row["sent"] = bool(pub.active and config.TARGET_OUTLET_TEMP_ENTITY)
        pub.own("sensor.floortwin_outlet", outlet, {"sent": pub.active, "blocking": True,
                                                    "blocking_setpoint": info["phase"],
                                                    **({"gm_target": gm["target"]} if gm else {})},
                digits=int(config.OUTLET_ROUND_DIGITS))
        pub.shared(config.TARGET_OUTLET_TEMP_ENTITY, outlet, digits=int(config.OUTLET_ROUND_DIGITS))
        text = {"off": "no heat: let the GM rise above 0", "hold_defrost": "defrost: setpoint kept",
                "defrost_resume": "defrost: heat wanted again, setpoint back from off",
                "gm_neutral": "GM-neutral (actual supply)",
                "gm_steer": "GM %s → target %s (gm_start %s, floor %s), supply %s %s" % (
                    gm.get("gm_now"), rnd(gm.get("target"), 0), gm.get("gm_start"), rnd(gm.get("floor"), 0),
                    gm.get("supply"), "held (defrost)" if gm.get("held") else "%+.1f K" % (gm.get("push_k") or 0.0))
                if gm else ""}[phase]
        LOGGER.info("Blocking (%s): %s – wanted %.2f kW (%s) → outlet %.1f °C (%s)", ", ".join(extra["blocking_reasons"]),
                    text, demand, src, outlet, "sent" if pub.active else "not sent")

    def _hold_fire_temp(self, m, now: float, row: Dict[str, Any]) -> None:
        """0.74.1: keep the last valid fireplace temperature; while the sensor is unavailable carry
        on from it (``fireplace.held_temp``) instead of counting the fireplace as off.  The status
        entity, when it says on and the held value says off, keeps the upper hand (backup)."""
        if not config.FIREPLACE_TEMP_ENTITY:
            return
        if m.fire_temp is not None:
            if self.state.get("fire_temp_last", {}).get("held"):
                LOGGER.info("Fireplace temperature available again: %.1f °C", m.fire_temp)
            self.state["fire_temp_last"] = {"temp": round(float(m.fire_temp), 1), "at": now}
            return
        last = self.state.get("fire_temp_last")
        try:
            held = fireplace.held_temp(last, forecast.FIRE_RUN, now)
            if held is None:
                return
            sh = float(fireplace.share(held["temp"], fireplace.t0_of()))
        except Exception:
            LOGGER.warning("Fireplace hold failed", exc_info=True)
            return
        if sh <= 0 and m.fireplace > 0:
            return
        if not last.get("held"):
            LOGGER.info("Fireplace temperature unavailable: carrying on from %.1f °C (%s)", held["last_temp"],
                        datetime.fromtimestamp(held["since"], tz=timezone.utc).isoformat(timespec="minutes"))
            last["held"] = True
        m.fire_temp, m.fireplace = held["temp"], sh
        row["fire_temp_held"] = {"since": iso(held["since"]), "last_temp": held["last_temp"], "temp": held["temp"]}

    def _heat_now(self, now: float, temps: Any, humidity: Any) -> float:
        """The heat the plan's soft start begins with.  The plan is net of defrosts, the measurement is not; the calm
        control (0.119.0) therefore starts from the net heat in force, or from the measured one times the net factor."""
        kw = float(self._delivered)
        if not heatwindow.enabled() or not self._defrost_net():
            return kw
        last = self.state.get("plan_q_applied") or {}
        if float(last.get("kw") or 0.0) >= PLAN_OFF_KW and now - float(last.get("at") or 0.0) <= storage.PLAN_STEP_MAX_AGE_S:
            return float(last["kw"])
        temp, rh = _first(temps), _first(humidity)
        r = freqlimit.hz_for_heat(kw, float(temp), self.state.get("freqlimit") or {}) if temp is not None else None
        k = dfprofile.net_factor(r["hz"], float(temp), rh) if r else None
        return kw * float(k) if k else kw

    def _soft_start(self, q: float, prev: Optional[float], plan: Dict[str, Any], occ0: Any,
                    c: Dict[str, Any]) -> float:
        """0.82.0: the applied heat starts at the minimum and rises by at most the ramp per hour.

        The plan already starts soft, but it is an hourly mean re-planned every cycle; this keeps
        the heat sent in each cycle on the ramp (not in hot-water hours: the compressor runs anyway)."""
        ramp = float(config.STORAGE_RAMP_KW_PER_H)
        if ramp <= 0 or q < PLAN_OFF_KW or (occ0 is not None and float(occ0) > 0):
            return q
        delivered = getattr(self, "_delivered", None)
        if prev is None and delivered is not None and delivered >= PLAN_OFF_KW:
            prev = float(delivered)                        # after a restart while running
        pmin = _first(plan.get("min_heat_kw_h"))
        pmin = float(pmin) if pmin is not None else float(config.HP_MIN_HEAT_KW)
        if prev is None or prev < PLAN_OFF_KW:
            cap, why = pmin + storage.SOFT_START_EXTRA_KW, "start"
        else:
            cap, why = max(prev, pmin) + ramp * float(config.CYCLE_INTERVAL_MINUTES) / 60.0, "ramp"
        if q <= cap + 1e-9:
            return q
        c.update(soft_start=why, soft_start_from_kw=rnd(q), soft_start_kw=rnd(cap))
        return cap

    def _plan_outlet(self, p, screed: float, c: Dict[str, Any]) -> float:
        """Outlet for the planned heat of the current hour (re-planned every cycle = feedback)."""
        plan = self.plan_now or {}
        q = max(0.0, float(plan["heat_kw"][0]))
        occ0 = _first(plan.get("dhw_occ"))
        if q >= PLAN_OFF_KW and occ0 is not None and float(occ0) >= DHW_RATE_MIN_OCC:
            # 0.73.1: a hot-water charge takes part of this hour; the hour's heat is a mean over it,
            # given in the minutes without hot water – drive that rate, capped at the hour's maximum
            rate = q / max(1.0 - min(float(occ0), 0.95), 0.05)
            cap = _first(plan.get("max_heat_kw_h"))
            if cap is not None:
                rate = min(rate, max(float(cap), q))
            if heatwindow.enabled():               # 0.115.0: no spike before the charge, the rest comes after it
                calm = heatwindow.rate_before_dhw(q, rate, plan["heat_kw"])
                if calm < rate - 0.05:
                    c.update(plan_rate_full_kw=rnd(rate))
                rate = calm
            c.update(plan_mean_kw=rnd(q), plan_rate_kw=rnd(rate), dhw_occ0=rnd(float(occ0), 3))
            q = rate
        if plan.get("start_now") and plan.get("start_delay_occ0"):
            # 0.131.0: the hour's heat is a mean over the minutes after the start; the start is driven by the heat then
            lo, hi = (_first(plan.get(k)) for k in ("min_heat_kw_h", "max_heat_kw_h"))
            lo = float(config.HP_MIN_HEAT_KW if lo is None else lo)
            q = min(max(q / max(1.0 - float(plan["start_delay_occ0"]), 0.05), lo), max(lo, float(hi if hi is not None else lo)))
            c.update(plan_mean_kw=rnd(float(plan["heat_kw"][0])), plan_rate_kw=rnd(q))
        now = float(getattr(self, "_now", time.time()))
        last = self.state.get("plan_q_applied") or {}
        prev = last.get("kw") if now - float(last.get("at") or 0.0) <= storage.PLAN_STEP_MAX_AGE_S else None
        q, stepped = storage.step_heat(q, prev, PLAN_OFF_KW)       # 0.54.0: intermediate step
        if stepped:
            c.update(plan_step_from_kw=rnd(prev), plan_step_to_kw=rnd(float(c.get("plan_rate_kw") or plan["heat_kw"][0])))
        q = self._soft_start(q, prev, plan, occ0, c)
        self.state["plan_q_applied"] = {"kw": q, "at": now}
        off = q < PLAN_OFF_KW
        q_run = q
        c.update(plan_net_kw=rnd(q))                   # 0.43.2: the net heat, as in the Speicher chart
        if not off and self._defrost_net():            # 0.28.0: the plan is net of defrosts
            g = self._gross(q, 0)
            q_run = g["gross_kw"]
            c.update(defrost_factor=g.get("factor"))
        raw = screed - float(config.OFF_MARGIN_K) if off or p.kw <= 0 else screed + q_run / p.kw
        c.update(outlet_c=c.get("outlet_raw"), slab_target_c=c.get("slab_target"), power_c_kw=c.get("power_kw"),
                 outlet_raw=rnd(raw, 2), power_kw=rnd(q_run), off=off, plan_status=plan.get("status"),
                 plan_room_end_of_hour=plan["room_end_of_hour"][0], plan_screed_end_of_hour=plan["screed_end_of_hour"][0])
        LOGGER.info("Storage plan executed: heat %.2f kW this hour → outlet %.1f °C%s (controller C alone: %.2f kW, "
                    "outlet %.1f °C); planned room at the end of the hour %.2f °C", q, raw,
                    " (no heat)" if off else "", c.get("power_c_kw") or 0.0, c.get("outlet_c") or 0.0,
                    plan["room_end_of_hour"][0])
        return raw

    def _comfort_start(self, now, p, m, x, ta, gain, target, running, states, prev, row) -> Optional[str]:
        """Comfort start and start hold (0.83.0, :mod:`floortwin.comfortguard`).

        Returns why the plan's first hour is held on (``comfort_start``, ``below_band``,
        ``gm_halfway``) or None.  Only with storage active; in shadow mode it is logged only."""
        st = self.state.setdefault("comfort_start", {})
        edge_c = comfortguard.edge(target, float(config.PRICE_EXPENSIVE_OFFSET_K))
        room = float(x[0]) if x is not None and x[0] is not None else m.room
        est = hpdrive.read_start_estimate(states)
        wait = comfortguard.start_delay_min(hpdrive.minutes_to_start(est, m.outlet, float(config.CLAMP_MAX_ABS)))
        n = min(len(ta), int(math.ceil(comfortguard.WAIT_MAX_MIN / (tn.STEP_H * 60.0))))
        valve = forecast.valve_steps(p, m, max(1, int(math.ceil(n * tn.STEP_H))),
                                     datetime.fromtimestamp(now, tz=timezone.utc))
        free, _ = tn.simulate(p, room, x[1], ta[:n], gain[:n], power=np.zeros(n),
                              valve=None if valve is None else valve[:n])
        acts = self.storage_active()
        # 0.113.0: the measured room, its fall and what it falls after a start; learned and logged also while off
        no_model = bool(self.observer.in_dip) or float((row.get("fire") or {}).get("kw") or 0.0) > 0.05 \
            or float(m.fireplace or 0.0) > 0.05
        comfortguard.observe(st, now, room=m.room, running=running, disturbed=no_model or bool(m.dhw))
        blocked = bool(m.dhw or self._defrost_on)
        low = None if no_model or blocked or m.room is None else comfortguard.expected_low(st, wait)
        usual = room is not None and (room < edge_c
                                      or comfortguard.below_in(free, edge_c, tn.STEP_H * 60.0, wait) is not None)
        comfortguard.note(st, now, room=m.room, running=running, low=low, edge_c=edge_c, usual=usual)
        cs = comfortguard.update(st, now, enabled=bool(config.COMFORT_START_ENABLED) and acts, running=running,
                                 blocked=blocked, room=room, edge_c=edge_c,
                                 room_free=[float(v) for v in free], step_min=tn.STEP_H * 60.0, wait_min=wait,
                                 low=low if config.COMFORT_START_AFTER_FALL else None,
                                 after_k=comfortguard.after_fall_k(st))
        if not acts and bool(config.COMFORT_START_ENABLED) and not running and room is not None:
            cs["would_start"] = bool(usual or (config.COMFORT_START_AFTER_FALL and low is not None and low < edge_c))
        if cs.get("started_now"):
            LOGGER.warning("Comfort start: room %.2f °C would fall below the band edge %.2f °C within %s min "
                           "(start delay %.0f min) – heat pump on, setpoint to the maximum until it runs",
                           room, edge_c, cs.get("falls_in_min") if cs.get("reason") == "forecast" else 0, wait)
            if cs.get("reason") == "after_fall":
                LOGGER.info("Comfort start early: lowest room %.2f °C expected with the fall after the start", low)
        elif cs.get("ended"):
            LOGGER.info("Comfort start ended: %s", cs["ended"])
        row["comfort_start"] = {k: (rnd(v, 2) if isinstance(v, float) else v) for k, v in cs.items()
                                if k not in ("since", "started_now")}
        if not running:
            row["comfort_start"]["after_fall"] = {"fall_k_per_h": rnd(comfortguard.fall_k_per_h(st), 3),
                                                  "after_k": rnd(comfortguard.after_fall_k(st), 3), "low": rnd(low, 2)}
        if cs.get("active"):
            return "comfort_start"
        if not acts:
            return None
        return comfortguard.hold_start(prev, now, running=running, room=room, edge_c=edge_c,
                                       gm_now=(est or {}).get("gm_now"), gm_start=(est or {}).get("gm_start"))

    def _room_control(self, pub, now, states, m, x, row) -> None:
        """Weighted room mean (0.84.0, :mod:`floortwin.rooms`): live deviations, forecast and the
        shift of the reference target.  ``active`` sets ``self.room_shift``; ``shadow`` only shows it."""
        mode_r = rooms.mode()
        target = num(self.ha.get_state(config.TARGET_INDOOR_TEMP_ENTITY, states))
        rl = rooms.setup_rooms()
        if target is None or not rl:
            row["rooms"] = {"mode": mode_r, "status": "no_target" if target is None else "no_rooms"}
            return
        model = rooms.load_model()
        now_dt = datetime.fromtimestamp(now, tz=timezone.utc)
        hours = max(6, int(config.STORAGE_HORIZON_HOURS))
        n = int(round(hours / tn.STEP_H))
        ta = tn.hourly_to_steps(forecast.outdoor_hourly(self.ha, hours, m.outdoor, now_dt), n)
        pv = forecast.sun_steps(m, states, n, hours, now_dt)
        fire = forecast.fire_steps(m, states, n, now_dt)
        prev = self.state.get("plan_prev") or {}
        elapsed = (now - float(prev.get("t") or 0.0)) / 3600.0
        heat_h = storage.shift_plan(prev["heat_kw"], elapsed, hours) \
            if prev.get("heat_kw") and 0.0 <= elapsed <= PLAN_PREV_MAX_H else None
        now_kw = float(m.power_kw or 0.0)
        heat_h = [now_kw if v is None else float(v) for v in heat_h] if heat_h else [now_kw] * hours
        pv = pv * rooms.sun_share(now + (np.arange(n) + 0.5) * tn.STEP_H * 3600.0, model)     # 0.105.0
        X = rooms.horizon_inputs(n, fire=fire, pv_kw=pv, heat_kw=tn.hourly_to_steps(heat_h, n), ta=ta,
                                 room_ref=float(m.room), start=now)
        live = self.state.setdefault("rooms_live", {})
        mrooms = model.get("rooms") or {}
        dev, measured = {}, {}
        for r in rl:
            v = num(self.ha.get_state(r.entity, states))
            mr = mrooms.get(r.name) or {}
            coef = mr.get("coef") if mr.get("accepted") else None
            if v is not None:
                measured[r.name] = v
            d = rooms.live_update(live, r.name, None if v is None else v - float(m.room), coef, X[0],
                                  epoch=model.get("fitted_at"))
            if d is not None and r.name in measured:
                dev[r.name] = d
        w = rooms.weights(rl)
        off = rooms.offsets(rl)                       # 0.84.1: each room's own offset to the target
        max_shift = float(config.ROOM_CONTROL_MAX_SHIFT_K)
        res = rooms.target_shift(rl, model, dev, X, max_shift, w, off)
        for name, info in res["rooms"].items():
            info["temp"] = rnd(measured.get(name), 2)
            info["room_target"] = rnd(target + off.get(name, 0.0), 2)
            info["error_k"] = rnd(measured[name] - target - off.get(name, 0.0), 3) if name in measured else None
            if name in dev:                           # 0.87.5: the smoothed value the control uses
                info["temp_smooth"] = rnd(float(m.room) + dev[name], 2)
                info["error_smooth_k"] = rnd(float(m.room) + dev[name] - target - off.get(name, 0.0), 3)
        wsum = res["weight_sum"]
        mean = err = mean_s = err_s = None
        if wsum > 0:
            mean = sum(w[nm] * measured[nm] for nm in dev if w.get(nm, 0) > 0) / wsum
            err = sum(w[nm] * (measured[nm] - target - off.get(nm, 0.0)) for nm in dev if w.get(nm, 0) > 0) / wsum
            mean_s = sum(w[nm] * (float(m.room) + dev[nm]) for nm in dev if w.get(nm, 0) > 0) / wsum
            err_s = sum(w[nm] * (float(m.room) + dev[nm] - target - off.get(nm, 0.0))
                        for nm in dev if w.get(nm, 0) > 0) / wsum
        shift = res["shift"]
        target_ref = target + float(shift[0]) if len(shift) else target
        row["rooms"] = {"mode": mode_r, "status": "ok" if wsum > 0 else "no_weights",
                        "target": rnd(target, 2), "reference": rnd(m.room, 2), "weighted_mean": rnd(mean, 2),
                        "weighted_error_k": rnd(err, 3),
                        "weighted_mean_smooth": rnd(mean_s, 2), "weighted_error_smooth_k": rnd(err_s, 3),
                        "target_ref": rnd(target_ref, 2), "shift_k": rnd(float(shift[0]) if len(shift) else 0.0, 3),
                        "shift_1h_k": rnd(float(shift[min(n, 6) - 1]), 3) if n else None,
                        "shift_3h_k": rnd(float(shift[min(n, 18) - 1]), 3) if n else None,
                        "limited": bool(res.get("limited")), "weight_sum": rnd(wsum, 2),
                        "models_fitted_at": model.get("fitted_at"), "rooms": res["rooms"]}
        if mode_r == "active" and wsum > 0:
            self.room_shift = shift
        if mean is not None:
            try:
                pub.own("sensor.floortwin_room_weighted", round(mean, 2),
                        {"target_ref": rnd(target_ref, 2), "shift_k": row["rooms"]["shift_k"],
                         "weighted_error_k": row["rooms"]["weighted_error_k"],
                         "weighted_mean_smooth": row["rooms"]["weighted_mean_smooth"],
                         "room_control_mode": mode_r,
                         "rooms": {k: {"temp": v.get("temp"), "weight": v.get("weight"), "offset_k": v.get("offset_k"),
                                       "error_k": v.get("error_k"), "d_3h": v.get("d_3h")}
                                   for k, v in res["rooms"].items()}})
            except Exception:
                LOGGER.debug("Room sensor publish failed", exc_info=True)
        LOGGER.info("Rooms (%s): weighted mean %s °C, reference %.2f °C, target for the reference %.2f °C "
                    "(shift %+.2f K%s)", mode_r, "–" if mean is None else "%.2f" % mean, m.room, target_ref,
                    float(shift[0]) if len(shift) else 0.0, ", limited" if res.get("limited") else "")

    def comfort_push(self) -> bool:
        """True while a comfort start waits for the compressor (drive: setpoint to the maximum)."""
        return bool((self.state.get("comfort_start") or {}).get("since") is not None)

    def _run_hours_left(self, now: float, running: bool) -> float:
        """Hours the current compressor run still needs to reach ``storage_min_run_hours`` (0.30.0).

        The run start is the first cycle that saw the compressor running; a run already going when
        FloorTwin started is not protected (its start is unknown)."""
        if not running:
            self.state["run_since"] = None
            self.state["run_seen_off"] = True
            return 0.0
        since = self.state.get("run_since")
        if since is None or float(since) > now:               # later than now: the clock was set back
            since = now if self.state.get("run_seen_off") else now - 1e6
            self.state["run_since"] = since
        return max(0.0, float(config.STORAGE_MIN_RUN_HOURS) - (now - float(since)) / 3600.0)

    def _gross(self, q_net: float, h: int) -> Dict[str, Any]:
        """Heat the compressor must give while running for the plan's net heat of hour ``h``."""
        plan = self.plan_now or {}
        temps, hum = plan.get("outdoor") or [], plan.get("humidity") or []
        t = temps[h] if h < len(temps) else None
        rh = hum[h] if h < len(hum) else None
        try:
            return dfprofile.gross_for_net(float(q_net), t, rh)
        except Exception:
            LOGGER.debug("Defrost gross heat failed", exc_info=True)
            return {"gross_kw": float(q_net), "factor": None}

    def _add_gross_supply(self, result: Dict[str, Any], p) -> None:
        """0.43.2: expected supply with the defrost allowance per hour (what is sent while the plan
        runs); the plan's ``supply_expected`` is the net heat over the hour's mean screed."""
        sup, heat = result.get("supply_expected") or [], result.get("heat_kw") or []
        gross = self._plan_for_drive("heat_kw") or heat
        kw = p.kw if p.kw > 0 else 1.0
        result["supply_gross_expected"] = [
            None if s is None else rnd(float(s) + (float(g or 0.0) - float(q or 0.0)) / kw, 1)
            for s, g, q in zip(sup, gross, heat)]

    def _c_forecast(self, row: Dict[str, Any], p: tn.TwoNodeParams, m: Any, x: Any, states: Dict[str, Any], now: datetime, est: Optional[Dict[str, Any]], running: bool,
                    delivered: Optional[float], outlet: float, target: Optional[float] = None) -> None:
        """0.125.0: what controller C will do (:mod:`floortwin.cforecast`), for the displays only."""
        try:
            hours = cforecast.HOURS                       # the control's own horizon may be shorter
            ta, gain = forecast.horizon_inputs(p, m, self.ha, states, hours, disturbance_kw=x[2],
                                               disturbance_slow_kw=self.observer.slow_dist, now=now)
            n, true = len(ta), gain
            valve = forecast.valve_steps(p, m, hours, now)
            if missingheat.in_plan() is not None:         # the room gets the missing heat, controller C does not count it
                true = gain - forecast.disturbance_steps(n, x[2], self.observer.slow_dist, now) \
                    + forecast.plan_disturbance_steps(p, n, x[2], self.observer.slow_dist, now)
            shift = self.room_shift if self.room_shift is not None and len(self.room_shift) else [0.0]
            # 0.130.0: the charge as it is issued, at its own time and without a storage plan, too
            blocked = np.maximum(cforecast.blocked_steps((self.dhw_prep or {}).get("fixed_occ"), n),
                                 cforecast.charge_steps(self.dhw_choice, n))
            row["c_forecast"] = cforecast.run(
                p, room=float(x[0]) if config.CASCADE_CALM and x[0] is not None else m.room, screed=x[1], target=float(row["target"] if target is None else target) + np.asarray(shift, dtype=float), ta=ta, known=gain,
                true=true, valve=valve, blocked=blocked, precharge=self._dhw_planned(),
                warm_min=hpdelay.warm_up_min(self.state.get("hp_delay")), now=now.timestamp(), fst=self.state.get("freqlimit"),
                lift=self._aim_ahead(p, m, states, n),
                state=self.ctrl, est=est, supply=m.outlet, running=running, delivered=delivered, setpoint=outlet)
            heat = row["c_forecast"]["heat_kw"]           # 0.141.0: for the hot water's start; a charge keeps it running, too
            self.state["c_runs"] = {"t": now.timestamp(), "on": [int(float(q) >= cforecast.RUNNING_KW or float(b) > 0.5) for q, b in
                                                                 zip(heat, np.asarray(blocked[:len(heat) * 6], dtype=float).reshape(-1, 6).mean(axis=1))]}
        except Exception:
            LOGGER.warning("Forecast of controller C failed", exc_info=True)

    def _c_forecast_dhw(self, row: Dict[str, Any], p: tn.TwoNodeParams, m: Any, x: Any, states: Dict[str, Any], now: float) -> None:
        """0.132.0: the forecast during a hot water charge, too; before, the pages kept the one from before it for an hour
        and then showed the storage plan's comparison line."""
        target = num(self.ha.get_state(config.TARGET_INDOOR_TEMP_ENTITY, states))
        outlet = num(self.state.get("last_calc"))
        if target is None or m.room is None or m.outdoor is None or outlet is None:
            return
        est, bs = hpdrive.read_start_estimate(states), row.get("blocking_setpoint") or {}
        goes_on = bs.get("phase") in ("gm_steer", "gm_neutral")
        if est and est.get("gm_now") is not None and est.get("gm_start") is not None and not config.CASCADE_AFTER_DHW:
            # the emulator holds the degree minutes during a charge: begin with the ones they are led to
            est = dict(est, gm_now=bs["target"] if bs.get("phase") == "gm_steer" else
                       est["gm_now"] if goes_on else float(est.get("gm_stop") or 0.0) + hpsim.GM_ABOVE_STOP)
        self._c_forecast(row, p, m, x, states, datetime.fromtimestamp(now, tz=timezone.utc), est, goes_on, 0.0, outlet, target)

    def _heat_path(self, n: int, source: str, expected: Optional[Dict[str, Any]] = None) -> Optional[np.ndarray]:
        """Heat per model step the prediction follows after its first hour (0.59.0), or None.

        The storage plan holds controller C's hourly heat (``baseline_heat_kw``) and the plan's
        (``heat_kw``).  Executed plans reach the heat pump only partly (owner's logs: 58–78 % of
        plan − C), so an executed plan counts with ``PLAN_FOLLOW_SHARE``.
        """
        plan = self.plan_now or {}
        base = (expected or {}).get("heat_kw") or plan.get("baseline_heat_kw")     # 0.125.0: with the heat pump's limits
        if not base:
            return None
        base = np.array([float(v or 0.0) for v in base], dtype=float)
        hourly = base
        if source == "storage" and plan.get("heat_kw"):
            heat = np.array([float(v or 0.0) for v in plan["heat_kw"]], dtype=float)[:len(base)]
            hourly = base[:len(heat)] + PLAN_FOLLOW_SHARE * (heat - base[:len(heat)])
        steps = np.repeat(hourly, int(round(1.0 / tn.STEP_H)))
        if len(steps) < n:
            steps = np.concatenate([steps, np.full(n - len(steps), steps[-1] if len(steps) else 0.0)])
        return steps[:n]

    def _plan_for_drive(self, key: str) -> Optional[list]:
        """Plan heat (or minimum) per hour as the compressor has to deliver it while running."""
        vals = (self.plan_now or {}).get(key)
        if not vals or not self._defrost_net():
            return vals
        return [self._gross(v, h)["gross_kw"] if v and v > 0 else v for h, v in enumerate(vals[:12])] + list(vals[12:])

    @staticmethod
    def storage_active() -> bool:
        return str(config.STORAGE_MODE) == "active"

    # -- cooling ---------------------------------------------------------------
    def _cooling(self, row, pub, p, m, states) -> Dict[str, Any]:
        """Cooling mode.  0.139.0 (under trial): FloorTwin leads the heat pump (``cooling_control_enabled``), the same in
        every storage mode; otherwise it only logs its plan."""
        if config.COOLING_CONTROL_ENABLED or config.COOLING_PLAN_ENABLED or coolplan.state(self.state).get("drive"):
            return self._cooling_control(row, pub, m, states)
        if str(config.COOLING_MODE) == "shadow" and self.observer.ready and m.room is not None:
            target = self._cooling_target(states)
            if target is not None:
                try:
                    x = self.observer.x
                    ta, gain = forecast.horizon_inputs(p, m, self.ha, states, max(2, int(config.TWO_NODE_HORIZON_HOURS)),
                                                       disturbance_kw=x[2], disturbance_slow_kw=self.observer.slow_dist)
                    plan = cooling.plan(p, m.room, x[1], target, ta, gain)
                    row["cooling_plan"] = plan
                    pub.own("sensor.floortwin_cooling_plan", plan.get("start_in_h") if plan["need"] else None, plan)
                except Exception:
                    LOGGER.warning("Cooling planner failed", exc_info=True)
        return self._finish(row, pub, outputs.STATE_COOLING_INACTIVE)

    def _cooling_target(self, states) -> Optional[float]:
        return num(self.ha.get_state(config.TARGET_INDOOR_TEMP_COOLING_ENTITY or config.TARGET_INDOOR_TEMP_ENTITY, states))

    def _cooling_plan(self, pub, p, m, x, states, now: float, mode: str, defrost: bool, row: Dict[str, Any]) -> None:
        """0.139.0: see :mod:`floortwin.coolplan`.  Every cycle in every climate mode; sends nothing."""
        st = coolplan.state(self.state)
        if mode == "heating":
            st.pop("drive", None)                                # the next cooling mode begins anew
        freq = self._freq_now(states)
        floor_cold = bool(not m.dhw and not defrost and m.power_kw is not None and m.power_kw < -coolplan.RUNNING_KW
                          and m.outlet is not None and m.inlet is not None and m.outlet < m.inlet
                          and (mode == "cooling" or (m.outdoor is not None and m.outdoor > coolplan.WARM_C)))
        runs = floor_cold and (freq is None or freq > 5.0)
        el_w = num(self.ha.get_state(config.POWER_CONSUMPTION_ENTITY, states)) if config.POWER_CONSUMPTION_ENTITY else None
        coolplan.learn(st, now, p, m, x[1] if x else None, None if el_w is None else el_w / 1000.0, runs)
        if not (config.COOLING_PLAN_ENABLED or config.COOLING_CONTROL_ENABLED):
            return
        dew = num(self.ha.get_state(config.COOLING_DEW_POINT_ENTITY, states)) if config.COOLING_DEW_POINT_ENTITY else None
        lim = coolplan.supply_limit(st, now, dew)
        pl = coolplan.plant(st, p)
        airing = bool(x) and self.observer.in_dip                # the room comes back: as the model carries it on, no reason to stop
        room, target = coolplan.room_now(st, now, x[0] if airing else m.room), self._cooling_target(states)
        on = cooldrive.is_on(st.setdefault("drive", {})) if config.COOLING_CONTROL_ENABLED and mode == "cooling" else runs
        plan: Dict[str, Any] = {"action": None, "missing": None}
        for what, gone in (("room", room is None), ("target", target is None), ("outdoor", m.outdoor is None),
                           ("dew_point", lim["missing"]), ("model", x is None or not 0.0 <= (self.observer.age_s(now) or 0.0) <= MAX_GAP_S)):
            if gone:
                plan["missing"] = what
                break
        else:
            at = datetime.fromtimestamp(now, tz=timezone.utc)
            ta, gain = forecast.horizon_inputs(p, m, self.ha, states, coolplan.HORIZON_H, disturbance_kw=x[2],
                                               disturbance_slow_kw=self.observer.slow_dist, now=at)
            rooms_, screeds = coolplan.passive(p, room, x[1], ta, gain)
            if mode == "heating":
                (st.get("error") or {}).pop("open", None)        # the heat pump heats: nothing to judge
                error = float((st.get("error") or {}).get("k") or coolplan.ERROR_K)
            else:
                error = coolplan.learn_error(st, now, p, 0.0 if m.dhw else m.power_kw, None if airing else m.room, rooms_[int(round(24.0 / tn.STEP_H))])
            bat = coolplan.battery(states, self.state, at, m.pv_kw) if config.COOLING_BATTERY_ENABLED else None
            plan = coolplan.choose(p, rooms_, screeds, pl, lim["limit"], target, on, bat, error,
                                   np.concatenate([[m.outdoor], ta[1:]]))
            plan.update(target=rnd(target, 2), error_k=rnd(error, 2), room=rnd(room, 2), soc=None if bat is None else rnd(100.0 * bat.kwh / bat.capacity, 0),
                        expected_supply=rnd(x[1] - pl.kw / p.kw + pl.offset, 2) if p.kw > 0 else None)
        plan.update(t=float(now), cooling=runs, airing=airing, limit=rnd(lim["limit"], 2), limit_by=lim["by"], dew_point=rnd(lim["dew"], 2),
                    cold_kw=rnd(pl.kw, 2), spread_k=rnd(pl.spread, 2), el_kw=rnd(pl.el_kw, 2), learned_h=rnd(pl.learned_h, 1))
        row["cooling_plan"] = plan
        start = plan.get("start_in_h")
        attrs = {k: v for k, v in plan.items() if k != "t"}
        attrs["start_at"] = None if start is None else iso(now + 3600.0 * start)
        attrs["end_at"] = None if start is None or plan.get("run_h") is None else iso(now + 3600.0 * (start + plan["run_h"]))
        pub.own("sensor.floortwin_cooling_plan", start, attrs)
        LOGGER.info("Cooling: %s, start in %s h for %s h, room at most %s °C (without cooling %s °C), supply limit %s °C, battery %s %%",
                    plan.get("action") or f"no plan ({plan.get('missing')} missing)", start, plan.get("run_h"), plan.get("peak_planned"),
                    plan.get("peak_passive"), plan.get("limit"), plan.get("soc"))

    def _cooling_control(self, row, pub, m, states, over: bool = False) -> Dict[str, Any]:
        """0.139.0: cooling mode with the plan: the setpoint for the heat pump.  Only the trial option sends it.
        ``over``: cooling mode just ended, a run that still goes on is stopped."""
        now, st = float(self._now), coolplan.state(self.state)
        plan = row.get("cooling_plan")
        if over or not config.COOLING_CONTROL_ENABLED:
            drive = dict(st.pop("drive", None) or {})
            if not (drive.get("sent") and pub.active):
                return self._finish(row, pub, outputs.STATE_OFF if over else outputs.STATE_COOLING_INACTIVE)
            blocked = "mode_off" if over else "switched_off"     # once more, so that no start stays behind in the heat pump
        else:
            drive = st.setdefault("drive", {})
            blocked = "outside_hours" if row.get("outside_active_hours") else "no_plan" if not plan or plan.get("action") is None else None
        freq, plan = self._freq_now(states), plan or {}
        # the plan could not be made: the lower limit of the heat pump is all that is known
        limit = num(plan.get("limit")) or float(config.COOLING_CLAMP_MIN_ABS)
        runs = bool(plan.get("cooling")) or bool(freq is not None and freq > 5.0 and not m.dhw)
        res = cooldrive.decide(drive, now, plan, runs, m.outlet, limit, bool(m.dhw), blocked)
        sp: Dict[str, Any] = {"phase": "hot_water", "setpoint": None}
        if not m.dhw:                                            # during hot water the setpoint stays as it is
            sp = cooldrive.setpoint(res["on"], runs, m.outlet, num(plan.get("expected_supply")),
                                    cooldrive.gm_now(self.ha, states, hpdrive.read_start_estimate(states)), limit,
                                    now - float(res["since"] or 0.0))
        outlet = sp["setpoint"]
        row["cooling"] = dict(sp, **res, blocked=blocked, missing=plan.get("missing"), limit=rnd(limit, 2))
        row["sent"] = bool(outlet is not None and pub.active and config.TARGET_OUTLET_TEMP_ENTITY)
        if outlet is not None:
            drive["last"] = outlet
            if pub.active:
                drive["sent"] = self.state["cooling_was_sent"] = True
            digits = int(config.OUTLET_ROUND_DIGITS)
            pub.shared(config.TARGET_OUTLET_TEMP_ENTITY, outlet, digits=digits)
            pub.own("sensor.floortwin_outlet", outlet, {"target": plan.get("target"), "sent": pub.active, "cooling": sp["phase"]}, digits=digits)
        LOGGER.info("Cooling control: %s (%s) → supply setpoint %s °C (%s)", sp["phase"], blocked or res["why"], outlet,
                    "sent" if row["sent"] else "not sent")
        code = outputs.STATE_MISSING_SENSORS if sp["phase"] == "no_supply" or plan.get("missing") in ("room", "target", "outdoor", "dew_point") \
            else outputs.STATE_COOLING
        if over:
            if runs or m.dhw:
                st["drive"] = drive                              # until the compressor stands
            code = outputs.STATE_OFF
        return self._finish(row, pub, code, {"outlet": outlet, "cooling": sp["phase"], "controller": "cooling",
                                             **({"missing": [plan.get("missing") or "supply"]} if code == outputs.STATE_MISSING_SENSORS else {})})

    # -- between cycles ----------------------------------------------------------
    def needs_rerun(self, now: float) -> bool:
        """0.89.0: run a cycle before the interval ends – 60 s after a cycle that could not reach Home
        Assistant, and when an entity FloorTwin writes over REST is gone (Home Assistant restarted:
        REST states do not survive it).  Probes at most once a minute."""
        if self._last_status == outputs.STATE_NETWORK:
            return not 0.0 <= now - self._last_t < RERUN_AFTER_S
        if 0.0 <= now - self._probe_t < RERUN_AFTER_S:        # negative: the clock was set back
            return False
        self._probe_t = now
        entity = None
        if self._last_sent and config.TARGET_OUTLET_TEMP_ENTITY:
            entity = str(config.TARGET_OUTLET_TEMP_ENTITY)
        else:
            from . import mqtt
            if mqtt.live().get("via") != "mqtt":        # over MQTT the status entity is retained
                entity = outputs.STATUS_ENTITY
        probe = getattr(self.ha, "entity_exists", None)
        if not entity or not callable(probe):
            return False
        try:
            exists = probe(entity)
        except Exception:
            return False
        if exists is False:
            LOGGER.info("%s is gone (Home Assistant restarted?) – running a cycle to write everything again", entity)
            return True
        return False

    def blocking_changed(self) -> bool:
        """True when blocking started or ended since the last cycle, or hot water started / ended
        (0.33.0: a charge outside the plan is re-planned and published at once).  Reads only the
        blocking entities when the client can (polled every 15 s)."""
        ents = list(config.blocking_entities())
        try:
            if hasattr(self.ha, "get_entity"):
                states = {e: s for e in ents for s in [self.ha.get_entity(e)] if s}
            else:
                states = self.ha.get_all_states()
        except Exception:
            return False
        self._hold_status(states, time.time())
        for e in self._hanging():                                # 0.133.2
            if self.ha.get_state(e, states, is_binary=True) is False:
                return True                                      # it works again: the next charge counts
            _as_off(states, [e])
        now_blocking = bool(blocking.blocking_reasons(self.ha, states))
        if now_blocking != bool(self.state.get("blocking")):
            return True
        if dhw.enabled():
            dhw_on = bool(self.ha.get_state(config.DHW_STATUS_ENTITY, states, is_binary=True))
            if dhw_on != bool((self.state.get("dhw") or {}).get("run")):
                return True
        return False


def _as_off(states: Dict[str, Any], entities: Iterable[str]) -> None:
    for e in entities:
        states[e] = dict(states.get(e) or {"entity_id": e}, state="off")


def _pv_shift() -> float:
    """0.80.0: the shift applied to the logged PV forecast (the learning takes it out again)."""
    from . import pvshift
    return float(pvshift.shift_min())
