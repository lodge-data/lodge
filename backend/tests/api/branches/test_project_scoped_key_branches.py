"""Customer branch credentials remain confined to their project allowlist."""

from __future__ import annotations

import uuid

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session

from backend.models.access.users import User
from backend.models.project_branches import ProjectBranchChange
from backend.models.projects.projects import Project
from backend.modules.api_keys.service import issue_api_key

pytestmark = pytest.mark.integration


def _key(session: Session, owner: User, project: Project, scopes: list[str]) -> dict[str, str]:
    issued = issue_api_key(
        session,
        name=f"branch-{uuid.uuid4().hex[:8]}",
        created_by=owner.id,
        user_id=owner.id,
        tenant_id=owner.tenant_id,
        project_ids=[project.id],
        scopes=scopes,
    )
    session.commit()
    return {"Authorization": f"Bearer {issued.plaintext}"}


def test_project_key_creates_and_inspects_its_branch(
    client: TestClient, db_session: Session, admin_user: User, project: Project
) -> None:
    headers = _key(db_session, admin_user, project, ["read:projects", "write:branches"])
    created = client.post(
        "/api/admin/pipelines/branches",
        json={"project_id": str(project.id), "name": f"agent-{uuid.uuid4().hex[:8]}"},
        headers=headers,
    )
    assert created.status_code == 201, created.text
    branch_id = created.json()["id"]
    assert created.json()["project_id"] == str(project.id)

    listed = client.get(
        "/api/admin/pipelines/branches", params={"project_id": str(project.id)}, headers=headers
    )
    assert listed.status_code == 200, listed.text
    assert any(row["id"] == branch_id for row in listed.json())
    review = client.get(f"/api/admin/pipelines/branches/{branch_id}/changes", headers=headers)
    assert review.status_code == 200, review.text

    merge = client.post(
        f"/api/admin/pipelines/branches/{branch_id}/merge-runs",
        json={"action": "merge"},
        headers=headers,
    )
    assert merge.status_code == 403, merge.text


def test_project_key_cannot_create_branch_outside_allowlist_or_without_scope(
    client: TestClient, db_session: Session, admin_user: User, project: Project
) -> None:
    from backend.models.projects.projects import Project as ProjectModel

    other = ProjectModel(id=uuid.uuid4(), name="not-allowlisted", owner_id=admin_user.id)
    db_session.add(other)
    db_session.commit()
    headers = _key(db_session, admin_user, project, ["write:branches"])
    denied = client.post(
        "/api/admin/pipelines/branches",
        json={"project_id": str(other.id), "name": "outside"},
        headers=headers,
    )
    assert denied.status_code in (403, 404), denied.text

    read_only = _key(db_session, admin_user, project, ["read:projects"])
    denied = client.post(
        "/api/admin/pipelines/branches",
        json={"project_id": str(project.id), "name": "missing-scope"},
        headers=read_only,
    )
    assert denied.status_code == 403, denied.text


def _seed_changes(
    session: Session, project: Project, branch_id: uuid.UUID, count: int
) -> list[uuid.UUID]:
    changes = [
        ProjectBranchChange(
            tenant_id=project.tenant_id,
            project_id=project.id,
            branch_id=branch_id,
            resource_kind="entity",
            resource_id=(resource_id := uuid.uuid4()),
            logical_resource_id=resource_id,
            display_name=f"record {index:03d}",
            change_type="created",
            after_fingerprint=f"fingerprint-{index}",
        )
        for index in range(count)
    ]
    session.add_all(changes)
    session.commit()
    return [change.id for change in changes]


def test_project_key_can_delete_its_branch_with_explicit_confirmation(
    client: TestClient,
    db_session: Session,
    admin_user: User,
    project: Project,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from backend.api.managed_pipelines.project_branch_merge import run_project_branch_actor
    from backend.models.project_branches import ProjectBranch

    offered = []
    monkeypatch.setattr(run_project_branch_actor, "send", lambda run_id: offered.append(run_id))
    headers = _key(db_session, admin_user, project, ["read:projects", "write:branches"])
    created = client.post(
        "/api/admin/pipelines/branches",
        json={"project_id": str(project.id), "name": "demo reset"},
        headers=headers,
    )
    assert created.status_code == 201, created.text
    branch_id = created.json()["id"]
    _seed_changes(db_session, project, uuid.UUID(branch_id), 1)
    url = f"/api/admin/pipelines/branches/{branch_id}"
    read_only = _key(db_session, admin_user, project, ["read:projects"])
    assert client.delete(url, headers=read_only).status_code == 403
    other = Project(id=uuid.uuid4(), name="other project", owner_id=admin_user.id)
    db_session.add(other)
    db_session.flush()
    foreign = ProjectBranch(
        project_id=other.id,
        tenant_id=other.tenant_id,
        name="other branch",
        created_by=admin_user.id,
    )
    db_session.add(foreign)
    db_session.commit()
    assert client.delete(
        f"/api/admin/pipelines/branches/{foreign.id}", headers=headers
    ).status_code in (403, 404)
    refused = client.delete(url, headers=headers)
    assert refused.status_code == 409, refused.text
    assert "confirm_committed" in refused.json()["detail"]
    started = client.delete(url, params={"confirm_committed": "true"}, headers=headers)
    assert started.status_code == 202, started.text
    assert started.json()["action"] == "delete"
    run_id = started.json()["id"]
    status = client.get(f"/api/admin/pipelines/branch-runs/{run_id}", headers=headers)
    assert status.status_code == 200
    again = client.delete(url, params={"confirm_committed": "true"}, headers=headers)
    assert again.status_code == 202 and again.json()["id"] == run_id
    assert offered == [run_id, run_id]
    cancelled = client.post(f"/api/admin/pipelines/branch-runs/{run_id}/cancel", headers=headers)
    assert cancelled.status_code == 200, cancelled.text


def _staged_names(client: TestClient, branch_id: str, headers: dict[str, str]) -> list[str]:
    review = client.get(
        f"/api/admin/pipelines/branches/{branch_id}/changes",
        params={"state": "staged"},
        headers=headers,
    )
    assert review.status_code == 200, review.text
    return [change["display_name"] for change in review.json()["changes"]]


def test_project_key_stages_in_bulk_and_commits_everything_staged(
    client: TestClient,
    db_session: Session,
    admin_user: User,
    project: Project,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    headers = _key(db_session, admin_user, project, ["read:projects", "write:branches"])
    created = client.post(
        "/api/admin/pipelines/branches",
        json={"project_id": str(project.id), "name": f"bulk-{uuid.uuid4().hex[:8]}"},
        headers=headers,
    )
    assert created.status_code == 201, created.text
    branch_id = created.json()["id"]
    ids = _seed_changes(db_session, project, uuid.UUID(branch_id), 5)
    stateless = db_session.get(ProjectBranchChange, ids[4])
    assert stateless is not None
    stateless.after_fingerprint = None
    db_session.add(stateless)
    db_session.commit()
    stage = f"/api/admin/pipelines/branches/{branch_id}/changes/stage"

    listed = client.post(stage, json={"staged": True, "change_ids": [str(ids[1])]}, headers=headers)
    assert listed.status_code == 200, listed.text
    assert listed.json() == {"staged": True, "applied": 1, "skipped": [], "hidden_skipped": 0}
    again = client.post(stage, json={"staged": True, "change_ids": [str(ids[1])]}, headers=headers)
    assert again.json()["applied"] == 0
    assert _staged_names(client, branch_id, headers) == ["record 001"]

    # A filtered, limited selection stages the next unstaged changes in review order.
    part = client.post(
        stage,
        json={"staged": True, "all_matching": True, "state": "untracked", "limit": 2},
        headers=headers,
    )
    assert part.status_code == 200, part.text
    assert part.json()["applied"] == 2
    assert _staged_names(client, branch_id, headers) == ["record 000", "record 001", "record 002"]

    # A commit takes every staged change and says what it left uncommitted.
    commits = f"/api/admin/pipelines/branches/{branch_id}/commits"
    committed = client.post(commits, json={"message": "Inline"}, headers=headers)
    assert committed.status_code == 201, committed.text
    assert committed.json()["uncommitted_after"] == 1

    # The change with no current version is reported, never silently dropped.
    rest = client.post(stage, json={"staged": True, "all_matching": True}, headers=headers)
    assert rest.json() == {
        "staged": True,
        "applied": 1,
        "skipped": [
            {"id": str(ids[4]), "display_name": "record 004", "reason": "no current version"}
        ],
        "hidden_skipped": 0,
    }

    # Over the inline size the staged change goes to the background commit run
    # whole, never refused or split into parts.
    monkeypatch.setattr(
        "backend.api.managed_pipelines.project_branch_commit.INLINE_COMMIT_LIMIT", 0
    )
    sent: list[str] = []
    monkeypatch.setattr(
        "backend.api.managed_pipelines.project_branch_commit.run_project_branch_actor.send",
        sent.append,
    )
    queued = client.post(commits, json={"message": "Everything"}, headers=headers)
    assert queued.status_code == 202, queued.text
    assert queued.json()["action"] == "commit"
    assert sent == [queued.json()["id"]]


def test_bulk_staging_refuses_foreign_changes_and_ambiguous_selections(
    client: TestClient, db_session: Session, admin_user: User, project: Project
) -> None:
    headers = _key(db_session, admin_user, project, ["read:projects", "write:branches"])
    branches = [
        client.post(
            "/api/admin/pipelines/branches",
            json={"project_id": str(project.id), "name": f"b-{uuid.uuid4().hex[:8]}"},
            headers=headers,
        ).json()["id"]
        for _ in range(2)
    ]
    foreign = _seed_changes(db_session, project, uuid.UUID(branches[1]), 1)
    stage = f"/api/admin/pipelines/branches/{branches[0]}/changes/stage"

    missing = client.post(
        stage, json={"staged": True, "change_ids": [str(foreign[0])]}, headers=headers
    )
    assert missing.status_code == 404, missing.text
    for body in (
        {"staged": True},
        {"staged": True, "change_ids": [str(foreign[0])], "all_matching": True},
        {"staged": True, "change_ids": [str(foreign[0])], "state": "untracked"},
    ):
        assert client.post(stage, json=body, headers=headers).status_code == 422, body

    read_only = _key(db_session, admin_user, project, ["read:projects"])
    denied = client.post(stage, json={"staged": True, "all_matching": True}, headers=read_only)
    assert denied.status_code == 403, denied.text
