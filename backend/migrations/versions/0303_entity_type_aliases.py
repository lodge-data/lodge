"""Add operator-curated type aliases to entity type definitions.

Open-vocabulary extraction mints type variants (team / sports_team /
football_team) that split identical entities across type-scoped
resolution contracts. Aliases let operators canonicalize raw types at
ingest, mirroring predicate_aliases on relationship type definitions.
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "0303"
down_revision = "0302"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "entity_type_definitions",
        sa.Column("type_aliases", JSONB, nullable=False, server_default="[]"),
    )


def downgrade() -> None:
    op.drop_column("entity_type_definitions", "type_aliases")
