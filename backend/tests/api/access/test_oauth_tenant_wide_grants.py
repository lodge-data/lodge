"""OAuth connections cover the person's tenant by default, with the person's permissions.

A tenant-wide connection's key carries no project allowlist: it reaches every
project the approving person can open in their tenant and nothing else. A
connection limited to one project (the consent page's Advanced option) stays
confined to it. Scopes, including ``merge:branches``, only narrow the person's
own role; they never widen it.
"""

from __future__ import annotations

import uuid

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session, select

from backend.config import settings
from backend.models.access.api_keys import ApiKey
from backend.models.access.oauth import OAuthGrant
from backend.models.access.users import User
from backend.models.project_branches import ProjectBranchMergeRun
from backend.models.tenants.tenants import Tenant
from backend.modules.permissions.members import add_member
from backend.modules.project_branches.service import create_project_branch
from backend.tests.api.access.oauth_mcp_support import (  # noqa: F401 - fixture import
    ORIGIN,
    authorize_params,
    connect,
    make_project,
    make_user,
    no_admission_maintenance,
    pkce_pair,
    register,
    session_headers,
)

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("no_admission_maintenance")]


@pytest.fixture(autouse=True)
def _public_origin(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "frontend_url", ORIGIN)


@pytest.fixture(autouse=True)
def _no_branch_dispatch(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        "backend.api.managed_pipelines.project_branch_merge.run_project_branch_actor.send",
        lambda *_args, **_kwargs: None,
    )


def _bearer(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def _tenant(session: Session, *, status: str = "active") -> Tenant:
    suffix = uuid.uuid4().hex[:8]
    tenant = Tenant(name=f"Other {suffix}", slug=f"other-{suffix}", status=status)
    session.add(tenant)
    session.commit()
    session.refresh(tenant)
    session.expunge(tenant)
    return tenant


def _refresh(client: TestClient, client_id: str, refresh_token: str):
    return client.post(
        "/api/oauth/token",
        data={
            "grant_type": "refresh_token",
            "client_id": client_id,
            "refresh_token": refresh_token,
        },
    )


def _workspace(client: TestClient, token: str, project_id: uuid.UUID):
    return client.get(f"/api/projects/{project_id}/workspace", headers=_bearer(token))


def test_default_approval_covers_the_persons_projects_in_their_tenant_and_nothing_else(
    client: TestClient, db_session: Session
) -> None:
    person = make_user(db_session)
    colleague = make_user(db_session)
    owned = make_project(db_session, person)
    shared = make_project(db_session, colleague)
    add_member(db_session, project_id=shared.id, user_id=person.id, role="viewer")
    db_session.commit()
    closed = make_project(db_session, colleague)
    outsider = make_user(db_session, tenant_id=_tenant(db_session).id)
    foreign = make_project(db_session, outsider, tenant_id=outsider.tenant_id)

    registered = register(client)
    _, challenge = pkce_pair()
    context = client.get(
        "/api/oauth/authorize/context",
        params=authorize_params(registered["client_id"], challenge),
        headers=session_headers(person),
    ).json()
    assert context["tenant_name"] == "Default Tenant"

    tokens = connect(client, person, None)
    assert "merge:branches" in tokens["scope"].split()
    assert "write:projects" in tokens["scope"].split()
    token = tokens["access_token"]
    me = client.get("/api/auth/me", headers=_bearer(token)).json()
    assert me["granted_project_ids"] is None
    assert me["is_admin"] is False

    listed = client.get("/api/auth/me/projects", headers=_bearer(token))
    assert listed.status_code == 200, listed.text
    assert {row["id"] for row in listed.json()} == {str(owned.id), str(shared.id)}
    assert _workspace(client, token, owned.id).status_code == 200
    assert _workspace(client, token, shared.id).status_code == 200
    assert _workspace(client, token, closed.id).status_code == 404
    assert _workspace(client, token, foreign.id).status_code == 404

    grant = db_session.exec(select(OAuthGrant).where(OAuthGrant.user_id == person.id)).one()
    assert grant.project_id is None and grant.tenant_id == person.tenant_id
    key = db_session.get(ApiKey, grant.access_key_id)
    assert key is not None and key.project_ids is None and key.tenant_id == person.tenant_id


def test_a_project_limited_connection_stays_inside_its_project(
    client: TestClient, db_session: Session
) -> None:
    person = make_user(db_session)
    chosen = make_project(db_session, person)
    other = make_project(db_session, person)
    tokens = connect(client, person, chosen)
    token = tokens["access_token"]
    me = client.get("/api/auth/me", headers=_bearer(token)).json()
    assert me["granted_project_ids"] == [str(chosen.id)]
    assert _workspace(client, token, chosen.id).status_code == 200
    assert _workspace(client, token, other.id).status_code == 404
    listed = client.get("/api/auth/me/projects", headers=_bearer(token)).json()
    assert [row["id"] for row in listed] == [str(chosen.id)]
    refreshed = _refresh(client, tokens["client_id"], tokens["refresh_token"]).json()
    me = client.get("/api/auth/me", headers=_bearer(refreshed["access_token"])).json()
    assert me["granted_project_ids"] == [str(chosen.id)]


def test_a_person_with_no_tenant_must_limit_the_connection_to_a_project(
    client: TestClient, db_session: Session
) -> None:
    person = make_user(db_session, tenant_id=None)
    registered = register(client)
    _, challenge = pkce_pair()
    context = client.get(
        "/api/oauth/authorize/context",
        params=authorize_params(registered["client_id"], challenge),
        headers=session_headers(person),
    ).json()
    assert context["tenant_name"] is None
    refused = client.post(
        "/api/oauth/authorize/decision",
        json={"consent_token": context["consent_token"], "approve": True, "project_id": None},
        headers=session_headers(person),
    )
    assert refused.status_code == 422
    assert "choose one project" in refused.json()["detail"]


@pytest.mark.parametrize("change", ["moved_tenant", "deactivated", "tenant_suspended"])
def test_refresh_stops_when_the_person_leaves_the_tenant(
    client: TestClient, db_session: Session, change: str
) -> None:
    home = _tenant(db_session)
    person = make_user(db_session, tenant_id=home.id)
    tokens = connect(client, person, None)
    stored = db_session.get(User, person.id)
    assert stored is not None
    if change == "moved_tenant":
        stored.tenant_id = _tenant(db_session).id
    elif change == "deactivated":
        stored.is_active = False
    else:
        tenant = db_session.get(Tenant, home.id)
        assert tenant is not None
        tenant.status = "suspended"
    db_session.commit()
    refused = _refresh(client, tokens["client_id"], tokens["refresh_token"])
    assert refused.json()["error"] == "invalid_grant", refused.text


def test_refresh_of_a_tenant_wide_connection_keeps_it_tenant_wide(
    client: TestClient, db_session: Session
) -> None:
    person = make_user(db_session)
    make_project(db_session, person)
    first = connect(client, person, None)
    second = _refresh(client, first["client_id"], first["refresh_token"])
    assert second.status_code == 200, second.text
    me = client.get("/api/auth/me", headers=_bearer(second.json()["access_token"])).json()
    assert me["granted_project_ids"] is None


def test_merge_is_granted_but_only_works_for_a_role_that_may_merge(
    client: TestClient, db_session: Session
) -> None:
    owner = make_user(db_session)
    viewer = make_user(db_session)
    project = make_project(db_session, owner)
    add_member(db_session, project_id=project.id, user_id=viewer.id, role="viewer")
    branch = create_project_branch(db_session, project=project, name="agent", actor_id=owner.id)
    db_session.commit()
    branch_id = branch.id

    viewer_token = connect(client, viewer, None)
    assert "merge:branches" in viewer_token["scope"].split()
    refused = client.post(
        f"/api/admin/pipelines/branches/{branch_id}/merge",
        json={},
        headers=_bearer(viewer_token["access_token"]),
    )
    assert refused.status_code in (403, 404), refused.text
    assert "merge:branches" not in refused.text
    runs = db_session.exec(
        select(ProjectBranchMergeRun).where(ProjectBranchMergeRun.branch_id == branch_id)
    ).all()
    assert runs == []

    # Control: the same default grant reaches the merge for a person whose role
    # may merge; this branch has nothing committed, so Lodge declines with 409.
    owner_token = connect(client, owner, None)
    allowed = client.post(
        f"/api/admin/pipelines/branches/{branch_id}/merge",
        json={},
        headers=_bearer(owner_token["access_token"]),
    )
    assert allowed.status_code == 409, allowed.text


def test_a_system_administrators_project_limited_grant_belongs_to_the_projects_tenant(
    client: TestClient, db_session: Session
) -> None:
    operator = make_user(db_session, tenant_id=None, is_admin=True)
    owner = make_user(db_session)
    project = make_project(db_session, owner)
    tokens = connect(client, operator, project, scopes=["read:projects"])
    grant = db_session.exec(select(OAuthGrant).where(OAuthGrant.user_id == operator.id)).one()
    assert grant.project_id == project.id and grant.tenant_id == project.tenant_id
    me = client.get("/api/auth/me", headers=_bearer(tokens["access_token"])).json()
    assert me["granted_project_ids"] == [str(project.id)] and me["is_admin"] is False
