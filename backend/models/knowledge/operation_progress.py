"""Out-of-band progress rows for long-running ontology operations.

Operations like revision activation run inside one transaction, so any
progress they write through their own session is invisible to pollers
until commit. Progress rows are therefore written through a SEPARATE
engine connection with immediate commits — one row per operation,
updated in place as stages advance.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Optional

from sqlalchemy import Column, DateTime, Index, UniqueConstraint
from sqlmodel import Field, SQLModel

from backend.models.base import ProjectBranchMixin, TenantMixin, TimestampMixin, UUIDMixin

OPERATION_PROGRESS_RUNNING = "running"
OPERATION_PROGRESS_COMPLETED = "completed"
OPERATION_PROGRESS_FAILED = "failed"
OPERATION_PROGRESS_CANCELLED = "cancelled"


class OperationProgress(
    UUIDMixin, TimestampMixin, TenantMixin, ProjectBranchMixin, SQLModel, table=True
):
    __tablename__ = "operation_progress"
    __table_args__ = (
        UniqueConstraint(
            "operation_kind",
            "operation_id",
            "project_branch_id",
            name="uq_operation_progress_operation",
            postgresql_nulls_not_distinct=True,
        ),
        Index(
            "ix_operation_progress_scope",
            "tenant_id",
            "project_id",
            "operation_kind",
        ),
    )

    # Deliberately NOT a foreign key: progress rows are written through a
    # separate connection that cannot see rows the operation's own open
    # transaction created, and observability must never fail the operation.
    project_id: Optional[uuid.UUID] = Field(default=None)
    operation_kind: str = Field(max_length=64)
    operation_id: uuid.UUID
    status: str = Field(default=OPERATION_PROGRESS_RUNNING, max_length=32)
    stage: str = Field(default="", max_length=128)
    stages_completed: int = Field(default=0)
    detail: str = Field(default="", max_length=512)
    completed_at: Optional[datetime] = Field(
        default=None, sa_column=Column(DateTime(timezone=True), nullable=True)
    )
