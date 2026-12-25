"""Index canonical relationship endpoint lookups.

Revision ID: 0220
Revises: 0219
Create Date: 2026-05-27 16:00:00.000000
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0220"
down_revision: Union[str, None] = "0219"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


ENDPOINT_INDEX_NAME = "ix_entity_relationships_from_to_type"
PROJECT_INDEX_NAME = "ix_entity_relationships_project_from_to_type"
TABLE_NAME = "entity_relationships"


def _index_exists(table: str, name: str) -> bool:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    if not inspector.has_table(table):
        return False
    return name in {idx["name"] for idx in inspector.get_indexes(table)}


def upgrade() -> None:
    if not _index_exists(TABLE_NAME, ENDPOINT_INDEX_NAME):
        op.create_index(
            ENDPOINT_INDEX_NAME,
            TABLE_NAME,
            ["from_entity_id", "to_entity_id", "relationship_type"],
        )
    if not _index_exists(TABLE_NAME, PROJECT_INDEX_NAME):
        op.create_index(
            PROJECT_INDEX_NAME,
            TABLE_NAME,
            ["project_id", "from_entity_id", "to_entity_id", "relationship_type"],
        )


def downgrade() -> None:
    if _index_exists(TABLE_NAME, PROJECT_INDEX_NAME):
        op.drop_index(PROJECT_INDEX_NAME, table_name=TABLE_NAME)
    if _index_exists(TABLE_NAME, ENDPOINT_INDEX_NAME):
        op.drop_index(ENDPOINT_INDEX_NAME, table_name=TABLE_NAME)
