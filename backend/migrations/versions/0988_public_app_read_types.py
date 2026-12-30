"""Store the entity types an open link's visitors may read.

Null keeps a publication as it is today: its link answers for every type.

Revision ID: 0988_public_app_read_types
Revises: 0987_seed_project_roles
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0988_public_app_read_types"
down_revision = "0987_seed_project_roles"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "public_app_publications",
        sa.Column("read_entity_types", postgresql.JSONB(), nullable=True),
    )


def downgrade() -> None:
    op.drop_column("public_app_publications", "read_entity_types")
