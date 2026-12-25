"""Connector worker lifecycle regression tests."""

from __future__ import annotations

from contextlib import contextmanager
from types import SimpleNamespace
from typing import Iterator

import pytest
from sqlmodel import Session

from backend.core.connectors.jobs.dispatch import (
    TRANSIENT_FAILURE_ESCALATION_THRESHOLD,
    connector_lock_key,
)
from backend.core.connectors.runtime import SyncResult
from backend.core.connectors.sources import ConnectorErrorKind
from backend.models.access.users import User
from backend.models.connectors.configs import ConnectorConfig
from backend.models.connectors.ingestion_jobs import IngestionJob
from backend.models.projects.projects import Project

pytestmark = pytest.mark.integration


def test_connector_worker_releases_lock_before_pipeline_advance(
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
            return [SimpleNamespace(name="contacts")]

        def finalize_sync(self, **_kwargs) -> dict:
            return {}

    class _FakeStreamReader:
        def __init__(self, **_kwargs) -> None:
            pass

        async def read_stream(self, _stream, _pipeline_ops_factory) -> SyncResult:
            return SyncResult(files_found=1, processed=1)

        def persist_pending_stream_states(self, _states) -> None:
            pass

    def _assert_lock_released_before_advance(**_kwargs) -> None:
        assert redis_client.exists(connector_lock_key(connector.id)) == 0

    monkeypatch.setattr("backend.core.connectors.jobs.dispatch.get_redis", lambda: redis_client)
    monkeypatch.setattr(ingest, "_get_session", _session_context)
    monkeypatch.setattr(ingest, "_get_pipeline", lambda: object())
    monkeypatch.setattr("backend.core.connectors.runtime.StreamReader", _FakeStreamReader)
    monkeypatch.setattr(
        "backend.core.connectors.sources.SourceRegistry.get",
        lambda _connector_type: _FakeSource,
    )
    monkeypatch.setattr(
        ingest,
        "_advance_pipeline_for_connector_job",
        _assert_lock_released_before_advance,
    )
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
    assert redis_client.exists(connector_lock_key(connector.id)) == 0


def test_connector_worker_skips_terminal_retry_message(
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
        status="failed",
        error_message="stale retry was already recovered",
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
        lambda _connector_type: pytest.fail("terminal retry message must not run source work"),
    )

    ingest.process_connector_sync.fn(
        job_id=str(job.id),
        connector_id=str(connector.id),
    )

    db_session.refresh(job)
    assert job.status == "failed"
    assert redis_client.exists(connector_lock_key(connector.id)) == 0


def test_connector_worker_applies_runtime_config_overrides_to_snapshot(
    monkeypatch: pytest.MonkeyPatch,
    db_session: Session,
    redis_client,
    connector: ConnectorConfig,
    project: Project,
    admin_user: User,
) -> None:
    import backend.workers.ingest as ingest

    connector.config_json = {
        "query": "base query",
        "create_tables": False,
        "ingest": {"documents": "extract"},
    }
    db_session.add(connector)
    job = IngestionJob(
        project_id=project.id,
        started_by=admin_user.id,
        job_type="connector_sync",
        connector_id=connector.id,
        result_details={
            "connector_config_overrides": {
                "query": "runtime query",
                "create_tables": True,
            },
        },
    )
    db_session.add(job)
    db_session.commit()
    db_session.refresh(job)

    redis_client.set(connector_lock_key(connector.id), "1", ex=14400)
    captured: dict[str, dict] = {}

    @contextmanager
    def _session_context() -> Iterator[Session]:
        yield db_session

    class _FakeSource:
        def __init__(self, **kwargs) -> None:
            captured["source_config"] = dict(kwargs["config"])

        def bind_runtime(self, **_kwargs) -> None:
            pass

        def streams(self) -> list[SimpleNamespace]:
            return [SimpleNamespace(name="openalex_works")]

        def finalize_sync(self, **kwargs) -> dict:
            captured["finalize_config"] = dict(kwargs["connector"].config_json)
            return {}

    class _FakeStreamReader:
        def __init__(self, **kwargs) -> None:
            captured["reader_config"] = dict(kwargs["connector"].config_json)

        async def read_stream(self, _stream, _pipeline_ops_factory) -> SyncResult:
            return SyncResult(files_found=1, processed=1)

        def persist_pending_stream_states(self, _states) -> None:
            pass

    monkeypatch.setattr("backend.core.connectors.jobs.dispatch.get_redis", lambda: redis_client)
    monkeypatch.setattr(ingest, "_get_session", _session_context)
    monkeypatch.setattr(ingest, "_get_pipeline", lambda: object())
    monkeypatch.setattr("backend.core.connectors.runtime.StreamReader", _FakeStreamReader)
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

    assert captured["source_config"]["query"] == "runtime query"
    assert captured["reader_config"]["query"] == "runtime query"
    assert captured["finalize_config"]["query"] == "runtime query"
    assert captured["source_config"]["create_tables"] is True
    assert captured["reader_config"]["create_tables"] is True
    assert captured["finalize_config"]["create_tables"] is True


@pytest.mark.parametrize(
    ("prior_failures", "expected_status"),
    [
        (0, "active"),
        # Only syncs that keep failing every item stop the connection.
        (TRANSIENT_FAILURE_ESCALATION_THRESHOLD - 1, "error"),
    ],
)
def test_connector_worker_records_all_stream_errors_on_connector(
    monkeypatch: pytest.MonkeyPatch,
    db_session: Session,
    redis_client,
    connector: ConnectorConfig,
    project: Project,
    admin_user: User,
    prior_failures: int,
    expected_status: str,
) -> None:
    import backend.workers.ingest as ingest

    connector.consecutive_failures = prior_failures
    db_session.add(connector)
    job = IngestionJob(
        project_id=project.id,
        started_by=admin_user.id,
        job_type="connector_sync",
        connector_id=connector.id,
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
            return [SimpleNamespace(name="Semaglutide")]

        def finalize_sync(self, **_kwargs) -> dict:
            return {}

    class _FailingStreamReader:
        def __init__(self, **_kwargs) -> None:
            pass

        async def read_stream(self, _stream, _pipeline_ops_factory) -> SyncResult:
            return SyncResult(
                files_found=1,
                failed=1,
                errors=[
                    ("Semaglutide: Reddit returned HTTP 403 for /r/Semaglutide; skipping subreddit")
                ],
            )

        def persist_pending_stream_states(self, _states) -> None:
            pass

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
    assert job.total_files == 1
    assert job.failed_files == 1
    assert "HTTP 403" in (job.error_message or "")
    assert updated_connector.status == expected_status
    assert updated_connector.last_error_kind == ConnectorErrorKind.PERMISSION_DRIFT.value
    assert updated_connector.consecutive_failures == prior_failures + 1
    assert redis_client.exists(connector_lock_key(connector.id)) == 0


def test_connector_worker_skips_cancelled_job_and_releases_lock(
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
        status="cancelled",
    )
    db_session.add(job)
    db_session.commit()
    db_session.refresh(job)

    redis_client.set(connector_lock_key(connector.id), "1", ex=14400)

    @contextmanager
    def _session_context() -> Iterator[Session]:
        yield db_session

    monkeypatch.setattr("backend.core.connectors.jobs.dispatch.get_redis", lambda: redis_client)
    monkeypatch.setattr(ingest, "_get_session", _session_context)

    ingest.process_connector_sync.fn(
        job_id=str(job.id),
        connector_id=str(connector.id),
    )

    db_session.refresh(job)
    assert job.status == "cancelled"
    assert job.started_at is None
    assert redis_client.exists(connector_lock_key(connector.id)) == 0
