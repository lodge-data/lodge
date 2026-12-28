"""Published apps expose full member capabilities (videos, uploads, pipelines)
under the authenticated member's live project permissions, never anonymously."""

from __future__ import annotations

import hashlib
import uuid

import pytest

from backend.api.files import upload_finalization as upload_finalization_api
from backend.api.managed_pipelines import app_runs as pipeline_app_runs_api
from backend.models.assets.folders import AssetFolder
from backend.models.base import utcnow
from backend.models.file_asset import FileAsset
from backend.models.pipelines import ManagedPipelineDefinition, ManagedPipelineTrigger
from backend.models.video import VideoAsset
from backend.models.video_storyboards import VideoStoryboard
from backend.modules.object_storage import get_object_storage, project_storage_scope
from backend.modules.permissions.members import add_member, remove_member
from backend.tests.api.access.test_public_app_organization_access import (
    _credential,
    _lodge,
    _member,
    _organization_app,
)
from backend.tests.api.operations.test_public_app_operational_runtime import (
    operational_project as operational_project,
)
from backend.tests.support.database_fixtures import DEFAULT_TEST_TENANT_ID
from backend.tests.support.guest_access import owner_role

pytestmark = pytest.mark.integration


@pytest.fixture
def member_app(publisher, db_session, operational_project):
    publisher.headers["X-Tenant-Id"] = str(DEFAULT_TEST_TENANT_ID)
    workspace, link = _organization_app(publisher, operational_project, mode="organization")
    user = _member(db_session)
    add_member(db_session, project_id=operational_project.id, user_id=user.id, role="editor")
    db_session.commit()
    headers = _credential(publisher, user, link, host="testserver")
    return workspace, link, user, headers


def test_public_app_videos_and_storyboards_require_member_and_respect_project_scope(
    visitor,
    db_session,
    operational_project,
    admin_user,
    member_app,
):
    _, link, user, headers = member_app
    storage = get_object_storage()
    file_id = uuid.uuid4()
    video_key = f"projects/{operational_project.id}/files/{file_id}.mp4"
    sheet_key = f"projects/{operational_project.id}/storyboards/{file_id}.bin"
    jpeg_bytes = b"\xff\xd8\xff\xe0test-storyboard-jpeg\xff\xd9"
    with project_storage_scope(operational_project.tenant_id, operational_project.id):
        storage.put(video_key, b"fake-mp4-bytes", content_type="video/mp4")
        storage.put(sheet_key, jpeg_bytes, content_type="application/octet-stream")
    file_asset = FileAsset(
        id=file_id,
        tenant_id=operational_project.tenant_id,
        project_id=operational_project.id,
        name="game.mp4",
        filename="game.mp4",
        content_type="video/mp4",
        size_bytes=14,
        blob_key=video_key,
        created_by=admin_user.id,
    )
    video = VideoAsset(
        tenant_id=operational_project.tenant_id,
        project_id=operational_project.id,
        name="Game Film",
        source_file_id=file_asset.id,
        content_type="video/mp4",
        size_bytes=14,
        created_by=admin_user.id,
    )
    storyboard = VideoStoryboard(
        tenant_id=operational_project.tenant_id,
        project_id=operational_project.id,
        file_id=file_asset.id,
        source_key=video_key,
        status="ready",
        blob_key=sheet_key,
        manifest={
            "status": "ready",
            "version": 1,
            "tile_width": 160,
            "tile_height": 90,
            "columns": 2,
            "rows": 2,
            "times": [0.0],
            "sheet_count": 1,
            "overview": [0],
            "sheets": [[0, len(jpeg_bytes)]],
        },
    )
    db_session.add_all([file_asset, video, storyboard])
    db_session.commit()

    # Unauthenticated and raw Lodge tokens are refused with 401.
    for bad_headers in ({}, _lodge(user)):
        assert (
            visitor.get(f"/api/public-apps/{link}/videos", headers=bad_headers).status_code == 401
        )
        assert (
            visitor.get(
                f"/api/public-apps/{link}/videos/{video.id}", headers=bad_headers
            ).status_code
            == 401
        )
        assert (
            visitor.get(
                f"/api/public-apps/{link}/files/{file_asset.id}/storyboard", headers=bad_headers
            ).status_code
            == 401
        )

    listed = visitor.get(f"/api/public-apps/{link}/videos", headers=headers)
    assert listed.status_code == 200, listed.text
    assert [row["id"] for row in listed.json()] == [str(video.id)]
    assert "no-store" in listed.headers["cache-control"]

    single = visitor.get(f"/api/public-apps/{link}/videos/{video.id}", headers=headers)
    assert single.status_code == 200, single.text
    assert single.json()["source_file_id"] == str(file_asset.id)

    sb = visitor.get(f"/api/public-apps/{link}/files/{file_asset.id}/storyboard", headers=headers)
    assert sb.status_code == 200, sb.text
    assert sb.json()["status"] == "ready"
    assert "no-store" in sb.headers["cache-control"]

    sheet = visitor.get(
        f"/api/public-apps/{link}/files/{file_asset.id}/storyboard/0", headers=headers
    )
    assert sheet.status_code == 200, sheet.text
    assert sheet.content == jpeg_bytes
    assert sheet.headers["content-type"] == "image/jpeg"
    assert "no-store" in sheet.headers["cache-control"]

    # Revoking project membership immediately denies further video access.
    remove_member(db_session, project_id=operational_project.id, user_id=user.id)
    db_session.commit()
    assert visitor.get(f"/api/public-apps/{link}/videos", headers=headers).status_code == 404


def test_public_app_chunked_upload_direct_upload_and_video_promotion(
    visitor,
    db_session,
    operational_project,
    member_app,
    monkeypatch,
):
    _, link, user, headers = member_app
    queued: list[str] = []
    monkeypatch.setattr(
        "backend.workers.documents.file_upload.finalize_file_upload.send",
        lambda session_id, _branch: queued.append(session_id),
    )

    # Unauthenticated upload attempts are refused.
    assert visitor.get(f"/api/public-apps/{link}/files/upload/limits").status_code == 401
    assert (
        visitor.post(
            f"/api/public-apps/{link}/files/upload/sessions",
            json={"filename": "clip.mp4", "content_type": "video/mp4", "size_bytes": 10},
        ).status_code
        == 401
    )

    limits = visitor.get(f"/api/public-apps/{link}/files/upload/limits", headers=headers)
    assert limits.status_code == 200, limits.text
    assert limits.json()["chunk_bytes"] > 0

    payload = b"0123456789abcdef" * 4
    digest = hashlib.sha256(payload).hexdigest()
    created = visitor.post(
        f"/api/public-apps/{link}/files/upload/sessions",
        json={"filename": "game.mp4", "content_type": "video/mp4", "size_bytes": len(payload)},
        headers=headers,
    )
    assert created.status_code == 201, created.text
    session_id = created.json()["id"]

    listed = visitor.get(f"/api/public-apps/{link}/files/upload/sessions", headers=headers)
    assert listed.status_code == 200, listed.text
    assert session_id in {row["id"] for row in listed.json()}

    put_chunk = visitor.put(
        f"/api/public-apps/{link}/files/upload/sessions/{session_id}/chunks/0",
        content=payload,
        headers={
            **headers,
            "Content-Type": "application/octet-stream",
            "X-Lodge-SHA256": digest,
        },
    )
    assert put_chunk.status_code == 200, put_chunk.text
    assert put_chunk.json()["received_bytes"] == len(payload)

    checksums = visitor.get(
        f"/api/public-apps/{link}/files/upload/sessions/{session_id}/checksums",
        headers=headers,
    )
    assert checksums.status_code == 200, checksums.text
    assert checksums.json() == [digest]

    with owner_role(db_session):
        now = utcnow()
        folder = AssetFolder(
            id=uuid.uuid4(),
            tenant_id=operational_project.tenant_id,
            project_id=operational_project.id,
            name="Game Film",
            created_by=user.id,
            created_at=now,
            updated_at=now,
        )
        db_session.add(folder)
        db_session.commit()

    finalized = visitor.post(
        f"/api/public-apps/{link}/files/upload/sessions/{session_id}/finalize",
        headers={**headers, "X-Lodge-Library-Folder": str(folder.id)},
    )
    assert finalized.status_code == 202, finalized.text
    assert finalized.json()["status"] == "finalizing"
    assert queued == [session_id]

    # Cancel a second open upload session -> 204 No Content.
    second = visitor.post(
        f"/api/public-apps/{link}/files/upload/sessions",
        json={"filename": "cancel.mp4", "content_type": "video/mp4", "size_bytes": 16},
        headers=headers,
    )
    assert second.status_code == 201, second.text
    cancelled = visitor.delete(
        f"/api/public-apps/{link}/files/upload/sessions/{second.json()['id']}",
        headers=headers,
    )
    assert cancelled.status_code == 204, cancelled.text

    # Direct file upload + promote to VideoAsset.
    uploaded = visitor.post(
        f"/api/public-apps/{link}/files/upload",
        files={"file": ("direct.mp4", b"fake-mp4-data", "video/mp4")},
        headers=headers,
    )
    assert uploaded.status_code == 200, uploaded.text
    uploaded_id = uploaded.json()["id"]

    promoted = visitor.post(
        f"/api/public-apps/{link}/files/{uploaded_id}/promote",
        params={"defer_processing": "true"},
        headers={**headers, "X-Lodge-Library-Folder": str(folder.id)},
    )
    assert promoted.status_code == 200, promoted.text
    assert promoted.json()["target_kind"] == "video"
    assert promoted.json()["status"] == "created"
    assert len(promoted.json()["assets"]) == 1
    assert upload_finalization_api.router is not None


def test_public_app_pipeline_triggers_runs_and_cancel(
    visitor,
    db_session,
    operational_project,
    admin_user,
    member_app,
    monkeypatch,
):
    _, link, _user, headers = member_app
    enqueued: list[uuid.UUID] = []
    monkeypatch.setattr(
        pipeline_app_runs_api,
        "enqueue_managed_pipeline_advance",
        lambda **kwargs: enqueued.append(kwargs["run_id"]),
    )
    monkeypatch.setattr(pipeline_app_runs_api, "set_run_cancel_flag", lambda _id: None)
    monkeypatch.setattr(pipeline_app_runs_api, "is_run_cancel_requested", lambda _id: True)

    with owner_role(db_session):
        definition = ManagedPipelineDefinition(
            tenant_id=operational_project.tenant_id,
            project_id=operational_project.id,
            name="Process Game",
            triggers_enabled=True,
            created_by=admin_user.id,
        )
        db_session.add(definition)
        db_session.flush()
        trigger = ManagedPipelineTrigger(
            tenant_id=operational_project.tenant_id,
            project_id=operational_project.id,
            definition_id=definition.id,
            trigger_type="webhook",
            trigger_key="add_game",
            display_name="Add game",
            enabled=True,
            config={
                "allow_app_runs": True,
                "payload_schema": {
                    "type": "object",
                    "properties": {"espn_url": {"type": "string"}},
                    "required": ["espn_url"],
                },
            },
        )
        db_session.add(trigger)
        db_session.commit()

    # Unauthenticated callers are refused.
    assert visitor.get(f"/api/public-apps/{link}/pipeline-triggers").status_code == 401
    assert visitor.get(f"/api/public-apps/{link}/pipeline-runs").status_code == 401

    triggers = visitor.get(f"/api/public-apps/{link}/pipeline-triggers", headers=headers)
    assert triggers.status_code == 200, triggers.text
    assert [row["trigger_key"] for row in triggers.json()] == ["add_game"]

    started = visitor.post(
        f"/api/public-apps/{link}/pipeline-triggers/{definition.id}/add_game/runs",
        json={"payload": {"espn_url": "https://www.espn.com/womens-college-basketball/game/_/gameId/401"}},
        headers=headers,
    )
    assert started.status_code == 202, started.text
    run_id = started.json()["id"]
    assert uuid.UUID(run_id) in enqueued

    listed = visitor.get(f"/api/public-apps/{link}/pipeline-runs", headers=headers)
    assert listed.status_code == 200, listed.text
    assert [row["id"] for row in listed.json()] == [run_id]

    detail = visitor.get(f"/api/public-apps/{link}/pipeline-runs/{run_id}", headers=headers)
    assert detail.status_code == 200, detail.text
    assert detail.json()["id"] == run_id

    cancelled = visitor.post(
        f"/api/public-apps/{link}/pipeline-runs/{run_id}/cancel",
        headers=headers,
    )
    assert cancelled.status_code == 202, cancelled.text
    assert cancelled.json() == {"status": "cancel_requested"}


def test_public_app_allowlisted_fetch_requires_member_and_respects_egress(
    visitor,
    member_app,
    monkeypatch,
):
    from types import SimpleNamespace

    from backend.api.workspaces import app as app_workspaces_api

    _, link, _user, headers = member_app
    assert (
        visitor.post(
            f"/api/public-apps/{link}/app-workspaces/fetch",
            json={"url": "https://site.api.espn.com/apis/site/v2/sports/basketball"},
        ).status_code
        == 401
    )

    seen: list[str] = []

    def fake_fetch(_session_factory, _project_id, *, url, **_kwargs):
        seen.append(url)
        return SimpleNamespace(
            status=200,
            url=url,
            headers={"content-type": "application/json"},
            body='{"ok":true}',
            truncated=False,
        )

    monkeypatch.setattr(app_workspaces_api, "app_fetch", fake_fetch)
    resp = visitor.post(
        f"/api/public-apps/{link}/app-workspaces/fetch",
        json={"url": "https://site.api.espn.com/apis/site/v2/sports/basketball"},
        headers=headers,
    )
    assert resp.status_code == 200, resp.text
    assert resp.json()["body"] == '{"ok":true}'
    assert seen == ["https://site.api.espn.com/apis/site/v2/sports/basketball"]
