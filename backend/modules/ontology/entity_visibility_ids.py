"""Visible entity ids by position, for callers that need ids rather than rows."""

from __future__ import annotations

import uuid
from typing import Sequence

from sqlmodel import Session

from backend.modules.ontology.entity_ordering import parse_entity_order
from backend.modules.ontology.entity_visibility import entity_visibility
from backend.modules.ontology.property_filters import PropertyFilter
from backend.modules.permissions.data_access.rules import AccessOperation


def active_entity_ids_for_project(
    session: Session,
    *,
    project_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
    entity_type: str | None = None,
    entity_types: Sequence[str] | None = None,
    source_document_id: uuid.UUID | None = None,
    property_filters: Sequence[PropertyFilter] | None = None,
    operation: AccessOperation = "read",
    search_query: str | None = None,
    limit: int = 100,
    offset: int = 0,
    world_only: bool = False,
    newest_first: bool = False,
) -> list[uuid.UUID]:
    """Visible entity ids through the active graph revision, by position.

    ``world_only`` excludes entities whose type is an explicitly non-world
    stratum (operational) so world-view surfaces don't mix in process
    objects; off by default to preserve internal (non-view) callers."""

    visibility = entity_visibility(
        session,
        project_id=project_id,
        tenant_id=tenant_id,
        entity_type=entity_type,
        entity_types=entity_types,
        source_document_id=source_document_id,
        property_filters=property_filters,
        operation=operation,
        search_query=search_query,
        world_only=world_only,
    )
    order = parse_entity_order("updated_at:desc" if newest_first else None, definitions_by_name={})
    return [row.entity_id for row in visibility.page(order=order, limit=limit, offset=offset)]


__all__ = ["active_entity_ids_for_project"]
