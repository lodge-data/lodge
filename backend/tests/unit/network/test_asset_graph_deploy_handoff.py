"""Asset-graph executions: fair turns across tenants, and handoff at shutdown."""

from __future__ import annotations

import uuid
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone

import pytest
from dramatiq.middleware import Shutdown
from sqlmodel import Session

import backend.core.ops.drain_lease as drain_lease
import backend.workers.asset_graph as asset_graph_worker
import backend.workers.runtime as worker_runtime
from backend.models.assets.graph_executions import AssetGraphExecution, AssetGraphExecutionStatus
from backend.modules.asset_graph import asset
from backend.modules.asset_graph.dispatch.fair_pick import owes_turn
from backend.modules.asset_graph.dispatch.handoff import HANDOFF_MESSAGE, assets_resumable
from backend.modules.asset_graph.dispatch.retry import drain_retry_queue
from backend.modules.asset_graph.dispatch.status import next_retry_rows
from backend.tests.unit.network.asset_graph_dispatch_test_helpers import clear_registries

pytestmark = pytest.mark.unit

TIMER_TENANT = uuid.uuid4()
MANUAL_TENANT = uuid.uuid4()
QUIET_TENANT = uuid.uuid4()


@pytest.fixture(autouse=True)
def _reset_registries():
    clear_registries()
    yield
    clear_registries()


class _FakeLeaseRedis:
    def __init__(self) -> None:
        self.keys: dict[str, str] = {}
        self.seen: list[str] = []

    def set(self, key: str, value: str, ex: int | None = None) -> None:
        self.keys[key] = value
        self.seen.append(value)

    def expire(self, key: str, ttl: int) -> None:
        pass

    def delete(self, key: str) -> None:
        self.keys.pop(key, None)


@pytest.fixture
def drains(monkeypatch: pytest.MonkeyPatch) -> list[int]:
    offered: list[int] = []
    monkeypatch.setattr(
        asset_graph_worker,
        "enqueue_asset_graph_drain",
        lambda **kwargs: offered.append(kwargs.get("delay_ms", 0)),
    )
    return offered


@pytest.fixture
def shutdown_opt_ins(monkeypatch: pytest.MonkeyPatch) -> list[bool]:
    opted: list[bool] = []

    @contextmanager
    def opt_in():
        opted.append(True)
        yield

    monkeypatch.setattr(worker_runtime, "interrupt_on_worker_shutdown", opt_in)
    return opted


def _row(
    key: str, *, tenant: uuid.UUID | None = None, source: str = "scheduled", age: int = 60
) -> AssetGraphExecution:
    return AssetGraphExecution(
        asset_key=key,
        dedupe_key=f"{key}-{uuid.uuid4().hex}",
        source=source,
        tenant_id=tenant,
        next_attempt_at=datetime.now(timezone.utc) - timedelta(seconds=age),
    )


def test_resumable_execution_hands_itself_back_at_shutdown(
    db_session: Session,
    monkeypatch: pytest.MonkeyPatch,
    drains: list[int],
    shutdown_opt_ins: list[bool],
) -> None:
    lease = _FakeLeaseRedis()
    monkeypatch.setattr(drain_lease, "_redis_client", lambda: lease)
    finished_units: list[int] = []

    @asset(key="card_batches", resumable=True)
    def _cards(*, context):
        finished_units.append(1)
        raise Shutdown()

    row = _row("card_batches")
    db_session.add(row)
    db_session.commit()

    with pytest.raises(Shutdown):
        drain_retry_queue(db_session, now=datetime.now(timezone.utc))

    db_session.expire_all()
    handed_back = db_session.get(AssetGraphExecution, row.id)
    assert handed_back.status == AssetGraphExecutionStatus.QUEUED
    assert handed_back.attempts == 0
    assert handed_back.last_error == HANDOFF_MESSAGE
    assert shutdown_opt_ins == [True]
    # The next worker is woken for it, and the deployer could restart through it.
    assert drains == [0]
    assert lease.seen and lease.seen[0].endswith(" resume=handoff")
    assert lease.keys == {}


def test_non_resumable_execution_keeps_the_shutdown_grace(
    db_session: Session,
    monkeypatch: pytest.MonkeyPatch,
    drains: list[int],
    shutdown_opt_ins: list[bool],
) -> None:
    lease = _FakeLeaseRedis()
    monkeypatch.setattr(drain_lease, "_redis_client", lambda: lease)

    @asset(key="projection_rebuild")
    def _projection(*, context):
        return {"ok": True}

    db_session.add(_row("projection_rebuild"))
    db_session.commit()

    runs = drain_retry_queue(db_session, now=datetime.now(timezone.utc))

    assert len(runs) == 1
    assert shutdown_opt_ins == []
    assert lease.seen and not lease.seen[0].endswith("resume=handoff")


def test_resumable_needs_every_upstream_asset_resumable() -> None:
    @asset(key="raw_rows")
    def _raw(*, context):
        return {}

    @asset(key="cards_from_rows", deps=["raw_rows"], resumable=True)
    def _cards(*, context):
        return {}

    assert assets_resumable("cards_from_rows", include_upstream=False)
    assert not assets_resumable("cards_from_rows", include_upstream=True)


def test_card_refresh_is_declared_resumable() -> None:
    from backend.modules.asset_graph.assets.entity_brief_refresh import (
        ASSET_KEY,
        register_entity_brief_refresh_asset,
    )

    # Importing the module may already have registered it.
    clear_registries()
    register_entity_brief_refresh_asset()

    assert assets_resumable(ASSET_KEY, include_upstream=True)


def test_drain_picks_manual_work_and_other_tenants_ahead_of_a_timer_backlog(
    db_session: Session,
) -> None:
    for index in range(6):
        db_session.add(_row("timer_cards", tenant=TIMER_TENANT, age=600 + index))
    db_session.add(_row("timer_cards", tenant=QUIET_TENANT, age=30))
    db_session.add(_row("manual_projection", tenant=MANUAL_TENANT, source="manual", age=5))
    db_session.commit()

    rows = next_retry_rows(db_session, now=datetime.now(timezone.utc), limit=3)

    assert [row.tenant_id for row in rows] == [MANUAL_TENANT, TIMER_TENANT, QUIET_TENANT]


def test_tenant_already_running_more_executions_waits_its_turn(db_session: Session) -> None:
    running = _row("timer_cards", tenant=TIMER_TENANT)
    running.status = AssetGraphExecutionStatus.RUNNING
    running.last_started_at = datetime.now(timezone.utc)
    db_session.add(running)
    db_session.add(_row("timer_cards", tenant=TIMER_TENANT, age=600))
    db_session.add(_row("timer_cards", tenant=QUIET_TENANT, age=10))
    db_session.commit()

    rows = next_retry_rows(db_session, now=datetime.now(timezone.utc), limit=1)

    assert [row.tenant_id for row in rows] == [QUIET_TENANT]


def test_drain_gives_up_its_slot_between_rows_when_another_tenant_is_owed_it(
    db_session: Session, drains: list[int]
) -> None:
    ran: list[uuid.UUID | None] = []

    @asset(key="timer_cards")
    def _cards(*, context):
        from backend.core.middleware.tenant_context import get_tenant_id

        ran.append(get_tenant_id())
        return {}

    pass_started = datetime.now(timezone.utc)
    for index in range(3):
        db_session.add(_row("timer_cards", tenant=TIMER_TENANT, age=600 + index))
    # Another tenant's manual work comes due just after the pass picked its rows.
    manual = _row("manual_projection", tenant=MANUAL_TENANT, source="manual")
    manual.next_attempt_at = pass_started + timedelta(microseconds=1)
    db_session.add(manual)
    db_session.commit()

    drain_retry_queue(db_session, now=pass_started)

    assert ran == [TIMER_TENANT]
    assert drains == [0]


def _running(tenant: uuid.UUID, count: int) -> list[AssetGraphExecution]:
    rows = []
    for _ in range(count):
        row = _row("timer_cards", tenant=tenant)
        row.status = AssetGraphExecutionStatus.RUNNING
        row.last_started_at = datetime.now(timezone.utc)
        rows.append(row)
    return rows


def test_manual_work_over_its_tenants_share_does_not_take_another_tenants_slot(
    db_session: Session,
) -> None:
    db_session.add_all(_running(MANUAL_TENANT, 3))
    manual = _row("manual_projection", tenant=MANUAL_TENANT, source="manual")
    timer = _row("timer_cards", tenant=TIMER_TENANT)
    db_session.add_all([manual, timer])
    db_session.commit()

    assert owes_turn(db_session, holder=manual, row=timer) is False


def test_share_counts_every_running_tenant_not_only_the_two_compared(
    db_session: Session,
) -> None:
    # Manual runs 1 of 4 running slots across three tenants: within its share.
    # Judged against the timer tenant alone (1 of 1) it would be over it.
    db_session.add_all(_running(MANUAL_TENANT, 1))
    db_session.add_all(_running(QUIET_TENANT, 3))
    manual = _row("manual_projection", tenant=MANUAL_TENANT, source="manual")
    timer = _row("timer_cards", tenant=TIMER_TENANT)
    db_session.add_all([manual, timer])
    db_session.commit()

    assert owes_turn(db_session, holder=manual, row=timer) is True
