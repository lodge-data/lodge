"""Commit-ordered outbox rows for project operational-map invalidations."""

from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import BigInteger, Column, DateTime, ForeignKey, Index, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlmodel import Field, SQLModel

from backend.models.base import TenantMixin, utcnow


class OperationalMapEvent(TenantMixin, SQLModel, table=True):
    __tablename__ = "operational_map_events"
    __table_args__ = (
        Index(
            "ix_operational_map_events_scope_sequence",
            "project_id",
            "project_branch_id",
            "sequence",
        ),
        Index(
            "uq_operational_map_events_domain_event_branch",
            "domain_event_id",
            "project_branch_id",
            unique=True,
            postgresql_nulls_not_distinct=True,
        ),
    )

    sequence: int | None = Field(
        default=None,
        sa_column=Column(BigInteger, primary_key=True, autoincrement=True),
    )
    domain_event_id: uuid.UUID = Field(
        sa_column=Column(
            ForeignKey("domain_events.id", ondelete="CASCADE"),
            nullable=False,
        )
    )
    project_id: uuid.UUID = Field(
        sa_column=Column(
            ForeignKey("projects.id", ondelete="CASCADE"),
            nullable=False,
            index=True,
        )
    )
    project_branch_id: uuid.UUID | None = Field(
        default=None,
        sa_column=Column(
            ForeignKey("project_branches.id", ondelete="CASCADE"),
            nullable=True,
            index=True,
        ),
    )
    topics: list[str] = Field(sa_column=Column(JSONB, nullable=False))
    recorded_at: datetime = Field(
        default_factory=utcnow,
        sa_column=Column(
            DateTime(timezone=True),
            nullable=False,
            server_default=text("CURRENT_TIMESTAMP"),
        ),
    )


__all__ = ["OperationalMapEvent"]
