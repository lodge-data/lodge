"""Pipeline run tracking for enterprise operations.

Tracks any pipeline execution with checkpoint/resume, audit trail,
coverage metrics, and error logging. Works for document ingestion,
entity extraction, Drive sync, batch embedding, etc.
"""

import uuid
from datetime import datetime, timezone
from typing import Optional

from sqlalchemy import Column, ForeignKey, Text
from sqlalchemy.dialects.postgresql import JSONB
from sqlmodel import Field, SQLModel

from backend.models.base import TenantMixin, TimestampMixin, UUIDMixin


class PipelineRun(UUIDMixin, TimestampMixin, TenantMixin, SQLModel, table=True):
    __tablename__ = "pipeline_runs"

    project_id: uuid.UUID = Field(
        sa_column=Column(
            ForeignKey("projects.id", ondelete="CASCADE"),
            nullable=False,
            index=True,
        ),
    )
    pipeline_type: str = Field(max_length=64, index=True)
    job_id: Optional[uuid.UUID] = Field(default=None, index=True)

    # Progress
    status: str = Field(default="running", max_length=32, index=True)
    total_items: int = Field(default=0)
    processed_items: int = Field(default=0)
    skipped_items: int = Field(default=0)
    failed_items: int = Field(default=0)

    # Checkpoint for resume
    last_checkpoint: Optional[dict] = Field(default=None, sa_column=Column(JSONB))
    checkpoint_at: Optional[datetime] = Field(default=None)

    # Metrics
    metrics: dict = Field(default_factory=dict, sa_column=Column(JSONB))

    # Timing
    started_at: Optional[datetime] = Field(default=None)
    completed_at: Optional[datetime] = Field(default=None)
    elapsed_seconds: float = Field(default=0.0)

    # Error tracking
    error_log: list[dict] = Field(default_factory=list, sa_column=Column(JSONB))


class PipelineAuditEntry(UUIDMixin, TimestampMixin, TenantMixin, SQLModel, table=True):
    """Individual decision log for a pipeline run."""

    __tablename__ = "pipeline_audit"
    __branch_main_only__ = True

    run_id: uuid.UUID = Field(
        sa_column=Column(
            ForeignKey("pipeline_runs.id", ondelete="CASCADE"),
            nullable=False,
            index=True,
        ),
    )
    item_id: str = Field(max_length=512)
    action: str = Field(max_length=64, index=True)
    details: dict = Field(default_factory=dict, sa_column=Column(JSONB))
    reasoning: str = Field(default="", sa_column=Column(Text))
    timestamp: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))


class PipelineRunRead(SQLModel):
    id: uuid.UUID
    project_id: uuid.UUID
    pipeline_type: str
    status: str
    total_items: int
    processed_items: int
    skipped_items: int
    failed_items: int
    metrics: dict
    started_at: Optional[datetime]
    completed_at: Optional[datetime]
    elapsed_seconds: float
    error_log: list[dict]
