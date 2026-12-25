"""Project-level ontology library snapshots.

Each row captures the full state of a project's
``entity_type_definitions`` + ``relationship_type_definitions``
tables at one moment in time. Append-only: existing snapshots
never change.

The captured ``snapshot`` JSONB has shape::

    {
      "entity_types": [
        {
          "id": "<uuid>",
          "name": "person",
          "display_name": "Person",
          "description": "...",
          "properties": [...],
          "icon": "...",
          "color": "...",
          "deprecated_at": "<iso>" | null,
        },
        ...
      ],
      "relationship_types": [
        {
          "id": "<uuid>",
          "name": "works_at",
          "display_name": "Works At",
          "description": "...",
          "from_entity_type": "person",
          "to_entity_type": "organization",
          "cardinality": "many_to_one",
          "properties": [...],
          "deprecated_at": "<iso>" | null,
        },
        ...
      ],
    }

The id field on each entry preserves the original library row
id so future diff/restore tooling can pair snapshot entries
against current rows.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any, Optional

from sqlalchemy import Column, DateTime, ForeignKey, Index
from sqlalchemy import text as sa_text
from sqlalchemy.dialects.postgresql import JSONB
from sqlmodel import Field, SQLModel

from backend.models.base import ProjectBranchMixin, TenantMixin, UUIDMixin


class OntologySnapshot(UUIDMixin, TenantMixin, ProjectBranchMixin, SQLModel, table=True):
    """One captured snapshot of a project ontology library."""

    __tablename__ = "ontology_snapshots"
    __table_args__ = (
        Index(
            "ix_ontology_snapshots_project_captured",
            "tenant_id",
            "project_id",
            sa_text("captured_at DESC"),
        ),
    )

    project_id: uuid.UUID = Field(
        sa_column=Column(ForeignKey("projects.id", ondelete="CASCADE"), nullable=False),
    )
    label: Optional[str] = Field(default=None, max_length=128)
    snapshot: dict[str, Any] = Field(
        sa_column=Column(JSONB, nullable=False),
    )
    entity_type_count: int = Field(default=0)
    relationship_type_count: int = Field(default=0)
    captured_at: datetime = Field(
        sa_column=Column(DateTime(timezone=True), nullable=False),
    )
    captured_by: Optional[uuid.UUID] = Field(
        default=None,
        sa_column=Column(
            ForeignKey("users.id", ondelete="SET NULL"),
            nullable=True,
        ),
    )


__all__ = ["OntologySnapshot"]
