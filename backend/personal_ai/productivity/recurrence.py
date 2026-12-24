"""Repeating tasks: the next occurrence of an RRULE, in local time (DST-safe)."""

from __future__ import annotations

import re
from datetime import date, datetime, time, timedelta

from dateutil.rrule import rrulestr

from ..core import clock

ALLOWED = re.compile(r"^FREQ=(DAILY|WEEKLY|MONTHLY|YEARLY)(;INTERVAL=\d{1,3})?(;BYDAY=(MO|TU|WE|TH|FR|SA|SU)"
                     r"(,(MO|TU|WE|TH|FR|SA|SU))*)?(;BYMONTHDAY=([1-9]|[12]\d|3[01]))?$")


def valid(rule: str | None) -> bool:
    return rule is None or bool(ALLOWED.match(rule))


def first(rule: str, today: date, at: time | None, now: datetime) -> date:
    """The first date the rule falls on, from today (today counts if the time is still ahead)."""
    tz = clock.local_tz()
    start = datetime.combine(today, at or time(0), tzinfo=tz)
    r = rrulestr(rule, dtstart=start)
    after = now if at is not None else datetime.combine(today, time(0), tzinfo=tz)
    nxt = r.after(after, inc=at is None)
    return (nxt or start).date()


def following(rule: str, due: date, at: time | None, now: datetime) -> date:
    """The occurrence after ``due``; if that has already passed, the next one still to come.

    Completing an overdue "every day" task therefore schedules it for today or
    tomorrow, not for a day that is already over.
    """
    tz = clock.local_tz()
    start = datetime.combine(due, at or time(0), tzinfo=tz)
    r = rrulestr(rule, dtstart=start)
    nxt = r.after(start)
    if nxt is None:
        return due + timedelta(days=1)
    floor = now if at is not None else datetime.combine(now.date(), time(0), tzinfo=tz)
    if nxt < floor:
        later = r.after(floor, inc=at is None)
        nxt = later or nxt
    return nxt.date()


_DAY_NAMES = {"MO": "Monday", "TU": "Tuesday", "WE": "Wednesday", "TH": "Thursday", "FR": "Friday",
              "SA": "Saturday", "SU": "Sunday"}


def describe(rule: str | None) -> str | None:
    """'FREQ=WEEKLY;INTERVAL=2;BYDAY=MO' -> 'every 2 weeks on Monday'."""
    if not rule:
        return None
    parts = dict(p.split("=", 1) for p in rule.split(";") if "=" in p)
    n = int(parts.get("INTERVAL", "1"))
    unit = {"DAILY": "day", "WEEKLY": "week", "MONTHLY": "month", "YEARLY": "year"}.get(parts.get("FREQ", ""), "time")
    days = parts.get("BYDAY")
    if days == "MO,TU,WE,TH,FR" and n == 1:
        return "every weekday"
    if days == "SA,SU" and n == 1:
        return "every weekend"
    base = f"every {unit}" if n == 1 else f"every {n} {unit}s"
    if days:
        names = [_DAY_NAMES[d] for d in days.split(",")]
        joined = names[0] if len(names) == 1 else ", ".join(names[:-1]) + " and " + names[-1]
        base = f"every {joined}" if n == 1 else f"{base} on {joined}"
    if parts.get("BYMONTHDAY"):
        d = int(parts["BYMONTHDAY"])
        suffix = "th" if 10 <= d % 100 <= 20 else {1: "st", 2: "nd", 3: "rd"}.get(d % 10, "th")
        base += f" on the {d}{suffix}"
    return base
