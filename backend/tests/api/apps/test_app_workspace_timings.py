from __future__ import annotations

import time

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session

from backend.models.access.users import User
from backend.models.projects.projects import Project
from backend.modules.app_workspaces.runtime_timing_report import HISTOGRAM_LEN
from backend.modules.app_workspaces.service import create_app_workspace
from backend.modules.permissions import add_member

pytestmark = pytest.mark.integration

_BASE = "/api/app-workspaces"
_ROUTE = "GET /ontology/entities/:id"


def _report(count: int = 3) -> dict:
    wall = [0] * HISTOGRAM_LEN
    wall[4] = count
    return {
        "reports": 1,
        "routes": {
            _ROUTE: {
                "count": count,
                "bytes": 900,
                "wall_ms": wall,
                "wall_max_ms": 70,
            }
        },
        "screens": {},
        "vitals": {},
    }


def _workspace(db_session: Session, project: Project):
    workspace = create_app_workspace(
        db_session,
        project_id=project.id,
        tenant_id=project.tenant_id,
        actor_id=None,
        name="Timed app",
    )
    db_session.commit()
    return workspace


def test_editor_reads_the_aggregates_a_visitor_reported(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
) -> None:
    workspace = _workspace(db_session, project)

    posted = admin_client.post(f"{_BASE}/{workspace.id}/timings", json=_report())
    assert posted.status_code == 202, posted.text
    assert posted.json() == {"stored": True}

    read = admin_client.get(f"{_BASE}/{workspace.id}/timings")
    assert read.status_code == 200, read.text
    routes = read.json()["timings"]["windows"]["last_24h"]["routes"]
    assert routes[0]["route"] == _ROUTE
    assert routes[0]["count"] == 3
    assert read.json()["timings"]["series"][0]["start"] <= time.time()


def test_a_malformed_report_is_refused(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
) -> None:
    workspace = _workspace(db_session, project)
    leaked = _report()
    leaked["routes"]["GET /ontology/entities/a0000105-0000-4000-9000-000000000105"] = leaked[
        "routes"
    ].pop(_ROUTE)
    assert admin_client.post(f"{_BASE}/{workspace.id}/timings", json=leaked).status_code == 422

    unknown = _report()
    unknown["routes"][_ROUTE]["user_id"] = "u-1"
    assert admin_client.post(f"{_BASE}/{workspace.id}/timings", json=unknown).status_code == 422


def test_viewer_can_report_but_cannot_read(
    user_client: TestClient,
    db_session: Session,
    normal_user: User,
    project: Project,
) -> None:
    add_member(
        db_session,
        project_id=project.id,
        user_id=normal_user.id,
        role="viewer",
        added_by=project.owner_id,
    )
    workspace = _workspace(db_session, project)

    assert user_client.post(f"{_BASE}/{workspace.id}/timings", json=_report()).status_code == 202
    assert user_client.get(f"{_BASE}/{workspace.id}/timings").status_code in {403, 404}


def test_a_user_of_another_project_can_neither_report_nor_read(
    user_client: TestClient,
    db_session: Session,
    normal_user: User,
    project: Project,
) -> None:
    other = Project(tenant_id=project.tenant_id, name="Other", owner_id=project.owner_id)
    db_session.add(other)
    db_session.flush()
    add_member(
        db_session,
        project_id=project.id,
        user_id=normal_user.id,
        role="editor",
        added_by=project.owner_id,
    )
    secret = _workspace(db_session, other)

    assert user_client.post(f"{_BASE}/{secret.id}/timings", json=_report()).status_code in {
        403,
        404,
    }
    assert user_client.get(f"{_BASE}/{secret.id}/timings").status_code in {403, 404}


def test_data_routes_answer_with_a_server_timing_header(admin_client: TestClient) -> None:
    response = admin_client.get("/api/network/search", params={"q": "x"})
    assert response.headers.get("server-timing", "").startswith("total;dur=")
