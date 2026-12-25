"""Immutable model-card revisions and their captured governance evidence."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any, Optional

from sqlalchemy import CheckConstraint, Column, DateTime, ForeignKey, Index, Text
from sqlalchemy.dialects.postgresql import JSONB
from sqlmodel import Field, SQLModel, UniqueConstraint

from backend.models.base import ProjectBranchMixin, TenantMixin, TimestampMixin, UUIDMixin


class ModelCardRevision(
    UUIDMixin,
    TimestampMixin,
    TenantMixin,
    ProjectBranchMixin,
    SQLModel,
    table=True,
):
    """One immutable operator-authored card plus a point-in-time evidence snapshot."""

    __tablename__ = "model_card_revisions"
    __table_args__ = (
        UniqueConstraint(
            "model_id",
            "model_version_id",
            "revision",
            "project_branch_id",
            name="uq_model_card_revisions_number",
            postgresql_nulls_not_distinct=True,
        ),
        CheckConstraint(
            "review_status IN ('draft','in_review','approved')",
            name="ck_model_card_revisions_review_status",
        ),
        CheckConstraint(
            "risk_rating IN ('low','medium','high','critical')",
            name="ck_model_card_revisions_risk_rating",
        ),
        Index("ix_model_card_revisions_model_created", "model_id", "created_at"),
        Index("ix_model_card_revisions_version", "model_version_id", "revision"),
    )

    model_id: uuid.UUID = Field(
        sa_column=Column(ForeignKey("model_assets.id", ondelete="CASCADE"), nullable=False)
    )
    model_version_id: Optional[uuid.UUID] = Field(
        default=None,
        sa_column=Column(ForeignKey("model_versions.id", ondelete="CASCADE"), nullable=True),
    )
    project_id: uuid.UUID = Field(
        sa_column=Column(ForeignKey("projects.id", ondelete="CASCADE"), nullable=False)
    )
    revision: int = Field(ge=1)
    review_status: str = Field(default="draft", max_length=32)
    risk_rating: str = Field(default="medium", max_length=16)
    summary: str = Field(sa_column=Column(Text, nullable=False))
    intended_uses: list[str] = Field(sa_column=Column(JSONB, nullable=False))
    out_of_scope_uses: list[str] = Field(sa_column=Column(JSONB, nullable=False))
    limitations: list[str] = Field(sa_column=Column(JSONB, nullable=False))
    ethical_considerations: list[str] = Field(sa_column=Column(JSONB, nullable=False))
    owners: list[str] = Field(sa_column=Column(JSONB, nullable=False))
    review_notes: Optional[str] = Field(default=None, sa_column=Column(Text))
    # The version's technical documentation (Markdown): what it does, how to run it, inputs and
    # outputs, evaluation, failure modes. Uploaded bundles supply it as MODEL_CARD.md.
    documentation_markdown: Optional[str] = Field(default=None, sa_column=Column(Text))
    tags: list[str] = Field(sa_column=Column(JSONB, nullable=False))
    evidence_snapshot: dict[str, Any] = Field(sa_column=Column(JSONB, nullable=False))
    created_by: uuid.UUID = Field(
        sa_column=Column(ForeignKey("users.id", ondelete="RESTRICT"), nullable=False)
    )
    approved_by: Optional[uuid.UUID] = Field(
        default=None,
        sa_column=Column(ForeignKey("users.id", ondelete="RESTRICT"), nullable=True),
    )
    approved_at: Optional[datetime] = Field(
        default=None,
        sa_column=Column(DateTime(timezone=True), nullable=True),
    )


__all__ = ["ModelCardRevision"]
