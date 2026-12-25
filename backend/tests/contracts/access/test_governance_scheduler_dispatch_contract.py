"""The periodic safety net dispatches durable governance without blocking the tick."""

from datetime import datetime, timedelta, timezone
from uuid import uuid4

import pytest
from sqlalchemy import delete, text
from sqlmodel import Session

import backend.core.ops.scheduled_tasks as task_ops
from backend.core.ops.scheduled_tasks import runtime as scheduled_runtime
from backend.core.ops.tasks.system import access_governance as scheduled_governance
from backend.models.knowledge.entities import Entity
from backend.models.operations.scheduled_task_states import ScheduledTaskState
from backend.modules.assets.types import AssetKind
from backend.modules.permissions.data_access import governance_worker
from backend.modules.permissions.data_access.rule_store import create_rule
from backend.modules.permissions.data_access.rules import (
    ClassificationRule,
    ClassificationScope,
    ConstantValues,
    RecordSelector,
)
from backend.modules.permissions.data_access.store import replace_principal_grants
from backend.tests.integration.access.test_access_rules_engine import _actor, _visible
from backend.tests.support.data_access import access_fixture as access_fixture
from backend.workers import access_governance as governance_actor
from backend.workers import scheduler

pytestmark = pytest.mark.sacred


@pytest.mark.parametrize("broker_fails", [False, True])
def test_safety_net_dispatch_preserves_pending_access_and_the_following_task(
    engine, owner_engine, access_fixture, monkeypatch, broker_fails
):
    f = access_fixture
    with Session(owner_engine) as seed:
        create_rule(
            seed,
            f.project,
            _actor(f),
            name="Person scope",
            rule=ClassificationRule(
                selector=RecordSelector(asset_kinds=frozenset({AssetKind.ENTITY})),
                scopes=(
                    ClassificationScope(
                        dimension_id=f.dimension,
                        values=ConstantValues(values=("first",)),
                    ),
                ),
            ),
        )
        # A record created under a rule is held until the worker classifies it;
        # a hold is what pending authorization means since migration 0888.
        seed.add(
            Entity(
                tenant_id=f.tenant,
                project_id=f.project,
                entity_type="person",
                canonical_name="Pending person",
                properties={},
            )
        )
        seed.flush()
        replace_principal_grants(
            seed,
            f.project,
            f.principal,
            source_kind="direct",
            source_id=f.project,
            key_ids=[f.first],
        )
        seed.commit()
        before = _work(seed, f.project)
    assert before and _visible(engine, f) == set()

    task = next(t for t in task_ops.get_registry() if t.name == "access_governance_1m")
    following = task_ops.PeriodicTask(
        name=f"after_governance_{uuid4().hex}",
        description="Following scheduled task",
        cron="* * * * *",
        handler=lambda _session: followed.append(True),
    )
    followed, sent, alerts = [], [], []
    original_drain = governance_worker.drain

    def inline_drain(*_args, **_kwargs):
        pytest.fail("The shared scheduler must not run inline governance work")

    def send():
        if broker_fails:
            raise ConnectionError("governance dispatch broker unavailable")
        sent.append(True)

    monkeypatch.setattr(governance_worker, "drain", inline_drain)
    # Catch both module-qualified and imported aliases of the inline drain.
    monkeypatch.setattr(scheduled_governance, "drain", inline_drain, raising=False)
    monkeypatch.setattr(governance_actor.drain_access_governance, "send", send)
    monkeypatch.setattr(task_ops, "get_registry", lambda: [task, following])
    monkeypatch.setattr(scheduler.settings, "scheduled_tasks_enabled", True)
    monkeypatch.setattr(
        scheduled_runtime,
        "_fire_task_failure_alert",
        lambda _session, name, error: alerts.append((name, error)),
    )
    try:
        with Session(engine) as session:
            assert scheduler._tick_scheduled_tasks(session) == 2
            row = session.get(ScheduledTaskState, task.name)
            assert row is not None
            assert row.last_status == ("failure" if broker_fails else "success")
            assert followed == [True]
            assert sent == ([] if broker_fails else [True])
            if broker_fails:
                assert "governance dispatch broker unavailable" in row.last_error
                assert alerts == [(task.name, row.last_error)]
                assert task_ops.ensure_aware(row.next_run_at) > datetime.now(timezone.utc)
            else:
                assert row.last_error is None and alerts == []
        with Session(owner_engine) as observer:
            assert _work(observer, f.project) == before
        assert _visible(engine, f) == set(), "Dispatch never releases pending authorization"

        if broker_fails:
            broker_fails = False
            with Session(engine) as session:
                row = session.get(ScheduledTaskState, task.name)
                row.next_run_at = datetime.now(timezone.utc) - timedelta(seconds=1)
                session.add(row)
                session.commit()
                assert scheduler._tick_scheduled_tasks(session) == 1
                session.refresh(row)
                assert row.last_status == "success" and row.last_error is None
            assert sent == [True] and followed == [True]
            assert _visible(engine, f) == set()

        monkeypatch.setattr(governance_worker, "drain", original_drain)
        monkeypatch.setattr(governance_actor._runtime, "get_session", lambda: Session(owner_engine))
        monkeypatch.setattr(governance_actor._runtime, "refresh_settings_overrides", lambda: None)
        actor = governance_actor.drain_access_governance
        assert actor.queue_name == "maintenance"
        assert actor.options["time_limit"] == 21_600_000 and actor.options["max_retries"] == 0
        actor.fn()
        assert _visible(engine, f) == {"Pending person"}
        with Session(owner_engine) as observer:
            assert all(
                row.status in {"succeeded", "cancelled"} for row in _work(observer, f.project)
            )
    finally:
        with Session(owner_engine) as cleanup:
            cleanup.execute(
                delete(ScheduledTaskState).where(
                    ScheduledTaskState.task_name.in_([task.name, following.name])
                )
            )
            cleanup.commit()


def _work(session, project_id):
    return session.execute(
        text(
            "SELECT id,status,attempts,processed,cursor FROM access_work "
            "WHERE project_id=:project ORDER BY id"
        ),
        {"project": project_id},
    ).all()
