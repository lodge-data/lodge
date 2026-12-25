"""Connector worker transient retry regression tests."""

from __future__ import annotations

import uuid
from contextlib import contextmanager
from datetime import datetime, timezone
from types import SimpleNamespace
from typing import Iterator

import pytest
from dramatiq.middleware.time_limit import TimeLimitExceeded
from sqlmodel import Session

from backend.core.connectors.jobs.dispatch import (
    TRANSIENT_FAILURE_ESCALATION_THRESHOLD,
    connector_lock_key,
)
from backend.core.connectors.jobs.retries import claim_retry_invocation
from backend.core.connectors.runtime import SyncResult
from backend.core.connectors.sources import ConnectorError, ConnectorErrorKind
from backend.core.ontology.branch_scope import selected_branch_scope
from backend.models.access.users import User
from backend.models.connectors.configs import ConnectorConfig
from backend.models.connectors.ingestion_jobs import IngestionJob
from backend.models.pipelines import ManagedPipelineDefinition, ManagedPipelineRun
from backend.models.project_branches import ProjectBranch
from backend.models.projects.projects import Project

pytestmark = pytest.mark.integration


def test_claim_retry_invocation_accepts_current_token_redelivery(
    db_session: Session,
    connector: ConnectorConfig,
    project: Project,
    admin_user: User,
) -> None:
    retry_token = str(uuid.uuid4())
    job = IngestionJob(
        project_id=project.id,
        started_by=admin_user.id,
        job_type="connector_sync",
        connector_id=connector.id,
        status="running",
        result_details={
            "phase": "running",
            "transient_retry_token": retry_token,
            "transient_retry_claimed_at": datetime.now(timezone.utc).isoformat(),
        },
    )
    db_session.add(job)
    db_session.commit()
    db_session.refresh(job)

    assert claim_retry_invocation(
        db_session,
        job_id=job.id,
        retry_token=retry_token,
    )

    db_session.refresh(job)
    assert job.result_details["phase"] == "running"
    assert job.result_details["transient_retry_redeliveries"] == 1
    assert not claim_retry_invocation(
        db_session,
        job_id=job.id,
        retry_token=str(uuid.uuid4()),
    )


@pytest.mark.usefixtures("acting_admin")
@pytest.mark.parametrize("failure", [TimeoutError("read timed out"), TimeLimitExceeded()])
@pytest.mark.parametrize("enqueue_fails", [False, True])
@pytest.mark.parametrize("branch_scoped", [False, True])
def test_connector_worker_retries_transient_error_without_failing_pipeline(
    monkeypatch: pytest.MonkeyPatch,
    db_session: Session,
    redis_client,
    connector: ConnectorConfig,
    project: Project,
    admin_user: User,
    failure: BaseException,
    enqueue_fails: bool,
    branch_scoped: bool,
) -> None:
    import backend.workers.ingest as ingest

    project_branch_id = None
    if branch_scoped:
        branch = ProjectBranch(
            tenant_id=project.tenant_id,
            project_id=project.id,
            name="Connector retry branch",
            clock_at=datetime.now(timezone.utc),
        )
        db_session.add(branch)
        db_session.commit()
        project_branch_id = branch.id

    definition = ManagedPipelineDefinition(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name="Docket import",
        status="draft",
        created_by=admin_user.id,
        updated_by=admin_user.id,
    )
    db_session.add(definition)
    db_session.commit()
    with selected_branch_scope(project_branch_id):
        pipeline_run = ManagedPipelineRun(
            tenant_id=project.tenant_id,
            definition_id=definition.id,
            project_id=project.id,
            project_branch_id=project_branch_id,
            run_key=f"run-{uuid.uuid4()}",
            definition_version=1,
            trigger_reason="manual",
            actor_id=admin_user.id,
        )
        db_session.add(pipeline_run)
        db_session.commit()
        pipeline_run_id = pipeline_run.id
    dispatch_context = {
        "source": "managed_pipeline",
        "pipeline_run_id": str(pipeline_run_id),
        "pipeline_node_key": "sync_courtlistener_recap",
    }
    with selected_branch_scope(project_branch_id):
        job = IngestionJob(
            project_id=project.id,
            project_branch_id=project_branch_id,
            started_by=admin_user.id,
            job_type="connector_sync",
            connector_id=connector.id,
            result_details={"dispatch_context": dispatch_context},
            total_files=47,
            processed_files=47,
        )
        db_session.add(job)
        db_session.commit()
        db_session.refresh(job)

    redis_client.set(connector_lock_key(connector.id), "1", ex=14400)

    @contextmanager
    def _session_context() -> Iterator[Session]:
        yield db_session

    class _FakeSource:
        def __init__(self, **_kwargs) -> None:
            pass

        def bind_runtime(self, **_kwargs) -> None:
            pass

        def streams(self) -> list[SimpleNamespace]:
            return [SimpleNamespace(name="recap_documents")]

        @staticmethod
        def categorize_error(_exc: BaseException) -> ConnectorError:
            return ConnectorError.from_kind(
                ConnectorErrorKind.NETWORK,
                message="The read operation timed out",
            )

    class _FailingStreamReader:
        def __init__(self, **_kwargs) -> None:
            pass

        async def read_stream(self, _stream, _pipeline_ops_factory) -> SyncResult:
            raise failure

    queued_retries: list[dict] = []

    def _queue_retry(**kwargs) -> None:
        queued_retries.append(kwargs)
        db_session.expire_all()
        persisted_job = db_session.get(IngestionJob, job.id)
        assert persisted_job is not None
        assert persisted_job.result_details["phase"] == "retrying_transient_failure"
        if enqueue_fails:
            raise RuntimeError("broker unavailable")

    def _unexpected_pipeline_advance(**_kwargs) -> None:
        raise AssertionError("pipeline must not advance while same connector job is retrying")

    monkeypatch.setattr("backend.core.connectors.jobs.dispatch.get_redis", lambda: redis_client)
    monkeypatch.setattr(ingest, "_get_session", _session_context)
    monkeypatch.setattr(ingest, "_get_pipeline", lambda: object())
    monkeypatch.setattr("backend.core.connectors.runtime.StreamReader", _FailingStreamReader)
    monkeypatch.setattr(
        "backend.core.connectors.sources.SourceRegistry.get",
        lambda _connector_type: _FakeSource,
    )
    monkeypatch.setattr(ingest, "_advance_pipeline_for_connector_job", _unexpected_pipeline_advance)
    monkeypatch.setattr(ingest.process_connector_sync, "send_with_options", _queue_retry)

    with selected_branch_scope(project_branch_id):
        ingest.process_connector_sync.fn(
            job_id=str(job.id),
            connector_id=str(connector.id),
            project_branch_id=(str(project_branch_id) if project_branch_id is not None else None),
        )

    with selected_branch_scope(project_branch_id):
        db_session.refresh(job)
        assert job.status == "running"
        assert job.total_files == 0
        assert job.processed_files == 0
        assert job.skipped_files == 0
        assert job.failed_files == 0
        assert job.error_message is None
        assert job.result_details["phase"] == "retrying_transient_failure"
        assert job.result_details["error_kind"] == ConnectorErrorKind.NETWORK.value
        assert job.result_details["transient_retry_attempts"] == 1
        assert job.result_details["transient_retry_not_before"]
        retry_token = job.result_details["transient_retry_token"]
        assert bool(job.result_details.get("retry_enqueue_failed")) is enqueue_fails
    assert queued_retries == [
        {
            "args": (
                str(job.id),
                str(connector.id),
                str(project_branch_id) if project_branch_id is not None else None,
                retry_token,
            ),
            "delay": 30000,
            "project_branch_id": (
                str(project_branch_id) if project_branch_id is not None else None
            ),
        }
    ]
    assert redis_client.exists(connector_lock_key(connector.id)) == 1


def test_connector_worker_escalates_after_transient_retry_budget(
    monkeypatch: pytest.MonkeyPatch,
    db_session: Session,
    redis_client,
    connector: ConnectorConfig,
    project: Project,
    admin_user: User,
) -> None:
    import backend.workers.ingest as ingest

    job = IngestionJob(
        project_id=project.id,
        started_by=admin_user.id,
        job_type="connector_sync",
        connector_id=connector.id,
        result_details={
            "transient_retry_attempts": TRANSIENT_FAILURE_ESCALATION_THRESHOLD,
        },
    )
    db_session.add(job)
    db_session.commit()
    db_session.refresh(job)

    redis_client.set(connector_lock_key(connector.id), "1", ex=14400)

    @contextmanager
    def _session_context() -> Iterator[Session]:
        yield db_session

    class _FakeSource:
        def __init__(self, **_kwargs) -> None:
            pass

        def bind_runtime(self, **_kwargs) -> None:
            pass

        def streams(self) -> list[SimpleNamespace]:
            return [SimpleNamespace(name="recap_documents")]

        @staticmethod
        def categorize_error(_exc: BaseException) -> ConnectorError:
            return ConnectorError.from_kind(
                ConnectorErrorKind.NETWORK,
                message="The read operation timed out",
            )

    class _FailingStreamReader:
        def __init__(self, **_kwargs) -> None:
            pass

        async def read_stream(self, _stream, _pipeline_ops_factory) -> SyncResult:
            raise TimeoutError("The read operation timed out")

    monkeypatch.setattr("backend.core.connectors.jobs.dispatch.get_redis", lambda: redis_client)
    monkeypatch.setattr(ingest, "_get_session", _session_context)
    monkeypatch.setattr(ingest, "_get_pipeline", lambda: object())
    monkeypatch.setattr("backend.core.connectors.runtime.StreamReader", _FailingStreamReader)
    monkeypatch.setattr(
        "backend.core.connectors.sources.SourceRegistry.get",
        lambda _connector_type: _FakeSource,
    )
    monkeypatch.setattr(ingest, "_advance_pipeline_for_connector_job", lambda **_kwargs: None)

    ingest.process_connector_sync.fn(
        job_id=str(job.id),
        connector_id=str(connector.id),
    )

    db_session.refresh(job)
    updated_connector = db_session.get(ConnectorConfig, connector.id)
    assert updated_connector is not None
    assert job.status == "failed"
    assert "network" in (job.error_message or "")
    assert updated_connector.last_error_kind == ConnectorErrorKind.NETWORK.value
    assert redis_client.exists(connector_lock_key(connector.id)) == 0


def test_connector_worker_rejects_stale_retry_token_without_releasing_job_lock(
    monkeypatch: pytest.MonkeyPatch,
    db_session: Session,
    redis_client,
    connector: ConnectorConfig,
    project: Project,
    admin_user: User,
) -> None:
    import backend.workers.ingest as ingest

    active_token = str(uuid.uuid4())
    job = IngestionJob(
        project_id=project.id,
        started_by=admin_user.id,
        job_type="connector_sync",
        connector_id=connector.id,
        status="running",
        result_details={
            "phase": "retrying_transient_failure",
            "transient_retry_token": active_token,
            "transient_retry_not_before": "2000-01-01T00:00:00+00:00",
        },
    )
    db_session.add(job)
    db_session.commit()
    db_session.refresh(job)
    redis_client.set(connector_lock_key(connector.id), str(job.id), ex=14400)

    @contextmanager
    def _session_context() -> Iterator[Session]:
        yield db_session

    monkeypatch.setattr("backend.core.connectors.jobs.dispatch.get_redis", lambda: redis_client)
    monkeypatch.setattr(ingest, "_get_session", _session_context)
    monkeypatch.setattr(
        "backend.core.connectors.sources.SourceRegistry.get",
        lambda _connector_type: pytest.fail("stale retry must not construct a source"),
    )

    ingest.process_connector_sync.fn(
        job_id=str(job.id),
        connector_id=str(connector.id),
        retry_token=str(uuid.uuid4()),
    )

    db_session.refresh(job)
    assert job.result_details["phase"] == "retrying_transient_failure"
    assert job.result_details["transient_retry_token"] == active_token
    assert redis_client.get(connector_lock_key(connector.id)).decode() == str(job.id)

    job.result_details = {**job.result_details, "phase": "running"}
    db_session.add(job)
    db_session.commit()
    ingest.process_connector_sync.fn(
        job_id=str(job.id),
        connector_id=str(connector.id),
        retry_token=str(uuid.uuid4()),
    )

    db_session.refresh(job)
    assert job.result_details["phase"] == "running"
    assert redis_client.get(connector_lock_key(connector.id)).decode() == str(job.id)


def test_connector_worker_rejects_job_owned_by_another_connector(
    monkeypatch: pytest.MonkeyPatch,
    db_session: Session,
    redis_client,
    connector: ConnectorConfig,
    project: Project,
    admin_user: User,
) -> None:
    import backend.workers.ingest as ingest

    other_connector_id = uuid.uuid4()
    job = IngestionJob(
        project_id=project.id,
        started_by=admin_user.id,
        job_type="connector_sync",
        connector_id=connector.id,
    )
    db_session.add(job)
    db_session.commit()
    db_session.refresh(job)
    redis_client.set(connector_lock_key(other_connector_id), str(job.id), ex=14400)

    @contextmanager
    def _session_context() -> Iterator[Session]:
        yield db_session

    monkeypatch.setattr("backend.core.connectors.jobs.dispatch.get_redis", lambda: redis_client)
    monkeypatch.setattr(ingest, "_get_session", _session_context)
    monkeypatch.setattr(
        "backend.core.connectors.sources.SourceRegistry.get",
        lambda _connector_type: pytest.fail("mismatched job must not construct a source"),
    )

    ingest.process_connector_sync.fn(
        job_id=str(job.id),
        connector_id=str(other_connector_id),
    )

    db_session.refresh(job)
    assert job.status == "pending"
    assert redis_client.exists(connector_lock_key(other_connector_id)) == 0


def test_connector_worker_preserves_retry_progress_when_resume_has_no_new_records(
    monkeypatch: pytest.MonkeyPatch,
    db_session: Session,
    redis_client,
    connector: ConnectorConfig,
    project: Project,
    admin_user: User,
) -> None:
    import backend.workers.ingest as ingest

    document_ids = [uuid.uuid4(), uuid.uuid4()]
    job = IngestionJob(
        project_id=project.id,
        started_by=admin_user.id,
        job_type="connector_sync",
        connector_id=connector.id,
        status="running",
        total_files=2,
        processed_files=2,
        result_details={
            "phase": "retrying_transient_failure",
            "processed_document_ids": [str(document_id) for document_id in document_ids],
            "transient_retry_attempts": 1,
        },
    )
    db_session.add(job)
    db_session.commit()
    db_session.refresh(job)

    redis_client.set(connector_lock_key(connector.id), "1", ex=14400)

    @contextmanager
    def _session_context() -> Iterator[Session]:
        yield db_session

    class _FakeSource:
        def __init__(self, **_kwargs) -> None:
            pass

        def bind_runtime(self, **_kwargs) -> None:
            pass

        def streams(self) -> list[SimpleNamespace]:
            return [SimpleNamespace(name="recap_documents")]

        def finalize_sync(self, **_kwargs) -> dict:
            return {}

    class _EmptyResumeStreamReader:
        def __init__(self, **_kwargs) -> None:
            pass

        async def read_stream(self, _stream, _pipeline_ops_factory) -> SyncResult:
            return SyncResult(files_found=0, processed=0)

        def persist_pending_stream_states(self, _states) -> None:
            pass

    monkeypatch.setattr("backend.core.connectors.jobs.dispatch.get_redis", lambda: redis_client)
    monkeypatch.setattr(ingest, "_get_session", _session_context)
    monkeypatch.setattr(ingest, "_get_pipeline", lambda: object())
    monkeypatch.setattr("backend.core.connectors.runtime.StreamReader", _EmptyResumeStreamReader)
    monkeypatch.setattr(
        "backend.core.connectors.sources.SourceRegistry.get",
        lambda _connector_type: _FakeSource,
    )
    monkeypatch.setattr(ingest, "_advance_pipeline_for_connector_job", lambda **_kwargs: None)
    monkeypatch.setattr(
        "backend.modules.managed_pipelines.dispatch_pipeline_triggers_for_connector_completion",
        lambda *_args, **_kwargs: None,
    )

    ingest.process_connector_sync.fn(
        job_id=str(job.id),
        connector_id=str(connector.id),
    )

    db_session.refresh(job)
    assert job.status == "complete"
    assert job.total_files == 2
    assert job.processed_files == 2
    assert set(job.result_details["processed_document_ids"]) == {
        str(document_id) for document_id in document_ids
    }
    assert redis_client.exists(connector_lock_key(connector.id)) == 0
