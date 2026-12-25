"""Durable project deletion requests, retained after the project disappears."""

import uuid
from datetime import datetime

from sqlalchemy import Column, Index, Text, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlmodel import Field, SQLModel

from backend.core.runtime.contract import (
    RunLeaseMixin,
    RunStatusVocabulary,
    run_dispatch_activity_index,
    run_lease_activity_index,
)
from backend.models.base import TenantMixin, TimestampMixin, UUIDMixin

DELETION_STATUSES = RunStatusVocabulary(
    queued=("queued",),
    running="running",
    stalled="stalled",
    failed="failed",
    terminal=("succeeded", "failed", "cancelled"),
    claimed_aliases=("cancelling",),
)
TERMINAL = frozenset({"succeeded", "failed", "cancelled"})


class ProjectDeletion(UUIDMixin, TimestampMixin, TenantMixin, RunLeaseMixin, SQLModel, table=True):
    __tablename__ = "project_deletions"
    __table_args__ = (
        run_lease_activity_index("project_deletions", DELETION_STATUSES),
        run_dispatch_activity_index("project_deletions", DELETION_STATUSES),
        Index(
            "uq_project_deletions_active",
            "target_project_id",
            unique=True,
            postgresql_where=text("status IN ('queued', 'running', 'stalled', 'cancelling')"),
        ),
    )

    target_project_id: uuid.UUID = Field(index=True)
    project_name: str = Field(max_length=512)
    requested_by: uuid.UUID = Field(index=True)
    principal: dict = Field(sa_column=Column(JSONB, nullable=False))
    status: str = Field(default="queued", max_length=32)
    phase: str = Field(default="Waiting for a worker", max_length=128)
    completed: int = 0
    total: int = 0
    cancel_requested: bool = False
    cancel_requested_at: datetime | None = None
    storage_manifest: dict = Field(default_factory=dict, sa_column=Column(JSONB, nullable=False))
    records_deleted: bool = False
    files_completed: int = Field(default=0, sa_column_kwargs={"server_default": "0"})
    tables_completed: int = Field(default=0, sa_column_kwargs={"server_default": "0"})
    database_pid: int | None = None
    error_text: str | None = Field(default=None, sa_column=Column(Text))
    completed_at: datetime | None = None


class ProjectDeletionRead(SQLModel):
    model_config = {"from_attributes": True}

    id: uuid.UUID
    target_project_id: uuid.UUID
    project_name: str
    status: str
    phase: str
    completed: int
    total: int
    cancel_requested: bool
    error_text: str | None
    records_deleted: bool
    created_at: datetime
    completed_at: datetime | None
