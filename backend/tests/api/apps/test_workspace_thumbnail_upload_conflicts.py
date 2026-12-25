"""Workspace captures across a branch merge, and duplicate uploads.

The capture target ``(workspace_kind, workspace_id)`` is unique across every
branch. A merge promotes a branch-created workspace to Main under its own id,
so it must take the capture with it; otherwise the next upload from Main
cannot see the branch row and inserts a second one for the same key.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone
from unittest.mock import MagicMock

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import event, text, update
from sqlmodel import Session, col, select

from backend.core.ontology.branch_scope import selected_branch_scope
from backend.models.access.users import User
from backend.models.projects.projects import Project
from backend.models.workspaces.app import AppWorkspace
from backend.models.workspaces.thumbnails import WorkspaceThumbnail
from backend.modules.app_workspaces.service import create_app_workspace
from backend.tests.api.apps.test_workspace_thumbnails_api import JPEG, _stale_app_workspace
from backend.tests.integration.branches.branch_merge_helpers import commit_kinds, merge, new_branch

pytestmark = pytest.mark.integration


def _thumbnail_rows(db_session: Session, workspace_id: uuid.UUID) -> list[WorkspaceThumbnail]:
    db_session.expire_all()
    return list(
        db_session.exec(
            select(WorkspaceThumbnail)
            .where(WorkspaceThumbnail.workspace_id == workspace_id)
            .execution_options(include_all_project_branches=True)
        ).all()
    )


def _upload(client: TestClient, workspace_id: uuid.UUID, stamp: str, width: int = 0):
    return client.post(
        f"/api/workspace-thumbnails/app/{workspace_id}",
        params={"source_updated_at": stamp, "width": width},
        content=JPEG,
        headers={"Content-Type": "image/jpeg"},
    )


def _pending_ids(client: TestClient) -> set[str]:
    return {item["workspace_id"] for item in client.get("/api/workspace-thumbnails/pending").json()}


def test_merge_moves_capture_with_promoted_workspace(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    admin_user: User,
) -> None:
    branch = new_branch(db_session, project)
    with selected_branch_scope(branch.id):
        workspace = create_app_workspace(
            db_session,
            project_id=project.id,
            tenant_id=project.tenant_id,
            actor_id=admin_user.id,
            name="Merged capture target",
        )
        db_session.commit()
        workspace_id = workspace.id

    long_ago = (datetime.now(timezone.utc) - timedelta(hours=3)).isoformat()
    assert _upload(admin_client, workspace_id, long_ago).status_code == 204
    assert [row.project_branch_id for row in _thumbnail_rows(db_session, workspace_id)] == [
        branch.id
    ]

    commit_kinds(db_session, branch, {"app_workspace"})
    merge(db_session, branch)

    merged = db_session.exec(
        select(AppWorkspace)
        .where(AppWorkspace.id == workspace_id)
        .execution_options(include_all_project_branches=True)
    ).one()
    assert merged.project_branch_id is None
    assert [row.project_branch_id for row in _thumbnail_rows(db_session, workspace_id)] == [None]

    # The merge edit makes the capture stale; recapturing it from Main updates
    # the one row and clears the workspace from the feed.
    db_session.execute(
        update(AppWorkspace)
        .where(col(AppWorkspace.id) == workspace_id)
        .values(updated_at=datetime.now(timezone.utc) - timedelta(hours=1))
    )
    db_session.commit()
    pending = [
        item
        for item in admin_client.get("/api/workspace-thumbnails/pending").json()
        if item["workspace_id"] == str(workspace_id)
    ]
    assert len(pending) == 1 and pending[0]["project_branch_id"] is None

    upload = _upload(admin_client, workspace_id, pending[0]["source_updated_at"], 800)
    assert upload.status_code == 204, upload.text
    rows = _thumbnail_rows(db_session, workspace_id)
    assert [(row.project_branch_id, row.width) for row in rows] == [(None, 800)]
    assert str(workspace_id) not in _pending_ids(admin_client)


def test_capture_held_by_another_branch_is_refused_not_moved(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
) -> None:
    """The upload never relabels a row across branches: that is the merge's
    job. A capture stranded on another branch is a 409, not a 500."""

    branch = new_branch(db_session, project)
    workspace = _stale_app_workspace(db_session, project)
    now = datetime.now(timezone.utc)
    db_session.execute(
        text(
            "INSERT INTO workspace_thumbnails (id, created_at, updated_at, tenant_id, "
            "project_id, project_branch_id, workspace_kind, workspace_id, object_key, "
            "content_type, width, height, source_updated_at, captured_at) VALUES "
            "(:id, :now, :now, :tenant, :project, :branch, 'app', :workspace, "
            "'stranded', 'image/jpeg', 1, 1, :now, :now)"
        ),
        {
            "id": uuid.uuid4(),
            "now": now,
            "tenant": project.tenant_id,
            "project": project.id,
            "branch": branch.id,
            "workspace": workspace.id,
        },
    )
    db_session.commit()

    response = _upload(admin_client, workspace.id, workspace.updated_at.isoformat(), 1440)
    assert response.status_code == 409, response.text
    rows = _thumbnail_rows(db_session, workspace.id)
    assert [(row.project_branch_id, row.object_key) for row in rows] == [
        (branch.id, "stranded")
    ]


def test_concurrent_duplicate_upload_updates_instead_of_500(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
) -> None:
    """Two snapshotter posts for one workspace can both see no capture and
    both insert. Simulate the loser: a competing capture lands immediately
    before this request's own INSERT reaches the database."""

    workspace = _stale_app_workspace(db_session, project)
    engine = db_session.get_bind()
    raced: list[bool] = []

    def competing_capture(_conn, cursor, statement, _params, _context, _many):
        if raced or not statement.lstrip().startswith("INSERT INTO workspace_thumbnails"):
            return
        raced.append(True)
        now = datetime.now(timezone.utc)
        cursor.execute(
            "INSERT INTO workspace_thumbnails (id, created_at, updated_at, "
            "tenant_id, project_id, project_branch_id, workspace_kind, "
            "workspace_id, object_key, content_type, width, height, "
            "source_updated_at, captured_at) VALUES (%s, %s, %s, %s, %s, NULL, "
            "'app', %s, 'competing', 'image/jpeg', 1, 1, %s, %s)",
            (
                str(uuid.uuid4()),
                now,
                now,
                str(project.tenant_id) if project.tenant_id else None,
                str(project.id),
                str(workspace.id),
                workspace.updated_at,
                now,
            ),
        )

    event.listen(engine, "before_cursor_execute", competing_capture)
    try:
        response = admin_client.post(
            f"/api/workspace-thumbnails/app/{workspace.id}",
            params={
                "source_updated_at": workspace.updated_at.isoformat(),
                "width": 1440,
            },
            content=JPEG,
            headers={"Content-Type": "image/jpeg"},
        )
    finally:
        event.remove(engine, "before_cursor_execute", competing_capture)

    assert raced == [True]
    assert response.status_code == 204, response.text
    rows = _thumbnail_rows(db_session, workspace.id)
    assert len(rows) == 1
    assert rows[0].width == 1440
    assert rows[0].object_key != "competing"


def test_upload_on_archived_branch_is_refused_with_the_reason(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    admin_user: User,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """An archived branch takes no writes. The upload answers 409 saying so,
    not a bare 500, leaves storage untouched, and the workspace drops out of
    the feed so the snapshotter does not retry it every cycle."""

    branch = new_branch(db_session, project)
    with selected_branch_scope(branch.id):
        workspace = create_app_workspace(
            db_session,
            project_id=project.id,
            tenant_id=project.tenant_id,
            actor_id=admin_user.id,
            name="Archived capture target",
        )
        workspace_id = workspace.id
        # Past the settle window, so the feed offers it while the branch is open.
        db_session.execute(
            update(AppWorkspace)
            .where(col(AppWorkspace.id) == workspace_id)
            .values(updated_at=datetime.now(timezone.utc) - timedelta(hours=1))
        )
        db_session.commit()
    assert str(workspace_id) in _pending_ids(admin_client)
    branch.status, branch.archived_at = "archived", datetime.now(timezone.utc)
    db_session.add(branch)
    db_session.commit()

    storage = MagicMock()
    monkeypatch.setattr("backend.api.workspaces.thumbnails.get_object_storage", lambda: storage)
    response = _upload(admin_client, workspace_id, datetime.now(timezone.utc).isoformat())

    assert response.status_code == 409, response.text
    assert response.json()["detail"] == (
        "this branch is archived and takes no changes. "
        "Switch to Main or an active branch, then try again"
    )
    storage.put.assert_not_called()
    assert _thumbnail_rows(db_session, workspace_id) == []
    assert str(workspace_id) not in _pending_ids(admin_client)
