"""Occurrence keys: what makes a rule firing idempotent.

A firing is claimed by the *occurrence* that caused it, not by the rule and
entity alone. The key is NOT NULL and every trigger kind derives one, because
the obvious alternative -- a unique index over (rule, entity, entry timestamp)
-- silently fails: Postgres treats NULLs as distinct, so the three trigger
kinds with no meaningful entry timestamp would duplicate without limit.

Delivery is at-least-once. These keys are what turn that into effects that
happen once.
"""

from __future__ import annotations

import uuid
from datetime import datetime

#: Longest key we will store; the column is 512 and a key is built from ids
#: and short literals, so this is a guard against a pathological state name
#: rather than an expected bound.
MAX_OCCURRENCE_KEY_LENGTH = 512


def _stamp(value: datetime | None) -> str:
    return value.isoformat() if value is not None else "none"


def state_entered_key(*, entity_id: uuid.UUID, to_state: str, entered_at: datetime) -> str:
    """One occurrence per arrival in a state.

    The entry timestamp is in the key, so an object that leaves and returns is
    a genuinely new occurrence while a redelivered event for the same arrival
    is not.
    """
    return _bounded(f"state:{entity_id}:{to_state}:{_stamp(entered_at)}")


def state_dwell_key(
    *, entity_id: uuid.UUID, state: str, entered_at: datetime, threshold_seconds: int
) -> str:
    """One occurrence per (arrival, threshold).

    The threshold is in the key so editing a rule's dwell window is a new
    occurrence -- the operator changed what they were asking -- while repeated
    sweeps at the same threshold are not.
    """
    return _bounded(f"dwell:{entity_id}:{state}:{_stamp(entered_at)}:{threshold_seconds}")


def event_key(*, domain_event_id: uuid.UUID) -> str:
    """The event *is* the occurrence.

    Used by property_changed and operation_outcome. This is what makes
    overlapping cursor sweeps safe: re-reading an event window cannot re-fire,
    because every event carries its own identity.
    """
    return _bounded(f"event:{domain_event_id}")


def schedule_key(*, fire_bucket: datetime, entity_id: uuid.UUID | None) -> str:
    """One occurrence per (scheduled instant, target).

    The bucket is the instant the cron *meant* to serve, never ``now()``. A
    late or retried sweep therefore collapses onto the bucket it was serving
    instead of minting a fresh occurrence for having been slow.

    Per target as well as per bucket, so one slow or failing object cannot
    starve the rest of the set.
    """
    return _bounded(f"sched:{_stamp(fire_bucket)}:{entity_id or 'project'}")


def zone_entered_key(
    *, geofence_id: uuid.UUID, entity_id: uuid.UUID, entered_at: datetime
) -> str:
    """One occurrence per arrival in a zone.

    ``entered_at`` is the occupancy's own start, so a truck that leaves the
    yard and comes back is a genuinely new occurrence -- the second stay has a
    different start -- while a re-sweep of the SAME stay collapses onto the key
    already claimed. That distinction is the whole reason occupancies are rows
    instead of a recomputed set: without a stable per-stay timestamp there is
    nothing to key on, and "entered" fires on every tick forever.
    """
    return _bounded(f"zonein:{geofence_id}:{entity_id}:{_stamp(entered_at)}")


def zone_exited_key(
    *, geofence_id: uuid.UUID, entity_id: uuid.UUID, entered_at: datetime
) -> str:
    """One occurrence per departure, keyed on the stay that ended.

    Keyed on ``entered_at`` rather than ``exited_at`` deliberately: the stay is
    the occurrence, and its start is the one timestamp that cannot be rewritten
    by a later sweep. Two departures can only be distinct if the two stays were.
    """
    return _bounded(f"zoneout:{geofence_id}:{entity_id}:{_stamp(entered_at)}")


def zone_dwell_key(
    *,
    geofence_id: uuid.UUID,
    entity_id: uuid.UUID,
    entered_at: datetime,
    threshold_seconds: int,
) -> str:
    """One occurrence per (stay, threshold).

    Same shape as :func:`state_dwell_key` and for the same reason: editing a
    rule's window is the operator asking a different question and gets a fresh
    occurrence, while repeated sweeps at the same threshold do not.
    """
    return _bounded(
        f"zonedwell:{geofence_id}:{entity_id}:{_stamp(entered_at)}:{threshold_seconds}"
    )


def _bounded(key: str) -> str:
    if len(key) <= MAX_OCCURRENCE_KEY_LENGTH:
        return key
    # Truncating would risk two occurrences colliding into one key and
    # silently dropping a firing, so fold the tail into a digest instead.
    import hashlib

    head = key[: MAX_OCCURRENCE_KEY_LENGTH - 65]
    digest = hashlib.sha256(key.encode("utf-8")).hexdigest()
    return f"{head}:{digest}"


__all__ = [
    "MAX_OCCURRENCE_KEY_LENGTH",
    "event_key",
    "schedule_key",
    "state_dwell_key",
    "state_entered_key",
    "zone_dwell_key",
    "zone_entered_key",
    "zone_exited_key",
]
