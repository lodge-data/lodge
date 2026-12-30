"""Connector scheduler regression tests."""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone
from typing import Any

import pytest
from sqlalchemy.dialects import postgresql
from sqlmodel import Session

import backend.workers.scheduler as scheduler
from backend.core.agent.goal_state import create_goal, load_goal
from backend.core.connectors.jobs.retries import claimed_retry_phase_clause, retry_phase_clause
from backend.core.ontology.branch_scope import current_project_branch_id, selected_branch_scope
from backend.models.access.users import User
from backend.models.communications.conversations import Conversation
from backend.models.connectors.configs import ConnectorConfig
from backend.models.connectors.ingestion_jobs import IngestionJob
from backend.models.pipelines.enums import ManagedPipelineRunStatus
from backend.models.pipelines.runs import ManagedPipelineRun
from backend.models.project_branches import ProjectBranch
from backend.models.projects.projects import Project

pytestmark = pytest.mark.integration


def test_retry_phase_query_supports_json_and_jsonb_columns() -> None:
    compiled_clauses = [
        str(
            clause.compile(
                dialect=postgresql.dialect(),
                compile_kwargs={"literal_binds": True},
            )
        )
        for clause in (retry_phase_clause(), claimed_retry_phase_clause())
    ]

    for compiled in compiled_clauses:
        assert "->>" in compiled
        assert "jsonb_extract_path_text" not in compiled


def test_scheduler_tick_refreshes_persisted_settings(
    monkeypatch: pytest.MonkeyPatch,
    db_session: Session,
) -> None:
    calls: list[Session] = []
    monkeypatch.setattr(scheduler, "load_overrides", lambda session: calls.append(session))
    monkeypatch.setattr(scheduler, "_tick_pipeline_triggers", lambda _session: 2)
    monkeypatch.setattr(scheduler, "_tick_connector_retries", lambda _session: 6)
    monkeypatch.setattr(scheduler, "_tick_managed_pipeline_runs", lambda _session: 4)
    monkeypatch.setattr(scheduler, "_tick_agent_goals", lambda _session: 5)
    monkeypatch.setattr(scheduler, "_tick_scheduled_tasks", lambda _session: 3)
    monkeypatch.setattr(scheduler, "recover_model_runs", lambda _session: 7)
    monkeypatch.setattr(scheduler, "recover_model_serving", lambda _session: 8)

    assert scheduler._tick(db_session) == (2, 6, 3, 4, 5, 7, 8)
    assert calls == [db_session]


def test_one_failing_lane_does_not_stop_the_others(
    monkeypatch: pytest.MonkeyPatch, db_session: Session
) -> None:
    def broken(_session: Session) -> int:
        raise AssertionError("one bad row")

    monkeypatch.setattr(scheduler, "load_overrides", lambda _session: None)
    monkeypatch.setattr(scheduler, "_tick_connector_retries", broken)
    monkeypatch.setattr(scheduler, "_tick_pipeline_triggers", lambda _session: 2)
    monkeypatch.setattr(scheduler, "_tick_managed_pipeline_runs", lambda _session: 4)
    monkeypatch.setattr(scheduler, "_tick_agent_goals", lambda _session: 5)
    monkeypatch.setattr(scheduler, "recover_model_runs", broken)
    monkeypatch.setattr(scheduler, "recover_model_serving", lambda _session: 8)
    monkeypatch.setattr(scheduler, "_tick_scheduled_tasks", lambda _session: 3)

    assert scheduler._tick(db_session) == (2, 0, 3, 4, 5, 0, 8)


def test_scheduler_redrives_missed_connector_retry(
    monkeypatch: pytest.MonkeyPatch,
    db_session: Session,
    connector: ConnectorConfig,
    project: Project,
    admin_user: User,
) -> None:
    import backend.workers.ingest as ingest

    now = datetime.now(timezone.utc)
    job = IngestionJob(
        tenant_id=connector.tenant_id,
        project_id=project.id,
        started_by=admin_user.id,
        job_type="connector_sync",
        connector_id=connector.id,
        status="running",
        result_details={
            "phase": "retrying_transient_failure",
            "transient_retry_attempts": 1,
            "transient_retry_delay_seconds": 30,
        },
        updated_at=now - timedelta(minutes=5),
    )
    db_session.add(job)
    db_session.commit()
    db_session.refresh(job)

    bound: list[tuple[uuid.UUID, uuid.UUID]] = []
    dispatched: list[dict[str, Any]] = []
    monkeypatch.setattr(scheduler, "dispatch_lock_owner", lambda _connector_id: None)
    monkeypatch.setattr(scheduler, "acquire_dispatch_lock", lambda _connector_id: True)
    monkeypatch.setattr(
        scheduler,
        "bind_dispatch_lock_owner",
        lambda connector_id, job_id: bound.append((connector_id, job_id)),
    )
    monkeypatch.setattr(
        ingest.process_connector_sync,
        "send_with_options",
        lambda **kwargs: dispatched.append(kwargs),
    )

    assert scheduler._tick_connector_retries_in_scope(db_session) == 1

    db_session.refresh(job)
    retry_token = job.result_details["transient_retry_token"]
    assert job.status == "running"
    assert job.result_details["transient_retry_recovery_attempts"] == 1
    assert bound == [(connector.id, job.id)]
    assert dispatched == [
        {
            "kwargs": {
                "job_id": str(job.id),
                "connector_id": str(connector.id),
                "project_branch_id": None,
                "retry_token": retry_token,
            },
            "project_branch_id": None,
            "tenant_id": str(connector.tenant_id),
        }
    ]


def test_scheduler_does_not_redrive_retry_before_grace_window(
    monkeypatch: pytest.MonkeyPatch,
    db_session: Session,
    connector: ConnectorConfig,
    project: Project,
    admin_user: User,
) -> None:
    job = IngestionJob(
        tenant_id=connector.tenant_id,
        project_id=project.id,
        started_by=admin_user.id,
        job_type="connector_sync",
        connector_id=connector.id,
        status="running",
        result_details={
            "phase": "retrying_transient_failure",
            "transient_retry_delay_seconds": 300,
            "transient_retry_not_before": (
                datetime.now(timezone.utc) + timedelta(minutes=4)
            ).isoformat(),
        },
    )
    db_session.add(job)
    db_session.commit()

    monkeypatch.setattr(
        scheduler,
        "dispatch_lock_owner",
        lambda _connector_id: pytest.fail("live retry must not inspect its lock"),
    )

    assert scheduler._tick_connector_retries_in_scope(db_session) == 0


def test_scheduler_stamps_recovered_retry_with_exact_branch_context(
    monkeypatch: pytest.MonkeyPatch,
    db_session: Session,
    connector: ConnectorConfig,
    project: Project,
    admin_user: User,
) -> None:
    import backend.workers.ingest as ingest

    environment = ProjectBranch(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name="Retry recovery branch",
        clock_at=datetime.now(timezone.utc),
    )
    db_session.add(environment)
    db_session.commit()
    with selected_branch_scope(environment.id):
        job = IngestionJob(
            tenant_id=connector.tenant_id,
            project_id=project.id,
            started_by=admin_user.id,
            job_type="connector_sync",
            connector_id=connector.id,
            status="running",
            result_details={
                "phase": "retrying_transient_failure",
                "transient_retry_delay_seconds": 30,
            },
            updated_at=datetime.now(timezone.utc) - timedelta(minutes=5),
        )
        db_session.add(job)
        db_session.commit()
        db_session.refresh(job)

    dispatched: list[tuple[uuid.UUID | None, dict[str, Any]]] = []
    monkeypatch.setattr(scheduler, "dispatch_lock_owner", lambda _connector_id: None)
    monkeypatch.setattr(scheduler, "acquire_dispatch_lock", lambda _connector_id: True)
    monkeypatch.setattr(scheduler, "bind_dispatch_lock_owner", lambda *_args: None)
    monkeypatch.setattr(
        ingest.process_connector_sync,
        "send_with_options",
        lambda **kwargs: dispatched.append((current_project_branch_id(), kwargs)),
    )

    with selected_branch_scope(environment.id):
        assert scheduler._tick_connector_retries_in_scope(db_session) == 1

    assert len(dispatched) == 1
    dispatched_scope, message = dispatched[0]
    assert dispatched_scope == environment.id
    assert message["project_branch_id"] == str(environment.id)
    assert message["kwargs"]["project_branch_id"] == str(environment.id)


def test_scheduler_does_not_nudge_live_run_before_next_window_due() -> None:
    now = datetime.now(timezone.utc)
    run = ManagedPipelineRun(
        definition_id=uuid.uuid4(),
        project_id=uuid.uuid4(),
        run_key="stream:test",
        definition_version=1,
        trigger_reason="stream",
        status=ManagedPipelineRunStatus.RUNNING.value,
        aggregate_counts={
            "stream_phase": "waiting_for_next_window",
            "stream_next_window_due_at": (now + timedelta(minutes=5)).isoformat(),
        },
        updated_at=now - timedelta(minutes=1),
    )

    assert scheduler._should_nudge_pipeline_run(run, now) is False


def test_scheduler_claims_due_goal_once_before_dispatch(
    monkeypatch: pytest.MonkeyPatch,
    db_session: Session,
    project: Project,
    admin_user: User,
) -> None:
    conversation = Conversation(
        project_id=project.id,
        user_id=admin_user.id,
        title="Durable goal",
    )
    db_session.add(conversation)
    db_session.commit()
    goal = create_goal(
        db_session,
        conversation_id=conversation.id,
        objective="Finish all roster seasons",
        token_budget=None,
    )
    goal.continuation_not_before = datetime.now(timezone.utc) - timedelta(seconds=1)
    db_session.add(goal)
    db_session.commit()
    dispatched: list[uuid.UUID] = []
    monkeypatch.setattr(
        scheduler,
        "enqueue_agent_goal_continuation",
        dispatched.append,
    )

    assert scheduler._tick_agent_goals(db_session) == 1
    assert scheduler._tick_agent_goals(db_session) == 0
    assert dispatched == [goal.id]
    db_session.expire_all()
    claimed = load_goal(db_session, conversation.id)
    assert claimed is not None
    assert claimed.continuation_count == 1


def test_scheduler_recovers_pending_completion_audit(
    monkeypatch: pytest.MonkeyPatch,
    db_session: Session,
    project: Project,
    admin_user: User,
) -> None:
    conversation = Conversation(
        project_id=project.id,
        user_id=admin_user.id,
        title="Pending completion",
    )
    db_session.add(conversation)
    db_session.commit()
    goal = create_goal(
        db_session,
        conversation_id=conversation.id,
        objective="Verify every recovered roster",
        token_budget=None,
    )
    goal.status = "completion_pending"
    goal.continuation_not_before = datetime.now(timezone.utc) - timedelta(seconds=1)
    db_session.add(goal)
    db_session.commit()
    dispatched: list[uuid.UUID] = []
    monkeypatch.setattr(
        scheduler,
        "enqueue_agent_goal_continuation",
        dispatched.append,
    )

    assert scheduler._tick_agent_goals(db_session) == 1
    assert dispatched == [goal.id]


def test_scheduler_redrives_interrupted_first_dispatch_sync(
    monkeypatch: pytest.MonkeyPatch,
    db_session: Session,
    connector: ConnectorConfig,
    project: Project,
    admin_user: User,
) -> None:
    """A sync killed outside the retry lifecycle (SIGKILL, OOM) resumes.

    The job never earned a ``transient_retry_token``, so the waiting- and
    claimed-retry clauses cannot see it; only the stalled-heartbeat lane can.
    """
    import backend.workers.ingest as ingest

    now = datetime.now(timezone.utc)
    job = IngestionJob(
        tenant_id=connector.tenant_id,
        project_id=project.id,
        started_by=admin_user.id,
        job_type="connector_sync",
        connector_id=connector.id,
        status="running",
        result_details={
            "phase": "processing_source_files",
            "phase_label": "Processing source files",
            "current": 52_287,
            "total": 52_287,
        },
        updated_at=now - timedelta(seconds=scheduler.CONNECTOR_SYNC_STALL_SECONDS + 60),
    )
    db_session.add(job)
    db_session.commit()
    db_session.refresh(job)

    bound: list[tuple[uuid.UUID, uuid.UUID]] = []
    dispatched: list[dict[str, Any]] = []
    monkeypatch.setattr(scheduler, "dispatch_lock_owner", lambda _connector_id: None)
    monkeypatch.setattr(scheduler, "acquire_dispatch_lock", lambda _connector_id: True)
    monkeypatch.setattr(
        scheduler,
        "bind_dispatch_lock_owner",
        lambda connector_id, job_id: bound.append((connector_id, job_id)),
    )
    monkeypatch.setattr(
        ingest.process_connector_sync,
        "send_with_options",
        lambda **kwargs: dispatched.append(kwargs),
    )

    assert scheduler._tick_connector_retries_in_scope(db_session) == 1

    db_session.refresh(job)
    assert job.status == "running"
    assert job.result_details["phase"] == "retrying_transient_failure"
    retry_token = job.result_details["transient_retry_token"]
    assert isinstance(retry_token, str)
    assert job.result_details["transient_retry_recovery_attempts"] == 1
    assert bound == [(connector.id, job.id)]
    assert dispatched == [
        {
            "kwargs": {
                "job_id": str(job.id),
                "connector_id": str(connector.id),
                "project_branch_id": None,
                "retry_token": retry_token,
            },
            "project_branch_id": None,
            "tenant_id": str(connector.tenant_id),
        }
    ]


def test_scheduler_leaves_heartbeating_first_dispatch_sync_alone(
    monkeypatch: pytest.MonkeyPatch,
    db_session: Session,
    connector: ConnectorConfig,
    project: Project,
    admin_user: User,
) -> None:
    now = datetime.now(timezone.utc)
    job = IngestionJob(
        tenant_id=connector.tenant_id,
        project_id=project.id,
        started_by=admin_user.id,
        job_type="connector_sync",
        connector_id=connector.id,
        status="running",
        result_details={
            "phase": "processing_source_files",
            "current": 10,
            "total": 10,
        },
        updated_at=now - timedelta(minutes=5),
    )
    db_session.add(job)
    db_session.commit()

    monkeypatch.setattr(
        scheduler,
        "dispatch_lock_owner",
        lambda _connector_id: pytest.fail("live sync must not inspect its lock"),
    )

    assert scheduler._tick_connector_retries_in_scope(db_session) == 0


def test_scheduler_redrives_progressed_claimed_retry_whose_worker_died(
    monkeypatch: pytest.MonkeyPatch,
    db_session: Session,
    connector: ConnectorConfig,
    project: Project,
    admin_user: User,
) -> None:
    """A claimed retry that made progress before dying is still recoverable.

    Progress writes overwrite the claim's ``running`` phase while the claim
    token survives in the merged details; matching claimed rows on
    ``phase == 'running'`` left this shape invisible to every lane and the
    job zombied forever.
    """
    import backend.workers.ingest as ingest

    now = datetime.now(timezone.utc)
    job = IngestionJob(
        tenant_id=connector.tenant_id,
        project_id=project.id,
        started_by=admin_user.id,
        job_type="connector_sync",
        connector_id=connector.id,
        status="running",
        result_details={
            "phase": "processing_source_files",
            "phase_label": "Processing source files",
            "transient_retry_token": "a0000153-0000-4000-a000-000000000153",
            "transient_retry_claimed_at": (now - timedelta(days=2)).isoformat(),
            "transient_retry_attempts": 4,
        },
        updated_at=now - timedelta(days=2),
    )
    db_session.add(job)
    db_session.commit()
    db_session.refresh(job)

    dispatched: list[dict[str, Any]] = []
    monkeypatch.setattr(scheduler, "dispatch_lock_owner", lambda _connector_id: None)
    monkeypatch.setattr(scheduler, "acquire_dispatch_lock", lambda _connector_id: True)
    monkeypatch.setattr(scheduler, "bind_dispatch_lock_owner", lambda *_args: None)
    monkeypatch.setattr(
        scheduler,
        "connector_sync_dispatch_is_dead_lettered",
        lambda *_args, **_kwargs: False,
    )
    monkeypatch.setattr(
        ingest.process_connector_sync,
        "send_with_options",
        lambda **kwargs: dispatched.append(kwargs),
    )

    assert scheduler._tick_connector_retries_in_scope(db_session) == 1

    db_session.refresh(job)
    assert job.result_details["phase"] == "retrying_transient_failure"
    assert job.result_details["transient_retry_token"] != ("a0000153-0000-4000-a000-000000000153")
    assert len(dispatched) == 1
