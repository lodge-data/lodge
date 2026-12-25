"""Binds pipeline runs to the assets they materialized.

One row per ``(pipeline_run_id, asset_kind, asset_id)``. Written by
worker instrumentation on each successful materialization.
Combined with :class:`~backend.models.assets.edges.AssetEdge`, this
gives us the three-part lineage view: *which run* produced *which
assets* and *which upstreams fed into them*.

``materialization_event_id`` is nullable until the
:class:`asset_materialization` event stream exists; once that stream
is available, every row written here carries the matching event id for
cross-referencing.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Optional

from sqlalchemy import Column, ForeignKey
from sqlmodel import Field, Index, SQLModel, UniqueConstraint

from backend.models.base import TenantMixin, TimestampMixin, UUIDMixin


class PipelineRunOutput(UUIDMixin, TimestampMixin, TenantMixin, SQLModel, table=True):
    """One asset produced by one pipeline run."""

    __tablename__ = "pipeline_run_outputs"
    __branch_main_only__ = True
    __table_args__ = (
        # A pipeline run producing the same asset twice is a no-op — a
        # retry that re-materialized the same output. Dedupe via the
        # triple so worker code doesn't need a pre-check.
        UniqueConstraint(
            "pipeline_run_id",
            "asset_kind",
            "asset_id",
            name="uq_pipeline_run_output_run_asset",
        ),
        # Reverse lookup: "what runs produced this asset?"
        Index(
            "ix_pipeline_run_outputs_asset",
            "asset_kind",
            "asset_id",
        ),
    )

    pipeline_run_id: uuid.UUID = Field(
        sa_column=Column(
            ForeignKey("pipeline_runs.id", ondelete="CASCADE"),
            nullable=False,
            index=True,
        ),
    )
    asset_kind: str = Field(max_length=64)
    asset_id: uuid.UUID = Field()
    materialization_event_id: Optional[uuid.UUID] = Field(default=None)


class PipelineRunOutputRead(SQLModel):
    model_config = {"from_attributes": True}

    id: uuid.UUID
    pipeline_run_id: uuid.UUID
    asset_kind: str
    asset_id: uuid.UUID
    materialization_event_id: Optional[uuid.UUID]
    created_at: datetime
    updated_at: datetime
