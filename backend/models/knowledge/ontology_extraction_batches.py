"""Batch records for foundry-style entity extraction at scale.

One row per "run extraction over this corpus" job. The batch is an
ORCHESTRATOR on top of the per-document ``entities`` @asset: each document is
extracted by the same code the sensor dispatch calls
(``dispatch_single_asset("entities", ...)``), so persistence, Phase-4 learned
resolution, and projection-run observability come for free. The batch only owns
cross-document parallelism, progress accounting, and pause/resume/cancel.

Resumability lives in the ``ontology_extraction_batch_documents`` child table:
one row per finished document carrying its terminal status. The runner is
idempotent and re-entrant, so a resume (or a worker restart) recomputes the
pending set as ``resolved-scope`` minus documents that already ``succeeded`` or
were ``skipped`` -- documents that ``failed`` (or were rate-limited) are
re-attempted. The child table replaces the old ``processed_document_ids`` JSONB
array, which both dropped failed docs on resume and rewrote O(N) ids on every
completion (O(N^2) writes over a batch).

``runner_token`` fences the batch to a single live runner: a runner claims the
batch by writing a fresh token under a row lock (``SELECT ... FOR UPDATE`` then
``UPDATE``) and then gates every progress write on ``runner_token = :token`` so a
second runner that took the batch over (after a stale heartbeat) cannot
double-drain it.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any, Optional

from sqlalchemy import (
    CheckConstraint,
    Column,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.dialects.postgresql import UUID as PgUUID
from sqlmodel import Field, SQLModel

from backend.models.base import TenantMixin, TimestampMixin, UUIDMixin

# Per-document terminal outcomes recorded in the child table. ``succeeded`` and
# ``skipped`` (already-fresh) documents are done; ``failed`` (including
# rate-limited) documents are re-attempted on the next resume.
BATCH_DOCUMENT_SUCCEEDED = "succeeded"
BATCH_DOCUMENT_FAILED = "failed"
BATCH_DOCUMENT_SKIPPED = "skipped"

BATCH_DOCUMENT_STATUSES: tuple[str, ...] = (
    BATCH_DOCUMENT_SUCCEEDED,
    BATCH_DOCUMENT_FAILED,
    BATCH_DOCUMENT_SKIPPED,
)
# The statuses that count a document as done (removed from the resume pending
# set). A ``failed`` row is intentionally excluded so it is re-attempted.
BATCH_DOCUMENT_DONE_STATUSES: frozenset[str] = frozenset(
    {BATCH_DOCUMENT_SUCCEEDED, BATCH_DOCUMENT_SKIPPED}
)

# Batch lifecycle states. ``paused`` is reachable both by an operator pause and
# by the rate-limit circuit breaker; the runner distinguishes them via
# ``last_error``. Terminal states are ``completed``, ``cancelled``, ``failed``.
BATCH_STATUS_QUEUED = "queued"
BATCH_STATUS_RUNNING = "running"
BATCH_STATUS_PAUSED = "paused"
BATCH_STATUS_COMPLETED = "completed"
BATCH_STATUS_CANCELLED = "cancelled"
BATCH_STATUS_FAILED = "failed"

BATCH_STATUSES: tuple[str, ...] = (
    BATCH_STATUS_QUEUED,
    BATCH_STATUS_RUNNING,
    BATCH_STATUS_PAUSED,
    BATCH_STATUS_COMPLETED,
    BATCH_STATUS_CANCELLED,
    BATCH_STATUS_FAILED,
)
BATCH_TERMINAL_STATUSES: frozenset[str] = frozenset(
    {BATCH_STATUS_COMPLETED, BATCH_STATUS_CANCELLED, BATCH_STATUS_FAILED}
)

# Scope selectors. ``all`` re-extracts every live document; ``never_run`` only
# documents with no successful entities run; ``stale`` documents that changed
# after their last successful run; ``selected`` an explicit id list.
SCOPE_KIND_ALL = "all"
SCOPE_KIND_STALE = "stale"
SCOPE_KIND_NEVER_RUN = "never_run"
SCOPE_KIND_SELECTED = "selected"

SCOPE_KINDS: tuple[str, ...] = (
    SCOPE_KIND_ALL,
    SCOPE_KIND_STALE,
    SCOPE_KIND_NEVER_RUN,
    SCOPE_KIND_SELECTED,
)


class OntologyExtractionBatch(UUIDMixin, TimestampMixin, TenantMixin, SQLModel, table=True):
    """One foundry-style batch extraction job over a project's documents."""

    __tablename__ = "ontology_extraction_batches"
    __table_args__ = (
        CheckConstraint(
            "status IN ('queued','running','paused','completed','cancelled','failed')",
            name="ck_ontology_extraction_batches_status",
        ),
        Index(
            "ix_ontology_extraction_batches_project_status",
            "tenant_id",
            "project_id",
            "status",
        ),
        Index(
            "ix_ontology_extraction_batches_status_created",
            "tenant_id",
            "status",
            "created_at",
        ),
    )

    project_id: uuid.UUID = Field(
        sa_column=Column(
            ForeignKey("projects.id", ondelete="CASCADE"),
            nullable=False,
            index=True,
        ),
    )
    project_branch_id: Optional[uuid.UUID] = Field(
        default=None,
        sa_column=Column(
            ForeignKey("project_branches.id", ondelete="CASCADE"),
            nullable=True,
            index=True,
        ),
    )
    actor_id: Optional[uuid.UUID] = Field(
        default=None,
        sa_column=Column(ForeignKey("users.id", ondelete="SET NULL")),
    )
    scope_kind: str = Field(sa_column=Column(String(32), nullable=False))
    # Only populated for ``scope_kind == "selected"``: the explicit document-id
    # list the operator chose from the documents table.
    document_ids: list[str] = Field(
        default_factory=list,
        sa_column=Column(JSONB, nullable=False, server_default="[]"),
    )
    # Snapshot of the throughput knobs at create time (concurrency,
    # chunk_size_tokens, rate_limit_stop, project_relationships) so a later
    # settings edit never rewrites an in-flight batch's plan.
    config: dict[str, Any] = Field(
        default_factory=dict,
        sa_column=Column(JSONB, nullable=False, server_default="{}"),
    )
    status: str = Field(
        default=BATCH_STATUS_QUEUED,
        sa_column=Column(String(32), nullable=False, server_default=BATCH_STATUS_QUEUED),
    )
    total_documents: int = Field(
        default=0,
        sa_column=Column(Integer, nullable=False, server_default="0"),
    )
    succeeded: int = Field(
        default=0,
        sa_column=Column(Integer, nullable=False, server_default="0"),
    )
    failed: int = Field(
        default=0,
        sa_column=Column(Integer, nullable=False, server_default="0"),
    )
    # Documents skipped because they were already fresh-succeeded on a resume.
    skipped: int = Field(
        default=0,
        sa_column=Column(Integer, nullable=False, server_default="0"),
    )
    rate_limit_hits: int = Field(
        default=0,
        sa_column=Column(Integer, nullable=False, server_default="0"),
    )
    last_error: Optional[str] = Field(default=None, sa_column=Column(Text))
    # Ownership fence: the uuid of the runner that currently owns the drain.
    # Nullable because a freshly-created (queued) batch has no runner yet. A
    # runner claims the batch by writing a fresh token atomically and gates
    # every progress write on it, so a second runner cannot double-drain.
    runner_token: Optional[uuid.UUID] = Field(
        default=None, sa_column=Column(PgUUID(as_uuid=True), nullable=True)
    )
    dispatch_reservation_token: Optional[uuid.UUID] = Field(
        default=None, sa_column=Column(PgUUID(as_uuid=True), nullable=True)
    )
    dispatch_reserved_until: Optional[datetime] = Field(
        default=None, sa_column=Column(DateTime(timezone=True), nullable=True)
    )
    recovery_dispatch_count: int = Field(
        default=0,
        sa_column=Column(Integer, nullable=False, server_default="0"),
    )
    started_at: Optional[datetime] = Field(default=None, sa_column=Column(DateTime(timezone=True)))
    completed_at: Optional[datetime] = Field(
        default=None, sa_column=Column(DateTime(timezone=True))
    )
    heartbeat_at: Optional[datetime] = Field(
        default=None, sa_column=Column(DateTime(timezone=True))
    )


class OntologyExtractionBatchDocument(UUIDMixin, TimestampMixin, TenantMixin, SQLModel, table=True):
    """One document's terminal outcome within a batch (resume ledger).

    The runner UPSERTs one row per finished document keyed on
    ``(batch_id, document_id)``; the row's ``status`` is the document's terminal
    outcome. On resume the pending set is the resolved scope minus documents
    whose row status is in :data:`BATCH_DOCUMENT_DONE_STATUSES`, so a document
    that failed then succeeds on a later attempt is counted once (the UPSERT
    overwrites its status) and never dropped.
    """

    __tablename__ = "ontology_extraction_batch_documents"
    __table_args__ = (
        CheckConstraint(
            "status IN ('succeeded','failed','skipped')",
            name="ck_ontology_extraction_batch_documents_status",
        ),
        UniqueConstraint(
            "batch_id",
            "document_id",
            "project_branch_id",
            name="uq_ontology_extraction_batch_documents_batch_doc",
            postgresql_nulls_not_distinct=True,
        ),
        Index(
            "ix_ontology_extraction_batch_documents_batch_status",
            "batch_id",
            "status",
        ),
    )

    batch_id: uuid.UUID = Field(
        sa_column=Column(
            ForeignKey("ontology_extraction_batches.id", ondelete="CASCADE"),
            nullable=False,
            index=True,
        ),
    )
    project_branch_id: Optional[uuid.UUID] = Field(
        default=None,
        sa_column=Column(
            ForeignKey("project_branches.id", ondelete="CASCADE"),
            nullable=True,
            index=True,
        ),
    )
    document_id: uuid.UUID = Field(sa_column=Column(PgUUID(as_uuid=True), nullable=False))
    status: str = Field(sa_column=Column(String(32), nullable=False))


__all__ = [
    "BATCH_DOCUMENT_DONE_STATUSES",
    "BATCH_DOCUMENT_FAILED",
    "BATCH_DOCUMENT_SKIPPED",
    "BATCH_DOCUMENT_STATUSES",
    "BATCH_DOCUMENT_SUCCEEDED",
    "BATCH_STATUSES",
    "BATCH_STATUS_CANCELLED",
    "BATCH_STATUS_COMPLETED",
    "BATCH_STATUS_FAILED",
    "BATCH_STATUS_PAUSED",
    "BATCH_STATUS_QUEUED",
    "BATCH_STATUS_RUNNING",
    "BATCH_TERMINAL_STATUSES",
    "SCOPE_KINDS",
    "SCOPE_KIND_ALL",
    "SCOPE_KIND_NEVER_RUN",
    "SCOPE_KIND_SELECTED",
    "SCOPE_KIND_STALE",
    "OntologyExtractionBatch",
    "OntologyExtractionBatchDocument",
]
