"""Sun heat without a PV system (0.106.0, option ``sun_without_pv``, under trial).

The model reads the sun from the PV power.  Without PV it knew no sun at all.  This module estimates it
from what every installation has::

    sun(t) = WINDOW_M2 · irradiance on the windows(sun's position, clearness)

``clearness`` is the share of the clear-sky light on the ground, 0 … 1, in this order from

1. ``irradiance_entity`` – W/m² or lux.  Such sensors hang on walls and in corners, so what they read under
   a clear sky (``full``) is learned from their own history;
2. the weather entity: ``cloud_coverage``, else its condition ("sunny", "cloudy" …).

The forecast takes the hourly weather forecast; unknown hours count as :data:`MEDIUM`.  The unit is chosen so
that the numbers look like a PV system of about 10 kWp: model, fit and start values stay as they are.  The
yearly course (``sun_season``) is contained, because the irradiance on the windows is computed directly.

**It is heat, never electricity.**  The estimate has its own field (``Measurement.sun_est_kw``, log
``meas.sun_est_kw``); PV surplus, prices, plan cost and statistics keep reading ``pv_kw``, which stays 0.
With a PV sensor configured nothing here is used by the control (:func:`solar.estimated` is False).

Every night the clearness is collected from Home Assistant's history (``sun_estimate.csv.gz``), also while
the option is off: the page *Entwicklung* compares it with a PV sensor, and a later start has data to learn
from.  The fits get the measured store with the estimate in the column ``PV`` (:func:`apply`).
"""

from __future__ import annotations

import logging
import os
from datetime import datetime, timedelta
from typing import Any, Dict, List, Optional, Sequence, Tuple

import numpy as np
import pandas as pd

from . import config, location, solar
from . import data as tdd

LOGGER = logging.getLogger(__name__)

FILE, META = "sun_estimate.csv.gz", "sun_estimate.json"
WINDOW_M2 = 10.0             # gives numbers like a PV system of about 10 kWp
MEDIUM = 0.6                 # clearness when nothing is known
CLEAR_DIFFUSE = 0.15         # diffuse share of a clear sky
BEAM_EXPONENT = 1.5          # clouds take the direct sun sooner than the light as a whole
LUX_PER_WM2 = 115.0          # daylight; a sensor on a wall reads up to twice as much
FULL_RANGE = (0.4, 2.5)      # the learned clear-sky reading against the usual one
FULL_MIN_ROWS = 300          # daylight rows (10 min) for learning it
MIN_HEIGHT = 0.1             # the sensor says something about clouds once the sun is about 6° high
FADE_H = 3.0                 # the clearness now fades into the forecast
HOLD_ROWS = 18               # known clearness counts up to 3 h into a gap
KEEP_DAYS = 400
WEATHER_MAX_AGE_H = 24.0     # an entity that says nothing new for a day is no source
CONDITIONS = {"sunny": 1.0, "clear-night": 1.0, "windy": 0.75, "partlycloudy": 0.75, "windy-variant": 0.5,
              "cloudy": 0.35, "fog": 0.22, "rainy": 0.22, "pouring": 0.22, "snowy": 0.22, "snowy-rainy": 0.22,
              "lightning": 0.22, "lightning-rainy": 0.22, "hail": 0.22}


def _path(name: str) -> str:
    from . import fit
    return os.path.join(fit.data_dir(), name)


# ---------------------------------------------------------------------------
# Irradiance and clearness
# ---------------------------------------------------------------------------
def sun_kw(epoch_s: Any, clearness: Any) -> Any:
    """Sun on the windows [kW], in the unit of the model's PV power."""
    height = solar.position(epoch_s)[0]
    clear = solar.clear_sky(height)
    k = np.clip(np.asarray(clearness, dtype=float), 0.0, 1.0)
    diffuse = clear * (k - (1.0 - CLEAR_DIFFUSE) * k ** BEAM_EXPONENT)
    return WINDOW_M2 * solar.on_windows(epoch_s, clear * k, diffuse)


def from_weather(condition: Any, coverage: Any) -> Optional[float]:
    """Clearness of a weather entry: cloud coverage [%] (Kasten and Czeplak), else its condition."""
    if isinstance(coverage, (int, float)) and not isinstance(coverage, bool) and np.isfinite(coverage):
        return float(1.0 - 0.75 * (min(100.0, max(0.0, float(coverage))) / 100.0) ** 3.4)
    return CONDITIONS.get(str(condition or "").strip().lower())


def usual_full(unit: Any) -> float:
    """Reading per W/m² of global irradiance under a clear sky, before it is learned."""
    u = str(unit or "").strip().lower()
    return LUX_PER_WM2 if u in ("lx", "lux") else 0.001 * LUX_PER_WM2 if u == "klx" else 1.0


def _ratio(epoch_s: Any, value: Any) -> Any:
    """Sensor reading per W/m² of clear-sky irradiance; NaN while the sun is low."""
    height = solar.position(epoch_s)[0]
    clear = 1000.0 * solar.clear_sky(height)
    return np.where(height > MIN_HEIGHT, np.asarray(value, dtype=float) / np.maximum(clear, 1.0), np.nan)


# ---------------------------------------------------------------------------
# Live
# ---------------------------------------------------------------------------
def _weather_now(states: Dict[str, Any]) -> Optional[float]:
    st = (states or {}).get(str(config.OPENWEATHERMAP_TEMP_ENTITY or "")) or {}
    return from_weather(st.get("state"), (st.get("attributes") or {}).get("cloud_coverage"))


def clearness_now(states: Dict[str, Any], now: float) -> Tuple[Optional[float], str]:
    """(clearness, source ``sensor`` / ``weather`` / ``none``) at this moment."""
    entity = str(config.IRRADIANCE_ENTITY or "")
    st = (states or {}).get(entity) if entity else None
    if st:
        try:
            value = float(st.get("state"))
        except (TypeError, ValueError):
            value = np.nan
        ratio = float(_ratio(now, value))
        if np.isfinite(ratio):
            meta = _meta()
            usual = usual_full((st.get("attributes") or {}).get("unit_of_measurement"))
            full = float(meta.get("full") or usual) if meta.get("source") == entity else usual
            return float(np.clip(ratio / full, 0.0, 1.0)), "sensor"
    k = _weather_now(states)
    return (k, "weather") if k is not None else (None, "none")


def now_kw(states: Dict[str, Any], now: float) -> Dict[str, Any]:
    """{"kw", "clearness", "source"} at this moment; medium clouds when nothing is known."""
    k, source = clearness_now(states, now)
    return {"kw": float(sun_kw(now, MEDIUM if k is None else k)), "clearness": k, "source": source}


def forecast_kw(times: Sequence[float], now: float, clear_now: Optional[float],
                points: Optional[List[Tuple[float, float]]]) -> np.ndarray:
    """Expected sun [kW] at ``times``; ``points``: (epoch, clearness) of the weather forecast."""
    ts = np.asarray(times, dtype=float)
    k = np.full(len(ts), MEDIUM)
    if points:
        pts = sorted(points)
        xs, ys = np.array([p[0] for p in pts]), np.array([p[1] for p in pts])
        k = np.interp(ts, xs, ys)
        k = np.where(ts > xs[-1] + 3600.0, MEDIUM, k)
    if clear_now is not None:
        w = np.clip(1.0 - (ts - now) / (FADE_H * 3600.0), 0.0, 1.0)
        k = w * float(clear_now) + (1.0 - w) * k
    return np.asarray(sun_kw(ts, k), dtype=float)


# ---------------------------------------------------------------------------
# History
# ---------------------------------------------------------------------------
def source_entity() -> str:
    """Entity the clearness is collected from; "" without one."""
    return str(config.IRRADIANCE_ENTITY or config.OPENWEATHERMAP_TEMP_ENTITY or "")


def _meta() -> Dict[str, Any]:
    from . import fit
    return fit._read_json(_path(META)) or {}


def load() -> pd.Series:
    """Collected raw values per 10 min (sensor: reading per W/m² of clear sky, weather: clearness)."""
    try:
        s = pd.read_csv(_path(FILE), index_col="ts")["raw"]
        s.index = pd.to_datetime(s.index, utc=True, format="ISO8601")
        return s.astype(float)
    except (OSError, ValueError, KeyError):
        return pd.Series(dtype=float, index=pd.DatetimeIndex([], tz="UTC", name="ts"), name="raw")


def _save(raw: pd.Series, meta: Dict[str, Any]) -> None:
    from . import fit
    os.makedirs(fit.data_dir(), exist_ok=True)
    tmp = _path(FILE + ".tmp")
    raw.rename("raw").rename_axis("ts").to_csv(tmp, compression="gzip")
    os.replace(tmp, _path(FILE))
    fit._write_json(_path(META), meta)


def _events(ha: Any, entity: str, start: datetime, end: datetime) -> Optional[List[Tuple[pd.Timestamp, Optional[float]]]]:
    """State changes of the source as (time, value); None when the request failed."""
    if entity.startswith("weather."):
        recs = ha.get_state_history(entity, start, end)
        if recs is None:
            return None
        return [(pd.Timestamp(t), from_weather(s, (a or {}).get("cloud_coverage"))) for t, s, a in recs]
    from . import fit
    raw = ha.get_history_bulk([entity], start, end, timeout=300)
    return None if raw is None else fit.parse_history(raw, {"v": entity})["v"]


def learn_full(raw: pd.Series, usual: float) -> float:
    """What the sensor reads per W/m² under a clear sky: the upper end of its own history."""
    v = raw.dropna().to_numpy(dtype=float)
    if len(v) < FULL_MIN_ROWS:
        return usual
    return float(np.clip(np.percentile(v, 90), FULL_RANGE[0] * usual, FULL_RANGE[1] * usual))


def ingest(ha: Any, now: Optional[datetime] = None) -> Dict[str, Any]:
    """Collect the source's history since the last run (first run: as far as the recorder goes)."""
    from . import fit
    entity = source_entity()
    if not entity:
        return {"status": "skipped", "reason": "no source"}
    now = now or fit._now()
    meta, raw = _meta(), load()
    if meta.get("source") != entity:                      # another sensor reads differently: start again
        raw = raw.iloc[0:0]
    end = pd.Timestamp(now).floor(tdd.GRID)
    first = end - pd.Timedelta(days=fit.window_days())
    start = max(first, raw.index.max() - pd.Timedelta(hours=1)) if len(raw) else first
    weather = entity.startswith("weather.")
    unit = None if weather else ha.unit_of(entity)
    step = pd.Timedelta(days=7 if weather else 1)
    parts, t, last = [], start, None
    while t < end:
        t_end = min(end, t + step)
        ev = _events(ha, entity, (t - pd.Timedelta(hours=1)).to_pydatetime(), t_end.to_pydatetime())
        if ev is None:
            return {"status": "error", "reason": f"history request failed at {t.isoformat()}"}
        ev = sorted(ev, key=lambda x: x[0])
        if weather and last is not None:                  # the state before the first change goes on
            ev = [last] + ev
        idx = tdd.grid_index(t, t_end)
        if len(ev) and len(idx):
            mean, share = tdd.minutes_to_grid(tdd.events_to_minutes(ev, idx[0] - pd.Timedelta(tdd.GRID), idx[-1]), idx)
            values = mean.where(share >= tdd.MIN_KNOWN_SHARE)
            if weather:
                seen = pd.Series(1.0, index=pd.DatetimeIndex([tdd.utc(x) for x, _v in ev])).sort_index()
                pos = seen.index.searchsorted(idx, side="right") - 1
                age = np.array([(i - seen.index[p]).total_seconds() / 3600.0 if p >= 0 else np.inf
                                for i, p in zip(idx, pos)])
                values = values.where(age <= WEATHER_MAX_AGE_H)
                last = ev[-1]
            else:
                values = pd.Series(_ratio(np.array([x.timestamp() for x in idx]), values.to_numpy()), index=idx)
            parts.append(values)
        t = t_end
    if parts:
        new = pd.concat(parts)
        raw = pd.concat([raw[~raw.index.isin(new.index)], new]).sort_index()
    raw = raw[raw.index >= end - pd.Timedelta(days=KEEP_DAYS)]
    meta = {"source": entity, "unit": unit, "updated_at": pd.Timestamp(now).isoformat(),
            "full": None if weather else round(learn_full(raw, usual_full(unit)), 5)}
    _save(raw, meta)
    return {"status": "ok", "source": entity, "rows": int(raw.notna().sum()), "full": meta["full"]}


def clearness(index: pd.DatetimeIndex) -> np.ndarray:
    """Collected clearness on these 10-min rows, held up to 3 h into a gap; NaN = unknown."""
    raw, meta = load(), _meta()
    if not len(raw) or meta.get("source") != source_entity():
        return np.full(len(index), np.nan)
    k = raw / float(meta["full"]) if meta.get("full") else raw
    s = k.reindex(index.union(k.index)).interpolate(method="time", limit=HOLD_ROWS, limit_direction="both")
    return s.reindex(index).clip(0.0, 1.0).to_numpy(dtype=float)


def grid_kw(index: pd.DatetimeIndex) -> np.ndarray:
    """Estimated sun [kW] on these rows (interval ends); NaN where clouds are unknown by day."""
    t = np.array([x.timestamp() for x in index], dtype=float) - 300.0       # middle of the interval
    k = clearness(index)
    low = solar.position(t)[0] < MIN_HEIGHT                # night, and too low for a sensor (polar winter)
    return np.asarray(sun_kw(t, np.where(low & np.isnan(k), MEDIUM, k)), dtype=float)


def apply(store: pd.DataFrame) -> pd.DataFrame:
    """The store the fits learn from: with the estimate instead of PV when it is in charge.

    Rows without a known sky by day are left out (``ok`` False) – "no sun" would be wrong."""
    if not solar.estimated() or not len(store):
        return store
    kw = grid_kw(store.index)
    return store.assign(PV=np.nan_to_num(kw, nan=0.0) * 1000.0,
                        ok=store["ok"].astype(bool) & np.isfinite(kw))


# ---------------------------------------------------------------------------
# The page *Entwicklung*
# ---------------------------------------------------------------------------
def compare_days(store: pd.DataFrame, now: Optional[datetime] = None, days: int = 7) -> List[Dict[str, Any]]:
    """Per day: mean clearness by light, estimated sun, and the PV expected from it next to the measured one."""
    from . import fit
    if not len(store):
        return []
    end = pd.Timestamp(now or fit._now()).tz_convert(location.time_zone())
    out = []
    south, north = solar.sizes()
    for d in range(days, 0, -1):
        a = (end - timedelta(days=d)).normalize()
        idx = pd.date_range(a, a + pd.Timedelta(days=1), freq=tdd.GRID, tz=None, inclusive="right").tz_convert("UTC")
        t = np.array([x.timestamp() for x in idx], dtype=float) - 300.0
        clear = 1000.0 * solar.clear_sky(solar.position(t)[0])
        k = clearness(idx)
        known = np.isfinite(k) & (clear > 0.0)
        if clear.sum() <= 0.0 or clear[known].sum() < 0.8 * clear.sum():
            continue
        rows = store.reindex(idx)
        row = {"day": a.date().isoformat(), "clear": float((k[known] * clear[known]).sum() / clear[known].sum()),
               "sun_kwh": float(np.nansum(np.where(known, sun_kw(t, k), 0.0)) / 6.0)}
        if config.PV_POWER_ENTITY and rows["PV"].notna().sum() > 0.8 * len(idx):
            row["pv_kwh"] = float(rows["PV"].sum() / 6000.0)
            if south + north > 0.0:
                kk = np.where(known, k, 0.0)
                diffuse = clear * (kk - (1.0 - CLEAR_DIFFUSE) * kk ** BEAM_EXPONENT)
                row["pv_expected_kwh"] = float(solar.roof_kw(t, clear * kk, diffuse, south, north).sum() / 6000.0)
        out.append(row)
    return out


def nightly(ha: Any, store: pd.DataFrame, now: Optional[datetime] = None) -> Dict[str, Any]:
    """Collect the clearness and save the comparison of the last days."""
    info = ingest(ha, now)
    if info.get("status") == "ok":
        from . import fit
        meta = _meta()
        meta["days"] = compare_days(store, now)
        fit._write_json(_path(META), meta)
        info["days"] = len(meta["days"])
    return info


def days() -> Optional[Dict[str, Any]]:
    """Saved comparison of the present source, for the dashboard."""
    meta = _meta()
    return meta if meta.get("days") and meta.get("source") == source_entity() else None

