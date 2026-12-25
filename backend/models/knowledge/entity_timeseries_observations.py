"""Direct, governed observations for sparse entity property timelines."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any, Optional

from sqlalchemy import CheckConstraint, Column, DateTime, ForeignKey, Index, Text
from sqlalchemy.dialects.postgresql import JSONB
from sqlmodel import Field, SQLModel

from backend.models.base import TenantMixin, TimestampMixin, UUIDMixin


class EntityTimeSeriesObservation(
    UUIDMixin,
    TimestampMixin,
    TenantMixin,
    SQLModel,
    table=True,
):
    """One directly-written point or validity interval for an entity property.

    Sparse/manual observations live here. Large or continuously refreshed series
    remain DataTable-backed through ``EntityTimeSeriesPropertyRef``.
    """

    __tablename__ = "entity_timeseries_observations"
    __table_args__ = (
        Index(
            "ix_entity_ts_observations_read",
            "entity_id",
            "property_name",
            "observed_at",
            "id",
        ),
        Index(
            "uq_entity_ts_observations_dedup",
            "entity_id",
            "property_name",
            "project_branch_id",
            "deduplication_key",
            unique=True,
            postgresql_nulls_not_distinct=True,
        ),
        Index("ix_entity_ts_observations_project", "project_id"),
        # Definition lookups: is any observation of this name in the project.
        Index("ix_entity_ts_observations_project_property", "project_id", "property_name"),
        Index("ix_entity_ts_observations_branch", "project_branch_id"),
        CheckConstraint(
            "value_type IN ('number', 'string', 'boolean', 'datetime')",
            name="ck_entity_ts_observations_value_type",
        ),
        CheckConstraint(
            "valid_from IS NULL OR valid_to IS NULL OR valid_from <= valid_to",
            name="ck_entity_ts_observations_valid_interval",
        ),
        CheckConstraint(
            "valid_to IS NULL OR valid_from IS NOT NULL",
            name="ck_entity_ts_observations_valid_to_requires_from",
        ),
    )

    project_id: uuid.UUID = Field(
        sa_column=Column(ForeignKey("projects.id", ondelete="CASCADE"), nullable=False)
    )
    project_branch_id: Optional[uuid.UUID] = Field(
        default=None,
        sa_column=Column(
            ForeignKey("project_branches.id", ondelete="CASCADE"),
            nullable=True,
        ),
    )
    entity_id: uuid.UUID = Field(
        sa_column=Column(ForeignKey("entities.id", ondelete="CASCADE"), nullable=False)
    )
    property_name: str = Field(max_length=256)
    observed_at: datetime = Field(
        sa_column=Column(DateTime(timezone=True), nullable=False)
    )
    valid_from: Optional[datetime] = Field(
        default=None,
        sa_column=Column(DateTime(timezone=True), nullable=True),
    )
    valid_to: Optional[datetime] = Field(
        default=None,
        sa_column=Column(DateTime(timezone=True), nullable=True),
    )
    value: Any = Field(sa_column=Column(JSONB, nullable=False))
    value_type: str = Field(max_length=16)
    deduplication_key: str = Field(max_length=64)
    evidence: str = Field(sa_column=Column(Text, nullable=False))
    source_locator: Optional[dict] = Field(default=None, sa_column=Column(JSONB))
    actor_id: Optional[uuid.UUID] = Field(
        default=None,
        sa_column=Column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
    )
