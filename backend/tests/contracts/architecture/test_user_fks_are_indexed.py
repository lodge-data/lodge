"""Every foreign key that references ``users`` must be indexed on its column.

Deleting a user makes Postgres check every reference to it, whatever the
delete action: SET NULL and CASCADE find the referencing rows to change, NO
ACTION and RESTRICT look for any referencing row to refuse the delete. Each
check is ``WHERE <column> = $1`` against the child table, so an unindexed
column is a sequential scan of that table on every user delete.

232 references point at ``users``. With 138 of them unindexed,
``DELETE /api/admin/users/{id}`` read every one of those tables and, on a
large database, hit the 55 s request ceiling every time, even for a user who
owned no rows (fixed by migration 0912). A missing index stays invisible
until the child table grows, which is why this is a contract rather than a
review note.

An index counts when it is valid and its leading keys are the foreign key's
columns. A partial index counts only when its predicate is ``<column> IS NOT
NULL``, which the check's ``<column> = $1`` implies; any other predicate can
leave the checked rows outside the index.
"""

from __future__ import annotations

import pytest
from sqlalchemy import text
from sqlmodel import Session

pytestmark = pytest.mark.integration

_UNINDEXED_USER_REFERENCES = """
select c.conrelid::regclass::text as child_table,
       c.conname as constraint_name,
       (select string_agg(a.attname, ', ' order by k.ord)
          from unnest(c.conkey) with ordinality k(attnum, ord)
          join pg_attribute a on a.attrelid = c.conrelid and a.attnum = k.attnum)
           as child_columns,
       c.confdeltype as delete_action
from pg_constraint c
where c.contype = 'f'
  and c.confrelid = 'public.users'::regclass
  and not exists (
    select 1
    from pg_index i
    where i.indrelid = c.conrelid
      and i.indisvalid
      and i.indnkeyatts >= cardinality(c.conkey)
      and (i.indkey::int2[])[0:cardinality(c.conkey) - 1] @> c.conkey
      and (
        i.indpred is null
        or (
          cardinality(c.conkey) = 1
          and pg_get_expr(i.indpred, i.indrelid) = format(
            '(%s IS NOT NULL)',
            (select quote_ident(a.attname) from pg_attribute a
              where a.attrelid = c.conrelid and a.attnum = c.conkey[1])
          )
        )
      )
  )
order by 1, 2
"""


def test_every_foreign_key_to_users_has_a_supporting_index(db_session: Session) -> None:
    rows = db_session.execute(text(_UNINDEXED_USER_REFERENCES)).all()

    offenders = [
        f"{table}({columns}) via {constraint} (ON DELETE {action})"
        for table, constraint, columns, action in rows
    ]
    assert not offenders, (
        "These foreign keys reference users, and no valid index leads on their "
        "columns, so every user delete scans the whole child table to check "
        "them. Add `CREATE INDEX CONCURRENTLY ... (<column>) WHERE <column> IS "
        "NOT NULL` in a migration (see 0912_users_fk_indexes). Unindexed: " + "; ".join(offenders)
    )
