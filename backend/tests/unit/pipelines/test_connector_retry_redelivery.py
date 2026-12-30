"""Claimed connector retry redelivery and scheduler recovery tests."""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone
from typing import Any

import pytest
from sqlmodel import Session

import backend.workers.scheduler as scheduler
from backend.models.access.users import User
from backend.models.connectors.configs import ConnectorConfig
from backend.models.connectors.ingestion_jobs import IngestionJob
from backend.models.projects.projects import Project

pytestmark = pytest.mark.integration


def test_scheduler_redrives_dead_lettered_claimed_retry(
    monkeypatch: pytest.MonkeyPatch,
    db_session: Session,
    connector: ConnectorConfig,
    project: Project,
    admin_user: User,
) -> None:
    import backend.workers.ingest as ingest

    old_retry_token = str(uuid.uuid4())
    job = IngestionJob(
        tenant_id=connector.tenant_id,
        project_id=project.id,
        started_by=admin_user.id,
        job_type="connector_sync",
        connector_id=connector.id,
        status="running",
        result_details={
            "phase": "running",
            "transient_retry_token": old_retry_token,
            "transient_retry_claimed_at": datetime.now(timezone.utc).isoformat(),
        },
    )
    db_session.add(job)
    db_session.commit()
    db_session.refresh(job)

    dispatched: list[dict[str, Any]] = []
    monkeypatch.setattr(
        scheduler,
        "connector_sync_dispatch_is_dead_lettered",
        lambda job_id, connector_id, *, retry_token: (
            job_id == job.id
            and connector_id == connector.id
            and retry_token == old_retry_token
        ),
    )
    monkeypatch.setattr(scheduler, "dispatch_lock_owner", lambda _connector_id: str(job.id))
    monkeypatch.setattr(scheduler, "bind_dispatch_lock_owner", lambda *_args: None)
    monkeypatch.setattr(
        ingest.process_connector_sync,
        "send_with_options",
        lambda **kwargs: dispatched.append(kwargs),
    )

    assert scheduler._tick_connector_retries_in_scope(db_session) == 1

    db_session.refresh(job)
    new_retry_token = job.result_details["transient_retry_token"]
    assert new_retry_token != old_retry_token
    assert job.result_details["phase"] == "retrying_transient_failure"
    assert dispatched[0]["kwargs"]["retry_token"] == new_retry_token


@pytest.mark.parametrize("stale", [False, True])
@pytest.mark.parametrize("lock_owner", ["missing", "job", "other"])
def test_scheduler_recovers_only_stale_claims_with_no_competing_lock_owner(
    monkeypatch: pytest.MonkeyPatch,
    db_session: Session,
    connector: ConnectorConfig,
    project: Project,
    admin_user: User,
    stale: bool,
    lock_owner: str,
) -> None:
    import backend.workers.ingest as ingest

    claimed_at = datetime.now(timezone.utc) - timedelta(minutes=20 if stale else 0)
    job = IngestionJob(
        tenant_id=connector.tenant_id,
        project_id=project.id,
        started_by=admin_user.id,
        job_type="connector_sync",
        connector_id=connector.id,
        status="running",
        result_details={
            "phase": "running",
            "transient_retry_token": str(uuid.uuid4()),
            "transient_retry_claimed_at": claimed_at.isoformat(),
        },
        updated_at=claimed_at,
    )
    db_session.add(job)
    db_session.commit()
    db_session.refresh(job)

    acquired: list[uuid.UUID] = []
    dispatched: list[dict[str, Any]] = []
    competing_job_id = uuid.uuid4()

    def acquire(connector_id: uuid.UUID) -> bool:
        acquired.append(connector_id)
        return True

    def dispatch_owner(_connector_id: uuid.UUID) -> str | None:
        if lock_owner == "missing":
            return None
        return str(job.id if lock_owner == "job" else competing_job_id)

    monkeypatch.setattr(
        scheduler,
        "connector_sync_dispatch_is_dead_lettered",
        lambda *_args, **_kwargs: False,
    )
    monkeypatch.setattr(
        scheduler,
        "dispatch_lock_owner",
        dispatch_owner,
    )
    monkeypatch.setattr(
        scheduler,
        "acquire_dispatch_lock",
        acquire,
    )
    monkeypatch.setattr(scheduler, "bind_dispatch_lock_owner", lambda *_args: None)
    monkeypatch.setattr(
        ingest.process_connector_sync,
        "send_with_options",
        lambda **kwargs: dispatched.append(kwargs),
    )

    should_recover = stale and lock_owner != "other"
    assert scheduler._tick_connector_retries_in_scope(db_session) == int(should_recover)
    should_acquire = stale and lock_owner == "missing"
    assert acquired == ([connector.id] if should_acquire else [])
    assert len(dispatched) == int(should_recover)


def test_a_sync_whose_connector_was_removed_ends_instead_of_stopping_the_scheduler(
    db_session: Session, project: Project, admin_user: User
) -> None:
    old = datetime.now(timezone.utc) - timedelta(days=1)
    details: list[dict[str, Any] | None] = [
        None,
        {"phase": "retrying_transient_failure", "transient_retry_token": str(uuid.uuid4())},
        {"phase": "running", "transient_retry_token": str(uuid.uuid4())},
    ]
    jobs = [
        IngestionJob(
            tenant_id=project.tenant_id,
            project_id=project.id,
            started_by=admin_user.id,
            job_type="connector_sync",
            connector_id=None,
            status="running",
            result_details=detail,
            updated_at=old,
        )
        for detail in details
    ]
    db_session.add_all(jobs)
    db_session.commit()

    assert scheduler._tick_connector_retries_in_scope(db_session) == 0

    for job in jobs:
        db_session.refresh(job)
        assert job.status == "failed"
        assert "connection was removed" in (job.error_message or "")
        assert job.completed_at is not None
