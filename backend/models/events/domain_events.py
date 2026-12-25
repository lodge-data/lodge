"""Domain event model — append-only audit of service-layer mutations.

Every state-changing operation publishes a ``DomainEvent`` through the
event bus (:mod:`backend.modules.events.bus`). Rows are written once
and never updated, which lets downstream consumers (activity feed,
search indexer, lineage watcher, webhook dispatcher) derive their own
views by tailing this table or subscribing in-process.

The shape is intentionally polymorphic over asset kind + asset id so a
single stream carries events for every kind of asset. Use
:class:`AssetKind` values (from :mod:`backend.modules.assets`) for the
``asset_kind`` discriminator.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any, Optional

from sqlalchemy import Column, ForeignKey
from sqlalchemy.dialects.postgresql import JSONB
from sqlmodel import Field, SQLModel

from backend.models.base import TenantMixin, UUIDMixin, utcnow


class DomainEvent(UUIDMixin, TenantMixin, SQLModel, table=True):
    """A single domain event emitted by the service layer."""

    __tablename__ = "domain_events"

    # Actor can be null for system-driven events (scheduled tasks,
    # connector syncs, migrations) that don't originate from a user
    # request.
    actor_id: Optional[uuid.UUID] = Field(default=None, foreign_key="users.id", index=True)

    # Verb follows the "<entity>.<action>" convention used elsewhere in
    # the audit log (e.g., "document.create", "entity.update"). Keeping
    # it as a plain string rather than an enum so new verbs can be
    # introduced without a migration.
    verb: str = Field(max_length=128, index=True)

    # Polymorphic asset reference. ``asset_kind`` matches the
    # ``AssetKind`` string enum; no FK because the target table varies.
    asset_kind: Optional[str] = Field(default=None, max_length=64, index=True)
    asset_id: Optional[uuid.UUID] = Field(default=None, index=True)

    # Project scope when applicable. System-wide events (tenant
    # provisioning, admin operations) leave this null.
    project_id: Optional[uuid.UUID] = Field(
        default=None,
        sa_column=Column(
            ForeignKey("projects.id", ondelete="SET NULL"),
            nullable=True,
            index=True,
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

    # Opaque per-verb payload. Subscribers parse it based on the verb.
    # Must never contain secrets, passwords, or raw credentials.
    payload: dict[str, Any] = Field(
        default_factory=dict,
        sa_column=Column(JSONB, nullable=False),
    )

    emitted_at: datetime = Field(
        default_factory=utcnow,
        sa_column_kwargs={"nullable": False},
        index=True,
    )
