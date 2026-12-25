"""Bind destructive mapping purges to the reviewed preview.

Revision ID: 0510
Revises: 0509
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0510"
down_revision = "0509"
branch_labels = None
depends_on = None

TABLE = "tabular_ontology_mapping_purge_runs"
INDEX = "ix_tabular_ontology_mapping_purge_runs_preview_run_id"
FOREIGN_KEY = "fk_tabular_mapping_purge_preview_run"


def upgrade() -> None:
    op.add_column(TABLE, sa.Column("preview_run_id", sa.Uuid(), nullable=True))
    op.create_foreign_key(
        FOREIGN_KEY,
        TABLE,
        TABLE,
        ["preview_run_id"],
        ["id"],
        ondelete="RESTRICT",
    )
    op.create_index(INDEX, TABLE, ["preview_run_id"], unique=False)


def downgrade() -> None:
    op.drop_index(INDEX, table_name=TABLE)
    op.drop_constraint(FOREIGN_KEY, TABLE, type_="foreignkey")
    op.drop_column(TABLE, "preview_run_id")
