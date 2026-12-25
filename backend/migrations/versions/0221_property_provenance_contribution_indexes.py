"""index property provenance contribution foreign keys

Revision ID: 0221
Revises: 0220
Create Date: 2026-05-27 16:00:00.000000
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0221"
down_revision: Union[str, None] = "0220"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

TABLE_NAME = "ontology_property_provenance"
TABULAR_INDEX_NAME = "ix_ontology_property_prov_tabular_contribution"
DOCUMENT_INDEX_NAME = "ix_ontology_property_prov_document_contribution"


def _index_exists(table: str, name: str) -> bool:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    if not inspector.has_table(table):
        return False
    return name in {idx["name"] for idx in inspector.get_indexes(table)}


def upgrade() -> None:
    if not _index_exists(TABLE_NAME, TABULAR_INDEX_NAME):
        op.create_index(
            TABULAR_INDEX_NAME,
            TABLE_NAME,
            ["entity_tabular_contribution_id"],
        )
    if not _index_exists(TABLE_NAME, DOCUMENT_INDEX_NAME):
        op.create_index(
            DOCUMENT_INDEX_NAME,
            TABLE_NAME,
            ["entity_document_contribution_id"],
        )


def downgrade() -> None:
    if _index_exists(TABLE_NAME, DOCUMENT_INDEX_NAME):
        op.drop_index(DOCUMENT_INDEX_NAME, table_name=TABLE_NAME)
    if _index_exists(TABLE_NAME, TABULAR_INDEX_NAME):
        op.drop_index(TABULAR_INDEX_NAME, table_name=TABLE_NAME)
