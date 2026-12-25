"""Partial card passes continue through durable worker delivery, without a scheduler tick."""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from sqlmodel import Session

from backend.core.ontology.branch_scope import current_project_branch_id, selected_branch_scope
from backend.models.assets.graph_executions import AssetGraphExecution
from backend.models.project_branches import ProjectBranch
from backend.models.projects.projects import Project
from backend.modules.asset_graph.assets import entity_brief_refresh as refresh
from backend.modules.asset_graph.core.dynamic_partitions import add_partition_key
from backend.modules.asset_graph.dispatch.retry import drain_retry_queue
from backend.modules.asset_graph.dispatch.single import enqueue_asset_execution
from backend.modules.asset_graph.runtime.runner import RunContext, RunStatus

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("async_redis")]


@pytest.fixture
def wakes(monkeypatch: pytest.MonkeyPatch):
    messages = []
    monkeypatch.setattr(refresh.settings, "read_cache_enabled", True)
    monkeypatch.setattr(refresh, "GraphProgress", MagicMock())
    monkeypatch.setattr(
        "backend.workers.asset_graph.enqueue_asset_graph_drain",
        lambda **kwargs: messages.append({"branch_id": current_project_branch_id(), **kwargs}),
    )
    return messages


def _enqueue(session: Session, project: Project) -> AssetGraphExecution:
    add_partition_key(session, refresh.PARTITIONS, str(project.id))
    row = enqueue_asset_execution(
        session,
        refresh.ASSET_KEY,
        partition_key=str(project.id),
        tenant_id=project.tenant_id,
        source="scheduled",
    )
    session.commit()
    return row


def _context(session: Session, project: Project, row: AssetGraphExecution) -> RunContext:
    return RunContext(
        session=session,
        upstream={},
        now=datetime.now(timezone.utc),
        partition_key=str(project.id),
        metadata={"asset_graph_execution_id": str(row.id)},
    )


@pytest.mark.parametrize("branched", [False, True])
def test_worker_wakes_next_partial_pass_after_closeout_and_continues_it(
    db_session: Session, project: Project, monkeypatch: pytest.MonkeyPatch, wakes, branched: bool
):
    branch_id = None
    if branched:
        branch = ProjectBranch(
            project_id=project.id, tenant_id=project.tenant_id, name="Card preparation"
        )
        db_session.add(branch)
        db_session.commit()
        branch_id = branch.id
    passes = []
    results = iter(
        [
            {"prepared": 2, "total": 3, "complete": False},
            {"prepared": 1, "total": 1, "complete": True},
        ]
    )

    def compute(project_id, **kwargs):
        assert wakes == [], "A continuation must not wake before the current pass closes"
        passes.append(project_id)
        return next(results)

    monkeypatch.setattr(refresh, "refresh_project", compute)
    with selected_branch_scope(branch_id):
        row = _enqueue(db_session, project)
        wakes.clear()
        runs = drain_retry_queue(db_session, now=datetime.now(timezone.utc), limit=1)
        assert runs[0].per_asset[0].status == RunStatus.SUCCESS
        db_session.refresh(row)
        assert row.status == "queued"
        assert row.pending_trigger_event_at is None
        assert wakes == [{"branch_id": branch_id}]
        wakes.clear()
        drain_retry_queue(db_session, now=datetime.now(timezone.utc), limit=1)
        db_session.refresh(row)
        assert row.status == "succeeded"
        assert wakes == []
    assert passes == [project.id, project.id]


@pytest.mark.parametrize(
    "result",
    [
        {"prepared": 0, "total": 0, "complete": False},
        {"prepared": 3, "total": 3, "complete": True},
    ],
)
def test_restricted_and_completed_passes_do_not_restart(
    db_session: Session, project: Project, monkeypatch: pytest.MonkeyPatch, wakes, result
):
    monkeypatch.setattr(refresh, "refresh_project", lambda *args, **kwargs: result)
    row = _enqueue(db_session, project)
    wakes.clear()
    drain_retry_queue(db_session, now=datetime.now(timezone.utc), limit=1)
    db_session.refresh(row)
    assert row.status == "succeeded"
    assert row.pending_trigger_event_at is None
    assert wakes == []


@pytest.mark.parametrize("branch_scope", [False, True])
def test_busy_pass_queues_delayed_worker_retry_without_a_scheduler_tick(
    db_session: Session,
    project: Project,
    monkeypatch: pytest.MonkeyPatch,
    wakes,
    branch_scope,
):
    branch_id = None
    if branch_scope:
        branch = ProjectBranch(
            project_id=project.id, tenant_id=project.tenant_id, name="Busy cards"
        )
        db_session.add(branch)
        db_session.commit()
        branch_id = branch.id
    results = iter(
        [
            {"prepared": 0, "total": 3, "complete": False},
            {"prepared": 3, "total": 3, "complete": True},
        ]
    )
    passes = []

    def compute(project_id, **kwargs):
        passes.append(project_id)
        return next(results)

    monkeypatch.setattr(refresh, "refresh_project", compute)
    with selected_branch_scope(branch_id):
        row = _enqueue(db_session, project)
        wakes.clear()
        started = datetime.now(timezone.utc)
        drain_retry_queue(db_session, now=started, limit=1)
        db_session.refresh(row)
        due = row.next_attempt_at.replace(tzinfo=timezone.utc)
        assert row.status == "queued"
        assert row.attempts == 0
        assert due >= started + refresh.YIELD_RETRY_DELAY
        assert len(wakes) == 1
        assert wakes[0]["branch_id"] == branch_id
        assert 0 < wakes[0]["delay_ms"] <= 60_000
        wakes.clear()
        assert drain_retry_queue(db_session, now=due - timedelta(microseconds=1), limit=1) == []
        assert len(passes) == 1, "An earlier wake must not bypass the persisted retry time"
        later = due + timedelta(milliseconds=1)
        monkeypatch.setattr("backend.modules.asset_graph.dispatch.retry.utcnow", lambda: later)
        drain_retry_queue(db_session, now=later, limit=1)
        db_session.refresh(row)
        assert row.status == "succeeded"
        assert wakes == []
    assert len(passes) == 2


def test_cancelled_delayed_retry_does_not_compute_again(
    db_session: Session, project: Project, monkeypatch: pytest.MonkeyPatch, wakes
):
    compute = MagicMock(return_value={"prepared": 0, "total": 3, "complete": False})
    monkeypatch.setattr(refresh, "refresh_project", compute)
    row = _enqueue(db_session, project)
    wakes.clear()
    drain_retry_queue(db_session, now=datetime.now(timezone.utc), limit=1)
    db_session.refresh(row)
    assert row.status == "queued"
    due = row.next_attempt_at.replace(tzinfo=timezone.utc)
    row.status = "cancelled"
    row.cancel_requested_at = datetime.now(timezone.utc)
    db_session.add(row)
    db_session.commit()
    wakes.clear()
    assert drain_retry_queue(db_session, now=due + timedelta(seconds=1), limit=1) == []
    assert compute.call_count == 1
    assert wakes == []


@pytest.mark.parametrize("mismatch", ["tenant", "branch"])
def test_privileged_execution_lookup_cannot_cross_tenants_or_branches(
    db_session: Session, project: Project, monkeypatch: pytest.MonkeyPatch, wakes, mismatch: str
):
    row = _enqueue(db_session, project)
    context = _context(db_session, project, row)
    execution_id = row.id
    foreign = SimpleNamespace(
        __tablename__=AssetGraphExecution.__tablename__,
        asset_key=refresh.ASSET_KEY,
        partition_key=str(project.id),
        tenant_id=uuid.uuid4() if mismatch == "tenant" else project.tenant_id,
        project_branch_id=uuid.uuid4() if mismatch == "branch" else None,
        status="cancelled",
        cancel_requested_at=datetime.now(timezone.utc),
    )
    original_get = db_session.get

    def lookup(model, identity, **kwargs):
        if model is AssetGraphExecution and identity == execution_id:
            return foreign
        return original_get(model, identity, **kwargs)

    monkeypatch.setattr(db_session, "get", lookup)
    monkeypatch.setattr(
        refresh,
        "refresh_project",
        lambda *args, **kwargs: {"prepared": 2, "total": 3, "complete": False},
    )
    wakes.clear()
    with pytest.raises(ValueError, match="outside its project and branch"):
        refresh.prepare_entity_briefs(context=context)
    assert wakes == []


def test_cancelled_pass_cannot_arm_a_continuation(
    db_session: Session, project: Project, monkeypatch: pytest.MonkeyPatch, wakes
):
    row = _enqueue(db_session, project)
    wakes.clear()

    def compute(*args, **kwargs):
        row.status = "cancelled"
        row.cancel_requested_at = datetime.now(timezone.utc)
        db_session.add(row)
        db_session.flush()
        return {"prepared": 2, "total": 3, "complete": False}

    monkeypatch.setattr(refresh, "refresh_project", compute)
    drain_retry_queue(db_session, now=datetime.now(timezone.utc), limit=1)
    db_session.refresh(row)
    assert row.status == "cancelled"
    assert row.pending_trigger_event_at is None
    assert wakes == []


def test_failed_pass_keeps_retry_backoff_without_immediate_continuation(
    db_session: Session, project: Project, monkeypatch: pytest.MonkeyPatch, wakes
):
    row = _enqueue(db_session, project)
    wakes.clear()
    monkeypatch.setattr(
        refresh, "refresh_project", MagicMock(side_effect=RuntimeError("Required audit failed"))
    )
    now = datetime.now(timezone.utc)
    drain_retry_queue(db_session, now=now, limit=1)
    db_session.refresh(row)
    assert row.status == "queued"
    assert row.next_attempt_at.replace(tzinfo=timezone.utc) >= now + timedelta(minutes=4)
    assert row.pending_trigger_event_at is None
    assert wakes == []


def test_successful_continuations_do_not_spend_the_next_pass_retry_budget(
    db_session: Session, project: Project, monkeypatch: pytest.MonkeyPatch, wakes
):
    results = iter(
        [{"prepared": 1, "total": 7 - index, "complete": False} for index in range(5)]
        + [RuntimeError("First actual failed pass")]
    )

    def compute(*args, **kwargs):
        result = next(results)
        if isinstance(result, Exception):
            raise result
        return result

    monkeypatch.setattr(refresh, "refresh_project", compute)
    row = _enqueue(db_session, project)
    for _ in range(5):
        wakes.clear()
        drain_retry_queue(db_session, now=datetime.now(timezone.utc), limit=1)
        db_session.refresh(row)
        assert row.status == "queued"
        assert wakes == [{"branch_id": None}]
    wakes.clear()
    now = datetime.now(timezone.utc)
    drain_retry_queue(db_session, now=now, limit=1)
    db_session.refresh(row)
    assert row.status == "queued", "The first failure must not dead-letter a successful backfill"
    assert row.attempts == 1
    assert row.next_attempt_at.replace(tzinfo=timezone.utc) >= now + timedelta(minutes=4)
    assert wakes == []


@pytest.mark.parametrize("mismatch", ["project", "asset", "branch"])
def test_continuation_rejects_an_execution_from_another_scope(
    db_session: Session, project: Project, monkeypatch: pytest.MonkeyPatch, wakes, mismatch: str
):
    branch_id = None
    if mismatch == "branch":
        branch = ProjectBranch(
            project_id=project.id, tenant_id=project.tenant_id, name="Other card branch"
        )
        db_session.add(branch)
        db_session.commit()
        branch_id = branch.id
    with selected_branch_scope(branch_id):
        row = _enqueue(db_session, project)
        row.status = "running"
        if mismatch == "project":
            row.partition_key = str(uuid.uuid4())
        elif mismatch == "asset":
            row.asset_key = "network_graph_projection"
        db_session.add(row)
        db_session.flush()
        context = _context(db_session, project, row)
    wakes.clear()
    monkeypatch.setattr(
        refresh,
        "refresh_project",
        lambda *args, **kwargs: {"prepared": 2, "total": 3, "complete": False},
    )
    with pytest.raises(ValueError, match="outside its project and branch"):
        refresh.prepare_entity_briefs(context=context)
    with selected_branch_scope(branch_id):
        db_session.refresh(row)
        assert row.pending_trigger_event_at is None
    assert wakes == []
