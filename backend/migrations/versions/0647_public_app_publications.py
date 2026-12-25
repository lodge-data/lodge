"""public app publications, their immutable bundles, and per-key request lanes

``public_app_publications`` holds the revocable public link of an app workspace
(the link's SHA-256 and the nonce it is derived from, never the link) and what
it currently serves; ``public_app_bundles`` holds each compiled bundle once per
content hash. ``api_keys.max_concurrent_requests`` bounds a key's own admission
lane.

Revision ID: 0647
Revises: 0646
Create Date: 2026-10-10 18:00:00.000000
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

from backend.core.db.tenant_policies import install_statements, tenant_tables

revision = "0647"
down_revision = "0646"
branch_labels = None
depends_on = None

_TABLES = ("public_app_publications", "public_app_bundles")


def upgrade() -> None:
    op.create_table(
        "public_app_publications",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("tenant_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("project_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("app_workspace_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("token_hash", sa.String(length=64), nullable=False),
        sa.Column("token_nonce", sa.String(length=64), nullable=False),
        sa.Column("display_name", sa.String(length=512), nullable=False),
        sa.Column("revision", sa.Integer(), nullable=False),
        sa.Column("bundle_sha256", sa.String(length=64), nullable=False),
        sa.Column("css", sa.Text(), nullable=False, server_default=sa.text("''")),
        sa.Column(
            "theme",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
            server_default=sa.text("'{}'::jsonb"),
        ),
        sa.Column("published_by", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column(
            "published_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("revoked_by", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(["project_id"], ["projects.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["app_workspace_id"], ["app_workspaces.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["published_by"], ["users.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["revoked_by"], ["users.id"], ondelete="SET NULL"),
        sa.UniqueConstraint("token_hash", name="uq_public_app_publications_token_hash"),
        sa.CheckConstraint("revision >= 1", name="ck_public_app_publications_revision"),
        sa.CheckConstraint(
            "length(bundle_sha256) = 64", name="ck_public_app_publications_bundle_sha256"
        ),
    )
    for column in ("tenant_id", "project_id", "app_workspace_id"):
        op.create_index(f"ix_public_app_publications_{column}", "public_app_publications", [column])
    op.create_index(
        "uq_public_app_publications_live_workspace",
        "public_app_publications",
        ["app_workspace_id"],
        unique=True,
        postgresql_where=sa.text("revoked_at IS NULL"),
    )

    op.create_table(
        "public_app_bundles",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("tenant_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("publication_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("project_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("app_workspace_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("revision", sa.Integer(), nullable=False),
        sa.Column("sha256", sa.String(length=64), nullable=False),
        sa.Column("byte_size", sa.Integer(), nullable=False),
        sa.Column("gzip_body", sa.LargeBinary(), nullable=False),
        sa.Column("created_by", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(
            ["publication_id"], ["public_app_publications.id"], ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(["project_id"], ["projects.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["app_workspace_id"], ["app_workspaces.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["created_by"], ["users.id"], ondelete="SET NULL"),
        sa.UniqueConstraint(
            "publication_id", "sha256", name="uq_public_app_bundles_publication_sha"
        ),
        sa.CheckConstraint("length(sha256) = 64", name="ck_public_app_bundles_sha256"),
        sa.CheckConstraint("byte_size > 0", name="ck_public_app_bundles_byte_size"),
    )
    for column in ("tenant_id", "publication_id", "project_id", "app_workspace_id"):
        op.create_index(f"ix_public_app_bundles_{column}", "public_app_bundles", [column])

    # A nullable column with no default is a catalog-only change: no rewrite.
    op.add_column("api_keys", sa.Column("max_concurrent_requests", sa.Integer(), nullable=True))

    # Tenant row-level security (0635) policed the tables that existed then;
    # tables created afterwards install their own policies.
    connection = op.get_bind()
    for table in tenant_tables(connection):
        if table.name in _TABLES:
            for statement in install_statements(table):
                op.execute(statement)


def downgrade() -> None:
    op.drop_column("api_keys", "max_concurrent_requests")
    op.drop_table("public_app_bundles")
    op.drop_table("public_app_publications")
