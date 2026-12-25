"""Selected ontology definitions supplied to bounded document extraction."""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from typing import Any, cast

from sqlmodel import Session, col, select

from backend.core.ontology.branch_scope import branch_scope_clause
from backend.core.ontology.extraction.single_pass_shared import normalized_type_scope
from backend.models.knowledge.entity_type_definitions import EntityTypeDefinition
from backend.models.knowledge.relationship_type_definitions import RelationshipTypeDefinition


def extraction_type_scope(
    session: Session,
    *,
    tenant_id: uuid.UUID | None,
    project_id: uuid.UUID,
    entity_types: tuple[str, ...],
    relationship_types: tuple[str, ...],
) -> dict[str, list[dict[str, Any]]] | None:
    """Read exactly the selected active definitions in the source's scope."""

    result: dict[str, list[dict[str, Any]]] = {}
    for key, model, names in (
        ("entity_types", EntityTypeDefinition, entity_types),
        ("relationship_types", RelationshipTypeDefinition, relationship_types),
    ):
        selected = normalized_type_scope(names)
        if not selected:
            continue
        rows = cast(
            Sequence[EntityTypeDefinition | RelationshipTypeDefinition],
            session.exec(
                select(model)
                .where(
                    model.project_id == project_id,
                    model.tenant_id == tenant_id,
                    col(model.name).in_(selected),
                    col(model.deprecated_at).is_(None),
                    branch_scope_clause(model),
                )
                .order_by(model.name)
            ).all(),
        )
        missing = selected - {row.name for row in rows}
        if missing:
            raise ValueError(
                "Selected extraction types are unavailable: " + ", ".join(sorted(missing))
            )
        result[key] = [
            {
                "name": row.name,
                "display_name": row.display_name,
                "description": row.description or "",
                "properties": row.properties,
                **(
                    {"from_entity_type": row.from_entity_type, "to_entity_type": row.to_entity_type}
                    if isinstance(row, RelationshipTypeDefinition)
                    else {}
                ),
            }
            for row in rows
        ]
    return result or None
