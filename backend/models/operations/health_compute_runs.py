"""Durable health-compute run and batch models."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any, Optional

from sqlalchemy import Column, Index
from sqlalchemy.dialects.postgresql import JSONB
from sqlmodel import Field, SQLModel

from backend.models.base import TimestampMixin, UUIDMixin

STATUS_QUEUED = "queued"
STATUS_PLANNING = "planning"
STATUS_RUNNING = "running"
STATUS_SUCCESS = "success"
STATUS_FAILURE = "failure"
STATUS_CANCELLED = "cancelled"

SOURCE_MANUAL = "manual"
SOURCE_SCHEDULED = "scheduled"


class HealthComputeRun(UUIDMixin, TimestampMixin, SQLModel, table=True):
    __tablename__ = "health_compute_runs"
    __table_args__ = (
        Index("ix_health_compute_runs_status_created", "status", "created_at"),
    )

    source: str = Field(
        default=SOURCE_MANUAL,
        max_length=16,
        sa_column_kwargs={"nullable": False},
    )
    status: str = Field(
        default=STATUS_QUEUED,
        max_length=16,
        sa_column_kwargs={"nullable": False},
    )
    requested_by: Optional[uuid.UUID] = Field(default=None, foreign_key="users.id")
    started_at: Optional[datetime] = Field(default=None)
    finished_at: Optional[datetime] = Field(default=None)
    total_batches: int = Field(default=0, sa_column_kwargs={"nullable": False})
    queued_batches: int = Field(default=0, sa_column_kwargs={"nullable": False})
    running_batches: int = Field(default=0, sa_column_kwargs={"nullable": False})
    succeeded_batches: int = Field(default=0, sa_column_kwargs={"nullable": False})
    failed_batches: int = Field(default=0, sa_column_kwargs={"nullable": False})
    total_assets: int = Field(default=0, sa_column_kwargs={"nullable": False})
    processed_assets: int = Field(default=0, sa_column_kwargs={"nullable": False})
    failed_assets: int = Field(default=0, sa_column_kwargs={"nullable": False})
    progress_message: Optional[str] = Field(default=None)
    error_text: Optional[str] = Field(default=None)


class HealthComputeBatch(UUIDMixin, TimestampMixin, SQLModel, table=True):
    __tablename__ = "health_compute_batches"
    __table_args__ = (
        Index("ix_health_compute_batches_run_status", "run_id", "status", "batch_index"),
    )

    run_id: uuid.UUID = Field(foreign_key="health_compute_runs.id", index=True)
    batch_index: int = Field(sa_column_kwargs={"nullable": False})
    status: str = Field(
        default=STATUS_QUEUED,
        max_length=16,
        sa_column_kwargs={"nullable": False},
    )
    asset_refs: list[dict[str, Any]] = Field(
        default_factory=list,
        sa_column=Column(JSONB, nullable=False),
    )
    total_assets: int = Field(default=0, sa_column_kwargs={"nullable": False})
    processed_assets: int = Field(default=0, sa_column_kwargs={"nullable": False})
    failed_assets: int = Field(default=0, sa_column_kwargs={"nullable": False})
    started_at: Optional[datetime] = Field(default=None)
    finished_at: Optional[datetime] = Field(default=None)
    error_text: Optional[str] = Field(default=None)


class HealthComputeRunRead(SQLModel):
    model_config = {"from_attributes": True}

    id: uuid.UUID
    source: str
    status: str
    requested_by: Optional[uuid.UUID]
    created_at: datetime
    updated_at: datetime
    started_at: Optional[datetime]
    finished_at: Optional[datetime]
    total_batches: int
    queued_batches: int
    running_batches: int
    succeeded_batches: int
    failed_batches: int
    total_assets: int
    processed_assets: int
    failed_assets: int
    progress_message: Optional[str]
    error_text: Optional[str]
