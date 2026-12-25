"""Add workflow operation provenance envelopes.

Revision ID: 0283
Revises: 0282
Create Date: 2026-06-08
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy import inspect
from sqlalchemy.dialects import postgresql

revision = "0307"
down_revision = "0306"
branch_labels = None
depends_on = None


def _has_column(table_name: str, column_name: str) -> bool:
    bind = op.get_bind()
    return any(
        column["name"] == column_name
        for column in inspect(bind).get_columns(table_name)
    )


def upgrade() -> None:
    if not _has_column("workflow_operations", "provenance_emitter"):
        op.add_column(
            "workflow_operations",
            sa.Column(
                "provenance_emitter",
                postgresql.JSONB(astext_type=sa.Text()),
                server_default="{}",
                nullable=False,
            ),
        )
    if not _has_column("workflow_operations", "ai_provenance"):
        op.add_column(
            "workflow_operations",
            sa.Column(
                "ai_provenance",
                postgresql.JSONB(astext_type=sa.Text()),
                server_default="{}",
                nullable=False,
            ),
        )


def downgrade() -> None:
    if _has_column("workflow_operations", "ai_provenance"):
        op.drop_column("workflow_operations", "ai_provenance")
    if _has_column("workflow_operations", "provenance_emitter"):
        op.drop_column("workflow_operations", "provenance_emitter")
