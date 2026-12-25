"""Durable, cancellable jobs that bring a project's entity embeddings current.

The ANN candidate lane blocks on ``entity_embeddings``. Entities ingested,
edited, or merged since the last refresh carry no current vector, so a
probabilistic resolution run either refuses outright (no ANN lane) or completes
while recording blind entities. Reconciling used to be reachable only from a
CLI script, which meant nobody working inside the product could prepare a run.

The work outlives an HTTP request (a large project embeds for minutes to
hours), so it is a queued worker job with a persisted status, operator-readable
progress, and a cooperative cancel flag the worker checks between embedding
batches.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any, Optional

from sqlalchemy import CheckConstraint, Column, DateTime, ForeignKey, Index, Text
from sqlalchemy.dialects.postgresql import JSONB
from sqlmodel import Field, SQLModel

from backend.models.base import ProjectBranchMixin, TenantMixin, TimestampMixin, UUIDMixin

EMBEDDING_RECONCILE_QUEUED = "queued"
EMBEDDING_RECONCILE_RUNNING = "running"
EMBEDDING_RECONCILE_SUCCEEDED = "succeeded"
EMBEDDING_RECONCILE_FAILED = "failed"
EMBEDDING_RECONCILE_CANCELLED = "cancelled"

EMBEDDING_RECONCILE_STATUSES = (
    EMBEDDING_RECONCILE_QUEUED,
    EMBEDDING_RECONCILE_RUNNING,
    EMBEDDING_RECONCILE_SUCCEEDED,
    EMBEDDING_RECONCILE_FAILED,
    EMBEDDING_RECONCILE_CANCELLED,
)
EMBEDDING_RECONCILE_TERMINAL_STATUSES = frozenset(
    {
        EMBEDDING_RECONCILE_SUCCEEDED,
        EMBEDDING_RECONCILE_FAILED,
        EMBEDDING_RECONCILE_CANCELLED,
    }
)


class EntityEmbeddingReconcileRun(
    UUIDMixin,
    TimestampMixin,
    TenantMixin,
    ProjectBranchMixin,
    SQLModel,
    table=True,
):
    """One project-wide embedding reconcile and everything it did."""

    __tablename__ = "entity_embedding_reconcile_runs"
    __table_args__ = (
        Index(
            "ix_entity_embedding_reconcile_project_status",
            "project_id",
            "status",
        ),
        CheckConstraint(
            "status IN ('queued','running','succeeded','failed','cancelled')",
            name="ck_entity_embedding_reconcile_status",
        ),
    )

    project_id: uuid.UUID = Field(
        sa_column=Column(ForeignKey("projects.id", ondelete="CASCADE"), nullable=False)
    )
    created_by: Optional[uuid.UUID] = Field(
        default=None,
        sa_column=Column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
    )
    status: str = Field(default=EMBEDDING_RECONCILE_QUEUED, max_length=24)
    #: Operator-readable stage plus per-contract counters, rewritten in place
    #: through a short side session so a poller sees movement while the job's
    #: own long transaction is still open.
    progress: dict[str, Any] = Field(
        default_factory=dict,
        sa_column=Column(JSONB, nullable=False, server_default="{}"),
    )
    #: Per-entity-type refresh stats for the contracts that were reconciled.
    results: dict[str, Any] = Field(
        default_factory=dict,
        sa_column=Column(JSONB, nullable=False, server_default="{}"),
    )
    error: Optional[str] = Field(default=None, sa_column=Column(Text))
    started_at: Optional[datetime] = Field(
        default=None, sa_column=Column(DateTime(timezone=True), nullable=True)
    )
    completed_at: Optional[datetime] = Field(
        default=None, sa_column=Column(DateTime(timezone=True), nullable=True)
    )
    cancel_requested_at: Optional[datetime] = Field(
        default=None, sa_column=Column(DateTime(timezone=True), nullable=True)
    )


__all__ = [
    "EMBEDDING_RECONCILE_CANCELLED",
    "EMBEDDING_RECONCILE_FAILED",
    "EMBEDDING_RECONCILE_QUEUED",
    "EMBEDDING_RECONCILE_RUNNING",
    "EMBEDDING_RECONCILE_STATUSES",
    "EMBEDDING_RECONCILE_SUCCEEDED",
    "EMBEDDING_RECONCILE_TERMINAL_STATUSES",
    "EntityEmbeddingReconcileRun",
]
