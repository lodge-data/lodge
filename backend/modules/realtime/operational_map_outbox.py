"""Transactional outbox emission for operational-map invalidations."""

from __future__ import annotations

from typing import Any, Sequence

from sqlalchemy import insert
from sqlmodel import Session

from backend.models.base import utcnow
from backend.models.events.domain_events import DomainEvent
from backend.models.events.operational_map_events import OperationalMapEvent

# Public stream topics are deliberately coarse. Object ids and event payloads
# stay in their policy-addressable tables and never enter a project broadcast.
# The operational rule dispatcher also reads this outbox as its commit-ordered
# delivery log: a verb removed here stops waking rules.
TOPICS_BY_VERB: dict[str, tuple[str, ...]] = {
    "asset.created": ("objects",),
    "asset.archive": ("objects",),
    "asset.restore": ("objects",),
    "entity.deleted": ("objects",),
    "ontology.object.property_changed": ("objects", "tracks"),
    "ontology.object.state_changed": ("states",),
    "ontology.operation.approval_requested": ("incidents",),
    "ontology.operation.succeeded": ("incidents", "states", "objects"),
    "ontology.operation.failed": ("incidents",),
    "ontology.operation.cancelled": ("incidents",),
    "ontology.rule.fired": ("incidents",),
    "ontology.spatial.coverage_observed": ("spatial",),
    "ontology.track.observations_appended": ("tracks", "objects"),
    "ontology.tabular.materialized": ("objects", "tracks", "states"),
    "network_workspace.update": ("workspace",),
}


def enqueue_operational_map_event(session: Session, event: DomainEvent) -> None:
    """Add one outbox row in the event's business transaction."""

    enqueue_operational_map_events(session, [event])


def enqueue_operational_map_events(session: Session, events: Sequence[DomainEvent]) -> None:
    """Add the outbox rows for ``events`` in their business transaction.

    The sequence a row gets here is provisional. A deferred trigger
    (``commit_operational_map_event``, migration 0971) gives it the final one
    while the transaction commits, under the stream's lock, so a later sequence
    never commits before an earlier one and a reader's cursor misses nothing.
    Taking that lock here instead held it for the rest of the transaction: every
    save in the project ran one at a time, and one that then waited for a
    record a source refresh had written deadlocked with that refresh.
    """

    rows: list[dict[str, Any]] = []
    recorded_at = utcnow()
    for event in events:
        topics = TOPICS_BY_VERB.get(event.verb)
        if topics is None or event.project_id is None:
            continue
        rows.append(
            {
                "domain_event_id": event.id,
                "project_id": event.project_id,
                "project_branch_id": event.project_branch_id,
                "tenant_id": event.tenant_id,
                "topics": list(topics),
                "recorded_at": recorded_at,
            }
        )
    if rows:
        session.execute(insert(OperationalMapEvent), rows)


__all__ = [
    "TOPICS_BY_VERB",
    "enqueue_operational_map_event",
    "enqueue_operational_map_events",
]
