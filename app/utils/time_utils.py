"""Timezone-safe UTC and fixed UTC+7 helpers (avoids Windows tzdata dependency)."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

UTC_PLUS_7 = timezone(timedelta(hours=7))


def utc_now() -> datetime:
    """Return the current UTC time as a naive datetime for SQLite storage."""
    return datetime.now(timezone.utc).replace(tzinfo=None)


def _as_aware_utc(dt: datetime) -> datetime:
    """Normalize a naive or aware datetime into aware UTC."""
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def to_local(dt: datetime, offset_hours: int = 7) -> datetime:
    """Convert a naive-UTC or aware datetime into fixed-offset local time."""
    tz = UTC_PLUS_7 if offset_hours == 7 else timezone(timedelta(hours=offset_hours))
    return _as_aware_utc(dt).astimezone(tz)


def to_local_str(
    dt: datetime | None,
    fmt: str = "%Y-%m-%d %H:%M:%S",
    offset_hours: int = 7,
) -> str | None:
    """Format a UTC datetime in local time, returning None when dt is None."""
    if dt is None:
        return None
    return to_local(dt, offset_hours=offset_hours).strftime(fmt)


def to_iso_utc(dt: datetime | None) -> str | None:
    """Serialize a UTC datetime as an ISO-8601 string ending in 'Z'."""
    if dt is None:
        return None
    return _as_aware_utc(dt).strftime("%Y-%m-%dT%H:%M:%SZ")


def parse_iso_utc(raw: str) -> datetime:
    """Parse an ISO-8601 datetime string into naive UTC."""
    cleaned = raw.strip()
    if cleaned.endswith("Z"):
        cleaned = cleaned[:-1] + "+00:00"
    parsed = datetime.fromisoformat(cleaned)
    if parsed.tzinfo is None:
        return parsed
    return parsed.astimezone(timezone.utc).replace(tzinfo=None)
