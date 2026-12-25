"""Persist reducing-mode preparation for fenced retry.

Revision ID: 0522
Revises: 0521
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0522"
down_revision: Union[str, None] = "0521"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_RUNS = "tabular_ontology_materialization_runs"


def upgrade() -> None:
    op.create_table(
        "tabular_materialization_preparation_cursors",
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("run_id", sa.Uuid(), nullable=False),
        sa.Column("generation", sa.Uuid(), nullable=False),
        sa.Column("aggregation", sa.String(length=64), nullable=False),
        sa.Column("prepared_row_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column(
            "preparation_complete", sa.Boolean(), nullable=False, server_default=sa.text("false")
        ),
        sa.Column("stream_fingerprint", sa.String(length=64), nullable=False),
        sa.Column("head_row_keys_checksum", sa.String(length=64), nullable=False),
        sa.ForeignKeyConstraint(["run_id"], [f"{_RUNS}.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("run_id"),
    )
    op.create_table(
        "tabular_materialization_prepared_rows",
        sa.Column("run_id", sa.Uuid(), nullable=False),
        sa.Column("generation", sa.Uuid(), nullable=False),
        sa.Column("ordinal", sa.BigInteger(), nullable=False),
        sa.Column("source_position", sa.BigInteger(), nullable=True),
        sa.Column("payload", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.CheckConstraint(
            "(source_position IS NULL) <> (payload IS NULL)",
            name="ck_tabular_materialization_prepared_row_representation",
        ),
        sa.ForeignKeyConstraint(["run_id"], [f"{_RUNS}.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("run_id", "generation", "ordinal"),
        prefixes=["UNLOGGED"],
    )


def downgrade() -> None:
    op.drop_table("tabular_materialization_prepared_rows")
    op.drop_table("tabular_materialization_preparation_cursors")
