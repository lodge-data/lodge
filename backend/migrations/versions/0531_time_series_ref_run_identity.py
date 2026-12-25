"""Persist time-series identity filters in the materialization run ledger.

Revision ID: 0531
Revises: 0530
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0531"
down_revision = "0530"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "tabular_materialization_run_entities",
        sa.Column("identity_filter_key", sa.Text(), nullable=True),
    )
    op.add_column(
        "tabular_materialization_run_entities",
        sa.Column("identity_filter", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
    )


def downgrade() -> None:
    op.drop_column("tabular_materialization_run_entities", "identity_filter")
    op.drop_column("tabular_materialization_run_entities", "identity_filter_key")
