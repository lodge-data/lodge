"""Backfill audit_chain_watermark.signature column

Revision ID: 0125
Revises: 0124
Create Date: 2026-04-28

Migration 0100 created the audit_chain_watermark table with a ``signature``
column (HMAC-SHA256 of total_rows + latest_hash, keyed on secret_key, for
tamper-evident defence against watermark rewriting).

On deployments that ran an earlier snapshot of migration 0100 — before the
signature field was added to the CREATE TABLE statement — the column is
missing. This migration adds it idempotently via IF NOT EXISTS so re-running
against a DB that already has the column is a no-op.
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0125"
down_revision = "0124"
branch_labels = None
depends_on = None


def upgrade() -> None:
    bind = op.get_bind()
    # Check whether the column already exists before adding it so this
    # migration is safe to run on any DB state.
    result = bind.execute(
        sa.text(
            """
            SELECT 1 FROM information_schema.columns
            WHERE table_name = 'audit_chain_watermark'
              AND column_name = 'signature'
            """
        )
    ).one_or_none()
    if result is None:
        op.add_column(
            "audit_chain_watermark",
            sa.Column("signature", sa.String(length=128), nullable=True),
        )


def downgrade() -> None:
    # Dropping the column on downgrade is safe; the chain verifier degrades
    # gracefully when the watermark row is missing.  The column is NOT NULL
    # capable but was added as nullable to allow a zero-downtime backfill.
    bind = op.get_bind()
    result = bind.execute(
        sa.text(
            """
            SELECT 1 FROM information_schema.columns
            WHERE table_name = 'audit_chain_watermark'
              AND column_name = 'signature'
            """
        )
    ).one_or_none()
    if result is not None:
        op.drop_column("audit_chain_watermark", "signature")
