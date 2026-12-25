"""One row per cardless Growth trial ever started (``backend.modules.billing.growth_trial``).

The row is what keeps a trial to one per organization and one per email:
``tenant_id`` and ``email`` are each unique, and the row outlives the
organization (its tenant link becomes NULL when the organization is
deleted), so deleting an organization and signing up again with the same
email does not start a second trial.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Optional

from sqlalchemy import CheckConstraint, Column, DateTime, ForeignKey, Index
from sqlalchemy.dialects.postgresql import UUID as PG_UUID
from sqlmodel import Field, SQLModel

from backend.models.base import UUIDMixin

#: How a trial ended: the organization chose a plan, or moved to Free when it ran out.
GROWTH_TRIAL_OUTCOMES: tuple[str, ...] = ("upgraded", "moved_to_free", "organization_deleted")


class GrowthTrial(UUIDMixin, SQLModel, table=True):
    __tablename__ = "growth_trials"
    __table_args__ = (
        Index("uq_growth_trials_tenant", "tenant_id", unique=True),
        Index("uq_growth_trials_email", "email", unique=True),
        Index("ix_growth_trials_running", "ends_at", postgresql_where="ended_at IS NULL"),
        CheckConstraint(
            "outcome IS NULL OR outcome IN ('upgraded', 'moved_to_free', 'organization_deleted')",
            name="ck_growth_trials_outcome",
        ),
        CheckConstraint(
            "(ended_at IS NULL) = (outcome IS NULL)", name="ck_growth_trials_ended_outcome"
        ),
    )

    # NULL once the organization is deleted; the row still holds the email.
    tenant_id: Optional[uuid.UUID] = Field(
        default=None,
        sa_column=Column(
            PG_UUID(as_uuid=True), ForeignKey("tenants.id", ondelete="SET NULL"), nullable=True
        ),
    )
    # The inbox of the administrator who started the trial: their email
    # lowercased, without a +tag, and for Gmail without dots
    # (``growth_trial.trial_email_key``), so address variants share one trial.
    email: str = Field(max_length=320)
    started_at: datetime = Field(sa_column=Column(DateTime(timezone=True), nullable=False))
    ends_at: datetime = Field(sa_column=Column(DateTime(timezone=True), nullable=False))
    ended_at: Optional[datetime] = Field(default=None, sa_column=Column(DateTime(timezone=True)))
    outcome: Optional[str] = Field(default=None, max_length=24)


__all__ = ["GROWTH_TRIAL_OUTCOMES", "GrowthTrial"]
