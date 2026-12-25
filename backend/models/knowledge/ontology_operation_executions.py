"""Technical dispatch and lease records for worker-backed operations."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any, Optional

from sqlalchemy import CheckConstraint, Column, DateTime, ForeignKey, Index, Text, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlmodel import Field, SQLModel

from backend.core.runtime import (
    RunLeaseMixin,
    RunStatusVocabulary,
    run_dispatch_activity_index,
    run_lease_activity_index,
)
from backend.models.base import TenantMixin, TimestampMixin, UUIDMixin

OPERATION_EXECUTION_STATUSES = RunStatusVocabulary(
    queued=("queued",),
    running="running",
    stalled="stalled",
    failed="failed",
    terminal=("succeeded", "failed", "cancelled"),
)


class OntologyOperationExecution(
    UUIDMixin,
    TimestampMixin,
    TenantMixin,
    RunLeaseMixin,
    SQLModel,
    table=True,
):
    """Durable worker ownership for one worker-backed operation run."""

    __tablename__ = "ontology_operation_executions"
    __table_args__ = (
        CheckConstraint(
            "status IN ('queued','running','stalled','succeeded','failed','cancelled')",
            name="ck_ontology_operation_execution_status",
        ),
        CheckConstraint(
            "attempt_limit > 0",
            name="ck_ontology_operation_execution_attempt_limit",
        ),
        Index("uq_ontology_operation_execution_run", "operation_run_id", unique=True),
        Index(
            "ix_ontology_operation_execution_project_status",
            "tenant_id",
            "project_id",
            "status",
        ),
        Index(
            "ix_ontology_operation_execution_branch",
            "project_branch_id",
            postgresql_where=text("project_branch_id IS NOT NULL"),
        ),
        run_lease_activity_index(
            "ontology_operation_executions",
            OPERATION_EXECUTION_STATUSES,
        ),
        run_dispatch_activity_index(
            "ontology_operation_executions",
            OPERATION_EXECUTION_STATUSES,
        ),
    )

    project_id: uuid.UUID = Field(
        sa_column=Column(ForeignKey("projects.id", ondelete="CASCADE"), nullable=False, index=True)
    )
    operation_run_id: uuid.UUID = Field(
        sa_column=Column(
            ForeignKey("ontology_operation_runs.id", ondelete="CASCADE"),
            nullable=False,
        )
    )
    adapter: str = Field(max_length=64)
    status: str = Field(default="queued", max_length=32)
    stage: str = Field(default="queued", max_length=128)
    error: Optional[str] = Field(default=None, sa_column=Column(Text))
    completed_at: Optional[datetime] = Field(
        default=None,
        sa_column=Column(DateTime(timezone=True), nullable=True),
    )
    cancel_requested_at: Optional[datetime] = Field(
        default=None,
        sa_column=Column(DateTime(timezone=True), nullable=True),
    )
    remote_task_id: Optional[str] = Field(default=None, max_length=255)
    attempt_limit: int = Field(default=3, ge=1)
    checkpoint: dict[str, Any] = Field(
        default_factory=dict,
        sa_column=Column(JSONB, nullable=False, server_default="{}"),
    )
    project_branch_id: Optional[uuid.UUID] = Field(
        default=None,
        sa_column=Column(
            ForeignKey("project_branches.id", ondelete="CASCADE"),
            nullable=True,
        ),
    )


__all__ = ["OPERATION_EXECUTION_STATUSES", "OntologyOperationExecution"]
