"""Operator repair endpoint for non-destructive resolution decisions."""

from __future__ import annotations

import uuid
from typing import Literal, Optional

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field

from backend.api.auth import get_current_user
from backend.api.deps import (
    get_session,
    parse_actor,
    verify_project_access,
    verify_project_capability,
)
from backend.core.auth.base import AuthUser
from backend.core.middleware.tenant_context import get_tenant_id
from backend.modules.ontology.resolution import (
    InvalidResolutionDecisionError,
    ResolutionDecisionNotFoundError,
    get_decision,
)
from backend.modules.ontology.resolution.decision_repair import (
    create_queued_repair_run,
    create_queued_restore_run,
)
from backend.workers.entity_resolution import enqueue_entity_resolution_run

router = APIRouter(
    prefix="/admin/entity-resolution-decisions",
    tags=["admin", "ontology"],
)


class DecisionRepairBody(BaseModel):
    note: Optional[str] = Field(default=None, max_length=2000)
    resolved_outcome: Literal[
        "distinct",
        "specialization_left_to_right",
        "specialization_right_to_left",
    ] = "distinct"


class DecisionRepairRunRead(BaseModel):
    run_id: uuid.UUID
    status: str
    decision_id: uuid.UUID


class DecisionBatchRepairBody(BaseModel):
    decision_ids: list[uuid.UUID] = Field(min_length=1, max_length=10_000)
    note: Optional[str] = Field(default=None, max_length=2000)
    resolved_outcomes: dict[
        uuid.UUID,
        Literal[
            "distinct",
            "specialization_left_to_right",
            "specialization_right_to_left",
        ],
    ] = Field(default_factory=dict)


class DecisionBatchRepairRunRead(BaseModel):
    run_id: uuid.UUID
    status: str
    decision_count: int


class DecisionBatchRestoreBody(BaseModel):
    decision_ids: list[uuid.UUID] = Field(min_length=1, max_length=10_000)
    note: Optional[str] = Field(default=None, max_length=2000)
    resolved_outcomes: dict[
        uuid.UUID,
        Literal[
            "same_entity",
            "specialization_left_to_right",
            "specialization_right_to_left",
        ],
    ] = Field(default_factory=dict)


class DecisionBatchAdjudicationBody(BaseModel):
    accept_decision_ids: list[uuid.UUID] = Field(
        default_factory=list,
        max_length=100_000,
    )
    reject_decision_ids: list[uuid.UUID] = Field(
        default_factory=list,
        max_length=100_000,
    )
    note: Optional[str] = Field(default=None, max_length=2000)


class DecisionBatchAdjudicationRunRead(BaseModel):
    run_id: uuid.UUID
    status: str
    accepted_decision_count: int
    rejected_decision_count: int


@router.post(
    "/batch-adjudicate",
    response_model=DecisionBatchAdjudicationRunRead,
    status_code=status.HTTP_202_ACCEPTED,
)
def batch_adjudicate_resolution_decisions(
    body: DecisionBatchAdjudicationBody,
    user: AuthUser = Depends(get_current_user),
) -> DecisionBatchAdjudicationRunRead:
    from backend.modules.ontology.resolution.decision_adjudication_batch import (
        create_queued_batch_adjudication_run,
    )

    tenant_id = get_tenant_id()
    actor_id = parse_actor(user)
    with get_session() as session:
        try:
            run = create_queued_batch_adjudication_run(
                session,
                accept_decision_ids=body.accept_decision_ids,
                reject_decision_ids=body.reject_decision_ids,
                tenant_id=tenant_id,
                actor_id=actor_id,
                note=body.note,
                include_all_tenants=tenant_id is None,
            )
            verify_project_capability(session, run.project_id, user, "ontology.data.merge")
            verify_project_access(session, run.project_id, user)
        except InvalidResolutionDecisionError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        session.commit()
        session.refresh(run)
        response = DecisionBatchAdjudicationRunRead(
            run_id=run.id,
            status=run.status,
            accepted_decision_count=len(set(body.accept_decision_ids)),
            rejected_decision_count=len(set(body.reject_decision_ids)),
        )
    enqueue_entity_resolution_run(run_id=response.run_id)
    return response


@router.post(
    "/batch-repair",
    response_model=DecisionBatchRepairRunRead,
    status_code=status.HTTP_202_ACCEPTED,
)
def batch_repair_resolution_decisions(
    body: DecisionBatchRepairBody,
    user: AuthUser = Depends(get_current_user),
) -> DecisionBatchRepairRunRead:
    from backend.modules.ontology.resolution.decision_repair_batch import (
        create_queued_batch_repair_run,
    )

    tenant_id = get_tenant_id()
    actor_id = parse_actor(user)
    with get_session() as session:
        try:
            run = create_queued_batch_repair_run(
                session,
                decision_ids=body.decision_ids,
                tenant_id=tenant_id,
                actor_id=actor_id,
                note=body.note,
                resolved_outcomes=body.resolved_outcomes,
                include_all_tenants=tenant_id is None,
            )
            verify_project_capability(session, run.project_id, user, "ontology.data.merge")
            verify_project_access(session, run.project_id, user)
        except InvalidResolutionDecisionError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        session.commit()
        session.refresh(run)
        response = DecisionBatchRepairRunRead(
            run_id=run.id,
            status=run.status,
            decision_count=len(set(body.decision_ids)),
        )
    enqueue_entity_resolution_run(run_id=response.run_id)
    return response


@router.post(
    "/batch-restore",
    response_model=DecisionBatchRepairRunRead,
    status_code=status.HTTP_202_ACCEPTED,
)
def batch_restore_resolution_decisions(
    body: DecisionBatchRestoreBody,
    user: AuthUser = Depends(get_current_user),
) -> DecisionBatchRepairRunRead:
    from backend.modules.ontology.resolution.decision_repair_batch import (
        create_queued_batch_restore_run,
    )

    tenant_id = get_tenant_id()
    actor_id = parse_actor(user)
    with get_session() as session:
        try:
            run = create_queued_batch_restore_run(
                session,
                decision_ids=body.decision_ids,
                tenant_id=tenant_id,
                actor_id=actor_id,
                note=body.note,
                resolved_outcomes=body.resolved_outcomes,
                include_all_tenants=tenant_id is None,
            )
            verify_project_capability(session, run.project_id, user, "ontology.data.merge")
            verify_project_access(session, run.project_id, user)
        except InvalidResolutionDecisionError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        session.commit()
        session.refresh(run)
        response = DecisionBatchRepairRunRead(
            run_id=run.id,
            status=run.status,
            decision_count=len(set(body.decision_ids)),
        )
    enqueue_entity_resolution_run(run_id=response.run_id)
    return response


@router.post(
    "/{decision_id}/repair",
    response_model=DecisionRepairRunRead,
    status_code=status.HTTP_202_ACCEPTED,
)
def repair_resolution_decision(
    decision_id: uuid.UUID,
    body: DecisionRepairBody,
    user: AuthUser = Depends(get_current_user),
) -> DecisionRepairRunRead:
    tenant_id = get_tenant_id()
    actor_id = parse_actor(user)
    with get_session() as session:
        try:
            include_all_tenants = tenant_id is None
            existing = get_decision(
                session,
                decision_id=decision_id,
                tenant_id=tenant_id,
                include_all_tenants=include_all_tenants,
            )
            verify_project_capability(session, existing.project_id, user, "ontology.data.merge")
            verify_project_access(session, existing.project_id, user)
            run = create_queued_repair_run(
                session,
                decision_id=decision_id,
                tenant_id=tenant_id,
                actor_id=actor_id,
                note=body.note,
                resolved_outcome=body.resolved_outcome,
                include_all_tenants=include_all_tenants,
            )
        except ResolutionDecisionNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except InvalidResolutionDecisionError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        session.commit()
        session.refresh(run)
        response = DecisionRepairRunRead(
            run_id=run.id,
            status=run.status,
            decision_id=decision_id,
        )
    enqueue_entity_resolution_run(run_id=response.run_id)
    return response


@router.post(
    "/{decision_id}/restore",
    response_model=DecisionRepairRunRead,
    status_code=status.HTTP_202_ACCEPTED,
)
def restore_resolution_decision(
    decision_id: uuid.UUID,
    body: DecisionRepairBody,
    user: AuthUser = Depends(get_current_user),
) -> DecisionRepairRunRead:
    tenant_id = get_tenant_id()
    actor_id = parse_actor(user)
    with get_session() as session:
        try:
            include_all_tenants = tenant_id is None
            existing = get_decision(
                session,
                decision_id=decision_id,
                tenant_id=tenant_id,
                include_all_tenants=include_all_tenants,
            )
            verify_project_capability(session, existing.project_id, user, "ontology.data.merge")
            verify_project_access(session, existing.project_id, user)
            run = create_queued_restore_run(
                session,
                decision_id=decision_id,
                tenant_id=tenant_id,
                actor_id=actor_id,
                note=body.note,
                include_all_tenants=include_all_tenants,
            )
        except ResolutionDecisionNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except InvalidResolutionDecisionError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        session.commit()
        session.refresh(run)
        response = DecisionRepairRunRead(
            run_id=run.id,
            status=run.status,
            decision_id=decision_id,
        )
    enqueue_entity_resolution_run(run_id=response.run_id)
    return response


__all__ = ["router"]
