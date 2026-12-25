"""One latest completed card refresh per entity, request and branch."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import Column, DateTime, ForeignKey, Index, Text
from sqlalchemy.dialects.postgresql import JSONB
from sqlmodel import Field, SQLModel

from backend.models.base import ProjectBranchMixin, TenantMixin, TimestampMixin, UUIDMixin


class EntityBriefSnapshot(
    UUIDMixin, TimestampMixin, TenantMixin, ProjectBranchMixin, SQLModel, table=True
):
    __tablename__ = "entity_brief_snapshots"
    __table_args__ = (
        Index(
            "uq_entity_brief_snapshot_request",
            "request_key",
            "project_branch_id",
            unique=True,
            postgresql_nulls_not_distinct=True,
        ),
        Index(
            "uq_entity_brief_snapshot_entity",
            "entity_id",
            "project_branch_id",
            unique=True,
            postgresql_nulls_not_distinct=True,
        ),
    )

    project_id: uuid.UUID = Field(
        sa_column=Column(ForeignKey("projects.id", ondelete="CASCADE"), nullable=False, index=True)
    )
    entity_id: uuid.UUID = Field(
        sa_column=Column(ForeignKey("entities.id", ondelete="CASCADE"), nullable=False, index=True)
    )
    request_key: str = Field(max_length=64)
    config_key: str = Field(max_length=64)
    as_of: datetime = Field(sa_column=Column(DateTime(timezone=True), nullable=False))
    #: The project's data version, and inputs it cannot see, when this was built.
    inputs_fence: str | None = Field(default=None, sa_column=Column(Text, nullable=True))
    #: The earliest instant a time window in the card turns over; none for a card
    #: that only a data change can alter.
    changes_at: datetime | None = Field(
        default=None, sa_column=Column(DateTime(timezone=True), nullable=True)
    )
    payload: dict[str, Any] = Field(sa_column=Column(JSONB, nullable=False))
