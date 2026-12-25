"""Durable requests for worker-built packed graph artifact variants."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any, Optional

from sqlalchemy import JSON, Column, ForeignKey, Index, Text, UniqueConstraint, text
from sqlmodel import Field, SQLModel

from backend.models.base import TenantMixin, TimestampMixin, UUIDMixin, utcnow


class NetworkGraphArtifactRequestStatus:
    QUEUED = "queued"
    RUNNING = "running"
    SUCCEEDED = "succeeded"
    FAILED = "failed"
    CANCELLED = "cancelled"


class NetworkGraphArtifactRequest(UUIDMixin, TimestampMixin, TenantMixin, SQLModel, table=True):
    """One durable, deduplicated request to pack a graph artifact shape."""

    __tablename__ = "network_graph_artifact_requests"
    __table_args__ = (
        UniqueConstraint(
            "dedupe_key",
            "scope_key",
            name="uq_network_graph_artifact_request",
        ),
        # The prewarm reads "which colours has this project's geographic pane
        # actually asked for", newest first, during materialization closeout.
        # Without this the planner sorts every request row the project has ever
        # accumulated to answer a LIMITed question, on a hot path. Partial on
        # color_property so the index stays proportional to coloured demand
        # rather than to the whole ledger, which is mostly uncoloured.
        Index(
            "ix_ngar_project_variant_created",
            "project_id",
            "variant",
            text("created_at DESC"),
            postgresql_where=text("color_property IS NOT NULL"),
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
    project_id: uuid.UUID = Field(
        sa_column=Column(ForeignKey("projects.id", ondelete="CASCADE"), nullable=False, index=True)
    )
    projection_id: uuid.UUID = Field(
        sa_column=Column(
            ForeignKey("network_graph_projections.id", ondelete="CASCADE"),
            nullable=False,
            index=True,
        )
    )
    projection_signature: str = Field(max_length=128)
    dedupe_key: str = Field(max_length=512, index=True)
    scope_key: str = Field(max_length=128, index=True)
    request_kind: str = Field(default="internal", max_length=32)
    token_id: Optional[uuid.UUID] = Field(default=None, index=True)
    variant: str = Field(max_length=16)
    include_labels: bool = Field(default=False)
    color_property: Optional[str] = Field(default=None, max_length=256)
    space: str = Field(max_length=16)
    max_nodes: Optional[int] = Field(default=None)
    max_edges: Optional[int] = Field(default=None)
    bbox_json: Optional[list[float]] = Field(default=None, sa_column=Column(JSON))
    filters_json: dict[str, Any] = Field(
        default_factory=dict,
        sa_column=Column(JSON, nullable=False),
    )
    status: str = Field(default=NetworkGraphArtifactRequestStatus.QUEUED, max_length=16, index=True)
    stage: str = Field(default="queued", max_length=64)
    rows_processed: int = Field(default=0, ge=0)
    rows_total: Optional[int] = Field(default=None)
    heartbeat_at: Optional[datetime] = Field(default=None, index=True)
    started_at: Optional[datetime] = Field(default=None)
    finished_at: Optional[datetime] = Field(default=None)
    cancel_requested_at: Optional[datetime] = Field(default=None, index=True)
    cancelled_at: Optional[datetime] = Field(default=None)
    last_error: Optional[str] = Field(default=None, sa_column=Column(Text))
    blob_key: Optional[str] = Field(default=None, max_length=1024)
    sha256: Optional[str] = Field(default=None, max_length=64)
    byte_size: Optional[int] = Field(default=None, ge=0)
    node_count: Optional[int] = Field(default=None, ge=0)
    edge_count: Optional[int] = Field(default=None, ge=0)

    def mark_queued(self) -> None:
        self.status = NetworkGraphArtifactRequestStatus.QUEUED
        self.stage = "queued"
        self.rows_processed = 0
        self.heartbeat_at = utcnow()
        self.started_at = None
        self.finished_at = None
        self.cancelled_at = None
        self.cancel_requested_at = None
        self.last_error = None
        self.blob_key = None
        self.sha256 = None
        self.byte_size = None
        self.node_count = None
        self.edge_count = None
