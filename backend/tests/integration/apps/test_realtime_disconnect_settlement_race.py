"""Overlapping realtime disconnects settle a connection exactly once.

Production returned ``Settlement disagrees with the recorded usage`` about
twice an hour: the realtime server sent two disconnects for one connection
within milliseconds, to different API containers. Both read the admission as
unsettled before either committed, each computed its own elapsed time, and
the second blocked on the row lock, then found the first's different value.
The 500 crashed the realtime server, dropping every collaboration socket.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from time import monotonic, sleep

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.engine import Engine
from sqlmodel import Session, select

from backend.api.realtime import resources
from backend.models.usage.admissions import UsageAdmission
from backend.modules.metering.admission import settle

pytestmark = pytest.mark.integration

FIRST_SETTLEMENT_MS = 64_046


@pytest.fixture
def open_connection(engine: Engine) -> Iterator[tuple[uuid.UUID, uuid.UUID]]:
    """A committed deployment-scope connection admission, as ``connect`` leaves it."""
    connection_id = uuid.uuid4()
    with Session(engine) as session:
        row = UsageAdmission(
            tenant_id=None,
            operation_id=uuid.uuid5(connection_id, "deployment"),
            metric="realtime_connection_ms",
            reserved=1,
            started_at=datetime.now(timezone.utc) - timedelta(seconds=64),
            details={"kind": "connection", "source_tenant_id": "deployment"},
        )
        session.add(row)
        session.commit()
        admission_id = row.id
    try:
        yield connection_id, admission_id
    finally:
        with Session(engine) as session:
            session.execute(
                text("DELETE FROM usage_admissions WHERE id = :id"), {"id": admission_id}
            )
            session.commit()


def _waiting_on(engine: Engine, transaction_id: str) -> bool:
    """Whether another session waits for ``transaction_id``'s row lock.

    The runtime role cannot read other sessions in pg_stat_activity.
    """
    with engine.connect() as connection:
        waiting = connection.execute(
            text(
                "SELECT count(*) FROM pg_locks WHERE locktype = 'transactionid' "
                "AND NOT granted AND transactionid::text = :xid"
            ),
            {"xid": transaction_id},
        ).scalar_one()
    return waiting > 0


def test_overlapping_disconnect_keeps_the_first_settlement(
    engine: Engine, open_connection: tuple[uuid.UUID, uuid.UUID], monkeypatch: pytest.MonkeyPatch
) -> None:
    # Arrange: the first disconnect has settled the row but not yet committed.
    connection_id, admission_id = open_connection

    @contextmanager
    def independent_session() -> Iterator[Session]:
        with Session(engine) as session:
            session.execute(text("SET LOCAL lock_timeout = '30s'"))
            yield session

    monkeypatch.setattr(resources, "get_session", independent_session)
    app = FastAPI()
    app.include_router(resources.router)
    app.dependency_overrides[resources.require_internal_token] = lambda: None
    first = Session(engine)
    try:
        locked = first.exec(
            select(UsageAdmission).where(UsageAdmission.id == admission_id).with_for_update()
        ).one()
        settle(first, admission_id=locked.id, tenant_id=None, actual=FIRST_SETTLEMENT_MS)
        transaction_id = first.execute(text("SELECT pg_current_xact_id()::text")).scalar_one()

        # Act: the overlapping disconnect arrives while the first holds the row.
        with TestClient(app) as client, ThreadPoolExecutor(max_workers=1) as pool:
            second = pool.submit(
                client.post,
                "/resources",
                json={"action": "disconnect", "connection_id": str(connection_id)},
            )
            deadline = monotonic() + 15
            while not _waiting_on(engine, transaction_id):
                assert not second.done(), second.result().text
                assert monotonic() < deadline, "second disconnect never reached the row lock"
                sleep(0.05)
            first.commit()
            response = second.result(timeout=30)
    finally:
        first.close()

    # Assert: the second disconnect succeeds and the first settlement stands.
    assert response.status_code == 200, response.text
    with Session(engine) as session:
        row = session.get(UsageAdmission, admission_id)
        assert row is not None
        assert row.actual == FIRST_SETTLEMENT_MS
        assert row.status == "completed"


def test_conflicting_settlement_still_fails_loudly(
    engine: Engine, open_connection: tuple[uuid.UUID, uuid.UUID]
) -> None:
    _, admission_id = open_connection
    with Session(engine) as session:
        settle(session, admission_id=admission_id, tenant_id=None, actual=FIRST_SETTLEMENT_MS)
        session.commit()

        # Repeating the same settlement is idempotent.
        settle(session, admission_id=admission_id, tenant_id=None, actual=FIRST_SETTLEMENT_MS)
        with pytest.raises(ValueError, match="Settlement disagrees with the recorded usage"):
            settle(session, admission_id=admission_id, tenant_id=None, actual=1)
