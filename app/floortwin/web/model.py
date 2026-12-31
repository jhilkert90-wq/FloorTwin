"""Views for the "Modell & Fit" page of the web dashboard (0.66.0).

The nightly fit (status, parameter sets, run history), the fit window comparison and the log
evaluation, as plain dicts.  The same texts and numbers as the old pages (``report.fit_headline``,
``param_table``, ``describe_changes``, ``history_table``, ``explain_floortwin``), with pandas kept
on the server.  The export ZIP is built by ``export.build_zip``; the server serves it on the
ingress port only (it holds the options).
"""

from __future__ import annotations

import math
import os
import threading
import time
from typing import Any, Dict, List, Optional

import pandas as pd

from .. import config, i18n
from .. import fit as tf
from .. import report as rep
from .data import _f, log_path
from ..i18n import num, t

EVAL_TTL_S = 300.0            # the evaluation reads the whole log: cache it per range
EVAL_DAYS = (1, 3, 7, 14, 0)  # 0 = the whole log
_EVAL_CACHE: Dict[int, Any] = {}
_EVAL_LOCK = threading.Lock()


def _clean(v: Any) -> Any:
    """JSON-safe: NaN/inf → None, numpy scalars → Python."""
    if isinstance(v, dict):
        return {str(k): _clean(x) for k, x in v.items()}
    if isinstance(v, (list, tuple)):
        return [_clean(x) for x in v]
    if hasattr(v, "item") and not isinstance(v, (str, bytes)):
        try:
            v = v.item()
        except (ValueError, AttributeError):
            pass
    if isinstance(v, float) and not math.isfinite(v):
        return None
    if v is pd.NaT:
        return None
    return v


def _records(df: pd.DataFrame) -> Dict[str, Any]:
    if df is None or df.empty:
        return {"columns": [], "rows": []}
    return {"columns": [str(c) for c in df.columns],
            "rows": [_clean(list(r)) for r in df.astype(object).where(df.notna(), None).itertuples(index=False)]}


def config_params() -> Dict[str, float]:
    return {k: float(getattr(config, f"TWO_NODE_{k.upper()}")) for k in rep.PARAM_INFO
            if hasattr(config, f"TWO_NODE_{k.upper()}")}


def auto_params() -> Optional[Dict[str, float]]:
    return tf.auto_info().get("params")


def _meta_flag(name: str) -> bool:
    return bool((tf._read_json(os.path.join(tf.data_dir(), tf.META_FILE)) or {}).get(name))


def compare_view() -> Dict[str, Any]:
    """The 60-days-against-all comparison (``fit_compare.json``) and the current choice."""
    cmp = tf.load_compare()
    short_days = int(config.TWO_NODE_FIT_WINDOW_DAYS)
    uses = bool(config.TWO_NODE_FIT_USE_IMPORT)
    from .. import history_overlay
    imported = "house" not in history_overlay.separated()          # 0.108.0: without the import there is no choice
    out: Dict[str, Any] = {"available": imported and (bool(cmp) or tf.import_start() is not None),
                           "short_days": short_days, "uses_long": uses,
                           "current_label": t("ganzer Zeitraum") if uses else t("{n} Tage", n=short_days),
                           "status": (cmp or {}).get("status"), "reason": (cmp or {}).get("reason"),
                           "rows": [], "better": None}
    if not cmp or cmp.get("status") != "ok":
        return out
    names = {"short": t("{n} Tage", n=short_days), "long": t("ganzer Zeitraum")}
    for key in ("short", "long"):
        v = (cmp.get("variants") or {}).get(key) or {}
        out["rows"].append({"key": key, "name": names[key], "days": v.get("days"), "n_train": v.get("n_train"),
                            "at_min": _f(v.get("at_min"), 1), "at_max": _f(v.get("at_max"), 1),
                            "mae_new": _f(v.get("mae_new"), 3), "mae_cold": _f(v.get("mae_cold"), 3),
                            "duration_s": _f(v.get("duration_s"), 0), "note": v.get("reason") or ""})
    cur = cmp.get("current") or {}
    out["rows"].append({"key": "current", "name": t("aktueller Satz"), "mae_new": _f(cur.get("mae_new"), 3),
                        "mae_cold": _f(cur.get("mae_cold"), 3)})
    out["cold_days"] = list(cmp.get("cold_days") or [])
    out["cold_at"] = _f(cmp.get("cold_at"), 1)
    out["ts"] = str(cmp.get("ts") or "")[:16].replace("T", " ")
    better = cmp.get("better")
    out["better"] = better
    out["better_label"] = names.get(better) if better else None
    return out


def pv_shift_view() -> Optional[Dict[str, Any]]:
    """0.80.0: the PV forecast's time shift, one sentence for the fit page."""
    from .. import pvshift
    st, fixed = pvshift.state(), pvshift.fixed_min()
    if fixed is not None:
        return {"text": t("PV-Prognose fest um {m} min verschoben (Option).", m=f"{fixed:+.0f}")}
    if not st.get("day"):
        return None
    if st.get("reason") == "learned":
        return {"text": t("PV-Prognose um {m} min verschoben: Fehler {a} statt {b} W über {d} Tage.",
                          m=f"{float(st['lag_min']):+.0f}", a=num(st.get("mae_w"), 0), b=num(st.get("mae0_w"), 0),
                          d=st.get("days"))}
    if st.get("reason") == "no_clear_gain":
        return {"text": t("PV-Prognose passt zeitlich, keine Verschiebung (Fehler {a} W).", a=num(st.get("mae0_w"), 0))}
    return {"text": t("PV-Prognose: noch zu wenig Daten für die Zeitverschiebung.")}


def pv_profile_view() -> Optional[Dict[str, Any]]:
    """0.96.0: the learned PV forecast factor per clock hour, one sentence for the fit page."""
    from .. import pvprofile
    if not pvprofile.enabled():
        return {"text": t("PV-Prognose wird nicht je Stunde korrigiert (Option aus).")}
    st = pvprofile.state()
    if not st.get("day"):
        return None
    if st.get("reason") != "learned":
        if st.get("reason") == "fits":
            return {"text": t("PV-Prognose passt in allen Stunden, keine Korrektur.")}
        return {"text": t("PV-Prognose: noch zu wenig Daten für die Korrektur je Stunde.")}
    items = [t("{h} Uhr ×{f}", h=h, f=num(f, 2)) for h, f in enumerate(pvprofile.factors()) if abs(f - 1.0) >= 0.1]
    if not items:
        return {"text": t("PV-Prognose passt in allen Stunden, keine Korrektur.")}
    return {"text": t("PV-Prognose je Stunde korrigiert ({d} Tage): {items}.", d=st.get("days"), items=" · ".join(items))}


def missing_heat_view() -> Optional[Dict[str, Any]]:
    """0.97.0: heat the model lacks, one sentence for the fit page; ``used`` (0.121.0): the plan counts it."""
    from .. import missingheat
    st = missingheat.state()
    if not st.get("day"):
        return None
    if st.get("kw") is None:
        return {"text": t("Dem Modell fehlende Wärme: noch zu wenig Daten ({h} h von {m} h).",
                          h=num(st.get("hours"), 0), m=num(missingheat.MIN_HOURS, 0))}
    text = t("Dem Modell fehlende Wärme, Mittel der letzten {d} Tage: {kw} kW.",
             d=missingheat.LEARN_DAYS, kw=("+" if st["kw"] > 0 else "") + num(st["kw"], 2))
    leads = (st.get("eval") or {}).get("leads") or {}
    better = st.get("better")
    if better is None or not (leads.get("12") and leads.get("24")):
        text += " " + t("Ob die Vorhersage damit genauer wäre, zeigt sich nach {n} Tagen.", n=missingheat.MIN_EVAL_DAYS)
    else:
        text += " " + t("Raumfehler 12 / 24 h voraus: {a} / {b} K, mit dieser Korrektur {c} / {d} K.",
                        a=num(leads["12"]["mae"], 2), b=num(leads["24"]["mae"], 2),
                        c=num(leads["12"]["mae_corr"], 2), d=num(leads["24"]["mae_corr"], 2)) + " " + (
            t("Die Vorhersage wäre damit genauer.") if better
            else t("Im Mittel genauer, aber der Raum wäre öfter deutlich kälter als erwartet.")
            if all(leads[h]["mae_corr"] < leads[h]["mae"] for h in ("12", "24"))
            else t("Das wäre nicht zuverlässig besser."))
    return {"text": text, "used": missingheat.in_plan() is not None}


def fit_view() -> Dict[str, Any]:
    status = tf.status()
    level, text = rep.fit_headline(status)
    last = tf._read_json(os.path.join(tf.data_dir(), tf.LAST_RUN_FILE))
    nxt = rep.next_run(config.TWO_NODE_FIT_TIME, last)
    days = None
    if status and status.get("store_from") and status.get("store_to"):
        days = _f((pd.Timestamp(status["store_to"]) - pd.Timestamp(status["store_from"])).total_seconds() / 86400, 0)
    auto = auto_params()
    source = config.TWO_NODE_PARAMS_SOURCE if auto else "config"
    fitres = (status or {}).get("fit") or {}
    params = None
    if fitres:
        params = _records(rep.param_table({t("fest (Optionen)"): config_params(), t("gefittet"): auto,
                                           t("Vorschlag letzter Lauf"): fitres.get("params_raw")}))
    history = rep.history_table(os.path.join(tf.data_dir(), tf.HISTORY_FILE))
    return _clean({
        "level": level, "text": text, "data_days": days,
        "enabled": bool(config.TWO_NODE_FIT_ENABLED),
        "next_run": nxt.strftime("%d.%m. %H:%M" if i18n.current() == "de" else "%m-%d %H:%M") if config.TWO_NODE_FIT_ENABLED else None,
        "uses_fitted": source == "auto", "has_fitted": bool(auto),
        "requested": os.path.exists(tf.flag_file()),
        "compare_requested": _meta_flag("compare_requested"),
        "params": params,
        "changes": rep.describe_changes(fitres.get("params_current"), fitres.get("params_new")),
        "history": _records(history),
        "compare": compare_view(),
        "pv_shift": pv_shift_view(),
        "pv_profile": pv_profile_view(),
        "missing_heat": missing_heat_view(),
    })


def clamp_days(days: Any) -> int:
    try:
        d = int(float(days))
    except (TypeError, ValueError, OverflowError):
        return 7
    return d if d in EVAL_DAYS else 7


def evaluation(days: Any = 7, now: Optional[float] = None) -> Dict[str, Any]:
    """The log evaluation of the old page (``explain_floortwin`` + ``accuracy_table``), cached 5 min."""
    d = clamp_days(days)
    now = time.time() if now is None else now
    ck = (i18n.current(), d)                             # 0.78.0: one cache per language
    with _EVAL_LOCK:
        hit = _EVAL_CACHE.get(ck)
        if hit and 0.0 <= now - hit[0] < EVAL_TTL_S:
            return hit[1]
    path = log_path()
    if not (os.path.exists(path) or os.path.exists(path + ".1")):
        out: Dict[str, Any] = {"available": False, "days": d, "lines": [], "table": _records(pd.DataFrame())}
    else:
        since = None if d == 0 else pd.Timestamp.now(tz="UTC") - pd.Timedelta(days=d)
        res, cyc = rep.load_log(path, since, None)
        summary = rep.summarize_floortwin(res, cyc)
        out = {"available": True, "days": d, "lines": rep.explain_floortwin(summary),
               "table": _records(rep.accuracy_table(summary)),
               "computed": time.strftime("%H:%M", time.localtime(now))}
    out = _clean(out)
    with _EVAL_LOCK:
        _EVAL_CACHE[ck] = (now, out)
    return out


def clear_cache() -> None:
    with _EVAL_LOCK:
        _EVAL_CACHE.clear()


def window_option(long: bool) -> Dict[str, Any]:
    from .. import supervisor
    ok, msg = supervisor.save_options({"two_node_fit_use_import": bool(long)})
    return {"ok": bool(ok), "message": msg}


def request_fit() -> Dict[str, Any]:
    from datetime import datetime, timezone
    try:
        os.makedirs(os.path.dirname(tf.flag_file()), exist_ok=True)
        with open(tf.flag_file(), "w", encoding="utf-8") as fh:
            fh.write(datetime.now(timezone.utc).isoformat())
    except OSError as exc:
        return {"ok": False, "message": t("Konnte den Fit nicht anfordern: {exc}", exc=exc)}
    return {"ok": True, "message": t("Fit angefordert – startet im nächsten Zyklus.")}


def request_compare() -> Dict[str, Any]:
    try:
        tf.request_compare()
    except OSError as exc:
        return {"ok": False, "message": t("Konnte den Vergleich nicht anfordern: {exc}", exc=exc)}
    return {"ok": True, "message": t("Vergleich angefordert – läuft mit dem nächsten Fit (startet im nächsten Zyklus).")}


def rows_of(table: Dict[str, Any]) -> List[Dict[str, Any]]:
    """Helper for tests: records as dicts."""
    return [dict(zip(table["columns"], r)) for r in table["rows"]]
