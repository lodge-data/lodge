"""A preview's key lookups read each value once, in one query per evaluation step.

View-as preparation evaluates every grant rule for the viewed person, and each
rule resolved its values one query at a time, a single-key read for
each. The answers must not change.
"""

from __future__ import annotations

import pytest
from sqlalchemy import event
from sqlmodel import Session

from backend.modules.permissions.data_access.impact import LookupResolver
from backend.tests.support.data_access import access_fixture as access_fixture  # noqa: F401

pytestmark = pytest.mark.integration


class _Counter:
    def __init__(self, engine) -> None:
        self.engine = engine
        self.key_reads = 0

    def __enter__(self) -> _Counter:
        event.listen(self.engine, "before_cursor_execute", self._count)
        return self

    def __exit__(self, *exc) -> None:
        event.remove(self.engine, "before_cursor_execute", self._count)

    def _count(self, conn, cursor, statement, params, context, executemany) -> None:
        if "FROM access_keys" in statement:
            self.key_reads += 1


def test_existing_values_resolve_to_their_keys_and_new_ones_to_stand_ins(
    owner_engine, access_fixture
):
    f = access_fixture
    with Session(owner_engine) as session:
        resolver = LookupResolver(session, f.project)

        resolved = resolver({f.dimension: ("  FIRST ", "second", "nobody yet", " ")})
        again = resolver({f.dimension: ("nobody yet",)})

    known = {f.first, f.second}
    stand_ins = resolved[f.dimension] - known
    assert known <= resolved[f.dimension]
    assert len(stand_ins) == 1
    assert again[f.dimension] == stand_ins
    assert resolver.unseen == {(f.dimension, "nobody yet")}
    assert resolver.display[next(iter(stand_ins))] == "nobody yet (new)"


def test_values_are_read_once_in_one_query(owner_engine, access_fixture):
    f = access_fixture
    with Session(owner_engine) as session, _Counter(owner_engine) as counter:
        resolver = LookupResolver(session, f.project)
        resolver({f.dimension: ("first", "second", "third")})
        after_first = counter.key_reads
        resolver({f.dimension: ("FIRST", "second")})

    assert after_first == 1
    assert counter.key_reads == 1
