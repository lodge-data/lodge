"""Bound spatial source-claim reassignment lookups."""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0461"
down_revision: Union[str, None] = "0460"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

INDEX_NAME = "ix_spatial_frame_transform_source_claim_lookup"


def upgrade() -> None:
    with op.get_context().autocommit_block():
        op.create_index(
            INDEX_NAME,
            "spatial_frame_transforms",
            ["site_model_id", "write_scope", "observed_at", "project_branch_id"],
            unique=False,
            postgresql_concurrently=True,
            postgresql_where=sa.text("source_locator IS NOT NULL AND observed_at IS NOT NULL"),
            if_not_exists=True,
        )


def downgrade() -> None:
    with op.get_context().autocommit_block():
        op.drop_index(
            INDEX_NAME,
            table_name="spatial_frame_transforms",
            postgresql_concurrently=True,
            if_exists=True,
        )
