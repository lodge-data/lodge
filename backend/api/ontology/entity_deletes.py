"""Remove (archive) and restore an ontology entity.

Removing an entity archives it: default reads stop returning it, and restore
brings it back unchanged. Entities are never hard-deleted through this surface
because relationships, evidence and history keep pointing at them. When other
projects link to the entity, the archive also writes a tombstone naming the
reason, so their links show a deleted record; restoring lifts it.

Inside a branch an entity owned by Main is forked first (with its adjacent
edges, as profile edits do) and the archive lands on the branch's working
copy, so Main keeps the entity until the branch merges.
"""

from __future__ import annotations

import uuid
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from sqlmodel import Session

from backend.api.auth import get_current_user
from backend.api.deps import get_session, parse_actor, verify_project_capability
from backend.api.ontology.entity_read_policy import enforce_object_operation
from backend.core.auth.base import AuthUser
from backend.core.authz.resolver import ProjectAuthz
from backend.core.ontology.branch_scope import visible_scoped_row_or_none
from backend.core.ops.audit_log import record_event
from backend.models.knowledge.entities import Entity
from backend.modules.assets import AssetKind
from backend.modules.assets.lifecycle import apply_asset_lifecycle
from backend.modules.events.bus import build_domain_event, publish_and_persist
from backend.modules.ontology.operations.object_state import ensure_branch_entity
from backend.modules.project_branches.scope_refusals import cross_scope_write_detail

router = APIRouter()

_NOT_FOUND = "Entity not found"


def _set_archived(
    session: Session,
    request: Request,
    *,
    entity: Entity,
    requested_id: uuid.UUID,
    project_id: uuid.UUID,
    user: AuthUser,
    authz: ProjectAuthz,
    actor_id: uuid.UUID,
    action: Literal["archive", "restore"],
) -> None:
    enforce_object_operation(
        session,
        entity,
        target_kind="entity",
        operation="write",
        not_found_detail=_NOT_FOUND,
    )
    if (entity.archived_at is not None) == (action == "archive"):
        # Already in the requested state: nothing to write, nothing to fork.
        return
    if action == "restore":
        # A branch cannot fork an archived Main row, so it cannot restore one:
        # the archive was decided on Main and is undone there.
        refusal = cross_scope_write_detail(entity, noun="archived entity", action="restore it")
        if refusal is not None:
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=refusal)
    try:
        entity = ensure_branch_entity(session, entity)
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
    apply_asset_lifecycle(
        session,
        kind=AssetKind.ENTITY,
        asset_id=entity.id,
        project_id=project_id,
        action=action,
        actor_id=actor_id,
    )
    publish_and_persist(
        session,
        build_domain_event(
            verb=f"asset.{action}",
            asset_kind=AssetKind.ENTITY.value,
            asset_id=entity.id,
            project_id=project_id,
            actor_id=actor_id,
        ),
    )
    record_event(
        session=session,
        event_type=f"ontology.entity.{action}",
        actor=user,
        target_type="entity",
        target_id=str(entity.id),
        ip_address=request.client.host if request.client else None,
        user_agent=request.headers.get("user-agent"),
        details={
            "project_id": str(project_id),
            "requested_entity_id": str(requested_id),
            "entity_type": entity.entity_type,
            "canonical_name": entity.canonical_name,
        },
        required=True,
    )
    session.commit()


@router.delete("/entities/{entity_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_entity(
    entity_id: uuid.UUID,
    request: Request,
    project_id: uuid.UUID = Query(..., description="Project the entity belongs to."),
    user: AuthUser = Depends(get_current_user),
) -> None:
    """Remove an entity by archiving it; restore undoes it.

    Default reads stop returning the entity. Its relationships, evidence and
    history are kept. Repeating the call is a no-op. On a branch (X-Lodge-Branch-Id)
    a Main entity is archived only in the branch until it merges. An entity the
    caller may not read answers 404, exactly as a missing one does.
    """

    with get_session() as session:
        # A branch that already forked this entity holds it under a new id; the
        # caller may still pass the Main id it read, and must reach the copy.
        entity = visible_scoped_row_or_none(session, Entity, entity_id)
        if entity is None or entity.project_id != project_id:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=_NOT_FOUND)
        authz = verify_project_capability(session, project_id, user, "ontology.data.write")
        _set_archived(
            session,
            request,
            entity=entity,
            requested_id=entity_id,
            project_id=project_id,
            user=user,
            authz=authz,
            actor_id=parse_actor(user),
            action="archive",
        )


@router.post("/entities/{entity_id}/restore", status_code=status.HTTP_204_NO_CONTENT)
def restore_entity(
    entity_id: uuid.UUID,
    request: Request,
    project_id: uuid.UUID = Query(..., description="Project the entity belongs to."),
    user: AuthUser = Depends(get_current_user),
) -> None:
    """Restore an entity removed with DELETE. Repeating the call is a no-op.

    On a branch, an entity archived on Main answers 409: switch to Main to restore
    it. An entity archived on the branch is restored on the branch.
    """

    with get_session() as session:
        # A branch that already forked this entity holds it under a new id; the
        # caller may still pass the Main id it read, and must reach the copy.
        entity = visible_scoped_row_or_none(session, Entity, entity_id)
        if entity is None or entity.project_id != project_id:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=_NOT_FOUND)
        authz = verify_project_capability(session, project_id, user, "ontology.data.write")
        _set_archived(
            session,
            request,
            entity=entity,
            requested_id=entity_id,
            project_id=project_id,
            user=user,
            authz=authz,
            actor_id=parse_actor(user),
            action="restore",
        )


__all__ = ["router"]
