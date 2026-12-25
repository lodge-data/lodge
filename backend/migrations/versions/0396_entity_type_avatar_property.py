"""Let an entity type name the property that supplies its avatar.

Revision ID: 0396
Revises: 0395
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0396"
down_revision = "0395"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "entity_type_definitions",
        sa.Column("avatar_property", sa.String(length=128), nullable=True),
    )


def downgrade() -> None:
    op.drop_column("entity_type_definitions", "avatar_property")
