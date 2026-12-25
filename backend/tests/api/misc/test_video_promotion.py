"""Promotion and workspace behavior for governed video assets."""

from __future__ import annotations

import uuid
from datetime import datetime, timezone

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session, select

from backend.core.agent.video_workspace import ControlVideoWorkspaceTool
from backend.core.auth.base import AuthUser
from backend.core.middleware.principal_context import AccessPrincipal, principal_scope
from backend.core.middleware.tenant_context import tenant_scope
from backend.core.ontology.branch_scope import selected_branch_scope
from backend.models.access.users import User
from backend.models.assets.edges import AssetEdge
from backend.models.file_asset import FileAsset
from backend.models.knowledge.entities import Entity
from backend.models.project_branches import ProjectBranch
from backend.models.projects.projects import Project
from backend.models.video import VideoAnnotation, VideoAsset
from backend.modules.assets import AssetKind
from backend.modules.assets.video_annotation_links import validate_annotation_entity_links
from backend.modules.project_branches.copy_on_write import ensure_working_copy
from backend.tests.support.guest_access import define_dimension, grant_principal, restrict_entity

pytestmark = pytest.mark.integration


def test_video_marker_links_round_trip_and_reject_other_projects(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    admin_user: User,
    session_factory,
) -> None:
    file_asset = _seed_video_file(db_session, project, admin_user)
    video_id = _promote(admin_client, project.id, file_asset.id).json()["assets"][0]["id"]
    workspace_id = admin_client.post(
        f"/api/projects/{project.id}/video-workspaces/open-video/{video_id}"
    ).json()["id"]
    other = Project(name="Other project", owner_id=admin_user.id, tenant_id=project.tenant_id)
    db_session.add(other)
    db_session.flush()
    linked = Entity(
        project_id=project.id,
        tenant_id=project.tenant_id,
        entity_type="event",
        canonical_name="Observation",
    )
    foreign = Entity(
        project_id=other.id,
        tenant_id=project.tenant_id,
        entity_type="event",
        canonical_name="Restricted",
    )
    db_session.add_all([linked, foreign])
    db_session.commit()
    annotation = {"start_seconds": 12.5, "label": "Model proposal", "entity_id": str(linked.id)}
    route = f"/api/video-workspaces/{workspace_id}"
    saved = admin_client.patch(route, json={"annotations": [annotation]})
    assert saved.status_code == 200, saved.text
    assert admin_client.get(route).json()["annotations"][0]["entity_id"] == str(linked.id)
    tool = ControlVideoWorkspaceTool(
        session_factory,
        project.id,
        admin_user.id,
        workspace_id,
        AuthUser(
            user_id=str(admin_user.id),
            email=admin_user.email,
            display_name="Admin",
            is_admin=True,
            tenant_id=project.tenant_id,
        ),
    )

    def run_tool(args):
        with (
            tenant_scope(project.tenant_id),
            principal_scope(AccessPrincipal("user", str(admin_user.id))),
        ):
            return tool._execute_sync(args)

    saved_marker = admin_client.get(route).json()["annotations"][0]
    result = run_tool({"action": "upsert_annotation", "annotation": saved_marker})
    assert result["annotation_count"] == 1
    with pytest.raises(ValueError, match="Linked record not found"):
        run_tool(
            {
                "action": "upsert_annotation",
                "annotation": {**saved_marker, "entity_id": str(foreign.id)},
            }
        )
    restricted = Entity(
        project_id=project.id,
        tenant_id=project.tenant_id,
        entity_type="event",
        canonical_name="Restricted observation",
    )
    db_session.add(restricted)
    db_session.commit()
    restricted_id = restricted.id
    defined = define_dimension(db_session, project, "team", ["investigators"])
    restrict_entity(db_session, defined, restricted_id, "investigators")
    db_session.commit()
    hidden_marker = {**saved_marker, "entity_id": str(restricted_id)}
    blocked = admin_client.patch(route, json={"annotations": [hidden_marker]})
    assert blocked.status_code == 422, blocked.text
    with pytest.raises(ValueError, match="Linked record not found"):
        run_tool({"action": "upsert_annotation", "annotation": hidden_marker})
    grant_principal(
        db_session, defined, AccessPrincipal("user", str(admin_user.id)), "investigators"
    )
    db_session.commit()
    allowed = admin_client.patch(route, json={"annotations": [hidden_marker]})
    assert allowed.status_code == 200, allowed.text
    assert run_tool({"action": "upsert_annotation", "annotation": hidden_marker})
    restored = admin_client.patch(route, json={"annotations": [saved_marker]})
    assert restored.status_code == 200, restored.text
    archived = Entity(
        project_id=project.id,
        tenant_id=project.tenant_id,
        entity_type="event",
        canonical_name="Archived event",
        archived_at=datetime.now(timezone.utc),
    )
    branch = ProjectBranch(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name="Draft observations",
        clock_at=datetime.now(timezone.utc),
        status="active",
    )
    db_session.add_all([archived, branch])
    db_session.flush()
    draft = Entity(
        project_id=project.id,
        tenant_id=project.tenant_id,
        project_branch_id=branch.id,
        entity_type="event",
        canonical_name="Draft event",
    )
    with selected_branch_scope(branch.id):
        db_session.add(draft)
        db_session.commit()
        draft_id = draft.id
        ensure_working_copy(
            db_session,
            linked,
            resource_kind="entity",
            display_name=linked.canonical_name,
            actor_id=admin_user.id,
        )
        db_session.commit()
        validate_annotation_entity_links(
            db_session, project.id, [VideoAnnotation.model_validate(annotation)], tool._auth_user
        )
    for entity_id in (foreign.id, archived.id, draft_id, uuid.uuid4()):
        rejected = admin_client.patch(
            route, json={"annotations": [{**annotation, "entity_id": str(entity_id)}]}
        )
        assert rejected.status_code == 422, rejected.text
        assert "Linked record not found" in rejected.json()["detail"]
    assert admin_client.get(route).json()["annotations"][0]["entity_id"] == str(linked.id)


def _seed_video_file(session: Session, project: Project, user: User) -> FileAsset:
    file_asset = FileAsset(
        project_id=project.id,
        tenant_id=project.tenant_id,
        created_by=user.id,
        name="briefing.mp4",
        filename="briefing.mp4",
        content_type="video/mp4",
        size_bytes=11,
        blob_key=f"test-files/{uuid.uuid4()}/briefing.mp4",
    )
    session.add(file_asset)
    session.commit()
    session.refresh(file_asset)
    return file_asset


def _promote(client: TestClient, project_id: uuid.UUID, file_id: uuid.UUID):
    return client.post(f"/api/projects/{project_id}/files/{file_id}/promote")


def _promotion_edges(session: Session, file_id: uuid.UUID) -> list[AssetEdge]:
    return list(
        session.scalars(
            select(AssetEdge).where(
                AssetEdge.upstream_kind == AssetKind.FILE.value,
                AssetEdge.upstream_id == file_id,
                AssetEdge.downstream_kind == AssetKind.VIDEO.value,
            )
        ).all()
    )


def test_video_registers_semantic_asset_without_loading_full_blob(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    admin_user: User,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    file_asset = _seed_video_file(db_session, project, admin_user)

    def _unexpected_blob_read(*_args, **_kwargs):
        raise AssertionError("video promotion must not load the complete blob")

    monkeypatch.setattr("backend.api.files.promote.read_blob", _unexpected_blob_read)
    response = _promote(admin_client, project.id, file_asset.id)

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["target_kind"] == "video"
    assert body["status"] == "created"
    video_id = uuid.UUID(body["assets"][0]["id"])
    db_session.expire_all()
    video = db_session.get(VideoAsset, video_id)
    assert video is not None
    assert video.source_file_id == file_asset.id
    assert video.size_bytes == file_asset.size_bytes
    assert len(_promotion_edges(db_session, file_asset.id)) == 1

    repeated = _promote(admin_client, project.id, file_asset.id)
    assert repeated.status_code == 200, repeated.text
    assert repeated.json()["status"] == "existing"
    assert repeated.json()["assets"][0]["id"] == str(video_id)


def test_video_promotion_is_idempotent_inside_a_project_branch(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    admin_user: User,
) -> None:
    branch = ProjectBranch(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name="Video promotion branch",
        clock_at=datetime.now(timezone.utc),
        status="active",
    )
    db_session.add(branch)
    db_session.flush()
    branch_id = branch.id
    project_id = project.id
    with selected_branch_scope(branch_id):
        file_asset = _seed_video_file(db_session, project, admin_user)
        file_id = file_asset.id

    headers = {"X-Lodge-Branch-Id": str(branch_id)}
    first = admin_client.post(
        f"/api/projects/{project_id}/files/{file_id}/promote", headers=headers
    )
    second = admin_client.post(
        f"/api/projects/{project_id}/files/{file_id}/promote", headers=headers
    )

    assert first.status_code == 200, first.text
    assert first.json()["status"] == "created"
    assert second.status_code == 200, second.text
    assert second.json()["status"] == "existing"
    assert second.json()["assets"][0]["id"] == first.json()["assets"][0]["id"]
    with selected_branch_scope(branch_id):
        db_session.expire_all()
        video = db_session.get(VideoAsset, uuid.UUID(first.json()["assets"][0]["id"]))
        assert video is not None
        assert video.project_branch_id == branch_id


def test_video_workspace_preserves_transcript_and_time_ranges(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    admin_user: User,
) -> None:
    file_asset = _seed_video_file(db_session, project, admin_user)
    promoted = _promote(admin_client, project.id, file_asset.id)
    video_id = promoted.json()["assets"][0]["id"]

    metadata = admin_client.patch(
        f"/api/projects/{project.id}/videos/{video_id}",
        json={"duration_seconds": 60.5, "width": 1920, "height": 1080},
    )
    assert metadata.status_code == 200, metadata.text

    opened = admin_client.post(f"/api/projects/{project.id}/video-workspaces/open-video/{video_id}")
    assert opened.status_code == 200, opened.text
    workspace_id = opened.json()["id"]

    annotation_id = str(uuid.uuid4())
    transcript = "Speaker one: complete transcript.\nSpeaker two: no truncation."
    updated = admin_client.patch(
        f"/api/video-workspaces/{workspace_id}",
        json={
            "transcript_text": transcript,
            "annotations": [
                {
                    "id": annotation_id,
                    "start_seconds": 10.25,
                    "end_seconds": 12.75,
                    "label": "Roofline activity",
                    "note": "Review the object at the right edge.",
                }
            ],
        },
    )
    assert updated.status_code == 200, updated.text
    assert updated.json()["transcript_text"] == transcript
    assert updated.json()["annotations"][0]["id"] == annotation_id

    listed = admin_client.get("/api/video-workspaces", params={"project_id": str(project.id)})
    assert listed.status_code == 200, listed.text
    assert listed.json()[0]["has_transcript"] is True
    assert listed.json()[0]["annotation_count"] == 1
    assert "transcript_text" not in listed.json()[0]

    invalid = admin_client.patch(
        f"/api/video-workspaces/{workspace_id}",
        json={
            "annotations": [
                {
                    "start_seconds": 61,
                    "label": "Outside duration",
                }
            ]
        },
    )
    assert invalid.status_code == 422

    reopened = admin_client.post(
        f"/api/projects/{project.id}/video-workspaces/open-video/{video_id}"
    )
    assert reopened.status_code == 200, reopened.text
    assert reopened.json()["id"] == workspace_id


def test_video_listings_are_bounded_and_summarize_empty_workspaces(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    admin_user: User,
) -> None:
    """The pickers read these two routes, so both take a bound, and the
    workspace summary measures an empty transcript/annotation set in SQL
    rather than by hydrating the columns."""

    video_ids: list[str] = []
    for _ in range(3):
        file_asset = _seed_video_file(db_session, project, admin_user)
        promoted = _promote(admin_client, project.id, file_asset.id)
        assert promoted.status_code == 200, promoted.text
        video_ids.append(promoted.json()["assets"][0]["id"])

    listed = admin_client.get(f"/api/projects/{project.id}/videos")
    assert listed.status_code == 200, listed.text
    assert len(listed.json()) == 3

    bounded = admin_client.get(f"/api/projects/{project.id}/videos", params={"limit": 2})
    assert bounded.status_code == 200, bounded.text
    assert len(bounded.json()) == 2

    assert (
        admin_client.get(f"/api/projects/{project.id}/videos", params={"limit": 0}).status_code
        == 422
    )

    for video_id in video_ids:
        opened = admin_client.post(
            f"/api/projects/{project.id}/video-workspaces/open-video/{video_id}"
        )
        assert opened.status_code == 200, opened.text

    workspaces = admin_client.get("/api/video-workspaces", params={"project_id": str(project.id)})
    assert workspaces.status_code == 200, workspaces.text
    rows = workspaces.json()
    assert len(rows) == 3
    for row in rows:
        assert row["has_transcript"] is False
        assert row["annotation_count"] == 0

    bounded_workspaces = admin_client.get(
        "/api/video-workspaces",
        params={"project_id": str(project.id), "limit": 1},
    )
    assert bounded_workspaces.status_code == 200, bounded_workspaces.text
    assert len(bounded_workspaces.json()) == 1
