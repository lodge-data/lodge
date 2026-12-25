"""Shared datetime helpers for capability-token lifecycles.

The asset embed-token and share-link surfaces
share the same TZ-aware-vs-naive-DB-comparison gotcha:
Postgres returns aware datetimes for ``TIMESTAMPTZ`` columns,
but SQLite (used in tests) returns naive even when
``timezone=True`` is declared. Centralising the coercion +
``_now()`` here means a future capability-token surface
(download links, signed grants, etc.) shares the same
behavior — and a future fix to the timezone story lands once.
"""

from __future__ import annotations

from datetime import datetime, timezone


def utc_now() -> datetime:
    """Return the current UTC-aware timestamp."""
    return datetime.now(timezone.utc)


def to_aware_utc(value: datetime) -> datetime:
    """Coerce a possibly-naive datetime to UTC-aware. Used at
    the comparison boundary so a naive DB-returned datetime
    doesn't raise ``TypeError`` against an aware ``utc_now()``
    value."""
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value


def parse_iso_instant(text: str) -> datetime:
    """Parse an ISO-8601 instant, accepting a trailing ``Z`` and defaulting
    naive values to UTC. Raises ``ValueError`` on anything else. Shared by
    the valid-time surfaces (mapping cell parsing and query ``as_of``) so
    the accepted format set cannot silently diverge between them."""
    parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
    return to_aware_utc(parsed)


__all__ = ["parse_iso_instant", "to_aware_utc", "utc_now"]
