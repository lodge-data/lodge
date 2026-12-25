"""Append-only schema history for datatables.

Every time a datatable's column set changes, a new row lands here
capturing the snapshot. The history viewer reads these
newest-first; drift detection compares the latest snapshot
to an expected schema.

Append-only on purpose: schema changes are material facts we want
to audit ("this column disappeared three weeks ago" stays
answerable even after another change overwrites the current state).

Indexed on ``(datatable_id, captured_at DESC)`` for the hot read
("latest snapshot for this table") and on tenant_id for cross-
tenant listings.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import Column, ForeignKey
from sqlalchemy.dialects.postgresql import JSONB
from sqlmodel import Field, Index, SQLModel

from backend.models.base import ProjectBranchMixin, TenantMixin, TimestampMixin, UUIDMixin


class DataTableSchemaSnapshot(
    UUIDMixin,
    TimestampMixin,
    TenantMixin,
    ProjectBranchMixin,
    SQLModel,
    table=True,
):
    """One captured-at-point-in-time schema row for a datatable."""

    __tablename__ = "datatable_schema_snapshots"
    __table_args__ = (
        Index(
            "ix_datatable_schema_snapshot_table_time",
            "datatable_id",
            "captured_at",
        ),
        Index(
            "ix_datatable_schema_snapshot_tenant",
            "tenant_id",
        ),
    )

    datatable_id: uuid.UUID = Field(
        sa_column=Column(
            ForeignKey("data_tables.id", ondelete="CASCADE"),
            nullable=False,
        ),
    )
    # Full column list at capture time. Shape mirrors
    # ``DataTable.columns``: ``[{"name": str, "type": str}, ...]``.
    # Stored as JSONB so schema-shape evolution doesn't require
    # another migration.
    schema_snapshot: list[dict[str, Any]] = Field(
        default_factory=list,
        sa_column=Column(JSONB, nullable=False),
    )
    captured_at: datetime = Field()


class DataTableSchemaSnapshotRead(SQLModel):
    """Response payload."""

    model_config = {"from_attributes": True}

    id: uuid.UUID
    datatable_id: uuid.UUID
    schema_snapshot: list[dict[str, Any]]
    captured_at: datetime
    created_at: datetime
    updated_at: datetime
