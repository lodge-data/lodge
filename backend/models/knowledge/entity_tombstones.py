"""Why an entity id that Lodge once issued no longer has a row."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Optional

from sqlalchemy import Column, DateTime, ForeignKey, Index, String, text
from sqlmodel import Field, SQLModel

from backend.models.base import TenantMixin, utcnow


class EntityTombstone(TenantMixin, SQLModel, table=True):
    """The record a hard-deleted entity row leaves behind (guarantee G1).

    Written in the same transaction as the delete, so an id never answers with
    nothing: it resolves to the entity, to its survivor, or to this row, which
    says why the entity ended and, when one exists, which entity took over.
    ``successor_id`` carries no foreign key because the successor may itself
    end later and the pointer must stay readable.
    """

    __tablename__ = "entity_tombstones"
    __table_args__ = (Index("ix_entity_tombstones_project", "project_id"),)

    entity_id: uuid.UUID = Field(primary_key=True)
    project_id: uuid.UUID = Field(
        sa_column=Column(ForeignKey("projects.id", ondelete="CASCADE"), nullable=False)
    )
    reason: str = Field(sa_column=Column(String(64), nullable=False))
    successor_id: Optional[uuid.UUID] = Field(default=None)
    actor_id: Optional[uuid.UUID] = Field(
        default=None,
        sa_column=Column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
    )
    # The record requirement the entity carried when it was deleted. A
    # tombstone is readable by whoever could have read the entity.
    access_tuple_id: Optional[uuid.UUID] = Field(default=None)
    # The branch that owned the row; NULL for Main.
    owning_branch_id: Optional[uuid.UUID] = Field(default=None)
    created_at: datetime = Field(
        default_factory=utcnow,
        sa_column=Column(DateTime(timezone=True), nullable=False, server_default=text("now()")),
    )
