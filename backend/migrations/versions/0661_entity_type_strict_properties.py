"""Per-type strict property mode: entity_type_definitions.strict_properties.

With it on, entity writes refuse a property the type does not declare. Off,
the default, an undeclared property is still written and the write response
carries a hint suggesting it be added to the type. No stored value changes.

The server_default lives on the DB column as well as the ORM: COPY-based
writers omit columns they were not handed, and a NOT NULL column defaulted
only in the model fails that COPY.

Revision ID: 0661
Revises: 0660
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0661"
down_revision = "0660"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # The table is small, but a blocked ALTER queues every read behind it.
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


def downgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '10s'")
    op.drop_column("entity_type_definitions", "strict_properties")
