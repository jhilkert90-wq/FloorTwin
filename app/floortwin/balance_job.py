"""Hydraulic balancing: store, daily night evaluation and revisions (phase 2).

The circuit list, the revisions (flow states) and one record per night live in
``<data_dir>/balance.json``.  The control loop calls :func:`maybe_start` every
cycle; it evaluates missing nights once a day after the night window (or at
once when the dashboard left the run-now flag) and refreshes the
recommendation, in a thread of its own.  Nothing is sent to Home Assistant.

Revision workflow (see plans/HYDRAULIC_BALANCING.md)::

    setup -> observing (n/MIN_NIGHTS) -> recommendation -> owner sets the valves and
    enters the readings -> new revision -> settling (SETTLE_HOURS) -> observing ...
    -> balanced (spread <= BALANCED_K)
"""

from __future__ import annotations

import contextlib
import json
import logging
import os
import threading
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, Iterator, List, Optional

import numpy as np
import pandas as pd

from . import balance, config, location, standstill
from .i18n import N_, t

LOGGER = logging.getLogger(__name__)

STORE_FILE = "balance.json"
FLAG_FILE = "balance_run_now"
MIN_NIGHTS = 3
SETTLE_HOURS = 12           # 0.53.3: owner 2026-12-09 (was 36)
BALANCED_K = 0.15
BACKFILL_DAYS = 7
RETRY_MISSING = timedelta(hours=1)   # 0.61.1: a missing newest night is tried again at most hourly
# 0.52.0: nights from the heating-circuit import (balance_import)
IMPORT_NIGHTS_PER_RUN = 60          # per evaluation run; the rest follows with the next run
BEFORE_START = N_("vor dem Ausgangsstand – Ventilstand unbekannt")
# 0.50.0: pressure coupling between the circuits (opening one gives the others less)
PRESSURE_MIN_REL = 0.02       # a new state counts when the total changed by at least 2 %
PRESSURE_MIN_LPM = 0.5        # ... and the untouched circuits of a distributor carry this much (0.05-l/min meters)
PRESSURE_PRIOR = 0.02 ** 2    # shrinks towards 0 (= no coupling) like one 2-% sample
GRID = "5min"


# ---------------------------------------------------------------------------
# Store
# ---------------------------------------------------------------------------
def store_path() -> str:
    return os.path.join(str(config.DATA_DIR), STORE_FILE)


def flag_path() -> str:
    return os.path.join(str(config.DATA_DIR), FLAG_FILE)


def load() -> Dict[str, Any]:
    try:
        with open(store_path(), encoding="utf-8") as fh:
            data = json.load(fh) or {}
    except (OSError, ValueError):
        data = {}
    data.setdefault("setup", None)
    data.setdefault("revisions", [])
    data.setdefault("nights", {})
    data.setdefault("recommendation", None)
    data.setdefault("excluded_nights", {})              # 0.49.0: date -> owner's note
    data.setdefault("goal", balance.DEFAULT_GOAL)
    for rev in data["revisions"][1:]:                     # 0.53.3: stored 36-h settling → SETTLE_HOURS
        try:
            cap = datetime.fromisoformat(rev["since"]) + timedelta(hours=SETTLE_HOURS)
            if datetime.fromisoformat(rev["settle_until"]) > cap:
                rev["settle_until"] = cap.isoformat()
        except (KeyError, TypeError, ValueError):
            pass
    return data


def _default(obj: Any) -> Any:
    if isinstance(obj, (np.floating, np.integer)):
        return obj.item()
    if isinstance(obj, np.bool_):
        return bool(obj)
    return str(obj)


def save(data: Dict[str, Any]) -> None:
    path = store_path()
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(data, fh, indent=1, ensure_ascii=False, default=_default)
    os.replace(tmp, path)


@contextlib.contextmanager
def editing() -> Iterator[None]:
    """0.133.1: reading, changing and writing the store is one step, also between the dashboard and the control loop
    (two processes): the later one of two changes used to undo the earlier one."""
    fh = None
    try:
        import fcntl
        os.makedirs(os.path.dirname(store_path()) or ".", exist_ok=True)
        fh = open(store_path() + ".lock", "a", encoding="utf-8")
        fcntl.flock(fh, fcntl.LOCK_EX)                    # released when the file is closed
    except (ImportError, OSError):
        LOGGER.debug("Balancing store not locked", exc_info=True)
    try:
        yield
    finally:
        if fh is not None:
            fh.close()


def _edits(data: Dict[str, Any]) -> str:
    """What the owner enters on the page, to see whether it changed."""
    return json.dumps([data.get(k) for k in ("setup", "revisions", "goal", "excluded_nights")], sort_keys=True, default=_default)


def request_run() -> None:
    os.makedirs(str(config.DATA_DIR), exist_ok=True)
    with open(flag_path(), "w", encoding="utf-8") as fh:
        fh.write(datetime.now(timezone.utc).isoformat())


def setup_of(data: Dict[str, Any]) -> Optional[balance.Setup]:
    return balance.Setup.from_dict(data["setup"]) if data.get("setup") else None


def current_revision(data: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    return data["revisions"][-1] if data.get("revisions") else None


def setup_with_revision(data: Dict[str, Any]) -> Optional[balance.Setup]:
    """The setup with the flows and fully-open ticks of the current revision."""
    setup = setup_of(data)
    rev = current_revision(data)
    if setup is None or rev is None:
        return setup
    for c in setup.circuits:
        if c.name in rev["flows"]:
            c.flow_lpm = float(rev["flows"][c.name])
        c.fully_open = c.name in rev.get("fully_open", [])
    return setup


def save_setup(data: Dict[str, Any], setup: balance.Setup, since: Optional[datetime] = None) -> None:
    """Store the circuit list; the first save also opens revision 1 (no settling: the
    flows have been in place since ``since``, so earlier nights count)."""
    data["setup"] = setup.to_dict()
    if not data["revisions"]:
        since = since or datetime.now(timezone.utc) - timedelta(days=BACKFILL_DAYS)
        data["revisions"].append({"id": 1, "since": since.isoformat(), "settle_until": since.isoformat(),
                                  "flows": {c.name: c.flow_lpm for c in setup.circuits},
                                  "fully_open": [c.name for c in setup.circuits if c.fully_open],
                                  "note": "Ausgangsstand"})
    else:
        rev = current_revision(data)
        names = {c.name for c in setup.circuits}
        rev["flows"] = {k: v for k, v in rev["flows"].items() if k in names}
        for c in setup.circuits:                   # a new circuit starts with its listed flow
            rev["flows"].setdefault(c.name, c.flow_lpm)
        rev["fully_open"] = [c.name for c in setup.circuits if c.fully_open]
    data["recommendation"] = None


def new_revision(data: Dict[str, Any], flows: Dict[str, float], fully_open: List[str],
                 now: Optional[datetime] = None, note: str = "", adjusted: Optional[List[str]] = None,
                 all_read: bool = False) -> Dict[str, Any]:
    """The owner set the valves: the readings become the new state; nights during the
    next SETTLE_HOURS do not count.  ``adjusted`` (the valves turned) and ``all_read`` (every meter
    was read again, also the untouched ones) let :func:`learn_pressure` learn the coupling."""
    now = now or datetime.now(timezone.utc)
    prev = current_revision(data)
    rev = {"id": (prev["id"] + 1) if prev else 1, "since": now.isoformat(),
           "settle_until": (now + timedelta(hours=SETTLE_HOURS)).isoformat(),
           "flows": {k: float(v) for k, v in flows.items()}, "fully_open": list(fully_open), "note": note}
    if adjusted is not None:
        rev.update(adjusted=sorted(adjusted), all_read=bool(all_read))
    from . import balance_compare
    expected = balance_compare.freeze(data, rev["flows"])            # 0.128.0: what the model expects of these readings
    if expected:
        rev["expected"] = expected
    if data.get("recommendation"):
        rev["prediction"] = {k: v for k, v in data["recommendation"].items()
                             if k in ("rooms", "spread_after", "supply_change", "revision")}
    data["revisions"].append(rev)
    data["recommendation"] = None
    return rev


# ---------------------------------------------------------------------------
# Phase
# ---------------------------------------------------------------------------
def nights_of(data: Dict[str, Any], revision_id: int, *, with_excluded: bool = False) -> List[Dict[str, Any]]:
    """Night records of a revision; nights the owner locked are left out (0.49.0)."""
    ex = data.get("excluded_nights") or {}
    return [n for k, n in sorted(data["nights"].items())
            if n.get("revision") == revision_id and (with_excluded or k not in ex)]


def set_excluded(data: Dict[str, Any], day: str, excluded: bool, note: str = "") -> None:
    """Lock a night out of the analysis (e.g. 15 guests in the living room) or release it.  The
    lock is kept apart from the night record, so a re-evaluation does not lose it."""
    ex = data.setdefault("excluded_nights", {})
    if excluded:
        ex[str(day)] = str(note or "")
    else:
        ex.pop(str(day), None)


def phase(data: Dict[str, Any], now: Optional[datetime] = None) -> Dict[str, Any]:
    now = now or datetime.now(timezone.utc)
    setup = setup_of(data)
    if setup is None or setup.validate():
        return {"phase": "setup", "text": t("Einrichtung – Heizkreisliste ausfüllen")}
    rev = current_revision(data)
    settle = datetime.fromisoformat(rev["settle_until"])
    if now < settle:
        return {"phase": "settling", "text": t("Einschwingen bis {when}", when=f"{settle.astimezone():%d.%m. %H:%M}"),
                "until": rev["settle_until"]}
    valid = [n for n in nights_of(data, rev["id"]) if n.get("valid")]     # locked nights left out
    rec = data.get("recommendation")
    if rec and rec.get("balanced"):
        return {"phase": "balanced", "text": t("Abgeglichen – Überwachung läuft"), "nights": len(valid)}
    if rec and rec.get("revision") == rev["id"]:
        return {"phase": "recommendation", "text": t("Empfehlung bereit"), "nights": len(valid)}
    return {"phase": "observing", "text": t("Beobachten – {n}/{need} gültige Nächte", n=len(valid), need=MIN_NIGHTS),
            "nights": len(valid)}


# ---------------------------------------------------------------------------
# History -> frame
# ---------------------------------------------------------------------------
def _parse(raw: List[List[Dict[str, Any]]]) -> Dict[str, List[tuple]]:
    out: Dict[str, List[tuple]] = {}
    for history in raw or []:
        eid = next((r.get("entity_id") for r in history if r.get("entity_id")), None)
        if eid is None:
            continue
        rows = []
        for rec in history:
            ts = rec.get("last_changed") or rec.get("last_updated")
            if ts is not None:
                t = pd.Timestamp(ts)
                rows.append((t.tz_convert("UTC") if t.tzinfo else t.tz_localize("UTC"), rec.get("state")))
        out[eid] = rows
    return out


def _numeric(v: Any) -> float:
    s = str(v).strip().lower()
    if s in ("on", "true"):
        return 1.0
    if s in ("off", "false"):
        return 0.0
    try:
        f = float(s)
    except ValueError:
        return float("nan")
    return f if np.isfinite(f) else float("nan")


def build_frame(raw: List[List[Dict[str, Any]]], start: pd.Timestamp, end: pd.Timestamp,
                tz: Optional[str] = None) -> pd.DataFrame:
    """Zero-order hold of every entity on a regular grid (local time index)."""
    idx = pd.date_range(start.tz_convert("UTC").ceil(GRID), end.tz_convert("UTC"), freq=GRID)
    cols = {}
    for eid, rows in _parse(raw).items():
        if not rows:
            continue
        s = pd.Series([_numeric(v) for _, v in rows], index=pd.DatetimeIndex([t for t, _ in rows]))
        s = s[~s.index.duplicated(keep="last")].sort_index()
        # zero-order hold of the last event; 'unknown'/'unavailable' (NaN) break the hold
        pos = s.index.searchsorted(idx, side="right") - 1
        vals = np.where(pos >= 0, s.to_numpy()[np.clip(pos, 0, None)], np.nan)
        cols[eid] = pd.Series(vals, index=idx)
    frame = pd.DataFrame(cols, index=idx)
    frame.index = frame.index.tz_convert(tz or location.time_zone())
    return frame


def _entities() -> Dict[str, str]:
    """Extra entities from the add-on options: key -> entity id."""
    out = {"outdoor": config.OUTDOOR_TEMP_ENTITY, "pth": config.THERMAL_POWER_ENTITY,
           "dhw": config.DHW_STATUS_ENTITY, "fire": config.FIREPLACE_STATUS_ENTITY,
           "target": config.TARGET_INDOOR_TEMP_ENTITY}
    return {k: v for k, v in out.items() if v}


def night_frame(ha: Any, setup: balance.Setup, day: datetime, tz: Optional[str] = None) -> Optional[pd.DataFrame]:
    """History of one night: window plus FIRE_LOOKBACK_H before it, with the helper columns."""
    w_start, w_end = setup.night(pd.Timestamp(day.date() if isinstance(day, datetime) else day)
                                 .tz_localize(tz or location.time_zone()))
    start = w_start - pd.Timedelta(hours=balance.FIRE_LOOKBACK_H)
    extra = _entities()
    ids = sorted({c.return_entity for c in setup.circuits} | {x.supply_entity for x in setup.distributors}
                 | {r.entity for r in setup.rooms if r.entity} | set(extra.values()))
    raw = ha.get_history_bulk(ids, (start - pd.Timedelta(hours=6)).to_pydatetime(), w_end.to_pydatetime(),
                              timeout=120)
    if not raw:
        return None
    f = build_frame(raw, start, w_end, tz)
    for col in ids:
        if col not in f:
            f[col] = np.nan
    if "outdoor" in extra:
        f["outdoor"] = f[extra["outdoor"]]
    if "pth" in extra:
        p = f[extra["pth"]]
        f["pth_kw"] = p / 1000.0 if p.abs().max(skipna=True) > 50 else p     # W or kW
    f["dhw"] = f[extra["dhw"]].fillna(0) > 0.5 if "dhw" in extra else False
    f["fire"] = f[extra["fire"]].fillna(0) > 0.5 if "fire" in extra else False
    if "target" in extra:
        f["target"] = f[extra["target"]]
    f["window"] = f.index >= w_start
    return f


# ---------------------------------------------------------------------------
# Evaluation
# ---------------------------------------------------------------------------
def revision_for(data: Dict[str, Any], night_start: datetime) -> Optional[int]:
    """The revision a night belongs to (None while settling)."""
    for rev in reversed(data["revisions"]):
        if night_start >= datetime.fromisoformat(rev["since"]):
            return rev["id"] if night_start >= datetime.fromisoformat(rev["settle_until"]) else None
    return None


def _evaluate_day(ha: Any, data: Dict[str, Any], day: pd.Timestamp, target_fallback: float, tz: str,
                  source: str = "") -> bool:
    """Evaluate one night (``day`` = local midnight) and store its record; False when it cannot be
    read (no revision: settling; no history)."""
    key = day.strftime("%Y-%m-%d")
    rev_id = revision_for(data, setup_of(data).night(day)[0].to_pydatetime())
    if rev_id is None:
        return False
    frame = night_frame(ha, setup_of_revision(data, rev_id), day.to_pydatetime(), tz)
    if frame is None:
        return False
    frame = standstill.without_rooms(frame, {r.entity: r.entity for r in setup_of(data).rooms if r.entity}, 0.0)      # 0.134.0
    target = float(frame["target"].median()) if "target" in frame and frame["target"].notna().any() \
        else target_fallback
    rec = balance.night_record(frame, setup_of_revision(data, rev_id), target)
    rec.update(date=key, revision=rev_id, target=target)
    if source:
        rec["source"] = source
    data["nights"][key] = rec
    return True


def evaluate_nights(ha: Any, data: Dict[str, Any], now: datetime, target_fallback: float,
                    tz: Optional[str] = None, redo: bool = False) -> int:
    """Evaluate the nights of the last BACKFILL_DAYS that are over and not stored yet."""
    setup = setup_with_revision(data)
    if setup is None or setup.validate():
        return 0
    local_now = pd.Timestamp(now).tz_convert(tz or location.time_zone())
    done = 0
    for back in range(BACKFILL_DAYS, -1, -1):
        day = (local_now - pd.Timedelta(days=back)).normalize()
        key = day.strftime("%Y-%m-%d")
        if key in data["nights"] and not redo and data["nights"][key].get("reason") != BEFORE_START:
            continue
        if local_now < setup.night(day)[1] + pd.Timedelta(minutes=15):
            continue                                   # night not over yet
        if _evaluate_day(ha, data, day, target_fallback, tz):
            done += 1
    return done


def first_since(data: Dict[str, Any]) -> Optional[datetime]:
    revs = data.get("revisions") or []
    return datetime.fromisoformat(revs[0]["since"]) if revs else None


def import_days(data: Dict[str, Any], cov: Optional[tuple], now: datetime,
                tz: Optional[str] = None) -> List[pd.Timestamp]:
    """Local midnights of the nights the heating-circuit import covers (window inside the import,
    the night over), oldest first."""
    setup = setup_of(data)
    if setup is None or not cov:
        return []
    lo = pd.Timestamp(cov[0], unit="s", tz="UTC").tz_convert(tz or location.time_zone())
    hi = min(pd.Timestamp(cov[1], unit="s", tz="UTC").tz_convert(tz or location.time_zone()), pd.Timestamp(now).tz_convert(tz or location.time_zone()))
    out = []
    day = lo.normalize()
    while day <= hi:
        start, end = setup.night(day)
        if start >= lo and end <= hi:
            out.append(day)
        day = (day + pd.Timedelta(days=1, hours=3)).normalize()      # DST-safe next midnight
    return out


def evaluate_imported(ha: Any, data: Dict[str, Any], now: datetime, target_fallback: float,
                      cov: Optional[tuple], tz: Optional[str] = None,
                      limit: Optional[int] = None) -> Dict[str, int]:
    """0.52.0: the nights of the heating-circuit import that are not stored yet.  A night before the
    first state ("Ausgangsstand gilt seit") is listed as invalid – its valve settings are unknown."""
    setup = setup_with_revision(data)
    if setup is None or setup.validate():
        return {"done": 0, "left": 0}
    limit = IMPORT_NIGHTS_PER_RUN if limit is None else limit
    start = first_since(data)
    todo = [d for d in import_days(data, cov, now, tz) if d.strftime("%Y-%m-%d") not in data["nights"]]
    done = 0
    for day in todo[:limit]:
        key = day.strftime("%Y-%m-%d")
        if start is not None and setup.night(day)[0].to_pydatetime() < start:
            data["nights"][key] = {"date": key, "valid": False, "reason": BEFORE_START, "revision": None,
                                   "source": "import"}
        elif not _evaluate_day(ha, data, day, target_fallback, tz, source="import"):
            continue
        done += 1
    return {"done": done, "left": max(0, len(todo) - limit)}


def set_initial_since(data: Dict[str, Any], day: Any, tz: Optional[str] = None) -> None:
    """0.52.0: from when the first state (Ausgangsstand) held – imported nights from then on count.
    Nights before it are marked invalid, nights marked so that now lie after it are evaluated anew
    with the next run."""
    revs = data.get("revisions") or []
    if not revs:
        return
    since = pd.Timestamp(day).tz_localize(tz or location.time_zone()) if pd.Timestamp(day).tzinfo is None else pd.Timestamp(day)
    since = since.normalize().tz_convert("UTC").to_pydatetime()
    if len(revs) > 1 and since >= datetime.fromisoformat(revs[1]["since"]):
        raise ValueError(t("Der Ausgangsstand muss vor dem zweiten Stand beginnen."))
    revs[0]["since"] = since.isoformat()
    revs[0]["settle_until"] = since.isoformat()
    setup = setup_of(data) or balance.Setup()
    for key in list(data.get("nights") or {}):
        n = data["nights"][key]
        before = setup.night(pd.Timestamp(key).tz_localize(tz or location.time_zone()))[0].to_pydatetime() < since
        if before and n.get("revision") == revs[0]["id"]:
            data["nights"][key] = {"date": key, "valid": False, "reason": BEFORE_START, "revision": None,
                                   "source": n.get("source", "")}
        elif not before and n.get("reason") == BEFORE_START:
            del data["nights"][key]                   # evaluated with the next run


def setup_of_revision(data: Dict[str, Any], rev_id: int) -> balance.Setup:
    setup = setup_of(data)
    rev = next(r for r in data["revisions"] if r["id"] == rev_id)
    for c in setup.circuits:
        if c.name in rev["flows"]:
            c.flow_lpm = float(rev["flows"][c.name])
        c.fully_open = c.name in rev.get("fully_open", [])
    return setup


def room_model_summary(summary: Dict[str, Any], setup: balance.Setup, rev: Dict[str, Any]) -> Dict[str, Any]:
    """0.87.0, option ``balance_room_source = room_model``: the rooms' temperatures from the room
    models' daily means (fireplace and sun removed) since the revision settled, instead of the
    nights.  Needs ``MIN_NIGHTS`` whole days for every regulated room; else the nights stay."""
    if str(getattr(config, "BALANCE_ROOM_SOURCE", "nights") or "nights") != "room_model" or not summary.get("rooms"):
        return summary
    from . import rooms
    try:
        temps = rooms.balance_temps(since=rev.get("settle_until") or rev.get("since"))
    except Exception as exc:  # noqa: BLE001 – the nights stay the input
        LOGGER.warning("Room model temperatures for the balancing failed: %s", exc)
        return summary
    reg = [r.name for r in setup.rooms if r.role == "regulate" and r.name in summary["rooms"]]
    short = [r for r in reg if (temps.get(r) or {}).get("days", 0) < MIN_NIGHTS]
    if not temps or short:
        out = dict(summary)
        out["room_source_note"] = "too_few_days"
        return out
    return balance.with_room_temps(summary, setup, temps)


def refresh_recommendation(data: Dict[str, Any], now: Optional[datetime] = None) -> Optional[Dict[str, Any]]:
    """Summary of the current revision and, with enough nights, a recommendation."""
    now = now or datetime.now(timezone.utc)
    rev = current_revision(data)
    setup = setup_with_revision(data)
    if rev is None or setup is None:
        return None
    nights = nights_of(data, rev["id"])
    valid = [n for n in nights if n.get("valid")]
    target = float(np.median([n["target"] for n in valid])) if valid else 22.0
    summary = balance.summarize(nights, setup, target)
    summary = room_model_summary(summary, setup, rev)
    data["summary"] = {k: v for k, v in summary.items()}
    data["summary"]["revision"] = rev["id"]
    if len(valid) < MIN_NIGHTS:
        if (data.get("recommendation") or {}).get("revision") == rev["id"]:
            data["recommendation"] = None             # 0.49.0: nights were locked – no stale advice
        return None
    rec = balance.recommend(setup, summary, coupling=coupling(data), goal=str(data.get("goal") or balance.DEFAULT_GOAL),
                            pressure=learn_pressure(data))
    rec.update(revision=rev["id"], created=now.isoformat(), nights=len(valid),
               balanced=bool(summary["spread"] <= BALANCED_K or
                             all(c["delta"] == 0 for c in rec["circuits"])))
    data["recommendation"] = rec
    return rec


# ---------------------------------------------------------------------------
# Export for an external analysis (0.49.0)
# ---------------------------------------------------------------------------
def _csv(rows: List[Dict[str, Any]]) -> str:
    return pd.DataFrame(rows).to_csv(index=False) if rows else ""


def export_tables(data: Dict[str, Any]) -> Dict[str, str]:
    """Everything the page shows and the analysis uses, as CSV / JSON texts (file name -> text):
    the setup, the revisions, one row per night (and per night × room / circuit, the values the
    summary averages), the locked nights, the summary and the recommendation."""
    ex = data.get("excluded_nights") or {}
    out: Dict[str, str] = {"balance.json": json.dumps(data, indent=1, ensure_ascii=False, default=_default)}
    setup = setup_of(data)
    if setup is not None:
        out["setup_rooms.csv"] = _csv([dict(r.__dict__) for r in setup.rooms])
        out["setup_circuits.csv"] = _csv([dict(c.__dict__) for c in setup.circuits])
        out["setup_distributors.csv"] = _csv([dict(d.__dict__) for d in setup.distributors])
    out["pressure_samples.csv"] = _csv([dict(distributor=d, eps=v.get("eps"), **s)
                                        for d, v in (data.get("pressure") or {}).items() for s in v.get("samples") or []])
    out["revisions.csv"] = _csv([{"revision": r["id"], "since": r.get("since"), "settle_until": r.get("settle_until"),
                                  "note": r.get("note", ""), "circuit": c, "flow_lpm": q,
                                  "fully_open": c in (r.get("fully_open") or []),
                                  "adjusted": (c in r["adjusted"]) if r.get("adjusted") is not None else None,
                                  "all_read": r.get("all_read")}
                                 for r in data.get("revisions", []) for c, q in sorted(r["flows"].items())])
    nights, rooms, circuits = [], [], []
    for key, n in sorted((data.get("nights") or {}).items()):
        base = {"night": key, "revision": n.get("revision")}
        nights.append(dict(base, valid=n.get("valid"), reason=n.get("reason", ""), excluded=key in ex,
                           excluded_note=ex.get(key, ""), target=n.get("target"), coverage=n.get("coverage"),
                           supply=n.get("supply"), outdoor=n.get("outdoor"), mean_slope=n.get("mean_slope"),
                           heat_sum_w=n.get("heat_sum_w"), energy_ratio=n.get("energy_ratio"),
                           **{f"run_{k}": (n.get("run") or {}).get(k) for k in ("mode", "cycles", "heating", "valve")}))
        for r, v in (n.get("rooms") or {}).items():
            rooms.append(dict(base, room=r, **v))
        for c, v in (n.get("circuits") or {}).items():
            circuits.append(dict(base, circuit=c, **v))
    out["nights.csv"] = _csv(nights)
    out["nights_rooms.csv"] = _csv(rooms)
    out["nights_circuits.csv"] = _csv(circuits)
    summ = data.get("summary") or {}
    out["summary_rooms.csv"] = _csv([dict(room=k, **v) for k, v in (summ.get("rooms") or {}).items()])
    out["summary_circuits.csv"] = _csv([dict(circuit=k, **v) for k, v in (summ.get("circuits") or {}).items()])
    rec = data.get("recommendation") or {}
    if rec:
        out["recommendation_circuits.csv"] = _csv(rec.get("circuits") or [])
        out["recommendation_rooms.csv"] = _csv([dict(room=k, **v) for k, v in (rec.get("rooms") or {}).items()])
    from . import balance_compare
    try:
        comps = balance_compare.comparisons(data)
    except Exception:                                                # noqa: BLE001 – the rest of the export stays
        LOGGER.warning("Export without the before/after comparison", exc_info=True)
        comps = []
    if comps:
        out["compare.json"] = json.dumps(comps, indent=1, ensure_ascii=False, default=_default)
        for part in ("rooms", "circuits"):
            out[f"compare_{part}.csv"] = _csv([dict(revision=c["revision"], base=c["base"], **x) for c in comps for x in c[part]])
    out = {k: v for k, v in out.items() if v}
    out["README.txt"] = EXPORT_README
    return out


EXPORT_README = """FloorTwin – hydraulic balancing export (page Heizkreise)

balance.json            the whole store: setup, revisions (valve states), night records, locked nights,
                        goal, summary and recommendation
setup_*.csv             rooms (sensor, role, area, target offset, weight), circuits (room, distributor,
                        return sensor, length, flow l/min, fully open, min/max), distributors (supply sensor)
pressure_samples.csv    (once learned) per distributor and new state: relative change of the total flow and of
                        the untouched circuits; eps = learned share (opening elsewhere gives these less)
revisions.csv           flow per circuit and revision (valve state since ...; nights during settle_until
                        do not count)
nights.csv              one row per evaluated night: valid / reason, excluded (locked by you) with note,
                        target, share of quiet values, mean supply, outdoor, heat of all circuits, energy
                        ratio (circuits / heat pump); run_* from the cycle log: who heated (storage = storage
                        plan, C = controller C, mixed), cycles, share of heating cycles, return valve open
compare_*.csv           every valve state against the one before it: per room the deviation from the mean before,
                        expected change (exp, range exp_lo to exp_hi), measured change k at equal weather with its
                        standard error se, scatter of one night sd; per circuit the return ratio phi =
                        (return - room) / (supply - room), its change d and the flow it implies; compare.json: all of it
nights_rooms.csv        per night and room: temp (mean of the last hour of the window – the value used),
                        temp_mean, slope (K/h), slope_rel (vs the mean of the regulated rooms), slope_rel_last
                        (last 2 h), trend, weight (1 / 0.5 / 0.25 by drift), heat_w
nights_circuits.csv     per night and circuit: heat_w = 69.77 W/(l/min·K) · flow · (supply − return), return
summary_*.csv           weighted means over the valid, not locked nights of the current revision; bias =
                        temp − target, bias_rel = bias − mean bias of the regulated rooms
recommendation_*.csv    per circuit now / new (half step, 0.05 l/min) / optimum; per room now / predicted
raw/<night>.csv         (only with "mit Rohdaten") the 5-min history of the night as the analysis reads it:
                        window column = the night window, the 3 h before it are only used for the fireplace
"""


def raw_nights(ha: Any, data: Dict[str, Any], days: Optional[List[str]] = None,
               tz: Optional[str] = None) -> Dict[str, pd.DataFrame]:
    """The 5-min frames of the stored nights from the HA history (what :func:`evaluate_nights` read)."""
    out: Dict[str, pd.DataFrame] = {}
    for key in sorted(days or (data.get("nights") or {}).keys()):
        n = (data.get("nights") or {}).get(key) or {}
        rev = n.get("revision")
        setup = setup_of_revision(data, rev) if rev else setup_of(data)
        if setup is None:
            continue
        try:
            f = night_frame(ha, setup, datetime.strptime(key, "%Y-%m-%d"), tz)
        except Exception:
            LOGGER.warning("Raw night %s for the export failed", key, exc_info=True)
            continue
        if f is not None and len(f):
            out[key] = f
    return out


def learn_pressure(data: Dict[str, Any]) -> Dict[str, float]:
    """Pressure coupling per distributor from the readings (0.50.0).

    Between two states the owner turned some valves (``adjusted``) and read every meter again
    (``all_read``); the circuits he did not touch changed only because the pressure changed.  Per
    distributor: x = relative change of the total flow, r = relative change of the sum of its
    untouched circuits; eps = Σ w·r·x / (Σ w·x² + prior), clipped to [−1, 0] (0 = independent
    circuits, the assumption before 0.50.0).  Stored in ``data["pressure"]`` with the samples."""
    setup = setup_of(data)
    revs = data.get("revisions") or []
    if setup is None:
        return {}
    dist_of = {c.name: c.distributor for c in setup.circuits}
    samples: Dict[str, List[Dict[str, Any]]] = {d.name: [] for d in setup.distributors}
    for a, b in zip(revs, revs[1:]):
        if b.get("adjusted") is None or not b.get("all_read"):
            continue
        common = [c for c in b["flows"] if c in a["flows"]]
        qa = sum(float(a["flows"][c]) for c in common)
        qb = sum(float(b["flows"][c]) for c in common)
        if qa <= 0:
            continue
        x = qb / qa - 1.0
        if abs(x) < PRESSURE_MIN_REL:
            continue
        adj = set(b["adjusted"])
        for d in samples:
            un = [c for c in common if dist_of.get(c) == d and c not in adj and float(a["flows"][c]) > 0]
            sa = sum(float(a["flows"][c]) for c in un)
            if not un or sa < PRESSURE_MIN_LPM:
                continue
            sb = sum(float(b["flows"][c]) for c in un)
            samples[d].append({"revision": b["id"], "total_rel": round(x, 4), "untouched_rel": round(sb / sa - 1.0, 4),
                               "untouched_lpm": round(sa, 2), "circuits": len(un)})
    out, store = {}, {}
    for d, ss in samples.items():
        w = [min(1.0, s["untouched_lpm"] / 1.0) for s in ss]
        num = sum(wi * s["untouched_rel"] * s["total_rel"] for wi, s in zip(w, ss))
        den = sum(wi * s["total_rel"] ** 2 for wi, s in zip(w, ss)) + PRESSURE_PRIOR
        eps = float(np.clip(num / den, -1.0, 0.0)) if ss else 0.0
        out[d] = round(eps, 3)
        store[d] = {"eps": out[d], "samples": ss}
    data["pressure"] = store
    return out


def coupling(data: Dict[str, Any]) -> float:
    """Room coupling g [W/m²K]; learned from earlier revisions once available (phase 4)."""
    return float(data.get("coupling") or 3.0)


def run(ha: Any, now: Optional[datetime] = None, redo: bool = False) -> Dict[str, Any]:
    now = now or datetime.now(timezone.utc)
    data = load()
    edits = _edits(data)
    setup = setup_of(data)
    if setup is None or setup.validate():
        return {"status": "skipped", "reason": "setup missing or invalid"}
    fallback = float(ha.get_state(config.TARGET_INDOOR_TEMP_ENTITY, ha.get_all_states()) or 22.0) \
        if config.TARGET_INDOOR_TEMP_ENTITY else 22.0
    from . import balance_import
    ha = balance_import.wrap(ha)
    n = evaluate_nights(ha, data, now, fallback, redo=redo)
    imp = evaluate_imported(ha, data, now, fallback, balance_import.coverage())
    from . import balance_compare
    try:
        balance_compare.annotate(data)                               # 0.128.0: who heated in each night
    except Exception:                                                # noqa: BLE001 – the nights themselves are fine
        LOGGER.warning("Night records without the controller that heated", exc_info=True)
    try:
        rec = refresh_recommendation(data, now)
    except Exception:                                                # noqa: BLE001 – else it started again in every cycle
        LOGGER.warning("Hydraulic balancing: no recommendation", exc_info=True)
        rec = data["recommendation"] = None
    data["last_run"] = now.isoformat()
    data["import_left"] = imp["left"]
    with editing():
        if _edits(load()) != edits:                                  # 0.133.1: a new reading during the run was lost
            request_run()
            return {"status": "edited", "reason": "changed on the page meanwhile, runs again"}
        save(data)
    return {"status": "ok", "nights": n, "imported": imp["done"], "import_left": imp["left"],
            "recommendation": bool(rec)}


_THREAD: Optional[threading.Thread] = None


def maybe_start(ha: Any, now_local: datetime) -> bool:
    """Called every cycle: :func:`maybe_run` in the background (0.133.1).  Up to 8 nights of history and the
    recommendation take a minute and more on a small computer, and the control waited for them."""
    global _THREAD
    if (_THREAD is not None and _THREAD.is_alive()) or not due(now_local):
        return False

    def work() -> None:
        try:
            maybe_run(ha, now_local)
        except Exception:                                            # noqa: BLE001 – logged, never fatal
            LOGGER.warning("Hydraulic balancing evaluation failed", exc_info=True)

    _THREAD = threading.Thread(target=work, name="floortwin-balance", daemon=True)
    _THREAD.start()
    return True


def maybe_run(ha: Any, now_local: datetime) -> Optional[Dict[str, Any]]:
    """Once a day after the night window, or when the flag file exists."""
    if not due(now_local):
        return None
    forced = os.path.exists(flag_path())
    if forced:
        try:
            os.remove(flag_path())
        except OSError:
            pass
    res = run(ha, now_local.astimezone(timezone.utc), redo=forced)
    LOGGER.info("Hydraulic balancing: %s", res)
    return res


def due(now_local: datetime) -> bool:
    """A run is wanted now."""
    forced = os.path.exists(flag_path())
    data = load()
    setup = setup_of(data)
    if setup is None or setup.validate():
        if forced:
            os.remove(flag_path())
        return False
    if forced or data.get("import_left"):          # 0.52.0: imported nights left from the last run
        return True
    night = setup.night(pd.Timestamp(now_local).normalize())
    last = data.get("last_run")
    due_at = (night[1] + pd.Timedelta(minutes=15)).to_pydatetime()
    last_dt = datetime.fromisoformat(last) if last else None
    # 0.61.1: due once the night is over and no run happened since then.  Before, any run earlier
    # the same day counted ("ran today"): a run at 06:10 – the night not over yet – blocked the one
    # at 06:15 and the night was read a day late (owner 2026-12-10).
    wanted = now_local >= due_at and (last_dt is None or not due_at <= last_dt <= now_local + timedelta(hours=1))
    if not wanted and now_local >= due_at and last_dt is not None and now_local - last_dt >= RETRY_MISSING:
        # today's night still missing (history not there yet, restart …): try again, at most hourly
        wanted = (now_local.date().isoformat() not in (data.get("nights") or {})
                  and revision_for(data, night[0].to_pydatetime()) is not None)
    return wanted
