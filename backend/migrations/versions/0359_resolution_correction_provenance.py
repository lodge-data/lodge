"""persist resolution prediction and correction provenance

Revision ID: 0359
Revises: 0358
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0359"
down_revision = "0358"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "entity_resolution_decisions",
        sa.Column("predicted_outcome", sa.String(length=64), nullable=True),
    )
    op.add_column(
        "entity_resolution_decisions",
        sa.Column("predicted_confidence", sa.Float(), nullable=True),
    )
    op.add_column(
        "entity_resolution_decisions",
        sa.Column(
            "prediction_metadata",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'{}'::jsonb"),
            nullable=False,
        ),
    )
    op.add_column(
        "entity_resolution_decisions",
        sa.Column("resolved_outcome", sa.String(length=64), nullable=True),
    )
    op.add_column(
        "entity_resolution_decisions",
        sa.Column("resolution_disposition", sa.String(length=32), nullable=True),
    )
    op.create_index(
        "ix_resolution_decisions_correction_export",
        "entity_resolution_decisions",
        ["project_id", "resolution_disposition", "decided_at"],
    )


def downgrade() -> None:
    op.drop_index(
        "ix_resolution_decisions_correction_export",
        table_name="entity_resolution_decisions",
    )
    op.drop_column("entity_resolution_decisions", "resolution_disposition")
    op.drop_column("entity_resolution_decisions", "resolved_outcome")
    op.drop_column("entity_resolution_decisions", "prediction_metadata")
    op.drop_column("entity_resolution_decisions", "predicted_confidence")
    op.drop_column("entity_resolution_decisions", "predicted_outcome")
