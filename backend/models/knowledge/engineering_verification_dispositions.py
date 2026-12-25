"""Append-only human dispositions for governed engineering verification."""

from __future__ import annotations

import uuid
from datetime import datetime, timezone
from typing import Any, Optional

from sqlalchemy import CheckConstraint, Column, DateTime, ForeignKey, Index, Text, func, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlmodel import Field, SQLModel

from backend.models.base import ProjectBranchMixin, TenantMixin, TimestampMixin, UUIDMixin


class EngineeringVerificationDisposition(
    UUIDMixin,
    TimestampMixin,
    TenantMixin,
    ProjectBranchMixin,
    SQLModel,
    table=True,
):
    """One immutable human decision against an exact verification assessment."""

    __tablename__ = "engineering_verification_dispositions"
    __table_args__ = (
        Index(
            "ix_engineering_verification_disposition_latest",
            "operation_run_id",
            "criterion_id",
            "decided_at",
            "id",
        ),
        Index(
            "uq_engineering_verification_disposition_request",
            "operation_run_id",
            "criterion_id",
            "request_id",
            "project_branch_id",
            unique=True,
            postgresql_nulls_not_distinct=True,
        ),
        Index(
            "ix_engineering_verification_dispositions_branch",
            "project_branch_id",
            postgresql_where=text("project_branch_id IS NOT NULL"),
        ),
        CheckConstraint(
            "decision IN ('accept','reject','request_revision')",
            name="ck_engineering_verification_disposition_decision",
        ),
        CheckConstraint(
            "length(trim(rationale)) > 0",
            name="ck_engineering_verification_disposition_rationale",
        ),
        CheckConstraint(
            "assessment_sha256 ~ '^[0-9a-f]{64}$'",
            name="ck_engineering_verification_disposition_assessment_hash",
        ),
        CheckConstraint(
            "jsonb_typeof(closures) = 'array'",
            name="ck_engineering_verification_disposition_closures",
        ),
        CheckConstraint(
            "jsonb_typeof(authority) = 'object'",
            name="ck_engineering_verification_disposition_authority",
        ),
    )

    project_id: uuid.UUID = Field(
        sa_column=Column(ForeignKey("projects.id", ondelete="CASCADE"), nullable=False, index=True)
    )
    operation_run_id: uuid.UUID = Field(
        sa_column=Column(
            ForeignKey("ontology_operation_runs.id", ondelete="CASCADE"),
            nullable=False,
            index=True,
        )
    )
    criterion_id: str = Field(max_length=128)
    request_id: uuid.UUID = Field(nullable=False)
    assessment_sha256: str = Field(max_length=64)
    decision: str = Field(max_length=24)
    rationale: str = Field(sa_column=Column(Text, nullable=False))
    closures: list[dict[str, Any]] = Field(
        default_factory=list,
        sa_column=Column(JSONB, nullable=False, server_default="[]"),
    )
    authority: dict[str, Any] = Field(sa_column=Column(JSONB, nullable=False))
    reviewer_id: Optional[uuid.UUID] = Field(
        default=None,
        sa_column=Column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True, index=True),
    )
    decided_at: datetime = Field(
        default_factory=lambda: datetime.now(timezone.utc),
        sa_column=Column(DateTime(timezone=True), nullable=False, server_default=func.now()),
    )


__all__ = ["EngineeringVerificationDisposition"]
