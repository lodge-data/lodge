"""Durable current-state checks for governed engineering verification."""

from __future__ import annotations

import uuid
from datetime import datetime, timezone
from typing import Any

from sqlalchemy import CheckConstraint, Column, DateTime, ForeignKey, Index, func, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlmodel import Field, SQLModel

from backend.models.base import ProjectBranchMixin, TenantMixin, TimestampMixin, UUIDMixin


class EngineeringVerificationRefreshState(
    UUIDMixin,
    TimestampMixin,
    TenantMixin,
    ProjectBranchMixin,
    SQLModel,
    table=True,
):
    """Latest recomputed validity of one immutable verification assessment."""

    __tablename__ = "engineering_verification_refresh_states"
    __table_args__ = (
        Index(
            "uq_engineering_verification_refresh_state_run",
            "operation_run_id",
            "project_branch_id",
            unique=True,
            postgresql_nulls_not_distinct=True,
        ),
        Index(
            "ix_engineering_verification_refresh_due",
            "project_branch_id",
            "next_check_at",
        ),
        Index(
            "ix_engineering_verification_refresh_states_branch",
            "project_branch_id",
            postgresql_where=text("project_branch_id IS NOT NULL"),
        ),
        CheckConstraint(
            "status IN ('current','refresh_required')",
            name="ck_engineering_verification_refresh_status",
        ),
        CheckConstraint(
            "assessment_sha256 ~ '^[0-9a-f]{64}$'",
            name="ck_engineering_verification_refresh_assessment_hash",
        ),
        CheckConstraint(
            "refresh_fingerprint ~ '^[0-9a-f]{64}$'",
            name="ck_engineering_verification_refresh_fingerprint",
        ),
        CheckConstraint(
            "last_event_fingerprint IS NULL OR last_event_fingerprint ~ '^[0-9a-f]{64}$'",
            name="ck_engineering_verification_refresh_event_fingerprint",
        ),
        CheckConstraint(
            "jsonb_typeof(reasons) = 'array'",
            name="ck_engineering_verification_refresh_reasons",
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
    assessment_sha256: str = Field(max_length=64)
    refresh_fingerprint: str = Field(max_length=64)
    last_event_fingerprint: str | None = Field(default=None, max_length=64)
    status: str = Field(max_length=24)
    reasons: list[dict[str, Any]] = Field(
        default_factory=list,
        sa_column=Column(JSONB, nullable=False, server_default="[]"),
    )
    checked_at: datetime = Field(
        default_factory=lambda: datetime.now(timezone.utc),
        sa_column=Column(DateTime(timezone=True), nullable=False, server_default=func.now()),
    )
    next_check_at: datetime = Field(
        sa_column=Column(DateTime(timezone=True), nullable=False, index=True)
    )


__all__ = ["EngineeringVerificationRefreshState"]
