"""ULID generation.

Why ULID over UUID4: Loom's internal primary keys are used as feed cursors and
sorted in listings. A UUID4 sorts randomly; a ULID embeds a millisecond
timestamp in its first 10 characters and therefore sorts by creation time,
which makes ``ORDER BY id`` meaningful and keeps SQLite's B-tree inserts
append-ish instead of scattered.

Layout (128 bits, Crockford base32, 26 characters):

    01ARZ3NDEK TSV4RRFFQ69G5FAV
    └── time ──┘ └── randomness ──┘
    10 chars      16 chars

Monotonicity within the same millisecond is *not* guaranteed here: two ULIDs
created in the same millisecond differ only in the random part. Loom only needs
seed-free uniqueness plus coarse time ordering, so the simpler implementation
is the right trade. (A monotonic variant increments the random part, at the
cost of shared mutable state between processes.)
"""

from __future__ import annotations

import os
import time

__all__ = ["new_ulid"]

# Crockford base32: no I, L, O, U, so the alphabet avoids transcription errors.
_ALPHABET = "0123456789ABCDEFGHJKMNPQRSTVWXYZ"


def new_ulid() -> str:
    """Return a 26-character ULID for the current instant."""
    timestamp_ms = int(time.time() * 1000)

    # 48-bit timestamp -> 10 base32 characters, most significant first.
    time_chars: list[str] = []
    for shift in range(45, -5, -5):
        time_chars.append(_ALPHABET[(timestamp_ms >> shift) & 0x1F])

    # 80 bits of randomness -> 16 base32 characters.
    random_bytes = int.from_bytes(os.urandom(10), "big")
    random_chars: list[str] = []
    for shift in range(75, -5, -5):
        random_chars.append(_ALPHABET[(random_bytes >> shift) & 0x1F])

    return "".join(time_chars) + "".join(random_chars)
