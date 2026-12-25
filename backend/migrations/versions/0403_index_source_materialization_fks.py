"""Index the foreign keys a branch purge has to scan.

Those FKs are declared ``ON DELETE SET NULL``, which Postgres enforces by
finding the referencing rows. With no index on the referencing column that is
a sequential scan of the child table -- and the children here are the ontology
contribution and observation tables, the largest in the project.

Observed cost: purging a branch whose ``asset_materializations`` held 2,073
rows in total ran 45 minutes and blocked every other writer behind its locks.
The volume was never the problem; ~150 deletes x 6 unindexed children was.

The targets are read from the live catalog rather than hard-coded. The model
layer declares more of these FKs than the deployed schema actually carries, so
a hand-written list was wrong the moment it was written -- and would drift
again. This asks the database what it has and indexes whatever is missing.

Created CONCURRENTLY: these are live tables, and a plain CREATE INDEX takes a
lock that would reproduce the freeze this migration exists to remove.

Revision ID: 0403
Revises: 0402
"""

from __future__ import annotations

from alembic import op

revision = "0403"
down_revision = "0402"
branch_labels = None
depends_on = None



#: Single-column FKs whose parent is branch-scoped, whose delete action makes
#: Postgres search the child, and whose referencing column leads no index.
#:
#: Scoped to branch-scoped parents because those are the tables a branch purge
#: empties wholesale -- that is where per-row scanning turns into minutes.
#: ``indkey[0]`` restricts the match to indexes where the column comes *first*:
#: an index on ``(other, col)`` cannot serve a lookup keyed on ``col`` alone,
#: so counting it would leave the scan in place.
_UNINDEXED_FKS = """
with purged_parents as (
    select c.relname
    from pg_class c
    join pg_attribute a on a.attrelid = c.oid and a.attname = 'project_branch_id'
    where c.relkind = 'r' and a.attnum > 0 and not a.attisdropped
)
select c.conrelid::regclass::text as child_table,
       a.attname as child_column
from pg_constraint c
join pg_attribute a
  on a.attrelid = c.conrelid and a.attnum = c.conkey[1]
where c.contype = 'f'
  and array_length(c.conkey, 1) = 1
  and c.confdeltype = any(array['c', 'n', 'd'])
  and c.confrelid::regclass::text in (select relname from purged_parents)
  and not exists (
    select 1 from pg_index i
    where i.indrelid = c.conrelid and i.indkey[0] = a.attnum
  )
"""


def _index_name(table: str, column: str) -> str:
    # Postgres truncates identifiers at 63 bytes and several of these table
    # names are long, so the name is clipped deterministically.
    return f"ix_{table}_{column}"[:63]


def upgrade() -> None:
    from sqlalchemy import text

    targets = op.get_bind().execute(text(_UNINDEXED_FKS)).all()

    # CONCURRENTLY cannot run inside a transaction block.
    with op.get_context().autocommit_block():
        for table, column in targets:
            op.execute(
                f"CREATE INDEX CONCURRENTLY IF NOT EXISTS "
                f"{_index_name(table, column)} ON {table} ({column})"
            )


def downgrade() -> None:
    # Intentionally not dropped. These indexes only make foreign-key
    # enforcement do what it already had to do, cheaply; removing them would
    # restore a 45-minute purge for no benefit.
    pass
