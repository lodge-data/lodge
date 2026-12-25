"""Durable, cancellable function previews."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import Column, ForeignKey, Index, Text
from sqlalchemy.dialects.postgresql import JSONB
from sqlmodel import Field, SQLModel

from backend.core.runtime import (
    RunLeaseMixin,
    RunStatusVocabulary,
    run_dispatch_activity_index,
    run_lease_activity_index,
)
from backend.models.base import ProjectBranchMixin, TenantMixin, TimestampMixin, UUIDMixin

FUNCTION_PREVIEW_STATUSES = RunStatusVocabulary(
    queued=("queued",),
    running="running",
    stalled="stalled",
    failed="failed",
    terminal=("succeeded", "failed", "cancelled"),
)


class FunctionPreviewRun(
    UUIDMixin, TimestampMixin, TenantMixin, ProjectBranchMixin, RunLeaseMixin, SQLModel, table=True
):
    __tablename__ = "function_preview_runs"
    __table_args__ = (
        run_lease_activity_index("function_preview_runs", FUNCTION_PREVIEW_STATUSES),
        run_dispatch_activity_index("function_preview_runs", FUNCTION_PREVIEW_STATUSES),
        Index("ix_function_preview_project", "project_id", "created_at"),
    )

    project_id: uuid.UUID = Field(
        sa_column=Column(ForeignKey("projects.id", ondelete="CASCADE"), nullable=False, index=True)
    )
    function_id: uuid.UUID = Field(
        sa_column=Column(
            ForeignKey("functions.id", ondelete="RESTRICT"), nullable=False, index=True
        )
    )
    requested_by: uuid.UUID = Field(
        sa_column=Column(ForeignKey("users.id", ondelete="RESTRICT"), nullable=False)
    )
    status: str = Field(default="queued", max_length=32)
    phase: str = Field(default="Waiting for a worker", max_length=128)
    source_code: str = Field(sa_column=Column(Text, nullable=False))
    function_snapshot: dict[str, Any] = Field(sa_column=Column(JSONB, nullable=False))
    settings: dict[str, Any] = Field(default_factory=dict, sa_column=Column(JSONB, nullable=False))
    inputs: list[dict[str, Any]] = Field(
        default_factory=list, sa_column=Column(JSONB, nullable=False)
    )
    result: dict[str, Any] | None = Field(default=None, sa_column=Column(JSONB(none_as_null=True)))
    error: str | None = Field(default=None, sa_column=Column(Text))
    cancel_requested_at: datetime | None = Field(default=None)
    completed_at: datetime | None = Field(default=None)
