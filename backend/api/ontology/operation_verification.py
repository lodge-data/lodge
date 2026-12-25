"""Human disposition API for requirement-bound engineering verification."""

from __future__ import annotations

import uuid
from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, ConfigDict, Field, model_validator

from backend.api.auth import get_current_user
from backend.api.deps import get_session, parse_actor, verify_project_capability
from backend.api.ontology.operation_subjects import (
    enforce_operation_entity_subject,
    enforce_operation_run_subject,
)
from backend.core.auth.base import AuthUser
from backend.core.ontology.branch_visibility import is_owned_by
from backend.core.ops.audit_log import record_event
from backend.models.knowledge.entities import Entity
from backend.modules.assets import AssetKind
from backend.modules.events.bus import emit_domain_event
from backend.modules.ontology.operations.errors import OperationValidationError
from backend.modules.ontology.operations.external_task_verification_dispositions import (
    append_verification_disposition,
    build_verification_traceability,
    current_verification_refresh,
    serialize_verification_disposition,
    verification_assessment,
    verification_dispositions_by_run,
)
from backend.modules.ontology.operations.external_task_verification_refresh import (
    verification_subject_entity_ids,
)
from backend.modules.ontology.operations.run_scope import in_recorded_scope, load_operation_run

router = APIRouter()


class VerificationDispositionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    request_id: uuid.UUID
    criterion_id: str = Field(min_length=1, max_length=128)
    decision: Literal["accept", "reject", "request_revision"]
    rationale: str = Field(min_length=1, max_length=4000)
    close_requirement: bool = False
    close_hazard_ids: list[uuid.UUID] = Field(default_factory=list, max_length=32)

    @model_validator(mode="after")
    def normalize(self) -> VerificationDispositionRequest:
        self.criterion_id = self.criterion_id.strip()
        self.rationale = self.rationale.strip()
        if not self.criterion_id or not self.rationale:
            raise ValueError("criterion and rationale must contain non-whitespace text")
        if self.decision != "accept" and (self.close_requirement or self.close_hazard_ids):
            raise ValueError("only an accepted criterion can close subjects")
        if len(self.close_hazard_ids) != len(set(self.close_hazard_ids)):
            raise ValueError("hazard closure IDs must be unique")
        return self


@router.get("/operation-runs/{run_id}/verification-dispositions")
def list_verification_dispositions(
    run_id: uuid.UUID,
    limit: int = Query(default=100, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    user: AuthUser = Depends(get_current_user),
) -> dict[str, Any]:
    """Return append-only review history and the current model-to-test matrix."""

    with get_session() as session:
        run = load_operation_run(session, run_id)
        if run is None:
            raise HTTPException(status_code=404, detail="operation run not found")
        verify_project_capability(session, run.project_id, user, "operation.run.read")
        enforce_operation_run_subject(
            session,
            run=run,
            operation="read",
        )

        def build() -> dict[str, Any]:
            _enforce_verification_subjects(session, run=run, operation="read")
            assessment = verification_assessment(run)
            if assessment is None:
                raise OperationValidationError("operation run has no verification assessment")
            rows = verification_dispositions_by_run(session, [run]).get(run.id, [])
            refresh = current_verification_refresh(session, run=run)
            page = rows[offset : offset + limit]
            return {
                "traceability": build_verification_traceability(
                    assessment=assessment,
                    refresh=refresh,
                    dispositions=rows,
                ),
                "dispositions": [serialize_verification_disposition(row) for row in page],
                "has_more": len(rows) > offset + limit,
                "next_offset": offset + limit if len(rows) > offset + limit else None,
            }

        try:
            return in_recorded_scope(run, build, session=session)
        except OperationValidationError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc


@router.post("/operation-runs/{run_id}/verification-dispositions")
def create_verification_disposition(
    run_id: uuid.UUID,
    body: VerificationDispositionRequest,
    user: AuthUser = Depends(get_current_user),
) -> dict[str, Any]:
    """Append a human decision; no agent or service account may close engineering subjects."""

    if user.principal_kind != "user" or user.granted_scopes is not None:
        raise HTTPException(
            status_code=403,
            detail="an interactive human reviewer session is required",
        )
    reviewer_id = parse_actor(user)
    with get_session() as session:
        run = load_operation_run(session, run_id)
        if run is None:
            raise HTTPException(status_code=404, detail="operation run not found")
        authz = verify_project_capability(
            session,
            run.project_id,
            user,
            "operation.run.approve",
        )
        enforce_operation_run_subject(
            session,
            run=run,
            operation="write",
        )

        def append() -> tuple[Any, bool, dict[str, Any]]:
            _enforce_verification_subjects(session, run=run, operation="write")
            row, created = append_verification_disposition(
                session,
                run=run,
                request_id=body.request_id,
                criterion_id=body.criterion_id,
                decision=body.decision,
                rationale=body.rationale,
                close_requirement=body.close_requirement,
                close_hazard_ids=body.close_hazard_ids,
                reviewer_id=reviewer_id,
                authority={
                    "capability": "operation.run.approve",
                    "source": authz.source,
                    "role_ids": sorted(str(value) for value in authz.role_ids),
                    "principal_kind": user.principal_kind,
                    "authentication": "interactive_session",
                },
            )
            assessment = verification_assessment(run)
            assert assessment is not None
            refresh = current_verification_refresh(session, run=run)
            all_rows = verification_dispositions_by_run(session, [run]).get(run.id, [])
            traceability = build_verification_traceability(
                assessment=assessment,
                refresh=refresh,
                dispositions=all_rows,
            )
            if created:
                emit_domain_event(
                    session,
                    verb="ontology.verification.dispositioned",
                    actor_id=reviewer_id,
                    asset_kind=AssetKind.ONTOLOGY_OPERATION.value,
                    asset_id=run.id,
                    project_id=run.project_id,
                    tenant_id=run.tenant_id,
                    payload={
                        "criterion_id": row.criterion_id,
                        "decision": row.decision,
                        "closure_count": len(row.closures),
                        "assessment_sha256": row.assessment_sha256,
                    },
                )
                record_event(
                    session=session,
                    event_type="ontology.verification.dispositioned",
                    actor=user,
                    target_type="ontology_operation",
                    target_id=str(run.id),
                    details={
                        "project_id": str(run.project_id),
                        "disposition_id": str(row.id),
                        "criterion_id": row.criterion_id,
                        "decision": row.decision,
                        "closure_count": len(row.closures),
                    },
                    required=True,
                )
            return row, created, traceability

        try:
            row, created, traceability = in_recorded_scope(run, append, session=session)
        except OperationValidationError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        if created:
            session.commit()
        return {
            "created": created,
            "disposition": serialize_verification_disposition(row),
            "traceability": traceability,
        }


def _enforce_verification_subjects(
    session,
    *,
    run,
    operation: Literal["read", "write"],
) -> None:
    entity_ids, valid = verification_subject_entity_ids(run)
    if not valid:
        raise OperationValidationError("verification assessment is malformed")
    for entity_id in entity_ids:
        entity = session.get(Entity, entity_id)
        if (
            entity is None
            or entity.project_id != run.project_id
            or entity.tenant_id != run.tenant_id
            or not is_owned_by(entity, run.project_branch_id, session)
        ):
            raise OperationValidationError("verification subject is unavailable")
        enforce_operation_entity_subject(
            session,
            entity=entity,
            operation=operation,
            detail="verification subject is unavailable",
        )


__all__ = ["router"]
