"""Add ontology operation graph effect schema.

Revision ID: 0332
Revises: 0331
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0332"
down_revision = "0331"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "ontology_operation_type_definitions",
        sa.Column(
            "effect_schema",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default="{}",
            nullable=False,
        ),
    )


def downgrade() -> None:
    op.drop_column("ontology_operation_type_definitions", "effect_schema")
