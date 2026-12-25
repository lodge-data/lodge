"""Personal Studio views and retained legacy workspace metadata.

These rows store presentation preferences only. The project identifies its
single Ontology Studio; ontology definitions and runs follow the active branch.
Legacy rows, their access requirements, and provenance remain intact.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Optional

from sqlalchemy import Column, ForeignKey, Text
from sqlalchemy.dialects.postgresql import JSONB
from sqlmodel import Field, SQLModel

from backend.models.base import ArchiveMixin, TenantMixin, TimestampMixin, UUIDMixin


class OntologyWorkspace(
    UUIDMixin,
    TimestampMixin,
    TenantMixin,
    ArchiveMixin,
    SQLModel,
    table=True,
):
    """A saved view, never a separate ontology or private editing boundary."""

    __tablename__ = "ontology_workspaces"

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
    name: str = Field(max_length=512, index=True)
    description: Optional[str] = Field(default=None, sa_column=Column(Text))
    settings_json: dict = Field(
        default_factory=dict,
        sa_column=Column(JSONB, nullable=False, server_default="{}"),
    )
    created_by: Optional[uuid.UUID] = Field(
        default=None,
        sa_column=Column(
            ForeignKey("users.id", ondelete="SET NULL"),
            nullable=True,
            index=True,
        ),
    )


class OntologyWorkspaceCreate(SQLModel):
    project_id: uuid.UUID
    name: str = Field(min_length=1, max_length=512)
    description: Optional[str] = Field(default=None, max_length=4096)
    settings_json: dict = Field(default_factory=dict)


class OntologyWorkspaceUpdate(SQLModel):
    name: Optional[str] = Field(default=None, min_length=1, max_length=512)
    description: Optional[str] = Field(default=None, max_length=4096)
    settings_json: Optional[dict] = None


class OntologyWorkspaceRead(SQLModel):
    id: uuid.UUID
    project_id: uuid.UUID
    project_branch_id: Optional[uuid.UUID] = None
    name: str
    description: Optional[str] = None
    settings_json: dict
    created_by: Optional[uuid.UUID] = None
    created_at: datetime
    updated_at: datetime
    archived_at: Optional[datetime] = None
