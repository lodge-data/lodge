"""Index packed time-series rows by property and observed window.

Revision ID: 0559
Revises: 0558
"""

import sqlalchemy as sa
from alembic import op

from backend.migrations.concurrent_indexes import (
    drop_index_concurrently,
    ensure_index_concurrently,
)

revision = "0559"
down_revision = "0558"
branch_labels = None
depends_on = None

_INDEX = "ix_entity_timeseries_cache_property_window"


def upgrade() -> None:
    ensure_index_concurrently(
        op,
        index_name=_INDEX,
        table_name="entity_timeseries_cache",
        columns=[
            "property_name",
            sa.text(
                "((array_remove(observed_at, NULL))"
                "[cardinality(array_remove(observed_at, NULL))])"
            ),
            sa.text("((array_remove(observed_at, NULL))[1])"),
        ],
        include=["source_ref_id", "source_transaction_id"],
        expected_fragments=(
            "property_name",
            "array_remove(observed_at, null::timestamp without time zone)",
            "include (source_ref_id, source_transaction_id)",
        ),
    )


def downgrade() -> None:
    drop_index_concurrently(op, _INDEX)
