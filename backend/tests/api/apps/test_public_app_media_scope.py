"""Media capabilities re-admit their app viewer before a governed asset read."""

from __future__ import annotations

from copy import deepcopy
from datetime import datetime, timedelta, timezone
from typing import Any
from uuid import UUID

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlmodel import Session

from backend.api.public_apps.scope import PublicAppRequest, _resolve_and_authenticate
from backend.core.middleware.principal_context import get_access_principal
from backend.models.knowledge.entities import Entity
from backend.models.projects.projects import Project
from backend.modules.public_apps.media_scope import (
    PublicAppMediaUnavailable,
    capture_public_app_media_binding,
    public_app_media_read_scope,
)
from backend.tests.api.access.test_public_app_guests import (
    _guest_link_app,
    _invite,
    _Mailbox,
    _sign_in,
)
from backend.tests.api.access.test_public_app_guests import mailbox as mailbox
from backend.tests.api.modeling.test_public_app_serving import _entity
from backend.tests.support.database_fixtures import DEFAULT_TEST_TENANT_ID
from backend.tests.support.guest_access import (
    define_dimension,
    grant_guest,
    owner_role,
    restrict_entity,
)

pytestmark = pytest.mark.integration


def _capture(link: str, headers: dict[str, str]) -> dict[str, Any]:
    scope, viewer = _resolve_and_authenticate(
        link, headers.get("Authorization"), host=headers.get("Host")
    )
    with PublicAppRequest(scope, link, viewer).read_scope():
        binding = capture_public_app_media_binding()
    assert binding is not None
    return binding


@pytest.mark.parametrize(
    "change", ["signout", "suspend", "remove", "publication", "policy", "expiry"]
)
def test_link_media_binding_rechecks_live_guest_session_and_app(
    publisher: TestClient,
    visitor: TestClient,
    db_session: Session,
    project: Project,
    mailbox: _Mailbox,
    change: str,
) -> None:
    publisher.headers["X-Tenant-Id"] = str(DEFAULT_TEST_TENANT_ID)
    workspace, link = _guest_link_app(publisher, project, db_session)
    guest = _invite(publisher, workspace, "media@example.com")
    headers = _sign_in(visitor, mailbox, link, "media@example.com")
    binding = _capture(link, headers)
    assert binding["session_id"] and binding["credential_expires_at"]
    assert "lgs_" not in str(binding)
    with public_app_media_read_scope(binding) as principal:
        assert principal.principal_kind == "guest" and principal.user_id == guest["id"]
        assert get_access_principal() is not None
        assert get_access_principal().principal_id == guest["id"]

    if change == "signout":
        assert (
            visitor.post(f"/api/public-apps/{link}/guest/sign-out", headers=headers).status_code
            == 204
        )
    elif change == "suspend":
        assert (
            publisher.post(f"/api/admin/guests/{guest['id']}/suspend", json={}).status_code == 200
        )
    elif change == "remove":
        assert publisher.delete(f"/api/admin/guests/{guest['id']}").status_code == 204
    elif change == "publication":
        assert (
            publisher.delete(f"/api/app-workspaces/{workspace['id']}/publication").status_code
            == 204
        )
    elif change == "policy":
        changed = publisher.put(
            f"/api/app-workspaces/{workspace['id']}/publication/access", json={"mode": "link"}
        )
        assert changed.status_code == 200, changed.text
    else:
        with owner_role(db_session):
            db_session.execute(
                text("UPDATE guest_sessions SET expires_at=now()-interval '1 second' WHERE id=:id"),
                {"id": UUID(binding["session_id"])},
            )
    with pytest.raises(PublicAppMediaUnavailable):
        with public_app_media_read_scope(binding):
            pytest.fail("A stale capability was admitted")


def test_media_restoration_uses_current_grants_and_does_not_retain_them(
    publisher: TestClient,
    visitor: TestClient,
    db_session: Session,
    project: Project,
    mailbox: _Mailbox,
) -> None:
    publisher.headers["X-Tenant-Id"] = str(DEFAULT_TEST_TENANT_ID)
    workspace, link = _guest_link_app(publisher, project, db_session)
    guest = _invite(publisher, workspace, "reader@example.com")
    entity = _entity(db_session, project, "Reader's source")
    keys = define_dimension(db_session, project, "reader", ["admitted"])
    entity_id = entity.id
    restrict_entity(db_session, keys, entity_id, "admitted")
    grant_guest(db_session, keys, guest["id"], "admitted")
    binding = _capture(link, _sign_in(visitor, mailbox, link, "reader@example.com"))
    before = get_access_principal()
    with public_app_media_read_scope(binding):
        db_session.expire_all()
        assert db_session.get(Entity, entity_id) is not None
    with owner_role(db_session):
        db_session.execute(
            text(
                "DELETE FROM access_principal_grants "
                "WHERE principal_kind='guest' AND principal_id=:id"
            ),
            {"id": guest["id"]},
        )
    with public_app_media_read_scope(binding):
        db_session.expire_all()
        assert db_session.get(Entity, entity_id) is None
    assert get_access_principal() == before
    assert capture_public_app_media_binding() is None


def test_expired_or_cross_app_evidence_is_refused(
    publisher: TestClient,
    visitor: TestClient,
    db_session: Session,
    project: Project,
    mailbox: _Mailbox,
) -> None:
    publisher.headers["X-Tenant-Id"] = str(DEFAULT_TEST_TENANT_ID)
    workspace, link = _guest_link_app(publisher, project, db_session)
    _invite(publisher, workspace, "expire@example.com")
    binding = _capture(link, _sign_in(visitor, mailbox, link, "expire@example.com"))
    expired = deepcopy(binding)
    expired["credential_expires_at"] = (
        datetime.now(timezone.utc) - timedelta(seconds=1)
    ).isoformat()
    other = deepcopy(binding)
    other["project_id"] = "00000000-0000-4000-8000-000000000002"
    for invalid in (expired, other, {**binding, "principal_kind": "service_account"}):
        with pytest.raises(PublicAppMediaUnavailable):
            with public_app_media_read_scope(invalid):
                pytest.fail("Invalid app binding admitted")


@pytest.mark.parametrize("change", ["identity", "policy", "expiry"])
def test_provider_media_binding_keeps_exact_issuer_subject_and_token_expiry(
    publisher: TestClient,
    visitor: TestClient,
    db_session: Session,
    project: Project,
    change: str,
) -> None:
    from backend.tests.api.access.test_public_app_end_user_auth import _bearer, _signed_in_app
    from backend.tests.support import public_app_tokens as idp

    publisher.headers["X-Tenant-Id"] = str(DEFAULT_TEST_TENANT_ID)
    workspace, link = _signed_in_app(publisher, project)
    binding = _capture(link, _bearer(idp.token(sub="media-subject")))
    assert binding["issuer"] == idp.ISSUER
    assert binding["subject"] == "media-subject"
    assert binding["session_id"] is None
    with public_app_media_read_scope(binding) as principal:
        assert principal.principal_kind == "guest"
        assert capture_public_app_media_binding() == binding
    if change == "identity":
        with owner_role(db_session):
            db_session.execute(
                text("DELETE FROM guest_identities WHERE guest_id=:id"),
                {"id": UUID(binding["principal_id"])},
            )
    elif change == "policy":
        response = publisher.put(
            f"/api/app-workspaces/{workspace['id']}/publication/access",
            json={
                "mode": "signed_in",
                "sign_in": idp.sign_in_settings(issuer="https://other-issuer.example/"),
            },
        )
        assert response.status_code == 200, response.text
    else:
        binding["credential_expires_at"] = (
            datetime.now(timezone.utc) - timedelta(seconds=1)
        ).isoformat()
    with pytest.raises(PublicAppMediaUnavailable):
        with public_app_media_read_scope(binding):
            pytest.fail("Provider evidence outlived its verified identity")


def test_minor_media_access_closes_when_consent_is_withdrawn(
    publisher: TestClient,
    visitor: TestClient,
    db_session: Session,
    project: Project,
    mailbox: _Mailbox,
) -> None:
    publisher.headers["X-Tenant-Id"] = str(DEFAULT_TEST_TENANT_ID)
    workspace, link = _guest_link_app(publisher, project, db_session)
    guest = _invite(publisher, workspace, "minor-media@example.com", is_minor=True)
    consent = publisher.post(
        f"/api/admin/guests/{guest['id']}/consents",
        json={"evidence": "Signed guardian form retained in consent archive"},
    )
    assert consent.status_code == 201, consent.text
    binding = _capture(link, _sign_in(visitor, mailbox, link, "minor-media@example.com"))
    with public_app_media_read_scope(binding):
        pass
    consent_id = consent.json()["consents"][0]["id"]
    revoked = publisher.post(f"/api/admin/guests/{guest['id']}/consents/{consent_id}/revoke")
    assert revoked.status_code == 200, revoked.text
    with pytest.raises(PublicAppMediaUnavailable):
        with public_app_media_read_scope(binding):
            pytest.fail("Minor media remained readable after consent withdrawal")


def test_existing_user_media_binding_uses_live_member_session_and_account(
    publisher: TestClient,
    db_session: Session,
    project: Project,
    normal_user,
) -> None:
    from backend.tests.api.access.test_public_app_end_user_auth import _signed_in_app
    from backend.tests.api.access.test_public_app_organization_access import _credential

    publisher.headers["X-Tenant-Id"] = str(DEFAULT_TEST_TENANT_ID)
    _, link = _signed_in_app(publisher, project)
    normal_user.tenant_id = project.tenant_id
    db_session.add(normal_user)
    db_session.flush()
    user_id = normal_user.id
    binding = _capture(link, _credential(publisher, normal_user, link, host="testserver"))
    with public_app_media_read_scope(binding) as principal:
        assert principal.principal_kind == "user" and principal.user_id == str(user_id)
        assert principal.public_app_viewer is True
    normal_user.is_active = False
    db_session.add(normal_user)
    db_session.flush()
    with pytest.raises(PublicAppMediaUnavailable):
        with public_app_media_read_scope(binding):
            pytest.fail("Inactive user retained media access")


def test_anonymous_media_remains_unprivileged_and_requires_live_publication(
    publisher: TestClient,
    db_session: Session,
    project: Project,
) -> None:
    from backend.tests.api.modeling.test_public_app_serving import _app_workspace, _publish

    publisher.headers["X-Tenant-Id"] = str(DEFAULT_TEST_TENANT_ID)
    workspace = _app_workspace(publisher, project)
    link = _publish(publisher, workspace)["token"]
    record = _entity(db_session, project, "Restricted media source")
    record_id = record.id
    keys = define_dimension(db_session, project, "media", ["private"])
    restrict_entity(db_session, keys, record_id, "private")
    binding = _capture(link, {})
    assert binding["credential_expires_at"] is None
    with public_app_media_read_scope(binding) as principal:
        assert principal.principal_kind == "public_app"
        db_session.expire_all()
        assert db_session.get(Entity, record_id) is None
    assert publisher.delete(f"/api/app-workspaces/{workspace['id']}/publication").status_code == 204
    with pytest.raises(PublicAppMediaUnavailable):
        with public_app_media_read_scope(binding):
            pytest.fail("Revoked anonymous publication retained media access")
