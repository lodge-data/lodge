"""OAuth 2.1 clients, grants and refresh tokens for the MCP endpoint.

Revision ID: 0658
Revises: 0657
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

from backend.core.db.tenant_policies import install_statements, tenant_tables

revision = "0658"
down_revision = "0657"
branch_labels = None
depends_on = None

_UUID = postgresql.UUID(as_uuid=True)
_TS = sa.DateTime(timezone=True)
_TENANT_TABLES = ("oauth_grants", "oauth_refresh_tokens")


def upgrade() -> None:
    op.create_table(
        "oauth_clients",
        sa.Column("id", _UUID, primary_key=True),
        sa.Column("client_id", sa.String(64), nullable=False),
        sa.Column("client_secret_hash", sa.String(64), nullable=True),
        sa.Column("client_name", sa.String(200), nullable=False),
        sa.Column("redirect_uris", postgresql.JSONB(), nullable=False),
        sa.Column("token_endpoint_auth_method", sa.String(32), nullable=False),
        sa.Column(
            "registration",
            postgresql.JSONB(),
            nullable=False,
            server_default=sa.text("'{}'::jsonb"),
        ),
        sa.Column("created_at", _TS, nullable=False),
    )
    op.create_index("ix_oauth_clients_client_id", "oauth_clients", ["client_id"], unique=True)

    op.create_table(
        "oauth_grants",
        sa.Column("id", _UUID, primary_key=True),
        sa.Column("tenant_id", _UUID, nullable=True),
        sa.Column(
            "client_pk",
            _UUID,
            sa.ForeignKey("oauth_clients.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("user_id", _UUID, sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column(
            "project_id",
            _UUID,
            sa.ForeignKey("projects.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("scopes", postgresql.JSONB(), nullable=False),
        sa.Column("resource", sa.String(2000), nullable=False),
        sa.Column("redirect_uri", sa.String(2000), nullable=False),
        sa.Column("code_hash", sa.String(64), nullable=True),
        sa.Column("code_challenge", sa.String(128), nullable=False),
        sa.Column("code_expires_at", _TS, nullable=False),
        sa.Column("code_used_at", _TS, nullable=True),
        sa.Column(
            "access_key_id",
            _UUID,
            sa.ForeignKey("api_keys.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("created_at", _TS, nullable=False),
        sa.Column("revoked_at", _TS, nullable=True),
        sa.Column("revoked_reason", sa.String(32), nullable=True),
    )
    op.create_index("ix_oauth_grants_tenant_id", "oauth_grants", ["tenant_id"])
    op.create_index("ix_oauth_grants_code_hash", "oauth_grants", ["code_hash"], unique=True)
    op.create_index("ix_oauth_grants_client_pk", "oauth_grants", ["client_pk"])
    op.create_index("ix_oauth_grants_user_id", "oauth_grants", ["user_id"])
    op.create_index("ix_oauth_grants_project_id", "oauth_grants", ["project_id"])
    op.create_index("ix_oauth_grants_access_key_id", "oauth_grants", ["access_key_id"])

    op.create_table(
        "oauth_refresh_tokens",
        sa.Column("id", _UUID, primary_key=True),
        sa.Column("tenant_id", _UUID, nullable=True),
        sa.Column(
            "grant_id",
            _UUID,
            sa.ForeignKey("oauth_grants.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("token_hash", sa.String(64), nullable=False),
        sa.Column("created_at", _TS, nullable=False),
        sa.Column("expires_at", _TS, nullable=False),
        sa.Column("used_at", _TS, nullable=True),
    )
    op.create_index("ix_oauth_refresh_tokens_tenant_id", "oauth_refresh_tokens", ["tenant_id"])
    op.create_index(
        "ix_oauth_refresh_tokens_token_hash", "oauth_refresh_tokens", ["token_hash"], unique=True
    )
    op.create_index("ix_oauth_refresh_tokens_grant_id", "oauth_refresh_tokens", ["grant_id"])

    for table in tenant_tables(op.get_bind()):
        if table.name in _TENANT_TABLES:
            for statement in install_statements(table):
                op.execute(statement)


def downgrade() -> None:
    op.drop_table("oauth_refresh_tokens")
    op.drop_table("oauth_grants")
    op.drop_table("oauth_clients")
