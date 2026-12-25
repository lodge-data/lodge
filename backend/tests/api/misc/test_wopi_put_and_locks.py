"""HTTP-level tests for WOPI PutFile and lock endpoints."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session

from backend.models.access.users import User
from backend.models.documents.workspaces import DocumentWorkspace
from backend.models.projects.projects import Project
from backend.tests.api.misc.wopi_endpoint_test_helpers import (
    BLOB_ETAG,
    mint,
    seed_workspace,
)

pytestmark = pytest.mark.usefixtures("async_redis")


@pytest.mark.parametrize("status", [422, 413, 503])
def test_put_file_scanner_refusal_preserves_current_revision(
    admin_client, db_session, project, admin_user, monkeypatch, status
) -> None:
    from backend.core.security import malware

    workspace = seed_workspace(db_session, project)
    previous_key = workspace.blob_key
    token = mint(workspace, admin_user)
    errors = {
        422: malware.MalwareDetectedError,
        413: malware.MalwareScanLimitError,
        503: malware.MalwareScanError,
    }

    def refuse(_data):
        raise errors[status]("File refused by test scanner.")

    monkeypatch.setattr(malware, "scan_bytes", refuse)
    response = admin_client.post(
        f"/api/wopi/files/{workspace.id}/contents",
        params={"access_token": token},
        content=b"untrusted replacement",
    )
    assert response.status_code == status, response.text
    db_session.expire_all()
    unchanged = db_session.get(DocumentWorkspace, workspace.id)
    assert unchanged.blob_etag == BLOB_ETAG
    assert unchanged.blob_key == previous_key


def test_put_file_writes_new_blob_and_returns_new_itemversion(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    admin_user: User,
    monkeypatch,
) -> None:
    from backend.modules.document_workspaces import reextract

    queued = []
    monkeypatch.setattr(reextract, "enqueue_reextract", lambda wid, **kwargs: queued.append(wid))
    workspace = seed_workspace(db_session, project)
    token = mint(workspace, admin_user)
    new_bytes = b"PK\x03\x04brand-new-docx-bytes-from-save"

    response = admin_client.post(
        f"/api/wopi/files/{workspace.id}/contents",
        params={"access_token": token},
        content=new_bytes,
    )
    assert response.status_code == 200, response.text
    assert queued == [workspace.id]
    new_version = response.headers["x-wopi-itemversion"]
    assert new_version != BLOB_ETAG

    db_session.expire_all()
    refreshed = db_session.get(DocumentWorkspace, workspace.id)
    assert refreshed is not None
    assert refreshed.blob_etag == new_version
    assert refreshed.size_bytes == len(new_bytes)
    assert refreshed.blob_key and refreshed.blob_key.endswith(f"v{new_version}.docx")

    follow_up = admin_client.get(
        f"/api/wopi/files/{workspace.id}/contents",
        params={"access_token": token},
    )
    assert follow_up.status_code == 200
    assert follow_up.content == new_bytes


def test_put_file_read_only_token_returns_404(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    admin_user: User,
) -> None:
    workspace = seed_workspace(db_session, project)
    token = mint(workspace, admin_user, mode="read")
    response = admin_client.post(
        f"/api/wopi/files/{workspace.id}/contents",
        params={"access_token": token},
        content=b"hostile bytes",
    )
    assert response.status_code == 404


def test_put_file_413_on_oversized_payload(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    admin_user: User,
) -> None:
    workspace = seed_workspace(db_session, project)
    token = mint(workspace, admin_user)
    response = admin_client.post(
        f"/api/wopi/files/{workspace.id}/contents",
        params={"access_token": token},
        content=b"x" * (50 * 1024 * 1024 + 1),
    )
    assert response.status_code == 413


def test_put_file_400_on_empty_body(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    admin_user: User,
) -> None:
    workspace = seed_workspace(db_session, project)
    token = mint(workspace, admin_user)
    response = admin_client.post(
        f"/api/wopi/files/{workspace.id}/contents",
        params={"access_token": token},
        content=b"",
    )
    assert response.status_code == 400


def test_put_file_409_on_itemversion_mismatch(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    admin_user: User,
) -> None:
    workspace = seed_workspace(db_session, project)
    token = mint(workspace, admin_user)
    response = admin_client.post(
        f"/api/wopi/files/{workspace.id}/contents",
        params={"access_token": token},
        headers={"X-WOPI-ItemVersion": "stale-version-string"},
        content=b"PK\x03\x04would-overwrite-something",
    )
    assert response.status_code == 409
    assert response.headers["x-wopi-itemversion"] == BLOB_ETAG


def test_lock_unlock_round_trip(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    admin_user: User,
) -> None:
    workspace = seed_workspace(db_session, project)
    token = mint(workspace, admin_user)
    lock_token = "collabora-lock-1234"

    response = admin_client.post(
        f"/api/wopi/files/{workspace.id}",
        params={"access_token": token},
        headers={"X-WOPI-Override": "LOCK", "X-WOPI-Lock": lock_token},
    )
    assert response.status_code == 200

    response = admin_client.post(
        f"/api/wopi/files/{workspace.id}",
        params={"access_token": token},
        headers={"X-WOPI-Override": "GET_LOCK"},
    )
    assert response.status_code == 200
    assert response.headers["x-wopi-lock"] == lock_token

    response = admin_client.post(
        f"/api/wopi/files/{workspace.id}",
        params={"access_token": token},
        headers={"X-WOPI-Override": "REFRESH_LOCK", "X-WOPI-Lock": lock_token},
    )
    assert response.status_code == 200

    response = admin_client.post(
        f"/api/wopi/files/{workspace.id}",
        params={"access_token": token},
        headers={"X-WOPI-Override": "UNLOCK", "X-WOPI-Lock": lock_token},
    )
    assert response.status_code == 200

    response = admin_client.post(
        f"/api/wopi/files/{workspace.id}",
        params={"access_token": token},
        headers={"X-WOPI-Override": "GET_LOCK"},
    )
    assert response.status_code == 200
    assert response.headers.get("x-wopi-lock", "") == ""


def test_lock_conflict_returns_current_token(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    admin_user: User,
) -> None:
    workspace = seed_workspace(db_session, project)
    token = mint(workspace, admin_user)
    held_token = "held-by-other-editor"
    new_token = "tried-by-this-call"

    admin_client.post(
        f"/api/wopi/files/{workspace.id}",
        params={"access_token": token},
        headers={"X-WOPI-Override": "LOCK", "X-WOPI-Lock": held_token},
    )

    response = admin_client.post(
        f"/api/wopi/files/{workspace.id}",
        params={"access_token": token},
        headers={"X-WOPI-Override": "LOCK", "X-WOPI-Lock": new_token},
    )
    assert response.status_code == 409
    assert response.headers["x-wopi-lock"] == held_token


def test_put_file_409_when_lock_mismatch(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    admin_user: User,
) -> None:
    workspace = seed_workspace(db_session, project)
    token = mint(workspace, admin_user)
    real_lock = "real-lock-token"

    admin_client.post(
        f"/api/wopi/files/{workspace.id}",
        params={"access_token": token},
        headers={"X-WOPI-Override": "LOCK", "X-WOPI-Lock": real_lock},
    )

    response = admin_client.post(
        f"/api/wopi/files/{workspace.id}/contents",
        params={"access_token": token},
        headers={"X-WOPI-Lock": "wrong-lock"},
        content=b"PK\x03\x04would-overwrite",
    )
    assert response.status_code == 409
    assert response.headers["x-wopi-lock"] == real_lock


def test_put_relative_returns_501(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    admin_user: User,
) -> None:
    """We advertise UserCanNotWriteRelative=true, so well-behaved
    clients never call this; defended explicitly anyway.
    """
    workspace = seed_workspace(db_session, project)
    token = mint(workspace, admin_user)
    response = admin_client.post(
        f"/api/wopi/files/{workspace.id}",
        params={"access_token": token},
        headers={"X-WOPI-Override": "PUT_RELATIVE"},
    )
    assert response.status_code == 501


def test_unknown_override_returns_400(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    admin_user: User,
) -> None:
    workspace = seed_workspace(db_session, project)
    token = mint(workspace, admin_user)
    response = admin_client.post(
        f"/api/wopi/files/{workspace.id}",
        params={"access_token": token},
        headers={"X-WOPI-Override": "DESTROY_EVERYTHING"},
    )
    assert response.status_code == 400
