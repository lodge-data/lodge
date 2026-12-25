"""Durable approval and publication work for governed shared benchmarks."""

from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import AliasChoices
from pydantic import Field as ReadField
from sqlalchemy import Column, DateTime, Index, Text, text
from sqlmodel import Field, SQLModel

from backend.core.runtime import (
    RunLeaseMixin,
    RunStatusVocabulary,
    run_dispatch_activity_index,
    run_lease_activity_index,
)
from backend.models.base import TenantMixin, TimestampMixin, UUIDMixin

AGGREGATE_JOB_STATUSES = RunStatusVocabulary(
    queued=("queued",),
    running="running",
    stalled="stalled",
    failed="failed",
    terminal=("succeeded", "failed", "cancelled"),
)


class AggregateJob(UUIDMixin, TimestampMixin, TenantMixin, RunLeaseMixin, SQLModel, table=True):
    __tablename__ = "access_aggregate_jobs"
    __table_args__ = (
        run_lease_activity_index("access_aggregate_jobs", AGGREGATE_JOB_STATUSES),
        run_dispatch_activity_index("access_aggregate_jobs", AGGREGATE_JOB_STATUSES),
        Index(
            "uq_access_aggregate_jobs_active",
            "rule_id",
            unique=True,
            postgresql_where=text("status IN ('queued','running','stalled')"),
        ),
    )

    project_id: UUID = Field(index=True)
    rule_id: UUID = Field(index=True)
    version: int
    kind: str = Field(max_length=16)
    requested_by: UUID
    status: str = Field(default="queued", max_length=16)
    phase: str = Field(default="Waiting for a worker", max_length=128)
    progress: int = 0
    cancel_requested_at: datetime | None = Field(
        default=None, sa_column=Column(DateTime(timezone=True))
    )
    completed_at: datetime | None = Field(default=None, sa_column=Column(DateTime(timezone=True)))
    error_text: str | None = Field(default=None, sa_column=Column(Text))


class AggregateJobRead(SQLModel):
    model_config = {"from_attributes": True}

    id: UUID
    kind: Literal["approve", "release"]
    status: str
    phase: str
    progress: int
    version: int
    created_at: datetime
    started_at: datetime | None = ReadField(
        default=None, validation_alias=AliasChoices("started_at", "first_claimed_at")
    )
    finished_at: datetime | None = ReadField(
        default=None, validation_alias=AliasChoices("finished_at", "completed_at")
    )
    cancel_requested_at: datetime | None
    error_text: str | None
