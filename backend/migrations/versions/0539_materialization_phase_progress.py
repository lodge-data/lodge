"""Persist phase counters independently of committed source rows.

Revision ID: 0539
Revises: 0538
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "0539"
down_revision = "0538"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.add_column(
        "tabular_ontology_materialization_runs",
        sa.Column(
            "phase_progress",
            JSONB(),
            nullable=False,
            server_default=sa.text("'{}'::jsonb"),
        ),
    )


def downgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.drop_column("tabular_ontology_materialization_runs", "phase_progress")
