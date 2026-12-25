"""Drop entity_type_definitions.strict_properties.

Entity writes now refuse every property a type does not declare, so the
per-type switch that turned that refusal on has nothing left to decide. The
downgrade restores the column with its old default (off) for every type; which
types had it on is not kept, since no write reads it any more.

Revision ID: 0667
Revises: 0666
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0667"
down_revision = "0666"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # The table is small, but a blocked ALTER queues every read behind it.
    op.execute("SET LOCAL lock_timeout = '10s'")
    op.drop_column("entity_type_definitions", "strict_properties")


def downgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '10s'")
    op.add_column(
        "entity_type_definitions",
        sa.Column(
            "strict_properties",
            sa.Boolean(),
            server_default=sa.false(),
            nullable=False,
        ),
    )
