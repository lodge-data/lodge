"""Metadata tabs follow the selected version without redirecting writes."""

from __future__ import annotations

import uuid
from datetime import datetime, timezone

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session

from backend.core.ontology.branch_scope import selected_branch_scope
from backend.models.access.users import User
from backend.models.documents.consents import DocumentConsent
from backend.models.documents.documents import Document
from backend.models.file_asset import FileAsset
from backend.models.project_branches import ProjectBranch
from backend.models.projects.projects import Project
from backend.models.tables.data_tables import DataTable
from backend.modules.project_branches.branches import record_branch_change
from backend.modules.project_branches.copy_on_write import ensure_working_copy

pytestmark = pytest.mark.integration


def make_asset(session: Session, project: Project, kind: str):
    common = {"project_id": project.id, "tenant_id": project.tenant_id}
    if kind == "document":
        row = Document(
            **common, title="Main document", source_path="test.txt", mime_type="text/plain"
        )
    elif kind == "file":
        row = FileAsset(
            **common, name="Main file", filename="test.txt", blob_key="test", size_bytes=0
        )
    else:
        row = DataTable(
            **common,
            display_name="Main table",
            pg_table_name=f"test_{uuid.uuid4().hex}",
            columns=[],
        )
    session.add(row)
    session.commit()
    return row


def fork(session: Session, project: Project, branch: ProjectBranch, row, kind: str):
    with selected_branch_scope(branch.id):
        if kind == "datatable":
            copy = DataTable(
                tenant_id=project.tenant_id,
                project_id=project.id,
                project_branch_id=branch.id,
                display_name="Branch table",
                pg_table_name=f"test_{uuid.uuid4().hex}",
                columns=[],
            )
            session.add(copy)
            session.flush()
            record_branch_change(
                session,
                project_id=project.id,
                tenant_id=project.tenant_id,
                resource_kind=kind,
                resource_id=copy.id,
                logical_resource_id=row.id,
                display_name="Branch table",
                change_type="updated",
                details={},
            )
        else:
            copy = ensure_working_copy(session, row, resource_kind=kind, display_name="Branch copy")
        session.commit()
        return copy.id


def route(project: Project, kind: str, item_id: uuid.UUID) -> str:
    if kind == "document":
        return f"/api/documents/{item_id}"
    if kind == "file":
        return f"/api/projects/{project.id}/files/{item_id}"
    return f"/api/tables/{item_id}?include_maintenance=false"


@pytest.mark.parametrize("kind", ["document", "file", "datatable"])
def test_metadata_follows_main_and_branch_copy_ids(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    kind: str,
):
    main = make_asset(db_session, project, kind)
    first = ProjectBranch(project_id=project.id, tenant_id=project.tenant_id, name="First")
    second = ProjectBranch(project_id=project.id, tenant_id=project.tenant_id, name="Second")
    db_session.add_all([first, second])
    db_session.commit()
    first_id = fork(db_session, project, first, main, kind)
    second_id = fork(db_session, project, second, main, kind)
    for requested, branch, expected in (
        (main.id, first, first_id),
        (first_id, None, main.id),
        (first_id, second, second_id),
    ):
        headers = {"X-Lodge-Branch-Id": str(branch.id)} if branch else {}
        response = admin_client.get(route(project, kind, requested), headers=headers)
        assert response.status_code == 200, response.text
        assert response.json()["id"] == str(expected)


@pytest.mark.parametrize("kind", ["document", "file", "datatable"])
def test_copy_id_does_not_reveal_a_foreign_project(
    user_client: TestClient,
    normal_user: User,
    db_session: Session,
    project: Project,
    kind: str,
):
    normal_user.tenant_id = project.tenant_id
    db_session.add(normal_user)
    main = make_asset(db_session, project, kind)
    branch = ProjectBranch(project_id=project.id, tenant_id=project.tenant_id, name="Private")
    db_session.add(branch)
    db_session.commit()
    copy_id = fork(db_session, project, branch, main, kind)
    existing = user_client.get(route(project, kind, copy_id))
    missing = user_client.get(route(project, kind, uuid.uuid4()))
    assert existing.status_code == missing.status_code == 404
    assert existing.json() == missing.json()


@pytest.mark.parametrize("kind", ["document", "file", "datatable"])
def test_branch_only_metadata_is_not_visible_on_main(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    kind: str,
):
    branch = ProjectBranch(project_id=project.id, tenant_id=project.tenant_id, name="Private")
    db_session.add(branch)
    db_session.commit()
    with selected_branch_scope(branch.id):
        row = make_asset(db_session, project, kind)
        row.project_branch_id = branch.id
        db_session.add(row)
        db_session.commit()
        row_id = row.id
    assert admin_client.get(route(project, kind, row_id)).status_code == 404


@pytest.mark.parametrize("kind", ["document", "datatable"])
def test_branch_copy_id_does_not_redirect_deletes_to_main(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    kind: str,
):
    main = make_asset(db_session, project, kind)
    branch = ProjectBranch(project_id=project.id, tenant_id=project.tenant_id, name="Private")
    db_session.add(branch)
    db_session.commit()
    copy_id = fork(db_session, project, branch, main, kind)
    assert admin_client.delete(route(project, kind, copy_id)).status_code == 404
    assert admin_client.get(route(project, kind, main.id)).status_code == 200


def test_document_consent_follows_the_logical_document(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
):
    document = make_asset(db_session, project, "document")
    first = ProjectBranch(project_id=project.id, tenant_id=project.tenant_id, name="First")
    second = ProjectBranch(project_id=project.id, tenant_id=project.tenant_id, name="Second")
    db_session.add_all([first, second])
    db_session.commit()
    first_id = fork(db_session, project, first, document, "document")
    fork(db_session, project, second, document, "document")
    now = datetime.now(timezone.utc)
    db_session.add(
        DocumentConsent(
            tenant_id=project.tenant_id,
            document_id=document.id,
            basis="explicit",
            granted_at=now,
            revoked_at=now,
        )
    )
    db_session.commit()
    response = admin_client.get(
        route(project, "document", first_id), headers={"X-Lodge-Branch-Id": str(second.id)}
    )
    assert response.status_code == 403
