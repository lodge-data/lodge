from __future__ import annotations

import uuid
from typing import Any

from backend.core.auth.base import AuthUser

from .definition_helpers import (
    _dict_field,
    _entity_type_create_kwargs,
    _entity_type_payload,
    _entity_type_update_kwargs,
    _list_field,
    _operation_type_payload,
    _optional_text,
    _relationship_type_create_kwargs,
    _relationship_type_payload,
    _relationship_type_update_kwargs,
    _require_text,
    _resolve_type_by_id_or_name,
    _uuid,
    _workspace_payload,
)

__all__ = [
    "_dict_field",
    "_entity_type_create_kwargs",
    "_entity_type_payload",
    "_entity_type_update_kwargs",
    "_list_field",
    "_lookahead_rows",
    "_ontology_definition_locator",
    "_operation_type_payload",
    "_optional_text",
    "_page_rows",
    "_relationship_type_create_kwargs",
    "_relationship_type_payload",
    "_relationship_type_update_kwargs",
    "_require_text",
    "_resolve_type_by_id_or_name",
    "_resolve_workspace",
    "_uuid",
    "_workspace_payload",
]


def _page_rows(rows: list[dict[str, Any]], *, offset: int, limit: int) -> dict[str, Any]:
    """Page a fully materialised row list, which knows its own total."""

    page = rows[offset : offset + limit]
    next_offset = offset + len(page)
    has_more = next_offset < len(rows)
    return {
        "render_hint": "table",
        "rows": page,
        "row_count": len(page),
        "total": len(rows),
        "offset": offset,
        "has_more": has_more,
        "next_offset": next_offset if has_more else None,
    }


def _lookahead_rows(rows: list[dict[str, Any]], *, offset: int, limit: int) -> dict[str, Any]:
    """Page rows fetched with ``limit + 1``, where the total is unknown."""

    has_more = len(rows) > limit
    page = rows[:limit]
    next_offset = offset + len(page)
    return {
        "render_hint": "table",
        "rows": page,
        "row_count": len(page),
        "offset": offset,
        "has_more": has_more,
        "next_offset": next_offset if has_more else None,
    }


def _resolve_workspace(
    session,
    project_id: uuid.UUID,
    workspace_id: uuid.UUID,
    user: AuthUser | None,
):
    from backend.modules.ontology.studio import studio_view

    row = studio_view(session, workspace_id, user, "ontology.workspace.read")
    if row.project_id != project_id:
        raise ValueError("The Data Map was not found")
    return row


def _ontology_definition_locator(
    *,
    definition_kind: str,
    definition_id: uuid.UUID,
    name: str,
) -> dict[str, Any]:
    if definition_kind == "entity_type":
        return {"surface": "vocabulary", "entity_type": name}
    if definition_kind == "relationship_type":
        return {"surface": "vocabulary", "relationship_type": name}
    # Action types came across with the Operations workspace. They keep their
    # own surface rather than folding into "vocabulary": an action is the one
    # definition kind that can change the world when it runs, and provenance
    # readers filter on that distinction.
    if definition_kind == "operation_type":
        return {
            "surface": "action",
            "action_type": name,
            "operation_type_id": str(definition_id),
        }
    if definition_kind == "extraction_batch":
        return {"surface": "runs", "extraction_batch_id": str(definition_id)}
    if definition_kind == "resolution_run":
        return {"surface": "runs", "resolution_run_id": str(definition_id)}
    if definition_kind == "embedding_reconcile_run":
        return {"surface": "runs", "embedding_reconcile_run_id": str(definition_id)}
    if definition_kind == "tabular_profile":
        return {"surface": "tabular", "profile_id": str(definition_id)}
    if definition_kind == "tabular_mapping":
        return {"surface": "tabular", "mapping_id": str(definition_id)}
    if definition_kind == "tabular_materialization":
        return {"surface": "tabular", "materialization_run_id": str(definition_id)}
    raise ValueError(f"unsupported ontology definition kind: {definition_kind}")
