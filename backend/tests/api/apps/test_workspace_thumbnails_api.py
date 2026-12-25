"""Workspace screenshot pipeline: pending feed, upload, serving, auth."""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session, select

from backend.core.middleware.principal_context import AccessPrincipal, principal_scope
from backend.core.middleware.tenant_context import get_tenant_id, tenant_scope
from backend.models.access.users import User
from backend.models.pipelines.definitions import ManagedPipelineDefinition
from backend.models.pipelines.enums import ManagedPipelineRunStatus
from backend.models.pipelines.runs import ManagedPipelineRun
from backend.models.projects.projects import Project
from backend.models.workspaces.app import AppWorkspace

# Imported at module scope so collection registers the table before the
# session-scoped engine runs ``create_all``.
from backend.models.workspaces.thumbnails import WorkspaceThumbnail  # noqa: F401
from backend.tests.api.agent.conversation_test_helpers import auth_headers

pytestmark = pytest.mark.integration

JPEG = b"\xff\xd8\xff\xe0fake-jpeg-bytes"


def _stale_app_workspace(db_session: Session, project: Project) -> AppWorkspace:
    workspace = AppWorkspace(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name="Launchpad capture target",
        source_files={"App.tsx": "export default () => null;"},
    )
    db_session.add(workspace)
    db_session.commit()
    db_session.refresh(workspace)
    # The pending feed skips anything edited inside the settle window, so
    # push the edit far enough into the past to be capturable.
    workspace.updated_at = datetime.now(timezone.utc) - timedelta(hours=1)
    db_session.add(workspace)
    db_session.commit()
    db_session.refresh(workspace)
    return workspace


def test_pending_upload_serve_roundtrip(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
) -> None:
    workspace = _stale_app_workspace(db_session, project)

    pending = admin_client.get("/api/workspace-thumbnails/pending")
    assert pending.status_code == 200
    mine = [item for item in pending.json() if item["workspace_id"] == str(workspace.id)]
    assert len(mine) == 1
    assert mine[0]["workspace_kind"] == "app"
    assert mine[0]["capture_path"] == f"/projects/{project.id}/apps/{workspace.id}/run"
    assert mine[0]["region"] is True

    upload = admin_client.post(
        f"/api/workspace-thumbnails/app/{workspace.id}",
        params={
            "source_updated_at": mine[0]["source_updated_at"],
            "width": 1440,
            "height": 900,
        },
        content=JPEG,
        headers={"Content-Type": "image/jpeg"},
    )
    assert upload.status_code == 204

    # Captured at the workspace's current edit: no longer pending.
    pending_after = admin_client.get("/api/workspace-thumbnails/pending")
    assert not any(item["workspace_id"] == str(workspace.id) for item in pending_after.json())

    served = admin_client.get(f"/api/workspace-thumbnails/app/{workspace.id}")
    assert served.status_code == 200
    assert served.headers["content-type"] == "image/jpeg"
    assert served.content == JPEG

    # Editing the workspace again makes the capture stale once more.
    workspace.updated_at = datetime.now(timezone.utc) - timedelta(minutes=30)
    db_session.add(workspace)
    db_session.commit()
    pending_again = admin_client.get("/api/workspace-thumbnails/pending")
    assert any(item["workspace_id"] == str(workspace.id) for item in pending_again.json())


def test_thumbnail_upload_scopes_storage_to_workspace_tenant(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    monkeypatch,
) -> None:
    workspace = _stale_app_workspace(db_session, project)
    observed: list[uuid.UUID | None] = []

    class ObservingStorage:
        def put(self, *_args, **_kwargs) -> None:
            observed.append(get_tenant_id())

    monkeypatch.setattr(
        "backend.api.workspaces.thumbnails.get_object_storage",
        lambda: ObservingStorage(),
    )

    response = admin_client.post(
        f"/api/workspace-thumbnails/app/{workspace.id}",
        params={"source_updated_at": workspace.updated_at.isoformat()},
        content=JPEG,
        headers={"Content-Type": "image/jpeg"},
    )

    assert response.status_code == 204
    assert observed == [project.tenant_id]


def test_pending_includes_branch_copies(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    monkeypatch,
    normal_user: User,
) -> None:
    """The feed must surface branch copies, which the ambient branch
    hook would otherwise silently pin to main."""

    from backend.core.ontology.branch_scope import selected_branch_scope
    from backend.models.project_branches import ProjectBranch

    branch = ProjectBranch(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name="capture-branch",
    )
    db_session.add(branch)
    db_session.commit()
    db_session.refresh(branch)
    # Branch rows must be written under their branch's scope; the write
    # guard (correctly) refuses cross-branch mutation from ambient main.
    with selected_branch_scope(branch.id):
        workspace = AppWorkspace(
            tenant_id=project.tenant_id,
            project_id=project.id,
            project_branch_id=branch.id,
            name="Branch capture target",
            source_files={"App.tsx": "export default () => null;"},
        )
        db_session.add(workspace)
        db_session.commit()
        db_session.refresh(workspace)
        workspace.updated_at = datetime.now(timezone.utc) - timedelta(hours=1)
        db_session.add(workspace)
        db_session.commit()
        db_session.refresh(workspace)

    workspace_id = workspace.id
    branch_id = branch.id
    pending = admin_client.get("/api/workspace-thumbnails/pending")
    mine = [item for item in pending.json() if item["workspace_id"] == str(workspace_id)]
    assert len(mine) == 1
    assert mine[0]["project_branch_id"] == str(branch_id)

    upload = admin_client.post(
        f"/api/workspace-thumbnails/app/{workspace_id}",
        params={"source_updated_at": mine[0]["source_updated_at"]},
        content=JPEG,
        headers={"Content-Type": "image/jpeg"},
    )
    assert upload.status_code == 204
    with selected_branch_scope(branch_id):
        thumbnail = db_session.exec(
            select(WorkspaceThumbnail).where(WorkspaceThumbnail.workspace_id == workspace_id)
        ).one()
    assert thumbnail.project_branch_id == branch_id

    # Real HTTP requests do not reuse the setup session's identity map.
    monkeypatch.setattr(
        "backend.api.workspaces.thumbnails.get_session",
        lambda: Session(db_session.get_bind()),
    )
    served = admin_client.get(f"/api/workspace-thumbnails/app/{workspace_id}")
    assert served.status_code == 200, served.text
    assert served.content == JPEG

    # Restoring the owner branch must not bypass project or asset sharing.
    image_url = f"/api/workspace-thumbnails/app/{workspace_id}"
    assert admin_client.get(image_url, headers=auth_headers(normal_user)).status_code == 404
    from backend.tests.support.asset_sharing_api import member, restrict

    member(db_session, project, normal_user)
    assert admin_client.get(image_url, headers=auth_headers(normal_user)).status_code == 200
    restrict(admin_client, db_session, project, "app_workspace", workspace_id)
    assert admin_client.get(image_url, headers=auth_headers(normal_user)).status_code == 404

    pending_after = admin_client.get("/api/workspace-thumbnails/pending")
    assert not any(item["workspace_id"] == str(workspace_id) for item in pending_after.json())


def test_snapshotter_endpoints_are_admin_only(
    user_client: TestClient,
    db_session: Session,
    project: Project,
) -> None:
    workspace = _stale_app_workspace(db_session, project)
    assert user_client.get("/api/workspace-thumbnails/pending").status_code == 403
    assert (
        user_client.post(
            f"/api/workspace-thumbnails/app/{workspace.id}",
            params={"source_updated_at": workspace.updated_at.isoformat()},
            content=JPEG,
            headers={"Content-Type": "image/jpeg"},
        ).status_code
        == 403
    )


def test_serving_requires_project_access(
    client: TestClient,
    db_session: Session,
    project: Project,
    admin_user: User,
    normal_user: User,
) -> None:
    workspace = _stale_app_workspace(db_session, project)
    upload = client.post(
        f"/api/workspace-thumbnails/app/{workspace.id}",
        params={"source_updated_at": workspace.updated_at.isoformat()},
        content=JPEG,
        headers={"Content-Type": "image/jpeg", **auth_headers(admin_user)},
    )
    assert upload.status_code == 204
    # A user with no role on the project cannot see the pixels — 404, the
    # same anti-enumeration answer as every other project surface.
    assert (
        client.get(
            f"/api/workspace-thumbnails/app/{workspace.id}",
            headers=auth_headers(normal_user),
        ).status_code
        == 404
    )


def test_unknown_kind_and_missing_capture(
    admin_client: TestClient,
) -> None:
    workspace_id = uuid.uuid4()
    assert (
        admin_client.post(
            f"/api/workspace-thumbnails/nonsense/{workspace_id}",
            params={"source_updated_at": datetime.now(timezone.utc).isoformat()},
            content=JPEG,
            headers={"Content-Type": "image/jpeg"},
        ).status_code
        == 422
    )
    assert admin_client.get(f"/api/workspace-thumbnails/app/{workspace_id}").status_code == 404


def test_home_activity_merges_workspace_edits(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    admin_user: User,
) -> None:
    workspace = _stale_app_workspace(db_session, project)

    # Presence chatter must not reach the feed; real events must.
    from backend.models.events.domain_events import DomainEvent

    db_session.add(
        DomainEvent(
            tenant_id=project.tenant_id,
            project_id=project.id,
            verb="realtime.connection.join",
            actor_id=admin_user.id,
            payload={},
        )
    )
    db_session.commit()

    page = admin_client.get(f"/api/projects/{project.id}/activity/home")
    assert page.status_code == 200
    entries = page.json()["entries"]
    texts = [entry["text"] for entry in entries]
    assert any(workspace.name in text for text in texts)
    assert not any((entry.get("verb") or "").startswith("realtime.") for entry in entries)
    # Sorted newest-first.
    stamps = [entry["at"] for entry in entries]
    assert stamps == sorted(stamps, reverse=True)


def test_active_work_includes_managed_pipeline_and_excludes_terminal_run(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
) -> None:
    with (
        tenant_scope(project.tenant_id),
        principal_scope(AccessPrincipal("user", str(project.owner_id))),
    ):
        definition = ManagedPipelineDefinition(
            tenant_id=project.tenant_id,
            project_id=project.id,
            name="Active automation",
            workspace_kind="workflow_automation",
            active_version=1,
            owner_id=project.owner_id,
            created_by=project.owner_id,
        )
        run = ManagedPipelineRun(
            tenant_id=project.tenant_id,
            project_id=project.id,
            definition_id=definition.id,
            run_key=f"manual:{uuid.uuid4()}",
            definition_version=1,
            trigger_reason="manual",
            status=ManagedPipelineRunStatus.RUNNING.value,
            actor_id=project.owner_id,
        )
        db_session.add(definition)
        db_session.flush()
        db_session.add(run)
        db_session.commit()

        response = admin_client.get(f"/api/projects/{project.id}/activity/active-work")
        assert response.status_code == 200
        assert response.json()["items"] == [
            {
                "id": f"managed_pipeline_run:{run.id}",
                "kind": "managed_pipeline_run",
                "label": definition.name,
                "status": "running",
                "at": response.json()["items"][0]["at"],
                "workspace_kind": "workflow_automation",
                "workspace_id": str(definition.id),
                "resource_id": None,
            }
        ]

        run.status = ManagedPipelineRunStatus.SUCCEEDED.value
        db_session.add(run)
        db_session.commit()
        assert admin_client.get(f"/api/projects/{project.id}/activity/active-work").json() == {
            "items": []
        }


def test_tenantless_project_thumbnail_roundtrips_through_scoped_storage(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    tmp_path,
    monkeypatch,
) -> None:
    """A tenantless project has no tenant scope; its own project scope applies.

    ``tenant_scope(None)`` left storage unscoped, so every capture and serve
    for such a workspace raised ``UnscopedAccessError`` in production.
    """
    from backend.modules.object_storage.local import LocalFilesystemBackend
    from backend.modules.object_storage.tenant_scoped import TenantScopedBackend

    project.tenant_id = None
    db_session.add(project)
    db_session.commit()
    workspace = _stale_app_workspace(db_session, project)
    storage = TenantScopedBackend(LocalFilesystemBackend(tmp_path))
    monkeypatch.setattr("backend.api.workspaces.thumbnails.get_object_storage", lambda: storage)

    upload = admin_client.post(
        f"/api/workspace-thumbnails/app/{workspace.id}",
        params={"source_updated_at": workspace.updated_at.isoformat()},
        content=JPEG,
        headers={"Content-Type": "image/jpeg"},
    )
    assert upload.status_code == 204, upload.text

    served = admin_client.get(f"/api/workspace-thumbnails/app/{workspace.id}")
    assert served.status_code == 200
    assert served.content == JPEG
    assert list(tmp_path.rglob(f"tenantless-projects/{project.id}/*"))
