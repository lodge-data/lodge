"""Durable jobs for rebuilding database catalog rows from surviving artifacts."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any, Optional

from sqlalchemy import Column, ForeignKey, Text
from sqlalchemy.dialects.postgresql import JSONB
from sqlmodel import Field, SQLModel

from backend.models.base import TenantMixin, TimestampMixin, UUIDMixin

STATUS_QUEUED = "queued"
STATUS_RUNNING = "running"
STATUS_SUCCEEDED = "succeeded"
STATUS_FAILED = "failed"
STATUS_CANCELLING = "cancelling"
STATUS_CANCELLED = "cancelled"

TERMINAL_STATUSES = frozenset({STATUS_SUCCEEDED, STATUS_FAILED, STATUS_CANCELLED})


class ProjectArtifactRecovery(UUIDMixin, TimestampMixin, TenantMixin, SQLModel, table=True):
    """One auditable project-catalog recovery request.

    ``target_project_id`` intentionally has no foreign key: the project row is
    expected to be absent when the job is queued. The immutable manifest is
    retained after completion so an operator can prove exactly which surviving
    artifacts were reattached.
    """

    __tablename__ = "project_artifact_recoveries"

    target_project_id: uuid.UUID = Field(index=True)
    requested_by: uuid.UUID = Field(
        sa_column=Column(ForeignKey("users.id", ondelete="RESTRICT"), nullable=False)
    )
    status: str = Field(default=STATUS_QUEUED, max_length=32, index=True)
    manifest: dict[str, Any] = Field(sa_column=Column(JSONB, nullable=False))
    progress: dict[str, Any] = Field(
        default_factory=dict,
        sa_column=Column(JSONB, nullable=False, server_default="{}"),
    )
    result: Optional[dict[str, Any]] = Field(default=None, sa_column=Column(JSONB))
    error_text: Optional[str] = Field(default=None, sa_column=Column(Text))
    cancel_requested: bool = Field(default=False, index=True)
    started_at: Optional[datetime] = None
    completed_at: Optional[datetime] = None


class ProjectArtifactRecoveryRead(SQLModel):
    model_config = {"from_attributes": True}

    id: uuid.UUID
    target_project_id: uuid.UUID
    requested_by: uuid.UUID
    tenant_id: Optional[uuid.UUID]
    status: str
    progress: dict[str, Any]
    result: Optional[dict[str, Any]]
    error_text: Optional[str]
    cancel_requested: bool
    started_at: Optional[datetime]
    completed_at: Optional[datetime]
    created_at: datetime
    updated_at: datetime


__all__ = [
    "STATUS_CANCELLED",
    "STATUS_CANCELLING",
    "STATUS_FAILED",
    "STATUS_QUEUED",
    "STATUS_RUNNING",
    "STATUS_SUCCEEDED",
    "TERMINAL_STATUSES",
    "ProjectArtifactRecovery",
    "ProjectArtifactRecoveryRead",
]
