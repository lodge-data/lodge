"""App links carry the version and never bypass the app's read boundary."""

from __future__ import annotations

import json
import uuid
from datetime import datetime, timezone

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session, select

from backend.api.mcp.app_preview import TOOL_NAME
from backend.config import settings
from backend.models.access.view_as import AccessViewSession
from backend.models.project_branches import ProjectBranch
from backend.models.workspaces.app import AppWorkspace
from backend.tests.api.access.oauth_mcp_support import (
    ORIGIN,
    issue_key,
    make_project,
    make_user,
    no_admission_maintenance,  # noqa: F401
)

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("no_admission_maintenance")]


def _rpc(client, key, method, params):
    return client.post(
        "/api/mcp",
        json={"jsonrpc": "2.0", "id": 1, "method": method, "params": params},
        headers={"Authorization": f"Bearer {key}"},
    ).json()["result"]


def _link(client, key, project, workspace, branch=None):
    args = {"project_id": str(project.id), "workspace_id": str(workspace.id)}
    if branch is not None:
        args["branch_id"] = str(branch.id)
    return _rpc(client, key, "tools/call", {"name": TOOL_NAME, "arguments": args})


def test_links_use_the_real_app_and_requested_version(
    client: TestClient, db_session: Session, monkeypatch
):
    monkeypatch.setattr(settings, "frontend_url", ORIGIN)
    user = make_user(db_session, is_admin=True)
    project = make_project(db_session, user)
    workspace = AppWorkspace(project_id=project.id, tenant_id=project.tenant_id, name="Game boards")
    branch = ProjectBranch(
        project_id=project.id,
        tenant_id=project.tenant_id,
        name="Test",
        clock_at=datetime.now(timezone.utc),
    )
    db_session.add(workspace)
    db_session.add(branch)
    db_session.commit()
    key = issue_key(db_session, user, ["read:apps", "read:projects"], [project.id])
    tools = _rpc(client, key, "tools/list", {})["tools"]
    assert any(tool["name"] == TOOL_NAME for tool in tools)
    live = _link(client, key, project, workspace)
    assert not live["isError"], live
    assert (
        json.loads(live["content"][0]["text"])["url"]
        == f"{ORIGIN}/projects/{project.id}/apps/{workspace.id}/run?branch=main"
    )
    test = _link(client, key, project, workspace, branch)
    assert not test["isError"], test
    data = json.loads(test["content"][0]["text"])
    assert (
        data["url"] == f"{ORIGIN}/projects/{project.id}/apps/{workspace.id}/run?branch={branch.id}"
    )
    assert data["version"] == "test"
    apps_only = issue_key(db_session, user, ["read:apps"], [project.id])
    restricted = _link(client, apps_only, project, workspace, branch)
    assert restricted["isError"]
    assert "project-read access" in restricted["content"][0]["text"]


def test_view_as_link_names_the_person_and_starts_nothing(
    client: TestClient, db_session: Session, monkeypatch
):
    monkeypatch.setattr(settings, "frontend_url", ORIGIN)
    user = make_user(db_session, is_admin=True)
    project = make_project(db_session, user)
    workspace = AppWorkspace(project_id=project.id, tenant_id=project.tenant_id, name="Boards")
    db_session.add(workspace)
    db_session.commit()
    key = issue_key(db_session, user, ["read:apps"], [project.id])
    args = {"project_id": str(project.id), "workspace_id": str(workspace.id)}

    def call(view_as):
        return _rpc(
            client,
            key,
            "tools/call",
            {"name": TOOL_NAME, "arguments": {**args, "view_as": view_as}},
        )

    result = call(" Ana & Co ")
    assert not result["isError"], result
    data = json.loads(result["content"][0]["text"])
    assert data["url"] == (
        f"{ORIGIN}/projects/{project.id}/apps/{workspace.id}/view-as?branch=main&as=Ana+%26+Co"
    )
    assert data["view_as"] == "Ana & Co"
    assert db_session.exec(select(AccessViewSession)).all() == []
    for bad in ("  ", 7, "x" * 201):
        assert call(bad)["isError"]


def test_links_cannot_cross_projects_or_app_scope(
    client: TestClient, db_session: Session, monkeypatch
):
    monkeypatch.setattr(settings, "frontend_url", ORIGIN)
    user = make_user(db_session, is_admin=True)
    project = make_project(db_session, user)
    other = make_project(db_session, user)
    workspace = AppWorkspace(project_id=other.id, tenant_id=other.tenant_id, name="Private")
    db_session.add(workspace)
    db_session.commit()
    key = issue_key(db_session, user, ["read:apps", "read:projects"], [project.id])
    result = _link(client, key, project, workspace)
    assert result["isError"]
    assert "Private" not in result["content"][0]["text"]
    wrong_scope = issue_key(db_session, user, ["read:projects"], [project.id])
    assert all(t["name"] != TOOL_NAME for t in _rpc(client, wrong_scope, "tools/list", {})["tools"])
    assert _link(client, wrong_scope, project, workspace)["isError"]


def test_forged_branch_never_yields_a_link(client: TestClient, db_session: Session, monkeypatch):
    monkeypatch.setattr(settings, "frontend_url", ORIGIN)
    user = make_user(db_session, is_admin=True)
    project = make_project(db_session, user)
    workspace = AppWorkspace(project_id=project.id, tenant_id=project.tenant_id, name="App")
    db_session.add(workspace)
    db_session.commit()
    key = issue_key(db_session, user, ["read:apps", "read:projects"], [project.id])
    branch = type("Branch", (), {"id": uuid.uuid4()})()
    assert _link(client, key, project, workspace, branch)["isError"]


def test_link_rejects_a_branch_from_another_project(
    client: TestClient, db_session: Session, monkeypatch
):
    monkeypatch.setattr(settings, "frontend_url", ORIGIN)
    user = make_user(db_session, is_admin=True)
    project = make_project(db_session, user)
    other = make_project(db_session, user)
    workspace = AppWorkspace(project_id=project.id, tenant_id=project.tenant_id, name="App")
    branch = ProjectBranch(
        project_id=other.id,
        tenant_id=other.tenant_id,
        name="Other project",
        clock_at=datetime.now(timezone.utc),
    )
    db_session.add(workspace)
    db_session.add(branch)
    db_session.commit()
    key = issue_key(db_session, user, ["read:apps", "read:projects"], [project.id])
    assert _link(client, key, project, workspace, branch)["isError"]


@pytest.mark.parametrize("bad_origin", ["https://[invalid", "https://example.org:not-a-port"])
def test_invalid_frontend_address_is_reported_without_a_link(
    client: TestClient, db_session: Session, monkeypatch, bad_origin: str
):
    monkeypatch.setattr(settings, "frontend_url", bad_origin)
    user = make_user(db_session, is_admin=True)
    project = make_project(db_session, user)
    workspace = AppWorkspace(project_id=project.id, tenant_id=project.tenant_id, name="App")
    db_session.add(workspace)
    db_session.commit()
    key = issue_key(db_session, user, ["read:apps", "read:projects"], [project.id])
    result = _link(client, key, project, workspace)
    assert result["isError"]
    assert "frontend address" in result["content"][0]["text"]


def test_link_does_not_mix_two_projects_the_caller_can_read(
    client: TestClient, db_session: Session, monkeypatch
):
    monkeypatch.setattr(settings, "frontend_url", ORIGIN)
    user = make_user(db_session, is_admin=True)
    project = make_project(db_session, user)
    other = make_project(db_session, user)
    workspace = AppWorkspace(project_id=other.id, tenant_id=other.tenant_id, name="Other app")
    db_session.add(workspace)
    db_session.commit()
    key = issue_key(db_session, user, ["read:apps"])
    result = _link(client, key, project, workspace)
    assert result["isError"]
    assert "not visible in this project" in result["content"][0]["text"]


def test_inactive_test_version_does_not_get_a_link(
    client: TestClient, db_session: Session, monkeypatch
):
    monkeypatch.setattr(settings, "frontend_url", ORIGIN)
    user = make_user(db_session, is_admin=True)
    project = make_project(db_session, user)
    workspace = AppWorkspace(project_id=project.id, tenant_id=project.tenant_id, name="App")
    branch = ProjectBranch(
        project_id=project.id,
        tenant_id=project.tenant_id,
        name="Closing",
        status="merging",
        clock_at=datetime.now(timezone.utc),
    )
    db_session.add(workspace)
    db_session.add(branch)
    db_session.commit()
    key = issue_key(db_session, user, ["read:apps", "read:projects"], [project.id])
    result = _link(client, key, project, workspace, branch)
    assert result["isError"]
    assert "Test version is not visible" in result["content"][0]["text"]
