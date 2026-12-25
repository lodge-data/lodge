"""Append-only audit log of user edits to asset edges.

When a user corrects an agent-emitted edge — moves a citation from
paragraph 17 to paragraph 19, redirects a "quotes_from" to a
different document — we snapshot the pre-correction state here
rather than overwriting the edge in place. The pre-correction value
is the training-data label: agent claimed X, user said Y. Losing
that on overwrite costs the signal we want to mine later.

Corrections never change an edge's upstream side; they only move
where it points (downstream + locator). Source-side migration is a
different correction type and needs an explicit schema change.

Edges cascade-delete their corrections: if the edge itself is
removed, the history goes with it. The original emitter envelope
(model_id, conversation_id, etc.) survives on the unchanged edge
columns; we don't snapshot those because they didn't move.

``created_at`` from :class:`~backend.models.base.TimestampMixin`
serves as the "when was the correction applied" timestamp — every
row is one correction event, so the row's insert time is the
correction time.
"""

from __future__ import annotations

import uuid
from typing import Any, Optional

from sqlalchemy import Column, ForeignKey, Index, Text
from sqlalchemy.dialects.postgresql import JSONB
from sqlmodel import Field, SQLModel

from backend.models.base import TenantMixin, TimestampMixin, UUIDMixin


class AssetEdgeCorrection(UUIDMixin, TimestampMixin, TenantMixin, SQLModel, table=True):
    """One user correction applied to an asset edge."""

    __tablename__ = "asset_edge_corrections"
    __table_args__ = (
        Index(
            "ix_asset_edge_corrections_edge",
            "edge_id",
        ),
        Index(
            "ix_asset_edge_corrections_tenant",
            "tenant_id",
        ),
    )

    edge_id: uuid.UUID = Field(
        sa_column=Column(
            ForeignKey("asset_edges.id", ondelete="CASCADE"),
            nullable=False,
        ),
    )
    project_id: Optional[uuid.UUID] = Field(
        default=None,
        foreign_key="projects.id",
        index=True,
    )
    project_branch_id: Optional[uuid.UUID] = Field(
        default=None,
        foreign_key="project_branches.id",
        index=True,
    )
    # Pre-correction snapshot. All NULL means the user re-asserted
    # the existing state without any change — rare but legal (e.g.,
    # confirming an agent citation as correct after review).
    previous_downstream_kind: Optional[str] = Field(default=None, max_length=64)
    previous_downstream_id: Optional[uuid.UUID] = Field(default=None)
    previous_locator: Optional[dict[str, Any]] = Field(
        default=None,
        sa_column=Column(JSONB, nullable=True),
    )
    created_by: Optional[uuid.UUID] = Field(
        default=None,
        sa_column=Column(
            ForeignKey("users.id", ondelete="SET NULL"),
            nullable=True,
        ),
    )
    note: Optional[str] = Field(
        default=None,
        sa_column=Column(Text, nullable=True),
    )


__all__ = ["AssetEdgeCorrection"]
