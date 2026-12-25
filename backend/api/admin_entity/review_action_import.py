"""Admin API for importing compressed entity-resolution review actions."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any, Literal, Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlmodel import col, select

from backend.api.admin_entity.human_decision_authority import cannot_link_conflict
from backend.api.admin_entity.resolution import decided_via_key_name
from backend.api.auth import get_current_user
from backend.api.deps import (
    get_session,
    parse_actor,
    verify_project_access,
    verify_project_capability,
)
from backend.core.auth.base import AuthUser
from backend.core.middleware.tenant_context import get_tenant_id
from backend.models.knowledge.entity_resolution_decisions import EntityResolutionDecision
from backend.modules.ontology.identity_resolution.decision_result_access import (
    require_decision_model_reads,
)
from backend.modules.ontology.identity_resolution.review_actions import (
    DEFAULT_MODEL_PACKAGE_ID,
    DEFAULT_REVIEW_ACTION_PLAN_LIMIT,
    MAX_REVIEW_ACTION_BATCH_ROWS,
    import_review_action_rows,
    plan_review_action_rows_from_model_evidence,
)
from backend.modules.ontology.resolution.cannot_link_guard import ProtectedCannotLinkError
from backend.modules.ontology.resolution.decision_errors import InvalidResolutionDecisionError

router = APIRouter(
    prefix="/admin/entity-resolution-decisions",
    tags=["admin", "ontology"],
)


class ReviewPackageActionRow(BaseModel):
    package_id: str = Field(max_length=128, description="Names the review that produced this row.")
    decision_id: uuid.UUID
    action: Literal["accept_decision", "reject_decision"]
    entity_type: Optional[str] = Field(default=None, max_length=64)
    keeper_entity_id: Optional[uuid.UUID] = Field(
        default=None,
        description="Required to accept: the decision endpoint that survives the merge.",
    )
    confidence: Optional[float] = None
    rationale: Optional[str] = Field(default=None, max_length=2000)
    note: Optional[str] = Field(default=None, max_length=2000)


class ReviewPackageActionImportBody(BaseModel):
    project_id: uuid.UUID
    actions: list[ReviewPackageActionRow] = Field(
        min_length=1,
        max_length=MAX_REVIEW_ACTION_BATCH_ROWS,
    )
    apply: bool = False
    batch_id: Optional[str] = Field(default=None, max_length=128)


class ReviewPackageActionImportRead(BaseModel):
    schema_: str = Field(alias="schema")
    created_at: datetime
    batch_id: Optional[str]
    applied: bool
    stats: dict[str, int]
    errors: list[dict[str, Any]]
    verdict: str


class ReviewPackageActionPlanBody(BaseModel):
    project_id: uuid.UUID
    entity_type: Optional[str] = Field(default=None, max_length=64)
    package_id: str = Field(default=DEFAULT_MODEL_PACKAGE_ID, max_length=128)
    limit: int = Field(
        default=DEFAULT_REVIEW_ACTION_PLAN_LIMIT,
        ge=1,
        le=MAX_REVIEW_ACTION_BATCH_ROWS,
    )
    min_merge_confidence: float = Field(default=0.995, ge=0, le=1)
    min_distinct_confidence: float = Field(default=0.995, ge=0, le=1)


class ReviewPackageActionPlanRead(BaseModel):
    schema_: str = Field(alias="schema")
    created_at: datetime
    package_id: str
    actions: list[ReviewPackageActionRow]
    stats: dict[str, int]
    errors: list[dict[str, Any]]
    verdict: str


@router.post(
    "/review-package-actions/import",
    response_model=ReviewPackageActionImportRead,
)
def import_review_package_actions(
    body: ReviewPackageActionImportBody,
    user: AuthUser = Depends(get_current_user),
) -> ReviewPackageActionImportRead:
    """Validate or apply a batch of accept and reject decisions in one graph revision."""

    tenant_id = get_tenant_id()
    actor_id = parse_actor(user)
    with get_session() as session:
        verify_project_capability(
            session, body.project_id, user, required_capability="ontology.data.merge"
        )
        project = verify_project_access(session, body.project_id, user)
        scoped_tenant_id = project.tenant_id or tenant_id
        decisions = session.exec(
            select(EntityResolutionDecision)
            .where(col(EntityResolutionDecision.id).in_({row.decision_id for row in body.actions}))
            .where(EntityResolutionDecision.project_id == project.id)
        ).all()
        require_decision_model_reads(session, decisions, user=user)
        rows = [row.model_dump(mode="json", exclude_none=True) for row in body.actions]
        try:
            result = import_review_action_rows(
                session,
                rows=rows,
                project_id=project.id,
                tenant_id=scoped_tenant_id,
                actor_id=actor_id,
                apply=body.apply,
                batch_id=body.batch_id,
                max_errors=None,
                decided_via=decided_via_key_name(user),
            )
        except ProtectedCannotLinkError as exc:
            session.rollback()
            raise cannot_link_conflict(exc) from exc
        except InvalidResolutionDecisionError as exc:
            session.rollback()
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        if result.applied and result.stats.get("applied", 0) > 0:
            session.commit()
        return ReviewPackageActionImportRead.model_validate(result.to_json())


@router.post(
    "/review-package-actions/plan",
    response_model=ReviewPackageActionPlanRead,
)
def plan_review_package_actions(
    body: ReviewPackageActionPlanBody,
    user: AuthUser = Depends(get_current_user),
) -> ReviewPackageActionPlanRead:
    """Plan model-backed review actions from live proposed decisions."""

    tenant_id = get_tenant_id()
    with get_session() as session:
        verify_project_capability(
            session, body.project_id, user, required_capability="ontology.data.merge"
        )
        project = verify_project_access(session, body.project_id, user)
        scoped_tenant_id = project.tenant_id or tenant_id
        result = plan_review_action_rows_from_model_evidence(
            session,
            project_id=project.id,
            tenant_id=scoped_tenant_id,
            entity_type_name=body.entity_type,
            package_id=body.package_id,
            limit=body.limit,
            min_merge_confidence=body.min_merge_confidence,
            min_distinct_confidence=body.min_distinct_confidence,
        )
        return ReviewPackageActionPlanRead.model_validate(result.to_json())
