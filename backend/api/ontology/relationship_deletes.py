"""Delete one ontology relationship, including a dated one (a valid-time interval).

On Main the edge is removed. Inside a branch an edge owned by Main is
tombstoned for the branch (``record_branch_deletion``): the branch stops seeing
it, Main keeps it, and merging the branch removes it from Main. An edge the
branch created or already forked is dropped from the branch.

The removal cannot be undone through the API, so the audit event carries the
complete edge as it was, and a mapping or extraction that asserted the edge can
assert it again on its next run.
"""

from __future__ import annotations

import uuid
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status

from backend.api.auth import get_current_user
from backend.api.deps import get_session, parse_actor, verify_project_capability
from backend.api.ontology.relationship_write_gate import enforce_relationship_write
from backend.core.auth.base import AuthUser
from backend.core.ontology.branch_scope import visible_scoped_row_or_none
from backend.core.ops.audit_log import record_event
from backend.models.knowledge.entities import EntityRelationship
from backend.models.projects.projects import get_project_tenant_id
from backend.modules.asset_graph.assets.network_graph_projection import (
    refresh_network_projection_after_write,
)
from backend.modules.project_branches.copy_on_write import record_branch_deletion

router = APIRouter()

# One detail for every refusal: a missing edge, another project's edge, and one
# the caller may not read must be indistinguishable.
_NOT_FOUND = "Relationship not found in this project"


def _snapshot(relationship: EntityRelationship) -> dict[str, Any]:
    return {
        "relationship_type": relationship.relationship_type,
        "from_entity_id": str(relationship.from_entity_id),
        "to_entity_id": str(relationship.to_entity_id),
        "valid_from": relationship.valid_from.isoformat() if relationship.valid_from else None,
        "valid_to": relationship.valid_to.isoformat() if relationship.valid_to else None,
        "properties": dict(relationship.properties or {}),
        "project_branch_id": (
            str(relationship.project_branch_id) if relationship.project_branch_id else None
        ),
    }


@router.delete("/relationships/{relationship_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_relationship(
    relationship_id: uuid.UUID,
    request: Request,
    project_id: uuid.UUID = Query(..., description="Project the relationship belongs to."),
    user: AuthUser = Depends(get_current_user),
) -> None:
    """Delete one relationship, for example a wrong dated `located_in` interval.

    On a branch (X-Lodge-Branch-Id) a Main relationship is removed only in the
    branch until it merges. A relationship the caller may not read answers 404,
    exactly as a missing one does; a second delete of the same one answers 404.
    """

    with get_session() as session:
        verify_project_capability(session, project_id, user, "ontology.data.write")
        relationship = visible_scoped_row_or_none(session, EntityRelationship, relationship_id)
        if relationship is None or relationship.project_id != project_id:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=_NOT_FOUND)
        tenant_id = get_project_tenant_id(session, project_id)
        if relationship.tenant_id is not None and relationship.tenant_id != tenant_id:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=_NOT_FOUND)
        enforce_relationship_write(
            session, relationship, properties=None, not_found_detail=_NOT_FOUND
        )
        snapshot = _snapshot(relationship)
        deleted_id = str(relationship.id)
        try:
            record_branch_deletion(
                session,
                relationship,
                resource_kind="relationship",
                display_name=relationship.relationship_type,
                extra_details={"source": "api_delete"},
                actor_id=parse_actor(user),
            )
        except ValueError as exc:
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
        record_event(
            session=session,
            event_type="ontology.relationship.delete",
            actor=user,
            target_type="relationship",
            target_id=deleted_id,
            ip_address=request.client.host if request.client else None,
            user_agent=request.headers.get("user-agent"),
            details={
                "project_id": str(project_id),
                "requested_relationship_id": str(relationship_id),
                "relationship": snapshot,
            },
            required=True,
        )
        refresh_network_projection_after_write(
            session, project_id=project_id, source="manual_relationship_delete"
        )
        session.commit()


__all__ = ["router"]
