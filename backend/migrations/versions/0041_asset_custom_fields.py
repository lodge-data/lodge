"""create asset_custom_field_schemas and asset_custom_field_values

Revision ID: 0041
Revises: 0040
Create Date: 2026-04-18 16:15:00.000000

Two cooperating tables: admin-managed schema definitions per asset
kind, and per-asset user-set values. Values reference their schema
by ``(tenant_id, asset_kind, field_name)`` triple rather than FK so
an orphaned value row (schema deleted) stays queryable for history.
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision: str = "0041"
down_revision: Union[str, None] = "0040"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _has_table(name: str) -> bool:
    bind = op.get_bind()
    return sa.inspect(bind).has_table(name)


def upgrade() -> None:
    if not _has_table("asset_custom_field_schemas"):
        op.create_table(
            "asset_custom_field_schemas",
            sa.Column("id", sa.Uuid(), primary_key=True),
            sa.Column("tenant_id", sa.Uuid(), nullable=True),
            sa.Column("asset_kind", sa.String(length=64), nullable=False),
            sa.Column("field_name", sa.String(length=64), nullable=False),
            sa.Column("field_type", sa.String(length=16), nullable=False),
            sa.Column("required", sa.Boolean(), nullable=False, server_default=sa.text("false")),
            sa.Column("options", JSONB(), nullable=True),
            sa.Column("display_order", sa.Integer(), nullable=False, server_default=sa.text("0")),
            sa.Column("created_by", sa.Uuid(), nullable=True),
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
            sa.ForeignKeyConstraint(["created_by"], ["users.id"]),
            sa.UniqueConstraint(
                "tenant_id",
                "asset_kind",
                "field_name",
                name="uq_asset_cf_schema_kind_field",
                postgresql_nulls_not_distinct=True,
            ),
        )
        op.create_index(
            "ix_asset_custom_field_schemas_tenant_id",
            "asset_custom_field_schemas",
            ["tenant_id"],
        )
        op.create_index(
            "ix_asset_custom_field_schemas_created_by",
            "asset_custom_field_schemas",
            ["created_by"],
        )
        op.create_index(
            "ix_asset_custom_field_schemas_asset_kind",
            "asset_custom_field_schemas",
            ["asset_kind"],
        )

    if not _has_table("asset_custom_field_values"):
        op.create_table(
            "asset_custom_field_values",
            sa.Column("id", sa.Uuid(), primary_key=True),
            sa.Column("tenant_id", sa.Uuid(), nullable=True),
            sa.Column("project_id", sa.Uuid(), nullable=False),
            sa.Column("asset_kind", sa.String(length=64), nullable=False),
            sa.Column("asset_id", sa.Uuid(), nullable=False),
            sa.Column("field_name", sa.String(length=64), nullable=False),
            sa.Column("value", JSONB(), nullable=True),
            sa.Column("updated_by", sa.Uuid(), nullable=True),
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
            sa.ForeignKeyConstraint(["project_id"], ["projects.id"]),
            sa.ForeignKeyConstraint(["updated_by"], ["users.id"]),
            sa.UniqueConstraint(
                "project_id",
                "asset_kind",
                "asset_id",
                "field_name",
                name="uq_asset_cf_value_asset_field",
            ),
        )
        op.create_index(
            "ix_asset_custom_field_values_tenant_id",
            "asset_custom_field_values",
            ["tenant_id"],
        )
        op.create_index(
            "ix_asset_custom_field_values_project_id",
            "asset_custom_field_values",
            ["project_id"],
        )
        op.create_index(
            "ix_asset_custom_field_values_updated_by",
            "asset_custom_field_values",
            ["updated_by"],
        )


def downgrade() -> None:
    op.drop_index(
        "ix_asset_custom_field_values_updated_by",
        table_name="asset_custom_field_values",
    )
    op.drop_index(
        "ix_asset_custom_field_values_project_id",
        table_name="asset_custom_field_values",
    )
    op.drop_index(
        "ix_asset_custom_field_values_tenant_id",
        table_name="asset_custom_field_values",
    )
    op.drop_table("asset_custom_field_values")

    op.drop_index(
        "ix_asset_custom_field_schemas_asset_kind",
        table_name="asset_custom_field_schemas",
    )
    op.drop_index(
        "ix_asset_custom_field_schemas_created_by",
        table_name="asset_custom_field_schemas",
    )
    op.drop_index(
        "ix_asset_custom_field_schemas_tenant_id",
        table_name="asset_custom_field_schemas",
    )
    op.drop_table("asset_custom_field_schemas")
