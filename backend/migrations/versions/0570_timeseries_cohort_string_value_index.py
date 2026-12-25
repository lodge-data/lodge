"""Index categorical values used to discover time-series cohorts.

Revision ID: 0570
Revises: 0569

The cohort read joins packed property rows with ``value_string && values``.
The 36-million-row production cache previously had a property/window index but
no value index, so an exact team-and-season read still scanned the season-wide
cache before returning a roster-sized result. A GIN index uses PostgreSQL's
native array operator class for ``value_string``; the existing predicates still
verify the property name and source revision. It is generic across ontology
properties and does not encode an application, customer, or property name.

The online, retry-safe build adds an index only; it does not rewrite or
rematerialize persisted entity or time-series data.
"""

import sqlalchemy as sa
from alembic import op

from backend.migrations.concurrent_indexes import (
    drop_index_concurrently,
    ensure_index_concurrently,
)

revision = "0570"
down_revision = "0569"
branch_labels = None
depends_on = None

_INDEX = "ix_entity_timeseries_cache_property_string_values"


def upgrade() -> None:
    ensure_index_concurrently(
        op,
        index_name=_INDEX,
        table_name="entity_timeseries_cache",
        columns=["value_string"],
        using="gin",
        where=sa.text("value_string IS NOT NULL"),
        expected_fragments=(
            "using gin",
            "value_string",
            "where (value_string is not null)",
        ),
    )


def downgrade() -> None:
    drop_index_concurrently(op, _INDEX)
