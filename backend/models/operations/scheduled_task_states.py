"""Persistent state for periodic scheduled tasks.

One row per task name. The scheduler (`backend/workers/scheduler.py`)
locks the row with SELECT FOR UPDATE SKIP LOCKED before running the
task, so multiple scheduler replicas can't double-run the same task.

Distinct from PipelineRun (which tracks per-invocation pipeline
state) and AuditLog (which records user-facing actions). This is
pure bookkeeping for the periodic-task registry.
"""

from __future__ import annotations

from datetime import datetime
from typing import Optional

from sqlalchemy import BigInteger, Column
from sqlmodel import Field, SQLModel

from backend.models.base import TenantMixin


class ScheduledTaskState(TenantMixin, SQLModel, table=True):
    __tablename__ = "scheduled_task_state"

    # Task name is the PK — one row per registered task name.
    task_name: str = Field(primary_key=True, max_length=128)

    last_run_at: Optional[datetime] = Field(default=None)
    last_status: Optional[str] = Field(default=None, max_length=16)
    # "queued" | "running" | "success" | "failure"

    last_error: Optional[str] = Field(default=None, max_length=2048)
    last_duration_ms: Optional[int] = Field(default=None)
    progress_phase: Optional[str] = Field(default=None, max_length=64)
    progress_message: Optional[str] = Field(default=None)
    progress_current: Optional[int] = Field(
        default=None,
        sa_column=Column(BigInteger, nullable=True),
    )
    progress_total: Optional[int] = Field(
        default=None,
        sa_column=Column(BigInteger, nullable=True),
    )
    progress_updated_at: Optional[datetime] = Field(default=None)
    cancel_requested_at: Optional[datetime] = Field(default=None)
    cron_override: Optional[str] = Field(default=None, max_length=64)
    enabled_override: Optional[bool] = Field(default=None)

    # Derived from the cron expression after each run. A null value
    # means "run on the next tick" — used for first-time scheduling
    # and for "run now" manual triggers.
    next_run_at: Optional[datetime] = Field(default=None, index=True)


class ScheduledTaskStateRead(SQLModel):
    """Shape returned by GET /admin/scheduled-tasks."""

    task_name: str
    description: str
    cron: str
    enabled: bool
    default_cron: str
    default_enabled: bool
    cron_override: Optional[str]
    enabled_override: Optional[bool]
    last_run_at: Optional[datetime]
    last_status: Optional[str]
    last_error: Optional[str]
    last_duration_ms: Optional[int]
    progress_phase: Optional[str]
    progress_message: Optional[str]
    progress_current: Optional[int]
    progress_total: Optional[int]
    progress_updated_at: Optional[datetime]
    cancel_requested_at: Optional[datetime]
    next_run_at: Optional[datetime]
