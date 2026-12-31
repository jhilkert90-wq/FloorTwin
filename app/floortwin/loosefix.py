"""One-time correction of what was learned while the heat pump ignored the limit (0.119.0, owner's wish).

Runs once with the calm control (``hp_freq_limit_window``), at the first cycle that finds the cycle log:

* the comparisons of the compressor profile are taken from the log again, without those above the limit; from
  them the cells of :mod:`floortwin.heatcorr` and the error left are built anew, and the correction per 2 K is
  moved by what the dropped comparisons had added;
* the recorded heating windows get their mean frequency without these minutes; a window with many of them no
  longer teaches length and heat factor.

Measured values, heat accounts and the cycle log stay as they are.  The state before is kept in
``freqlimit_before_0119.json``.
"""

from __future__ import annotations

import copy
import json
import logging
import os
from bisect import bisect_right
from datetime import datetime
from typing import Any, Dict, List, Optional

import numpy as np

from . import config, freqctl, freqlimit, heatwindow, hpprofile

LOGGER = logging.getLogger(__name__)
BACKUP_FILE = "freqlimit_before_0119.json"
KEYS = ("offset", "by_hz", "left", "log", "window")
HOLD_S = freqctl.FLOOR_CAP_SINCE_MIN * 60.0
MAX_ROW_S = 1500.0
SETTLE = {"defrost": freqctl.RECOVER_MAX_MIN, "start": freqctl.START_MIN}    # high frequencies right after are normal


def read_rows(log_path: str) -> List[Dict[str, Any]]:
    """What is needed of every cycle, oldest first: time, limit in force and since when, frequency, comparison."""
    out: List[Dict[str, Any]] = []
    for path in (log_path + ".1", log_path):
        try:
            fh = open(path, encoding="utf-8", errors="replace")
        except OSError:
            continue
        with fh:
            for line in fh:
                try:
                    r = json.loads(line)
                    f = r.get("freqlimit") or {}
                    if not f:
                        continue
                    out.append({"t": datetime.fromisoformat(str(r["ts"])).timestamp(),
                                "hz": f.get("hz") if f.get("status") == "limiting" else None, "freq": f.get("freq_now_hz"),
                                "event": f.get("last_event"), "event_min": f.get("last_event_min"),
                                "last": (f.get("learn") or {}).get("last")})
                except (AttributeError, KeyError, TypeError, ValueError):
                    continue
    out.sort(key=lambda r: r["t"])
    for prev, r in zip([None] + out[:-1], out):
        same = prev is not None and r["hz"] is not None and prev["hz"] == r["hz"] and r["t"] - prev["t"] <= MAX_ROW_S
        r["since"] = prev["since"] if same else r["t"]
    return out


def _above(rows: List[Dict[str, Any]], times: List[float], t: float, freq: Optional[float]) -> bool:
    """``freq`` at ``t`` lay above a limit that had been in force for a while."""
    i = bisect_right(times, t - 1.0) - 1                    # the limit before the cycle at t
    if i < 0 or freq is None:
        return False
    r = rows[i]
    return r["hz"] is not None and t - r["t"] <= MAX_ROW_S and t - r["since"] >= HOLD_S \
        and float(freq) > float(r["hz"]) + freqctl.LOOSE_HZ


def _comparisons(st: Dict[str, Any], rows: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    found = {}
    for e in [r["last"] for r in rows] + [e for e in st.get("log") or [] if isinstance(e, dict) and e.get("kind") == "heat"]:
        try:
            found[round(float(e["at"]))] = {"at": float(e["at"]), "f": float(e["freq_hz"]), "t": float(e["temp_c"]),
                                             "q": float(e["measured_kw"]) / float(e.get("ice_factor") or 1.0)}
        except (KeyError, TypeError, ValueError, ZeroDivisionError):
            continue
    return [found[k] for k in sorted(found)]


def _replay(st: Dict[str, Any], comps: List[Dict[str, Any]], prof: Dict[str, Any]) -> Dict[str, Any]:
    """Learn ``comps`` again, the correction per 2 K from its present value."""
    new = {"offset": dict(st.get("offset") or {}), "log": []}
    for c in comps:
        base = freqlimit.profile_heat(c["f"], c["t"], prof)
        if base is not None:
            freqlimit.learn_offset(new, c["f"], c["t"], c["q"] - base - freqlimit.offset_kw(new, c["t"], c["f"], prof),
                                   freqctl.OFFSET_WEIGHT, freqctl.OFFSET_DEADBAND_KW, prof)
    return new


def _window(start: float, end: float, mean_hz: float, minutes: float, rows: List[Dict[str, Any]],
            times: List[float]) -> Optional[tuple]:
    """(minutes above the limit, their mean frequency, mean frequency of the rest) in a window, None without any.
    The 10-minute cycles show which frequencies there were; how long follows from the window's own mean."""
    above: List[float] = []
    rest: List[float] = []
    limit = mean_hz
    for i in range(max(1, bisect_right(times, start)), bisect_right(times, end)):
        r = rows[i]
        if r["freq"] is None or (r["event"] in SETTLE and r["event_min"] is not None and float(r["event_min"]) < SETTLE[r["event"]]):
            continue
        if _above(rows, times, r["t"], r["freq"]):
            above.append(float(r["freq"]))
            limit = float(rows[i - 1]["hz"])
        else:
            rest.append(float(r["freq"]))
    if not above:
        return None
    f, g = sum(above) / len(above), sum(rest) / len(rest) if rest else limit     # no other cycle: at the limit
    m = 10.0 * len(above)
    if f > g:
        m = min(m + 10.0, max(0.0, (mean_hz - g) * minutes / (f - g)))
    return min(m, minutes), f, g


def correct(st: Dict[str, Any], rows: List[Dict[str, Any]], prof: Dict[str, Any]) -> Dict[str, int]:
    """Correct ``st`` = ``state["freqlimit"]`` in place; returns what was changed."""
    times = [r["t"] for r in rows]
    comps = _comparisons(st, rows)
    good = [c for c in comps if not _above(rows, times, c["at"], c["f"])]
    done = {"comparisons": len(comps), "dropped": len(comps) - len(good), "windows": 0}
    if done["dropped"]:
        with_all, without = _replay(st, comps, prof), _replay(st, good, prof)
        lim = freqlimit.MAX_OFFSET_KW
        for k, v in (st.get("offset") or {}).items():
            st["offset"][k] = round(float(np.clip(float(v) + without["offset"].get(k, 0.0) - with_all["offset"].get(k, 0.0), -lim, lim)), 4)
        for k in ("by_hz", "left"):
            if k in without:
                st[k] = without[k]
        keep = {round(c["at"]) for c in good}
        st["log"] = [e for e in st.get("log") or [] if not isinstance(e, dict) or e.get("kind") != "heat"
                     or e.get("at") is None or round(float(e["at"])) in keep]
    for w in heatwindow.windows(st):
        found = None if w.get("loose_min") else \
            _window(float(w["start"]), float(w["end"]), float(w["hz"]), float(w["minutes"]), rows, times)
        if found:
            w.update(loose_min=round(found[0], 1), hz=round(found[2], 1))
            w.pop("factor", None)
            done["windows"] += 1
    cur = (st.get("window") or {}).get("cur")
    if cur and float(cur["min"]) >= 1.0 and not cur.get("loose_min"):
        m = float(cur["min"])
        found = _window(float(cur["start"]), float(st["window"].get("t") or 0.0), float(cur["sf"]) / m, m, rows, times)
        if found:
            cur.update(loose_min=found[0], sf=found[2] * (m - found[0]), ctl_heat=0.0, ctl_base=0.0, ctl_min=0.0)
            done["windows"] += 1
    return done


def once(st: Dict[str, Any], log_path: str) -> Optional[Dict[str, int]]:
    """The correction, one time; nothing is changed when the state before cannot be kept."""
    if st.get("loose_fixed") is not None or not heatwindow.enabled() or not hpprofile.configured():
        return None
    rows = read_rows(log_path)
    if not rows:
        return None
    before = {k: copy.deepcopy(st[k]) for k in KEYS if k in st}
    path = os.path.join(str(config.DATA_DIR), BACKUP_FILE)
    if not os.path.exists(path):
        with open(path + ".tmp", "w", encoding="utf-8") as fh:
            json.dump(before, fh, default=float)
        os.replace(path + ".tmp", path)
    try:
        st["loose_fixed"] = correct(st, rows, hpprofile.load())
    except Exception:
        for k in KEYS:
            st.pop(k, None)
        st.update(before)
        st["loose_fixed"] = {"failed": 1}
        raise
    LOGGER.info("Learned values corrected once (minutes above the frequency limit): %s", st["loose_fixed"])
    return st["loose_fixed"]
