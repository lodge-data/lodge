"""A current edit view when the consolidated profile cache is unavailable."""

from typing import Any

from sqlmodel import Session

from backend.models.knowledge.entities import Entity
from backend.modules.ontology.record_rendering import render_entity


def current_profile_edit_response(session: Session, entity: Entity) -> dict[str, Any]:
    session.refresh(entity)
    current = render_entity(session, entity)
    if current is None:
        from backend.modules.permissions.data_access.operation_gate import OperationRefused

        raise OperationRefused("Entity not found")
    return {
        "view": "current",
        "entity_id": str(entity.id),
        "display_name": current["canonical_name"],
        "summary": current["context_summary"],
        "properties": current["properties"],
    }
