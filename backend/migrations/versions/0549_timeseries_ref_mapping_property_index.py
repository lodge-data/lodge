"""Index time-series refs by (mapping, property).

The cache backfill and rebuild read a mapping's refs a few properties at a
time. Neither existing index serves that: the unique key leads with entity_id,
and mapping_id alone is not selective -- one mapping can own a third of the
table, so the planner correctly ignores it and scans.

On a table of tens of millions of rows each two-property chunk is then a full
parallel scan, and a mapping needs many such chunks before it writes a row.

Created CONCURRENTLY: the table is live and a plain CREATE INDEX would hold a
write lock against materialization for the duration.

Revision ID: 0549
Revises: 0548
"""

from alembic import op

revision = "0549"
down_revision = "0548"
branch_labels = None
depends_on = None

_INDEX = "ix_entity_ts_refs_mapping_property"
_TABLE = "entity_timeseries_property_refs"


def upgrade() -> None:
    # autocommit_block: CONCURRENTLY cannot run inside a transaction.
    with op.get_context().autocommit_block():
        op.execute(
            f"CREATE INDEX CONCURRENTLY IF NOT EXISTS {_INDEX} "
            f"ON {_TABLE} (mapping_id, property_name)"
        )


def downgrade() -> None:
    with op.get_context().autocommit_block():
        op.execute(f"DROP INDEX CONCURRENTLY IF EXISTS {_INDEX}")
