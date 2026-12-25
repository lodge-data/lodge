"""Per-stream cursor state for internal-state connector streams.

File-source connectors (Google Drive, OneDrive) dedup against the
Documents table via `source_path`, which serves as their effective
history dict — they don't need a separate cursor store. Database /
API sources can't do this because their records aren't stored 1:1
in the Documents table (multiple rows may map to one chunked document,
and there's no byte-level content hash to compare against). They
persist an opaque JSON cursor per stream here instead.

The composite primary key `(connector_id, stream_name)` lets one
connector (e.g. a Postgres source pointing at a schema with three
allowlisted tables) store independent cursors for each table-stream
without collisions. An ON DELETE CASCADE on the `connector_id` FK
cleans the rows up when the connector is disconnected.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import Column, DateTime
from sqlalchemy.dialects.postgresql import JSONB
from sqlmodel import Field, SQLModel

from backend.models.base import ProjectBranchMixin, TenantMixin, utcnow


class ConnectorStreamState(TenantMixin, ProjectBranchMixin, SQLModel, table=True):
    __tablename__ = "connector_stream_states"

    connector_id: uuid.UUID = Field(
        foreign_key="connector_configs.id",
        primary_key=True,
        ondelete="CASCADE",
    )
    stream_name: str = Field(max_length=128, primary_key=True)
    state_json: dict[str, Any] = Field(default_factory=dict, sa_column=Column(JSONB))
    updated_at: datetime = Field(
        default_factory=utcnow,
        sa_column=Column(DateTime(timezone=True), nullable=False),
    )
