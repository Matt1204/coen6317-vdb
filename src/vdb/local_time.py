"""Folder timestamps in Montreal local time: month, day, hour, minute."""

from datetime import datetime
from zoneinfo import ZoneInfo

MONTREAL = ZoneInfo("America/Toronto")
MONTHS = ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")


def montreal_stamp(when: datetime) -> str:
    local = when.astimezone(MONTREAL)
    return f"{MONTHS[local.month - 1]}-{local.day:02d}_{local.hour:02d}-{local.minute:02d}"
