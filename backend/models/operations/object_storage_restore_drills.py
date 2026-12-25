"""Object-storage restore-drill tracking model (L06).

Mirrors ``PitrRestoreDrill`` from L03 but for the blob layer. The
runner samples N documents with a non-null ``original_blob_key``,
attempts to read each one back from the configured object-storage
backend, and records per-key outcomes here.

The wrapper that fills this table is in
``backend/modules/object_storage/restore_drill.py``; the CLI lives
at ``backend/scripts/ops/object_storage_restore_drill.py``.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Optional

from sqlalchemy import Column
from sqlalchemy.dialects.postgresql import JSONB
from sqlmodel import Field, SQLModel

from backend.models.base import UUIDMixin, utcnow

STATUS_RUNNING = "running"
STATUS_QUEUED = "queued"
STATUS_SUCCESS = "success"
STATUS_FAILURE = "failure"
STATUS_CANCELLED = "cancelled"

SOURCE_MANUAL = "manual"
SOURCE_SCHEDULED = "scheduled"


class ObjectStorageRestoreDrill(UUIDMixin, SQLModel, table=True):
    __tablename__ = "object_storage_restore_drills"

    started_at: datetime = Field(
        default_factory=utcnow,
        sa_column_kwargs={"nullable": False},
    )
    finished_at: Optional[datetime] = Field(default=None)
    status: str = Field(max_length=16, sa_column_kwargs={"nullable": False})
    sample_size: Optional[int] = Field(default=None)
    success_count: Optional[int] = Field(default=None)
    failure_count: Optional[int] = Field(default=None)
    progress_phase: Optional[str] = Field(default=None, max_length=64)
    progress_message: Optional[str] = Field(default=None)
    progress_updated_at: Optional[datetime] = Field(default=None)
    failed_keys: Optional[list[dict]] = Field(
        default=None,
        sa_column=Column(JSONB),
    )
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


class ObjectStorageRestoreDrillRead(SQLModel):
    """Read shape for the admin endpoint."""

    model_config = {"from_attributes": True}

    id: uuid.UUID
    started_at: datetime
    finished_at: Optional[datetime]
    status: str
    sample_size: Optional[int]
    success_count: Optional[int]
    failure_count: Optional[int]
    progress_phase: Optional[str]
    progress_message: Optional[str]
    progress_updated_at: Optional[datetime]
    failed_keys: Optional[list[dict]]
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
    "ObjectStorageRestoreDrill",
    "ObjectStorageRestoreDrillRead",
]
