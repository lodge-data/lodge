"""Entity valid-time columns and the type-level time binding.

Revision ID: 0566
Revises: 0565
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0566"
down_revision = "0565"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # Nullable, no default, no backfill: a NULL side is "unbounded", which is
    # exactly what every existing entity means today. Adding a nullable column
    # without a default is a catalog-only change on Postgres, so the entities
    # table is not rewritten.
    op.add_column("entities", sa.Column("valid_from", sa.DateTime(timezone=True), nullable=True))
    op.add_column("entities", sa.Column("valid_to", sa.DateTime(timezone=True), nullable=True))
    op.add_column(
        "entity_type_definitions",
        sa.Column(
            "time_binding",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
            server_default="{}",
        ),
    )


def downgrade() -> None:
    op.drop_column("entity_type_definitions", "time_binding")
    op.drop_column("entities", "valid_to")
    op.drop_column("entities", "valid_from")
