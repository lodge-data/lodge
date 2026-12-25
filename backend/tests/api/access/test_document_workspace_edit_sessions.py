"""HTTP-level tests for document workspace edit-session endpoints."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session

from backend.config import settings
from backend.models.projects.projects import Project
from backend.tests.api.misc.wopi_endpoint_test_helpers import seed_workspace

pytestmark = pytest.mark.usefixtures("async_redis")


def test_edit_session_mints_token_for_workspace_with_blob(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
) -> None:
    workspace = seed_workspace(db_session, project)
    response = admin_client.post(
        f"/api/document-workspaces/{workspace.id}/edit-session",
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["wopi_src"].endswith(f"/api/wopi/files/{workspace.id}")
    assert body["cool_url"].endswith("/collabora/browser/dist/cool.html")
    assert body["access_token"]
    assert body["access_token_ttl"] > 0
    assert body["view_only"] is False

    response = admin_client.get(
        f"/api/wopi/files/{workspace.id}",
        params={"access_token": body["access_token"]},
    )
    assert response.status_code == 200


def test_edit_session_409_when_workspace_has_no_blob(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
) -> None:
    """Pre-migration workspace: edit-session should fail fast at mint
    time instead of handing the user a token that 404s on every WOPI
    call.
    """
    workspace = seed_workspace(db_session, project, with_blob=False)
    response = admin_client.post(
        f"/api/document-workspaces/{workspace.id}/edit-session",
    )
    assert response.status_code == 409


def test_edit_session_refresh_mints_new_token(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
) -> None:
    workspace = seed_workspace(db_session, project)
    admin_client.post(
        f"/api/document-workspaces/{workspace.id}/edit-session",
    )
    refresh = admin_client.post(
        f"/api/document-workspaces/{workspace.id}/edit-session/refresh",
    )
    assert refresh.status_code == 200
    # Both tokens validate; we don't require them to be different
    # bytewise because same claims plus same iat second can collide.
    assert refresh.json()["access_token"]


def test_edit_session_uses_configured_collabora_and_callback_origins(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(settings, "collabora_public_origin", "http://127.0.0.1:9980/")
    monkeypatch.setattr(
        settings,
        "wopi_callback_origin",
        "http://host.docker.internal:8090/",
    )
    workspace = seed_workspace(db_session, project)

    response = admin_client.post(
        f"/api/document-workspaces/{workspace.id}/edit-session",
    )

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["cool_url"] == "http://127.0.0.1:9980/collabora/browser/dist/cool.html"
    assert body["wopi_src"] == (f"http://host.docker.internal:8090/api/wopi/files/{workspace.id}")
