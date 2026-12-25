"""Index categorical time-series values together with their property name."""

import sqlalchemy as sa
from alembic import op

from backend.migrations.concurrent_indexes import (
    LONG_BUILD_LOCK_TIMEOUT_MS,
    drop_index_concurrently,
    ensure_index_concurrently,
)

revision = "0809"
down_revision = "0808"
branch_labels = None
depends_on = None

_INDEX = "ix_entity_timeseries_cache_property_value_gin"


def upgrade() -> None:
    ensure_index_concurrently(
        op,
        index_name=_INDEX,
        table_name="entity_timeseries_cache",
        columns=["property_name", "value_string"],
        using="gin",
        where=sa.text("value_string IS NOT NULL"),
        expected_fragments=(
            "using gin (property_name, value_string)",
            "where (value_string is not null)",
        ),
        build_lock_timeout_ms=LONG_BUILD_LOCK_TIMEOUT_MS,
    )


def downgrade() -> None:
    drop_index_concurrently(op, _INDEX)
