"""Durable, cancellable evaluation of one pinned publication evidence bundle."""

import uuid
from datetime import datetime

from sqlalchemy import BigInteger, Column, ForeignKey, Text
from sqlmodel import Field, SQLModel

from backend.core.runtime import (
    RunLeaseMixin,
    RunStatusVocabulary,
    run_dispatch_activity_index,
    run_lease_activity_index,
)
from backend.models.base import TenantMixin, TimestampMixin, UUIDMixin

QUALIFICATION_STATUSES = RunStatusVocabulary(
    queued=("queued",),
    running="running",
    stalled="stalled",
    failed="failed",
    terminal=("completed", "failed", "cancelled"),
)


class ModelQualificationRun(
    UUIDMixin, TimestampMixin, TenantMixin, RunLeaseMixin, SQLModel, table=True
):
    __tablename__ = "model_qualification_runs"
    __table_args__ = (
        run_lease_activity_index(__tablename__, QUALIFICATION_STATUSES),
        run_dispatch_activity_index(__tablename__, QUALIFICATION_STATUSES),
    )

    project_id: uuid.UUID = Field(foreign_key="projects.id", ondelete="CASCADE")
    deployment_id: uuid.UUID
    model_version_id: uuid.UUID
    requested_by: uuid.UUID | None = Field(
        default=None, sa_column=Column(ForeignKey("users.id", ondelete="SET NULL"))
    )
    certification_file_id: uuid.UUID
    certification_sha256: str = Field(max_length=64)
    retry_of_id: uuid.UUID | None = Field(default=None)
    retry_key: uuid.UUID | None = Field(default=None)
    status: str = Field(default="queued", max_length=32)
    stage: str = Field(default="queued", sa_column=Column(Text, nullable=False))
    started_at: datetime | None = Field(default=None)
    completed_at: datetime | None = Field(default=None)
    cancel_requested_at: datetime | None = Field(default=None)
    cancel_requested_by: uuid.UUID | None = Field(
        default=None, sa_column=Column(ForeignKey("users.id", ondelete="SET NULL"))
    )
    error: str | None = Field(default=None, sa_column=Column(Text))
    result_sha256: str | None = Field(default=None, max_length=64)
    result_size_bytes: int | None = Field(default=None, sa_type=BigInteger)
    stage_units_done: int = Field(default=0, sa_type=BigInteger)
    stage_units_total: int | None = Field(default=None, sa_type=BigInteger)


class ModelQualificationRead(SQLModel):
    id: uuid.UUID
    deployment_id: uuid.UUID
    model_version_id: uuid.UUID
    requested_by: uuid.UUID | None
    retry_of_id: uuid.UUID | None
    status: str
    stage: str
    created_at: datetime
    started_at: datetime | None
    completed_at: datetime | None
    cancel_requested_at: datetime | None
    heartbeat_at: datetime | None
    progress_at: datetime | None
    deadline_at: datetime | None
    attempt_count: int
    work_units_done: int | None
    work_units_total: int | None
    stage_units_done: int | None
    stage_units_total: int | None
    failure_kind: str | None
    error: str | None
    error_detail: str | None = None
    error_detail_withheld: bool = False
    evidence_withheld: bool = False
