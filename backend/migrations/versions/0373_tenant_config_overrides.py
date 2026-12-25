"""Per-tenant config overrides.

Revision ID: 0373
Revises: 0372
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0373"
down_revision = "0372"
branch_labels = None
depends_on = None

_TABLE = "tenant_config_overrides"


def upgrade() -> None:
    op.create_table(
        _TABLE,
        sa.Column("id", sa.Uuid(), primary_key=True, nullable=False),
        sa.Column(
            "tenant_id",
            sa.Uuid(),
            sa.ForeignKey("tenants.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("key", sa.String(length=128), nullable=False),
        sa.Column("value", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column(
            "is_secret", sa.Boolean(), nullable=False, server_default=sa.false()
        ),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_by", sa.String(length=256), nullable=True),
        sa.UniqueConstraint(
            "tenant_id", "key", name="uq_tenant_config_override_scope"
        ),
    )
    op.create_index(
        "ix_tenant_config_overrides_tenant_id", _TABLE, ["tenant_id"]
    )


def downgrade() -> None:
    op.drop_table(_TABLE)
