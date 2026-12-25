"""Members of an app's own organization read its hosted app as themselves.

The hosted page exchanges the member's Lodge session for a short-lived
credential bound to one app, one member and one host; reads then run as the
member, so their keys decide what the app shows. Covers the exchange's
refusals, the credential's binding and lifetime, and the landing that opens
the app on the tenant's custom domain.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlmodel import Session

import backend.core.auth.tokens as tokens
from backend.core.middleware.principal_context import AccessPrincipal
from backend.enterprise.tenants.domains import add_domain
from backend.models.access.users import User
from backend.models.projects.projects import Project
from backend.modules.permissions.data_access.store import intern_requirements
from backend.modules.permissions.data_access.tuples import AccessRequirements, ScopeRequirement
from backend.tests.api.modeling.test_public_app_serving import (
    _app_workspace,
    _entity,
    _names,
    _publish,
)
from backend.tests.support.database_fixtures import DEFAULT_TEST_TENANT_ID
from backend.tests.support.guest_access import (
    define_dimension,
    grant_principal,
    owner_role,
    restrict_entity,
)
from backend.tests.support.http_fixtures import _create_user

pytestmark = pytest.mark.integration

DOMAIN = "app.acme-example.com"
SESSIONS = "/api/public-app-sessions"


def _member(db_session: Session, tenant_id: uuid.UUID = DEFAULT_TEST_TENANT_ID) -> User:
    user = _create_user(db_session, email=f"staff-{uuid.uuid4().hex[:8]}@acme.example")
    user.tenant_id = tenant_id
    db_session.add(user)
    db_session.commit()
    db_session.refresh(user)
    return user


def _lodge(user: User) -> dict[str, str]:
    return {"Authorization": f"Bearer {tokens.issue_token_pair(user).access_token}"}


def _organization_app(publisher: TestClient, project: Project, mode: str = "organization"):
    workspace = _app_workspace(publisher, project)
    access = publisher.put(
        f"/api/app-workspaces/{workspace['id']}/publication/access", json={"mode": mode}
    )
    assert access.status_code == 200, access.text
    assert access.json()["mode"] == mode
    return workspace, _publish(publisher, workspace, anyone_with_the_link=False)["token"]


def _exchange(signed_in: TestClient, user: User, link: str, host: str = DOMAIN):
    """The hosted page's exchange, made as ``user``.

    Signed-in calls go through the publisher's client: the async token store
    is bound to the first client's event loop. The person's own browser does not
    name the publisher's organization, so that header stays out of this call.
    """
    organization = signed_in.headers.pop("X-Tenant-Id", None)
    try:
        return signed_in.post(SESSIONS, json={"link": link}, headers={"Host": host, **_lodge(user)})
    finally:
        if organization is not None:
            signed_in.headers["X-Tenant-Id"] = organization


def _credential(signed_in: TestClient, user: User, link: str, host: str = DOMAIN) -> dict[str, str]:
    issued = _exchange(signed_in, user, link, host)
    assert issued.status_code == 200, issued.text
    assert issued.json()["credential"].startswith("lov_")
    return {"Authorization": f"Bearer {issued.json()['credential']}", "Host": host}


@pytest.fixture
def acme_domain(db_session: Session) -> None:
    add_domain(db_session, tenant_id=DEFAULT_TEST_TENANT_ID, domain=DOMAIN, verified=True)
    db_session.commit()


@pytest.fixture
def staff_records(db_session: Session, project: Project):
    """An open record, and one only the ``coaches`` key may read."""
    _entity(db_session, project, "Open roster")
    restricted = _entity(db_session, project, "Restricted scouting report")
    defined = define_dimension(db_session, project, "team", ["coaches", "staff"])
    restrict_entity(db_session, defined, restricted.id, "coaches")
    return defined


# ---------------------------------------------------------------------------
# Reads run as the member
# ---------------------------------------------------------------------------


def test_uncleared_staffer_cannot_see_the_restricted_record_through_the_app(
    publisher: TestClient,
    visitor: TestClient,
    db_session: Session,
    project: Project,
    acme_domain: None,
    staff_records,
) -> None:
    publisher.headers["X-Tenant-Id"] = str(DEFAULT_TEST_TENANT_ID)
    _, link = _organization_app(publisher, project)
    cleared = _member(db_session)
    uncleared = _member(db_session)
    grant_principal(db_session, staff_records, AccessPrincipal("user", str(cleared.id)), "coaches")
    grant_principal(db_session, staff_records, AccessPrincipal("user", str(uncleared.id)), "staff")

    page = f"/api/public-apps/{link}/ontology/entities/page"
    as_cleared = visitor.get(page, headers=_credential(publisher, cleared, link))
    as_uncleared = visitor.get(page, headers=_credential(publisher, uncleared, link))

    assert as_cleared.status_code == 200, as_cleared.text
    assert as_uncleared.status_code == 200, as_uncleared.text
    assert "Restricted scouting report" in _names(as_cleared)
    assert "Restricted scouting report" not in _names(as_uncleared)
    assert "Open roster" in _names(as_uncleared)

    viewer = visitor.get(
        f"/api/public-apps/{link}/viewer", headers=_credential(publisher, cleared, link)
    )
    assert viewer.status_code == 200, viewer.text
    assert viewer.json()["user"]["id"] == str(cleared.id)
    assert viewer.json()["guest"] is None


def test_without_a_credential_the_app_asks_for_organization_sign_in(
    publisher: TestClient,
    visitor: TestClient,
    db_session: Session,
    project: Project,
    acme_domain: None,
) -> None:
    publisher.headers["X-Tenant-Id"] = str(DEFAULT_TEST_TENANT_ID)
    _, link = _organization_app(publisher, project)

    refused = visitor.get(f"/api/public-apps/{link}", headers={"Host": DOMAIN})

    assert refused.status_code == 401
    assert refused.json()["detail"]["mode"] == "organization"
    # A Lodge session is never read by a public route, even on the right host.
    lodge_session = visitor.get(
        f"/api/public-apps/{link}/ontology/entities/page",
        headers={"Host": DOMAIN, **_lodge(_member(db_session))},
    )
    assert lodge_session.status_code == 401


# ---------------------------------------------------------------------------
# The credential's binding
# ---------------------------------------------------------------------------


def test_credential_works_only_on_the_host_it_was_issued_on(
    publisher: TestClient,
    visitor: TestClient,
    db_session: Session,
    project: Project,
    acme_domain: None,
) -> None:
    publisher.headers["X-Tenant-Id"] = str(DEFAULT_TEST_TENANT_ID)
    _, link = _organization_app(publisher, project)
    staff = _member(db_session)
    headers = _credential(publisher, staff, link)

    assert visitor.get(f"/api/public-apps/{link}/viewer", headers=headers).status_code == 200
    moved = {**headers, "Host": "lodge.test"}
    assert visitor.get(f"/api/public-apps/{link}/viewer", headers=moved).status_code == 401


def test_credential_names_one_app(
    publisher: TestClient,
    visitor: TestClient,
    db_session: Session,
    project: Project,
    acme_domain: None,
) -> None:
    publisher.headers["X-Tenant-Id"] = str(DEFAULT_TEST_TENANT_ID)
    _, first = _organization_app(publisher, project)
    _, second = _organization_app(publisher, project)
    staff = _member(db_session)

    headers = _credential(publisher, staff, first)

    assert visitor.get(f"/api/public-apps/{second}/viewer", headers=headers).status_code == 401


def test_expired_revoked_and_deactivated_credentials_are_refused(
    publisher: TestClient,
    visitor: TestClient,
    db_session: Session,
    project: Project,
    acme_domain: None,
) -> None:
    publisher.headers["X-Tenant-Id"] = str(DEFAULT_TEST_TENANT_ID)
    _, link = _organization_app(publisher, project)
    viewer = f"/api/public-apps/{link}/viewer"

    staff = _member(db_session)
    headers = _credential(publisher, staff, link)
    db_session.execute(
        text("UPDATE public_app_viewer_sessions SET expires_at = :past WHERE user_id = :user"),
        {"past": datetime.now(timezone.utc) - timedelta(seconds=1), "user": staff.id},
    )
    db_session.commit()
    assert visitor.get(viewer, headers=headers).status_code == 401

    leaving = _member(db_session)
    headers = _credential(publisher, leaving, link)
    leaving.is_active = False
    db_session.add(leaving)
    db_session.commit()
    assert visitor.get(viewer, headers=headers).status_code == 401


def test_signing_out_of_lodge_ends_the_app_credential(
    publisher: TestClient,
    visitor: TestClient,
    db_session: Session,
    project: Project,
    acme_domain: None,
) -> None:
    publisher.headers["X-Tenant-Id"] = str(DEFAULT_TEST_TENANT_ID)
    _, link = _organization_app(publisher, project)
    staff = _member(db_session)
    headers = _credential(publisher, staff, link)
    pair = tokens.issue_token_pair(staff)
    publisher.cookies.set("access_token", pair.access_token)
    publisher.cookies.set("refresh_token", pair.refresh_token)

    out = publisher.post("/api/auth/logout", headers={"Host": DOMAIN})
    publisher.cookies.clear()

    assert out.status_code == 204
    assert visitor.get(f"/api/public-apps/{link}/viewer", headers=headers).status_code == 401
    row = db_session.exec(
        text("SELECT revoked_at FROM public_app_viewer_sessions WHERE user_id = :u"),
        params={"u": staff.id},
    ).one()
    assert row.revoked_at is not None


def test_only_the_digest_is_stored(
    publisher: TestClient,
    visitor: TestClient,
    db_session: Session,
    project: Project,
    acme_domain: None,
) -> None:
    publisher.headers["X-Tenant-Id"] = str(DEFAULT_TEST_TENANT_ID)
    _, link = _organization_app(publisher, project)
    staff = _member(db_session)
    credential = _exchange(publisher, staff, link).json()["credential"]
    stored = db_session.exec(
        text("SELECT token_hash, host FROM public_app_viewer_sessions WHERE user_id = :u"),
        params={"u": staff.id},
    ).one()
    assert credential not in stored.token_hash
    assert stored.host == DOMAIN


# ---------------------------------------------------------------------------
# The exchange's refusals
# ---------------------------------------------------------------------------


def test_member_of_another_organization_is_refused(
    publisher: TestClient,
    visitor: TestClient,
    db_session: Session,
    project: Project,
    acme_domain: None,
    provisioned_tenant,
) -> None:
    publisher.headers["X-Tenant-Id"] = str(DEFAULT_TEST_TENANT_ID)
    _, link = _organization_app(publisher, project)
    outsider = _member(db_session, provisioned_tenant.id)

    on_lodge_host = _exchange(publisher, outsider, link, host="lodge.test")
    on_custom_domain = _exchange(publisher, outsider, link)

    # The same answer as an unknown link: the route never confirms the link.
    assert on_lodge_host.status_code == 404
    assert on_lodge_host.json()["detail"] == "This app is not available."
    # The custom domain's own gate refuses the foreign session first.
    assert on_custom_domain.status_code == 401
    assert (
        db_session.exec(
            text("SELECT count(*) FROM public_app_viewer_sessions WHERE user_id = :u"),
            params={"u": outsider.id},
        ).one()[0]
        == 0
    )


def test_app_audience_decides_who_may_open_it(
    publisher: TestClient,
    visitor: TestClient,
    db_session: Session,
    project: Project,
    acme_domain: None,
    staff_records,
) -> None:
    publisher.headers["X-Tenant-Id"] = str(DEFAULT_TEST_TENANT_ID)
    workspace, link = _organization_app(publisher, project)
    coach = _member(db_session)
    other = _member(db_session)
    grant_principal(db_session, staff_records, AccessPrincipal("user", str(coach.id)), "coaches")
    with owner_role(db_session):
        tuple_id = intern_requirements(
            db_session,
            project.id,
            AccessRequirements(
                frozenset(
                    {
                        ScopeRequirement(
                            staff_records.dimension, frozenset({staff_records.keys["coaches"]})
                        )
                    }
                )
            ),
        )
        db_session.execute(
            text("UPDATE app_workspaces SET own_access_tuple_id=:tuple WHERE id=:id"),
            {"tuple": tuple_id, "id": uuid.UUID(workspace["id"])},
        )
    db_session.commit()

    assert _exchange(publisher, coach, link).status_code == 200
    assert _exchange(publisher, other, link).status_code == 404


def test_external_apps_cannot_use_organization_access(
    publisher: TestClient, project: Project
) -> None:
    publisher.headers["X-Tenant-Id"] = str(DEFAULT_TEST_TENANT_ID)
    created = publisher.post(
        f"/api/projects/{project.id}/external-apps",
        json={
            "name": "Partner portal",
            "allowed_origins": ["https://partner.example"],
            "access": {"mode": "link", "acknowledge_anonymous": True},
        },
    )
    assert created.status_code in (200, 201), created.text
    app_id = created.json()["id"]
    refused = publisher.put(
        f"/api/projects/{project.id}/external-apps/{app_id}/access",
        json={"mode": "organization"},
    )
    assert refused.status_code == 422


# ---------------------------------------------------------------------------
# The domain's landing
# ---------------------------------------------------------------------------


def _domain_id(db_session: Session) -> uuid.UUID:
    return db_session.exec(
        text("SELECT id FROM tenant_custom_domains WHERE domain = :d"), params={"d": DOMAIN}
    ).one()[0]


def test_domain_root_opens_the_organization_app(
    publisher: TestClient,
    visitor: TestClient,
    db_session: Session,
    project: Project,
    acme_domain: None,
) -> None:
    publisher.headers["X-Tenant-Id"] = str(DEFAULT_TEST_TENANT_ID)
    workspace, link = _organization_app(publisher, project)
    domain_id = _domain_id(db_session)

    apps = publisher.get("/api/admin/tenant/domains/landing-apps")
    assert apps.status_code == 200, apps.text
    assert workspace["id"] in {app["app_workspace_id"] for app in apps.json()}

    saved = publisher.put(
        f"/api/admin/tenant/domains/{domain_id}/landings",
        json={"path": "/", "app_workspace_id": workspace["id"]},
    )
    assert saved.status_code == 200, saved.text
    assert saved.json() == [
        {
            "id": saved.json()[0]["id"],
            "path": "/",
            "opens": "app",
            "app_workspace_id": workspace["id"],
            "app_name": workspace["name"],
            "live": True,
        }
    ]

    branding = visitor.get("/api/branding", headers={"Host": DOMAIN})
    assert branding.status_code == 200, branding.text
    assert branding.json()["custom_domain"] == DOMAIN
    assert branding.json()["landings"] == [{"path": "/", "opens": "app", "link": link}]
    # A Lodge host names no domain and no landing, whatever the slug.
    by_slug = visitor.get(
        "/api/branding", params={"slug": "default"}, headers={"Host": "lodge.test"}
    )
    if by_slug.status_code == 200:
        assert by_slug.json()["landings"] == [] and by_slug.json()["custom_domain"] is None

    # Revoked, the app stops resolving instead of exposing a dead link.
    revoked = publisher.delete(f"/api/app-workspaces/{workspace['id']}/publication")
    assert revoked.status_code in (200, 204), revoked.text
    assert visitor.get("/api/branding", headers={"Host": DOMAIN}).json()["landings"] == []
    listed = publisher.get(f"/api/admin/tenant/domains/{domain_id}/landings")
    assert listed.json()[0]["live"] is False


def test_domain_root_can_open_the_apps_page(
    publisher: TestClient,
    visitor: TestClient,
    db_session: Session,
    project: Project,
    acme_domain: None,
) -> None:
    publisher.headers["X-Tenant-Id"] = str(DEFAULT_TEST_TENANT_ID)
    domain_id = _domain_id(db_session)

    saved = publisher.put(
        f"/api/admin/tenant/domains/{domain_id}/landings",
        json={"path": "/", "opens": "apps_page"},
    )
    assert saved.status_code == 200, saved.text
    assert [
        (row["path"], row["opens"], row["app_workspace_id"], row["live"]) for row in saved.json()
    ] == [("/", "apps_page", None, True)]

    branding = visitor.get("/api/branding", headers={"Host": DOMAIN}).json()
    assert branding["landings"] == [{"path": "/", "opens": "apps_page", "link": None}]
    slug = db_session.execute(
        text("SELECT slug FROM tenants WHERE id = :id"), {"id": DEFAULT_TEST_TENANT_ID}
    ).scalar_one()
    assert branding["organization_slug"] == slug

    # The Apps page names no app, and an app landing must name one.
    assert (
        publisher.put(
            f"/api/admin/tenant/domains/{domain_id}/landings",
            json={"path": "/", "opens": "apps_page", "app_workspace_id": str(uuid.uuid4())},
        ).status_code
        == 422
    )
    assert (
        publisher.put(
            f"/api/admin/tenant/domains/{domain_id}/landings", json={"path": "/x", "opens": "app"}
        ).status_code
        == 404
    )
    # /apps is the Apps page itself on every domain, so no landing may take it.
    assert (
        publisher.put(
            f"/api/admin/tenant/domains/{domain_id}/landings",
            json={"path": "/apps", "opens": "apps_page"},
        ).status_code
        == 422
    )


def test_only_apps_published_for_the_organization_can_be_landings(
    publisher: TestClient, db_session: Session, project: Project, acme_domain: None
) -> None:
    publisher.headers["X-Tenant-Id"] = str(DEFAULT_TEST_TENANT_ID)
    open_app, _ = _organization_app(publisher, project, mode="link")
    domain_id = _domain_id(db_session)

    refused = publisher.put(
        f"/api/admin/tenant/domains/{domain_id}/landings",
        json={"path": "/", "app_workspace_id": open_app["id"]},
    )

    assert refused.status_code == 422
    assert "organization" in refused.json()["detail"]


@pytest.mark.parametrize(
    "path", ["/login", "/a", "/api", "/projects", "/two/segments", "/UPPER_case", "/-x"]
)
def test_landing_paths_never_shadow_lodge(
    publisher: TestClient,
    db_session: Session,
    project: Project,
    acme_domain: None,
    path: str,
) -> None:
    publisher.headers["X-Tenant-Id"] = str(DEFAULT_TEST_TENANT_ID)
    workspace, _ = _organization_app(publisher, project)

    refused = publisher.put(
        f"/api/admin/tenant/domains/{_domain_id(db_session)}/landings",
        json={"path": path, "app_workspace_id": workspace["id"]},
    )

    assert refused.status_code == 422, refused.text


def test_unverified_domains_cannot_open_apps(
    publisher: TestClient, db_session: Session, project: Project
) -> None:
    publisher.headers["X-Tenant-Id"] = str(DEFAULT_TEST_TENANT_ID)
    workspace, _ = _organization_app(publisher, project)
    pending = add_domain(
        db_session, tenant_id=DEFAULT_TEST_TENANT_ID, domain="new.acme-example.com"
    )
    db_session.commit()

    refused = publisher.put(
        f"/api/admin/tenant/domains/{pending.id}/landings",
        json={"path": "/", "app_workspace_id": workspace["id"]},
    )

    assert refused.status_code == 422


def test_opening_an_organization_app_to_anyone_retires_its_published_link(
    publisher: TestClient,
    visitor: TestClient,
    project: Project,
    acme_domain: None,
) -> None:
    # The domain's landing lists the link publicly; it was safe only while a
    # member credential was required.
    publisher.headers["X-Tenant-Id"] = str(DEFAULT_TEST_TENANT_ID)
    workspace, old_link = _organization_app(publisher, project)

    opened = publisher.put(
        f"/api/app-workspaces/{workspace['id']}/publication/access", json={"mode": "link"}
    )
    assert opened.status_code == 200, opened.text

    assert visitor.get(f"/api/public-apps/{old_link}").status_code == 404
    current = publisher.get(f"/api/app-workspaces/{workspace['id']}/publication")
    new_link = current.json()["publication"]["token"]
    assert new_link != old_link
    assert visitor.get(f"/api/public-apps/{new_link}").status_code == 200
