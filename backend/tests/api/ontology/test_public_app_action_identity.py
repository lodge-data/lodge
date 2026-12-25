"""Published actions keep the real user's identity, roles and session boundaries."""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone

import pytest
from fastapi import Depends
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlmodel import Session

from backend.api.deps import get_session
from backend.api.public_apps.action_scope import PublicAppAction, authenticated_public_app_action
from backend.core.auth.actors import parse_user_actor_id
from backend.core.auth.tokens import create_auth_token
from backend.core.authz.resolver import resolve_project_authz
from backend.core.middleware.principal_context import get_access_principal
from backend.core.middleware.tenant_context import get_tenant_id
from backend.core.ontology.branch_scope import current_project_branch_id
from backend.models.projects.projects import Project
from backend.models.workspaces.public_app_viewer_sessions import PublicAppViewerSession
from backend.modules.permissions import add_member, remove_member
from backend.modules.permissions.disclosure import blocking_dimensions
from backend.modules.public_apps.media_scope import (
    PublicAppMediaUnavailable,
    public_app_media_read_scope,
)
from backend.tests.api.access.test_public_app_organization_access import (
    _credential,
    _exchange,
    _member,
    _organization_app,
)
from backend.tests.api.apps.test_public_app_media_scope import _capture
from backend.tests.support.database_fixtures import DEFAULT_TEST_TENANT_ID

pytestmark = pytest.mark.integration


@pytest.fixture(autouse=True)
def identity_probe(metered_app):
    @metered_app.post("/_identity/{token}")
    def probe(
        other_project_id: uuid.UUID | None = None,
        action: PublicAppAction = Depends(authenticated_public_app_action),
    ):
        with action.action_scope(), get_session() as session:
            user = action.user
            authz = resolve_project_authz(session, action.app.scope.project_id, user)
            principal = get_access_principal()
            return {
                "user_id": str(parse_user_actor_id(user)),
                "principal_id": principal.principal_id,
                "tenant": str(get_tenant_id()),
                "branch": current_project_branch_id(),
                "dimensions": blocking_dimensions("read"),
                "capabilities": sorted(authz.capabilities) if authz else [],
                "projects": user.granted_project_ids,
                "admin": user.is_admin,
                "personalized": action.app.is_personalized,
                "other_project_access": (
                    resolve_project_authz(session, other_project_id, user) is not None
                    if other_project_id is not None
                    else None
                ),
            }


def test_link_actions_use_real_roles_and_optional_reads_are_personalized(
    publisher: TestClient, visitor: TestClient, db_session: Session, project: Project
):
    publisher.headers["X-Tenant-Id"] = str(DEFAULT_TEST_TENANT_ID)
    _, link = _organization_app(publisher, project, mode="link")
    user = _member(db_session)
    add_member(db_session, project_id=project.id, user_id=user.id, role="editor")
    db_session.commit()

    assert visitor.post(f"/_identity/{link}").status_code == 401
    anonymous = visitor.get(f"/api/public-apps/{link}/viewer")
    assert anonymous.status_code == 200, anonymous.text
    assert anonymous.json()["user"] is None
    assert _exchange(publisher, user, "exapp_not-a-real-link").status_code == 404
    headers = _credential(publisher, user, link, host="testserver")
    personal = visitor.get(f"/api/public-apps/{link}/viewer", headers=headers)
    assert personal.status_code == 200, personal.text
    assert personal.json()["user"]["id"] == str(user.id)
    assert "private" in personal.headers["cache-control"]

    response = visitor.post(f"/_identity/{link}", headers=headers)
    assert response.status_code == 200, response.text
    data = response.json()
    assert data["user_id"] == data["principal_id"] == str(user.id)
    assert data["projects"] == [str(project.id)]
    assert data["tenant"] == str(project.tenant_id) and data["branch"] is None
    assert data["dimensions"] == ["read", "embed"]
    assert data["admin"] is False and data["personalized"] is True
    assert "operation.run.propose" in data["capabilities"]

    remove_member(db_session, project_id=project.id, user_id=user.id)
    db_session.commit()
    revoked_role = visitor.post(f"/_identity/{link}", headers=headers)
    assert revoked_role.status_code == 200, revoked_role.text
    assert revoked_role.json()["capabilities"] == []


def test_tenantless_system_admin_uses_existing_project_authority_only(
    publisher: TestClient, visitor: TestClient, db_session: Session, project: Project, admin_user
):
    assert admin_user.is_admin and admin_user.tenant_id is None
    publisher.headers["X-Tenant-Id"] = str(DEFAULT_TEST_TENANT_ID)
    _, link = _organization_app(publisher, project, mode="link")
    other = Project(tenant_id=project.tenant_id, name="Another project", owner_id=admin_user.id)
    db_session.add(other)
    db_session.commit()
    headers = _credential(publisher, admin_user, link, host="testserver")
    admitted = visitor.post(
        f"/_identity/{link}", headers=headers, params={"other_project_id": str(other.id)}
    )
    assert admitted.status_code == 200, admitted.text
    data = admitted.json()
    assert data["user_id"] == str(admin_user.id)
    assert data["admin"] is False and data["other_project_access"] is False
    assert data["projects"] == [str(project.id)]
    assert "operation.run.propose" in data["capabilities"]
    admin_user.is_admin = False
    db_session.add(admin_user)
    db_session.commit()
    assert visitor.post(f"/_identity/{link}", headers=headers).status_code == 401


def test_confined_actions_preserve_and_recheck_tenant_role_grants(
    publisher: TestClient, visitor: TestClient, db_session: Session, project: Project
):
    from backend.core.authz.capabilities import KNOWN_CAPABILITIES
    from backend.modules.permissions.role_definitions import create_role
    from backend.modules.permissions.tenant_roles import grant_tenant_role, revoke_tenant_role

    publisher.headers["X-Tenant-Id"] = str(DEFAULT_TEST_TENANT_ID)
    _, link = _organization_app(publisher, project, mode="link")
    user = _member(db_session)
    role = create_role(
        db_session,
        tenant_id=project.tenant_id,
        key="tenant_action_runner",
        name="Action runner",
        scope="tenant",
        capabilities=["project.read", "operation.run.propose"],
        actor_capabilities=frozenset(KNOWN_CAPABILITIES),
    )
    grant_tenant_role(
        db_session,
        tenant_id=project.tenant_id,
        role_id=role.id,
        user_id=user.id,
        principal_kind="user",
    )
    db_session.commit()
    headers = _credential(publisher, user, link, host="testserver")
    admitted = visitor.post(f"/_identity/{link}", headers=headers)
    assert admitted.status_code == 200, admitted.text
    assert "operation.run.propose" in admitted.json()["capabilities"]
    revoke_tenant_role(db_session, tenant_id=project.tenant_id, role_id=role.id, user_id=user.id)
    db_session.commit()
    revoked = visitor.post(f"/_identity/{link}", headers=headers)
    assert revoked.status_code == 200, revoked.text
    assert revoked.json()["capabilities"] == []


def test_tenant_bound_admin_cannot_exchange_into_another_tenants_app(
    publisher: TestClient, db_session: Session, project: Project, provisioned_tenant
):
    publisher.headers["X-Tenant-Id"] = str(DEFAULT_TEST_TENANT_ID)
    _, link = _organization_app(publisher, project, mode="link")
    user = _member(db_session, provisioned_tenant.id)
    user.is_admin = True
    db_session.add(user)
    db_session.commit()
    # Signed in to their own organization; the publisher client otherwise selects the app's.
    publisher.headers["X-Tenant-Id"] = str(provisioned_tenant.id)
    refused = _exchange(publisher, user, link, host="testserver")
    assert refused.status_code == 404, refused.text


@pytest.mark.parametrize(
    "change", ["host", "app", "expiry", "revoke", "inactive", "password", "tenant"]
)
def test_action_session_rechecks_app_host_account_and_lifetime(
    publisher: TestClient,
    visitor: TestClient,
    db_session: Session,
    project: Project,
    provisioned_tenant,
    change: str,
):
    publisher.headers["X-Tenant-Id"] = str(DEFAULT_TEST_TENANT_ID)
    _, link = _organization_app(publisher, project, mode="link")
    user = _member(db_session)
    headers = _credential(publisher, user, link, host="testserver")
    if change == "host":
        headers["Host"] = "another.example"
    elif change == "app":
        _, link = _organization_app(publisher, project, mode="link")
    elif change in {"expiry", "revoke"}:
        column = "expires_at" if change == "expiry" else "revoked_at"
        db_session.execute(
            text(f"UPDATE public_app_viewer_sessions SET {column}=:past WHERE user_id=:user"),
            {"past": datetime.now(timezone.utc) - timedelta(seconds=1), "user": user.id},
        )
    else:
        if change == "inactive":
            user.is_active = False
        elif change == "password":
            user.force_password_change = True
        else:
            user.tenant_id = provisioned_tenant.id
        db_session.add(user)
    db_session.commit()
    refused = visitor.post(f"/_identity/{link}", headers=headers)
    assert refused.status_code == 401, refused.text
    refused_read = visitor.get(f"/api/public-apps/{link}/viewer", headers=headers)
    assert refused_read.status_code == 401, refused_read.text


def test_exchange_rejects_mfa_challenge_password_change_and_scoped_key(
    publisher: TestClient, db_session: Session, project: Project, monkeypatch
):
    from backend.modules.api_keys.service import issue_api_key

    publisher.headers["X-Tenant-Id"] = str(DEFAULT_TEST_TENANT_ID)
    _, link = _organization_app(publisher, project, mode="link")
    user = _member(db_session)
    challenge = create_auth_token(
        {"sub": str(user.id), "type": "mfa_challenge"}, timedelta(minutes=5)
    )
    refused = publisher.post(
        "/api/public-app-sessions",
        json={"link": link},
        headers={"Authorization": f"Bearer {challenge}"},
    )
    assert refused.status_code == 401, refused.text
    issued = issue_api_key(
        db_session,
        name="Read only",
        user_id=user.id,
        created_by=user.id,
        tenant_id=user.tenant_id,
        scopes=["read:entities"],
        project_ids=[project.id],
    )
    db_session.commit()
    refused = publisher.post(
        "/api/public-app-sessions",
        json={"link": link},
        headers={"Authorization": f"Bearer {issued.plaintext}"},
    )
    assert refused.status_code == 403, refused.text
    assert refused.json()["detail"] == "This operation is not available to API keys."
    # The exchange's own authority boundary must still reject a scoped key if
    # native key routing admits this operation in a future catalog revision.
    monkeypatch.setattr(
        "backend.api.auth.dependencies.enforce_api_key_operation_boundary", lambda *_: None
    )
    refused = publisher.post(
        "/api/public-app-sessions",
        json={"link": link},
        headers={"Authorization": f"Bearer {issued.plaintext}"},
    )
    assert refused.status_code == 404, refused.text
    user.force_password_change = True
    db_session.add(user)
    db_session.commit()
    assert _exchange(publisher, user, link, host="testserver").status_code == 403


@pytest.mark.parametrize("kind", ["one", "all"])
def test_native_session_revocation_retires_exchanged_actions_and_media(
    publisher: TestClient, visitor: TestClient, db_session: Session, project: Project, kind: str
):
    from backend.models.access.sessions import AuthSession

    publisher.headers["X-Tenant-Id"] = str(DEFAULT_TEST_TENANT_ID)
    _, link = _organization_app(publisher, project, mode="link")
    user = _member(db_session)
    headers = _credential(publisher, user, link, host="testserver")
    other = _member(db_session)
    other_headers = _credential(publisher, other, link, host="testserver")
    binding = _capture(link, headers)
    with public_app_media_read_scope(binding) as principal:
        assert principal.user_id == str(user.id)
    if kind == "one":
        native = AuthSession(
            user_id=user.id,
            refresh_token_hash=uuid.uuid4().hex,
            device_label="Test browser",
            auth_method="local",
        )
        db_session.add(native)
        db_session.commit()
        # Exercise the real native-session route, not only the bookkeeping helper.
        publisher.headers.pop("X-Tenant-Id")
        revoked = publisher.delete(f"/api/admin/users/{user.id}/sessions/{native.id}")
    else:
        # App credentials must be revoked even if no visible native row remains.
        publisher.headers.pop("X-Tenant-Id")
        revoked = publisher.delete(f"/api/admin/users/{user.id}/sessions")
    assert revoked.status_code == 204, revoked.text
    assert visitor.post(f"/_identity/{link}", headers=headers).status_code == 401
    assert visitor.post(f"/_identity/{link}", headers=other_headers).status_code == 200
    with pytest.raises(PublicAppMediaUnavailable):
        with public_app_media_read_scope(binding):
            pytest.fail("revoked app credential retained media access")


def test_viewer_session_rows_are_tenant_policed(db_session: Session) -> None:
    policies = db_session.exec(
        text(
            "SELECT polrelid::regclass::text AS name FROM pg_policy "
            "WHERE polrelid::regclass::text IN "
            "('public_app_viewer_sessions', 'tenant_domain_landings')"
        )
    ).all()
    assert {row.name for row in policies} == {
        "public_app_viewer_sessions",
        "tenant_domain_landings",
    }
    assert PublicAppViewerSession.__table__.c.tenant_id.nullable is False
