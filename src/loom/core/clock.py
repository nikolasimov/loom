"""Timestamps: every Loom datetime is an ISO-8601 UTC string ending in ``Z``.

SQLite has no date type; storing text keeps the DB readable with plain
``sqlite3`` and makes the JSONL export (D-03) byte-identical to the DB values.
All comparisons (``ORDER BY created_at``) are lexicographic, which is why the
fixed-width UTC format matters: ``2026-12-04T14:16:32.123Z`` sorts correctly,
whereas a local offset would not.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

__all__ = ["add_seconds", "format_timestamp", "parse_timestamp", "utcnow"]


def utcnow() -> str:
    """Current UTC time as ``YYYY-MM-DDTHH:MM:SS.mmmZ``."""
    return format_timestamp(datetime.now(UTC))


def format_timestamp(value: datetime) -> str:
    """Format an aware datetime as fixed-width UTC ISO-8601 with a ``Z``."""
    if value.tzinfo is None:
        raise ValueError("timestamps must be timezone-aware")
    utc = value.astimezone(UTC)
    return utc.strftime("%Y-%m-%dT%H:%M:%S.") + f"{utc.microsecond // 1000:03d}Z"


def parse_timestamp(value: str) -> datetime:
    """Parse the format produced by :func:`format_timestamp`."""
    return datetime.strptime(value, "%Y-%m-%dT%H:%M:%S.%fZ").replace(tzinfo=UTC)


def add_seconds(value: str, seconds: float) -> str:
    """``value`` shifted by ``seconds``; used for lease expiry in P2."""
    return format_timestamp(parse_timestamp(value) + timedelta(seconds=seconds))
