"""Network workspace: a persistent, named network the user has been
working in.

Before this model, "network" was either an ephemeral reconstruction
from entity-extraction output, or a ``NetworkMapping`` (schema binding
to a DataTable pair). Neither was an artifact users could browse and
resume from the gallery. ``NetworkWorkspace`` fills that gap so the
entity model is symmetric with ``QualitativeWorkspace`` and
``DataAnalysisNotebook``.

The `source_type` discriminator mirrors what the frontend already
understands:

- ``entities`` — reads the live entity graph for the project.
- ``mapping`` — bound to a ``NetworkMapping`` + its DataTables.

``settings_json`` holds the current user-visible state: size metric,
color mode, shape mode, current filters, etc. A workspace's snapshot
history will accumulate as separate rows; this blob is
the "current view" the chat resumes to on open.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any, Literal, Optional

from sqlalchemy import Column, ForeignKey, Text
from sqlalchemy.dialects.postgresql import JSONB
from sqlmodel import Field, SQLModel

from backend.models.base import ArchiveMixin, TenantMixin, TimestampMixin, UUIDMixin

NetworkWorkspaceSource = Literal["entities", "mapping"]


class NetworkWorkspace(UUIDMixin, TimestampMixin, TenantMixin, ArchiveMixin, SQLModel, table=True):
    __tablename__ = "network_workspaces"

    project_id: uuid.UUID = Field(
        sa_column=Column(
            ForeignKey("projects.id", ondelete="CASCADE"),
            nullable=False,
            index=True,
        ),
    )
    project_branch_id: Optional[uuid.UUID] = Field(
        default=None,
        foreign_key="project_branches.id",
        index=True,
    )
    name: str = Field(max_length=256)
    description: Optional[str] = Field(default=None, sa_column=Column(Text))
    source_type: str = Field(max_length=32)
    mapping_id: Optional[uuid.UUID] = Field(
        default=None,
        foreign_key="network_mappings.id",
        index=True,
    )
    settings_json: dict[str, Any] = Field(
        default_factory=dict,
        sa_column=Column(JSONB, nullable=False, server_default="{}"),
    )


class NetworkWorkspaceCreate(SQLModel):
    project_id: uuid.UUID
    name: str = Field(min_length=1, max_length=256)
    description: Optional[str] = Field(default=None, max_length=4096)
    source_type: NetworkWorkspaceSource
    mapping_id: Optional[uuid.UUID] = None
    settings_json: Optional[dict[str, Any]] = None


class NetworkWorkspaceUpdate(SQLModel):
    name: Optional[str] = Field(default=None, min_length=1, max_length=256)
    description: Optional[str] = Field(default=None, max_length=4096)
    settings_json: Optional[dict[str, Any]] = None


class NetworkWorkspaceRead(SQLModel):
    id: uuid.UUID
    project_id: uuid.UUID
    project_branch_id: Optional[uuid.UUID] = None
    name: str
    description: Optional[str]
    source_type: NetworkWorkspaceSource
    mapping_id: Optional[uuid.UUID]
    settings_json: dict[str, Any]
    created_at: datetime
    updated_at: datetime
    archived_at: Optional[datetime] = None
