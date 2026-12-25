"""Index and bound latest entity-contribution lookup work.

Materialization needs one latest entity contribution per source row and entity
type. Previously it joined an unused mapping table, globally sorted every
matching historical contribution, streamed them all to Python, and discarded
duplicates there. The query now uses PostgreSQL ``DISTINCT ON``; this covering
index supplies its datatable/tenant/row/update order without another global
sort or heap lookup for the selected entity id.

Revision ID: 0514
Revises: 0513
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

from backend.migrations.concurrent_indexes import (
    drop_index_concurrently,
    ensure_index_concurrently,
)

revision = "0514"
down_revision = "0513"
branch_labels = None
depends_on = None

_INDEX = "ix_entity_tabular_contrib_latest_row"
_TABLE = "entity_tabular_contributions"
_COLUMNS = ["datatable_id", "tenant_id", "row_key", "updated_at"]


def upgrade() -> None:
    ensure_index_concurrently(
        op,
        index_name=_INDEX,
        table_name=_TABLE,
        columns=["datatable_id", "tenant_id", "row_key", sa.text("updated_at DESC")],
        expected_fragments=(
            "(datatable_id, tenant_id, row_key, updated_at desc)",
            "include (entity_id)",
        ),
        include=["entity_id"],
    )


def downgrade() -> None:
    drop_index_concurrently(op, _INDEX)
