"""A hosted app published without an access choice is for its organization only.

Opening an app to anyone with the link is always an explicit choice. Covers the
default audience as the serving path, the access API, the publish path and the
domain landings see it; the link rotation when such an app is opened to
anyone; and the migration that keeps already-published apps anonymous.
"""

from __future__ import annotations

import importlib.util
import uuid
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlmodel import Session, select

from backend.models.access.users import User
from backend.models.audit.logs import AuditLog
from backend.models.projects.projects import Project
from backend.models.workspaces.app_publications import PublicAppPublication
from backend.models.workspaces.public_app_access import PublicAppAccessPolicy
from backend.tests.api.access.test_public_app_organization_access import (
    DOMAIN,
    _credential,
    _domain_id,
    _member,
    acme_domain,  # noqa: F401  (fixture)
)
from backend.tests.api.apps.test_public_app_publication_eligibility import (
    _private_app,
    _publish_request,
)
from backend.tests.api.modeling.test_public_app_serving import (
    _app_workspace,
    _entity,
    _names,
    _publish,
)
from backend.tests.support.database_fixtures import DEFAULT_TEST_TENANT_ID
from backend.tests.support.database_roles import owner_role

pytestmark = pytest.mark.integration

_MIGRATION = Path(__file__).parents[3] / "migrations/versions/0916_hosted_app_org_default.py"


@pytest.fixture(autouse=True)
def _administer_the_apps_tenant(publisher: TestClient) -> None:
    publisher.headers["X-Tenant-Id"] = str(DEFAULT_TEST_TENANT_ID)


def _access_url(workspace: dict) -> str:
    return f"/api/app-workspaces/{workspace['id']}/publication/access"


def _unconfigured_app(publisher: TestClient, project: Project) -> tuple[dict, str]:
    """An app published with no access ever chosen."""
    workspace = _app_workspace(publisher, project)
    return workspace, _publish(publisher, workspace, anyone_with_the_link=False)["token"]


def _policy(session: Session, workspace: dict) -> PublicAppAccessPolicy | None:
    session.expire_all()
    return session.exec(
        select(PublicAppAccessPolicy).where(
            PublicAppAccessPolicy.app_workspace_id == uuid.UUID(workspace["id"])
        )
    ).first()


def test_an_app_published_without_an_access_choice_refuses_anonymous_visitors(
    publisher: TestClient, visitor: TestClient, db_session: Session, project: Project
) -> None:
    workspace, link = _unconfigured_app(publisher, project)

    manifest = visitor.get(f"/api/public-apps/{link}")
    page = visitor.get(
        f"/api/public-apps/{link}/ontology/entities/page", params={"view": "summary"}
    )

    assert manifest.status_code == 401, manifest.text
    assert manifest.json()["detail"]["code"] == "sign_in_required"
    assert manifest.json()["detail"]["mode"] == "organization"
    assert manifest.headers["cache-control"] == "no-store"
    assert page.status_code == 401
    assert page.json()["detail"]["mode"] == "organization"
    # Publishing stored the default as an explicit, audited policy: code from
    # before the default, during a rolling deploy or after a rollback, reads a
    # missing policy as anyone with the link.
    policy = _policy(db_session, workspace)
    assert policy is not None and policy.mode == "organization"
    event = db_session.exec(
        select(AuditLog).where(
            AuditLog.event_type == "public_app.access_changed",
            AuditLog.target_id == workspace["id"],
        )
    ).one()
    assert event.details["mode"] == "organization"
    assert event.details["chosen_by"] == "publish_default"
    access = publisher.get(_access_url(workspace))
    assert access.status_code == 200, access.text
    assert access.json() == {"mode": "organization", "sign_in": None}
    # Republishing keeps the stored choice and records nothing new.
    _publish(publisher, workspace, anyone_with_the_link=False)
    assert _policy(db_session, workspace).id == policy.id


def test_an_app_without_an_organization_must_choose_its_audience_before_publishing(
    publisher: TestClient, visitor: TestClient, db_session: Session, project: Project
) -> None:
    workspace = _app_workspace(publisher, project)
    with owner_role(db_session):
        db_session.connection().execute(
            text("UPDATE app_workspaces SET tenant_id = NULL WHERE id = :id"),
            {"id": uuid.UUID(workspace["id"])},
        )

    refused = _publish_request(publisher, workspace)

    assert refused.status_code == 409, refused.text
    assert "choose who can open it" in refused.json()["detail"]
    assert _policy(db_session, workspace) is None


def test_a_never_configured_unpublished_app_reports_organization_access(
    publisher: TestClient, project: Project
) -> None:
    workspace = _app_workspace(publisher, project)

    access = publisher.get(_access_url(workspace))

    assert access.status_code == 200, access.text
    assert access.json() == {"mode": "organization", "sign_in": None}


@pytest.mark.usefixtures("acme_domain")
def test_a_member_of_the_organization_opens_an_app_published_without_an_access_choice(
    publisher: TestClient,
    visitor: TestClient,
    db_session: Session,
    project: Project,
) -> None:
    _entity(db_session, project, "Open roster")
    _, link = _unconfigured_app(publisher, project)
    member = _member(db_session)
    headers = _credential(publisher, member, link)

    manifest = visitor.get(f"/api/public-apps/{link}", headers=headers)
    page = visitor.get(
        f"/api/public-apps/{link}/ontology/entities/page",
        params={"view": "summary", "limit": 50},
        headers=headers,
    )
    viewer = visitor.get(f"/api/public-apps/{link}/viewer", headers=headers)

    assert manifest.status_code == 200, manifest.text
    assert manifest.json()["access"] == {
        "mode": "organization",
        "sign_in_url": None,
        "embed_origins": [],
    }
    assert page.status_code == 200, page.text
    assert "Open roster" in _names(page)
    assert viewer.status_code == 200, viewer.text
    assert viewer.json()["user"]["id"] == str(member.id)


def test_a_private_app_publishes_to_its_organization_without_an_access_choice(
    publisher: TestClient,
    visitor: TestClient,
    db_session: Session,
    project: Project,
    admin_user: User,
) -> None:
    workspace, _ = _private_app(publisher, db_session, project, admin_user)

    published = _publish_request(publisher, workspace)

    assert published.status_code == 200, published.text
    link = published.json()["publication"]["token"]
    assert visitor.get(f"/api/public-apps/{link}").status_code == 401
    assert publisher.get(_access_url(workspace)).json()["mode"] == "organization"
    assert _policy(db_session, workspace).mode == "organization"
    # Opening the private app to anyone with the link is still refused.
    refused = publisher.put(_access_url(workspace), json={"mode": "link"})
    assert refused.status_code == 409, refused.text
    assert "private" in refused.json()["detail"]
    assert _policy(db_session, workspace).mode == "organization"
    assert visitor.get(f"/api/public-apps/{link}").status_code == 401


def test_an_app_explicitly_opened_to_anyone_with_the_link_still_serves_anonymously(
    publisher: TestClient, visitor: TestClient, db_session: Session, project: Project
) -> None:
    _entity(db_session, project, "Open roster")
    workspace = _app_workspace(publisher, project)
    opened = publisher.put(_access_url(workspace), json={"mode": "link"})
    assert opened.status_code == 200, opened.text
    assert opened.json() == {"mode": "link", "sign_in": None}
    link = _publish(publisher, workspace, anyone_with_the_link=False)["token"]

    manifest = visitor.get(f"/api/public-apps/{link}")
    page = visitor.get(
        f"/api/public-apps/{link}/ontology/entities/page",
        params={"view": "summary", "limit": 50},
    )

    assert manifest.status_code == 200, manifest.text
    assert manifest.json()["access"] == {"mode": "link", "sign_in_url": None, "embed_origins": []}
    assert manifest.headers["cache-control"] == "public, no-cache"
    assert page.status_code == 200, page.text
    assert "Open roster" in _names(page)
    assert publisher.get(_access_url(workspace)).json()["mode"] == "link"
    policy = _policy(db_session, workspace)
    assert policy is not None and policy.mode == "link"


@pytest.mark.usefixtures("acme_domain")
def test_the_domain_landing_lists_apps_published_by_default_and_never_anonymous_ones(
    publisher: TestClient,
    visitor: TestClient,
    db_session: Session,
    project: Project,
) -> None:
    default_app, default_link = _unconfigured_app(publisher, project)
    open_app = _app_workspace(publisher, project)
    _publish(publisher, open_app)
    domain_id = _domain_id(db_session)

    apps = publisher.get("/api/admin/tenant/domains/landing-apps")

    assert apps.status_code == 200, apps.text
    listed = {app["app_workspace_id"] for app in apps.json()}
    assert default_app["id"] in listed
    assert open_app["id"] not in listed

    saved = publisher.put(
        f"/api/admin/tenant/domains/{domain_id}/landings",
        json={"path": "/", "app_workspace_id": default_app["id"]},
    )
    assert saved.status_code == 200, saved.text
    assert saved.json()[0]["live"] is True
    branding = visitor.get("/api/branding", headers={"Host": DOMAIN})
    assert branding.status_code == 200, branding.text
    assert branding.json()["landings"] == [{"path": "/", "opens": "app", "link": default_link}]

    refused = publisher.put(
        f"/api/admin/tenant/domains/{domain_id}/landings",
        json={"path": "/open", "app_workspace_id": open_app["id"]},
    )
    assert refused.status_code == 422, refused.text
    assert "organization" in refused.json()["detail"]


@pytest.mark.usefixtures("acme_domain")
def test_opening_an_app_published_by_default_to_anyone_retires_its_link(
    publisher: TestClient,
    visitor: TestClient,
    db_session: Session,
    project: Project,
) -> None:
    # An organization app may be listed on the domain's landing; its link was
    # safe only while a member credential was required.
    workspace, old_link = _unconfigured_app(publisher, project)

    opened = publisher.put(_access_url(workspace), json={"mode": "link"})

    assert opened.status_code == 200, opened.text
    assert visitor.get(f"/api/public-apps/{old_link}").status_code == 404
    current = publisher.get(f"/api/app-workspaces/{workspace['id']}/publication")
    new_link = current.json()["publication"]["token"]
    assert new_link != old_link
    assert visitor.get(f"/api/public-apps/{new_link}").status_code == 200
    events = db_session.exec(
        select(AuditLog).where(
            AuditLog.event_type == "public_app.access_changed",
            AuditLog.target_id == workspace["id"],
        )
    ).all()
    opened_event = next(event for event in events if event.details["mode"] == "link")
    assert opened_event.details["previous_mode"] == "organization"
    assert opened_event.details["link_rotated"] is True


def _migration():
    spec = importlib.util.spec_from_file_location("hosted_app_org_default", _MIGRATION)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _modes(connection, *workspaces: dict) -> dict[str, list[str]]:
    rows = connection.execute(
        text(
            "SELECT app_workspace_id::text, mode FROM public_app_access_policies "
            "WHERE app_workspace_id = ANY(CAST(:ids AS uuid[]))"
        ),
        {"ids": [w["id"] for w in workspaces]},
    ).all()
    found: dict[str, list[str]] = {w["id"]: [] for w in workspaces}
    for workspace_id, mode in rows:
        found[workspace_id].append(mode)
    return found


def _chosen_row(connection, workspace: dict):
    return connection.execute(
        text(
            "SELECT id, mode, updated_at FROM public_app_access_policies "
            "WHERE app_workspace_id = :id"
        ),
        {"id": uuid.UUID(workspace["id"])},
    ).one()


def _mode_default(connection) -> str:
    return connection.execute(
        text(
            "SELECT column_default FROM information_schema.columns "
            "WHERE table_schema = 'public' AND table_name = 'public_app_access_policies' "
            "AND column_name = 'mode'"
        )
    ).scalar_one()


def _forget_policies(connection, *workspaces: dict) -> None:
    """Remove the rows publishing stored: apps published by code before 0916."""
    connection.execute(
        text(
            "DELETE FROM public_app_access_policies "
            "WHERE app_workspace_id = ANY(CAST(:ids AS uuid[]))"
        ),
        {"ids": [w["id"] for w in workspaces]},
    )


def test_the_migration_keeps_already_published_apps_open_to_anyone_with_the_link(
    publisher: TestClient,
    db_session: Session,
    project: Project,
) -> None:
    published, _ = _unconfigured_app(publisher, project)
    revoked, _ = _unconfigured_app(publisher, project)
    assert publisher.delete(f"/api/app-workspaces/{revoked['id']}/publication").status_code == 204
    chosen = _app_workspace(publisher, project)
    assert publisher.put(_access_url(chosen), json={"mode": "organization"}).status_code == 200
    _publish(publisher, chosen, anyone_with_the_link=False)
    unpublished = _app_workspace(publisher, project)
    chosen_policy = _policy(db_session, chosen)
    assert chosen_policy is not None
    assert (
        db_session.exec(
            select(PublicAppPublication).where(
                PublicAppPublication.app_workspace_id == uuid.UUID(revoked["id"])
            )
        )
        .one()
        .revoked_at
        is not None
    )
    migration = _migration()
    # The publish requests ran in this test's transaction; the migration's
    # statements run in a savepoint of it, as the schema owner, and are rolled
    # back afterwards. (upgrade() runs them through execute_with_lock_retries,
    # which needs its own autocommit transactions.)
    with owner_role(db_session):
        savepoint = db_session.begin_nested()
        connection = db_session.connection()
        try:
            # The schema and rows as revision 0915 left them.
            _forget_policies(connection, published, revoked)
            connection.execute(text(migration.LINK_DEFAULT))
            before = _modes(connection, published, revoked, chosen, unpublished)
            assert before == {
                published["id"]: [],
                revoked["id"]: [],
                chosen["id"]: ["organization"],
                unpublished["id"]: [],
            }
            chosen_row = _chosen_row(connection, chosen)
            assert chosen_row.id == chosen_policy.id

            connection.execute(text(migration.PIN_PUBLISHED_LINKS))
            connection.execute(text(migration.ORGANIZATION_DEFAULT))

            after = _modes(connection, published, revoked, chosen, unpublished)
            assert after == {
                published["id"]: ["link"],
                revoked["id"]: ["link"],
                chosen["id"]: ["organization"],
                unpublished["id"]: [],
            }
            assert tuple(_chosen_row(connection, chosen)) == tuple(chosen_row)
            backfilled = connection.execute(
                text(
                    "SELECT a.tenant_id, a.project_id, a.issuer FROM public_app_access_policies a "
                    "WHERE a.app_workspace_id = :id"
                ),
                {"id": uuid.UUID(published["id"])},
            ).one()
            assert backfilled.tenant_id == project.tenant_id
            assert backfilled.project_id == project.id
            assert backfilled.issuer is None
            assert _mode_default(connection).startswith("'organization'")
            # Running it again changes nothing.
            connection.execute(text(migration.PIN_PUBLISHED_LINKS))
            assert _modes(connection, published, revoked, chosen, unpublished) == after
        finally:
            savepoint.rollback()


def test_the_downgrade_keeps_apps_published_by_default_closed_to_anonymous_visitors(
    publisher: TestClient,
    db_session: Session,
    project: Project,
) -> None:
    # Code before 0916 reads a missing policy as anyone with the link; an app
    # published for its organization must not open up when it takes over.
    published, _ = _unconfigured_app(publisher, project)
    opened = _app_workspace(publisher, project)
    _publish(publisher, opened)
    unpublished = _app_workspace(publisher, project)
    migration = _migration()
    with owner_role(db_session):
        savepoint = db_session.begin_nested()
        connection = db_session.connection()
        try:
            _forget_policies(connection, published)

            connection.execute(text(migration.PIN_PUBLISHED_ORGANIZATION))
            connection.execute(text(migration.LINK_DEFAULT))

            assert _modes(connection, published, opened, unpublished) == {
                published["id"]: ["organization"],
                opened["id"]: ["link"],
                unpublished["id"]: [],
            }
            assert _mode_default(connection).startswith("'link'")
        finally:
            savepoint.rollback()


def test_the_migration_steps_are_what_upgrade_and_downgrade_run(monkeypatch) -> None:
    migration = _migration()
    ran: list[list[str]] = []
    monkeypatch.setattr(
        migration, "execute_with_lock_retries", lambda _op, steps: ran.append(steps)
    )

    migration.upgrade()
    migration.downgrade()

    assert ran == [
        [migration.PIN_PUBLISHED_LINKS, migration.ORGANIZATION_DEFAULT],
        [migration.PIN_PUBLISHED_ORGANIZATION, migration.LINK_DEFAULT],
    ]
