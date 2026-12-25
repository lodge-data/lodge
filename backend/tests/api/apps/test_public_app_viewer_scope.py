"""The app's own classification follows its authenticated viewer."""

from __future__ import annotations

import uuid

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlmodel import Session

from backend.models.projects.projects import Project
from backend.modules.permissions.data_access.store import intern_requirements
from backend.modules.permissions.data_access.tuples import AccessRequirements, ScopeRequirement
from backend.tests.api.access.test_public_app_guests import (
    _guest_link_app,
    _invite,
    _Mailbox,
    _sign_in,
)
from backend.tests.api.access.test_public_app_guests import (
    mailbox as mailbox,
)
from backend.tests.support.database_fixtures import DEFAULT_TEST_TENANT_ID
from backend.tests.support.guest_access import define_dimension, grant_guest, owner_role

pytestmark = pytest.mark.integration


def test_app_visibility_is_checked_after_sign_in_and_on_every_read(
    publisher: TestClient,
    visitor: TestClient,
    db_session: Session,
    project: Project,
    mailbox: _Mailbox,
) -> None:
    publisher.headers["X-Tenant-Id"] = str(DEFAULT_TEST_TENANT_ID)
    workspace, link = _guest_link_app(publisher, project, db_session)
    alice = _invite(publisher, workspace, "alice@example.com")
    _invite(publisher, workspace, "bob@example.com")
    defined = define_dimension(db_session, project, "team", ["staff"])
    grant_guest(db_session, defined, alice["id"], "staff")
    with owner_role(db_session):
        tuple_id = intern_requirements(
            db_session,
            project.id,
            AccessRequirements(
                frozenset({ScopeRequirement(defined.dimension, frozenset({defined.keys["staff"]}))})
            ),
        )
        db_session.execute(
            text("UPDATE app_workspaces SET own_access_tuple_id=:tuple WHERE id=:id"),
            {"tuple": tuple_id, "id": uuid.UUID(workspace["id"])},
        )
    # Bootstrap is allowed to offer sign-in before the viewer's keys are known.
    assert visitor.get(f"/api/public-apps/{link}").status_code == 401
    alice_headers = _sign_in(visitor, mailbox, link, "alice@example.com")
    bob_headers = _sign_in(visitor, mailbox, link, "bob@example.com")
    manifest = visitor.get(f"/api/public-apps/{link}", headers=alice_headers)
    assert manifest.status_code == 200, manifest.text
    for path in (
        f"/api/public-apps/{link}",
        manifest.json()["bundle"]["url"],
        f"/api/public-apps/{link}/viewer",
        f"/api/public-apps/{link}/ontology/entities/page",
    ):
        assert visitor.get(path, headers=alice_headers).status_code == 200
        refused = visitor.get(path, headers=bob_headers)
        assert (refused.status_code, refused.json()) == (404, {"detail": "Not found"})
        assert refused.headers["cache-control"] == "no-store"


def test_verified_mailbox_does_not_rebind_an_existing_provider_identity(
    publisher: TestClient,
    visitor: TestClient,
    db_session: Session,
    project: Project,
) -> None:
    from backend.tests.api.access.test_public_app_end_user_auth import _bearer, _signed_in_app
    from backend.tests.support import public_app_tokens as idp

    publisher.headers["X-Tenant-Id"] = str(DEFAULT_TEST_TENANT_ID)
    _, link = _signed_in_app(publisher, project)
    first = visitor.get(
        f"/api/public-apps/{link}/viewer",
        headers=_bearer(idp.token(sub="first", email_verified=True)),
    )
    assert first.status_code == 200, first.text
    replacement = visitor.get(
        f"/api/public-apps/{link}/viewer",
        headers=_bearer(idp.token(sub="replacement", email_verified=True)),
    )
    assert replacement.status_code == 401
    again = visitor.get(
        f"/api/public-apps/{link}/viewer",
        headers=_bearer(idp.token(sub="first", email_verified=True)),
    )
    assert again.status_code == 200
    assert again.json()["guest"]["id"] == first.json()["guest"]["id"]


def test_publisher_keys_cannot_bind_a_tenant_oidc_users_subject_or_grants(
    publisher: TestClient,
    visitor: TestClient,
    db_session: Session,
    project: Project,
    normal_user,
) -> None:
    from backend.core.middleware.principal_context import AccessPrincipal
    from backend.models.tenants.oidc_configs import TenantOidcConfig
    from backend.modules.permissions.data_access.store import replace_principal_grants
    from backend.tests.api.access.test_public_app_end_user_auth import _bearer, _signed_in_app
    from backend.tests.api.modeling.test_public_app_serving import _entity, _names
    from backend.tests.support import public_app_tokens as idp
    from backend.tests.support.guest_access import restrict_entity

    publisher.headers["X-Tenant-Id"] = str(DEFAULT_TEST_TENANT_ID)
    _, link = _signed_in_app(publisher, project)
    normal_user.auth_provider = "oidc"
    normal_user.external_id = "established-subject"
    normal_user.tenant_id = project.tenant_id
    db_session.add(normal_user)
    db_session.add(
        TenantOidcConfig(
            tenant_id=project.tenant_id,
            provider_url=idp.ISSUER,
            client_id="tenant-client",
            client_secret_encrypted="not-read-by-this-flow",
        )
    )
    db_session.flush()
    visible = _entity(db_session, project, "Visible to existing user")
    hidden = _entity(db_session, project, "Other team")
    defined = define_dimension(db_session, project, "team", ["staff", "other"])
    restrict_entity(db_session, defined, visible.id, "staff")
    restrict_entity(db_session, defined, hidden.id, "other")
    with owner_role(db_session):
        replace_principal_grants(
            db_session,
            project.id,
            AccessPrincipal("user", str(normal_user.id)),
            source_kind="direct",
            source_id=uuid.uuid4(),
            key_ids=[defined.keys["staff"]],
        )
    with owner_role(db_session):
        db_session.execute(
            text(
                "INSERT INTO access_principal_links("
                "tenant_id,project_id,principal_kind,principal_id,entity_id) "
                "VALUES(:tenant,:project,'user',:principal,:entity)"
            ),
            {
                "tenant": project.tenant_id,
                "project": project.id,
                "principal": str(normal_user.id),
                "entity": visible.id,
            },
        )
    headers = _bearer(idp.token(sub=normal_user.external_id, email="different@example.com"))
    viewer = visitor.get(f"/api/public-apps/{link}/viewer", headers=headers)
    assert viewer.status_code == 200, viewer.text
    assert viewer.json()["guest"] is not None
    assert viewer.json()["user"] is None
    assert viewer.json()["linked_record"] is None
    assert viewer.json()["keys"] == []
    page = visitor.get(f"/api/public-apps/{link}/ontology/entities/page", headers=headers)
    assert page.status_code == 200, page.text
    assert _names(page) == set()

    # The real account can still read with its own grants after normal Lodge
    # authentication; the publisher's keys never participate in this binding.
    from backend.tests.api.access.test_public_app_organization_access import _credential

    member_headers = _credential(publisher, normal_user, link, host="testserver")
    member = visitor.get(f"/api/public-apps/{link}/viewer", headers=member_headers)
    assert member.status_code == 200, member.text
    assert member.json()["user"]["id"] == str(normal_user.id)
    assert member.json()["guest"] is None
    assert _names(
        visitor.get(f"/api/public-apps/{link}/ontology/entities/page", headers=member_headers)
    ) == {"Visible to existing user"}

    # Another subject presenting the user's mailbox remains a separate guest.
    unrelated = visitor.get(
        f"/api/public-apps/{link}/viewer",
        headers=_bearer(
            idp.token(sub="another-subject", email=normal_user.email, email_verified=True)
        ),
    )
    assert unrelated.status_code == 200, unrelated.text
    assert unrelated.json()["user"] is None
    assert unrelated.json()["guest"] is not None
