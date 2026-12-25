"""tenant_share_agreements

Revision ID: 0101
Revises: 0100
Create Date: 2026-04-27 16:30:00.000000

Cross-tenant data sharing agreements. One row per
asset granted from owner-tenant to recipient-tenant. Soft-revoke
via ``revoked_at``; partial unique index on the active slot so
revoke + re-grant is supported without unique-constraint conflict.

CASCADE on both tenants.id FKs: a tenant purge sweeps every agreement
either side of it. Orphaned share rows have no
operational meaning.
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0101"
down_revision = "0100"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "tenant_share_agreements",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column(
            "tenant_owner_id",
            sa.UUID(),
            sa.ForeignKey("tenants.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "tenant_recipient_id",
            sa.UUID(),
            sa.ForeignKey("tenants.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("asset_kind", sa.String(length=64), nullable=False),
        sa.Column("asset_id", sa.UUID(), nullable=False),
        sa.Column(
            "granted_by_user_id",
            sa.UUID(),
            sa.ForeignKey("users.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "revoked_by_user_id",
            sa.UUID(),
            sa.ForeignKey("users.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id"),
    )
    # Partial unique on the active slot: revoke + re-grant works.
    op.create_index(
        "uq_tenant_share_active",
        "tenant_share_agreements",
        ["tenant_owner_id", "tenant_recipient_id", "asset_kind", "asset_id"],
        unique=True,
        postgresql_where=sa.text("revoked_at IS NULL"),
    )
    # Hot-path lookup: "does recipient tenant have a live share on
    # this asset?" Runs on every cross-tenant read once the read
    # paths integrate the check.
    op.create_index(
        "ix_tenant_share_recipient_active",
        "tenant_share_agreements",
        ["tenant_recipient_id", "asset_kind", "asset_id"],
        postgresql_where=sa.text("revoked_at IS NULL"),
    )


def downgrade() -> None:
    op.drop_index("ix_tenant_share_recipient_active", table_name="tenant_share_agreements")
    op.drop_index("uq_tenant_share_active", table_name="tenant_share_agreements")
    op.drop_table("tenant_share_agreements")
