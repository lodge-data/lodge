"""Index archived entities by their durable tabular source identity."""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0460"
down_revision: Union[str, None] = "0459"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

INDEX_NAME = "ix_entities_archived_source_identity"


def upgrade() -> None:
    with op.get_context().autocommit_block():
        op.create_index(
            INDEX_NAME,
            "entities",
            [
                "project_id",
                "tenant_id",
                "project_branch_id",
                "entity_type",
                "source_asset_id",
                "source_mapping_id",
                "source_identity_key",
            ],
            unique=False,
            postgresql_concurrently=True,
            postgresql_where=sa.text("archived_at IS NOT NULL AND source_identity_key IS NOT NULL"),
            if_not_exists=True,
        )


def downgrade() -> None:
    with op.get_context().autocommit_block():
        op.drop_index(
            INDEX_NAME,
            table_name="entities",
            postgresql_concurrently=True,
            if_exists=True,
        )
