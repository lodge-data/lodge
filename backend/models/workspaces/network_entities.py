"""Explicit per-entity pin on a NetworkWorkspace (lineage redesign).

Previously, ``NetworkWorkspace.source_type`` only had two values:
``"entities"`` (implicit view over the project's whole entity set)
and ``"mapping"`` (bound to a NetworkMapping). Users couldn't say
"these specific people are in my network analysis" without either
making the workspace too broad or going through an indirect mapping.

This join table is the third orthogonal concept: explicit per-entity
pins. A pin is independent of source_type — it's metadata the
network rendering layer can decide to surface (e.g., highlight, or
include as a custom subset).

The pin's existence drives an ``ENTITY -> NETWORK_WORKSPACE`` lineage
edge (edge_type ``placed_on``), so lineage walks downstream from an
entity surface every network workspace where it's been pinned.

Cascade: the table cascades on workspace OR entity delete — losing
the parent row makes the pin meaningless. The lineage edge itself
is handled separately at the API layer on un-pin.
"""

from __future__ import annotations

import uuid

from sqlalchemy import Column, ForeignKey, UniqueConstraint
from sqlmodel import Field, Index, SQLModel

from backend.models.base import ProjectBranchMixin, TenantMixin, TimestampMixin, UUIDMixin


class NetworkWorkspaceEntity(
    UUIDMixin,
    TimestampMixin,
    TenantMixin,
    ProjectBranchMixin,
    SQLModel,
    table=True,
):
    """One entity pinned to one network workspace."""

    __tablename__ = "network_workspace_entities"
    __table_args__ = (
        UniqueConstraint(
            "workspace_id",
            "entity_id",
            "project_branch_id",
            name="uq_network_workspace_entity",
            postgresql_nulls_not_distinct=True,
        ),
        Index(
            "ix_network_workspace_entities_workspace",
            "workspace_id",
        ),
        Index(
            "ix_network_workspace_entities_entity",
            "entity_id",
        ),
    )

    workspace_id: uuid.UUID = Field(
        sa_column=Column(
            ForeignKey("network_workspaces.id", ondelete="CASCADE"),
            nullable=False,
        ),
    )
    entity_id: uuid.UUID = Field(
        sa_column=Column(
            ForeignKey("entities.id", ondelete="CASCADE"),
            nullable=False,
        ),
    )
    created_by: uuid.UUID | None = Field(
        default=None,
        sa_column=Column(
            ForeignKey("users.id", ondelete="SET NULL"),
            nullable=True,
        ),
    )


__all__ = ["NetworkWorkspaceEntity"]
