"""Admin API for document extractions held for review."""

from __future__ import annotations

import logging
import uuid
from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel, Field
from sqlmodel import Session

from backend.api.auth import get_current_user
from backend.api.auth.tenant_capabilities import require_tenant_capability
from backend.api.deps import (
    get_session,
    parse_actor,
    verify_project_access,
)
from backend.core.auth.base import AuthUser
from backend.core.ops.audit_log import record_event
from backend.models.knowledge.ontology_extraction_reviews import OntologyExtractionReview
from backend.modules.ontology.extraction_review.decisions import (
    ExtractionReviewConflictError,
    ExtractionReviewNotFoundError,
    accept_extraction_review,
    pending_review_for_decision,
    queue_resolution_runs,
    reject_extraction_review,
)
from backend.modules.ontology.extraction_review.items import UnknownReviewItemError
from backend.modules.ontology.extraction_review.queries import (
    extraction_review_detail,
    list_extraction_reviews,
    review_summary,
)
from backend.modules.ontology.extraction_review.settings import (
    ExtractionReviewMode,
    project_extraction_review_mode,
)
from backend.workers.entity_resolution import enqueue_entity_resolution_run

logger = logging.getLogger(__name__)

router = APIRouter(
    prefix="/admin/ontology/extraction-reviews",
    tags=["admin", "ontology"],
)

#: Accepting persists a document per review inside the request, so one bulk
#: call is bounded; the Studio sends larger selections in sequential batches.
MAX_BULK_REVIEWS = 25

ReviewStatus = Literal["pending", "accepted", "partially_accepted", "rejected", "superseded"]


class ExtractionReviewSettings(BaseModel):
    project_id: uuid.UUID
    mode: ExtractionReviewMode


class ExtractionReviewAccept(BaseModel):
    exclude: list[str] = Field(default_factory=list, max_length=10_000)
    note: str | None = Field(default=None, max_length=4000)


class ExtractionReviewReject(BaseModel):
    note: str | None = Field(default=None, max_length=4000)


class ExtractionReviewBulk(BaseModel):
    project_id: uuid.UUID
    ids: list[uuid.UUID] = Field(min_length=1, max_length=MAX_BULK_REVIEWS)
    decision: Literal["accept", "reject"]
    note: str | None = Field(default=None, max_length=4000)


def _review_or_404(
    session: Session, review_id: uuid.UUID, user: AuthUser
) -> OntologyExtractionReview:
    review = session.get(OntologyExtractionReview, review_id)
    if review is None:
        raise HTTPException(status_code=404, detail="extraction review not found")
    verify_project_access(session, review.project_id, user, capability="ontology.build.read")
    return review


_DECISION_ERRORS = (
    ExtractionReviewNotFoundError,
    ExtractionReviewConflictError,
    UnknownReviewItemError,
)


def _decision_error(exc: Exception) -> HTTPException:
    if isinstance(exc, ExtractionReviewNotFoundError):
        return HTTPException(status_code=404, detail=str(exc))
    if isinstance(exc, ExtractionReviewConflictError):
        return HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc))
    return HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc))


def _audit(session: Session, user: AuthUser, review: OntologyExtractionReview, action: str) -> None:
    record_event(
        session=session,
        event_type=f"admin.ontology_extraction_review.{action}",
        actor=user,
        target_type="ontology_extraction_review",
        target_id=str(review.id),
        details={
            "project_id": str(review.project_id),
            "document_id": str(review.document_id),
            "status": review.status,
            "excluded": len(review.excluded or []),
        },
    )


def _decide(
    session: Session,
    review_id: uuid.UUID,
    *,
    user: AuthUser,
    decision: Literal["accept", "reject"],
    exclude: list[str],
    note: str | None,
) -> tuple[OntologyExtractionReview, set[uuid.UUID]]:
    """Decide one review; raises the service errors for the caller to map."""

    actor_id = parse_actor(user)
    review = pending_review_for_decision(session, review_id)
    if decision == "accept":
        contract_ids = accept_extraction_review(
            session, review, actor_id=actor_id, exclude=exclude, note=note
        )
    else:
        reject_extraction_review(session, review, actor_id=actor_id, note=note)
        contract_ids = set()
    _audit(session, user, review, decision)
    return review, contract_ids


def _queue_resolution(
    session: Session,
    user: AuthUser,
    accepted: list[OntologyExtractionReview],
    contract_ids: set[uuid.UUID],
) -> list[uuid.UUID]:
    """Queue resolution for what the accepted reviews wrote; returns the runs
    to enqueue once the caller has committed."""

    if not accepted:
        return []
    outcome = queue_resolution_runs(
        session,
        tenant_id=accepted[0].tenant_id,
        project_id=accepted[0].project_id,
        contract_ids=contract_ids,
        actor_id=parse_actor(user),
    )
    for review in accepted:
        review.result = {**(review.result or {}), "resolution": outcome.to_dict()}
        session.add(review)
    return outcome.queued_run_ids


@router.get("/settings", response_model=ExtractionReviewSettings)
def get_extraction_review_settings(
    project_id: uuid.UUID = Query(...),
    user: AuthUser = Depends(get_current_user),
) -> ExtractionReviewSettings:
    with get_session() as session:
        project = verify_project_access(session, project_id, user, capability="ontology.build.read")
        mode = project_extraction_review_mode(session, project.id)
        return ExtractionReviewSettings(project_id=project.id, mode=mode)


@router.put("/settings", response_model=ExtractionReviewSettings)
def update_extraction_review_settings(
    body: ExtractionReviewSettings,
    user: AuthUser = Depends(require_tenant_capability("tenant.ontology.manage")),
) -> ExtractionReviewSettings:
    with get_session() as session:
        project = verify_project_access(
            session, body.project_id, user, capability="ontology.build.read"
        )
        previous = project.extraction_review_mode
        project.extraction_review_mode = body.mode
        session.add(project)
        record_event(
            session=session,
            event_type="admin.ontology_extraction_review.settings",
            actor=user,
            target_type="project",
            target_id=str(project.id),
            details={"previous": previous, "mode": body.mode},
        )
        session.commit()
        return ExtractionReviewSettings(project_id=project.id, mode=body.mode)


@router.get("")
def list_reviews(
    project_id: uuid.UUID = Query(...),
    status_filter: ReviewStatus | None = Query(default=None, alias="status"),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    user: AuthUser = Depends(get_current_user),
) -> dict[str, Any]:
    with get_session() as session:
        project = verify_project_access(session, project_id, user, capability="ontology.data.read")
        page = list_extraction_reviews(
            session,
            tenant_id=project.tenant_id,
            project_id=project.id,
            status=status_filter,
            limit=limit,
            offset=offset,
        )
        return {"items": page.items, "total": page.total, "limit": limit, "offset": offset}


@router.post("/bulk")
def bulk_decide_reviews(
    body: ExtractionReviewBulk,
    user: AuthUser = Depends(require_tenant_capability("tenant.ontology.manage")),
) -> dict[str, Any]:
    """Decide many reviews of one project. Each commits on its own, so one
    failure does not undo the others; per-review failures are reported."""

    results: list[dict[str, Any]] = []
    accepted_ids: list[uuid.UUID] = []
    contract_ids: set[uuid.UUID] = set()
    with get_session() as session:
        verify_project_access(session, body.project_id, user, capability="ontology.build.read")
        for review_id in dict.fromkeys(body.ids):
            row = session.get(OntologyExtractionReview, review_id)
            if row is None or row.project_id != body.project_id:
                results.append({"id": str(review_id), "error": "extraction review not found"})
                continue
            try:
                review, needed = _decide(
                    session,
                    review_id,
                    user=user,
                    decision=body.decision,
                    exclude=[],
                    note=body.note,
                )
                session.commit()
            except _DECISION_ERRORS as exc:
                session.rollback()
                results.append({"id": str(review_id), "error": str(exc)})
                continue
            except Exception:  # noqa: BLE001 -- reported per review, logged in full
                # One document failing to persist (an embedding outage, a
                # constraint) must not hide the decisions already committed.
                session.rollback()
                logger.exception("extraction review %s %s failed", review_id, body.decision)
                # The exception can carry SQL and row values, so only the log has it.
                results.append(
                    {
                        "id": str(review_id),
                        "error": f"{body.decision} failed. Try again, or ask an operator to "
                        "check the server log.",
                    }
                )
                continue
            results.append({"id": str(review_id), "status": review.status})
            if body.decision == "accept":
                accepted_ids.append(review.id)
                contract_ids |= needed
        accepted = [
            accepted_review
            for accepted_id in accepted_ids
            if (accepted_review := session.get(OntologyExtractionReview, accepted_id)) is not None
        ]
        queued = _queue_resolution(session, user, accepted, contract_ids)
        session.commit()
    for run_id in queued:
        enqueue_entity_resolution_run(run_id=run_id)
    return {"results": results}


@router.get("/{review_id}")
def get_review(
    review_id: uuid.UUID,
    user: AuthUser = Depends(get_current_user),
) -> dict[str, Any]:
    with get_session() as session:
        review = session.get(OntologyExtractionReview, review_id)
        if review is None:
            raise HTTPException(status_code=404, detail="extraction review not found")
        verify_project_access(session, review.project_id, user, capability="ontology.data.read")
        return extraction_review_detail(session, review)


@router.post("/{review_id}/accept")
def accept_review(
    review_id: uuid.UUID,
    body: ExtractionReviewAccept,
    user: AuthUser = Depends(require_tenant_capability("tenant.ontology.manage")),
) -> dict[str, Any]:
    with get_session() as session:
        _review_or_404(session, review_id, user)
        try:
            review, contract_ids = _decide(
                session,
                review_id,
                user=user,
                decision="accept",
                exclude=body.exclude,
                note=body.note,
            )
        except _DECISION_ERRORS as exc:
            session.rollback()
            raise _decision_error(exc) from exc
        queued = _queue_resolution(session, user, [review], contract_ids)
        session.commit()
        summary = review_summary(session, review)
    for run_id in queued:
        enqueue_entity_resolution_run(run_id=run_id)
    return summary


@router.post("/{review_id}/reject")
def reject_review(
    review_id: uuid.UUID,
    body: ExtractionReviewReject,
    user: AuthUser = Depends(require_tenant_capability("tenant.ontology.manage")),
) -> dict[str, Any]:
    with get_session() as session:
        _review_or_404(session, review_id, user)
        try:
            review, _ = _decide(
                session, review_id, user=user, decision="reject", exclude=[], note=body.note
            )
        except _DECISION_ERRORS as exc:
            session.rollback()
            raise _decision_error(exc) from exc
        session.commit()
        return review_summary(session, review)


__all__ = ["router"]
