"""PITR restore-drill tracking model (L03).

One row per drill attempt. ``status`` transitions from ``running``
to ``success`` or ``failure``. The row is durable for audit even
when the drill failed before reaching the verification step.

The wrapper that fills this table is in
``backend/core/ops/pitr_drill.py``; the CLI invocation is in
``backend/scripts/ops/pitr_restore_drill.py``.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Optional

from sqlmodel import Field, SQLModel

from backend.models.base import UUIDMixin, utcnow

STATUS_RUNNING = "running"
STATUS_QUEUED = "queued"
STATUS_SUCCESS = "success"
STATUS_FAILURE = "failure"
STATUS_CANCELLED = "cancelled"

SOURCE_MANUAL = "manual"
SOURCE_SCHEDULED = "scheduled"


class PitrRestoreDrill(UUIDMixin, SQLModel, table=True):
    __tablename__ = "pitr_restore_drills"

    started_at: datetime = Field(
        default_factory=utcnow,
        sa_column_kwargs={"nullable": False},
    )
    finished_at: Optional[datetime] = Field(default=None)
    status: str = Field(max_length=16, sa_column_kwargs={"nullable": False})
    target_time: Optional[datetime] = Field(default=None)
    base_backup_name: Optional[str] = Field(default=None, max_length=255)
    restored_alembic_revision: Optional[str] = Field(default=None, max_length=64)
    user_count: Optional[int] = Field(default=None)
    project_count: Optional[int] = Field(default=None)
    document_count: Optional[int] = Field(default=None)
    progress_phase: Optional[str] = Field(default=None, max_length=64)
    progress_message: Optional[str] = Field(default=None)
    progress_updated_at: Optional[datetime] = Field(default=None)
    error_text: Optional[str] = Field(default=None)
    actor_user_id: Optional[uuid.UUID] = Field(
        default=None,
        foreign_key="users.id",
    )
    source: str = Field(
        default=SOURCE_MANUAL,
        max_length=16,
        sa_column_kwargs={"nullable": False},
    )


class PitrRestoreDrillRead(SQLModel):
    """Read shape for the admin endpoint."""

    model_config = {"from_attributes": True}

    id: uuid.UUID
    started_at: datetime
    finished_at: Optional[datetime]
    status: str
    target_time: Optional[datetime]
    base_backup_name: Optional[str]
    restored_alembic_revision: Optional[str]
    user_count: Optional[int]
    project_count: Optional[int]
    document_count: Optional[int]
    progress_phase: Optional[str]
    progress_message: Optional[str]
    progress_updated_at: Optional[datetime]
    error_text: Optional[str]
    source: str


__all__ = [
    "SOURCE_MANUAL",
    "SOURCE_SCHEDULED",
    "STATUS_CANCELLED",
    "STATUS_FAILURE",
    "STATUS_QUEUED",
    "STATUS_RUNNING",
    "STATUS_SUCCESS",
    "PitrRestoreDrill",
    "PitrRestoreDrillRead",
]
