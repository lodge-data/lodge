"""Index each project's latest materialization claim for fair turn-taking.

Revision ID: 0676
Revises: 0675
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0676"
down_revision = "0675"
branch_labels = None
depends_on = None

_INDEX_NAME = "ix_tabular_ontology_runs_project_last_claim"
_TABLE = "tabular_ontology_materialization_runs"


def upgrade() -> None:
    # Built concurrently: the run table is written by live materializations
    # and a plain CREATE INDEX would block them for the whole build.
    with op.get_context().autocommit_block():
        op.create_index(
            _INDEX_NAME,
            _TABLE,
            ["project_id", sa.text("first_claimed_at DESC")],
            postgresql_where=sa.text("first_claimed_at IS NOT NULL"),
            postgresql_concurrently=True,
            if_not_exists=True,
        )


def downgrade() -> None:
    with op.get_context().autocommit_block():
        op.drop_index(
            _INDEX_NAME,
            table_name=_TABLE,
            postgresql_concurrently=True,
            if_exists=True,
        )
