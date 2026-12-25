"""Answer ordered number/date property-value scans from the index alone.

The facet-summary refresh walks each property in ``(key, id)`` order and needs
each row's entity and branch. ``ix_ontology_prop_values_number`` held only the
key, so every row cost a random heap read, and a row-id tie-break cost a sort.
On a large project a chunk could not finish inside its deadline, so the refresh
never finished and kept the disk busy. With ``id`` in the key and the row's entity, branch and
the columns the record-access policies read included, the same chunk is an index-only scan.

The replacement keeps the old index's name and leading columns, so every range
filter that used it still does.
"""

import sqlalchemy as sa
from alembic import op

from backend.migrations.concurrent_indexes import (
    LONG_BUILD_LOCK_TIMEOUT_MS,
    LONG_BUILD_STATEMENT_TIMEOUT_MS,
    replace_index_concurrently,
)

revision = "0751"
down_revision = "0750a"
branch_labels = None
depends_on = None

_TABLE = "ontology_property_values"
_INCLUDE = ["entity_id", "project_branch_id", "relationship_id", "access_tuple_id"]
_RANGES = (
    ("ix_ontology_prop_values_number", "value_number"),
    ("ix_ontology_prop_values_date", "value_date"),
)


def _replace(index_name: str, value_column: str, *, covering: bool) -> None:
    keys = ["project_id", "tenant_id", "property_name", value_column]
    if covering:
        keys.append("id")
    replace_index_concurrently(
        op,
        index_name=index_name,
        replacement_name=f"{index_name}_replacement",
        table_name=_TABLE,
        columns=keys,
        include=_INCLUDE if covering else None,
        where=sa.text(f"{value_column} IS NOT NULL"),
        build_lock_timeout_ms=LONG_BUILD_LOCK_TIMEOUT_MS,
        build_statement_timeout_ms=LONG_BUILD_STATEMENT_TIMEOUT_MS,
        expected_fragments=(
            f"using btree ({', '.join(keys)})",
            *((f"include ({', '.join(_INCLUDE)})",) if covering else ()),
            f"where ({value_column} is not null)",
        ),
        unexpected_fragments=() if covering else ("include",),
    )


def upgrade() -> None:
    for index_name, value_column in _RANGES:
        _replace(index_name, value_column, covering=True)


def downgrade() -> None:
    for index_name, value_column in _RANGES:
        _replace(index_name, value_column, covering=False)
