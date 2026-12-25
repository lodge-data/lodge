"""Visibility selection shared by explicit-id time-series batch responses."""

from __future__ import annotations

import uuid

from sqlmodel import Session

from backend.api.ontology.entity_hydration import visible_entities
from backend.models.knowledge.entities import Entity
from backend.modules.permissions.data_access.rules import AccessOperation


def timeseries_batch_entities(
    session: Session,
    *,
    project_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
    entity_ids: list[uuid.UUID],
    has_summary: bool,
    include_snapshot: bool,
) -> tuple[list[Entity], list[Entity], list[Entity]]:
    """Return response, readable, and aggregate-admitted entities in request order.

    Row-level security decides which entities are readable. A summary is an
    aggregate, so the entities it summarizes must also be admitted for the
    ``aggregate`` operation; a summary-only response lists only those.
    """

    initial_operation: AccessOperation = (
        "aggregate" if has_summary and not include_snapshot else "read"
    )
    entities = visible_entities(
        session,
        project_id=project_id,
        tenant_id=tenant_id,
        entity_ids=entity_ids,
        include_all=True,
        operation=initial_operation,
    )
    if not has_summary or not include_snapshot:
        return entities, entities, entities

    aggregate_entities = visible_entities(
        session,
        project_id=project_id,
        tenant_id=tenant_id,
        entity_ids=[entity.id for entity in entities],
        include_all=True,
        operation="aggregate",
    )
    return entities, entities, aggregate_entities


__all__ = ["timeseries_batch_entities"]
