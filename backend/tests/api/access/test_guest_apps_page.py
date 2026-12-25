"""Guests open only the apps they were granted, and their Apps page lists exactly those."""

from __future__ import annotations

import re
import uuid
from datetime import datetime

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlmodel import Session

from backend.models.projects.projects import Project
from backend.tests.api.access.test_public_app_guests import (
    _invite,
    _Mailbox,
    _page,
    _sign_in,
    mailbox,  # noqa: F401 - fixture
)
from backend.tests.api.modeling.test_public_app_serving import _entity, _publish
from backend.tests.support.database_fixtures import DEFAULT_TEST_TENANT_ID
from backend.tests.support.database_roles import owner_role

pytestmark = pytest.mark.integration


@pytest.fixture(autouse=True)
def _administer_the_apps_tenant(publisher: TestClient) -> None:
    publisher.headers["X-Tenant-Id"] = str(DEFAULT_TEST_TENANT_ID)


def _named_guest_app(publisher: TestClient, project: Project, name: str) -> tuple[dict, str]:
    created = publisher.post(
        "/api/app-workspaces", json={"project_id": str(project.id), "name": name}
    )
    assert created.status_code == 201, created.text
    workspace = created.json()
    access = publisher.put(
        f"/api/app-workspaces/{workspace['id']}/publication/access", json={"mode": "guest_link"}
    )
    assert access.status_code == 200, access.text
    return workspace, _publish(publisher, workspace, anyone_with_the_link=False)["token"]


def _slug(db_session: Session) -> str:
    return db_session.execute(
        text("SELECT slug FROM tenants WHERE id = :id"), {"id": DEFAULT_TEST_TENANT_ID}
    ).scalar_one()


def _session_times(db_session: Session, headers: dict[str, str]) -> dict[str, datetime]:
    from backend.modules.guests.sessions import digest

    credential = headers["Authorization"].removeprefix("Bearer ")
    db_session.expire_all()
    row = db_session.execute(
        text("SELECT created_at, expires_at FROM guest_sessions WHERE token_hash = :hash"),
        {"hash": digest(credential)},
    ).one()
    return dict(row._mapping)


def _apps(visitor: TestClient, link: str, headers: dict[str, str]):
    return visitor.get(f"/api/public-apps/{link}/guest/apps", headers=headers)


def test_a_guest_signs_in_only_to_the_apps_they_were_granted(
    publisher: TestClient,
    visitor: TestClient,
    db_session: Session,
    project: Project,
    mailbox: _Mailbox,  # noqa: F811
) -> None:
    _entity(db_session, project, "Open Record")
    schedule, schedule_link = _named_guest_app(publisher, project, "Schedule")
    _staff, staff_link = _named_guest_app(publisher, project, "Staff Planner")
    guest = _invite(publisher, schedule, "ada@example.com")
    assert [app["name"] for app in guest["apps"]] == ["Schedule"]
    assert guest["apps"][0]["available"] is True

    # No link is sent for an app the guest was not granted, and none is issued.
    sent_before = len(mailbox.sent)
    asked = visitor.post(
        f"/api/public-apps/{staff_link}/guest/sign-in-link", json={"email": "ada@example.com"}
    )
    assert asked.status_code == 202
    assert len(mailbox.sent) == sent_before

    # The granted app signs in and reads.
    headers = _sign_in(visitor, mailbox, schedule_link, "ada@example.com")
    assert _page(visitor, schedule_link, headers).status_code == 200
    # Its session does not open the other app.
    assert _page(visitor, staff_link, headers).status_code == 401


def test_taking_an_app_away_ends_the_guest_session_on_it_at_once(
    publisher: TestClient,
    visitor: TestClient,
    db_session: Session,
    project: Project,
    mailbox: _Mailbox,  # noqa: F811
) -> None:
    _entity(db_session, project, "Open Record")
    schedule, link = _named_guest_app(publisher, project, "Schedule")
    guest = _invite(publisher, schedule, "ada@example.com")
    headers = _sign_in(visitor, mailbox, link, "ada@example.com")
    # A second link, emailed before the app is taken away, must not work after.
    visitor.post(f"/api/public-apps/{link}/guest/sign-in-link", json={"email": "ada@example.com"})
    pending_link = mailbox.link_for("ada@example.com")
    assert _page(visitor, link, headers).status_code == 200

    removed = publisher.delete(f"/api/admin/guests/{guest['id']}/apps/{schedule['id']}")
    assert removed.status_code == 200, removed.text
    assert removed.json()["apps"] == []
    assert _page(visitor, link, headers).status_code == 401
    redeemed = visitor.post(f"/api/public-apps/{link}/guest/session", json={"link": pending_link})
    assert redeemed.status_code in (401, 404), redeemed.text
    assert (
        publisher.delete(f"/api/admin/guests/{guest['id']}/apps/{schedule['id']}").status_code
        == 404
    )

    # Granting it back lets the guest sign in again.
    granted = publisher.post(
        f"/api/admin/guests/{guest['id']}/apps", json={"app_workspace_id": schedule["id"]}
    )
    assert granted.status_code == 201, granted.text
    assert (
        _page(visitor, link, _sign_in(visitor, mailbox, link, "ada@example.com")).status_code == 200
    )


def test_only_guest_link_apps_can_be_granted(
    publisher: TestClient, db_session: Session, project: Project
) -> None:
    created = publisher.post(
        "/api/app-workspaces", json={"project_id": str(project.id), "name": "Members only"}
    )
    workspace = created.json()
    guest = publisher.post(
        "/api/admin/guests", json={"email": "ada@example.com", "display_name": "Ada"}
    ).json()
    refused = publisher.post(
        f"/api/admin/guests/{guest['id']}/apps", json={"app_workspace_id": workspace["id"]}
    )
    assert refused.status_code == 409
    unknown = publisher.post(
        f"/api/admin/guests/{guest['id']}/apps", json={"app_workspace_id": str(uuid.uuid4())}
    )
    assert unknown.status_code == 409


def test_the_apps_page_lists_exactly_the_granted_live_apps_and_opens_them(
    publisher: TestClient,
    visitor: TestClient,
    db_session: Session,
    project: Project,
    mailbox: _Mailbox,  # noqa: F811
) -> None:
    _entity(db_session, project, "Open Record")
    schedule, schedule_link = _named_guest_app(publisher, project, "Schedule")
    stats, stats_link = _named_guest_app(publisher, project, "My Stats")
    _staff, staff_link = _named_guest_app(publisher, project, "Staff Planner")
    guest = _invite(publisher, schedule, "ada@example.com")
    assert (
        publisher.post(
            f"/api/admin/guests/{guest['id']}/apps", json={"app_workspace_id": stats["id"]}
        ).status_code
        == 201
    )
    headers = _sign_in(visitor, mailbox, schedule_link, "ada@example.com")

    listed = _apps(visitor, schedule_link, headers)
    assert listed.status_code == 200, listed.text
    body = listed.json()
    assert body["display_name"] == "Ada"
    assert body["organization"]
    assert [(app["name"], app["link"]) for app in body["apps"]] == [
        ("Schedule", schedule_link),
        ("My Stats", stats_link),
    ]

    # Opening a listed app answers a session for it that reads there.
    opened = visitor.post(
        f"/api/public-apps/{schedule_link}/guest/open", json={"link": stats_link}, headers=headers
    )
    assert opened.status_code == 200, opened.text
    stats_headers = {"Authorization": f"Bearer {opened.json()['session']}"}
    assert _page(visitor, stats_link, stats_headers).status_code == 200
    # The new session counts from the original sign-in and never outlives it.
    original, switched = (_session_times(db_session, h) for h in (headers, stats_headers))
    assert switched["created_at"] == original["created_at"]
    assert switched["expires_at"] <= original["expires_at"]

    # An app not on the list does not open, nor does one the guest cannot see.
    refused = visitor.post(
        f"/api/public-apps/{schedule_link}/guest/open", json={"link": staff_link}, headers=headers
    )
    assert refused.status_code == 404
    # Without a guest session there is no list.
    assert _apps(visitor, schedule_link, {}).status_code == 401

    # Unpublishing an app takes it off the list; the grant stays for when it returns.
    unpublished = publisher.delete(f"/api/app-workspaces/{stats['id']}/publication")
    assert unpublished.status_code in (200, 204), unpublished.text
    relisted = _apps(visitor, schedule_link, headers).json()["apps"]
    assert [app["name"] for app in relisted] == ["Schedule"]
    detail = publisher.get(f"/api/admin/guests/{guest['id']}").json()
    assert {app["name"]: app["available"] for app in detail["apps"]} == {
        "Schedule": True,
        "My Stats": False,
    }


def test_the_apps_page_signs_a_guest_in_by_email_and_by_password(
    publisher: TestClient,
    visitor: TestClient,
    db_session: Session,
    project: Project,
    mailbox: _Mailbox,  # noqa: F811
) -> None:
    _entity(db_session, project, "Open Record")
    schedule, schedule_link = _named_guest_app(publisher, project, "Schedule")
    _invite(publisher, schedule, "ada@example.com")
    org = _slug(db_session)

    organization = visitor.get(f"/api/public-apps/guest-apps/{org}")
    assert organization.status_code == 200, organization.text
    assert organization.json()["google_sign_in"] is False
    assert visitor.get("/api/public-apps/guest-apps/no-such-org").status_code == 404

    # The email step mails a link to the Apps page, signed in to the guest's app.
    accepted = visitor.post(
        f"/api/public-apps/guest-apps/{org}/continue", json={"email": "ada@example.com"}
    )
    assert accepted.status_code == 202
    message = mailbox.sent[-1]
    found = re.search(
        r"https://lodge\.test/apps\?org=([a-z0-9-]+)#lodge_guest_link=(lgl_[A-Za-z0-9_-]+)"
        r"&lodge_guest_app=([A-Za-z0-9_-]+)",
        message["text"],
    )
    assert found is not None, message["text"]
    assert found.group(1) == org and found.group(3) == schedule_link
    redeemed = visitor.post(
        f"/api/public-apps/{schedule_link}/guest/session", json={"link": found.group(2)}
    )
    assert redeemed.status_code == 200, redeemed.text
    headers = {"Authorization": f"Bearer {redeemed.json()['session']}"}
    assert [app["name"] for app in _apps(visitor, schedule_link, headers).json()["apps"]] == [
        "Schedule"
    ]

    # An address that is not a guest is answered alike and gets nothing.
    sent = len(mailbox.sent)
    assert (
        visitor.post(
            f"/api/public-apps/guest-apps/{org}/continue", json={"email": "nobody@example.com"}
        ).status_code
        == 202
    )
    assert len(mailbox.sent) == sent

    # A wrong password and an unknown address are the same 401.
    for email in ("ada@example.com", "nobody@example.com"):
        refused = visitor.post(
            f"/api/public-apps/guest-apps/{org}/password-session",
            json={"email": email, "password": "not-the-password", "code": ""},
        )
        assert refused.status_code == 401
        assert refused.json()["detail"]["code"] == "password_sign_in_failed"


def test_a_guest_with_no_app_gets_no_apps_page_link(
    publisher: TestClient,
    visitor: TestClient,
    db_session: Session,
    project: Project,
    mailbox: _Mailbox,  # noqa: F811
) -> None:
    schedule, _link = _named_guest_app(publisher, project, "Schedule")
    guest = _invite(publisher, schedule, "ada@example.com")
    publisher.delete(f"/api/admin/guests/{guest['id']}/apps/{schedule['id']}")
    sent = len(mailbox.sent)
    accepted = visitor.post(
        f"/api/public-apps/guest-apps/{_slug(db_session)}/sign-in-link",
        json={"email": "ada@example.com"},
    )
    assert accepted.status_code == 202
    assert len(mailbox.sent) == sent


def test_existing_links_and_sessions_become_grants(
    publisher: TestClient,
    visitor: TestClient,
    db_session: Session,
    project: Project,
    mailbox: _Mailbox,  # noqa: F811
) -> None:
    """The migration keeps every app a guest was already sent a link for or used."""
    from importlib import import_module

    backfill = import_module("backend.migrations.versions.0963_guest_app_grants").BACKFILL
    schedule, link = _named_guest_app(publisher, project, "Schedule")
    guest = _invite(publisher, schedule, "ada@example.com")
    _sign_in(visitor, mailbox, link, "ada@example.com")
    with owner_role(db_session):
        db_session.execute(text("DELETE FROM guest_app_grants"))
        db_session.execute(text(backfill))
        db_session.commit()
        rows = db_session.execute(
            text("SELECT guest_id, app_workspace_id, tenant_id FROM guest_app_grants")
        ).all()
    assert [(str(r[0]), str(r[1]), r[2]) for r in rows] == [
        (guest["id"], schedule["id"], DEFAULT_TEST_TENANT_ID)
    ]
