"""Admin API coverage for the projection-run history retention purge."""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from datetime import datetime, timedelta, timezone

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlmodel import Session, col, select

from backend.api.admin_ontology.projection_runs.router import router as projection_runs_router
from backend.api.auth import get_current_user
from backend.api.deps import set_session_factory
from backend.core.auth.base import AuthUser
from backend.models.audit.logs import AuditLog
from backend.models.knowledge.ontology_projections import OntologyProjectionRun
from backend.models.projects.projects import Project

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("async_redis")]

PURGE_HISTORY_URL = "/api/admin/ontology/projection-runs/purge-history"


def _client_for(session_factory, user, *, is_admin: bool) -> TestClient:
    set_session_factory(session_factory)
    app = FastAPI()
    app.include_router(projection_runs_router, prefix="/api")
    app.dependency_overrides[get_current_user] = lambda: AuthUser(
        user_id=str(user.id),
        email=user.email,
        display_name=user.display_name,
        is_admin=is_admin,
        tenant_id=user.tenant_id,
    )
    return TestClient(app)


@pytest.fixture
def projection_client(session_factory, admin_user) -> Iterator[TestClient]:
    with _client_for(session_factory, admin_user, is_admin=True) as client:
        yield client


@pytest.fixture
def non_admin_client(session_factory, normal_user) -> Iterator[TestClient]:
    with _client_for(session_factory, normal_user, is_admin=False) as client:
        yield client


def _seed_run(
    db_session: Session,
    project: Project,
    *,
    status: str = "completed",
    started_at: datetime,
    completed_at: datetime | None = None,
    source_asset_id: uuid.UUID,
    projector_id: str = "single_pass_extraction",
) -> OntologyProjectionRun:
    run = OntologyProjectionRun(
        tenant_id=project.tenant_id,
        project_id=project.id,
        source_asset_kind="document",
        source_asset_id=source_asset_id,
        projector_id=projector_id,
        write_scope=f"{projector_id}:scope",
        status=status,
        started_at=started_at,
        completed_at=completed_at,
    )
    db_session.add(run)
    db_session.commit()
    db_session.refresh(run)
    return run


def _run_ids(db_session: Session) -> set[uuid.UUID]:
    return {row.id for row in db_session.exec(select(OntologyProjectionRun)).all()}


def test_purge_history_requires_admin(
    non_admin_client: TestClient, project: Project
) -> None:
    response = non_admin_client.post(
        PURGE_HISTORY_URL,
        json={"project_id": str(project.id), "older_than_days": 30},
    )

    assert response.status_code == 403


def test_purge_history_requires_exactly_one_cutoff(
    projection_client: TestClient, project: Project
) -> None:
    neither = projection_client.post(
        PURGE_HISTORY_URL, json={"project_id": str(project.id)}
    )
    both = projection_client.post(
        PURGE_HISTORY_URL,
        json={
            "project_id": str(project.id),
            "older_than_days": 30,
            "before": datetime.now(timezone.utc).isoformat(),
        },
    )

    assert neither.status_code == 422
    assert both.status_code == 422


def test_purge_history_rejects_unknown_statuses(
    projection_client: TestClient, project: Project
) -> None:
    response = projection_client.post(
        PURGE_HISTORY_URL,
        json={
            "project_id": str(project.id),
            "older_than_days": 30,
            "statuses": ["exploded"],
        },
    )

    assert response.status_code == 422
    assert "exploded" in response.json()["detail"]


def test_purge_history_dry_run_count_matches_actual_delete(
    projection_client: TestClient, db_session: Session, project: Project
) -> None:
    old = datetime.now(timezone.utc) - timedelta(days=120)
    asset = uuid.uuid4()
    deletable = _seed_run(
        db_session, project, started_at=old, completed_at=old, source_asset_id=asset
    )
    newest_same_asset = _seed_run(
        db_session,
        project,
        started_at=old + timedelta(hours=1),
        completed_at=old + timedelta(hours=1),
        source_asset_id=asset,
    )
    only_run_other_asset = _seed_run(
        db_session, project, started_at=old, completed_at=old, source_asset_id=uuid.uuid4()
    )

    dry = projection_client.post(
        PURGE_HISTORY_URL,
        json={"project_id": str(project.id), "older_than_days": 30, "dry_run": True},
    )

    assert dry.status_code == 200, dry.text
    assert dry.json()["deleted"] == 1
    assert dry.json()["cutoff"] is not None
    assert _run_ids(db_session) == {deletable.id, newest_same_asset.id, only_run_other_asset.id}

    actual = projection_client.post(
        PURGE_HISTORY_URL,
        json={"project_id": str(project.id), "older_than_days": 30},
    )

    assert actual.status_code == 200, actual.text
    assert actual.json()["deleted"] == dry.json()["deleted"]
    # GUARD: the newest run per source asset survives even when aged out.
    assert _run_ids(db_session) == {newest_same_asset.id, only_run_other_asset.id}


def test_purge_history_statuses_filter_and_before_cutoff(
    projection_client: TestClient, db_session: Session, project: Project
) -> None:
    old = datetime.now(timezone.utc) - timedelta(days=120)
    asset = uuid.uuid4()
    old_failed = _seed_run(
        db_session,
        project,
        status="failed",
        started_at=old,
        completed_at=old,
        source_asset_id=asset,
    )
    old_completed = _seed_run(
        db_session,
        project,
        started_at=old + timedelta(hours=1),
        completed_at=old + timedelta(hours=1),
        source_asset_id=asset,
    )
    newest = _seed_run(
        db_session,
        project,
        started_at=old + timedelta(hours=2),
        completed_at=old + timedelta(hours=2),
        source_asset_id=asset,
    )
    # Snapshot ids: the bulk DELETE detaches purged ORM instances.
    old_failed_id = old_failed.id
    survivor_ids = {old_completed.id, newest.id}

    response = projection_client.post(
        PURGE_HISTORY_URL,
        json={
            "project_id": str(project.id),
            "before": datetime.now(timezone.utc).isoformat(),
            "statuses": ["failed"],
        },
    )

    assert response.status_code == 200, response.text
    assert response.json()["deleted"] == 1
    remaining = _run_ids(db_session)
    assert old_failed_id not in remaining
    assert remaining == survivor_ids


def test_purge_history_scopes_to_project_and_records_audit_event(
    projection_client: TestClient,
    db_session: Session,
    project: Project,
    admin_user,
) -> None:
    old = datetime.now(timezone.utc) - timedelta(days=120)
    other_project = Project(
        id=uuid.uuid4(),
        tenant_id=project.tenant_id,
        name="Other Retention Project",
        owner_id=admin_user.id,
    )
    db_session.add(other_project)
    db_session.commit()
    asset = uuid.uuid4()
    _seed_run(db_session, project, started_at=old, completed_at=old, source_asset_id=asset)
    _seed_run(
        db_session,
        project,
        started_at=old + timedelta(hours=1),
        completed_at=old + timedelta(hours=1),
        source_asset_id=asset,
    )
    other_asset = uuid.uuid4()
    other_old = _seed_run(
        db_session,
        other_project,
        started_at=old,
        completed_at=old,
        source_asset_id=other_asset,
    )
    other_older = _seed_run(
        db_session,
        other_project,
        started_at=old - timedelta(hours=1),
        completed_at=old - timedelta(hours=1),
        source_asset_id=other_asset,
    )

    response = projection_client.post(
        PURGE_HISTORY_URL,
        json={"project_id": str(project.id), "older_than_days": 30},
    )

    assert response.status_code == 200, response.text
    assert response.json()["deleted"] == 1
    # The other project's runs are untouched (even its deletable-aged one).
    remaining = _run_ids(db_session)
    assert other_old.id in remaining
    assert other_older.id in remaining

    events = db_session.exec(
        select(AuditLog).where(
            col(AuditLog.event_type) == "admin.ontology_projection_run.purge_history"
        )
    ).all()
    assert len(events) == 1
    assert events[0].outcome == "success"
    assert events[0].details["deleted"] == 1
    assert events[0].details["project_id"] == str(project.id)
