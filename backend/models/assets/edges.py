"""Polymorphic lineage edges between assets.

A single row expresses "upstream asset flowed into downstream asset"
for any combination of asset kinds. The table is the backbone of
explicit lineage — pipeline workers emit rows here on successful
materialization, and lineage queries walk upstream and downstream
via the unique composite index on each side.

``edge_type`` is a short label describing the relationship
(``produces``, ``derived_from``, ``references``, etc.). Each edge
also carries an opaque ``metadata`` JSONB blob for producer-specific
context (run id, column-level mapping, confidence score) without
bloating the schema.

Both ``asset_kind`` columns are plain strings on the storage row; the
service helpers constrain writes to the canonical
:class:`~backend.modules.assets.AssetKind` enum.

Emitter envelope (added in migration 0181):

- ``locator`` (JSONB) — sub-asset citation precision. Shape varies
  by upstream/downstream kind: ``{"row_ids": [...]}`` for tables,
  ``{"paragraph_id": N}`` for documents, ``{"node_id": "..."}`` for
  network workspaces, ``{"coded_segment_id": "..."}`` for QDA, etc.
  NULL means "the edge applies to the whole asset" — every
  pre-0181 row.
- ``downstream_locator`` (JSONB) — output-side sub-asset precision.
  This lets transform/extraction edges say "this document span produced
  this exact DataTable cell" without hiding the target coordinates inside
  opaque metadata.
- ``emitter_kind`` (str) — ``'system'`` / ``'agent'`` /
  ``'user_direct'``. Defaults to ``'system'`` so unattributed
  inserts (and every pre-0181 backfilled row) land in a well-
  defined slot.
- ``model_id`` (str | None) — Claude model identifier for
  agent-emitted edges. Stored as a literal string (e.g.
  ``'claude-opus-4-7'``) — never abstracted, so we can later ask
  "which model said this?" with precision.
- ``conversation_id`` (UUID | None) — agent conversation that
  produced the edge. Lets us answer "show me everything this
  conversation wrote" without ``Conversation`` becoming a
  first-class lineage node. **There is no schema-level FK to a
  conversations table**, which means the column is not validated
  to belong to the edge's ``tenant_id``. Any future read endpoint
  that filters by ``conversation_id`` MUST also assert the
  caller's tenant — never trust this column alone for access
  control.

``created_by`` carries user_id semantics — for system edges, the
user who triggered the run; for agent edges, the user whose agent
session produced the edge; for ``user_direct`` edges, the user
themselves.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Optional

from sqlalchemy import Column, DateTime, ForeignKey, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlmodel import Field, Index, SQLModel, UniqueConstraint

from backend.models.base import TenantMixin, TimestampMixin, UUIDMixin, utcnow

# Canonical emitter kinds. Pinned via service-layer constants (no DB
# CHECK) so adding a new emitter kind later is a one-line code change
# rather than a migration. Tests pin the contract.
EMITTER_KIND_SYSTEM = "system"
EMITTER_KIND_AGENT = "agent"
EMITTER_KIND_USER_DIRECT = "user_direct"

EMITTER_KINDS: tuple[str, ...] = (
    EMITTER_KIND_SYSTEM,
    EMITTER_KIND_AGENT,
    EMITTER_KIND_USER_DIRECT,
)


@dataclass(frozen=True)
class EmitterEnvelope:
    """Describes who emitted an edge and the context they were in.

    The envelope splits across persistence layers: ``emitter_kind``,
    ``user_id``, ``model_id``, and ``conversation_id`` land in
    promoted ``asset_edges`` columns for indexable filtering;
    ``tool_name``, ``turn_index``, and ``run_id`` go into the
    ``edge_metadata`` JSONB for drill-down without indexing overhead.

    The default envelope (no args) represents a system-emitted edge
    with no user attribution — semantically equivalent to every
    pre-emitter-envelope row in the table. Real callers should pass
    at least ``user_id`` so accountability is preserved end-to-end;
    for agent edges, also set ``emitter_kind=EMITTER_KIND_AGENT``,
    ``model_id``, and ``conversation_id``.
    """

    emitter_kind: str = EMITTER_KIND_SYSTEM
    user_id: Optional[uuid.UUID] = None
    model_id: Optional[str] = None
    conversation_id: Optional[uuid.UUID] = None
    # Stored in edge_metadata, not as a column — useful for drill-down
    # but not common enough to warrant the index.
    tool_name: Optional[str] = None
    turn_index: Optional[int] = None
    run_id: Optional[uuid.UUID] = None
    # Extra opaque metadata the emitter wants attached. Merged with
    # any caller-supplied ``edge_metadata`` at write time.
    extra: dict[str, Any] = field(default_factory=dict)


class AssetEdge(UUIDMixin, TimestampMixin, TenantMixin, SQLModel, table=True):
    """One lineage edge from an upstream asset to a downstream asset."""

    __tablename__ = "asset_edges"
    __table_args__ = (
        # Re-emission of the same scoped edge and source/output locators is a
        # no-op. Locator fields are part of the key: one entity may be
        # produced by multiple source rows, and endpoint-only uniqueness would
        # silently discard that lineage. NULLs are treated as equal so a
        # whole-asset edge remains idempotent too.
        UniqueConstraint(
            "tenant_id",
            "project_branch_id",
            "upstream_kind",
            "upstream_id",
            "downstream_kind",
            "downstream_id",
            "edge_type",
            "locator",
            "downstream_locator",
            name="uq_asset_edge_endpoints_type",
            postgresql_nulls_not_distinct=True,
        ),
        # Downstream lookup: "who feeds this asset?"
        Index(
            "ix_asset_edges_downstream",
            "downstream_kind",
            "downstream_id",
        ),
        # Upstream lookup: "what does this asset feed?"
        Index(
            "ix_asset_edges_upstream",
            "upstream_kind",
            "upstream_id",
        ),
        # Tenant/branch-scoped graph traversal in the reverse direction. The
        # unique endpoint constraint already provides the matching upstream
        # ordering; this symmetric index lets bounded upstream walks aggregate
        # in index order instead of sorting every incoming edge.
        Index(
            "ix_asset_edges_tenant_branch_downstream_traversal",
            "tenant_id",
            "project_branch_id",
            "downstream_kind",
            "downstream_id",
            "upstream_kind",
            "upstream_id",
            "edge_type",
        ),
        # Citation reads must support tenant-defined citation verbs as well as
        # the built-ins. Excluding ``produces`` keeps these indexes small and
        # off the high-volume tabular materialization write path while still
        # covering every current citation and other low-volume edge type.
        Index(
            "ix_asset_edges_nonproduces_upstream_recent",
            "tenant_id",
            "project_branch_id",
            "upstream_kind",
            "upstream_id",
            "edge_type",
            "created_at",
            "id",
            postgresql_where=text("edge_type <> 'produces'"),
        ),
        Index(
            "ix_asset_edges_nonproduces_downstream_recent",
            "tenant_id",
            "project_branch_id",
            "downstream_kind",
            "downstream_id",
            "edge_type",
            "created_at",
            "id",
            postgresql_where=text("edge_type <> 'produces'"),
        ),
        Index(
            "ix_asset_edges_tenant_produces_lineage_cover",
            "tenant_id",
            "upstream_id",
            "downstream_id",
            postgresql_where=text(
                "upstream_kind = 'datatable' "
                "AND downstream_kind = 'entity' "
                "AND edge_type = 'produces'"
            ),
        ),
        # Emitter envelope query patterns. These must mirror the
        # CREATE INDEX statements in migration 0181 verbatim or
        # ``alembic revision --autogenerate`` will emit a perpetual
        # drift diff against this model.
        Index(
            "ix_asset_edges_tenant_conversation",
            "tenant_id",
            "conversation_id",
        ),
        Index(
            "ix_asset_edges_tenant_emitter_model",
            "tenant_id",
            "emitter_kind",
            "model_id",
        ),
    )

    upstream_kind: str = Field(max_length=64)
    project_branch_id: Optional[uuid.UUID] = Field(
        default=None,
        foreign_key="project_branches.id",
        index=True,
    )
    upstream_id: uuid.UUID = Field()
    downstream_kind: str = Field(max_length=64)
    downstream_id: uuid.UUID = Field()
    edge_type: str = Field(max_length=32)
    # Named ``edge_metadata`` on the Python side because ``metadata`` is
    # reserved on SQLModel's base class. The DB column stays
    # ``edge_metadata`` for the same reason — keeping the name
    # identical across layers avoids a surprise alias at query time.
    edge_metadata: Optional[dict[str, Any]] = Field(
        default=None,
        sa_column=Column(JSONB, nullable=True),
    )
    locator: Optional[dict[str, Any]] = Field(
        default=None,
        sa_column=Column(JSONB, nullable=True),
    )
    downstream_locator: Optional[dict[str, Any]] = Field(
        default=None,
        sa_column=Column(JSONB, nullable=True),
    )
    emitter_kind: str = Field(default=EMITTER_KIND_SYSTEM, max_length=32)
    model_id: Optional[str] = Field(default=None, max_length=64)
    conversation_id: Optional[uuid.UUID] = Field(default=None)
    created_by: Optional[uuid.UUID] = Field(default=None, foreign_key="users.id")


class AssetEdgeSnapshot(TenantMixin, SQLModel, table=True):
    """One source snapshot that re-observed a lineage edge.

    A tabular materialization re-observes every row of a snapshot. Pinning
    the snapshot's transaction into the edge locator made each snapshot a new
    ``asset_edges`` row, so a table re-ingested every few minutes accumulated
    hundreds of identical edges per entity, and every lineage read paid row
    security on each of them. The edge now carries the row locator alone and
    each snapshot that observed it is one narrow row here, with the
    attribution its own edge used to hold, so nothing a folded edge said is
    lost.

    Pins are read only through their edge and cascade with it. A pin is
    written in the scope of its edge, and branch merges relabel edges in
    place, so the pin needs no branch label of its own.
    """

    __tablename__ = "asset_edge_snapshots"

    edge_id: uuid.UUID = Field(
        sa_column=Column(
            ForeignKey("asset_edges.id", ondelete="CASCADE"),
            primary_key=True,
        )
    )
    transaction_id: uuid.UUID = Field(primary_key=True)
    materialization_run_id: Optional[uuid.UUID] = Field(default=None)
    edge_metadata: Optional[dict[str, Any]] = Field(
        default=None,
        sa_column=Column(JSONB, nullable=True),
    )
    emitter_kind: str = Field(default=EMITTER_KIND_SYSTEM, max_length=32)
    model_id: Optional[str] = Field(default=None, max_length=64)
    conversation_id: Optional[uuid.UUID] = Field(default=None)
    created_by: Optional[uuid.UUID] = Field(default=None, foreign_key="users.id")
    created_at: datetime = Field(
        default_factory=utcnow,
        sa_column=Column(DateTime(timezone=True), nullable=False),
    )


class AssetEdgeRead(SQLModel):
    """Response payload for a single edge."""

    model_config = {"from_attributes": True}

    id: uuid.UUID
    upstream_kind: str
    upstream_id: uuid.UUID
    downstream_kind: str
    downstream_id: uuid.UUID
    edge_type: str
    edge_metadata: Optional[dict[str, Any]]
    locator: Optional[dict[str, Any]]
    downstream_locator: Optional[dict[str, Any]]
    emitter_kind: str
    model_id: Optional[str]
    conversation_id: Optional[uuid.UUID]
    created_by: Optional[uuid.UUID]
    created_at: datetime
    updated_at: datetime


__all__ = [
    "EMITTER_KINDS",
    "EMITTER_KIND_AGENT",
    "EMITTER_KIND_SYSTEM",
    "EMITTER_KIND_USER_DIRECT",
    "AssetEdge",
    "AssetEdgeRead",
    "AssetEdgeSnapshot",
    "EmitterEnvelope",
]
