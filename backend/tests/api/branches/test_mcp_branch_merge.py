"""Merging a branch through the MCP tool, for each way a person connects an app.

Merging works whenever the connection holds ``merge:branches`` and the person's
own role may merge, and every other case says why. The three
failure shapes pinned here:

* a system administrator who limited the connection to one project they are
  not a member of: consent offered the project, then every call answered 404;
* a connection approved without ``merge:branches`` (approved before the scope
  was offered, or unchecked): the tool is hidden, and the server now tells the
  agent what is missing and how the person adds it;
* agent work started through a connection: the hourly token refresh revoked
  the access key with no successor, so the key-origin merge check refused
  once an hour had passed.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session, select

from backend.config import settings
from backend.core.auth.scopes import BRANCH_MERGE_SCOPE
from backend.models.access.api_keys import ApiKey
from backend.models.access.oauth import OAuthGrant
from backend.models.project_branches import ProjectBranchMergeRun
from backend.modules.api_keys.merge_grant import keys_without_branch_merge
from backend.modules.permissions.members import add_member
from backend.modules.project_branches.service import create_project_branch
from backend.tests.api.access.oauth_mcp_support import (  # noqa: F401 - fixture import
    ORIGIN,
    connect,
    make_project,
    make_user,
    no_admission_maintenance,
)

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("no_admission_maintenance")]

_NOTHING_COMMITTED = "commit staged changes before merging"


@pytest.fixture(autouse=True)
def _public_origin(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "frontend_url", ORIGIN)
    monkeypatch.setattr(
        "backend.api.managed_pipelines.project_branch_merge.run_project_branch_actor.send",
        lambda *_a, **_k: None,
    )


def _rpc(client: TestClient, token: str, method: str, params: Any = None) -> dict[str, Any]:
    message: dict[str, Any] = {"jsonrpc": "2.0", "id": 1, "method": method}
    if params is not None:
        message["params"] = params
    response = client.post(
        "/api/mcp",
        json=message,
        headers={"Authorization": f"Bearer {token}", "Accept": "application/json"},
    )
    assert response.status_code == 200, response.text
    return response.json()["result"]


def _tools(client: TestClient, token: str) -> set[str]:
    return {tool["name"] for tool in _rpc(client, token, "tools/list")["tools"]}


def _merge(client: TestClient, token: str, branch_id) -> tuple[bool, str]:
    result = _rpc(
        client,
        token,
        "tools/call",
        {"name": "merge_branch", "arguments": {"branch_id": str(branch_id), "body": {}}},
    )
    return result["isError"], result["content"][0]["text"]


def _branch(db_session: Session, project, owner):
    branch = create_project_branch(db_session, project=project, name="agent", actor_id=owner.id)
    db_session.commit()
    return branch.id


def test_a_tenant_member_whose_role_merges_reaches_the_merge(
    client: TestClient, db_session: Session
) -> None:
    owner = make_user(db_session)
    project = make_project(db_session, owner)
    branch_id = _branch(db_session, project, owner)
    tokens = connect(client, owner, None)

    assert "merge_branch" in _tools(client, tokens["access_token"])
    is_error, text = _merge(client, tokens["access_token"], branch_id)
    # Authorized: Lodge declines only because nothing is committed yet.
    assert is_error and "409" in text and _NOTHING_COMMITTED in text


def test_a_role_that_cannot_merge_is_refused_with_nothing_queued(
    client: TestClient, db_session: Session
) -> None:
    owner = make_user(db_session)
    viewer = make_user(db_session)
    project = make_project(db_session, owner)
    add_member(db_session, project_id=project.id, user_id=viewer.id, role="viewer")
    db_session.commit()
    branch_id = _branch(db_session, project, owner)
    tokens = connect(client, viewer, None)

    is_error, text = _merge(client, tokens["access_token"], branch_id)
    assert is_error and ("403" in text or "404" in text)
    runs = db_session.exec(
        select(ProjectBranchMergeRun).where(ProjectBranchMergeRun.branch_id == branch_id)
    ).all()
    assert runs == []


@pytest.mark.parametrize("member", [True, False], ids=["member", "not_a_member"])
def test_a_system_administrators_project_limited_connection_merges(
    client: TestClient, db_session: Session, member: bool
) -> None:
    owner = make_user(db_session)
    project = make_project(db_session, owner)
    other = make_project(db_session, owner)
    branch_id = _branch(db_session, project, owner)
    other_branch_id = _branch(db_session, other, owner)
    operator = make_user(db_session, tenant_id=None, is_admin=True)
    if member:
        add_member(db_session, project_id=project.id, user_id=operator.id, role="admin")
        db_session.commit()
    tokens = connect(client, operator, project)
    token = tokens["access_token"]

    me = client.get("/api/auth/me", headers={"Authorization": f"Bearer {token}"}).json()
    # Still not a platform administrator through the key.
    assert me["is_admin"] is False and me["granted_project_ids"] == [str(project.id)]
    listed = _rpc(client, token, "tools/call", {"name": "list_my_projects", "arguments": {}})
    assert str(project.id) in listed["content"][0]["text"]
    assert str(other.id) not in listed["content"][0]["text"]

    is_error, text = _merge(client, token, branch_id)
    assert is_error and "409" in text and _NOTHING_COMMITTED in text
    # Confined to the approved project.
    is_error, text = _merge(client, token, other_branch_id)
    assert is_error and "404" in text
    admin_surface = client.get("/api/admin/users", headers={"Authorization": f"Bearer {token}"})
    assert admin_surface.status_code == 403


def test_a_connection_without_merge_says_what_is_missing(
    client: TestClient, db_session: Session
) -> None:
    owner = make_user(db_session)
    project = make_project(db_session, owner)
    branch_id = _branch(db_session, project, owner)
    tokens = connect(
        client, owner, None, scopes=["read:projects", "write:branches", "read:entities"]
    )
    token = tokens["access_token"]

    assert "merge_branch" not in _tools(client, token)
    instructions = _rpc(client, token, "initialize", {"protocolVersion": "2025-06-18"})[
        "instructions"
    ]
    assert BRANCH_MERGE_SCOPE in instructions and "reconnect" in instructions
    refused = client.post(
        f"/api/admin/pipelines/branches/{branch_id}/merge",
        json={},
        headers={"Authorization": f"Bearer {token}"},
    )
    assert refused.status_code == 403
    assert BRANCH_MERGE_SCOPE in refused.json()["detail"]

    full = connect(client, owner, None)
    full_instructions = _rpc(
        client, full["access_token"], "initialize", {"protocolVersion": "2025-06-18"}
    )["instructions"]
    assert "does not include" not in full_instructions


def test_a_refresh_keeps_work_the_connection_started_able_to_merge(
    client: TestClient, db_session: Session
) -> None:
    owner = make_user(db_session)
    make_project(db_session, owner)
    tokens = connect(client, owner, None)
    first_key = db_session.exec(
        select(ApiKey.id).where(ApiKey.user_id == owner.id).order_by(ApiKey.created_at)
    ).first()

    refreshed = client.post(
        "/api/oauth/token",
        data={
            "grant_type": "refresh_token",
            "client_id": tokens["client_id"],
            "refresh_token": tokens["refresh_token"],
        },
    )
    assert refreshed.status_code == 200, refreshed.text
    db_session.expire_all()
    old = db_session.get(ApiKey, first_key)
    assert old.revoked_at is not None and old.successor_id is not None
    # Work recorded under the first key answers through the connection's new key.
    assert keys_without_branch_merge(db_session, [first_key]) == []

    # The access key expiring is not the connection ending.
    current = db_session.get(ApiKey, old.successor_id)
    current.expires_at = datetime.now(timezone.utc) - timedelta(minutes=1)
    db_session.add(current)
    db_session.commit()
    assert keys_without_branch_merge(db_session, [first_key]) == []

    grant = db_session.exec(select(OAuthGrant).where(OAuthGrant.user_id == owner.id)).one()
    grant.revoked_at = datetime.now(timezone.utc)
    db_session.add(grant)
    db_session.commit()
    assert keys_without_branch_merge(db_session, [first_key]) == [str(first_key)]
