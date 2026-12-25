"""Paginated http_dataset syncs must never fetch a page inside a database transaction.

PostgreSQL's ``idle_in_transaction_session_timeout`` ends a backend that sits
idle inside a transaction, which kills the sync job with "SSL connection has
been closed unexpectedly". This test drives the
durable page loop through a session factory that knows which of its
sessions are open, and a transport that refuses to answer a request while
any session is open or in a transaction.
"""

from __future__ import annotations

import uuid
from typing import Any

import httpx
import pytest

import backend.core.connectors.sources.http_dataset.durable_pages as durable_pages
from backend.core.connectors.sources.http_dataset.durable_pages import DurablePageRuntime
from backend.tests.unit.modeling.test_http_dataset_durable_pages import _drain, _source


class _FakeSession:
    """Just enough of ``sqlmodel.Session`` for checkpoint persistence."""

    def __init__(self, tracker: "TrackingSessionFactory") -> None:
        self._tracker = tracker
        self.in_txn = False
        self.closed = False

    def __enter__(self) -> "_FakeSession":
        return self

    def __exit__(self, *args: Any) -> None:
        self.close()

    def get(self, model: Any, key: Any) -> None:
        del model, key
        self.in_txn = True
        return None

    def add(self, row: Any) -> None:
        del row
        self.in_txn = True

    def commit(self) -> None:
        self.in_txn = False

    def close(self) -> None:
        self.in_txn = False
        self.closed = True
        self._tracker.live.discard(self)


class TrackingSessionFactory:
    def __init__(self) -> None:
        self.live: set[_FakeSession] = set()
        self.opened = 0

    def __call__(self) -> _FakeSession:
        session = _FakeSession(self)
        self.live.add(session)
        self.opened += 1
        return session

    def assert_idle(self, where: str) -> None:
        open_sessions = [s for s in self.live if not s.closed]
        assert not open_sessions, f"{len(open_sessions)} session(s) still open during {where}"
        assert not any(s.in_txn for s in self.live), f"transaction open during {where}"


@pytest.mark.anyio
async def test_pages_are_fetched_with_no_session_or_transaction_open(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    source = _source(monkeypatch)
    factory = TrackingSessionFactory()
    connector = type(
        "Connector",
        (),
        {
            "id": uuid.uuid4(),
            "project_id": uuid.uuid4(),
            "tenant_id": uuid.uuid4(),
            "project_branch_id": None,
        },
    )()
    source._durable_pages = DurablePageRuntime(
        session_factory=factory,
        connector=connector,
        job_id=uuid.uuid4(),
        stream_name="http_dataset",
        display_name="Records",
        source_path="http_dataset:records",
        key_columns=["id"],
        fingerprint="plan",
        combination_count=1,
        batch_rows=2,
    )
    flushes: list[int] = []

    def commit(**kwargs: Any) -> dict[str, Any]:
        # A real flush opens its own transaction and releases it before
        # returning; the loop must not have one open around it.
        factory.assert_idle("flush entry")
        with factory() as session:
            session.add(object())
            session.commit()
        flushes.append(len(kwargs["rows"]))
        return {"id": str(uuid.uuid4()), "rows": len(kwargs["rows"]), "mode": "upsert"}

    monkeypatch.setattr(durable_pages, "commit_tabular_table", commit)
    requests: list[str | None] = []

    def handler(request: httpx.Request) -> httpx.Response:
        factory.assert_idle(f"fetch of page {len(requests)}")
        cursor = request.url.params.get("after")
        requests.append(cursor)
        page = len(requests)
        if page < 5:
            return httpx.Response(200, json={"results": [{"id": str(page)}], "next": f"c{page}"})
        return httpx.Response(200, json={"results": [{"id": str(page)}], "next": None})

    rows = await _drain(source, handler)

    assert [row["id"] for row in rows] == ["1", "2", "3", "4", "5"]
    assert requests == [None, "c1", "c2", "c3", "c4"]
    assert flushes == [2, 2, 1]
    # Each flush is followed by exactly one checkpoint write, in its own
    # short session; nothing else touches the database during the loop.
    assert factory.opened == len(flushes) * 2
    factory.assert_idle("stream end")
    assert source._durable_pages.checkpoint is not None
    assert source._durable_pages.checkpoint.complete is True
