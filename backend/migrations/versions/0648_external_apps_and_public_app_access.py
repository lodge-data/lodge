"""external apps and public app access policies

``external_apps`` registers a frontend built on the Lodge SDKs in a project: a
public app id (``lapp_...``), the web origins allowed to call Lodge as it, and
revocation. ``public_app_access_policies`` says, for a hosted app (by app
workspace) or an external app, whether anyone holding its link or id may read,
or only users the owner's identity provider signed in, and how their tokens
are verified: the provider preset, issuer, audiences, signing keys or an
encrypted shared secret, algorithms and clock skew; where the hosted page sends
users to sign in, which origins may frame it, and which claims the app reads.

Revision ID: 0648
Revises: 0647
Create Date: 2026-10-11 09:00:00.000000
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

from backend.core.db.tenant_policies import install_statements, tenant_tables

revision = "0648"
down_revision = "0647"
branch_labels = None
depends_on = None

_TABLES = ("external_apps", "public_app_access_policies")


def _jsonb(name: str, default: str) -> sa.Column:
    return sa.Column(
        name,
        postgresql.JSONB(astext_type=sa.Text()),
        nullable=False,
        server_default=sa.text(default),
    )


def upgrade() -> None:
    op.create_table(
        "external_apps",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("tenant_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("project_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("name", sa.String(length=200), nullable=False),
        sa.Column("app_id", sa.String(length=37), nullable=False),
        _jsonb("allowed_origins", "'[]'::jsonb"),
        sa.Column("created_by", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("revoked_by", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(["project_id"], ["projects.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["created_by"], ["users.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["revoked_by"], ["users.id"], ondelete="SET NULL"),
        sa.UniqueConstraint("app_id", name="uq_external_apps_app_id"),
        sa.CheckConstraint("app_id ~ '^lapp_[0-9a-f]{32}$'", name="ck_external_apps_app_id"),
    )
    for column in ("tenant_id", "project_id"):
        op.create_index(f"ix_external_apps_{column}", "external_apps", [column])

    op.create_table(
        "public_app_access_policies",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("tenant_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("project_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("app_workspace_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("external_app_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("mode", sa.Text(), nullable=False, server_default=sa.text("'link'")),
        sa.Column("provider", sa.Text(), nullable=False, server_default=sa.text("'custom'")),
        _jsonb("provider_input", "'{}'::jsonb"),
        sa.Column("key_source", sa.Text(), nullable=False, server_default=sa.text("'jwks_url'")),
        sa.Column("issuer", sa.Text(), nullable=True),
        _jsonb("audiences", "'[]'::jsonb"),
        sa.Column("jwks_url", sa.Text(), nullable=True),
        sa.Column("jwks", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("shared_secret_encrypted", sa.Text(), nullable=True),
        _jsonb("algorithms", "'[\"RS256\"]'::jsonb"),
        sa.Column("clock_skew_seconds", sa.Integer(), nullable=False, server_default=sa.text("60")),
        sa.Column("sign_in_url", sa.Text(), nullable=True),
        _jsonb("embed_origins", "'[]'::jsonb"),
        _jsonb("claims", '\'["sub", "email", "name"]\'::jsonb'),
        sa.Column("updated_by", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(["project_id"], ["projects.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["app_workspace_id"], ["app_workspaces.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["external_app_id"], ["external_apps.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["updated_by"], ["users.id"], ondelete="SET NULL"),
        sa.UniqueConstraint("app_workspace_id", name="uq_public_app_access_policies_workspace"),
        sa.UniqueConstraint("external_app_id", name="uq_public_app_access_policies_external_app"),
        sa.CheckConstraint(
            "(app_workspace_id IS NULL) <> (external_app_id IS NULL)",
            name="ck_public_app_access_policies_owner",
        ),
        sa.CheckConstraint(
            "mode IN ('link', 'signed_in')", name="ck_public_app_access_policies_mode"
        ),
        sa.CheckConstraint(
            "clock_skew_seconds BETWEEN 0 AND 120",
            name="ck_public_app_access_policies_clock_skew",
        ),
        sa.CheckConstraint(
            "provider IN ('supabase', 'auth0', 'clerk', 'firebase', 'cognito', 'oidc', 'custom')",
            name="ck_public_app_access_policies_provider",
        ),
        sa.CheckConstraint(
            "key_source IN ('jwks_url', 'jwks', 'shared_secret')",
            name="ck_public_app_access_policies_key_source",
        ),
        sa.CheckConstraint(
            "mode = 'link' OR (issuer IS NOT NULL AND jsonb_array_length(audiences) > 0 "
            "AND jsonb_array_length(algorithms) > 0 AND ("
            "(key_source = 'jwks_url' AND jwks_url IS NOT NULL) "
            "OR (key_source = 'jwks' AND jwks IS NOT NULL) "
            "OR (key_source = 'shared_secret' AND shared_secret_encrypted IS NOT NULL)))",
            name="ck_public_app_access_policies_signed_in",
        ),
    )
    for column in ("tenant_id", "project_id"):
        op.create_index(
            f"ix_public_app_access_policies_{column}", "public_app_access_policies", [column]
        )

    # Tables created after tenant row-level security (0635) install their own
    # policies, as app publications do (0647).
    connection = op.get_bind()
    for table in tenant_tables(connection):
        if table.name in _TABLES:
            for statement in install_statements(table):
                op.execute(statement)


def downgrade() -> None:
    op.drop_table("public_app_access_policies")
    op.drop_table("external_apps")
