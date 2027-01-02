"""Analysis export: everything the dashboard shows and learns, as one ZIP.

The ZIP holds the raw state files (models, profiles, learned curves), derived tables
(compressor profile, defrost profile, COP line and map, the current storage plan,
the cycle log as a flat CSV) and a README that says what each file is and where
FloorTwin uses it.  Nothing in it is a secret: the options hold entity ids and
numbers only (the Home Assistant token comes from the Supervisor and is never stored).
"""

from __future__ import annotations

import csv
import io
import json
import os
import zipfile
from datetime import datetime, timedelta, timezone
from itertools import islice
from typing import Any, Dict, Iterator, List, Optional

import pandas as pd

from . import config

# (file in the data folder, what it is, where it is used)
STATE_FILES = [
    ("floortwin_state.json", "Controller state: observer, I part, load forecast (COP line, COP map, DHW profile)",
     "cycle.py every 10 min; storage plan (COP per hour), Status page"),
    ("params_auto.json", "Two-node model parameters from the nightly fit", "observer, controller C, storage plan"),
    ("params_balance.json", "Second parameter set fitted with the measured heat, nightly comparison (0.99.0)",
     "page 'Entwicklung'; the model users above with two_node_fit_heat_balance"),
    ("gain_profile.json", "Daily pattern of the unexplained heat for params_auto.json", "forecasts"),
    ("gain_profile_balance.json", "The same for params_balance.json (0.99.0)", "forecasts"),
    ("params_weather.json", "Set with the walls' delay and the wind, and the check whether it helps (0.111.0)",
     "page 'Entwicklung'; the model users above with two_node_weather_loss"),
    ("gain_profile_weather.json", "Daily pattern for params_weather.json (0.111.0)", "forecasts"),
    ("controller_c.json", "Tuning of controller C: values, comparison (0.124.0)", "controller C with cascade_autotune"),
    ("missing_heat.json", "Learned missing heat (observation only)", "page 'Modell'"),
    ("lowering_log.jsonl", "Planned lowerings and raises against what followed, and the times outside the band (0.112.0, observation only)",
     "page 'Entwicklung'"),
    ("presence.json", "Heat missing while nobody is at home, and the check whether it helps (0.114.0)",
     "page 'Entwicklung'; observer and forecasts once used"),
    ("presence_history.json", "When somebody was at home (changes of presence_entities since switched on)",
     "nightly learning of presence.json"),
    ("snow_hours.json", "When snow lay on the PV modules (0.141.0, pv_snow)", "left out when learning from PV and sun"),
    ("fit_status.json", "Result and quality of the last nightly fit", "page 'Nächtlicher Fit'"),
    ("fit_last_run.json", "Time of the last fit run", "page 'Nächtlicher Fit'"),
    ("fit_history.jsonl", "Every fit run with parameters and errors", "page 'Nächtlicher Fit'"),
    ("store_meta.json", "Range of the stored 10-min grid", "nightly fit"),
    ("hp_profile.json", "Compressor profile: heat per frequency and source temperature, frequency histogram",
     "storage plan min/max heat per hour, heat pump drive, page 'Wärmepumpe'"),
    ("defrost_profile.json", "Defrost cycles per frequency × outdoor × humidity: net factor, net COP, thresholds",
     "storage plan net limits, gross heat for outlet and drive, page 'Wärmepumpe'"),
    ("cop_map_history.json", "COP map learned from the history (outdoor × supply)", "storage plan cost per hour"),
    ("outdoor_bias.json", "Outdoor forecast bias (lasting and current part)", "outdoor forecast of every plan"),
    ("grid.csv.gz", "Measured 10-min grid (room, outdoor, supply, return, heat, sun …) the fit learns from",
     "nightly fit, setup wizard"),
    ("plan_inputs.json", "Inputs of the last storage plan (for the simulation)", "page 'Speicher' simulation"),
    ("balance.json", "Hydraulic balancing: loops, flows, results", "page 'Heizkreise'"),
    ("rooms_model.json", "Room models: deviation of each room from the reference (0.84.0)",
     "page 'Räume', room control"),
    ("rooms_weights.json", "Weights of the rooms in the weighted room mean", "page 'Räume', room control"),
    ("rooms_offsets.json", "Each room's own offset to the global target (0.85.0)", "page 'Räume', room control"),
    ("rooms_grid.csv.gz", "Room temperatures per 10 min (60 days) the room models learn from", "room models"),
    ("stats_hours.json", "Measured heat and electricity per hour: heating, hot water, standby, outdoor",
     "page 'Statistik'"),
    ("fire_hours.json", "Per hour of a fire and the day after: fireplace temperature, room, rise of the tank (0.136.0)",
     "page 'Statistik', fireplace"),
    ("valve_hours.json", "Open share of the return valves per hour (0.132.1)", "page 'Statistik', heating curve"),
    ("stats_plan_hours.json", "Per hour: price, plan COP, target, controller-C replay heat (cr); replayed days",
     "page 'Statistik'"),
]


IMPORT_FILES = {"manifest.json": "History import: covered time per sensor, where Home Assistant takes over (ha), "
                                 "comparison of both (check)",
                "status.json": "History import: steps of the last apply"}
MANIFEST_KEYS = ("from", "to", "ha", "check", "days_heating", "days_cooling", "days_neutral",
                 "separated", "pending")


def _import_part(name: str) -> Optional[Dict[str, Any]]:
    from . import influx_import as ii
    data = ii._read_json(os.path.join(ii.import_dir(), name))
    if not data or name != "manifest.json":
        return data
    out = {k: data[k] for k in MANIFEST_KEYS if k in data}
    out["targets"] = {tg: {k: i.get(k) for k in ("entity", "from", "to", "points")}
                      for tg, i in (data.get("targets") or {}).items()}
    return out


def _data_dir() -> str:
    return str(config.DATA_DIR)


def _find(name: str) -> Optional[str]:
    """A state file lives in the data folder or in its ``two_node_data`` subfolder."""
    for d in (_data_dir(), os.path.join(_data_dir(), "two_node_data")):
        path = os.path.join(d, name)
        if os.path.exists(path):
            return path
    return None


def _flatten(d: Any, prefix: str = "") -> Dict[str, Any]:
    """Flat dict of scalars (lists of numbers are skipped; the plan has its own table)."""
    out: Dict[str, Any] = {}
    if isinstance(d, dict):
        for k, v in d.items():
            out.update(_flatten(v, f"{prefix}{k}."))
    elif not isinstance(d, list):
        out[prefix[:-1]] = d
    return out


def _since(days: Optional[float]) -> Optional[datetime]:
    return None if days is None else datetime.now(timezone.utc) - timedelta(days=float(days))


def iter_cycles(since: Optional[datetime]) -> Iterator[Dict[str, Any]]:
    """Cycle rows of the log and its rotated part ``.1`` (0.77.1) from ``since`` on (None = all), oldest first."""
    path = os.path.join(_data_dir(), "floortwin_log.jsonl")
    for p in (path + ".1", path):
        try:
            with open(p, "r", encoding="utf-8", errors="ignore") as fh:
                for line in fh:
                    try:
                        row = json.loads(line)
                    except ValueError:
                        continue
                    if not isinstance(row, dict) or row.get("type") != "cycle":
                        continue
                    if since is not None:
                        try:
                            if pd.Timestamp(row.get("ts")).to_pydatetime() < since:
                                continue
                        except (ValueError, TypeError):
                            continue
                    yield row
        except OSError:
            continue


def read_cycles(days: Optional[float]) -> List[Dict[str, Any]]:
    """The cycle rows within the last ``days`` (None = all) as a list."""
    return list(iter_cycles(_since(days)))


def _write_cycles(zf: zipfile.ZipFile, days: Optional[float]) -> Optional[Dict[str, Any]]:
    """The cycle log as JSON lines and as a flat table; returns the newest row (None: no rows, no files).

    0.133.2: row by row.  All rows of a full log (40 MB) at once took 400 MB of memory, too much for a small computer
    that also runs Home Assistant."""
    since = _since(days)
    rows = iter_cycles(since)
    newest = row = next(rows, None)
    if row is None:
        return None
    columns: Dict[str, None] = {}
    count = 0
    with zf.open("log/cycles.jsonl", "w") as fh:
        while row is not None:
            fh.write((json.dumps(row, default=str) + "\n").encode("utf-8"))
            columns.update(dict.fromkeys(_flatten(row)))
            newest, count, row = row, count + 1, next(rows, None)
    with zf.open("log/cycles_flat.csv", "w") as raw, io.TextIOWrapper(raw, encoding="utf-8", newline="") as text:
        table = csv.DictWriter(text, list(columns), restval="", extrasaction="ignore", lineterminator="\n")
        table.writeheader()
        for row in islice(iter_cycles(since), count):       # a cycle that ended in between is not in the first file either
            table.writerow(_flatten(row))
    return newest


def plan_table(row: Dict[str, Any]) -> pd.DataFrame:
    """The storage plan of a cycle row, one line per hour (all per-hour series side by side)."""
    plan = (row or {}).get("storage") or {}
    n = len(plan.get("heat_kw") or [])
    if not n:
        return pd.DataFrame()
    start = pd.Timestamp(row["ts"])
    cols: Dict[str, Any] = {"hour_start": [start + pd.Timedelta(hours=h) for h in range(n)],
                            "hour_end": [start + pd.Timedelta(hours=h + 1) for h in range(n)]}
    for k, v in plan.items():
        if isinstance(v, list) and len(v) >= n and all(x is None or isinstance(x, (int, float, str)) for x in v[:n]):
            cols[k] = v[:n]
    return pd.DataFrame(cols)


def _tables() -> Dict[str, pd.DataFrame]:
    """Derived tables; each part is optional (a missing profile gives no table)."""
    from . import dfprofile, hpprofile
    from . import loadforecast as lf
    from . import state as state_store
    out: Dict[str, pd.DataFrame] = {}
    try:
        s = hpprofile.summary()
        out["compressor_profile_per_temp.csv"] = pd.DataFrame(s.get("per_temp") or [])
        out["compressor_profile_bins.csv"] = pd.DataFrame(hpprofile.bin_means(hpprofile.load()))
        lim = hpprofile.heat_limits(list(range(-20, 16)))
        if lim and dfprofile.calibrated():
            temps = list(range(-20, 16))
            lim = dfprofile.net_limits(temps, [None] * len(temps), lim)   # net of defrosts, all humidity
        if lim:
            out["planner_heat_limits_by_outdoor.csv"] = pd.DataFrame(
                {"outdoor_c": list(range(-20, 16)),
                 **{k: v for k, v in lim.items() if isinstance(v, list) and len(v) == 36}})
    except Exception:
        pass
    try:
        from . import stats
        out["stats_days.csv"] = pd.DataFrame(stats.summary("day").get("rows") or [])
    except Exception:
        pass
    try:
        out["defrost_profile_bins.csv"] = pd.DataFrame(dfprofile.summary().get("rows") or [])
    except Exception:
        pass
    try:
        lstate = (state_store.load() or {}).get("load_forecast") or {}
        curve = lf.cop_curve(lstate)
        out["cop_line_by_outdoor.csv"] = pd.DataFrame(
            {"outdoor_c": list(range(-20, 21)), "cop": [round(lf.cop_at(curve, t), 3) for t in range(-20, 21)]})
        rows = []
        for key, b in (lstate.get("cop_map") or {}).items():
            el = float(b.get("electric_kwh") or 0.0)
            if el > 0:
                rows.append({"bin": key, "outdoor_c": round(float(b["temp_energy_kwh"]) / el, 2),
                             "supply_c": round(float(b["supply_energy_kwh"]) / el, 2),
                             "cop": round(float(b["heat_kwh"]) / el, 3), "hours": round(float(b["hours"]), 2),
                             "heat_kwh": round(float(b["heat_kwh"]), 2), "electric_kwh": round(el, 2)})
        out["cop_map.csv"] = pd.DataFrame(rows)
    except Exception:
        pass
    return out


def build_zip(days: Optional[float] = 7) -> bytes:
    """The analysis ZIP (cycle log of the last ``days``; None = the whole log)."""
    from . import __version__
    buf = io.BytesIO()
    now = datetime.now(timezone.utc)
    readme = [f"FloorTwin {__version__} – analysis export {now.isoformat(timespec='seconds')}",
              f"Cycle log: {'all' if days is None else f'last {days:g} days'}", "",
              "state/            raw files of the data folder (what FloorTwin learned and uses)"]
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        for name, what, used in STATE_FILES:
            path = _find(name)
            if path:
                zf.write(path, f"state/{name}")
                readme.append(f"  {name}: {what}. Used by: {used}.")
        for name in IMPORT_FILES:                         # 0.107.0: hand-over and comparison, no raw data
            data = _import_part(name)
            if data:
                zf.writestr(f"state/import_{name}", json.dumps(data, indent=1, default=str))
                readme.append(f"  import_{name}: {IMPORT_FILES[name]}. Used by: history import.")
        opts = {k: getattr(config, k.upper(), v) for k, v in config.DEFAULTS.items()}
        for k in config.SECRET_OPTIONS:                  # 0.88.0: never in the export
            opts[k] = "***" if opts.get(k) else ""
        zf.writestr("options.json", json.dumps(opts, indent=2, default=str))
        readme += ["", "options.json      current add-on options (effective values)"]
        newest = _write_cycles(zf, days)
        if newest:
            plan = plan_table(newest)
            if not plan.empty:
                zf.writestr("tables/storage_plan_current.csv", plan.to_csv(index=False))
            readme += ["log/cycles.jsonl  every 10-min control cycle (full rows: measurement, model state, "
                       "controller C, storage plan, drive, defrost live)",
                       "log/cycles_flat.csv  the same as a flat table (scalars only; per-hour plan series omitted)",
                       "tables/storage_plan_current.csv  newest storage plan, one line per hour (values named "
                       "*_end_of_hour belong to hour_end, the others to the hour)"]
        tables = _tables()
        for name, df in tables.items():
            if df is not None and not df.empty:
                zf.writestr(f"tables/{name}", df.to_csv(index=False))
        readme += ["tables/compressor_profile_*.csv  compressor profile (page 'Wärmepumpe')",
                   "tables/planner_heat_limits_by_outdoor.csv  min/max heat the planner uses per outdoor °C",
                   "tables/defrost_profile_bins.csv  defrost profile bins (net factor, net COP)",
                   "tables/cop_line_by_outdoor.csv  learned COP line used for the plan cost",
                   "tables/cop_map.csv  COP map outdoor × supply (supply loss per K)",
                   "tables/stats_days.csv  page 'Statistik' per day: heating / hot water / standby, "
                   "controller-C replay, heating curve, costs"]
        zf.writestr("README.txt", "\n".join(readme) + "\n")
    return buf.getvalue()


def file_name(now: Optional[datetime] = None) -> str:
    now = now or datetime.now(timezone.utc)
    return f"floortwin_export_{now.strftime('%Y%m%d_%H%M')}.zip"
