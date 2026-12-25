"""Preserve relationship dates before mapping output repairs.

Revision ID: 0555
Revises: 0554
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0555"
down_revision = "0554"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "tabular_output_repair_backups",
        sa.Column(
            "run_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("tabular_ontology_materialization_runs.id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column("bundle_id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("before", postgresql.JSONB(), nullable=False),
    )


def downgrade():
    op.drop_table("tabular_output_repair_backups")
