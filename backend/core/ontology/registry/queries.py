"""Read helpers for ontology registry entities and relationships."""

from __future__ import annotations

import uuid
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Sequence

    from backend.modules.ontology.property_filters import PropertyFilter

from sqlmodel import Session

from backend.models.knowledge.entities import Entity


def get_project_entities(
    session: Session,
    project_id: uuid.UUID,
    entity_type: str | None = None,
    limit: int = 100,
    offset: int = 0,
    property_filters: "Sequence[PropertyFilter] | None" = None,
) -> list[Entity]:
    """Get active entities for a project, optionally filtered by type and
    typed property predicates (``PropertyFilter`` list)."""
    from backend.modules.ontology.read_model_entities import (
        active_entities_for_project,
        project_tenant_id,
    )

    return active_entities_for_project(
        session,
        project_id=project_id,
        tenant_id=project_tenant_id(session, project_id),
        entity_type=entity_type,
        property_filters=property_filters,
        limit=limit,
        offset=offset,
    )
