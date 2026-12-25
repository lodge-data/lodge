"""First-time product milestones already reported to analytics."""

from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import Column, DateTime, PrimaryKeyConstraint, String, func
from sqlmodel import Field, SQLModel


class AnalyticsMilestone(SQLModel, table=True):
    """One row per milestone a tenant or user has reached.

    ``subject_id`` is the tenant for workspace milestones (first data, first
    resolution, first app) and the user for ``first_login``. The primary key
    makes "first" exact across processes: only the insert that creates the row
    reports the event.
    """

    __tablename__ = "analytics_milestones"
    __table_args__ = (PrimaryKeyConstraint("subject_id", "milestone"),)

    subject_id: uuid.UUID
    milestone: str = Field(sa_column=Column(String(64), nullable=False))
    tenant_id: uuid.UUID = Field(index=True)
    reached_at: datetime = Field(
        sa_column=Column(DateTime(timezone=True), nullable=False, server_default=func.now())
    )


__all__ = ["AnalyticsMilestone"]
