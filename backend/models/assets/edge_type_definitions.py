"""Tenant-level asset edge type definitions (lineage redesign).

Mirror of :mod:`backend.models.knowledge.entity_type_definitions` for lineage
edges: the canonical registry of valid ``edge_type`` strings that
``record_edge()`` can emit. NULL-tenant rows are the system defaults
(seeded by migration 0181); per-tenant rows let an admin extend the
vocabulary without changing code.

Validation of writes against this registry is deferred until the
citation vocabulary lands in a later PR — once seeds cover both the
system edges and the citation edges, ``record_edge()`` rejects
unknown types. Today the table is read-mostly: admins can list it,
the registry just isn't yet enforced on write.

Three categories pin the semantic role:

- ``'system'`` — Lodge code emits the edge from a materialization
  event (e.g., a transform finalization). Never user-attributable.
- ``'citation'`` — agent or user explicitly cited one asset from
  another. Always carries a non-``'system'`` ``emitter_kind`` on
  the resulting edge.
- ``'user'`` — tenant-defined custom type. Behavior is up to the
  caller; treated as an opaque label.

``deprecated_at`` is a soft-flag (mirrors ``entity_type_definitions``):
removing a type would orphan historical edges, so deprecation just
hides the type from the "add new" UI without losing attribution.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Optional

from sqlalchemy import Column, DateTime, ForeignKey, Index, Text
from sqlmodel import Field, SQLModel

from backend.models.base import TenantMixin, TimestampMixin, UUIDMixin

# Allowed values for ``category``. Service-layer-enforced (no DB
# CHECK) so adding a new category later is a one-line change rather
# than a migration. Tests pin the contract.
CATEGORY_SYSTEM = "system"
CATEGORY_CITATION = "citation"
CATEGORY_USER = "user"

CATEGORIES: tuple[str, ...] = (
    CATEGORY_SYSTEM,
    CATEGORY_CITATION,
    CATEGORY_USER,
)


class AssetEdgeTypeDefinition(UUIDMixin, TimestampMixin, TenantMixin, SQLModel, table=True):
    """One canonical edge type in the tenant's lineage vocabulary."""

    __tablename__ = "asset_edge_type_definitions"
    __table_args__ = (
        # Unique on (tenant_id, name) with NULLs treated as the same
        # value (postgresql_nulls_not_distinct in the migration), so
        # the NULL-tenant slot has its own namespace for system types
        # and a tenant can extend with same-named types without
        # colliding.
        Index(
            "uq_asset_edge_type_def_tenant_name",
            "tenant_id",
            "name",
            unique=True,
            postgresql_nulls_not_distinct=True,
        ),
        Index(
            "ix_asset_edge_type_def_tenant",
            "tenant_id",
        ),
    )

    name: str = Field(max_length=64)
    display_name: str = Field(max_length=128)
    description: Optional[str] = Field(
        default=None,
        sa_column=Column(Text, nullable=True),
    )
    category: str = Field(max_length=32)
    deprecated_at: Optional[datetime] = Field(
        default=None,
        sa_column=Column(DateTime(timezone=True), nullable=True),
    )
    created_by: Optional[uuid.UUID] = Field(
        default=None,
        sa_column=Column(
            ForeignKey("users.id", ondelete="SET NULL"),
            nullable=True,
        ),
    )


__all__ = [
    "CATEGORIES",
    "CATEGORY_CITATION",
    "CATEGORY_SYSTEM",
    "CATEGORY_USER",
    "AssetEdgeTypeDefinition",
]
