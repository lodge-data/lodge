"""Tenant OIDC hardening: domain verification + safe rollback (K03).

Adds two tables and one column on ``tenant_oidc_configs``.

``tenant_oidc_domain_verifications`` tracks DNS TXT-record proof of
ownership for each domain in ``tenant_oidc_configs.allowed_email_domains``.
A row is in ``pending`` until the operator publishes the challenge
record and the verify endpoint resolves it; ``verified`` flips the
sign-in gate to honor the entry; ``failed`` records the last attempt
so the UI can surface the error.

``tenant_oidc_config_revisions`` is an append-only history of every
mutation to a config row. Each row captures the *pre-mutation*
snapshot so the rollback endpoint can restore the previous state in
one call. Plaintext secrets never enter this table — only the
``client_secret_encrypted`` ciphertext column is preserved.

The new ``require_verified_domain`` column on
``tenant_oidc_configs`` defaults FALSE so existing tenants whose
``allowed_email_domains`` is populated without verification rows are
NOT locked out. Operators opt in by flipping it true once their
verification rows are green.

Revision ID: 0144
Revises: 0143
Create Date: 2026-05-01 21:00:00.000000
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0144"
down_revision: Union[str, None] = "0143"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "tenant_oidc_configs",
        sa.Column(
            "require_verified_domain",
            sa.Boolean(),
            nullable=False,
            server_default=sa.text("false"),
        ),
    )

    op.create_table(
        "tenant_oidc_domain_verifications",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "tenant_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("tenants.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("domain", sa.String(length=255), nullable=False),
        sa.Column("challenge_token", sa.String(length=64), nullable=False),
        sa.Column(
            "status",
            sa.String(length=16),
            nullable=False,
            server_default=sa.text("'pending'"),
        ),
        sa.Column(
            "last_error",
            sa.Text(),
            nullable=True,
        ),
        sa.Column(
            "verified_at",
            sa.DateTime(timezone=True),
            nullable=True,
        ),
        sa.Column(
            "last_checked_at",
            sa.DateTime(timezone=True),
            nullable=True,
        ),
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
        sa.UniqueConstraint(
            "tenant_id",
            "domain",
            name="uq_tenant_oidc_domain_verifications_tenant_domain",
        ),
        sa.CheckConstraint(
            "status IN ('pending', 'verified', 'failed')",
            name="ck_tenant_oidc_domain_verifications_status",
        ),
    )
    op.create_index(
        "ix_tenant_oidc_domain_verifications_tenant_id",
        "tenant_oidc_domain_verifications",
        ["tenant_id"],
    )

    op.create_table(
        "tenant_oidc_config_revisions",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "tenant_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("tenants.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "config_id",
            postgresql.UUID(as_uuid=True),
            nullable=False,
        ),
        sa.Column(
            "verb",
            sa.String(length=32),
            nullable=False,
        ),
        sa.Column(
            "snapshot",
            postgresql.JSONB(),
            # Nullable: the very first revision for a config (the
            # upsert that creates it) has no pre-mutation state, so
            # snapshot=None represents the empty pre-state. Rolling
            # back to a None snapshot is the documented mechanism for
            # restoring "no config".
            nullable=True,
        ),
        sa.Column(
            "actor_id",
            postgresql.UUID(as_uuid=True),
            nullable=True,
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.CheckConstraint(
            "verb IN ('upsert', 'patch', 'delete', 'rollback')",
            name="ck_tenant_oidc_config_revisions_verb",
        ),
    )
    op.create_index(
        "ix_tenant_oidc_config_revisions_tenant_created",
        "tenant_oidc_config_revisions",
        ["tenant_id", sa.text("created_at DESC")],
    )


def downgrade() -> None:
    op.drop_index(
        "ix_tenant_oidc_config_revisions_tenant_created",
        table_name="tenant_oidc_config_revisions",
    )
    op.drop_table("tenant_oidc_config_revisions")
    op.drop_index(
        "ix_tenant_oidc_domain_verifications_tenant_id",
        table_name="tenant_oidc_domain_verifications",
    )
    op.drop_table("tenant_oidc_domain_verifications")
    op.drop_column("tenant_oidc_configs", "require_verified_domain")
