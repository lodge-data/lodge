"""lineage emitter envelope + edge type registry + corrections

Revision ID: 0181
Revises: 0180
Create Date: 2026-05-10 00:00:00.000000

Foundation for citation-aware lineage.

Three orthogonal changes, bundled because they all serve the same
read path:

1. Extend ``asset_edges`` with four columns that promote
   emitter-provenance from JSONB metadata into queryable columns:

   - ``locator JSONB`` — sub-asset citation precision. Shape varies
     by upstream/downstream kind ({row_ids: [...]} for tables,
     {paragraph_id: N} for documents, etc.). NULL means "the edge
     applies to the whole asset," which is the case for every
     pre-existing row.

   - ``emitter_kind VARCHAR`` — ``'system'`` / ``'agent'`` /
     ``'user_direct'``. Defaults to ``'system'`` so backfill and
     unattributed inserts both land in the same well-defined slot.

   - ``model_id VARCHAR`` — Claude model identifier for
     agent-emitted edges (literal string like ``'claude-opus-4-7'``
     — don't abstract; later we want to ask "which model said
     this?" and the answer needs to be precise).

   - ``conversation_id UUID`` — agent conversation/session that
     produced the edge. Lets us answer "show me everything this
     conversation wrote" without conversation having to be a
     first-class lineage node.

2. New ``asset_edge_type_definitions`` table — per-tenant registry
   of valid edge types (mirrors ``entity_type_definitions``). Seeded
   here with the five system edge types currently in use; the
   citation vocabulary (``cites``, ``quotes_from``, ...) is seeded by
   the dedicated citation vocabulary migration. Validation of writes
   against this registry depends on those seeds, so this migration is
   purely additive.

3. New ``asset_edge_corrections`` table — append-only audit log of
   user edits to existing edges. When a user fixes an agent-emitted
   citation (e.g., the agent claimed paragraph 17, user changes it
   to 19), we preserve the original target/locator here rather than
   overwriting. The pre-correction state is the training-data
   label; losing it costs us the signal.

Migration is purely additive. The default on ``emitter_kind``
backfills every existing row to ``'system'`` automatically at DDL
time — no separate UPDATE pass needed.
"""

from __future__ import annotations

import uuid
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision: str = "0181"
down_revision: Union[str, None] = "0180"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


# Deterministic UUIDs for the seed rows. Pinned so the same row has
# the same id across environments and across re-applies — important
# because downstream PRs will reference these by id (FK from
# ``asset_edges.edge_type`` validation, e.g.). Generated via
# ``uuid.uuid5(uuid.NAMESPACE_OID, "lodge.asset_edge_type:" + name)``
# at authoring time and frozen here.
_SEED_EDGE_TYPES: tuple[tuple[str, str, str, str], ...] = (
    # (id, name, display_name, description)
    (
        "0e2c8a44-5d23-5f5b-9b6d-3b1f0e90a8e7",
        "derived_from",
        "Derived from",
        "Downstream asset was computed from the upstream asset (transform output, "
        "pipeline derivation, publication revision parent).",
    ),
    (
        "c1a3a17b-6c8d-5e4a-9a2c-7d5f1c4b8a2d",
        "publishes",
        "Publishes",
        "Upstream source (document, network, analysis, datatable) was published "
        "into the downstream ``PublishedDataset``.",
    ),
    (
        "f7e1b4c2-3d9a-5e6f-8b0a-1c2d3e4f5a6b",
        "edited_from",
        "Edited from",
        "Downstream asset was created from the upstream by user/agent edit "
        "(document → document_workspace).",
    ),
    (
        "a8b7c6d5-e4f3-5a2b-9c1d-0e9f8a7b6c5d",
        "deidentified_from",
        "Deidentified from",
        "Downstream document is a redacted/deidentified copy of the upstream document.",
    ),
    (
        "5b4a3c2d-1e0f-5a9b-8c7d-6e5f4a3b2c1d",
        "produces",
        "Produces",
        "Upstream asset produced the downstream as a structured output (document "
        "extraction → entity, transform run → datatable).",
    ),
)


def _has_table(name: str) -> bool:
    return sa.inspect(op.get_bind()).has_table(name)


def _has_column(table: str, column: str) -> bool:
    inspector = sa.inspect(op.get_bind())
    return column in {c["name"] for c in inspector.get_columns(table)}


def upgrade() -> None:
    # ----- 1) asset_edges column additions ----------------------------
    # Each column is guarded so re-running the migration on a partly-
    # applied database doesn't error. The ``emitter_kind`` server_default
    # backfills every existing row to ``'system'`` without a separate
    # UPDATE pass — Postgres applies the default to existing rows at
    # ADD COLUMN time when ``server_default`` is set on a NOT NULL column.
    if not _has_column("asset_edges", "locator"):
        op.add_column(
            "asset_edges",
            sa.Column("locator", JSONB(), nullable=True),
        )
    if not _has_column("asset_edges", "emitter_kind"):
        op.add_column(
            "asset_edges",
            sa.Column(
                "emitter_kind",
                sa.String(length=32),
                nullable=False,
                server_default=sa.text("'system'"),
            ),
        )
    if not _has_column("asset_edges", "model_id"):
        op.add_column(
            "asset_edges",
            sa.Column("model_id", sa.String(length=64), nullable=True),
        )
    if not _has_column("asset_edges", "conversation_id"):
        op.add_column(
            "asset_edges",
            sa.Column("conversation_id", sa.Uuid(), nullable=True),
        )

    # Composite indexes for the three primary emitter query patterns.
    # ``IF NOT EXISTS`` because Alembic's create_index doesn't natively
    # support that flag — we go through op.execute for idempotency.
    op.execute(
        sa.text(
            "CREATE INDEX IF NOT EXISTS ix_asset_edges_tenant_conversation "
            "ON asset_edges (tenant_id, conversation_id)"
        )
    )
    op.execute(
        sa.text(
            "CREATE INDEX IF NOT EXISTS ix_asset_edges_tenant_emitter_model "
            "ON asset_edges (tenant_id, emitter_kind, model_id)"
        )
    )

    # ----- 2) asset_edge_type_definitions -----------------------------
    if not _has_table("asset_edge_type_definitions"):
        op.create_table(
            "asset_edge_type_definitions",
            sa.Column("id", sa.Uuid(), primary_key=True),
            sa.Column("tenant_id", sa.Uuid(), nullable=True),
            sa.Column("name", sa.String(length=64), nullable=False),
            sa.Column("display_name", sa.String(length=128), nullable=False),
            sa.Column("description", sa.Text(), nullable=True),
            # ``category`` mirrors AssetKind's StrEnum pattern: stored as
            # a varchar, constrained at the service layer rather than via
            # a DB CHECK so adding a new category later is a one-line
            # code change rather than a migration. Allowed values:
            # ``'system'`` (Lodge-emitted from materialization events),
            # ``'citation'`` (agent or user attribution citations),
            # ``'user'`` (custom tenant-defined types).
            sa.Column("category", sa.String(length=32), nullable=False),
            sa.Column("deprecated_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column(
                "created_at",
                sa.DateTime(timezone=True),
                nullable=False,
                server_default=sa.func.now(),
            ),
            sa.Column(
                "updated_at",
                sa.DateTime(timezone=True),
                nullable=False,
                server_default=sa.func.now(),
            ),
            sa.Column(
                "created_by",
                sa.Uuid(),
                sa.ForeignKey("users.id", ondelete="SET NULL"),
                nullable=True,
            ),
        )
        # Unique (tenant_id, name) with nulls_not_distinct: the
        # NULL-tenant slot gets its own namespace for system types
        # without colliding with any tenant's same-named extensions.
        op.create_index(
            "uq_asset_edge_type_def_tenant_name",
            "asset_edge_type_definitions",
            ["tenant_id", "name"],
            unique=True,
            postgresql_nulls_not_distinct=True,
        )
        op.create_index(
            "ix_asset_edge_type_def_tenant",
            "asset_edge_type_definitions",
            ["tenant_id"],
        )

        # Seed the five system edge types currently emitted in
        # production. tenant_id stays NULL — these are global defaults.
        # IDs are pinned (see ``_SEED_EDGE_TYPES``) so they're stable
        # across environments and re-applies.
        for row_id, name, display, description in _SEED_EDGE_TYPES:
            op.execute(
                sa.text(
                    "INSERT INTO asset_edge_type_definitions "
                    "(id, tenant_id, name, display_name, description, "
                    " category, created_at, updated_at) "
                    "VALUES (:id, NULL, :name, :display, :description, "
                    " 'system', NOW(), NOW())"
                ).bindparams(
                    id=uuid.UUID(row_id),
                    name=name,
                    display=display,
                    description=description,
                )
            )

    # ----- 3) asset_edge_corrections ----------------------------------
    if not _has_table("asset_edge_corrections"):
        op.create_table(
            "asset_edge_corrections",
            sa.Column("id", sa.Uuid(), primary_key=True),
            sa.Column("tenant_id", sa.Uuid(), nullable=True),
            sa.Column(
                "edge_id",
                sa.Uuid(),
                sa.ForeignKey("asset_edges.id", ondelete="CASCADE"),
                nullable=False,
            ),
            # Pre-correction snapshot. We don't snapshot the upstream
            # endpoint because corrections move where an edge points
            # (target / locator), not the edge source.
            sa.Column("previous_downstream_kind", sa.String(length=64), nullable=True),
            sa.Column("previous_downstream_id", sa.Uuid(), nullable=True),
            sa.Column("previous_locator", JSONB(), nullable=True),
            sa.Column(
                "created_by",
                sa.Uuid(),
                sa.ForeignKey("users.id", ondelete="SET NULL"),
                nullable=True,
            ),
            sa.Column("note", sa.Text(), nullable=True),
            sa.Column(
                "created_at",
                sa.DateTime(timezone=True),
                nullable=False,
                server_default=sa.func.now(),
            ),
            sa.Column(
                "updated_at",
                sa.DateTime(timezone=True),
                nullable=False,
                server_default=sa.func.now(),
            ),
        )
        op.create_index(
            "ix_asset_edge_corrections_edge",
            "asset_edge_corrections",
            ["edge_id"],
        )
        op.create_index(
            "ix_asset_edge_corrections_tenant",
            "asset_edge_corrections",
            ["tenant_id"],
        )


def downgrade() -> None:
    # 3) corrections
    if _has_table("asset_edge_corrections"):
        op.drop_index(
            "ix_asset_edge_corrections_tenant",
            table_name="asset_edge_corrections",
        )
        op.drop_index(
            "ix_asset_edge_corrections_edge",
            table_name="asset_edge_corrections",
        )
        op.drop_table("asset_edge_corrections")

    # 2) edge type registry
    if _has_table("asset_edge_type_definitions"):
        op.drop_index(
            "ix_asset_edge_type_def_tenant",
            table_name="asset_edge_type_definitions",
        )
        op.drop_index(
            "uq_asset_edge_type_def_tenant_name",
            table_name="asset_edge_type_definitions",
        )
        op.drop_table("asset_edge_type_definitions")

    # 1) asset_edges columns + indexes
    op.execute(sa.text("DROP INDEX IF EXISTS ix_asset_edges_tenant_emitter_model"))
    op.execute(sa.text("DROP INDEX IF EXISTS ix_asset_edges_tenant_conversation"))
    if _has_column("asset_edges", "conversation_id"):
        op.drop_column("asset_edges", "conversation_id")
    if _has_column("asset_edges", "model_id"):
        op.drop_column("asset_edges", "model_id")
    if _has_column("asset_edges", "emitter_kind"):
        op.drop_column("asset_edges", "emitter_kind")
    if _has_column("asset_edges", "locator"):
        op.drop_column("asset_edges", "locator")
