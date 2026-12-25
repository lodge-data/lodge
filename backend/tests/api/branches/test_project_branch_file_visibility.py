"""Project branch isolation for file uploads and direct file reads."""

from __future__ import annotations

import uuid
from datetime import datetime, timezone

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session, select

from backend.core.ontology.branch_scope import selected_branch_scope
from backend.models.access.users import User
from backend.models.file_asset import FileAsset
from backend.models.project_branches import ProjectBranch
from backend.models.projects.projects import Project
from backend.modules.object_storage import get_object_storage
from backend.modules.object_storage.local import LocalFilesystemBackend
from backend.modules.object_storage.tenant_scoped import TenantScopedBackend

pytestmark = [pytest.mark.contract, pytest.mark.integration]


def test_project_scoped_api_key_uploads_to_tenantless_project(
    client: TestClient,
    admin_user: User,
    db_session: Session,
    tmp_path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from backend.modules.api_keys.service import issue_api_key

    project = Project(
        tenant_id=None,
        owner_id=admin_user.id,
        name="Tenantless customer API project",
    )
    db_session.add(project)
    db_session.flush()
    issued = issue_api_key(
        db_session,
        name="customer-agent-upload",
        created_by=admin_user.id,
        user_id=admin_user.id,
        scopes=["read:documents", "write:documents"],
        project_ids=[project.id],
    )
    db_session.commit()
    storage = TenantScopedBackend(
        LocalFilesystemBackend(tmp_path, signing_secret="test-signing-secret")
    )
    monkeypatch.setattr("backend.core.files.persistence.get_object_storage", lambda: storage)
    monkeypatch.setattr("backend.api.files.common.get_object_storage", lambda: storage)
    headers = {"Authorization": f"Bearer {issued.plaintext}"}

    upload = client.post(
        f"/api/projects/{project.id}/files/upload",
        headers=headers,
        files={"file": ("evidence.txt", b"customer evidence", "text/plain")},
    )

    assert upload.status_code == 200, upload.text
    file_id = upload.json()["id"]
    content = client.get(
        f"/api/projects/{project.id}/files/{file_id}/content",
        headers=headers,
    )
    assert content.status_code == 200, content.text
    assert content.content == b"customer evidence"


def test_matching_tenantless_project_file_is_readable_without_cross_tenant_bypass(
    admin_client: TestClient,
    admin_user: User,
    db_session: Session,
) -> None:
    project = Project(
        tenant_id=None,
        owner_id=admin_user.id,
        name="Legacy tenantless file project",
    )
    db_session.add(project)
    db_session.flush()

    blob_key = f"tests/files/{uuid.uuid4()}.txt"
    file_asset = FileAsset(
        tenant_id=None,
        project_id=project.id,
        created_by=admin_user.id,
        name="complete-evidence.txt",
        filename="complete-evidence.txt",
        content_type="text/plain",
        size_bytes=17,
        blob_key=blob_key,
    )
    mismatched = FileAsset(
        tenant_id=uuid.uuid4(),
        project_id=project.id,
        created_by=admin_user.id,
        name="wrong-tenant.txt",
        filename="wrong-tenant.txt",
        content_type="text/plain",
        size_bytes=7,
        blob_key=f"tests/files/{uuid.uuid4()}.txt",
    )
    db_session.add(file_asset)
    db_session.add(mismatched)
    db_session.commit()
    get_object_storage().put(blob_key, b"complete evidence", content_type="text/plain")

    metadata = admin_client.get(f"/api/projects/{project.id}/files/{file_asset.id}")
    assert metadata.status_code == 200, metadata.text
    assert metadata.json()["id"] == str(file_asset.id)

    content = admin_client.get(f"/api/projects/{project.id}/files/{file_asset.id}/content")
    assert content.status_code == 200, content.text
    assert content.content == b"complete evidence"

    assert admin_client.get(f"/api/projects/{project.id}/files/{mismatched.id}").status_code == 404
    assert (
        admin_client.get(f"/api/projects/{project.id}/files/{mismatched.id}/content").status_code
        == 404
    )


def test_native_media_query_carries_branch_context_without_widening_other_requests(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path,
) -> None:
    branch = ProjectBranch(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name="Native media branch",
        clock_at=datetime.now(timezone.utc),
        status="active",
    )
    db_session.add(branch)
    db_session.flush()
    project_id = project.id
    branch_id = branch.id
    with selected_branch_scope(branch.id):
        file_asset = FileAsset(
            tenant_id=project.tenant_id,
            project_id=project.id,
            name="branch-video.mp4",
            filename="branch-video.mp4",
            content_type="video/mp4",
            size_bytes=11,
            blob_key="tests/files/branch-video.mp4",
        )
        file_id = file_asset.id
        db_session.add(file_asset)
        db_session.commit()

    storage = LocalFilesystemBackend(tmp_path / "native-media")
    storage.put("tests/files/branch-video.mp4", b"video-bytes")
    monkeypatch.setattr(
        "backend.api.files.common.get_object_storage",
        lambda: storage,
    )
    url = f"/api/projects/{project_id}/files/{file_id}/content"
    query = {"branch_id": str(branch_id)}

    response = admin_client.get(url, params=query)
    assert response.status_code == 200, response.text
    assert response.content == b"video-bytes"
    assert admin_client.get(url).status_code == 404
    assert (
        admin_client.get(
            url,
            headers={"X-Lodge-Branch-Id": str(uuid.uuid4())},
            params=query,
        ).status_code
        == 400
    )


def test_file_uploads_are_owned_by_and_visible_only_in_the_selected_branch(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
) -> None:
    first = ProjectBranch(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name="First file branch",
        clock_at=datetime.now(timezone.utc),
        status="active",
    )
    second = ProjectBranch(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name="Second file branch",
        clock_at=datetime.now(timezone.utc),
        status="active",
    )
    db_session.add(first)
    db_session.add(second)
    db_session.commit()

    live_upload = admin_client.post(
        f"/api/projects/{project.id}/files/upload",
        files={"file": ("live.txt", b"live", "text/plain")},
    )
    assert live_upload.status_code == 200, live_upload.text
    live_file = live_upload.json()

    first_headers = {"X-Lodge-Branch-Id": str(first.id)}
    first_upload = admin_client.post(
        f"/api/projects/{project.id}/files/upload",
        headers=first_headers,
        files={"file": ("first.txt", b"first", "text/plain")},
    )
    assert first_upload.status_code == 200, first_upload.text
    first_file = first_upload.json()
    assert first_file["project_branch_id"] == str(first.id)

    live_workspace = admin_client.get(
        f"/api/projects/{project.id}/workspace",
        params={"kind": "file"},
    )
    assert live_workspace.status_code == 200, live_workspace.text
    assert {row["id"] for row in live_workspace.json()["assets"]} == {live_file["id"]}
    assert (
        admin_client.get(f"/api/projects/{project.id}/files/{first_file['id']}").status_code == 404
    )
    assert (
        admin_client.get(f"/api/projects/{project.id}/files/{first_file['id']}/content").status_code
        == 404
    )

    first_workspace = admin_client.get(
        f"/api/projects/{project.id}/workspace",
        headers=first_headers,
        params={"kind": "file"},
    )
    assert first_workspace.status_code == 200, first_workspace.text
    assert {row["id"] for row in first_workspace.json()["assets"]} == {
        live_file["id"],
        first_file["id"],
    }
    first_content = admin_client.get(
        f"/api/projects/{project.id}/files/{first_file['id']}/content",
        headers=first_headers,
    )
    assert first_content.status_code == 200
    assert first_content.content == b"first"

    second_headers = {"X-Lodge-Branch-Id": str(second.id)}
    assert (
        admin_client.get(
            f"/api/projects/{project.id}/files/{first_file['id']}",
            headers=second_headers,
        ).status_code
        == 404
    )
    assert (
        admin_client.get(
            f"/api/projects/{project.id}/files/{first_file['id']}/content",
            headers=second_headers,
        ).status_code
        == 404
    )

    other_project = Project(
        tenant_id=project.tenant_id,
        owner_id=project.owner_id,
        name="Other project",
    )
    db_session.add(other_project)
    db_session.commit()
    cross_project_upload = admin_client.post(
        f"/api/projects/{other_project.id}/files/upload",
        headers=first_headers,
        files={"file": ("must-not-write.txt", b"blocked", "text/plain")},
    )
    assert cross_project_upload.status_code == 404
    assert (
        list(
            db_session.exec(select(FileAsset).where(FileAsset.project_id == other_project.id)).all()
        )
        == []
    )
