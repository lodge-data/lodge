"""Verified identity upgrades and deletion preserve the consent audit trail."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session

from backend.models.projects.projects import Project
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

pytestmark = pytest.mark.integration


def test_a_returning_identity_can_gain_an_unclaimed_verified_mailbox(
    publisher: TestClient, visitor: TestClient, db_session: Session, project: Project
) -> None:
    from backend.tests.api.access.test_public_app_end_user_auth import _bearer, _signed_in_app
    from backend.tests.support import public_app_tokens as idp

    publisher.headers["X-Tenant-Id"] = str(DEFAULT_TEST_TENANT_ID)
    _, link = _signed_in_app(publisher, project)

    def view(**claims):
        response = visitor.get(
            f"/api/public-apps/{link}/viewer",
            headers=_bearer(idp.token(sub="returning", email="new@example.com", **claims)),
        )
        assert response.status_code == 200, response.text
        return response.json()["guest"]

    first = view(email_verified=False)
    assert first["email"] is None
    verified = view(email_verified=True)
    assert verified["id"] == first["id"]
    assert verified["email"] == "new@example.com"


def test_a_returning_identity_cannot_merge_with_a_separate_invitation(
    publisher: TestClient, visitor: TestClient, db_session: Session, project: Project
) -> None:
    from backend.tests.api.access.test_public_app_end_user_auth import _bearer, _signed_in_app
    from backend.tests.support import public_app_tokens as idp

    publisher.headers["X-Tenant-Id"] = str(DEFAULT_TEST_TENANT_ID)
    workspace, link = _signed_in_app(publisher, project)
    _invite(publisher, workspace, "separate@example.com", grant=False)

    def view(verified):
        return visitor.get(
            f"/api/public-apps/{link}/viewer",
            headers=_bearer(
                idp.token(sub="returning", email="separate@example.com", email_verified=verified)
            ),
        )

    first = view(False)
    assert first.status_code == 200
    assert view(True).status_code == 401
    assert view(False).json()["guest"]["id"] == first.json()["guest"]["id"]


def test_removing_a_guardian_keeps_their_consent_and_accountable_identity(
    publisher: TestClient,
    visitor: TestClient,
    db_session: Session,
    project: Project,
    mailbox: _Mailbox,
) -> None:
    publisher.headers["X-Tenant-Id"] = str(DEFAULT_TEST_TENANT_ID)
    workspace, link = _guest_link_app(publisher, project, db_session)
    minor = _invite(publisher, workspace, "child@example.com", is_minor=True)
    guardian = _invite(publisher, workspace, "guardian@example.com")
    response = publisher.post(
        f"/api/admin/guests/{minor['id']}/guardians",
        json={"guardian_guest_id": guardian["id"], "relationship": "parent"},
    )
    assert response.status_code == 201, response.text
    credential = _sign_in(visitor, mailbox, link, "guardian@example.com")
    consent = visitor.post(
        f"/api/public-apps/{link}/guardian/consents",
        headers=credential,
        json={"minor_guest_id": minor["id"]},
    )
    assert consent.status_code == 204, consent.text
    removed = publisher.delete(f"/api/admin/guests/{guardian['id']}")
    assert removed.status_code == 204, removed.text
    detail = publisher.get(f"/api/admin/guests/{minor['id']}").json()
    assert detail["guardianships"] == []
    assert detail["consents"][0]["granted_by_guest_id"] is None
    assert detail["consents"][0]["granted_by_identity"] == "guest:" + guardian["id"]
    assert detail["consents"][0]["statement"]
    assert visitor.get(f"/api/public-apps/{link}/viewer", headers=credential).status_code == 401


def test_a_suspended_provider_guest_gets_the_same_immediate_refusal_as_an_emailed_session(
    publisher: TestClient,
    visitor: TestClient,
    db_session: Session,
    project: Project,
) -> None:
    from backend.tests.api.access.test_public_app_end_user_auth import _bearer, _signed_in_app
    from backend.tests.support import public_app_tokens as idp

    publisher.headers["X-Tenant-Id"] = str(DEFAULT_TEST_TENANT_ID)
    _, link = _signed_in_app(publisher, project)
    headers = _bearer(idp.token(sub="suspend-provider", email_verified=True))
    signed_in = visitor.get(f"/api/public-apps/{link}/viewer", headers=headers)
    assert signed_in.status_code == 200, signed_in.text
    guest = signed_in.json()["guest"]
    suspended = publisher.post(f"/api/admin/guests/{guest['id']}/suspend", json={"reason": "left"})
    assert suspended.status_code == 200, suspended.text
    refused = visitor.get(f"/api/public-apps/{link}/viewer", headers=headers)
    assert refused.status_code == 403, refused.text
    assert refused.json()["detail"]["code"] == "guest_suspended"


def test_a_minor_provider_identity_is_retained_even_while_consent_blocks_data_reads(
    publisher: TestClient,
    visitor: TestClient,
    db_session: Session,
    project: Project,
) -> None:
    from sqlalchemy import text

    from backend.tests.api.access.test_public_app_end_user_auth import _bearer, _signed_in_app
    from backend.tests.support import public_app_tokens as idp

    publisher.headers["X-Tenant-Id"] = str(DEFAULT_TEST_TENANT_ID)
    workspace, link = _signed_in_app(publisher, project)
    minor = _invite(publisher, workspace, "minor@example.com", grant=False, is_minor=True)
    headers = _bearer(
        idp.token(sub="minor-provider", email="minor@example.com", email_verified=True)
    )
    refused = visitor.get(f"/api/public-apps/{link}/viewer", headers=headers)
    assert refused.status_code == 403, refused.text
    assert refused.json()["detail"]["code"] == "consent_required"
    identity = db_session.execute(
        text("SELECT guest_id FROM guest_identities WHERE subject=:subject"),
        {"subject": "minor-provider"},
    ).scalar_one()
    assert str(identity) == minor["id"]


def test_list_guests_filters_by_project_and_includes_project_links(
    publisher: TestClient,
    db_session: Session,
    project: Project,
) -> None:
    import uuid

    from backend.models.knowledge.entities import Entity

    publisher.headers["X-Tenant-Id"] = str(DEFAULT_TEST_TENANT_ID)
    workspace, _ = _guest_link_app(publisher, project, db_session)
    linked_guest = _invite(publisher, workspace, "linked@example.com")
    _invite(publisher, workspace, "other@example.com")

    athlete = Entity(
        project_id=project.id,
        tenant_id=DEFAULT_TEST_TENANT_ID,
        entity_type="athlete",
        canonical_name="Jordan Ortiz",
    )
    db_session.add(athlete)
    db_session.commit()
    db_session.refresh(athlete)

    link_resp = publisher.post(
        f"/api/admin/guests/{linked_guest['id']}/links",
        json={
            "project_id": str(project.id),
            "entity_id": str(athlete.id),
            "attest": True,
        },
    )
    assert link_resp.status_code == 201, link_resp.text

    scoped = publisher.get(f"/api/admin/guests?project_id={project.id}")
    assert scoped.status_code == 200, scoped.text
    body = scoped.json()
    assert body["total"] == 1
    assert [item["id"] for item in body["items"]] == [linked_guest["id"]]
    assert body["items"][0]["project_links"] == [
        {
            "id": body["items"][0]["project_links"][0]["id"],
            "entity_id": str(athlete.id),
            "entity_name": "Jordan Ortiz",
            "entity_type": "athlete",
            "status": "verified",
        }
    ]

    missing = publisher.get(f"/api/admin/guests?project_id={uuid.uuid4()}")
    assert missing.status_code == 404
