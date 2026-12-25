"""add citation_metadata column to published_datasets

Revision ID: 0065
Revises: 0064
Create Date: 2026-04-19 03:45:00.000000

Citation-ready metadata per publication. Nullable so existing
rows remain valid — callers populate on-demand via 11.2's
citation generator or the admin metadata editor. See
``backend/models/publishing.py`` for the schema shape.
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision: str = "0065"
down_revision: Union[str, None] = "0064"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _has_column(table: str, column: str) -> bool:
    cols = {c["name"] for c in sa.inspect(op.get_bind()).get_columns(table)}
    return column in cols


def upgrade() -> None:
    if _has_column("published_datasets", "citation_metadata"):
        return
    op.add_column(
        "published_datasets",
        sa.Column("citation_metadata", JSONB, nullable=True),
    )


def downgrade() -> None:
    # Symmetric idempotence with ``upgrade`` — if ``upgrade``
    # was a no-op because the column already existed (partial
    # deploy, manually run migration), the matching downgrade
    # must not crash. A failed rollback is an operational risk
    # on self-hosted deployments.
    if _has_column("published_datasets", "citation_metadata"):
        op.drop_column("published_datasets", "citation_metadata")
