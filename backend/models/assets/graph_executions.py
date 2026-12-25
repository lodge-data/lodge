"""Durable retry queue for asset-graph executions."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Optional

from sqlalchemy import BigInteger, Column, DateTime, ForeignKey, Text, UniqueConstraint
from sqlalchemy.dialects.postgresql import JSONB
from sqlmodel import Field, SQLModel

from backend.models.base import TenantMixin, UUIDMixin, utcnow


class AssetGraphExecutionStatus:
    QUEUED = "queued"
    RUNNING = "running"
    SUCCEEDED = "succeeded"
    DEAD_LETTER = "dead_letter"
    CANCELLED = "cancelled"


class AssetGraphExecution(UUIDMixin, TenantMixin, SQLModel, table=True):
    """One pending, completed, or dead-lettered asset-graph dispatch.

    ``partition_key`` is nullable for unpartitioned assets. A partial
    uniqueness constraint is not portable through SQLModel metadata, so
    this table uses a tenant-aware sentinel ``dedupe_key`` to keep
    exactly one active row per asset/partition queue item.

    Every timestamp is ``timestamptz``. Dispatch compares them in Python with
    aware event times (``defer_sensor_execution``); a naive column holds the
    writer session's wall clock, which reads back as UTC only on a UTC
    database, so on any other one a processed event looked new for hours.
    """

    __tablename__ = "asset_graph_executions"
    __table_args__ = (
        UniqueConstraint(
            "dedupe_key",
            "project_branch_id",
            name="uq_asset_graph_execution_dedupe_key",
            postgresql_nulls_not_distinct=True,
        ),
    )

    project_branch_id: Optional[uuid.UUID] = Field(
        default=None,
        sa_column=Column(
            ForeignKey("project_branches.id", ondelete="CASCADE"),
            nullable=True,
            index=True,
        ),
    )
    asset_key: str = Field(max_length=128, index=True)
    partition_key: Optional[str] = Field(default=None, max_length=256, index=True)
    dedupe_key: str = Field(max_length=400, index=True)
    status: str = Field(default=AssetGraphExecutionStatus.QUEUED, max_length=32, index=True)
    attempts: int = Field(default=0, ge=0)
    max_attempts: int = Field(default=3, ge=1)
    source: str = Field(default="sensor", max_length=64)
    last_error: Optional[str] = Field(default=None, sa_column=Column(Text))
    created_at: datetime = Field(
        default_factory=utcnow,
        sa_column=Column(DateTime(timezone=True), nullable=False),
    )
    updated_at: datetime = Field(
        default_factory=utcnow,
        sa_column=Column(DateTime(timezone=True), nullable=False, onupdate=utcnow),
    )
    last_started_at: Optional[datetime] = Field(
        default=None, sa_column=Column(DateTime(timezone=True), nullable=True)
    )
    last_finished_at: Optional[datetime] = Field(
        default=None, sa_column=Column(DateTime(timezone=True), nullable=True)
    )
    last_trigger_event_at: Optional[datetime] = Field(
        default=None, sa_column=Column(DateTime(timezone=True), nullable=True, index=True)
    )
    # A trigger committed while this execution is running must survive graph
    # progress heartbeats and force one coalesced rerun at closeout.
    pending_trigger_event_at: Optional[datetime] = Field(
        default=None,
        sa_column=Column(DateTime(timezone=True), nullable=True),
    )
    next_attempt_at: datetime = Field(
        default_factory=utcnow,
        sa_column=Column(DateTime(timezone=True), nullable=False, index=True),
    )
    dead_lettered_at: Optional[datetime] = Field(
        default=None, sa_column=Column(DateTime(timezone=True), nullable=True, index=True)
    )
    cancel_requested_at: Optional[datetime] = Field(default=None)
    # Live graph-build telemetry is side-written so a long projection does not
    # hold the graph materialization transaction open just to be observable.
    stage: Optional[str] = Field(default=None, max_length=64)
    active_stage_started_at: Optional[datetime] = Field(default=None)
    active_stage_heartbeat_at: Optional[datetime] = Field(default=None)
    rows_processed: int = Field(
        default=0,
        ge=0,
        sa_column=Column(BigInteger, nullable=False, server_default="0"),
    )
    rows_total: int = Field(
        default=0,
        ge=0,
        sa_column=Column(BigInteger, nullable=False, server_default="0"),
    )
    telemetry: dict = Field(
        default_factory=dict,
        sa_column=Column(JSONB, nullable=False, server_default="{}"),
    )
    # First write-driven request of the current queue cycle. It bounds how far
    # later writes may push ``next_attempt_at`` (see network_graph_projection).
    debounce_started_at: Optional[datetime] = Field(
        default=None,
        sa_column=Column(DateTime(timezone=True), nullable=True),
    )


class AssetGraphExecutionRead(SQLModel):
    id: uuid.UUID
    tenant_id: Optional[uuid.UUID]
    asset_key: str
    partition_key: Optional[str]
    status: str
    attempts: int
    max_attempts: int
    source: str
    last_error: Optional[str]
    last_started_at: Optional[datetime]
    last_finished_at: Optional[datetime]
    last_trigger_event_at: Optional[datetime]
    pending_trigger_event_at: Optional[datetime]
    next_attempt_at: datetime
    dead_lettered_at: Optional[datetime]
    cancel_requested_at: Optional[datetime]
    stage: Optional[str]
    active_stage_started_at: Optional[datetime]
    active_stage_heartbeat_at: Optional[datetime]
    rows_processed: int
    rows_total: int
    telemetry: dict
    created_at: datetime
    updated_at: datetime
