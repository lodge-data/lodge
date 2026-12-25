"""add tenant_id to pending_user_invitations

Revision ID: 0097
Revises: 0096
Create Date: 2026-04-27 12:55:00.000000

Closes the PR-0.1 gap: ``pending_user_invitations`` was added in
0087 without the ``tenant_id`` column every other persistent table
carries, so the property-style "every model has tenant_id" guard
in ``test_tenant_id_foundation.py`` was failing on main.

Deployments that predate tenant activation leave ``tenant_id`` NULL,
matching the compatibility shape used by other tenant-backfilled
tables.
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0097"
down_revision = "0096"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "pending_user_invitations",
        sa.Column("tenant_id", sa.UUID(), nullable=True),
    )
    op.create_index(
        op.f("ix_pending_user_invitations_tenant_id"),
        "pending_user_invitations",
        ["tenant_id"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index(
        op.f("ix_pending_user_invitations_tenant_id"),
        table_name="pending_user_invitations",
    )
    op.drop_column("pending_user_invitations", "tenant_id")
