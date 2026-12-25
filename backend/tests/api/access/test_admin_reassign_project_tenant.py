"""System-admin project -> tenant moves (service, run lifecycle, endpoints)."""

from __future__ import annotations

import uuid

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlmodel import Session

from backend.api.admin.platform import projects as projects_api
from backend.models.knowledge.entities import Entity
from backend.models.projects.projects import Project
from backend.models.projects.tenant_reassignment_runs import ProjectTenantReassignmentRun
from backend.models.tenants.tenants import Tenant
from backend.modules.projects.tenant_reassignment import (
    ProjectReassignmentError,
    _quoted,
    plan_project_reassignment,
    reassign_project_tenant,
)
from backend.modules.projects.tenant_reassignment_runs import (
    enqueue_tenant_reassignment_run,
    latest_tenant_reassignment_run,
    request_tenant_reassignment_cancellation,
)
from backend.modules.tenants.service import create_tenant
from backend.tests.support.owner_privileges import schema_owner


def _tenant(session: Session, slug: str) -> Tenant:
    t = create_tenant(session, name=f"Tenant {slug}", slug=slug)
    session.commit()
    return t


def _entity(session: Session, project: Project) -> Entity:
    e = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="thing",
        canonical_name="Widget",
    )
    session.add(e)
    session.commit()
    session.refresh(e)
    return e


def test_service_restamps_project_and_entities(db_session: Session, project: Project) -> None:
    target = _tenant(db_session, "target")
    entity = _entity(db_session, project)
    assert project.tenant_id != target.id

    with schema_owner(db_session):
        counts = reassign_project_tenant(
            db_session, project_id=project.id, target_tenant_id=target.id
        )
    db_session.commit()

    db_session.refresh(project)
    db_session.refresh(entity)
    assert project.tenant_id == target.id
    assert entity.tenant_id == target.id  # entity data followed the project
    assert counts.get("entities") == 1


def test_service_noop_same_tenant(db_session: Session, project: Project) -> None:
    assert (
        reassign_project_tenant(
            db_session, project_id=project.id, target_tenant_id=project.tenant_id
        )
        == {}
    )


def test_service_rejects_missing_tenant(db_session: Session, project: Project) -> None:
    with pytest.raises(ProjectReassignmentError):
        reassign_project_tenant(db_session, project_id=project.id, target_tenant_id=uuid.uuid4())


def test_plan_skips_entity_child_tables_when_the_project_has_no_entities(
    db_session: Session, project: Project
) -> None:
    """The expensive half of a move is the entity-child pass.

    Those tables are keyed by ``entity_id``, so a project with no entities
    cannot own a row in any of them, and scanning them is pure waste.
    """

    empty_plan = plan_project_reassignment(db_session, project.id)
    assert empty_plan, "project-scoped tables are always re-stamped"
    assert all(not is_child for _table, is_child in empty_plan)

    _entity(db_session, project)
    populated_plan = plan_project_reassignment(db_session, project.id)
    assert any(is_child for _table, is_child in populated_plan)
    assert len(populated_plan) > len(empty_plan)


def test_plan_excludes_views_over_project_scoped_tables(
    db_session: Session, project: Project
) -> None:
    """A view is not a table a move can re-stamp.

    The ontology ships views carrying ``project_id`` and ``tenant_id``. A move
    that reached one died on "cannot update view", after sequentially scanning
    every table ahead of it. A view owns no rows; its base tables are already
    in the plan.
    """

    with schema_owner(db_session):
        db_session.execute(
            text(
                "CREATE OR REPLACE VIEW project_move_view_probe AS "
                "SELECT id, project_id, tenant_id FROM entities "
                "UNION ALL SELECT id, project_id, tenant_id FROM entities"
            )
        )
    db_session.commit()
    try:
        plan = plan_project_reassignment(db_session, project.id)
        assert "entities" in {table for table, _child in plan}
        assert "project_move_view_probe" not in {table for table, _child in plan}
    finally:
        with schema_owner(db_session):
            db_session.execute(text("DROP VIEW project_move_view_probe"))
        db_session.commit()


def test_service_reports_every_table_and_rolls_back_when_progress_raises(
    db_session: Session, project: Project
) -> None:
    """Cancellation is whatever the progress callback raises.

    The move is one transaction, so refusing to continue has to leave the
    project exactly where it was rather than half re-stamped.
    """

    target = _tenant(db_session, "aborted")
    entity = _entity(db_session, project)
    original_tenant_id = project.tenant_id
    seen: list[str] = []

    class Stop(Exception):
        pass

    def progress(table: str, done: int, total: int) -> None:
        seen.append(table)
        assert total > done
        if len(seen) == 2:
            raise Stop()

    with pytest.raises(Stop), schema_owner(db_session):
        reassign_project_tenant(
            db_session,
            project_id=project.id,
            target_tenant_id=target.id,
            progress=progress,
        )
    db_session.rollback()

    db_session.refresh(project)
    db_session.refresh(entity)
    assert len(seen) == 2
    assert project.tenant_id == original_tenant_id
    assert entity.tenant_id == original_tenant_id


def test_enqueue_is_idempotent_per_project(db_session: Session, project: Project) -> None:
    """A second request returns the live run instead of queueing a rival.

    Two moves of one project only serialize on each other's row locks, which
    is what made a retry look like a frozen application.
    """

    target = _tenant(db_session, "dedupe")
    first, first_created = enqueue_tenant_reassignment_run(
        db_session, project_id=project.id, target_tenant_id=target.id, actor_id=None
    )
    db_session.commit()
    second, second_created = enqueue_tenant_reassignment_run(
        db_session, project_id=project.id, target_tenant_id=target.id, actor_id=None
    )
    db_session.commit()

    assert first_created and not second_created
    assert first.id == second.id
    assert db_session.query(ProjectTenantReassignmentRun).count() == 1


def test_enqueue_rejects_a_move_to_the_projects_own_tenant(
    db_session: Session, project: Project
) -> None:
    with pytest.raises(ProjectReassignmentError):
        enqueue_tenant_reassignment_run(
            db_session,
            project_id=project.id,
            target_tenant_id=project.tenant_id,
            actor_id=None,
        )


def test_cancelling_a_queued_move_terminalizes_it(db_session: Session, project: Project) -> None:
    target = _tenant(db_session, "cancelled")
    run, _created = enqueue_tenant_reassignment_run(
        db_session, project_id=project.id, target_tenant_id=target.id, actor_id=None
    )
    db_session.commit()

    request_tenant_reassignment_cancellation(db_session, run=run, actor_id=None)
    db_session.commit()

    db_session.refresh(run)
    assert run.status == "cancelled"
    assert run.cancel_requested_at is not None
    db_session.refresh(project)
    assert project.tenant_id != target.id


def test_endpoint_queues_a_move_and_dispatches_it_once(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    target = _tenant(db_session, "api-target")
    dispatched: list[str] = []
    monkeypatch.setattr(projects_api, "enqueue_project_tenant_reassignment_run", dispatched.append)

    r = admin_client.put(
        f"/api/admin/projects/{project.id}/tenant", json={"tenant_id": str(target.id)}
    )
    assert r.status_code == 202, r.text
    body = r.json()
    assert body["status"] == "queued"
    assert body["target_tenant_id"] == str(target.id)
    assert dispatched == [body["id"]]

    # The project has not moved yet: that is the worker's job.
    db_session.refresh(project)
    assert project.tenant_id != target.id

    again = admin_client.put(
        f"/api/admin/projects/{project.id}/tenant", json={"tenant_id": str(target.id)}
    )
    assert again.status_code == 202, again.text
    assert again.json()["id"] == body["id"]
    assert len(dispatched) == 1, "a queued move is not offered to the worker twice"


def test_endpoint_reports_and_cancels_the_live_move(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    target = _tenant(db_session, "api-cancel")
    monkeypatch.setattr(
        projects_api, "enqueue_project_tenant_reassignment_run", lambda _run_id: None
    )
    queued = admin_client.put(
        f"/api/admin/projects/{project.id}/tenant", json={"tenant_id": str(target.id)}
    ).json()

    status = admin_client.get(f"/api/admin/projects/{project.id}/tenant-move")
    assert status.status_code == 200, status.text
    assert status.json()["id"] == queued["id"]

    cancelled = admin_client.post(f"/api/admin/projects/{project.id}/tenant-move/cancel")
    assert cancelled.status_code == 200, cancelled.text
    assert cancelled.json()["status"] == "cancelled"
    db_session.refresh(project)
    assert project.tenant_id != target.id


def test_endpoint_reports_no_move_for_an_untouched_project(
    admin_client: TestClient, project: Project
) -> None:
    r = admin_client.get(f"/api/admin/projects/{project.id}/tenant-move")
    assert r.status_code == 200, r.text
    assert r.json() is None


def test_endpoint_unknown_project_404(admin_client: TestClient, db_session: Session) -> None:
    target = _tenant(db_session, "orphan")
    r = admin_client.put(
        f"/api/admin/projects/{uuid.uuid4()}/tenant", json={"tenant_id": str(target.id)}
    )
    assert r.status_code == 404


def test_endpoint_requires_system_admin(
    user_client: TestClient, db_session: Session, project: Project
) -> None:
    target = _tenant(db_session, "forbidden")
    assert (
        user_client.put(
            f"/api/admin/projects/{project.id}/tenant",
            json={"tenant_id": str(target.id)},
        ).status_code
        == 403
    )
    assert user_client.get(f"/api/admin/projects/{project.id}/tenant-move").status_code == 403
    assert (
        user_client.post(f"/api/admin/projects/{project.id}/tenant-move/cancel").status_code == 403
    )


def test_latest_run_is_the_one_readers_are_shown(db_session: Session, project: Project) -> None:
    target = _tenant(db_session, "latest")
    assert latest_tenant_reassignment_run(db_session, project_id=project.id) is None
    run, _created = enqueue_tenant_reassignment_run(
        db_session, project_id=project.id, target_tenant_id=target.id, actor_id=None
    )
    db_session.commit()
    found = latest_tenant_reassignment_run(db_session, project_id=project.id)
    assert found is not None and found.id == run.id


def test_a_table_name_that_could_break_the_statement_is_refused() -> None:
    """Catalog provenance is not the quoting.

    Table names are interpolated into the UPDATE text. They come from the
    catalog rather than from a request, but a name carrying a double quote
    would close the identifier the statement builds around it, so the shape is
    checked rather than assumed.
    """

    assert _quoted("entity_property_values") == '"entity_property_values"'
    for hostile in ('bad"name', "bad name", "Bad_Name", "bad;name", "1bad"):
        with pytest.raises(ProjectReassignmentError):
            _quoted(hostile)
