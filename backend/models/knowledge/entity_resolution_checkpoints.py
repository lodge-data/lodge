"""Durable execution leases and restart checkpoints for identity resolution."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any, Optional

from sqlalchemy import Column, DateTime, Float, ForeignKey, Index, Integer, String, Text
from sqlalchemy.dialects.postgresql import JSONB
from sqlmodel import Field, SQLModel

from backend.models.base import ProjectBranchMixin, TenantMixin, TimestampMixin, UUIDMixin


class EntityResolutionRunLease(TimestampMixin, ProjectBranchMixin, SQLModel, table=True):
    """A renewable, fenced claim on one asynchronous resolution run."""

    __tablename__ = "entity_resolution_run_leases"

    run_id: uuid.UUID = Field(
        sa_column=Column(
            ForeignKey("entity_resolution_runs.id", ondelete="CASCADE"),
            nullable=False,
            primary_key=True,
        ),
    )
    lease_token: uuid.UUID = Field(index=True)
    claimed_at: datetime = Field(sa_column=Column(DateTime(timezone=True), nullable=False))
    heartbeat_at: datetime = Field(sa_column=Column(DateTime(timezone=True), nullable=False))
    expires_at: datetime = Field(
        sa_column=Column(DateTime(timezone=True), nullable=False, index=True)
    )
    attempt_count: int = Field(
        default=1,
        sa_column=Column(Integer, nullable=False, server_default="1"),
    )


class EntityResolutionCheckpoint(
    UUIDMixin,
    TimestampMixin,
    TenantMixin,
    SQLModel,
    table=True,
):
    """Manifest for one immutable, content-addressed restart artifact."""

    __tablename__ = "entity_resolution_checkpoints"
    __table_args__ = (
        Index(
            "uq_entity_resolution_checkpoint_input",
            "tenant_id",
            "project_id",
            "project_branch_id",
            "checkpoint_kind",
            "input_digest",
            unique=True,
            postgresql_nulls_not_distinct=True,
        ),
        Index(
            "ix_entity_resolution_checkpoint_project_kind",
            "tenant_id",
            "project_id",
            "project_branch_id",
            "checkpoint_kind",
        ),
        Index("ix_entity_resolution_checkpoint_producer_run", "producer_run_id"),
    )

    project_id: uuid.UUID = Field(
        sa_column=Column(ForeignKey("projects.id", ondelete="CASCADE"), nullable=False)
    )
    project_branch_id: Optional[uuid.UUID] = Field(
        default=None,
        sa_column=Column(
            ForeignKey("project_branches.id", ondelete="CASCADE"),
            nullable=True,
            index=True,
        ),
    )
    producer_run_id: Optional[uuid.UUID] = Field(
        default=None,
        sa_column=Column(
            ForeignKey("entity_resolution_runs.id", ondelete="SET NULL"),
            nullable=True,
        ),
    )
    checkpoint_kind: str = Field(sa_column=Column(String(48), nullable=False))
    input_digest: str = Field(sa_column=Column(String(64), nullable=False))
    artifact_key: str = Field(sa_column=Column(Text, nullable=False))
    artifact_sha256: str = Field(sa_column=Column(String(64), nullable=False))
    row_count: int = Field(sa_column=Column(Integer, nullable=False))
    metadata_json: dict[str, Any] = Field(
        default_factory=dict,
        sa_column=Column(JSONB, nullable=False, server_default="{}"),
    )
    completed_at: datetime = Field(sa_column=Column(DateTime(timezone=True), nullable=False))


class EntityResolutionPairVerdict(TenantMixin, SQLModel, table=True):
    """One scorer's verdict on one pair, keyed by the exact content it was shown.

    ``content_digest`` covers the scorer's identity, the pair's two record ids,
    and the rendered text of both records, so a row answers only for that model
    shown that text: an edited record or a new model misses and is scored again.
    Every later run of the project reuses it, whatever else that run scores. A
    verdict is a function of its content, not of a branch, so the table carries
    no branch label; branch records have their own ids and so their own digests.
    """

    __tablename__ = "entity_resolution_pair_verdicts"
    project_id: uuid.UUID = Field(
        sa_column=Column(
            ForeignKey("projects.id", ondelete="CASCADE"), primary_key=True, nullable=False
        )
    )
    content_digest: str = Field(sa_column=Column(String(64), primary_key=True, nullable=False))
    outcome: str = Field(sa_column=Column(String(32), nullable=False))
    confidence: float = Field(sa_column=Column(Float, nullable=False))
    producer_run_id: Optional[uuid.UUID] = Field(
        default=None,
        sa_column=Column(
            ForeignKey("entity_resolution_runs.id", ondelete="SET NULL"), nullable=True
        ),
    )
    created_at: datetime = Field(sa_column=Column(DateTime(timezone=True), nullable=False))
