"""A published app runs as the person viewing it: guests, sign-in links, consent, tiles."""

from __future__ import annotations

import re
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlmodel import Session

from backend.config import settings
from backend.models.projects.projects import Project
from backend.modules.communications.email_sender import ResendSender
from backend.modules.permissions.data_access.authority import Actor
from backend.modules.permissions.data_access.claims import record_verified_claims
from backend.modules.permissions.data_access.governance_worker import (
    drain,
    run_principal_refreshes,
)
from backend.modules.permissions.data_access.rule_store import create_rule
from backend.modules.permissions.data_access.rules import (
    ClaimValues,
    GrantRule,
    GrantScope,
    PrincipalSelector,
)
from backend.tests.api.modeling.test_public_app_serving import _app_workspace, _entity, _names, _publish
from backend.tests.support.database_fixtures import DEFAULT_TEST_TENANT_ID
from backend.tests.support.database_roles import owner_role
from backend.tests.support.guest_access import (
    define_dimension,
    grant_guest,
    restrict_entity,
)

pytestmark = pytest.mark.integration

_TILES = (
    '{"tiles": {"team-view": {"audience": ["team:coaches"]},'
    ' "my-stats": {"audience": ["@linked"]}, "welcome": {"audience": []}}}'
)


@pytest.fixture(autouse=True)
def _administer_the_apps_tenant(publisher: TestClient) -> None:
    """The administrator works in the tenant that owns the project, as in production."""
    publisher.headers["X-Tenant-Id"] = str(DEFAULT_TEST_TENANT_ID)


class _Mailbox:
    """Stands in for the tenant's email delivery."""

    def __init__(self) -> None:
        self.sent: list[dict[str, Any]] = []

    def link_for(self, address: str) -> str:
        for message in reversed(self.sent):
            if message["to"] == address:
                found = re.search(
                    r"https://\S+#lodge_guest_link=(lgl_[A-Za-z0-9_-]+)", message["text"]
                )
                assert found is not None, message["text"]
                return found.group(1)
        raise AssertionError(f"no email was sent to {address}")


@pytest.fixture
def mailbox(monkeypatch: pytest.MonkeyPatch) -> _Mailbox:
    box = _Mailbox()
    monkeypatch.setattr(settings, "frontend_url", "https://lodge.test")
    monkeypatch.setattr(
        "backend.modules.guests.emails.resolve_onboarding_sender",
        lambda session, tenant_id: ResendSender("key", "portal@lodge.test", None),
    )
    monkeypatch.setattr(
        "backend.modules.guests.emails.send_resend_email",
        lambda **kwargs: box.sent.append(kwargs) or {},
    )
    return box


def _guest_link_app(
    publisher: TestClient, project: Project, db_session: Session, tiles: str = _TILES
) -> tuple[dict, str]:
    workspace = _app_workspace(publisher, project)
    updated = publisher.patch(
        f"/api/app-workspaces/{workspace['id']}",
        json={
            "expected_revision": workspace["revision"],
            "files_upsert": {"lodge.app.json": tiles},
        },
    )
    assert updated.status_code == 200, updated.text
    workspace = updated.json()
    access = publisher.put(
        f"/api/app-workspaces/{workspace['id']}/publication/access", json={"mode": "guest_link"}
    )
    assert access.status_code == 200, access.text
    assert access.json()["mode"] == "guest_link"
    return workspace, _publish(publisher, workspace, anyone_with_the_link=False)["token"]


def _invite(
    publisher: TestClient, workspace: dict, email: str, *, grant: bool = True, **extra: Any
) -> dict:
    """Invite a guest and grant them ``workspace``'s app, as inviting to an app does.

    ``grant=False`` for an app whose users sign in with the owner's own provider:
    such apps do not use guest app grants.
    """
    response = publisher.post(
        "/api/admin/guests",
        json={"email": email, "display_name": email.split("@")[0].title(), **extra},
    )
    assert response.status_code == 201, response.text
    guest = response.json()
    if not grant or "send_link_app_id" in extra:
        return guest
    granted = publisher.post(
        f"/api/admin/guests/{guest['id']}/apps", json={"app_workspace_id": workspace["id"]}
    )
    assert granted.status_code == 201, granted.text
    return granted.json()


def _sign_in(visitor: TestClient, mailbox: _Mailbox, link: str, address: str) -> dict[str, str]:
    requested = visitor.post(f"/api/public-apps/{link}/guest/sign-in-link", json={"email": address})
    assert requested.status_code == 202, requested.text
    redeemed = visitor.post(
        f"/api/public-apps/{link}/guest/session", json={"link": mailbox.link_for(address)}
    )
    assert redeemed.status_code == 200, redeemed.text
    return {"Authorization": f"Bearer {redeemed.json()['session']}"}


def _page(visitor: TestClient, link: str, headers: dict[str, str] | None = None):
    return visitor.get(
        f"/api/public-apps/{link}/ontology/entities/page",
        params={"view": "summary", "limit": 50},
        headers=headers or {},
    )


def test_an_invited_guest_signs_in_by_emailed_link_and_the_link_works_once(
    publisher: TestClient,
    visitor: TestClient,
    db_session: Session,
    project: Project,
    mailbox: _Mailbox,
) -> None:
    _entity(db_session, project, "Open Record")
    workspace, link = _guest_link_app(publisher, project, db_session)

    unauthenticated = _page(visitor, link)
    assert unauthenticated.status_code == 401
    assert unauthenticated.json()["detail"]["mode"] == "guest_link"
    assert unauthenticated.json()["detail"]["app_name"] == "Roster"

    _invite(publisher, workspace, "ada@example.com")
    stranger = visitor.post(
        f"/api/public-apps/{link}/guest/sign-in-link", json={"email": "nobody@example.com"}
    )
    # Unknown and invited addresses are indistinguishable from outside.
    assert stranger.status_code == 202
    assert [m["to"] for m in mailbox.sent] == []

    headers = _sign_in(visitor, mailbox, link, "ada@example.com")
    assert _names(_page(visitor, link, headers)) == {"Open Record"}
    secret = mailbox.link_for("ada@example.com")
    again = visitor.post(f"/api/public-apps/{link}/guest/session", json={"link": secret})
    assert again.status_code == 404
    forged = visitor.post(
        f"/api/public-apps/{link}/guest/session", json={"link": "lgl_" + "a" * 43}
    )
    assert forged.status_code == 404
    assert _page(visitor, link, {"Authorization": "Bearer lgs_" + "b" * 43}).status_code == 401

    out = visitor.post(f"/api/public-apps/{link}/guest/sign-out", headers=headers)
    assert out.status_code == 204
    assert _page(visitor, link, headers).status_code == 401


def test_each_viewer_reads_only_what_their_own_grants_allow(
    publisher: TestClient,
    visitor: TestClient,
    db_session: Session,
    project: Project,
    mailbox: _Mailbox,
) -> None:
    _entity(db_session, project, "Open Record")
    # Ids first: once restricted, the test's own session may not read the rows back.
    alice_id = _entity(db_session, project, "Alice Stats").id
    bob_id = _entity(db_session, project, "Bob Stats").id
    defined = define_dimension(db_session, project, "athlete", ["alice", "bob"])
    restrict_entity(db_session, defined, alice_id, "alice")
    restrict_entity(db_session, defined, bob_id, "bob")
    workspace, link = _guest_link_app(publisher, project, db_session)
    alice = _invite(publisher, workspace, "alice@example.com")
    bob = _invite(publisher, workspace, "bob@example.com")
    grant_guest(db_session, defined, alice["id"], "alice")
    grant_guest(db_session, defined, bob["id"], "bob")

    alice_headers = _sign_in(visitor, mailbox, link, "alice@example.com")
    bob_headers = _sign_in(visitor, mailbox, link, "bob@example.com")

    # Alternating requests: nothing one viewer reads may be served to the other.
    for _ in range(2):
        assert _names(_page(visitor, link, alice_headers)) == {"Open Record", "Alice Stats"}
        assert _names(_page(visitor, link, bob_headers)) == {"Open Record", "Bob Stats"}
    other = visitor.get(
        f"/api/public-apps/{link}/ontology/entities/{bob_id}", headers=alice_headers
    )
    assert other.status_code == 404

    viewer = visitor.get(f"/api/public-apps/{link}/viewer", headers=alice_headers).json()
    assert viewer["guest"]["display_name"] == "Alice"
    assert [(k["dimension"], k["value"]) for k in viewer["keys"]] == [("athlete", "alice")]

    # The same app opened by an anyone-with-the-link visitor reads open records only.
    anonymous_app = _app_workspace(publisher, project)
    anonymous_link = _publish(publisher, anonymous_app)["token"]
    assert _names(_page(visitor, anonymous_link)) == {"Open Record"}


def test_tiles_follow_the_viewers_keys_and_linked_record(
    publisher: TestClient,
    visitor: TestClient,
    db_session: Session,
    project: Project,
    mailbox: _Mailbox,
) -> None:
    record_id = _entity(db_session, project, "Ada Athlete").id
    defined = define_dimension(db_session, project, "team", ["coaches", "athletes"])
    workspace, link = _guest_link_app(publisher, project, db_session)
    coach = _invite(publisher, workspace, "coach@example.com")
    athlete = _invite(publisher, workspace, "ada@example.com")
    grant_guest(db_session, defined, coach["id"], "coaches")
    grant_guest(db_session, defined, athlete["id"], "athletes")
    pending = publisher.post(
        f"/api/admin/guests/{athlete['id']}/links",
        json={"project_id": str(project.id), "entity_id": str(record_id)},
    )
    assert pending.status_code == 201, pending.text
    # The athlete has not proved the address yet, so the link counts for nothing.
    assert pending.json()["links"][0]["status"] == "pending"

    coach_headers = _sign_in(visitor, mailbox, link, "coach@example.com")
    athlete_headers = _sign_in(visitor, mailbox, link, "ada@example.com")

    coach_view = visitor.get(f"/api/public-apps/{link}/viewer", headers=coach_headers).json()
    athlete_view = visitor.get(f"/api/public-apps/{link}/viewer", headers=athlete_headers).json()
    assert coach_view["tiles"] == {"team-view": True, "my-stats": False, "welcome": True}
    assert athlete_view["tiles"] == {"team-view": False, "my-stats": True, "welcome": True}
    assert athlete_view["linked_record"]["name"] == "Ada Athlete"
    assert coach_view["linked_record"] is None
    # Signing in by link proved the mailbox, which verified the pending link.
    detail = publisher.get(f"/api/admin/guests/{athlete['id']}").json()
    assert (detail["links"][0]["status"], detail["links"][0]["verified_by"]) == (
        "verified",
        "mailbox",
    )


def test_a_minor_reads_nothing_until_a_guardian_consents_and_loses_it_on_withdrawal(
    publisher: TestClient,
    visitor: TestClient,
    db_session: Session,
    project: Project,
    mailbox: _Mailbox,
) -> None:
    _entity(db_session, project, "Open Record")
    workspace, link = _guest_link_app(publisher, project, db_session)
    minor = _invite(publisher, workspace, "kid@example.com", is_minor=True)
    parent = _invite(publisher, workspace, "parent@example.com")
    added = publisher.post(
        f"/api/admin/guests/{minor['id']}/guardians",
        json={"guardian_guest_id": parent["id"], "relationship": "parent"},
    )
    assert added.status_code == 201, added.text

    kid_headers = _sign_in(visitor, mailbox, link, "kid@example.com")
    blocked = _page(visitor, link, kid_headers)
    assert blocked.status_code == 403
    assert blocked.json()["detail"]["code"] == "consent_required"

    parent_headers = _sign_in(visitor, mailbox, link, "parent@example.com")
    viewer = visitor.get(f"/api/public-apps/{link}/viewer", headers=parent_headers).json()
    assert viewer["dependents"] == [
        {
            "guest_id": minor["id"],
            "name": "Kid",
            "relationship": "parent",
            "consent_given": False,
        }
    ]
    stranger = visitor.post(
        f"/api/public-apps/{link}/guardian/consents",
        json={"minor_guest_id": parent["id"]},
        headers=parent_headers,
    )
    assert stranger.status_code == 403
    given = visitor.post(
        f"/api/public-apps/{link}/guardian/consents",
        json={"minor_guest_id": minor["id"]},
        headers=parent_headers,
    )
    assert given.status_code == 204, given.text
    assert _names(_page(visitor, link, kid_headers)) == {"Open Record"}

    detail = publisher.get(f"/api/admin/guests/{minor['id']}").json()
    assert detail["consent_active"] is True
    assert detail["consents"][0]["granted_by_guest_id"] == parent["id"]
    assert detail["consents"][0]["granted_at"]

    withdrawn = visitor.post(
        f"/api/public-apps/{link}/guardian/consents/{minor['id']}/revoke", headers=parent_headers
    )
    assert withdrawn.status_code == 204
    assert _page(visitor, link, kid_headers).status_code == 403


def test_a_guests_first_page_shows_what_their_rules_grant(
    publisher: TestClient,
    visitor: TestClient,
    db_session: Session,
    project: Project,
    mailbox: _Mailbox,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Only an active guest holds rule grants, and the first sign-in makes them
    # active. Sign-in refreshes their grants on the interactive lane and waits,
    # so the first page already shows the record their rule grants.
    _entity(db_session, project, "Open Record")
    ada_id = _entity(db_session, project, "Ada Stats").id
    defined = define_dimension(db_session, project, "athlete", ["ada"])
    workspace, link = _guest_link_app(publisher, project, db_session)
    guest = _invite(publisher, workspace, "ada@example.com")
    restrict_entity(db_session, defined, ada_id, "ada")
    with owner_role(db_session):
        record_verified_claims(
            db_session,
            project.tenant_id,
            "guest",
            guest["id"],
            issuer="https://idp.example.test",
            claims={"athlete": "ada"},
        )
        create_rule(
            db_session,
            project.id,
            Actor(project.owner_id, administrator=True),
            name="A guest sees the athlete they are",
            rule=GrantRule(
                selector=PrincipalSelector(source="claim"),
                scopes=(
                    GrantScope(
                        dimension_id=defined.dimension, values=ClaimValues(path=("athlete",))
                    ),
                ),
            ),
        )
    db_session.commit()

    @contextmanager
    def system_session() -> Iterator[Session]:
        with owner_role(db_session):
            yield db_session

    # The claim queued a refresh while the guest was invited, which gives nothing.
    drain(system_session)  # type: ignore[arg-type]
    lane: list[str] = []

    def run_on_the_lane(guest_id: uuid.UUID) -> None:
        lane.append(str(guest_id))
        run_principal_refreshes(system_session, "guest", str(guest_id))  # type: ignore[arg-type]

    monkeypatch.setattr("backend.workers.access_governance.kick_guest_grants", run_on_the_lane)
    headers = _sign_in(visitor, mailbox, link, "ada@example.com")
    assert lane == [guest["id"]]
    assert _names(_page(visitor, link, headers)) == {"Open Record", "Ada Stats"}


def test_a_first_sign_in_answers_when_the_grant_refresh_never_runs(
    publisher: TestClient,
    visitor: TestClient,
    db_session: Session,
    project: Project,
    mailbox: _Mailbox,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # A worker that never comes delays the session by the bound, never refuses it.
    _entity(db_session, project, "Open Record")
    workspace, link = _guest_link_app(publisher, project, db_session)
    _invite(publisher, workspace, "ada@example.com")
    monkeypatch.setattr("backend.workers.access_governance.kick_guest_grants", lambda _id: None)
    monkeypatch.setattr("backend.modules.guests.grant_wait.GRANT_WAIT_SECONDS", 0.3)
    monkeypatch.setattr("backend.modules.guests.grant_wait.guest_grants_pending", lambda *_: True)
    headers = _sign_in(visitor, mailbox, link, "ada@example.com")
    assert _names(_page(visitor, link, headers)) == {"Open Record"}


def test_a_guests_pending_grants_answer_only_inside_their_own_tenant(
    publisher: TestClient,
    db_session: Session,
    project: Project,
) -> None:
    workspace, _link = _guest_link_app(publisher, project, db_session)
    guest = _invite(publisher, workspace, "ada@example.com")
    # A refresh of the guest's grants waits in the queue.
    with owner_role(db_session):
        db_session.execute(
            text(
                "INSERT INTO access_work (tenant_id, kind, principal_kind, target_id) "
                "VALUES (:tenant, 'principal', 'guest', :id)"
            ),
            {"tenant": DEFAULT_TEST_TENANT_ID, "id": guest["id"]},
        )

    def pending(tenant: str) -> bool:
        db_session.execute(
            text("SELECT set_config('lodge.tenant_id', :tenant, true)"), {"tenant": tenant}
        )
        return db_session.scalar(
            text("SELECT public.lodge_guest_grants_pending(CAST(:id AS uuid))"),
            {"id": guest["id"]},
        )

    assert pending(str(DEFAULT_TEST_TENANT_ID)) is True
    assert pending("") is False
    assert pending(str(uuid.uuid4())) is False


def test_reinstating_a_guest_drains_their_grants_at_once(
    publisher: TestClient,
    visitor: TestClient,
    db_session: Session,
    project: Project,
    mailbox: _Mailbox,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    kicks: list[str] = []
    monkeypatch.setattr("backend.workers.access_governance.kick_guest_grants", lambda _id: None)
    monkeypatch.setattr(
        "backend.api.admin_guests.kick_access_governance", lambda: kicks.append("reinstate")
    )
    workspace, link = _guest_link_app(publisher, project, db_session)
    guest = _invite(publisher, workspace, "ada@example.com")
    _sign_in(visitor, mailbox, link, "ada@example.com")
    suspended = publisher.post(f"/api/admin/guests/{guest['id']}/suspend", json={"reason": "left"})
    assert suspended.status_code == 200
    assert publisher.post(f"/api/admin/guests/{guest['id']}/reinstate").status_code == 200
    assert kicks == ["reinstate"]


def test_suspension_ends_sessions_at_once_sign_out_ends_sessions_and_removal_deletes(
    publisher: TestClient,
    visitor: TestClient,
    db_session: Session,
    project: Project,
    mailbox: _Mailbox,
) -> None:
    _entity(db_session, project, "Open Record")
    workspace, link = _guest_link_app(publisher, project, db_session)
    guest = _invite(publisher, workspace, "ada@example.com")
    headers = _sign_in(visitor, mailbox, link, "ada@example.com")
    assert _page(visitor, link, headers).status_code == 200

    suspended = publisher.post(f"/api/admin/guests/{guest['id']}/suspend", json={"reason": "left"})
    assert suspended.status_code == 200
    # Suspending ends the guest's sessions at once.
    assert suspended.json()["status"] == "suspended"
    assert _page(visitor, link, headers).status_code == 401
    # A suspended guest is sent no new link and cannot use an old one.
    before = len(mailbox.sent)
    visitor.post(f"/api/public-apps/{link}/guest/sign-in-link", json={"email": "ada@example.com"})
    assert len(mailbox.sent) == before

    assert publisher.post(f"/api/admin/guests/{guest['id']}/reinstate").status_code == 200
    assert _page(visitor, link, headers).status_code == 401
    headers = _sign_in(visitor, mailbox, link, "ada@example.com")
    assert _page(visitor, link, headers).status_code == 200
    assert publisher.post(f"/api/admin/guests/{guest['id']}/sign-out").status_code == 200
    assert _page(visitor, link, headers).status_code == 401

    assert publisher.delete(f"/api/admin/guests/{guest['id']}").status_code == 204
    assert publisher.get(f"/api/admin/guests/{guest['id']}").status_code == 404
    assert _page(visitor, link, headers).status_code == 401


def test_a_provider_sign_in_creates_a_guest_and_only_a_verified_email_joins_an_invite(
    publisher: TestClient,
    visitor: TestClient,
    db_session: Session,
    project: Project,
) -> None:
    from backend.tests.api.access.test_public_app_end_user_auth import _bearer, _signed_in_app
    from backend.tests.support import public_app_tokens as idp

    _entity(db_session, project, "Open Record")
    workspace, link = _signed_in_app(publisher, project)
    invited = _invite(publisher, workspace, "ada@example.com", grant=False)

    # The provider does not vouch for the address: a new guest, not the invite.
    first = visitor.get(
        f"/api/public-apps/{link}/viewer", headers=_bearer(idp.token(sub="s1"))
    ).json()
    assert first["guest"]["id"] != invited["id"]
    assert first["guest"]["email"] is None
    assert _names(_page(visitor, link, _bearer(idp.token(sub="s1")))) == {"Open Record"}

    # A verified address belongs to the invited guest, and the same subject stays them.
    verified = idp.token(sub="s2", email_verified=True)
    second = visitor.get(f"/api/public-apps/{link}/viewer", headers=_bearer(verified)).json()
    assert second["guest"]["id"] == invited["id"]
    again = visitor.get(f"/api/public-apps/{link}/viewer", headers=_bearer(verified)).json()
    assert again["guest"]["id"] == invited["id"]
    assert publisher.get(f"/api/admin/guests/{invited['id']}").json()["status"] == "active"
    count = db_session.execute(text("SELECT count(*) FROM guests")).scalar_one()
    assert count == 2


def test_lodge_sign_in_is_for_hosted_apps_and_guest_management_needs_the_capability(
    publisher: TestClient, visitor: TestClient, project: Project
) -> None:
    workspace = _app_workspace(publisher, project)
    # No publication yet is fine for the setting; the 404 below is a link that is not guest_link.
    link = _publish(publisher, workspace)["token"]
    refused = visitor.post(f"/api/public-apps/{link}/guest/sign-in-link", json={"email": "a@b.co"})
    assert refused.status_code == 404
    assert visitor.get("/api/admin/guests").status_code in (401, 403)


def test_a_project_with_record_access_is_never_served_from_the_shared_read_cache(
    db_session: Session, project: Project
) -> None:
    from backend.modules.ontology.read_cache.fence import read_fence

    entity_id = _entity(db_session, project, "Open Record").id
    assert not read_fence(db_session, project_id=project.id, entity_type=None).dependent

    defined = define_dimension(db_session, project, "athlete", ["alice"])
    restrict_entity(db_session, defined, entity_id, "alice")

    fence = read_fence(db_session, project_id=project.id, entity_type=None)
    assert fence.dependent == ("record_access",)
    assert "record access" in fence.dependent_reasons


def test_a_new_token_with_only_its_lifetime_changed_is_not_a_new_fact(
    db_session: Session, project: Project
) -> None:
    # Every token a provider mints carries a new exp and iat. Treating those as
    # new facts made each token refresh wait on a grant refresh.
    from backend.core.middleware.tenant_context import tenant_scope
    from backend.modules.guests.identity import guest_for_provider_token

    def sign_in(**claims: Any) -> bool:
        token = {"sub": "ada-1", "email": "ada@example.com", "email_verified": True, **claims}
        with tenant_scope(project.tenant_id):
            _guest, grants_stale = guest_for_provider_token(
                db_session,
                tenant_id=project.tenant_id,
                issuer="https://idp.example.test",
                subject="ada-1",
                stored_claims=token,
                token_claims=token,
            )
            db_session.commit()
        return grants_stale

    assert sign_in(exp=1000, iat=900, team="red") is True
    assert sign_in(exp=2000, iat=1900, jti="next", team="red") is False
    assert sign_in(exp=3000, iat=2900, team="blue") is True


def test_a_failed_grant_check_never_fails_the_sign_in(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    from backend.modules.guests import grant_wait

    def broken(*_args: Any) -> bool:
        raise RuntimeError("database unavailable")

    monkeypatch.setattr(grant_wait, "guest_grants_pending", broken)
    guest_id = uuid.uuid4()
    with caplog.at_level("ERROR", logger=grant_wait.__name__):
        grant_wait.wait_for_guest_grants(DEFAULT_TEST_TENANT_ID, guest_id)
    assert f"guest {guest_id} signed in without waiting" in caplog.text
