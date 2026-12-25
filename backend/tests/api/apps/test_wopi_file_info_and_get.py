"""HTTP-level tests for WOPI CheckFileInfo and GetFile endpoints."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session

from backend.core.ontology.branch_scope import selected_branch_scope
from backend.core.wopi import mint_session_token
from backend.models.access.users import User
from backend.models.assets.edges import EMITTER_KIND_USER_DIRECT, EmitterEnvelope
from backend.models.documents.workspaces import DocumentWorkspace
from backend.models.projects.projects import Project
from backend.modules.assets import AssetKind
from backend.modules.object_storage import get_object_storage
from backend.modules.project_branches.service import create_project_branch
from backend.modules.provenance.mutation_gateway import create_provenance_operation
from backend.tests.api.misc.wopi_endpoint_test_helpers import (
    BLOB_ETAG,
    DOCX_BYTES_FIXTURE,
    mint,
    seed_workspace,
)

pytestmark = pytest.mark.usefixtures("async_redis")


def test_check_file_info_returns_workspace_metadata(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    admin_user: User,
) -> None:
    workspace = seed_workspace(db_session, project)
    token = mint(workspace, admin_user)

    response = admin_client.get(
        f"/api/wopi/files/{workspace.id}",
        params={"access_token": token},
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["BaseFileName"] == "WOPI fixture.docx"
    assert body["Size"] == len(DOCX_BYTES_FIXTURE)
    assert body["UserCanWrite"] is True
    assert body["UserCanNotWriteRelative"] is True
    assert body["SupportsLocks"] is True
    assert body["Version"] == BLOB_ETAG
    assert body["UserId"] == str(admin_user.id)
    assert body["PostMessageOrigin"]


def test_check_file_info_401_on_missing_token(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
) -> None:
    workspace = seed_workspace(db_session, project)
    response = admin_client.get(f"/api/wopi/files/{workspace.id}")
    assert response.status_code == 401


def test_check_file_info_401_on_token_workspace_mismatch(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    admin_user: User,
) -> None:
    workspace_a = seed_workspace(db_session, project)
    workspace_b = seed_workspace(db_session, project)
    # Token minted for A but request hits B's URL: 401, not 200,
    # not 404. A 404 would let an attacker probe workspace existence.
    token = mint(workspace_a, admin_user)
    response = admin_client.get(
        f"/api/wopi/files/{workspace_b.id}",
        params={"access_token": token},
    )
    assert response.status_code == 401


def test_check_file_info_read_mode_disables_write(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    admin_user: User,
) -> None:
    workspace = seed_workspace(db_session, project)
    token = mint(workspace, admin_user, mode="read")
    response = admin_client.get(
        f"/api/wopi/files/{workspace.id}",
        params={"access_token": token},
    )
    assert response.status_code == 200
    assert response.json()["UserCanWrite"] is False


def test_get_file_streams_docx_bytes(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    admin_user: User,
) -> None:
    workspace = seed_workspace(db_session, project)
    token = mint(workspace, admin_user)
    response = admin_client.get(
        f"/api/wopi/files/{workspace.id}/contents",
        params={"access_token": token},
    )
    assert response.status_code == 200
    assert response.content == DOCX_BYTES_FIXTURE
    assert response.headers["x-wopi-itemversion"] == BLOB_ETAG
    assert response.headers["content-type"].startswith(
        "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
    )


def test_signed_wopi_token_restores_the_exact_project_branch(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    admin_user: User,
) -> None:
    environment = create_project_branch(
        db_session,
        project=project,
        name="WOPI branch",
        actor_id=project.owner_id,
    )
    db_session.commit()
    with selected_branch_scope(environment.id):
        workspace = seed_workspace(db_session, project)
        branch_token = mint(workspace, admin_user)
        workspace_id = workspace.id

    branch_response = admin_client.get(
        f"/api/wopi/files/{workspace_id}/contents",
        params={"access_token": branch_token},
    )
    assert branch_response.status_code == 200
    assert branch_response.content == DOCX_BYTES_FIXTURE

    main_token = mint_session_token(
        user_id=admin_user.id,
        project_id=project.id,
        workspace_id=workspace_id,
        mode="write",
        user_friendly_name=admin_user.email,
    )
    main_response = admin_client.get(
        f"/api/wopi/files/{workspace_id}/contents",
        params={"access_token": main_token},
    )
    assert main_response.status_code == 404


def test_get_file_recovers_missing_docx_blob(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    admin_user: User,
    monkeypatch,
) -> None:
    workspace = seed_workspace(db_session, project)
    create_provenance_operation(
        db_session,
        target_kind=AssetKind.DOCUMENT_WORKSPACE,
        target_id=workspace.id,
        project_id=project.id,
        tenant_id=project.tenant_id,
        operation_type="test_materialized_text_edit",
        emitter=EmitterEnvelope(emitter_kind=EMITTER_KIND_USER_DIRECT, user_id=admin_user.id),
    )
    workspace.materialized_text = "Recoverable report body"
    db_session.add(workspace)
    db_session.commit()
    get_object_storage().delete(workspace.blob_key)  # type: ignore[arg-type]
    recovered_docx = b"PK\x03\x04recovered-wopi-docx"
    monkeypatch.setattr("backend.core.wopi.seed.pandoc_md_to_docx", lambda _text: recovered_docx)
    token = mint(workspace, admin_user)

    response = admin_client.get(
        f"/api/wopi/files/{workspace.id}/contents",
        params={"access_token": token},
    )

    assert response.status_code == 200
    assert response.content == recovered_docx
    db_session.expire_all()
    refreshed = db_session.get(DocumentWorkspace, workspace.id)
    assert refreshed is not None
    assert refreshed.blob_key != f"document-workspaces/{workspace.id}/v{BLOB_ETAG}.docx"
    assert response.headers["x-wopi-itemversion"] == refreshed.blob_etag
    assert get_object_storage().get(refreshed.blob_key) == recovered_docx


def test_get_file_404_on_workspace_without_blob(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    admin_user: User,
) -> None:
    # Pre-migration workspace: no blob_key set.
    workspace = seed_workspace(db_session, project, with_blob=False)
    token = mint(workspace, admin_user)
    response = admin_client.get(
        f"/api/wopi/files/{workspace.id}/contents",
        params={"access_token": token},
    )
    assert response.status_code == 404
