"""per-tenant OIDC configuration table

Revision ID: 0123
Revises: 0122
Create Date: 2026-04-28 00:00:00.000000
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0123"
down_revision: Union[str, None] = "0122"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "tenant_oidc_configs",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("tenant_id", sa.UUID(), nullable=False),
        sa.Column("provider_url", sa.String(length=1024), nullable=False),
        sa.Column("client_id", sa.String(length=512), nullable=False),
        sa.Column("client_secret_encrypted", sa.String(length=2048), nullable=False),
        sa.Column(
            "scopes",
            sa.String(length=512),
            nullable=False,
            server_default="openid email profile",
        ),
        sa.Column("provider_name", sa.String(length=128), nullable=False, server_default="SSO"),
        sa.Column("enabled", sa.Boolean(), nullable=False, server_default="true"),
        sa.Column(
            "allowed_email_domains",
            sa.String(length=4096),
            nullable=False,
            server_default="",
        ),
        sa.Column("auto_create_users", sa.Boolean(), nullable=False, server_default="true"),
        sa.Column("require_invitation", sa.Boolean(), nullable=False, server_default="false"),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["tenant_id"], ["tenants.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("tenant_id", name="uq_tenant_oidc_configs_tenant_id"),
    )
    op.create_index(
        "ix_tenant_oidc_configs_tenant_id",
        "tenant_oidc_configs",
        ["tenant_id"],
    )


def downgrade() -> None:
    op.drop_index("ix_tenant_oidc_configs_tenant_id", table_name="tenant_oidc_configs")
    op.drop_table("tenant_oidc_configs")
