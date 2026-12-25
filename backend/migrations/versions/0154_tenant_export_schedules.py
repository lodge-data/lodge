"""Encrypted tenant export schedules + run history (L07).

Adds two tables:

- ``tenant_export_schedules`` — one row per tenant that has opted
  in to scheduled encrypted exports. Carries the cron, retention
  window, and last-run pointer the dispatch tick uses to decide
  when to fire.
- ``tenant_exports`` — one row per export attempt (manual or
  scheduled). Persists the storage key, encryption-key
  fingerprint, size, and outcome so operators can list past
  exports + download them later.

Revision ID: 0154
Revises: 0153
Create Date: 2026-05-02 09:25:00.000000
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0154"
down_revision: Union[str, None] = "0153"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # Per-tenant schedule rows. tenant_id is unique because at most
    # one schedule per tenant — operators that need divergent
    # schedules for the same tenant should rebuild the row, not
    # accumulate.
    op.create_table(
        "tenant_export_schedules",
        sa.Column(
            "id",
            postgresql.UUID(as_uuid=True),
            primary_key=True,
            server_default=sa.text("gen_random_uuid()"),
        ),
        sa.Column(
            "tenant_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("tenants.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("enabled", sa.Boolean, nullable=False, server_default=sa.true()),
        sa.Column("cron", sa.String(length=64), nullable=False),
        sa.Column("retention_days", sa.Integer, nullable=False),
        # Set after each successful tick fire. NULL until the
        # first run.
        sa.Column("last_run_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.Column(
            "updated_by",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("users.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.UniqueConstraint("tenant_id", name="uq_tenant_export_schedules_tenant_id"),
        sa.CheckConstraint(
            "retention_days >= 1 AND retention_days <= 3650",
            name="tenant_export_schedules_retention_days_check",
        ),
    )

    # Run history. tenant_id is FK with ON DELETE CASCADE so when
    # an operator hard-deletes a tenant via L07's lifecycle the
    # export rows go too. The encrypted blobs themselves are
    # deleted by retention OR by an explicit purge run.
    op.create_table(
        "tenant_exports",
        sa.Column(
            "id",
            postgresql.UUID(as_uuid=True),
            primary_key=True,
            server_default=sa.text("gen_random_uuid()"),
        ),
        sa.Column(
            "tenant_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("tenants.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("status", sa.String(length=16), nullable=False),
        # Storage key relative to the configured object_storage
        # backend. NULL while running and on hard failures that
        # didn't reach the put step.
        sa.Column("storage_key", sa.String(length=512), nullable=True),
        sa.Column("size_bytes", sa.BigInteger, nullable=True),
        # First 8 bytes of sha256(encryption_key) base64-encoded.
        # Lets operators verify which key encrypted the archive
        # without storing the key itself.
        sa.Column("encryption_key_fingerprint", sa.String(length=32), nullable=True),
        sa.Column("error_text", sa.Text, nullable=True),
        sa.Column(
            "actor_user_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("users.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column(
            "source",
            sa.String(length=16),
            nullable=False,
            server_default="manual",
        ),
        sa.CheckConstraint(
            "status IN ('running', 'success', 'failure')",
            name="tenant_exports_status_check",
        ),
        sa.CheckConstraint(
            "source IN ('manual', 'scheduled')",
            name="tenant_exports_source_check",
        ),
    )
    # The dashboard reads "exports for this tenant, newest first" —
    # a composite index on (tenant_id, started_at DESC) keeps the
    # listing query cheap once the table accumulates years of
    # history.
    op.create_index(
        "ix_tenant_exports_tenant_started",
        "tenant_exports",
        ["tenant_id", sa.text("started_at DESC")],
    )
    # Retention sweep filters by started_at globally; a separate
    # index on started_at alone covers the "find old exports
    # across every tenant" query.
    op.create_index(
        "ix_tenant_exports_started_at",
        "tenant_exports",
        [sa.text("started_at DESC")],
    )


def downgrade() -> None:
    op.drop_index("ix_tenant_exports_started_at", table_name="tenant_exports")
    op.drop_index("ix_tenant_exports_tenant_started", table_name="tenant_exports")
    op.drop_table("tenant_exports")
    op.drop_table("tenant_export_schedules")
