"""entity_type_definitions

Revision ID: 0104
Revises: 0103
Create Date: 2026-04-28 00:00:00.000000

Tenant-level entity type library — the Foundry-style central
ontology layer. Defines canonical entity types (Person,
Organization, Publication, Grant, etc.) once per tenant; projects
reference these definitions and may optionally add local types.

Distinct from existing per-project ``ontology_schemas`` JSONB:
that table stays for project-local schema overrides; this new
table is the cross-project shared library.

Migration is purely additive — no rewrite of existing
``ontology_schemas`` rows. A separate project-extension surface
lets a project reference library types alongside its own local
ones.
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0104"
down_revision: Union[str, None] = "0103"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _has_table(name: str) -> bool:
    return sa.inspect(op.get_bind()).has_table(name)


def upgrade() -> None:
    if _has_table("entity_type_definitions"):
        return
    op.create_table(
        "entity_type_definitions",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("tenant_id", sa.Uuid(), nullable=True),
        sa.Column("name", sa.String(length=64), nullable=False),
        sa.Column("display_name", sa.String(length=128), nullable=False),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column(
            "properties",
            sa.dialects.postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
            server_default=sa.text("'[]'::jsonb"),
        ),
        sa.Column("icon", sa.String(length=64), nullable=True),
        sa.Column("color", sa.String(length=7), nullable=True),
        sa.Column("deprecated_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column(
            "created_by",
            sa.Uuid(),
            sa.ForeignKey("users.id", ondelete="SET NULL"),
            nullable=True,
        ),
    )
    # Unique on (tenant_id, name) with nulls_not_distinct so the
    # NULL-tenant slot has its own "person"/"organization" rows
    # without colliding with a real tenant's same-named types.
    op.create_index(
        "uq_entity_type_def_tenant_name",
        "entity_type_definitions",
        ["tenant_id", "name"],
        unique=True,
        postgresql_nulls_not_distinct=True,
    )
    op.create_index(
        "ix_entity_type_def_tenant",
        "entity_type_definitions",
        ["tenant_id"],
    )


def downgrade() -> None:
    op.drop_index("ix_entity_type_def_tenant", table_name="entity_type_definitions")
    op.drop_index("uq_entity_type_def_tenant_name", table_name="entity_type_definitions")
    op.drop_table("entity_type_definitions")
