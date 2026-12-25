"""Admin API for atomic operator-selected entity merge batches."""

from __future__ import annotations

import uuid
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from backend.api.admin_entity.human_decision_authority import cannot_link_conflict, person_override
from backend.api.admin_entity.resolution_serialization import OverrideCannotLinkDecisionIds
from backend.api.auth import get_current_user
from backend.api.deps import (
    get_session,
    parse_actor,
    verify_project_access,
    verify_project_capability,
)
from backend.core.auth.base import AuthUser
from backend.core.middleware.tenant_context import get_tenant_id
from backend.modules.ontology.resolution import InvalidResolutionDecisionError
from backend.modules.ontology.resolution.cannot_link_guard import ProtectedCannotLinkError
from backend.modules.ontology.resolution.manual_merge_batch import merge_entity_batch

router = APIRouter(
    prefix="/admin/entity-resolution-decisions",
    tags=["admin", "ontology"],
)


class ManualMergeBatchBody(BaseModel):
    project_id: uuid.UUID
    keeper_entity_id: uuid.UUID
    duplicate_entity_ids: list[uuid.UUID] = Field(min_length=1, max_length=100)
    canonical_name: Optional[str] = Field(default=None, max_length=512)
    note: Optional[str] = Field(default=None, max_length=2000)
    override_cannot_link_decision_ids: OverrideCannotLinkDecisionIds


class ManualMergeBatchRead(BaseModel):
    keeper_entity_id: uuid.UUID
    retired_entity_ids: list[uuid.UUID]
    decision_ids: list[uuid.UUID]
    canonical_name: str


@router.post("/manual-merge-bulk", response_model=ManualMergeBatchRead)
def manual_merge_entity_batch(
    body: ManualMergeBatchBody,
    user: AuthUser = Depends(get_current_user),
) -> ManualMergeBatchRead:
    tenant_id = get_tenant_id()
    actor_id = parse_actor(user)
    with get_session() as session:
        verify_project_capability(
            session, body.project_id, user, required_capability="ontology.data.merge"
        )
        project = verify_project_access(session, body.project_id, user)
        scoped_tenant_id = project.tenant_id or tenant_id
        override = person_override(
            user,
            actor_id=actor_id,
            decision_ids=body.override_cannot_link_decision_ids,
            note=body.note,
        )
        try:
            result = merge_entity_batch(
                session,
                project_id=project.id,
                tenant_id=scoped_tenant_id,
                keeper_entity_id=body.keeper_entity_id,
                duplicate_entity_ids=body.duplicate_entity_ids,
                actor_id=actor_id,
                canonical_name=body.canonical_name,
                note=body.note,
                override=override,
            )
        except ProtectedCannotLinkError as exc:
            session.rollback()
            raise cannot_link_conflict(exc) from exc
        except InvalidResolutionDecisionError as exc:
            session.rollback()
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        session.commit()
        return ManualMergeBatchRead(
            keeper_entity_id=result.keeper.id,
            retired_entity_ids=[merge.retired_entity_id for merge in result.merges],
            decision_ids=[merge.decision.id for merge in result.merges],
            canonical_name=result.keeper.canonical_name,
        )
