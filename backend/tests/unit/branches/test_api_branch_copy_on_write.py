"""Editing a Main-owned asset from inside a branch must fork, not fail.

Copy-on-write shipped as an opt-in, so most write routes still mutated the
Main row directly and died at the flush guard with "cannot mutate a Main
resource from this branch". The operator saw a workspace they could open and
not save. These tests drive the real routes with the branch header the product
sends, and pin the four properties that make the fork correct: the write
succeeds, it lands on a branch-owned copy, Main is untouched, and a second
write reuses the first copy instead of forking again.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timezone

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session, select

from backend.core.ontology.branch_scope import (
    selected_branch_scope,
    visible_scoped_row_or_none,
)
from backend.models.connectors.configs import ConnectorConfig
from backend.models.project_branches import ProjectBranch, ProjectBranchChange
from backend.models.projects.projects import Project
from backend.models.tables.spreadsheets import SpreadsheetWorkspace
from backend.models.transforms import Transform
from backend.models.workspaces.network import NetworkWorkspace
from backend.models.workspaces.ontology import OntologyWorkspace

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("async_redis")]


def _branch(session: Session, project: Project) -> ProjectBranch:
    branch = ProjectBranch(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name=f"branch-{uuid.uuid4().hex[:8]}",
        clock_at=datetime.now(timezone.utc),
    )
    session.add(branch)
    session.commit()
    session.refresh(branch)
    return branch


def _headers(branch: ProjectBranch) -> dict[str, str]:
    return {"X-Lodge-Branch-Id": str(branch.id)}


def _working_copy(session: Session, branch: ProjectBranch, model: type, logical_id: uuid.UUID):
    """The row the branch sees for a Main id, read from inside the branch."""

    with selected_branch_scope(branch.id):
        return visible_scoped_row_or_none(session, model, logical_id)


def _change_count(
    session: Session,
    branch: ProjectBranch,
    resource_kind: str,
    logical_id: uuid.UUID,
) -> int:
    return len(
        session.exec(
            select(ProjectBranchChange)
            .where(ProjectBranchChange.branch_id == branch.id)
            .where(ProjectBranchChange.resource_kind == resource_kind)
            .where(ProjectBranchChange.logical_resource_id == logical_id)
            .execution_options(include_all_project_branches=True)
        ).all()
    )


# ---------------------------------------------------------------------------
# Transform
# ---------------------------------------------------------------------------


def _main_transform(session: Session, project: Project) -> Transform:
    transform = Transform(
        tenant_id=project.tenant_id,
        project_id=project.id,
        display_name="Nightly rollup",
        kind="sql",
        source_code="SELECT 1",
    )
    session.add(transform)
    session.commit()
    session.refresh(transform)
    return transform


def test_patching_a_main_transform_inside_a_branch_forks_it(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
) -> None:
    transform = _main_transform(db_session, project)
    branch = _branch(db_session, project)

    response = admin_client.patch(
        f"/api/transforms/{transform.id}",
        json={"display_name": "Nightly rollup (branch)"},
        headers=_headers(branch),
    )

    assert response.status_code == 200, response.text
    db_session.expire_all()
    main = db_session.get(Transform, transform.id)
    assert main is not None
    assert main.display_name == "Nightly rollup"

    working = _working_copy(db_session, branch, Transform, transform.id)
    assert working is not None
    assert working.id != transform.id
    assert working.project_branch_id == branch.id
    assert working.display_name == "Nightly rollup (branch)"


def test_patching_a_transform_twice_reuses_one_working_copy(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
) -> None:
    transform = _main_transform(db_session, project)
    branch = _branch(db_session, project)

    first = admin_client.patch(
        f"/api/transforms/{transform.id}",
        json={"display_name": "First edit"},
        headers=_headers(branch),
    )
    assert first.status_code == 200, first.text
    first_id = uuid.UUID(first.json()["id"])

    # The response carries the working copy's id, and the operator's next call
    # may use either that or the Main id they started from. Both must land on
    # the same copy.
    second = admin_client.patch(
        f"/api/transforms/{transform.id}",
        json={"display_name": "Second edit"},
        headers=_headers(branch),
    )
    assert second.status_code == 200, second.text
    assert uuid.UUID(second.json()["id"]) == first_id

    db_session.expire_all()
    assert _change_count(db_session, branch, "transform", transform.id) == 1
    working = _working_copy(db_session, branch, Transform, transform.id)
    assert working is not None
    assert working.id == first_id
    assert working.display_name == "Second edit"
    assert db_session.get(Transform, transform.id).display_name == "Nightly rollup"


def test_patching_a_transform_on_main_still_edits_main(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
) -> None:
    transform = _main_transform(db_session, project)

    response = admin_client.patch(
        f"/api/transforms/{transform.id}",
        json={"display_name": "Edited on Main"},
    )

    assert response.status_code == 200, response.text
    assert uuid.UUID(response.json()["id"]) == transform.id
    db_session.expire_all()
    main = db_session.get(Transform, transform.id)
    assert main.display_name == "Edited on Main"
    assert main.project_branch_id is None


# ---------------------------------------------------------------------------
# Spreadsheet workspace
# ---------------------------------------------------------------------------


def _main_spreadsheet(session: Session, project: Project) -> SpreadsheetWorkspace:
    workspace = SpreadsheetWorkspace(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name="Budget",
        state_json={},
    )
    session.add(workspace)
    session.commit()
    session.refresh(workspace)
    return workspace


def test_patching_a_main_spreadsheet_inside_a_branch_forks_it(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
) -> None:
    workspace = _main_spreadsheet(db_session, project)
    branch = _branch(db_session, project)

    response = admin_client.patch(
        f"/api/spreadsheet-workspaces/{workspace.id}",
        json={"name": "Budget (branch)"},
        headers=_headers(branch),
    )

    assert response.status_code == 200, response.text
    db_session.expire_all()
    assert db_session.get(SpreadsheetWorkspace, workspace.id).name == "Budget"

    working = _working_copy(db_session, branch, SpreadsheetWorkspace, workspace.id)
    assert working is not None
    assert working.id != workspace.id
    assert working.project_branch_id == branch.id
    assert working.name == "Budget (branch)"


def test_patching_a_spreadsheet_twice_reuses_one_working_copy(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
) -> None:
    workspace = _main_spreadsheet(db_session, project)
    branch = _branch(db_session, project)

    first = admin_client.patch(
        f"/api/spreadsheet-workspaces/{workspace.id}",
        json={"name": "First"},
        headers=_headers(branch),
    )
    assert first.status_code == 200, first.text
    second = admin_client.patch(
        f"/api/spreadsheet-workspaces/{workspace.id}",
        json={"name": "Second"},
        headers=_headers(branch),
    )
    assert second.status_code == 200, second.text
    assert second.json()["id"] == first.json()["id"]

    db_session.expire_all()
    assert _change_count(db_session, branch, "spreadsheet_workspace", workspace.id) == 1
    working = _working_copy(db_session, branch, SpreadsheetWorkspace, workspace.id)
    assert working is not None
    assert working.name == "Second"
    assert db_session.get(SpreadsheetWorkspace, workspace.id).name == "Budget"


def test_deleting_a_main_spreadsheet_inside_a_branch_is_branch_local(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
) -> None:
    workspace = _main_spreadsheet(db_session, project)
    branch = _branch(db_session, project)

    response = admin_client.delete(
        f"/api/spreadsheet-workspaces/{workspace.id}",
        headers=_headers(branch),
    )

    assert response.status_code == 204, response.text
    db_session.expire_all()
    main = db_session.get(SpreadsheetWorkspace, workspace.id)
    assert main is not None
    assert main.archived_at is None

    working = _working_copy(db_session, branch, SpreadsheetWorkspace, workspace.id)
    assert working is not None
    assert working.id != workspace.id
    assert working.archived_at is not None


def test_deleting_a_spreadsheet_on_main_still_removes_the_row(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
) -> None:
    workspace = _main_spreadsheet(db_session, project)

    response = admin_client.delete(f"/api/spreadsheet-workspaces/{workspace.id}")

    assert response.status_code == 204, response.text
    db_session.expire_all()
    assert db_session.get(SpreadsheetWorkspace, workspace.id) is None


# ---------------------------------------------------------------------------
# Operations workspace
# ---------------------------------------------------------------------------


def _main_ontology_workspace(session: Session, project: Project) -> OntologyWorkspace:
    workspace = OntologyWorkspace(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name="Claims ops",
        settings_json={},
    )
    session.add(workspace)
    session.commit()
    session.refresh(workspace)
    return workspace


def _assert_the_workspace_is_untouched(
    session: Session, branch: ProjectBranch, workspace: OntologyWorkspace
) -> None:
    workspace_id = workspace.id
    session.expire_all()
    main = session.get(OntologyWorkspace, workspace_id)
    assert main.name == "Claims ops"
    assert main.archived_at is None
    assert _working_copy(session, branch, OntologyWorkspace, workspace_id).id == workspace_id
    assert _change_count(session, branch, "ontology_workspace", workspace_id) == 0


def test_renaming_the_data_map_inside_a_branch_is_refused(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
) -> None:
    """The Data Map belongs to the project, so a branch cannot fork a renamed copy."""

    workspace = _main_ontology_workspace(db_session, project)
    branch = _branch(db_session, project)

    response = admin_client.patch(
        f"/api/ontology-workspaces/{workspace.id}",
        json={"name": "Claims ops (branch)"},
        headers=_headers(branch),
    )

    assert response.status_code == 422, response.text
    _assert_the_workspace_is_untouched(db_session, branch, workspace)


def test_deleting_the_data_map_inside_a_branch_is_refused(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
) -> None:
    workspace = _main_ontology_workspace(db_session, project)
    branch = _branch(db_session, project)

    response = admin_client.delete(
        f"/api/ontology-workspaces/{workspace.id}",
        headers=_headers(branch),
    )

    assert response.status_code == 410, response.text
    _assert_the_workspace_is_untouched(db_session, branch, workspace)


# ---------------------------------------------------------------------------
# Network workspace: the PATCH neighbour was fixed, the DELETE was not
# ---------------------------------------------------------------------------


def test_deleting_a_main_network_workspace_inside_a_branch_is_branch_local(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
) -> None:
    workspace = NetworkWorkspace(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name="Ownership graph",
        source_type="entities",
        settings_json={},
    )
    db_session.add(workspace)
    db_session.commit()
    db_session.refresh(workspace)
    branch = _branch(db_session, project)

    response = admin_client.delete(
        f"/api/network/workspaces/{workspace.id}",
        headers=_headers(branch),
    )

    assert response.status_code == 204, response.text
    db_session.expire_all()
    # Main still has the row: a branch may not destroy what it does not own.
    main = db_session.get(NetworkWorkspace, workspace.id)
    assert main is not None
    assert main.archived_at is None

    working = _working_copy(db_session, branch, NetworkWorkspace, workspace.id)
    assert working is not None
    assert working.id != workspace.id
    assert working.archived_at is not None


# ---------------------------------------------------------------------------
# Connector
# ---------------------------------------------------------------------------


def test_patching_a_main_connector_inside_a_branch_forks_it(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    connector: ConnectorConfig,
) -> None:
    branch = _branch(db_session, project)

    response = admin_client.patch(
        f"/api/connectors/{connector.id}",
        json={"display_name": "Test Drive (branch)"},
        headers=_headers(branch),
    )

    assert response.status_code == 200, response.text
    db_session.expire_all()
    assert db_session.get(ConnectorConfig, connector.id).display_name == "Test Drive"

    working = _working_copy(db_session, branch, ConnectorConfig, connector.id)
    assert working is not None
    assert working.id != connector.id
    assert working.project_branch_id == branch.id
    assert working.display_name == "Test Drive (branch)"

    second = admin_client.patch(
        f"/api/connectors/{connector.id}",
        json={"display_name": "Test Drive (branch, again)"},
        headers=_headers(branch),
    )
    assert second.status_code == 200, second.text
    db_session.expire_all()
    assert _change_count(db_session, branch, "connector", connector.id) == 1
    reused = _working_copy(db_session, branch, ConnectorConfig, connector.id)
    assert reused is not None
    assert reused.id == working.id
