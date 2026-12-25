"""ontology_snapshots

Revision ID: 0107
Revises: 0106
Create Date: 2026-04-28 00:00:00.000000

Tenant-level snapshots of the ontology library — every snapshot
captures the full state of ``entity_type_definitions`` +
``relationship_type_definitions`` at a moment in time as a
single JSONB payload. The "what did the schema look like in
March?" audit view.

Append-only; existing snapshots are immutable. Operators
typically capture before a major change (merging type
hierarchies, deprecating types, ontology rewrites) so they can
diff or roll back the conceptual model.

Distinct from polymorphic ``asset_versions``: that table tracks
per-row asset history. This table captures the
WHOLE library at once — the right shape for ontology evolution
where the typical change is "rename Person to Researcher
across the board" rather than "change one row".

NULL ``tenant_id`` represents the instance-default-tenant slot,
matching the namespace convention for shared ontology rows.
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0107"
down_revision: Union[str, None] = "0106"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _has_table(name: str) -> bool:
    return sa.inspect(op.get_bind()).has_table(name)


def upgrade() -> None:
    if _has_table("ontology_snapshots"):
        return
    op.create_table(
        "ontology_snapshots",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("tenant_id", sa.Uuid(), nullable=True),
        sa.Column("label", sa.String(length=128), nullable=True),
        sa.Column(
            "snapshot",
            sa.dialects.postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
        ),
        sa.Column("entity_type_count", sa.Integer(), nullable=False),
        sa.Column("relationship_type_count", sa.Integer(), nullable=False),
        sa.Column("captured_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column(
            "captured_by",
            sa.Uuid(),
            sa.ForeignKey("users.id", ondelete="SET NULL"),
            nullable=True,
        ),
    )
    # Newest-first per-tenant lookup is the dominant read path
    # (admin UI lists "all snapshots since X" + "the latest").
    op.create_index(
        "ix_ontology_snapshots_tenant_captured",
        "ontology_snapshots",
        ["tenant_id", sa.text("captured_at DESC")],
    )


def downgrade() -> None:
    op.drop_index(
        "ix_ontology_snapshots_tenant_captured",
        table_name="ontology_snapshots",
    )
    op.drop_table("ontology_snapshots")
