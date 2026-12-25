"""Sensor dedupe holds on a database whose session TimeZone is not UTC.

The sensor tick rescans an hour of domain events every two minutes and skips an
event its asset already processed by comparing the execution's stored trigger
time with the event's ``emitted_at``. With naive execution timestamps a
``America/Chicago`` session stored wall-clock time that read back six hours
early, so every processed event looked new and its mapping re-materialized on
every tick for the whole lookback hour.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import Engine, text
from sqlmodel import Session, col, select

from backend.models.assets.graph_executions import (
    AssetGraphExecution,
    AssetGraphExecutionStatus,
)
from backend.modules.asset_graph.dispatch.sensors import _queue_ontology_sensor_request
from backend.modules.asset_graph.dispatch.status import (
    defer_sensor_execution,
    upsert_execution_status,
)
from backend.modules.asset_graph.sensors import SensorDispatchRequest

pytestmark = pytest.mark.integration

ASSET = "tabular_ontology"
SESSION_TIMEZONE = "America/Chicago"


@pytest.fixture
def chicago_session(engine: Engine) -> Iterator[Session]:
    with engine.connect() as connection:
        connection.execute(text(f"SET TIME ZONE '{SESSION_TIMEZONE}'"))
        assert connection.execute(text("SHOW TimeZone")).scalar_one() == SESSION_TIMEZONE
        # Commit so the Session below owns its transactions instead of joining this one.
        connection.commit()
        try:
            with Session(bind=connection) as session:
                yield session
        finally:
            connection.rollback()
            connection.execute(text("RESET TIME ZONE"))
            connection.commit()


def _execution(session: Session, tenant_id: uuid.UUID) -> AssetGraphExecution:
    session.expire_all()
    return session.exec(
        select(AssetGraphExecution).where(
            col(AssetGraphExecution.asset_key) == ASSET,
            col(AssetGraphExecution.tenant_id) == tenant_id,
        )
    ).one()


def test_a_processed_event_is_not_dispatched_again_under_a_non_utc_session(
    chicago_session: Session,
) -> None:
    session = chicago_session
    tenant_id = uuid.uuid4()
    request = SensorDispatchRequest(asset_key=ASSET)
    emitted_at = datetime.now(timezone.utc) - timedelta(minutes=10)
    now = emitted_at + timedelta(seconds=5)

    # The first tick that sees the event queues the asset and records the event.
    assert _queue_ontology_sensor_request(
        session, req=request, tenant_id=tenant_id, now=now, event_emitted_at=emitted_at
    )
    queued = _execution(session, tenant_id)
    assert queued.status == AssetGraphExecutionStatus.QUEUED
    assert queued.last_trigger_event_at == emitted_at
    assert queued.next_attempt_at == now

    # The drain runs it; success records the event it processed.
    finished_at = now + timedelta(seconds=30)
    upsert_execution_status(
        session,
        asset_key=ASSET,
        partition_key=None,
        source="sensor_ontology_border",
        status=AssetGraphExecutionStatus.SUCCEEDED,
        now=finished_at,
        tenant_id=tenant_id,
        trigger_event_at=emitted_at,
    )
    session.commit()
    succeeded = _execution(session, tenant_id)
    assert succeeded.last_trigger_event_at == emitted_at
    assert succeeded.last_finished_at == finished_at

    # Every later tick inside the lookback sees the same event again: skipped.
    for tick in range(1, 4):
        assert defer_sensor_execution(
            session,
            req=request,
            now=finished_at + timedelta(minutes=2 * tick),
            tenant_id=tenant_id,
            event_emitted_at=emitted_at,
        )
        session.rollback()

    # A newer event for the same asset still dispatches it.
    assert not defer_sensor_execution(
        session,
        req=request,
        now=finished_at + timedelta(minutes=2),
        tenant_id=tenant_id,
        event_emitted_at=finished_at + timedelta(seconds=1),
    )
    session.rollback()


def test_a_queued_retry_waits_for_its_backoff_under_a_non_utc_session(
    chicago_session: Session,
) -> None:
    session = chicago_session
    tenant_id = uuid.uuid4()
    request = SensorDispatchRequest(asset_key=ASSET)
    now = datetime.now(timezone.utc)
    upsert_execution_status(
        session,
        asset_key=ASSET,
        partition_key=None,
        source="sensor_ontology_border",
        status=AssetGraphExecutionStatus.QUEUED,
        now=now,
        tenant_id=tenant_id,
    )
    session.commit()
    backoff_until = _execution(session, tenant_id).next_attempt_at
    assert backoff_until > now

    assert defer_sensor_execution(
        session,
        req=request,
        now=now + timedelta(seconds=1),
        tenant_id=tenant_id,
        event_emitted_at=now,
    )
    session.rollback()
    assert not defer_sensor_execution(
        session,
        req=request,
        now=backoff_until + timedelta(seconds=1),
        tenant_id=tenant_id,
        event_emitted_at=now,
    )
    session.rollback()
