"""Common time range for the dashboard's time charts (0.48.0): a preset or a date / date range.

:func:`resolve` is pure (tested); :func:`pick` draws the selector and keeps the choice per chart
group in ``st.session_state``.
"""

from __future__ import annotations

from datetime import date, datetime, time, timedelta, timezone
from typing import Iterable, Optional, Sequence, Tuple, Union
from zoneinfo import ZoneInfo

TZ = "Europe/Berlin"
DATE = "Datum"
ALL = "alles"
PRESETS = {"24 h": timedelta(hours=24), "3 Tage": timedelta(days=3), "7 Tage": timedelta(days=7),
           "14 Tage": timedelta(days=14), ALL: None}
DEFAULT_CHOICES = ("24 h", "3 Tage", "7 Tage", "14 Tage", DATE)

Dates = Union[None, date, Sequence[date]]


def _fmt(d: date) -> str:
    return d.strftime("%d.%m.%Y")


def resolve(choice: str, dates: Dates = None, now: Optional[datetime] = None,
            tz: str = TZ) -> Tuple[Optional[datetime], datetime, str]:
    """(start, end, label) in UTC for a preset or the chosen date(s).

    A preset ends now (``alles``: start None).  ``Datum`` covers whole local days, 00:00 of the first
    to 24:00 of the last; one date (or a range still being picked) is that day; the end is never
    later than now, a range given backwards is turned round."""
    now = now or datetime.now(timezone.utc)
    if now.tzinfo is None:
        now = now.replace(tzinfo=timezone.utc)
    if choice != DATE:
        delta = PRESETS.get(choice, PRESETS["24 h"])
        return (None if delta is None else now - delta), now, (choice if choice in PRESETS else "24 h")
    zone = ZoneInfo(tz)
    today = now.astimezone(zone).date()
    if dates is None:
        picked = [today]
    elif isinstance(dates, date):
        picked = [dates]
    else:
        picked = [d for d in dates if d is not None] or [today]
    a, b = min(picked), max(picked)
    start = datetime.combine(a, time(0), tzinfo=zone).astimezone(timezone.utc)
    end = datetime.combine(b + timedelta(days=1), time(0), tzinfo=zone).astimezone(timezone.utc)
    end = min(end, now)
    label = _fmt(a) if a == b else f"{_fmt(a)}–{_fmt(b)}"
    return start, end, label


def pick(key: str, default: str = "24 h", choices: Iterable[str] = DEFAULT_CHOICES,
         label: str = "Zeitraum") -> Tuple[Optional[datetime], datetime, str]:
    """Draw the selector (preset buttons, a calendar for ``Datum``) and return :func:`resolve`."""
    import streamlit as st
    choices = list(choices)
    choice = st.segmented_control(label, choices, default=default if default in choices else choices[0],
                                  key=f"tr_{key}") or default
    dates = None
    if choice == DATE:
        today = datetime.now(ZoneInfo(TZ)).date()
        dates = st.date_input("Tag oder Zeitraum", value=(today - timedelta(days=1), today), max_value=today,
                              format="DD.MM.YYYY", key=f"tr_{key}_d")
    return resolve(choice, dates)


def in_range(ts, start: Optional[datetime], end: Optional[datetime]) -> bool:
    """``start <= ts <= end`` (None = open)."""
    return (start is None or ts >= start) and (end is None or ts <= end)
