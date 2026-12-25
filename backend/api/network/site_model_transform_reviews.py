"""Evidence-backed review API for immutable spatial transform claims."""

from __future__ import annotations

import json
import uuid
from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field, model_validator
from sqlmodel import col, select

from backend.api.auth import get_current_user
from backend.api.deps import get_session, parse_actor
from backend.api.network.site_model_access import _load_site_model, _require_site_model_entities
from backend.core.auth.base import AuthUser
from backend.core.ops.audit_log import record_event
from backend.core.spatial.site_model_scope import site_model_child_query
from backend.models.knowledge.site_models import SpatialFrameTransform
from backend.models.knowledge.spatial_transform_reviews import SpatialFrameTransformReview
from backend.modules.ontology.spatial.transform_reviews import (
    append_transform_review,
    serialize_transform_review,
)

router = APIRouter()


class TransformReviewEvidence(BaseModel):
    kind: Literal["file", "document", "measurement", "operation_run", "external_reference"]
    summary: str = Field(min_length=1, max_length=1000)
    asset_id: uuid.UUID | None = None
    source_uri: str | None = Field(default=None, min_length=1, max_length=2048)
    locator: dict[str, Any] | None = None

    @model_validator(mode="after")
    def require_evidence_target(self) -> TransformReviewEvidence:
        self.summary = self.summary.strip()
        if not self.summary:
            raise ValueError("evidence summary must contain non-whitespace text")
        if self.source_uri is not None:
            self.source_uri = self.source_uri.strip()
            if not self.source_uri:
                raise ValueError("source URI must contain non-whitespace text")
        if self.asset_id is None and self.source_uri is None and not self.locator:
            raise ValueError("evidence must identify an asset, source URI, or source locator")
        if self.locator is not None and len(json.dumps(self.locator, sort_keys=True)) > 8000:
            raise ValueError("evidence source locator exceeds 8000 characters")
        return self


class TransformReviewRequest(BaseModel):
    request_id: uuid.UUID
    decision: Literal["accept", "reject", "request_revision"]
    rationale: str = Field(min_length=1, max_length=4000)
    evidence: list[TransformReviewEvidence] = Field(min_length=1, max_length=20)

    @model_validator(mode="after")
    def normalize_rationale(self) -> TransformReviewRequest:
        self.rationale = self.rationale.strip()
        if not self.rationale:
            raise ValueError("rationale must contain non-whitespace text")
        return self


def _visible_transform(session, *, model, project, transform_id):
    transform = session.exec(
        site_model_child_query(SpatialFrameTransform, model=model).where(
            col(SpatialFrameTransform.id) == transform_id
        )
    ).first()
    if transform is None:
        raise HTTPException(status_code=404, detail="Spatial transform not found")
    _require_site_model_entities(
        session,
        project=project,
        entity_ids={transform.child_entity_id, transform.parent_entity_id},
    )
    return transform


@router.get("/site-models/{model_id}/frame-transforms/{transform_id}/reviews")
def list_frame_transform_reviews(
    model_id: uuid.UUID,
    transform_id: uuid.UUID,
    limit: int = Query(default=50, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    user: AuthUser = Depends(get_current_user),
) -> dict[str, Any]:
    """Return one explicit page of append-only review history for a visible transform."""

    with get_session() as session:
        model, project, _capabilities = _load_site_model(
            session,
            model_id=model_id,
            user=user,
            required_capability="ontology.data.read",
        )
        transform = _visible_transform(
            session,
            model=model,
            project=project,
            transform_id=transform_id,
        )
        reviews = list(
            session.exec(
                select(SpatialFrameTransformReview)
                .where(col(SpatialFrameTransformReview.transform_id) == transform.id)
                .order_by(col(SpatialFrameTransformReview.decided_at).desc())
                .order_by(col(SpatialFrameTransformReview.id).desc())
                .offset(offset)
                .limit(limit + 1)
            ).all()
        )
        has_more = len(reviews) > limit
        page = reviews[:limit]
        return {
            "reviews": [serialize_transform_review(review) for review in page],
            "has_more": has_more,
            "next_offset": offset + limit if has_more else None,
        }


@router.post("/site-models/{model_id}/frame-transforms/{transform_id}/reviews")
def review_frame_transform(
    model_id: uuid.UUID,
    transform_id: uuid.UUID,
    request: TransformReviewRequest,
    user: AuthUser = Depends(get_current_user),
) -> dict[str, Any]:
    """Append an evidence-backed engineering review without mutating the source claim."""

    with get_session() as session:
        model, project, _capabilities = _load_site_model(
            session,
            model_id=model_id,
            user=user,
            required_capability="ontology.data.write",
        )
        transform = _visible_transform(
            session,
            model=model,
            project=project,
            transform_id=transform_id,
        )
        try:
            review, created = append_transform_review(
                session,
                model=model,
                transform=transform,
                request_id=request.request_id,
                decision=request.decision,
                rationale=request.rationale,
                evidence=[
                    item.model_dump(mode="json", exclude_none=True) for item in request.evidence
                ],
                reviewer_id=parse_actor(user),
            )
        except ValueError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        if created:
            record_event(
                session=session,
                event_type="geo.spatial_transform.review",
                actor=user,
                target_type="spatial_frame_transform",
                target_id=str(transform.id),
                details={
                    "project_id": str(project.id),
                    "site_model_id": str(model.id),
                    "review_id": str(review.id),
                    "decision": review.decision,
                },
                required=True,
            )
            session.commit()
        return {"created": created, "review": serialize_transform_review(review)}


__all__ = ["router"]
