"""The instant a projection's inputs were read, kept apart from ``updated_at``.

Freshness asks one question: has any graph input changed since this projection
was built? The row's ``updated_at`` cannot answer it. That column moves on every
write to the row (``onupdate``), and the row is written by far more than the
materializer: every geographic placement pass, and every viewport window the
map caches into ``metadata_json``. Opening the map after an entity was created
therefore pushed ``updated_at`` past the entity, after which the reader check
called the projection fresh and the incremental refresh did not seed the new
entity, so it stayed off the map for good.

The watermark is the time the materializer starts reading inputs, stored once
per build and never touched by anything else. It is read from the same clock
that stamps ``updated_at`` on ORM writes (``backend.models.base.utcnow``), so
the comparison never spans two hosts' clocks. A row changed after it is a
change this build may not contain. A projection without one (built before the
watermark existed) has no answer, so readers treat it as stale and the next
build is a full refresh rather than an incremental one.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from backend.core.utils.datetime import parse_iso_instant
from backend.models.base import utcnow

INPUTS_AS_OF_KEY = "inputs_as_of"


def read_inputs_watermark() -> datetime:
    """Taken before the build reads any input."""

    return utcnow()


def projection_inputs_as_of(metadata: dict[str, Any] | None) -> datetime | None:
    """The stored watermark, or None when the projection never recorded one."""

    value = (metadata or {}).get(INPUTS_AS_OF_KEY)
    if not isinstance(value, str):
        return None
    try:
        return parse_iso_instant(value)
    except ValueError:
        return None


__all__ = ["INPUTS_AS_OF_KEY", "projection_inputs_as_of", "read_inputs_watermark"]
