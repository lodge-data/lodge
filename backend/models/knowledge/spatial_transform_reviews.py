"""Append-only engineering review records for spatial transform claims."""

from __future__ import annotations

import uuid
from datetime import datetime, timezone
from typing import Any, Optional

from sqlalchemy import CheckConstraint, Column, DateTime, ForeignKey, Index, Text, func
from sqlalchemy.dialects.postgresql import JSONB
from sqlmodel import Field, SQLModel

from backend.models.base import ProjectBranchMixin, TenantMixin, TimestampMixin, UUIDMixin


class SpatialFrameTransformReview(
    UUIDMixin,
    TimestampMixin,
    TenantMixin,
    ProjectBranchMixin,
    SQLModel,
    table=True,
):
    """Append-only engineering review of one immutable frame-transform claim."""

    __tablename__ = "spatial_frame_transform_reviews"
    __table_args__ = (
        Index(
            "ix_spatial_frame_transform_review_latest",
            "transform_id",
            "decided_at",
            "id",
        ),
        Index(
            "uq_spatial_frame_transform_review_request",
            "transform_id",
            "request_id",
            "project_branch_id",
            unique=True,
            postgresql_nulls_not_distinct=True,
        ),
        CheckConstraint(
            "decision IN ('accept','reject','request_revision')",
            name="ck_spatial_frame_transform_review_decision",
        ),
        CheckConstraint(
            "length(trim(rationale)) > 0",
            name="ck_spatial_frame_transform_review_rationale",
        ),
        CheckConstraint(
            "jsonb_typeof(evidence) = 'array' AND jsonb_array_length(evidence) > 0",
            name="ck_spatial_frame_transform_review_evidence",
        ),
    )

    project_id: uuid.UUID = Field(
        sa_column=Column(ForeignKey("projects.id", ondelete="CASCADE"), nullable=False)
    )
    site_model_id: uuid.UUID = Field(
        sa_column=Column(ForeignKey("site_model_versions.id", ondelete="CASCADE"), nullable=False)
    )
    transform_id: uuid.UUID = Field(
        sa_column=Column(
            ForeignKey("spatial_frame_transforms.id", ondelete="CASCADE"), nullable=False
        )
    )
    request_id: uuid.UUID = Field(nullable=False)
    decision: str = Field(max_length=24)
    rationale: str = Field(sa_column=Column(Text, nullable=False))
    evidence: list[dict[str, Any]] = Field(sa_column=Column(JSONB, nullable=False))
    reviewer_id: Optional[uuid.UUID] = Field(
        default=None,
        sa_column=Column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
    )
    decided_at: datetime = Field(
        default_factory=lambda: datetime.now(timezone.utc),
        sa_column=Column(DateTime(timezone=True), nullable=False, server_default=func.now()),
    )


__all__ = ["SpatialFrameTransformReview"]
