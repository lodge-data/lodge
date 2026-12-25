"""Append-only review decisions for immutable spatial transform claims."""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from typing import Any, Iterable

from sqlalchemy import case
from sqlalchemy.exc import IntegrityError
from sqlmodel import Session, col, select

from backend.models.knowledge.site_models import (
    SiteModelVersion,
    SpatialFrameTransform,
)
from backend.models.knowledge.spatial_transform_reviews import SpatialFrameTransformReview
from backend.modules.ontology.projection.contract import (
    REVIEW_STATUS_ACCEPTED,
    REVIEW_STATUS_PROPOSED,
    REVIEW_STATUS_REJECTED,
)

DECISION_ACCEPT = "accept"
DECISION_REJECT = "reject"
DECISION_REQUEST_REVISION = "request_revision"
REVIEW_DECISIONS = {
    DECISION_ACCEPT,
    DECISION_REJECT,
    DECISION_REQUEST_REVISION,
}


@dataclass(frozen=True)
class EffectiveTransformReview:
    status: str
    review: SpatialFrameTransformReview | None


def decision_review_status(decision: str) -> str:
    return {
        DECISION_ACCEPT: REVIEW_STATUS_ACCEPTED,
        DECISION_REJECT: REVIEW_STATUS_REJECTED,
        DECISION_REQUEST_REVISION: REVIEW_STATUS_PROPOSED,
    }[decision]


def latest_transform_review_decision_expression():
    return (
        select(SpatialFrameTransformReview.decision)
        .where(SpatialFrameTransformReview.transform_id == SpatialFrameTransform.id)
        .order_by(col(SpatialFrameTransformReview.decided_at).desc())
        .order_by(col(SpatialFrameTransformReview.id).desc())
        .limit(1)
        .correlate(SpatialFrameTransform)
        .scalar_subquery()
    )


def effective_review_status_expression():
    latest_decision = latest_transform_review_decision_expression()
    return case(
        (latest_decision == DECISION_ACCEPT, REVIEW_STATUS_ACCEPTED),
        (latest_decision == DECISION_REJECT, REVIEW_STATUS_REJECTED),
        (latest_decision == DECISION_REQUEST_REVISION, REVIEW_STATUS_PROPOSED),
        else_=SpatialFrameTransform.review_status,
    )


def effective_transform_reviews(
    session: Session,
    transforms: Iterable[SpatialFrameTransform],
) -> dict[uuid.UUID, EffectiveTransformReview]:
    rows = list(transforms)
    transform_ids = [row.id for row in rows]
    latest_by_transform: dict[uuid.UUID, SpatialFrameTransformReview] = {}
    if transform_ids:
        reviews = session.exec(
            select(SpatialFrameTransformReview)
            .where(col(SpatialFrameTransformReview.transform_id).in_(transform_ids))
            .order_by(col(SpatialFrameTransformReview.transform_id))
            .order_by(col(SpatialFrameTransformReview.decided_at).desc())
            .order_by(col(SpatialFrameTransformReview.id).desc())
        ).all()
        for review in reviews:
            latest_by_transform.setdefault(review.transform_id, review)
    return {
        row.id: EffectiveTransformReview(
            status=(
                decision_review_status(latest_by_transform[row.id].decision)
                if row.id in latest_by_transform
                else row.review_status
            ),
            review=latest_by_transform.get(row.id),
        )
        for row in rows
    }


def apply_effective_transform_reviews(
    session: Session,
    transforms: Iterable[SpatialFrameTransform],
) -> tuple[list[SpatialFrameTransform], dict[uuid.UUID, EffectiveTransformReview]]:
    rows = list(transforms)
    effective = effective_transform_reviews(session, rows)
    return (
        [
            row.model_copy(update={"review_status": effective[row.id].status})
            if effective[row.id].status != row.review_status
            else row
            for row in rows
        ],
        effective,
    )


def append_transform_review(
    session: Session,
    *,
    model: SiteModelVersion,
    transform: SpatialFrameTransform,
    request_id: uuid.UUID,
    decision: str,
    rationale: str,
    evidence: list[dict[str, Any]],
    reviewer_id: uuid.UUID | None,
) -> tuple[SpatialFrameTransformReview, bool]:
    """Append one review, returning an existing row for an idempotent retry."""

    rationale = rationale.strip()
    if not rationale:
        raise ValueError("spatial transform review rationale is required")

    def existing_request() -> SpatialFrameTransformReview | None:
        return session.exec(
            select(SpatialFrameTransformReview).where(
                col(SpatialFrameTransformReview.transform_id) == transform.id,
                col(SpatialFrameTransformReview.request_id) == request_id,
            )
        ).first()

    def validate_retry(existing: SpatialFrameTransformReview) -> None:
        if (
            existing.decision != decision
            or existing.rationale != rationale
            or existing.evidence != evidence
            or existing.reviewer_id != reviewer_id
        ):
            raise ValueError("request_id was already used with different review content")

    existing = existing_request()
    if existing is not None:
        validate_retry(existing)
        return existing, False
    if decision not in REVIEW_DECISIONS:
        raise ValueError("unsupported spatial transform review decision")
    if transform.site_model_id != model.id or transform.project_id != model.project_id:
        raise ValueError("spatial transform does not belong to this site model")
    if (
        transform.tenant_id != model.tenant_id
        or transform.project_branch_id != model.project_branch_id
    ):
        raise ValueError("spatial transform scope does not match this site model")
    review = SpatialFrameTransformReview(
        tenant_id=model.tenant_id,
        project_id=model.project_id,
        project_branch_id=model.project_branch_id,
        site_model_id=model.id,
        transform_id=transform.id,
        request_id=request_id,
        decision=decision,
        rationale=rationale,
        evidence=evidence,
        reviewer_id=reviewer_id,
    )
    try:
        with session.begin_nested():
            session.add(review)
            session.flush()
    except IntegrityError:
        winner = existing_request()
        if winner is None:
            raise
        validate_retry(winner)
        return winner, False
    return review, True


def serialize_transform_review(review: SpatialFrameTransformReview | None) -> dict[str, Any] | None:
    if review is None:
        return None
    return {
        "id": str(review.id),
        "decision": review.decision,
        "effective_status": decision_review_status(review.decision),
        "rationale": review.rationale,
        "evidence": review.evidence,
        "reviewer_id": str(review.reviewer_id) if review.reviewer_id else None,
        "decided_at": review.decided_at,
    }


__all__ = [
    "DECISION_ACCEPT",
    "DECISION_REJECT",
    "DECISION_REQUEST_REVISION",
    "EffectiveTransformReview",
    "append_transform_review",
    "apply_effective_transform_reviews",
    "decision_review_status",
    "effective_review_status_expression",
    "effective_transform_reviews",
    "latest_transform_review_decision_expression",
    "serialize_transform_review",
]
