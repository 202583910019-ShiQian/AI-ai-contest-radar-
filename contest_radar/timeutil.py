from __future__ import annotations

import re
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

UTC = timezone.utc
# Platforms use dates like 2099-12-31 / 9999-12-31 to mean "no end date".
FAR_YEAR = 2090
MONTHS = {m: i for i, m in enumerate(
    ["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"], start=1)}


def now_utc() -> datetime:
    return datetime.now(UTC)


def _year(s: str) -> int | None:
    m = re.match(r"\s*(\d{4})", s)
    return int(m.group(1)) if m else None


def parse_iso(value) -> datetime | None:
    if not value:
        return None
    s = str(value).strip()
    year = _year(s)
    if year is None or year >= FAR_YEAR:
        return None
    try:
        dt = datetime.fromisoformat(s.replace("Z", "+00:00"))
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=UTC)
    return dt.astimezone(UTC)


def parse_local(value, tz: str = "Asia/Shanghai", end_of_day: bool = True) -> datetime | None:
    """Parse naive 'YYYY-MM-DD[ HH:MM[:SS]]' in the given zone; date-only means end of that day."""
    if not value:
        return None
    s = str(value).strip()
    year = _year(s)
    if year is None or year >= FAR_YEAR or year < 2000:
        return None
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M", "%Y-%m-%d"):
        try:
            dt = datetime.strptime(s, fmt)
        except ValueError:
            continue
        if fmt == "%Y-%m-%d" and end_of_day:
            dt = dt.replace(hour=23, minute=59, second=59)
        return dt.replace(tzinfo=ZoneInfo(tz)).astimezone(UTC)
    return None


def parse_en_date(value, end_of_day: bool = True) -> datetime | None:
    """Parse 'Jan 19, 2026' without depending on the process locale."""
    m = re.match(r"\s*([A-Za-z]{3})[a-z]*\.?\s+(\d{1,2}),\s*(\d{4})", str(value or ""))
    if not m or m.group(1).lower() not in MONTHS:
        return None
    year = int(m.group(3))
    if year >= FAR_YEAR:
        return None
    h, mi, se = (23, 59, 59) if end_of_day else (0, 0, 0)
    return datetime(year, MONTHS[m.group(1).lower()], int(m.group(2)), h, mi, se, tzinfo=UTC)


def to_iso(dt: datetime | None) -> str | None:
    return dt.astimezone(UTC).isoformat() if dt else None


def fmt_local(dt: datetime, tz: str, with_time: bool = True) -> str:
    local = dt.astimezone(ZoneInfo(tz))
    return local.strftime("%Y-%m-%d %H:%M" if with_time else "%Y-%m-%d")
