"""ULIDs sort by creation time; timestamps round-trip as fixed-width UTC."""

from __future__ import annotations

import time

import pytest

from loom.core.clock import add_seconds, format_timestamp, parse_timestamp, utcnow
from loom.core.ids import new_ulid

_CROCKFORD = set("0123456789ABCDEFGHJKMNPQRSTVWXYZ")


def test_ulid_shape() -> None:
    value = new_ulid()

    assert len(value) == 26
    assert set(value) <= _CROCKFORD


def test_ulids_are_unique() -> None:
    values = {new_ulid() for _ in range(500)}

    assert len(values) == 500


def test_ulids_sort_by_time() -> None:
    """The whole reason for ULID over UUID4: keys double as a feed cursor."""
    first = new_ulid()
    time.sleep(0.002)
    second = new_ulid()

    assert first < second


def test_timestamp_format_is_fixed_width_utc() -> None:
    value = utcnow()

    assert value.endswith("Z")
    assert len(value) == len("2026-12-04T14:16:32.123Z")


def test_timestamp_round_trips() -> None:
    value = utcnow()

    assert format_timestamp(parse_timestamp(value)) == value


def test_naive_datetime_is_rejected() -> None:
    from datetime import datetime

    with pytest.raises(ValueError, match="timezone-aware"):
        format_timestamp(datetime(2026, 1, 1))


def test_add_seconds_crosses_minutes() -> None:
    start = "2026-12-04T14:59:30.000Z"

    assert add_seconds(start, 45) == "2026-12-04T15:00:15.000Z"
