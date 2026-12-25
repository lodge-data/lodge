"""Avoid scanning entity contributions when cleaning legacy relationships.

Revision ID: 0545
Revises: 0544
"""

import sqlalchemy as sa
from alembic import op

from backend.migrations.concurrent_indexes import drop_index_concurrently, ensure_index_concurrently

revision = "0545"
down_revision = "0544"
branch_labels = None
depends_on = None

_INDEX = "ix_entity_tabular_contrib_legacy_row"


def upgrade() -> None:
    # Only legacy physical-edge references enter this small tree. Fetch their
    # payload from the heap rather than widening every compatibility index row.
    ensure_index_concurrently(
        op,
        index_name=_INDEX,
        table_name="entity_tabular_contributions",
        columns=["tenant_id", "mapping_id", "row_key", "id"],
        where=sa.text("relationship_id IS NOT NULL"),
        expected_fragments=(
            ".entity_tabular_contributions using btree ",
            "(tenant_id, mapping_id, row_key, id)",
            "where (relationship_id is not null)",
        ),
        unexpected_fragments=("unique index", " include "),
    )


def downgrade() -> None:
    drop_index_concurrently(op, _INDEX)
