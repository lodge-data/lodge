"""Every reference a project delete checks row by row must lead an index.

A project delete removes its access tuples and records. Postgres then looks for
rows that still reference each one, whatever the reference's delete action, and
with no index it reads the whole child table every time. One project's delete
sat in COMMIT for most of an hour reading a 145-million-row table once per
access tuple.
"""

from __future__ import annotations

import pytest
from sqlalchemy import text
from sqlmodel import Session

pytestmark = pytest.mark.integration

#: A partial index only serves the check when its predicate is the column's own
#: IS NOT NULL, so any other partial index does not count.
_UNINDEXED = """
select c.conrelid::regclass::text, a.attname, c.confrelid::regclass::text
from pg_constraint c
join pg_attribute a on a.attrelid = c.conrelid and a.attnum = c.conkey[1]
where c.contype = 'f'
  and c.conparentid = 0
  and c.confrelid in ('access_tuples'::regclass, 'entities'::regclass)
  and not exists (
    select 1 from pg_index i
    where i.indrelid = c.conrelid
      and i.indisvalid
      and i.indkey[0] = any(c.conkey)
      and (
        i.indpred is null
        or pg_get_expr(i.indpred, i.indrelid) = format('(%I IS NOT NULL)', a.attname)
      )
  )
order by 1, 2
"""


def test_every_reference_to_a_tuple_or_record_leads_an_index(db_session: Session) -> None:
    offenders = [
        f"{child}.{column} -> {parent}"
        for child, column, parent in db_session.execute(text(_UNINDEXED)).all()
    ]
    assert not offenders, (
        "Deleting a project scans each of these tables once per deleted row, because "
        "the referencing column leads no index. Add one in a migration, CONCURRENTLY, "
        "partial on IS NOT NULL when the column is nullable. Unindexed: " + "; ".join(offenders)
    )
