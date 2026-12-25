"""Playback URLs: mint for a readable media file, redeem by byte range without a session."""

from __future__ import annotations

import uuid

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session

from backend.api.files import access as file_access
from backend.core.middleware.tenant_context import get_tenant_id
from backend.models.access.users import User
from backend.models.file_asset import FileAsset
from backend.models.projects.projects import Project
from backend.modules.object_storage.download_tokens import make_resource_download_token
from backend.modules.object_storage.factory import object_signing_secret
from backend.tests.conftest import _token_for

pytestmark = pytest.mark.integration

VIDEO = bytes(range(256)) * 16  # 4096 distinguishable bytes


def _upload(client: TestClient, project: Project, name: str, data: bytes, content_type: str) -> str:
    response = client.post(
        f"/api/projects/{project.id}/files/upload",
        files={"file": (name, data, content_type)},
    )
    assert response.status_code == 200, response.text
    return response.json()["id"]


def _mint(client: TestClient, project: Project, file_id: str):
    return client.post(f"/api/projects/{project.id}/files/{file_id}/media-url")


def _anonymous_get(client: TestClient, url: str, **headers: str):
    authorization = client.headers.pop("Authorization", None)
    try:
        return client.get(url, headers=headers)
    finally:
        if authorization is not None:
            client.headers["Authorization"] = authorization


def test_playback_url_streams_and_seeks_without_a_session(
    admin_client: TestClient, project: Project
) -> None:
    file_id = _upload(admin_client, project, "game.mp4", VIDEO, "video/mp4")

    minted = _mint(admin_client, project, file_id)

    assert minted.status_code == 200, minted.text
    body = minted.json()
    assert body["content_type"] == "video/mp4"
    assert body["url"].startswith("/api/media/m2.")
    opening = _anonymous_get(admin_client, body["url"], Range="bytes=0-")
    assert opening.status_code == 206
    assert opening.content == VIDEO
    assert opening.headers["content-range"] == f"bytes 0-{len(VIDEO) - 1}/{len(VIDEO)}"
    assert opening.headers["content-type"] == "video/mp4"
    assert opening.headers["accept-ranges"] == "bytes"
    assert opening.headers["cross-origin-resource-policy"] == "cross-origin"
    assert opening.headers["cache-control"] == "private, no-store"
    seek = _anonymous_get(admin_client, body["url"], Range="bytes=1000-1999")
    assert seek.status_code == 206
    assert seek.content == VIDEO[1000:2000]
    assert seek.headers["content-length"] == "1000"
    whole = _anonymous_get(admin_client, body["url"])
    assert whole.status_code == 200
    assert whole.content == VIDEO


def test_playback_url_streams_larger_than_one_chunk(
    admin_client: TestClient, project: Project, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("backend.api.files.common.STREAM_CHUNK_BYTES", 100)
    file_id = _upload(admin_client, project, "clip.webm", VIDEO, "video/webm")
    url = _mint(admin_client, project, file_id).json()["url"]

    response = _anonymous_get(admin_client, url, Range="bytes=50-1049")

    assert response.status_code == 206
    assert response.content == VIDEO[50:1050]


def test_unsatisfiable_range_is_416(admin_client: TestClient, project: Project) -> None:
    file_id = _upload(admin_client, project, "game.mp4", VIDEO, "video/mp4")
    url = _mint(admin_client, project, file_id).json()["url"]

    response = _anonymous_get(admin_client, url, Range=f"bytes={len(VIDEO)}-")

    assert response.status_code == 416
    assert response.headers["content-range"] == f"bytes */{len(VIDEO)}"


def test_generic_upload_is_played_as_its_named_media_type(
    admin_client: TestClient, project: Project
) -> None:
    file_id = _upload(admin_client, project, "broadcast.mp4", VIDEO, "application/octet-stream")

    minted = _mint(admin_client, project, file_id)

    assert minted.status_code == 200, minted.text
    assert minted.json()["content_type"] == "video/mp4"


def test_non_media_files_get_no_playback_url(admin_client: TestClient, project: Project) -> None:
    file_id = _upload(admin_client, project, "page.html", b"<script>1</script>", "text/html")

    response = _mint(admin_client, project, file_id)

    assert response.status_code == 422


def test_a_non_member_cannot_mint(
    admin_client: TestClient, normal_user: User, project: Project
) -> None:
    file_id = _upload(admin_client, project, "game.mp4", VIDEO, "video/mp4")
    admin_client.headers["Authorization"] = f"Bearer {_token_for(normal_user)}"

    response = _mint(admin_client, project, file_id)

    assert response.status_code == 404


def test_tampered_and_foreign_tokens_are_refused(
    admin_client: TestClient, project: Project
) -> None:
    file_id = _upload(admin_client, project, "game.mp4", VIDEO, "video/mp4")
    url = _mint(admin_client, project, file_id).json()["url"]
    token = url.removeprefix("/api/media/")
    signature = token.rsplit(".", 1)[1]
    tampered = token[: -len(signature)] + ("A" if signature[0] != "A" else "B") + signature[1:]
    secret = object_signing_secret()
    download = make_resource_download_token(
        "files/anything", tenant_id=project.tenant_id, secret=secret, expires_in_seconds=60
    )

    assert _anonymous_get(admin_client, f"/api/media/{tampered}").status_code == 403
    assert _anonymous_get(admin_client, f"/api/media/{download}").status_code == 403
    assert _anonymous_get(admin_client, f"/api/objects/{token}").status_code == 403
    assert _anonymous_get(admin_client, "/api/media/not-a-token").status_code == 403


def test_authenticated_content_route_streams_ranges(
    admin_client: TestClient, project: Project, admin_user: User, monkeypatch: pytest.MonkeyPatch
) -> None:
    file_id = _upload(admin_client, project, "game.mp4", VIDEO, "video/mp4")
    route = f"/api/projects/{project.id}/files/{file_id}/content"

    assert admin_user.tenant_id is None
    assert project.tenant_id is not None
    assert "X-Tenant-Id" not in admin_client.headers
    admin_client.cookies.set("access_token", _token_for(admin_user))
    admin_client.headers.pop("Authorization")
    file_or_404 = file_access.file_or_404

    def read_in_project_tenant(
        session: Session, project_id: uuid.UUID, file_id: uuid.UUID
    ) -> FileAsset:
        assert get_tenant_id() == project.tenant_id
        return file_or_404(session, project_id, file_id)

    monkeypatch.setattr(file_access, "file_or_404", read_in_project_tenant)

    opening = admin_client.get(route, headers={"Range": "bytes=0-"})
    seek = admin_client.get(route, headers={"Range": "bytes=-10"})
    whole = admin_client.get(route)

    assert opening.status_code == 206
    assert opening.content == VIDEO
    assert seek.status_code == 206
    assert seek.content == VIDEO[-10:]
    assert whole.status_code == 200
    assert whole.content == VIDEO
    assert whole.headers["content-length"] == str(len(VIDEO))
