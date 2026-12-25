"""A holder of tenant.user.manage administers guests through every /admin/guests route.

The holder is a member of no project. Each step runs as the holder, is compared with
the tenant administrator's answer, and is checked against the rows it changed.
"""

from __future__ import annotations

import uuid
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlmodel import Session

from backend.models.access.users import User
from backend.models.projects.projects import Project
from backend.tests.api.access.test_public_app_guests import (  # noqa: F401
    _administer_the_apps_tenant,
    _guest_link_app,
    _Mailbox,
    mailbox,
)
from backend.tests.api.modeling.test_public_app_serving import _entity
from backend.tests.api.access.test_tenant_governance_surfaces import _as, _grant, _user
from backend.tests.support.database_fixtures import DEFAULT_TEST_TENANT_ID

pytestmark = pytest.mark.integration


@pytest.fixture
def staff(db_session: Session) -> User:
    """A person of the apps' tenant with only the guest capabilities, in no project."""
    person = _user(
        db_session,
        SimpleNamespace(id=DEFAULT_TEST_TENANT_ID),
        is_admin=False,
        label="guest-staff",  # type: ignore[arg-type]
    )
    _grant(db_session, person, ["tenant.user.read", "tenant.user.manage"])
    return person


class _Who:
    """One client that speaks as the holder or as the administrator (two clients would
    run two event loops in one process)."""

    def __init__(self, client: TestClient, person: User, admin_header: str) -> None:
        self._client, self._person, self._admin = client, person, admin_header

    def _call(self, method: str, url: str, **kwargs: Any):
        return self._client.request(method, url, **kwargs)

    def as_holder(self) -> "_Who":
        _as(self._client, self._person)
        return self

    def as_admin(self) -> "_Who":
        self._client.headers["Authorization"] = self._admin
        return self

    def get(self, url: str, **kw: Any):
        return self._call("GET", url, **kw)

    def post(self, url: str, **kw: Any):
        return self._call("POST", url, **kw)

    def patch(self, url: str, **kw: Any):
        return self._call("PATCH", url, **kw)

    def delete(self, url: str, **kw: Any):
        return self._call("DELETE", url, **kw)


def _row(db_session: Session, guest_id: str) -> Any:
    db_session.expire_all()
    return db_session.execute(
        text("SELECT status, display_name, is_minor FROM guests WHERE id = :i"), {"i": guest_id}
    ).one_or_none()


def test_every_guest_route_works_for_a_holder_who_is_a_member_of_nothing(
    staff: User,
    publisher: TestClient,
    db_session: Session,
    project: Project,
    mailbox: _Mailbox,  # noqa: F811
) -> None:
    admin_header = publisher.headers["Authorization"]
    who = _Who(publisher, staff, admin_header)
    holder = who.as_holder()
    suffix = uuid.uuid4().hex[:6]

    invited = holder.post(
        "/api/admin/guests",
        json={"email": f"child-{suffix}@guest.test", "display_name": "Child", "is_minor": True},
    )
    assert invited.status_code == 201, invited.text
    child = invited.json()
    parent = holder.post(
        "/api/admin/guests",
        json={"email": f"parent-{suffix}@guest.test", "display_name": "Parent"},
    )
    assert parent.status_code == 201, parent.text
    parent_id = parent.json()["id"]
    child_id = child["id"]
    assert _row(db_session, child_id).display_name == "Child"

    # Reads match the administrator's.
    for url in (f"/api/admin/guests/{child_id}", "/api/admin/guests"):
        as_holder = who.as_holder().get(url)
        as_admin = who.as_admin().get(url)
        who.as_holder()
        assert as_holder.status_code == as_admin.status_code == 200, url
        assert as_holder.json() == as_admin.json(), url

    updated = holder.patch(f"/api/admin/guests/{child_id}", json={"display_name": "Renamed"})
    assert updated.status_code == 200, updated.text
    assert _row(db_session, child_id).display_name == "Renamed"

    suspended = holder.post(f"/api/admin/guests/{child_id}/suspend", json={"reason": "test"})
    assert suspended.status_code == 200 and suspended.json()["status"] == "suspended"
    assert _row(db_session, child_id).status == "suspended"
    reinstated = holder.post(f"/api/admin/guests/{child_id}/reinstate")
    assert reinstated.status_code == 200, reinstated.text
    assert _row(db_session, child_id).status != "suspended"
    signed_out = holder.post(f"/api/admin/guests/{child_id}/sign-out")
    assert signed_out.status_code == 200, signed_out.text

    # Guardian, consent, and their removal.
    guardian = holder.post(
        f"/api/admin/guests/{child_id}/guardians",
        json={"guardian_guest_id": parent_id, "relationship": "parent"},
    )
    assert guardian.status_code == 201, guardian.text
    guardianships = guardian.json()["guardianships"]
    assert len(guardianships) == 1
    consent = holder.post(
        f"/api/admin/guests/{child_id}/consents", json={"evidence": "Signed form on file"}
    )
    assert consent.status_code == 201, consent.text
    assert consent.json()["consent_active"] is True
    consent_id = consent.json()["consents"][0]["id"]
    revoked = holder.post(f"/api/admin/guests/{child_id}/consents/{consent_id}/revoke")
    assert revoked.status_code == 200 and revoked.json()["consent_active"] is False
    removed_guardian = holder.delete(
        f"/api/admin/guests/{child_id}/guardians/{guardianships[0]['id']}"
    )
    assert removed_guardian.status_code == 200, removed_guardian.text
    assert removed_guardian.json()["guardianships"] == []

    # Sign-in link for an app that signs guests in by emailed link.
    who.as_admin()
    workspace, _token = _guest_link_app(publisher, project, db_session)
    apps_admin = who.get("/api/admin/guests/apps")
    apps_holder = who.as_holder().get("/api/admin/guests/apps")
    assert apps_holder.status_code == apps_admin.status_code == 200, apps_holder.text
    assert apps_holder.json() == apps_admin.json()
    assert workspace["id"] in {item["id"] for item in apps_holder.json()}
    sent = holder.post(
        f"/api/admin/guests/{parent_id}/sign-in-link", json={"app_workspace_id": workspace["id"]}
    )
    assert sent.status_code == 202, sent.text
    assert mailbox.link_for(f"parent-{suffix}@guest.test")

    # Linking decides whose data a guest's grant rules follow, so it needs read of the
    # project itself: the holder is refused, the administrator links, and the holder then
    # reads and removes the link and the guest.
    record = _entity(db_session, project, f"Record {suffix}")
    body = {"project_id": str(project.id), "entity_id": str(record.id), "attest": True}
    refused = who.as_holder().post(f"/api/admin/guests/{parent_id}/links", json=body)
    assert refused.status_code == 404, refused.text
    linked = who.as_admin().post(f"/api/admin/guests/{parent_id}/links", json=body)
    assert linked.status_code == 201, linked.text
    link_id = linked.json()["links"][0]["id"]
    as_holder = who.as_holder().get(f"/api/admin/guests/{parent_id}")
    as_admin = who.as_admin().get(f"/api/admin/guests/{parent_id}")
    assert as_holder.json() == as_admin.json()
    assert as_holder.json()["links"][0]["entity_name"] == f"Record {suffix}"
    unlinked = who.as_holder().delete(f"/api/admin/guests/{parent_id}/links/{link_id}")
    assert unlinked.status_code == 200 and unlinked.json()["links"] == []

    for guest_id in (child_id, parent_id):
        assert who.delete(f"/api/admin/guests/{guest_id}").status_code == 204
        assert _row(db_session, guest_id) is None
