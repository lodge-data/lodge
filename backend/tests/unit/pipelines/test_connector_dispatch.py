"""Connector dispatch enqueue and lock regression tests."""

from __future__ import annotations

import uuid

import pytest
from sqlmodel import Session, select

from backend.core.connectors.jobs.dispatch import (
    ConnectorSyncOutsidePipelineError,
    connector_dead_letter_messages_key,
    connector_lock_key,
    connector_sync_dispatch_is_dead_lettered,
    dispatch_connector_sync,
    dispatch_lock_owner,
    recover_stale_dispatch_lock,
    release_dispatch_lock,
)
from backend.models.access.users import User
from backend.models.connectors.configs import ConnectorConfig
from backend.models.connectors.ingestion_jobs import IngestionJob
from backend.models.projects.projects import Project

pytestmark = pytest.mark.integration


def _pipeline_step() -> dict[str, str]:
    return {
        "source": "managed_pipeline",
        "pipeline_run_id": str(uuid.uuid4()),
        "pipeline_node_key": "sync_source",
    }


@pytest.mark.parametrize(
    "context",
    [
        None,
        {},
        {"webhook_event_ids": ["a" * 64]},
        {"source": "manual"},
        {"source": "managed_pipeline", "pipeline_node_key": "sync_source"},
        {"source": "managed_pipeline", "pipeline_run_id": "not-a-run", "pipeline_node_key": "s"},
        {"source": "managed_pipeline", "pipeline_run_id": str(uuid.uuid4())},
    ],
)
def test_dispatch_refuses_a_sync_outside_a_pipeline_run(
    monkeypatch: pytest.MonkeyPatch,
    db_session: Session,
    connector: ConnectorConfig,
    admin_user: User,
    context: dict | None,
) -> None:
    import backend.workers.ingest as ingest

    sent: list[dict[str, str]] = []
    monkeypatch.setattr(ingest.process_connector_sync, "send", lambda **kw: sent.append(kw))

    with pytest.raises(ConnectorSyncOutsidePipelineError, match="pipeline"):
        dispatch_connector_sync(
            db_session, connector, started_by=admin_user.id, dispatch_context=context
        )

    assert sent == []
    assert db_session.exec(select(IngestionJob)).all() == []


def test_connector_sync_uses_dedicated_queue() -> None:
    import backend.workers.ingest as ingest

    assert ingest.process_connector_sync.queue_name == "connectors"


def test_dispatch_connector_sync_stamps_connector_tenant(
    monkeypatch: pytest.MonkeyPatch,
    db_session: Session,
    connector: ConnectorConfig,
    project: Project,
    admin_user: User,
) -> None:
    tenant_id = uuid.uuid4()
    project.tenant_id = tenant_id
    connector.tenant_id = tenant_id
    db_session.add(project)
    db_session.add(connector)
    db_session.commit()
    db_session.refresh(connector)

    import backend.workers.ingest as ingest

    sent_messages: list[dict[str, str]] = []
    monkeypatch.setattr(
        ingest.process_connector_sync,
        "send",
        lambda **kwargs: sent_messages.append(kwargs),
    )

    job_id = dispatch_connector_sync(
        db_session,
        connector,
        started_by=admin_user.id,
        dispatch_context=_pipeline_step(),
    )

    job = db_session.get(IngestionJob, job_id)
    assert job is not None
    assert job.tenant_id == tenant_id
    # The run and step that own the sync are recorded as columns.
    assert job.pipeline_run_id is not None
    assert job.pipeline_node_key == "sync_source"
    assert sent_messages == [
        {
            "job_id": str(job_id),
            "connector_id": str(connector.id),
            "project_branch_id": None,
        }
    ]


def test_dispatch_connector_sync_binds_existing_lock_owner(
    monkeypatch: pytest.MonkeyPatch,
    db_session: Session,
    redis_client,
    connector: ConnectorConfig,
    admin_user: User,
) -> None:
    import backend.workers.ingest as ingest

    sent_messages: list[dict[str, str]] = []
    monkeypatch.setattr(
        ingest.process_connector_sync,
        "send",
        lambda **kwargs: sent_messages.append(kwargs),
    )
    monkeypatch.setattr("backend.core.connectors.jobs.dispatch.get_redis", lambda: redis_client)
    redis_client.set(connector_lock_key(connector.id), "1", ex=14400)

    job_id = dispatch_connector_sync(
        db_session, connector, started_by=admin_user.id, dispatch_context=_pipeline_step()
    )

    assert sent_messages == [
        {
            "job_id": str(job_id),
            "connector_id": str(connector.id),
            "project_branch_id": None,
        }
    ]
    assert redis_client.get(connector_lock_key(connector.id)).decode("utf-8") == str(job_id)


def test_dispatch_connector_sync_defaults_started_by_to_project_owner(
    monkeypatch: pytest.MonkeyPatch,
    db_session: Session,
    connector: ConnectorConfig,
    project: Project,
) -> None:
    import backend.workers.ingest as ingest

    sent_messages: list[dict[str, str]] = []
    monkeypatch.setattr(
        ingest.process_connector_sync,
        "send",
        lambda **kwargs: sent_messages.append(kwargs),
    )

    job_id = dispatch_connector_sync(db_session, connector, dispatch_context=_pipeline_step())

    job = db_session.get(IngestionJob, job_id)
    assert job is not None
    assert job.started_by == project.owner_id
    assert sent_messages == [
        {
            "job_id": str(job_id),
            "connector_id": str(connector.id),
            "project_branch_id": None,
        }
    ]


def test_owner_scoped_dispatch_lock_release_preserves_newer_lock(
    monkeypatch: pytest.MonkeyPatch,
    redis_client,
    connector: ConnectorConfig,
) -> None:
    old_job_id = uuid.uuid4()
    new_job_id = uuid.uuid4()
    monkeypatch.setattr("backend.core.connectors.jobs.dispatch.get_redis", lambda: redis_client)
    redis_client.set(connector_lock_key(connector.id), str(new_job_id), ex=14400)

    release_dispatch_lock(connector.id, owner_job_id=old_job_id)

    assert redis_client.get(connector_lock_key(connector.id)).decode("utf-8") == str(new_job_id)
    release_dispatch_lock(connector.id, owner_job_id=new_job_id)
    assert redis_client.exists(connector_lock_key(connector.id)) == 0


def test_dispatch_lock_owner_reads_bound_job_id(
    monkeypatch: pytest.MonkeyPatch,
    redis_client,
    connector: ConnectorConfig,
) -> None:
    job_id = uuid.uuid4()
    monkeypatch.setattr("backend.core.connectors.jobs.dispatch.get_redis", lambda: redis_client)
    redis_client.set(connector_lock_key(connector.id), str(job_id), ex=14400)

    assert dispatch_lock_owner(connector.id) == str(job_id)


def test_connector_sync_dispatch_is_dead_lettered_requires_exact_job_and_connector(
    monkeypatch: pytest.MonkeyPatch,
    redis_client,
) -> None:
    job_id = uuid.uuid4()
    connector_id = uuid.uuid4()
    monkeypatch.setattr("backend.core.connectors.jobs.dispatch.get_redis", lambda: redis_client)
    redis_client.hset(
        connector_dead_letter_messages_key(),
        "redis-message-id",
        (
            '{"queue_name":"connectors","actor_name":"process_connector_sync",'
            f'"args":[],"kwargs":{{"job_id":"{job_id}",'
            f'"connector_id":"{connector_id}"}}}}'
        ),
    )

    assert connector_sync_dispatch_is_dead_lettered(job_id, connector_id) is True
    assert connector_sync_dispatch_is_dead_lettered(uuid.uuid4(), connector_id) is False
    assert connector_sync_dispatch_is_dead_lettered(job_id, uuid.uuid4()) is False


def test_connector_sync_dispatch_dead_letter_matches_positional_retry_token(
    monkeypatch: pytest.MonkeyPatch,
    redis_client,
) -> None:
    job_id = uuid.uuid4()
    connector_id = uuid.uuid4()
    retry_token = str(uuid.uuid4())
    monkeypatch.setattr("backend.core.connectors.jobs.dispatch.get_redis", lambda: redis_client)
    redis_client.hset(
        connector_dead_letter_messages_key(),
        "retry-message-id",
        (
            '{"queue_name":"connectors","actor_name":"process_connector_sync",'
            f'"args":["{job_id}","{connector_id}",null,"{retry_token}"],"kwargs":{{}}}}'
        ),
    )

    assert (
        connector_sync_dispatch_is_dead_lettered(
            job_id,
            connector_id,
            retry_token=retry_token,
        )
        is True
    )
    assert (
        connector_sync_dispatch_is_dead_lettered(
            job_id,
            connector_id,
            retry_token=str(uuid.uuid4()),
        )
        is False
    )


def test_connector_sync_dispatch_is_dead_lettered_ignores_malformed_messages(
    monkeypatch: pytest.MonkeyPatch,
    redis_client,
) -> None:
    monkeypatch.setattr("backend.core.connectors.jobs.dispatch.get_redis", lambda: redis_client)
    redis_client.hset(connector_dead_letter_messages_key(), "malformed", "not-json")

    assert connector_sync_dispatch_is_dead_lettered(uuid.uuid4(), uuid.uuid4()) is False


def test_recover_stale_dispatch_lock_releases_terminal_job_owner(
    monkeypatch: pytest.MonkeyPatch,
    db_session: Session,
    redis_client,
    connector: ConnectorConfig,
    project: Project,
    admin_user: User,
) -> None:
    job = IngestionJob(
        project_id=project.id,
        started_by=admin_user.id,
        job_type="connector_sync",
        connector_id=connector.id,
        status="complete",
    )
    db_session.add(job)
    db_session.commit()
    db_session.refresh(job)
    monkeypatch.setattr("backend.core.connectors.jobs.dispatch.get_redis", lambda: redis_client)
    redis_client.set(connector_lock_key(connector.id), str(job.id), ex=14400)

    assert recover_stale_dispatch_lock(db_session, connector.id) is True
    assert redis_client.exists(connector_lock_key(connector.id)) == 0


def test_recover_stale_dispatch_lock_preserves_running_job_owner(
    monkeypatch: pytest.MonkeyPatch,
    db_session: Session,
    redis_client,
    connector: ConnectorConfig,
    project: Project,
    admin_user: User,
) -> None:
    job = IngestionJob(
        project_id=project.id,
        started_by=admin_user.id,
        job_type="connector_sync",
        connector_id=connector.id,
        status="running",
    )
    db_session.add(job)
    db_session.commit()
    db_session.refresh(job)
    monkeypatch.setattr("backend.core.connectors.jobs.dispatch.get_redis", lambda: redis_client)
    redis_client.set(connector_lock_key(connector.id), str(job.id), ex=14400)

    assert recover_stale_dispatch_lock(db_session, connector.id) is False
    assert redis_client.get(connector_lock_key(connector.id)).decode("utf-8") == str(job.id)


def test_a_reprocess_dispatch_is_recorded_for_the_sync_worker(
    monkeypatch: pytest.MonkeyPatch,
    db_session: Session,
    connector: ConnectorConfig,
    admin_user: User,
) -> None:
    import backend.workers.ingest as ingest

    monkeypatch.setattr(ingest.process_connector_sync, "send", lambda **_kwargs: None)

    plain = dispatch_connector_sync(
        db_session, connector, started_by=admin_user.id, dispatch_context=_pipeline_step()
    )
    forced = dispatch_connector_sync(
        db_session,
        connector,
        started_by=admin_user.id,
        reprocess=True,
        dispatch_context=_pipeline_step(),
    )

    assert "reprocess" not in (db_session.get(IngestionJob, plain).result_details or {})
    assert db_session.get(IngestionJob, forced).result_details["reprocess"] is True
