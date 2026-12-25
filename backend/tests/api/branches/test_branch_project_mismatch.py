"""A branch belongs to one project.

The branch header is rejected for any other project, and foreign reads use Main.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timezone

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session

from backend.core.middleware.project_branch_context import BRANCH_PROJECT_MISMATCH
from backend.core.ontology.branch_scope import current_project_branch_id, selected_branch_scope
from backend.core.ontology.owner_scope import owner_main_scope
from backend.models.project_branches import ProjectBranch
from backend.models.projects.projects import Project
from backend.tests.support.merged_entities import make_entities

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("async_redis")]


def _branch(session: Session, project: Project) -> ProjectBranch:
    branch = ProjectBranch(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name=f"b-{uuid.uuid4().hex[:8]}",
        clock_at=datetime.now(timezone.utc),
    )
    session.add(branch)
    session.commit()
    return branch


def _other_project(session: Session, base: Project) -> Project:
    other = Project(
        id=uuid.uuid4(),
        tenant_id=base.tenant_id,
        name="Other",
        description="",
        owner_id=base.owner_id,
    )
    session.add(other)
    session.commit()
    return other


def test_a_branch_of_another_project_is_rejected_on_a_query_parameter_route(
    admin_client: TestClient, db_session: Session, project: Project
) -> None:
    other = _other_project(db_session, project)
    branch = _branch(db_session, project)

    response = admin_client.get(
        "/api/ontology/entities/page",
        params={"project_id": str(other.id)},
        headers={"X-Lodge-Branch-Id": str(branch.id)},
    )

    assert response.status_code == 404
    assert response.json()["detail"] == BRANCH_PROJECT_MISMATCH
    assert "omit X-Lodge-Branch-Id" in response.json()["detail"]


def test_the_projects_own_branch_is_accepted_on_a_query_parameter_route(
    admin_client: TestClient, db_session: Session, project: Project
) -> None:
    branch = _branch(db_session, project)

    response = admin_client.get(
        "/api/ontology/entities/page",
        params={"project_id": str(project.id)},
        headers={"X-Lodge-Branch-Id": str(branch.id)},
    )

    assert response.status_code == 200, response.text


def test_the_path_routes_still_reject_a_branch_of_another_project(
    admin_client: TestClient, db_session: Session, project: Project
) -> None:
    other = _other_project(db_session, project)
    branch = _branch(db_session, project)

    response = admin_client.get(
        f"/api/projects/{other.id}/ontology/effective",
        headers={"X-Lodge-Branch-Id": str(branch.id)},
    )

    assert response.status_code == 404


def test_an_unknown_branch_and_a_foreign_branch_answer_alike(
    admin_client: TestClient, db_session: Session, project: Project
) -> None:
    other = _other_project(db_session, project)
    foreign = _branch(db_session, project)

    foreign_answer = admin_client.get(
        "/api/ontology/entities/page",
        params={"project_id": str(other.id)},
        headers={"X-Lodge-Branch-Id": str(foreign.id)},
    )
    unknown_answer = admin_client.get(
        "/api/ontology/entities/page",
        params={"project_id": str(other.id)},
        headers={"X-Lodge-Branch-Id": str(uuid.uuid4())},
    )

    # The branch id of another project must not reveal that it exists.
    assert foreign_answer.status_code == unknown_answer.status_code == 404


def test_a_route_without_a_project_parameter_keeps_the_branch(
    admin_client: TestClient, db_session: Session, project: Project
) -> None:
    other = _other_project(db_session, project)
    (entity,) = make_entities(db_session, other, 1)
    db_session.commit()
    branch = _branch(db_session, project)

    response = admin_client.get(
        f"/api/ontology/entities/{entity.id}",
        headers={"X-Lodge-Branch-Id": str(branch.id)},
    )

    assert response.status_code == 200, response.text
    assert response.json()["id"] == str(entity.id)


def test_owner_main_scope_reads_main_for_a_project_the_branch_does_not_belong_to(
    admin_client: TestClient, db_session: Session, project: Project
) -> None:
    other = _other_project(db_session, project)
    branch = _branch(db_session, project)

    with selected_branch_scope(branch.id):
        with owner_main_scope(other.id, db_session):
            assert current_project_branch_id() is None
        # Restored on exit, and the project's own branch is left alone.
        assert current_project_branch_id() == branch.id
        with owner_main_scope(project.id, db_session):
            assert current_project_branch_id() == branch.id
    with owner_main_scope(other.id, db_session):
        assert current_project_branch_id() is None


def test_an_unknown_branch_is_never_trusted_as_the_projects_own(
    admin_client: TestClient, db_session: Session, project: Project
) -> None:
    with selected_branch_scope(uuid.uuid4()), owner_main_scope(project.id, db_session):
        assert current_project_branch_id() is None
