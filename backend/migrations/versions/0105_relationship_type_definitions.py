"""relationship_type_definitions

Revision ID: 0105
Revises: 0104
Create Date: 2026-04-28 00:00:00.000000

Tenant-level relationship type library — pairs with PR-23.1's
``entity_type_definitions``. Defines the canonical relationship
types (works_at, located_in, cites, etc.) once per tenant; each
carries the from/to entity-type names + cardinality semantics
the UI uses to draw the network graph.

``from_entity_type`` and ``to_entity_type`` reference the
``name`` column of ``entity_type_definitions`` (same tenant)
or the wildcard ``"*"`` for "any type". The reference is by
string, not FK — matches the existing ``Entity.entity_type``
column shape and lets the type library survive re-naming /
deprecation without cascading into relationship rows.

Cardinality is a closed set: ``one_to_one``, ``one_to_many``,
``many_to_one``, ``many_to_many``. CHECK enforced at the DB.
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0105"
down_revision: Union[str, None] = "0104"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _has_table(name: str) -> bool:
    return sa.inspect(op.get_bind()).has_table(name)


def upgrade() -> None:
    if _has_table("relationship_type_definitions"):
        return
    op.create_table(
        "relationship_type_definitions",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("tenant_id", sa.Uuid(), nullable=True),
        sa.Column("name", sa.String(length=64), nullable=False),
        sa.Column("display_name", sa.String(length=128), nullable=False),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("from_entity_type", sa.String(length=64), nullable=False),
        sa.Column("to_entity_type", sa.String(length=64), nullable=False),
        sa.Column("cardinality", sa.String(length=32), nullable=False),
        sa.Column(
            "properties",
            sa.dialects.postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
            server_default=sa.text("'[]'::jsonb"),
        ),
        sa.Column("deprecated_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column(
            "created_by",
            sa.Uuid(),
            sa.ForeignKey("users.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.CheckConstraint(
            "cardinality IN ('one_to_one','one_to_many','many_to_one','many_to_many')",
            name="ck_relationship_type_def_cardinality",
        ),
    )
    op.create_index(
        "uq_relationship_type_def_tenant_name",
        "relationship_type_definitions",
        ["tenant_id", "name"],
        unique=True,
        postgresql_nulls_not_distinct=True,
    )
    op.create_index(
        "ix_relationship_type_def_tenant",
        "relationship_type_definitions",
        ["tenant_id"],
    )


def downgrade() -> None:
    op.drop_index(
        "ix_relationship_type_def_tenant",
        table_name="relationship_type_definitions",
    )
    op.drop_index(
        "uq_relationship_type_def_tenant_name",
        table_name="relationship_type_definitions",
    )
    op.drop_table("relationship_type_definitions")
