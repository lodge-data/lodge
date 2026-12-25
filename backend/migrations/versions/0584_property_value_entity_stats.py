"""Pin the planner's per-entity row estimate for ontology property values.

Revision ID: 0584
Revises: 0583

Every property filter and property sort is a correlated probe of
``ontology_property_values`` by ``entity_id``. ANALYZE samples a large
table and estimates far too few distinct ``entity_id`` values (so far too many
rows per entity), while any project outside ``project_id``'s most-common list is
estimated at about one row. The planner therefore probed through the ``project_id``
index, re-reading a project's whole value set once per candidate entity: a
filter over a page of entities took seconds instead of milliseconds.

A fixed ``n_distinct`` fraction keeps the per-entity estimate realistic as
the table grows, so the ``(entity_id, property_name)`` index wins. Only the
column's statistics change; ANALYZE of one column does not block reads or
writes.
"""

from typing import Sequence, Union

from alembic import op

revision: str = "0584"
down_revision: Union[str, None] = "0583"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

# A typical entity has a few dozen property values, so 2-3% of rows carry a
# distinct entity_id.
_ENTITY_ID_N_DISTINCT = -0.025


def upgrade() -> None:
    op.execute(
        "ALTER TABLE ontology_property_values "
        f"ALTER COLUMN entity_id SET (n_distinct = {_ENTITY_ID_N_DISTINCT})"
    )
    op.execute("ANALYZE ontology_property_values (entity_id)")


def downgrade() -> None:
    op.execute("ALTER TABLE ontology_property_values ALTER COLUMN entity_id RESET (n_distinct)")
    op.execute("ANALYZE ontology_property_values (entity_id)")
