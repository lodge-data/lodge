"""create role_templates table

Revision ID: 0058
Revises: 0057
Create Date: 2026-04-18 22:10:00.000000

Tenant-scoped admin-defined named presets. See
``backend/models/role_template.py`` for rationale.
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision: str = "0058"
down_revision: Union[str, None] = "0057"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _has_table(name: str) -> bool:
    return sa.inspect(op.get_bind()).has_table(name)


def upgrade() -> None:
    if _has_table("role_templates"):
        return
    op.create_table(
        "role_templates",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("tenant_id", sa.Uuid(), nullable=True),
        sa.Column("name", sa.String(length=128), nullable=False),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("base_role", sa.String(length=16), nullable=False),
        sa.Column(
            "permissions",
            JSONB(),
            nullable=False,
            server_default="{}",
        ),
        sa.Column(
            "created_by",
            sa.Uuid(),
            sa.ForeignKey("users.id"),
            nullable=True,
        ),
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
        sa.CheckConstraint(
            "base_role IN ('viewer', 'editor', 'admin')",
            name="ck_role_template_base_role",
        ),
    )
    op.create_index(
        "uq_role_template_tenant_name",
        "role_templates",
        ["tenant_id", "name"],
        unique=True,
        postgresql_nulls_not_distinct=True,
    )
    op.create_index("ix_role_template_name", "role_templates", ["name"])
    op.create_index("ix_role_template_tenant_id", "role_templates", ["tenant_id"])
    op.create_index("ix_role_template_created_by", "role_templates", ["created_by"])


def downgrade() -> None:
    op.drop_index("ix_role_template_created_by", table_name="role_templates")
    op.drop_index("ix_role_template_tenant_id", table_name="role_templates")
    op.drop_index("ix_role_template_name", table_name="role_templates")
    op.drop_index("uq_role_template_tenant_name", table_name="role_templates")
    op.drop_table("role_templates")
