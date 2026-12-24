"""UTC timestamp and seven-year retention calculation utilities."""

from __future__ import annotations

from datetime import datetime, timezone

RETENTION_YEARS = 7


def utc_now() -> datetime:
    """Return the current timezone-aware UTC datetime."""
    return datetime.now(timezone.utc)


def ensure_utc(dt: datetime | None) -> datetime | None:
    """Normalize a datetime to timezone-aware UTC (preserving None)."""
    if dt is None:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def to_iso_utc(dt: datetime | None) -> str | None:
    """Format a datetime as ISO-8601 UTC ending with 'Z'."""
    normalized = ensure_utc(dt)
    if normalized is None:
        return None
    return normalized.isoformat().replace("+00:00", "Z")


def calculate_retention_until(dt: datetime | None = None, years: int = RETENTION_YEARS) -> datetime:
    """Add ``years`` calendar years (minimum 7) to a UTC datetime, clamping Feb 29 -> Feb 28."""
    if years < RETENTION_YEARS:
        raise ValueError(f"Retention period must be at least {RETENTION_YEARS} years.")
    base = ensure_utc(dt) or utc_now()
    target_year = base.year + years
    try:
        return base.replace(year=target_year)
    except ValueError:
        return base.replace(year=target_year, day=28)
