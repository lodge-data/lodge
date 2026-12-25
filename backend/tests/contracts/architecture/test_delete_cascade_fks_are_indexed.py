"""A foreign key we delete through must be indexed on the referencing side.

Postgres enforces ``ON DELETE CASCADE`` and ``ON DELETE SET NULL`` by finding
the referencing rows. With no index on the referencing column that is a
sequential scan of the child table, per deleted parent row.

That is not a theoretical cost. Six unindexed FKs pointed at
``asset_materializations``; purging a branch with only a few thousand
rows of that table could run for many minutes and blocked every other writer behind
its locks. The fix was one migration adding indexes -- but nothing would have
caught it, because a missing index is invisible until the table it scans grows.

Scoped to the parents a branch purge empties wholesale -- every table carrying
``project_branch_id``. Those are the deletes that happen in bulk, so those are
where an unindexed child turns into minutes of scanning. References to
``users`` have their own, stricter contract in ``test_user_fks_are_indexed``:
a single user delete checked 138 unindexed columns and timed out on
production.
"""

from __future__ import annotations

import pytest
from sqlalchemy import text
from sqlmodel import Session

pytestmark = pytest.mark.integration

#: Delete actions that make Postgres change child rows. NO ACTION ('a') and
#: RESTRICT ('r') also search the child table, for any row that refuses the
#: delete; this purge-scoped rule leaves them out, and the users contract
#: covers all four.
_SEARCHING_ACTIONS = ("c", "n", "d")  # CASCADE, SET NULL, SET DEFAULT

_UNINDEXED = """
with purged_parents as (
    -- Exactly what purge_branch_state deletes from: every table the branch
    -- machinery scopes, emptied in one pass when a branch merges or is
    -- discarded.
    select c.relname
    from pg_class c
    join pg_attribute a on a.attrelid = c.oid and a.attname = 'project_branch_id'
    where c.relkind = 'r' and a.attnum > 0 and not a.attisdropped
)
select c.conrelid::regclass::text as child_table,
       a.attname as child_column,
       c.confrelid::regclass::text as parent_table,
       c.confdeltype as delete_action
from pg_constraint c
join pg_attribute a
  on a.attrelid = c.conrelid and a.attnum = c.conkey[1]
where c.contype = 'f'
  and array_length(c.conkey, 1) = 1
  and c.confdeltype = any(:actions)
  and c.confrelid::regclass::text in (select relname from purged_parents)
  and not exists (
    select 1 from pg_index i
    where i.indrelid = c.conrelid and i.indkey[0] = a.attnum
  )
order by 1, 2
"""


def test_every_cascading_fk_has_an_index_on_the_referencing_column(
    db_session: Session,
) -> None:
    rows = db_session.execute(text(_UNINDEXED), {"actions": list(_SEARCHING_ACTIONS)}).all()

    offenders = [
        f"{child}.{column} -> {parent} (ON DELETE {action})"
        for child, column, parent, action in rows
    ]
    assert not offenders, (
        "These foreign keys point at branch-scoped tables, which a branch "
        "purge empties in bulk -- and they are enforced by scanning the child "
        "table on every parent row deleted, because the referencing column "
        "leads no index. Add one in a migration, CONCURRENTLY, since the "
        "tables are live. Unindexed: " + "; ".join(offenders)
    )
