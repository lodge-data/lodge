"""Audit-chain verification run history (M03).

Records each scheduled or manual run of
``audit_chain.verify_chain``. Operators surface the most recent
``verified=true`` row to auditors as evidence the chain hasn't
been tampered since the last verified watermark.

Revision ID: 0156
Revises: 0155
Create Date: 2026-05-02 13:30:00.000000
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0156"
down_revision: Union[str, None] = "0155"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "audit_chain_verifications",
        sa.Column(
            "id",
            postgresql.UUID(as_uuid=True),
            primary_key=True,
            server_default=sa.text("gen_random_uuid()"),
        ),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=False),
        # ``verified`` / ``tampered`` / ``truncated`` — mirrors
        # VerifyResult.status. CHECK constraint enforces.
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("total_rows", sa.BigInteger, nullable=False),
        sa.Column("verified_rows", sa.BigInteger, nullable=False),
        sa.Column(
            "first_tamper_id",
            postgresql.UUID(as_uuid=True),
            nullable=True,
        ),
        sa.Column("first_tamper_reason", sa.Text, nullable=True),
        sa.Column("duration_ms", sa.Integer, nullable=False),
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
            "status IN ('verified', 'tampered', 'truncated')",
            name="audit_chain_verifications_status_check",
        ),
        sa.CheckConstraint(
            "source IN ('manual', 'scheduled')",
            name="audit_chain_verifications_source_check",
        ),
    )
    op.create_index(
        "ix_audit_chain_verifications_started_at",
        "audit_chain_verifications",
        [sa.text("started_at DESC")],
    )


def downgrade() -> None:
    op.drop_index(
        "ix_audit_chain_verifications_started_at",
        table_name="audit_chain_verifications",
    )
    op.drop_table("audit_chain_verifications")
