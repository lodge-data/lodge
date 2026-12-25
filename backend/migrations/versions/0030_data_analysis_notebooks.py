"""add data_analysis_notebooks + data_analysis_outputs tables

Revision ID: 0030
Revises: 0029
Create Date: 2026-04-17 00:00:00.000000

"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision: str = "0030"
down_revision: Union[str, None] = "0029"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "data_analysis_notebooks",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("project_id", sa.Uuid(), nullable=False),
        sa.Column("title", sa.String(length=512), nullable=False),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column(
            "cells",
            JSONB,
            nullable=False,
            server_default=sa.text("'[]'::jsonb"),
        ),
        sa.ForeignKeyConstraint(["project_id"], ["projects.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_data_analysis_notebooks_project_id",
        "data_analysis_notebooks",
        ["project_id"],
    )

    op.create_table(
        "data_analysis_outputs",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("notebook_id", sa.Uuid(), nullable=False),
        sa.Column("cell_id", sa.String(length=128), nullable=False),
        sa.Column("execution_count", sa.Integer(), nullable=False),
        sa.Column("stdout", sa.Text(), nullable=False, server_default=""),
        sa.Column("stderr", sa.Text(), nullable=False, server_default=""),
        sa.Column("value_repr", sa.Text(), nullable=True),
        sa.Column("dataframe", JSONB, nullable=True),
        sa.Column("figure", JSONB, nullable=True),
        sa.Column("error", JSONB, nullable=True),
        sa.ForeignKeyConstraint(
            ["notebook_id"],
            ["data_analysis_notebooks.id"],
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_data_analysis_outputs_notebook_id",
        "data_analysis_outputs",
        ["notebook_id"],
    )
    # Common query shape: list outputs for a cell newest-first. Compound
    # index keeps both the filter and the sort off sequential scans.
    op.create_index(
        "ix_data_analysis_outputs_notebook_cell",
        "data_analysis_outputs",
        ["notebook_id", "cell_id", "execution_count"],
    )


def downgrade() -> None:
    op.drop_index(
        "ix_data_analysis_outputs_notebook_cell",
        table_name="data_analysis_outputs",
    )
    op.drop_index(
        "ix_data_analysis_outputs_notebook_id",
        table_name="data_analysis_outputs",
    )
    op.drop_table("data_analysis_outputs")
    op.drop_index(
        "ix_data_analysis_notebooks_project_id",
        table_name="data_analysis_notebooks",
    )
    op.drop_table("data_analysis_notebooks")
