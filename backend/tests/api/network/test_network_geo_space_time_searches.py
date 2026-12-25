from __future__ import annotations

from fastapi.testclient import TestClient
from sqlmodel import Session, col, select

from backend.models.knowledge.geo_space_time_searches import GeoSpaceTimeSearchRun
from backend.models.projects.members import ProjectMember
from backend.models.projects.projects import Project
from backend.modules.permissions.role_lookup import role_id_for_key


def test_project_viewer_can_reopen_a_collaborators_saved_search(
    user_client: TestClient,
    db_session: Session,
    project: Project,
    admin_user,
    normal_user,
) -> None:
    db_session.add(
        ProjectMember(
            project_id=project.id,
            user_id=normal_user.id,
            role_id=role_id_for_key(db_session, key="viewer", tenant_id=None),
        )
    )
    run = GeoSpaceTimeSearchRun(
        tenant_id=project.tenant_id,
        project_id=project.id,
        created_by=admin_user.id,
        request={
            "polygon": {"type": "Polygon", "coordinates": []},
            "start": "2026-08-12T00:00:00+00:00",
            "end": "2026-08-12T01:00:00+00:00",
            "granularity": "raw",
        },
        status="succeeded",
        progress={"stage": "complete", "completed": 0, "total": 0},
    )
    db_session.add(run)
    db_session.commit()
    db_session.refresh(run)

    response = user_client.get(f"/api/network/geo/space-time-search/{run.id}")

    assert response.status_code == 200, response.text
    assert response.json() == {
        "run_id": str(run.id),
        "status": "succeeded",
        "progress": {"stage": "complete", "completed": 0, "total": 0},
        "error": None,
        "results": [],
        "entity_ids": [],
        "count": 0,
        "searched": 0,
    }

    membership = db_session.exec(
        select(ProjectMember)
        .where(col(ProjectMember.project_id) == project.id)
        .where(col(ProjectMember.user_id) == normal_user.id)
    ).one()
    assert membership is not None
    membership.role_id = role_id_for_key(db_session, key="editor", tenant_id=project.tenant_id)
    db_session.add(membership)
    db_session.commit()
    refused_cancel = user_client.post(f"/api/network/geo/space-time-search/{run.id}/cancel")
    assert refused_cancel.status_code == 404, refused_cancel.text
