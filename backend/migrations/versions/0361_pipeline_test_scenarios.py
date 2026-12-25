"""Persist managed pipeline test scenarios.

Revision ID: 0361
Revises: 0360
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0361"
down_revision = "0360"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "managed_pipeline_definitions",
        sa.Column(
            "test_scenarios",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'[]'::jsonb"),
            nullable=False,
        ),
    )


def downgrade() -> None:
    op.drop_column("managed_pipeline_definitions", "test_scenarios")
