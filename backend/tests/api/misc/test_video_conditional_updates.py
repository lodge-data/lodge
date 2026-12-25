"""Conditional video imports preserve concurrent human annotations."""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone

import pytest
from fastapi import HTTPException
from sqlalchemy import delete
from sqlmodel import Session, select

from backend.core.middleware.principal_context import AccessPrincipal, principal_scope
from backend.core.middleware.tenant_context import tenant_scope
from backend.core.ontology.branch_scope import selected_branch_scope
from backend.models.access.users import User
from backend.models.assets.provenance_operations import ORIGIN_HUMAN_AUTHORED, ProvenanceOperation
from backend.models.file_asset import FileAsset
from backend.models.project_branches import ProjectBranch, ProjectBranchChange
from backend.models.projects.projects import Project
from backend.models.video import VideoAsset, VideoWorkspace, VideoWorkspaceUpdate
from backend.modules.assets import AssetKind
from backend.modules.assets.video_workspace_updates import save_workspace_update
from backend.modules.permissions.members import add_member
from backend.modules.provenance.mutation_gateway import record_asset_state_write
from backend.tests.api.misc.test_video_promotion import _promote, _seed_video_file
from backend.tests.support.database_fixtures import DEFAULT_TEST_TENANT_ID

pytestmark = pytest.mark.integration


def test_stale_video_patch_preserves_manual_tags_and_allows_fresh_retry(
    admin_client, db_session, project, admin_user
):
    source = _seed_video_file(db_session, project, admin_user)
    promoted = _promote(admin_client, project.id, source.id)
    assert promoted.status_code == 200, promoted.text
    video = promoted.json()["assets"][0]["id"]
    opened = admin_client.post(f"/api/projects/{project.id}/video-workspaces/open-video/{video}")
    assert opened.status_code == 200, opened.text
    route = f"/api/video-workspaces/{opened.json()['id']}"
    before = admin_client.get(route).json()
    manual = {"id": str(uuid.uuid4()), "start_seconds": 1, "label": "Human observation"}
    written = admin_client.patch(route, json={"annotations": [manual]})
    assert written.status_code == 200, written.text
    human = written.json()
    model = {"id": str(uuid.uuid4()), "start_seconds": 2, "label": "Model proposal"}

    def operation_ids():
        return set(
            db_session.exec(
                select(ProvenanceOperation.id).where(
                    ProvenanceOperation.asset_id == uuid.UUID(opened.json()["id"])
                )
            ).all()
        )

    before_operations = operation_ids()
    rejected = admin_client.patch(
        route,
        json={
            "annotations": [model],
            "expected_updated_at": before["updated_at"],
            "name": "Stale replacement",
        },
    )
    assert rejected.status_code == 409, rejected.text
    assert operation_ids() == before_operations
    saved = admin_client.get(route).json()
    assert saved["annotations"] == human["annotations"]
    assert saved["name"] == before["name"]
    assert saved["updated_at"] == human["updated_at"]
    accepted = admin_client.patch(
        route,
        json={
            "annotations": [*saved["annotations"], model],
            "expected_updated_at": saved["updated_at"],
        },
    )
    assert accepted.status_code == 200, accepted.text
    assert [row["label"] for row in accepted.json()["annotations"]] == [
        "Human observation",
        "Model proposal",
    ]
    assert admin_client.get(route).json()["annotations"] == accepted.json()["annotations"]
    noop = admin_client.patch(route, json={"expected_updated_at": before["updated_at"]})
    assert noop.status_code == 200, noop.text
    assert noop.json()["updated_at"] == accepted.json()["updated_at"]


@pytest.fixture
def committed_workspace(engine, owner_engine):
    """Independent connections need rows outside the savepoint fixture."""
    with tenant_scope(DEFAULT_TEST_TENANT_ID), Session(owner_engine) as session:
        user = User(
            email=f"conditional-{uuid.uuid4()}@test.local",
            display_name="Conditional editor",
            tenant_id=DEFAULT_TEST_TENANT_ID,
        )
        session.add(user)
        session.flush()
        project = Project(
            name="Conditional video writes", owner_id=user.id, tenant_id=user.tenant_id
        )
        session.add(project)
        session.flush()
        add_member(session, project_id=project.id, user_id=user.id, role="admin")
        source = FileAsset(
            project_id=project.id,
            tenant_id=project.tenant_id,
            created_by=user.id,
            name="test.mp4",
            filename="test.mp4",
            content_type="video/mp4",
            size_bytes=1,
            blob_key=f"test/{uuid.uuid4()}",
        )
        session.add(source)
        session.flush()
        video = VideoAsset(
            project_id=project.id,
            tenant_id=project.tenant_id,
            created_by=user.id,
            source_file_id=source.id,
            name="Test",
            content_type="video/mp4",
            size_bytes=1,
        )
        session.add(video)
        session.flush()
        workspace = VideoWorkspace(
            project_id=project.id,
            tenant_id=project.tenant_id,
            video_id=video.id,
            name="Test workspace",
        )
        session.add(workspace)
        session.commit()
        identifiers = workspace.id, project.id, user.id
    try:
        with (
            tenant_scope(DEFAULT_TEST_TENANT_ID),
            principal_scope(AccessPrincipal("user", str(identifiers[2]))),
        ):
            yield identifiers[0]
    finally:
        with Session(owner_engine) as session:
            session.exec(delete(Project).where(Project.id == identifiers[1]))
            session.exec(delete(User).where(User.id == identifiers[2]))
            session.commit()


def _record_write(session, row):
    record_asset_state_write(
        session,
        target_kind=AssetKind.VIDEO_WORKSPACE,
        target_id=row.id,
        project_id=row.project_id,
        tenant_id=row.tenant_id,
        actor_id=session.get(Project, row.project_id).owner_id,
        operation_type="user_edit",
        tool_name="video_workspace.patch",
        unit_key="asset:whole",
        locator={},
        origin_class=ORIGIN_HUMAN_AUTHORED,
    )


def test_conditional_write_rejects_an_intervening_committed_editor(engine, committed_workspace):
    with Session(engine) as stale, Session(engine) as editor:
        old = stale.get(VideoWorkspace, committed_workspace)
        expected = old.updated_at
        latest = editor.get(VideoWorkspace, committed_workspace)
        _record_write(editor, latest)
        save_workspace_update(
            editor,
            latest,
            VideoWorkspaceUpdate(
                annotations=[
                    {
                        "id": str(uuid.uuid4()),
                        "start_seconds": 1,
                        "label": "Concurrent human edit",
                    }
                ]
            ),
        )
        editor.commit()
        _record_write(stale, old)
        try:
            save_workspace_update(
                stale,
                old,
                VideoWorkspaceUpdate(
                    name="Stale replacement",
                    expected_updated_at=expected,
                ),
            )
        except HTTPException as error:
            assert error.status_code == 409
        else:
            assert False, "A stale conditional save must reject the intervening editor"
        assert (
            stale.get(VideoWorkspace, committed_workspace).annotations_json[0]["label"]
            == "Concurrent human edit"
        )
        assert stale.get(VideoWorkspace, committed_workspace).name == "Test workspace"


def test_conditional_write_changes_only_requested_fields(engine, committed_workspace):
    with Session(engine) as session:
        row = session.get(VideoWorkspace, committed_workspace)
        expected = row.updated_at
        _record_write(session, row)
        save_workspace_update(
            session,
            row,
            VideoWorkspaceUpdate(
                name="Edited",
                expected_updated_at=expected,
            ),
        )
        session.commit()
        assert row.name == "Edited"
        assert row.updated_at != expected
        assert row.annotations_json == []
        assert row.transcript_text == ""


def test_conditional_timestamp_accepts_equivalent_utc_offset(engine, committed_workspace):
    with Session(engine) as session:
        current = session.get(VideoWorkspace, committed_workspace)
        expected = current.updated_at.replace(tzinfo=timezone.utc).astimezone(
            timezone(timedelta(hours=5, minutes=30))
        )
        _record_write(session, current)
        save_workspace_update(
            session,
            current,
            VideoWorkspaceUpdate(
                name="Offset match",
                expected_updated_at=expected,
            ),
        )
        session.commit()
        assert current.name == "Offset match"


def test_conditional_patch_stays_inside_selected_branch(
    admin_client, db_session, project, admin_user
):
    branch = ProjectBranch(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name="Video edits",
        clock_at=datetime.now(timezone.utc),
        status="active",
    )
    db_session.add(branch)
    db_session.flush()
    branch_id, project_id = branch.id, project.id
    with selected_branch_scope(branch_id):
        source = _seed_video_file(db_session, project, admin_user)
        source_id = source.id
    headers = {"X-Lodge-Branch-Id": str(branch_id)}
    promoted = admin_client.post(
        f"/api/projects/{project_id}/files/{source_id}/promote", headers=headers
    )
    assert promoted.status_code == 200, promoted.text
    video_id = promoted.json()["assets"][0]["id"]
    opened = admin_client.post(
        f"/api/projects/{project_id}/video-workspaces/open-video/{video_id}", headers=headers
    )
    assert opened.status_code == 200, opened.text
    route = f"/api/video-workspaces/{opened.json()['id']}"
    saved = admin_client.patch(
        route,
        headers=headers,
        json={"name": "Branch edit", "expected_updated_at": opened.json()["updated_at"]},
    )
    assert saved.status_code == 200, saved.text
    assert admin_client.get(route, headers=headers).json()["name"] == "Branch edit"
    assert admin_client.get(route).status_code == 404
    with selected_branch_scope(branch_id):
        db_session.expire_all()
        row = db_session.get(VideoWorkspace, uuid.UUID(opened.json()["id"]))
        assert row.project_branch_id == branch_id
        change = db_session.exec(
            select(ProjectBranchChange).where(
                ProjectBranchChange.project_id == project_id,
                ProjectBranchChange.branch_id == branch_id,
                ProjectBranchChange.resource_id == row.id,
            )
        ).one()
        assert change.display_name == "Branch edit"
