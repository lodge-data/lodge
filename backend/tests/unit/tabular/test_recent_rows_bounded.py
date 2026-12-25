"""A recent-row preview retains only its requested tail while scanning changes."""

import weakref
from contextlib import contextmanager
from types import SimpleNamespace
from uuid import uuid4

from backend.api.tables.preview import recent


def test_recent_rows_retains_only_the_requested_tail(monkeypatch):
    head, base = uuid4(), uuid4()
    table = SimpleNamespace(id=uuid4(), live_transaction_id=head)
    history = [(head, "append", 100), (base, "snapshot", 1)]
    session = SimpleNamespace(exec=lambda _query: SimpleNamespace(all=lambda: history))
    references = []

    class TrackedRow(dict):
        pass

    class FakeChanges:
        def iter_batches(self):
            for sequence in range(100):
                row = TrackedRow(sequence=sequence)
                references.append(weakref.ref(row))
                assert sum(reference() is not None for reference in references) <= 7
                yield SimpleNamespace(operation="insert", rows=[row])

    @contextmanager
    def changes(*_args, **_kwargs):
        yield FakeChanges()

    monkeypatch.setattr(recent, "GovernedChanges", FakeChanges)
    monkeypatch.setattr(recent, "open_governed_changes", changes)
    rows, exact = recent.recent_rows(session, table, 5)
    assert exact is True
    assert [row["sequence"] for row in rows] == [99, 98, 97, 96, 95]
