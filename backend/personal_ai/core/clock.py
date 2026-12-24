"""Local time.

Times are stored in UTC (ISO 8601 with ``Z``) and interpreted in the Mac's own
time zone, found by name (e.g. ``Pacific/Auckland``) so that daylight-saving
changes are handled when reminders repeat. ``PAI_TZ`` overrides it (tests).
"""

from __future__ import annotations

import os
from datetime import datetime, timezone, tzinfo
from functools import lru_cache
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError


@lru_cache(maxsize=4)
def _zone(name: str | None) -> tzinfo:
    if name:
        try:
            return ZoneInfo(name)
        except (ZoneInfoNotFoundError, ValueError):
            pass
    try:
        target = os.path.realpath("/etc/localtime")
        if "zoneinfo/" in target:
            return ZoneInfo(target.split("zoneinfo/", 1)[1])
    except (ZoneInfoNotFoundError, ValueError, OSError):
        pass
    return datetime.now().astimezone().tzinfo or timezone.utc


def local_tz() -> tzinfo:
    return _zone(os.environ.get("PAI_TZ"))


def tz_name() -> str:
    tz = local_tz()
    return getattr(tz, "key", None) or str(tz)


def now() -> datetime:
    """Current local time (aware)."""
    return datetime.now(local_tz())


def to_utc_iso(dt: datetime) -> str:
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=local_tz())
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z"


def parse_iso(value: str) -> datetime:
    """An ISO timestamp from the database or the API, as local time."""
    dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=local_tz())
    return dt.astimezone(local_tz())


def utc_now_iso() -> str:
    return to_utc_iso(datetime.now(timezone.utc))

