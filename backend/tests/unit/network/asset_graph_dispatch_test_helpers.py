"""Shared helpers for asset graph dispatch unit tests."""

from __future__ import annotations

import uuid
from datetime import datetime

from sqlmodel import Session

from backend.models.events.domain_events import DomainEvent
from backend.modules.asset_graph import _clear_registry, _clear_sensor_registry


def clear_registries() -> None:
    _clear_registry()
    _clear_sensor_registry()


def emit(
    db_session: Session,
    *,
    verb: str,
    asset_id: uuid.UUID | None = None,
    emitted_at: datetime | None = None,
    tenant_id: uuid.UUID | None = None,
) -> DomainEvent:
    event = DomainEvent(verb=verb, asset_id=asset_id, tenant_id=tenant_id, payload={})
    if emitted_at is not None:
        event.emitted_at = emitted_at
    db_session.add(event)
    db_session.commit()
    db_session.refresh(event)
    return event
