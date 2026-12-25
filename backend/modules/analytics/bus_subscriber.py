"""Turn domain events into analytics events.

Subscribed to the in-process domain-event bus in every process that has
analytics on (API and workers), because the bus is process-local and the
worker that ingests a document is the process that publishes its event.

Only ids, the verb's meaning and allowlisted codes leave here. Domain-event
payloads are never forwarded: they carry names and other customer data.
"""

from __future__ import annotations

import logging
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from sqlalchemy.orm import object_session

from backend.models.events.domain_events import DomainEvent
from backend.modules.analytics import client, events

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class _Event:
    """The fields a handler reads, copied while the ORM instance is live.

    A deferred handler runs after commit, when the instance is expired and
    reading it would issue a query from inside the commit hook.
    """

    tenant_id: uuid.UUID | None
    project_id: uuid.UUID | None
    actor_id: uuid.UUID | None
    payload: dict[str, Any]


def _data_added(asset_kind: str) -> Callable[[_Event], None]:
    def emit(event: _Event) -> None:
        events.data_added(
            tenant_id=event.tenant_id,
            project_id=event.project_id,
            asset_kind=asset_kind,
            user_id=event.actor_id,
        )

    return emit


def _entities_resolved(event: _Event) -> None:
    events.entities_resolved(
        tenant_id=event.tenant_id, project_id=event.project_id, user_id=event.actor_id
    )


def _allowance_threshold(event: _Event) -> None:
    payload = event.payload or {}
    metric, threshold = payload.get("metric"), payload.get("threshold")
    if event.tenant_id is None or not isinstance(metric, str) or not isinstance(threshold, int):
        return
    events.allowance_threshold_reached(
        tenant_id=event.tenant_id, metric=metric, threshold_pct=threshold
    )


HANDLERS: dict[str, Callable[[_Event], None]] = {
    "document.ingested": _data_added("document"),
    "datatable.materialized": _data_added("table"),
    "entity.resolution.run.completed": _entities_resolved,
    "ontology.tabular.materialized": _entities_resolved,
    "tenant.usage.threshold": _allowance_threshold,
}


def handle_domain_event(event: DomainEvent) -> None:
    handler = HANDLERS.get(event.verb)
    if handler is None or not client.is_active():
        return
    # Fan-out can run before the publishing transaction commits. Report the
    # event only once it commits, so rolled-back work is never counted.
    snapshot = _Event(
        tenant_id=event.tenant_id,
        project_id=event.project_id,
        actor_id=event.actor_id,
        payload=dict(event.payload or {}),
    )
    session = object_session(event)
    if session is not None and session.in_transaction():
        client.after_commit(session, lambda: handler(snapshot))
    else:
        handler(snapshot)


_subscribed = False


def subscribe_analytics() -> None:
    """Register :func:`handle_domain_event` once per process."""

    global _subscribed
    if _subscribed:
        return
    from backend.modules.events.bus import subscribe

    subscribe(handle_domain_event)
    _subscribed = True


__all__ = ["HANDLERS", "handle_domain_event", "subscribe_analytics"]
