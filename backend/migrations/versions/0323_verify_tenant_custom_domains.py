"""Require verification before custom domains resolve.

Revision ID: 0323
Revises: 0322
"""

import sqlalchemy as sa
from alembic import op

revision = "0323"
down_revision = "0322"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "tenant_custom_domains",
        sa.Column("verification_token", sa.String(length=128), nullable=True),
    )
    op.add_column(
        "tenant_custom_domains",
        sa.Column(
            "verification_status",
            sa.String(length=16),
            nullable=False,
            server_default="pending",
        ),
    )
    op.add_column("tenant_custom_domains", sa.Column("verified_at", sa.DateTime(), nullable=True))
    op.add_column(
        "tenant_custom_domains",
        sa.Column("last_checked_at", sa.DateTime(), nullable=True),
    )
    op.add_column(
        "tenant_custom_domains",
        sa.Column("last_error", sa.String(length=128), nullable=True),
    )
    op.execute(
        """
        UPDATE tenant_custom_domains
        SET verification_token = 'legacy-unverified-' || id::text
        WHERE verification_token IS NULL
        """
    )
    op.alter_column("tenant_custom_domains", "verification_token", nullable=False)
    op.create_check_constraint(
        "ck_tenant_custom_domains_verification_status",
        "tenant_custom_domains",
        "verification_status IN ('pending', 'verified', 'failed')",
    )


def downgrade() -> None:
    op.drop_constraint(
        "ck_tenant_custom_domains_verification_status",
        "tenant_custom_domains",
        type_="check",
    )
    op.drop_column("tenant_custom_domains", "last_error")
    op.drop_column("tenant_custom_domains", "last_checked_at")
    op.drop_column("tenant_custom_domains", "verified_at")
    op.drop_column("tenant_custom_domains", "verification_status")
    op.drop_column("tenant_custom_domains", "verification_token")
