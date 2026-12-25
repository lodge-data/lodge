"""Per-user email sender identity.

Revision ID: 0374
Revises: 0373
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0374"
down_revision = "0373"
branch_labels = None
depends_on = None

_TABLE = "user_email_identities"


def upgrade() -> None:
    op.create_table(
        _TABLE,
        sa.Column("id", sa.Uuid(), primary_key=True, nullable=False),
        sa.Column(
            "user_id",
            sa.Uuid(),
            sa.ForeignKey("users.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "tenant_id",
            sa.Uuid(),
            sa.ForeignKey("tenants.id", ondelete="CASCADE"),
            nullable=True,
        ),
        sa.Column("from_address", sa.String(length=320), nullable=True),
        sa.Column("reply_to", sa.String(length=320), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("user_id", name="uq_user_email_identities_user"),
    )
    op.create_index("ix_user_email_identities_tenant_id", _TABLE, ["tenant_id"])


def downgrade() -> None:
    op.drop_table(_TABLE)
