"""Drop annotative role templates.

Revision ID: 0270
Revises: 0265
Create Date: 2026-06-06

Role templates were never enforced by authorization. Keeping them in the
operator UI made them look like reusable access policies, so the current schema
removes the table rather than preserving a misleading control plane.
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

# revision identifiers, used by Alembic.
revision = "0270"
down_revision = "0265"
branch_labels = None
depends_on = None


def _has_table(name: str) -> bool:
    return sa.inspect(op.get_bind()).has_table(name)


def upgrade() -> None:
    if not _has_table("role_templates"):
        return
    op.drop_index("ix_role_template_created_by", table_name="role_templates", if_exists=True)
    op.drop_index("ix_role_template_tenant_id", table_name="role_templates", if_exists=True)
    op.drop_index("ix_role_template_name", table_name="role_templates", if_exists=True)
    op.drop_index("uq_role_template_tenant_name", table_name="role_templates", if_exists=True)
    op.drop_table("role_templates")


def downgrade() -> None:
    if _has_table("role_templates"):
        return
    op.create_table(
        "role_templates",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("tenant_id", sa.Uuid(), nullable=True),
        sa.Column("name", sa.String(length=128), nullable=False),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("base_role", sa.String(length=16), nullable=False),
        sa.Column("permissions", JSONB(), nullable=False, server_default="{}"),
        sa.Column("created_by", sa.Uuid(), sa.ForeignKey("users.id"), nullable=True),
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
