"""A guest stays signed in while they use the app, and can sign in with Google."""

from __future__ import annotations

import base64
import io
import time
from collections.abc import Iterator
from datetime import datetime, timedelta, timezone
from typing import Any
from urllib.parse import parse_qs, urlsplit

import jwt
import pytest
from fastapi.testclient import TestClient
from PIL import Image
from sqlalchemy import text
from sqlmodel import Session

from backend.config import settings
from backend.core.middleware.tenant_context import tenant_scope
from backend.models.access.guests import GuestSession
from backend.models.projects.projects import Project
from backend.modules.guests.sessions import extend_session
from backend.tests.api.access.test_public_app_guests import (
    _guest_link_app,
    _invite,
    _Mailbox,
    _page,
    _sign_in,
    mailbox,  # noqa: F401 - fixture
)
from backend.tests.api.access.test_public_app_organization_access import _exchange, _member
from backend.tests.api.modeling.test_public_app_serving import _THEME, _entity, _publish
from backend.tests.support.database_fixtures import DEFAULT_TEST_TENANT_ID
from backend.tests.support.database_roles import owner_role

pytestmark = pytest.mark.integration

CLIENT_ID = "guest-client.apps.googleusercontent.com"


@pytest.fixture(autouse=True)
def _administer_the_apps_tenant(publisher: TestClient) -> None:
    publisher.headers["X-Tenant-Id"] = str(DEFAULT_TEST_TENANT_ID)


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _session_row(db_session: Session, credential_headers: dict[str, str]) -> dict[str, Any]:
    from backend.modules.guests.sessions import digest

    credential = credential_headers["Authorization"].removeprefix("Bearer ")
    db_session.expire_all()
    row = db_session.execute(
        text(
            "SELECT id, expires_at, created_at, revoked_at FROM guest_sessions "
            "WHERE token_hash = :hash"
        ),
        {"hash": digest(credential)},
    ).one()
    return dict(row._mapping)


def _age_session(
    db_session: Session, session_id: Any, *, created_at: datetime, expires_at: datetime
) -> None:
    with owner_role(db_session):
        db_session.execute(
            text("UPDATE guest_sessions SET created_at = :c, expires_at = :e WHERE id = :id"),
            {"c": created_at, "e": expires_at, "id": session_id},
        )
        db_session.commit()


def _close(actual: datetime, expected: datetime) -> bool:
    return abs(actual - expected) < timedelta(minutes=2)


def test_a_session_in_use_slides_forward_and_unused_one_ends(
    publisher: TestClient,
    visitor: TestClient,
    db_session: Session,
    project: Project,
    mailbox: _Mailbox,  # noqa: F811
) -> None:
    _entity(db_session, project, "Open Record")
    workspace, link = _guest_link_app(publisher, project, db_session)
    _invite(publisher, workspace, "ada@example.com")
    requested = visitor.post(
        f"/api/public-apps/{link}/guest/sign-in-link", json={"email": "ada@example.com"}
    )
    assert requested.status_code == 202
    issued = visitor.post(
        f"/api/public-apps/{link}/guest/session",
        json={"link": mailbox.link_for("ada@example.com")},
    ).json()
    signed_in = _now()
    assert _close(datetime.fromisoformat(issued["expires_at"]), signed_in + timedelta(days=30))
    assert _close(datetime.fromisoformat(issued["renewable_until"]), signed_in + timedelta(days=90))
    headers = {"Authorization": f"Bearer {issued['session']}"}
    row = _session_row(db_session, headers)

    # Ten days in, a day from idling out: one use moves the expiry 30 days out.
    _age_session(
        db_session,
        row["id"],
        created_at=signed_in - timedelta(days=10),
        expires_at=signed_in + timedelta(days=1),
    )
    assert _page(visitor, link, headers).status_code == 200
    extended = _session_row(db_session, headers)["expires_at"]
    assert _close(extended, _now() + timedelta(days=30))

    # Used again at once: nothing is written.
    assert _page(visitor, link, headers).status_code == 200
    assert _session_row(db_session, headers)["expires_at"] == extended

    # Left unused past its expiry, it ends.
    _age_session(
        db_session,
        row["id"],
        created_at=signed_in - timedelta(days=10),
        expires_at=_now() - timedelta(minutes=1),
    )
    assert _page(visitor, link, headers).status_code == 401


def test_use_never_extends_a_session_past_its_absolute_limit(
    publisher: TestClient,
    visitor: TestClient,
    db_session: Session,
    project: Project,
    mailbox: _Mailbox,  # noqa: F811
) -> None:
    _entity(db_session, project, "Open Record")
    workspace, link = _guest_link_app(publisher, project, db_session)
    _invite(publisher, workspace, "ada@example.com")
    headers = _sign_in(visitor, mailbox, link, "ada@example.com")
    row = _session_row(db_session, headers)

    signed_in = _now() - timedelta(days=89, hours=12)
    _age_session(
        db_session, row["id"], created_at=signed_in, expires_at=_now() + timedelta(hours=1)
    )
    assert _page(visitor, link, headers).status_code == 200
    capped = _session_row(db_session, headers)["expires_at"]
    assert _close(capped, signed_in + timedelta(days=90))

    # Past the limit the session ends even with a later expiry on the row.
    _age_session(
        db_session,
        row["id"],
        created_at=_now() - timedelta(days=91),
        expires_at=_now() + timedelta(days=5),
    )
    assert _page(visitor, link, headers).status_code == 401


def test_revocation_and_suspension_end_a_sliding_session_at_once(
    publisher: TestClient,
    visitor: TestClient,
    db_session: Session,
    project: Project,
    mailbox: _Mailbox,  # noqa: F811
) -> None:
    _entity(db_session, project, "Open Record")
    workspace, link = _guest_link_app(publisher, project, db_session)
    guest = _invite(publisher, workspace, "ada@example.com")
    headers = _sign_in(visitor, mailbox, link, "ada@example.com")
    row = _session_row(db_session, headers)
    _age_session(
        db_session,
        row["id"],
        created_at=_now() - timedelta(days=3),
        expires_at=_now() + timedelta(days=2),
    )

    suspended = publisher.post(f"/api/admin/guests/{guest['id']}/suspend", json={"reason": "left"})
    assert suspended.status_code == 200
    # Suspending ends the session itself, not only its use: reinstating the
    # guest does not bring it back.
    assert _session_row(db_session, headers)["revoked_at"] is not None
    assert _page(visitor, link, headers).status_code == 401

    assert publisher.post(f"/api/admin/guests/{guest['id']}/reinstate").status_code == 200
    assert _page(visitor, link, headers).status_code == 401
    headers = _sign_in(visitor, mailbox, link, "ada@example.com")
    assert _page(visitor, link, headers).status_code == 200
    assert publisher.post(f"/api/admin/guests/{guest['id']}/sign-out").status_code == 200
    assert _page(visitor, link, headers).status_code == 401


def test_an_extension_loses_to_a_revocation_that_committed_after_the_lookup(
    publisher: TestClient,
    visitor: TestClient,
    db_session: Session,
    project: Project,
    mailbox: _Mailbox,  # noqa: F811
) -> None:
    _entity(db_session, project, "Open Record")
    workspace, link = _guest_link_app(publisher, project, db_session)
    _invite(publisher, workspace, "ada@example.com")
    headers = _sign_in(visitor, mailbox, link, "ada@example.com")
    row_id = _session_row(db_session, headers)["id"]
    _age_session(
        db_session,
        row_id,
        created_at=_now() - timedelta(days=3),
        expires_at=_now() + timedelta(days=2),
    )
    with tenant_scope(DEFAULT_TEST_TENANT_ID):
        stale = db_session.get(GuestSession, row_id)
        assert stale is not None and stale.revoked_at is None
        db_session.expunge(stale)
        with owner_role(db_session):
            db_session.execute(
                text("UPDATE guest_sessions SET revoked_at = now() WHERE id = :id"),
                {"id": row_id},
            )
            db_session.commit()

        assert extend_session(db_session, stale) is None
        db_session.rollback()
    assert _page(visitor, link, headers).status_code == 401


# --- Sign in with Google -------------------------------------------------------


class _Google:
    """Stands in for Google's token endpoint, answering with a chosen ID token."""

    def __init__(self) -> None:
        self.claims: dict[str, Any] = {}
        self.exchanged: list[dict[str, Any]] = []

    def answer(self, spec, code, code_verifier, redirect_uri, *, tenant_id=None, state=None):
        self.exchanged.append(
            {"code": code, "verifier": code_verifier, "redirect_uri": redirect_uri}
        )
        return {"id_token": jwt.encode(self.claims, "not-checked", algorithm="HS256")}


@pytest.fixture
def google(monkeypatch: pytest.MonkeyPatch, mailbox: _Mailbox) -> _Google:  # noqa: F811
    fake = _Google()
    monkeypatch.setattr(settings, "google_drive_client_id", CLIENT_ID)
    monkeypatch.setattr(settings, "google_drive_client_secret", "guest-client-secret")
    monkeypatch.setattr("backend.modules.guests.google.exchange_code_for_credentials", fake.answer)
    return fake


@pytest.fixture
def browser(metered_app: Any) -> Iterator[TestClient]:
    """A visitor over https, so the secure session cookie comes back."""
    with TestClient(metered_app, base_url="https://testserver") as client:
        yield client


def _start(browser: TestClient, link: str) -> dict[str, str]:
    started = browser.get(f"/api/public-apps/{link}/guest/google", follow_redirects=False)
    assert started.status_code == 302, started.text
    cookie = started.headers["set-cookie"]
    assert cookie.startswith("lodge_guest_google=")
    assert all(
        attribute in cookie
        for attribute in (
            "HttpOnly",
            "Secure",
            "SameSite=lax",
            "Max-Age=600",
            "Path=/api/public-apps/guest/google/callback",
        )
    )
    target = urlsplit(started.headers["location"])
    assert target.netloc == "accounts.google.com"
    query = {key: values[0] for key, values in parse_qs(target.query).items()}
    assert query["client_id"] == CLIENT_ID
    assert query["scope"] == "openid email"
    assert query["code_challenge_method"] == "S256"
    assert query["redirect_uri"] == "https://lodge.test/api/public-apps/guest/google/callback"
    assert query["state"] and query["nonce"] and query["code_challenge"]
    return query


def _claims(sent_nonce: str, email: str, **overrides: Any) -> dict[str, Any]:
    now = int(time.time())
    claims: dict[str, Any] = {
        "iss": "https://accounts.google.com",
        "aud": CLIENT_ID,
        "sub": "google-subject",
        "iat": now,
        "exp": now + 600,
        "nonce": sent_nonce,
        "email": email,
        "email_verified": True,
        "hd": email.split("@", 1)[1].lower(),
        **overrides,
    }
    if claims.get("hd") is None:
        claims.pop("hd", None)
    return claims


def _finish(browser: TestClient, state: str, code: str = "auth-code") -> str:
    returned = browser.get(
        "/api/public-apps/guest/google/callback",
        params={"state": state, "code": code},
        follow_redirects=False,
    )
    assert returned.status_code == 302, returned.text
    return returned.headers["location"]


def test_google_signs_in_an_invited_guest_and_verifies_their_record_link(
    publisher: TestClient,
    browser: TestClient,
    db_session: Session,
    project: Project,
    google: _Google,
) -> None:
    record_id = _entity(db_session, project, "Ada Athlete").id
    workspace, link = _guest_link_app(publisher, project, db_session)
    unauthenticated = _page(browser, link)
    assert unauthenticated.json()["detail"]["google_sign_in"] is True
    athlete = _invite(publisher, workspace, "ada@example.com")
    pending = publisher.post(
        f"/api/admin/guests/{athlete['id']}/links",
        json={"project_id": str(project.id), "entity_id": str(record_id)},
    )
    assert pending.json()["links"][0]["status"] == "pending"

    query = _start(browser, link)
    google.claims = _claims(query["nonce"], "Ada@Example.com")
    location = _finish(browser, query["state"])
    assert location.startswith(f"https://lodge.test/a/{link}#lodge_guest_link=lgl_")
    assert google.exchanged[0]["redirect_uri"] == query["redirect_uri"]
    secret = location.split("#lodge_guest_link=", 1)[1]

    redeemed = browser.post(f"/api/public-apps/{link}/guest/session", json={"link": secret})
    assert redeemed.status_code == 200, redeemed.text
    headers = {"Authorization": f"Bearer {redeemed.json()['session']}"}
    assert _page(browser, link, headers).status_code == 200
    detail = publisher.get(f"/api/admin/guests/{athlete['id']}").json()
    assert detail["status"] == "active"
    assert (detail["links"][0]["status"], detail["links"][0]["verified_by"]) == (
        "verified",
        "identity_provider",
    )
    # The link works once, and the sign-in cannot be replayed.
    again = browser.post(f"/api/public-apps/{link}/guest/session", json={"link": secret})
    assert again.status_code == 404
    replayed = browser.get(
        "/api/public-apps/guest/google/callback",
        params={"state": query["state"], "code": "auth-code"},
        follow_redirects=False,
    )
    assert replayed.status_code == 400


def test_google_turns_away_unknown_and_suspended_addresses_alike(
    publisher: TestClient,
    browser: TestClient,
    db_session: Session,
    project: Project,
    google: _Google,
) -> None:
    workspace, link = _guest_link_app(publisher, project, db_session)
    suspended = _invite(publisher, workspace, "gone@example.com")
    assert (
        publisher.post(
            f"/api/admin/guests/{suspended['id']}/suspend", json={"reason": "left"}
        ).status_code
        == 200
    )
    outcomes = []
    for address in ("nobody@example.com", "gone@example.com"):
        query = _start(browser, link)
        google.claims = _claims(query["nonce"], address)
        outcomes.append(_finish(browser, query["state"]))
    expected = f"https://lodge.test/a/{link}#lodge_guest_google=not_invited"
    assert outcomes == [expected, expected]
    count = db_session.execute(text("SELECT count(*) FROM guest_sign_in_links")).scalar_one()
    assert count == 0


@pytest.mark.parametrize(
    "claim_overrides",
    [
        {"email_verified": False},
        {"hd": None},
        {"aud": "someone-elses-client"},
        {"iss": "https://evil.example"},
        {"exp": int(time.time()) - 3600, "iat": int(time.time()) - 7200},
        {"nonce": "another-sign-in"},
    ],
    ids=["unverified", "unowned_domain", "audience", "issuer", "expired", "nonce"],
)
def test_google_refuses_a_token_that_does_not_vouch_for_this_sign_in(
    publisher: TestClient,
    browser: TestClient,
    db_session: Session,
    project: Project,
    google: _Google,
    claim_overrides: dict[str, Any],
) -> None:
    workspace, link = _guest_link_app(publisher, project, db_session)
    _invite(publisher, workspace, "ada@example.com")
    query = _start(browser, link)
    google.claims = _claims(query["nonce"], "ada@example.com", **claim_overrides)
    assert _finish(browser, query["state"]) == (
        f"https://lodge.test/a/{link}#lodge_guest_google=failed"
    )


def test_google_refuses_a_forged_state_and_a_return_without_a_sign_in(
    publisher: TestClient,
    browser: TestClient,
    visitor: TestClient,
    db_session: Session,
    project: Project,
    google: _Google,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    workspace, link = _guest_link_app(publisher, project, db_session)
    _invite(publisher, workspace, "ada@example.com")
    query = _start(browser, link)
    google.claims = _claims(query["nonce"], "ada@example.com")
    assert _finish(browser, "forged-state").endswith("#lodge_guest_google=failed")
    assert google.exchanged == []
    # A browser that never started a sign-in has nothing to finish.
    stranger = visitor.get(
        "/api/public-apps/guest/google/callback",
        params={"state": query["state"], "code": "auth-code"},
        follow_redirects=False,
    )
    assert stranger.status_code == 400

    query = _start(browser, link)
    future = int(time.time()) + 601
    monkeypatch.setattr("itsdangerous.timed.TimestampSigner.get_timestamp", lambda _: future)
    expired = browser.get(
        "/api/public-apps/guest/google/callback",
        params={"state": query["state"], "code": "auth-code"},
        follow_redirects=False,
    )
    assert expired.status_code == 400
    assert google.exchanged == []


def test_without_a_google_client_the_page_offers_email_only(
    publisher: TestClient,
    browser: TestClient,
    db_session: Session,
    project: Project,
    monkeypatch: pytest.MonkeyPatch,
    mailbox: _Mailbox,  # noqa: F811
) -> None:
    for name in (
        "google_drive_client_id",
        "google_drive_client_secret",
        "oidc_client_id",
        "oidc_client_secret",
    ):
        monkeypatch.setattr(settings, name, "")
    _workspace, link = _guest_link_app(publisher, project, db_session)
    assert _page(browser, link).json()["detail"]["google_sign_in"] is False
    started = browser.get(f"/api/public-apps/{link}/guest/google", follow_redirects=False)
    assert started.status_code == 302
    assert started.headers["location"] == f"https://lodge.test/a/{link}#lodge_guest_google=failed"


# ---------------------------------------------------------------------------
# Members of the app's organization, and the app's look on its sign-in page
# ---------------------------------------------------------------------------


def test_members_of_the_apps_organization_open_the_guest_app_as_themselves(
    publisher: TestClient,
    visitor: TestClient,
    db_session: Session,
    project: Project,
    provisioned_tenant,
) -> None:
    _entity(db_session, project, "Open roster")
    _workspace, link = _guest_link_app(publisher, project, db_session)
    staffer = _member(db_session)
    outsider = _member(db_session, provisioned_tenant.id)

    issued = _exchange(publisher, staffer, link, host="lodge.test")
    refused = _exchange(publisher, outsider, link, host="lodge.test")

    assert issued.status_code == 200, issued.text
    member = {"Authorization": f"Bearer {issued.json()['credential']}", "Host": "lodge.test"}
    assert visitor.get(f"/api/public-apps/{link}", headers=member).status_code == 200
    page = _page(visitor, link, member)
    assert page.status_code == 200, page.text
    assert "Open roster" in {row["canonical_name"] for row in page.json()["items"]}
    # Another organization's member gets the unknown-link answer and no credential.
    assert refused.status_code == 404
    assert (
        db_session.exec(
            text("SELECT count(*) FROM public_app_viewer_sessions WHERE user_id = :u"),
            params={"u": outsider.id},
        ).one()[0]
        == 0
    )


def test_the_sign_in_answer_carries_the_apps_title_and_theme(
    publisher: TestClient,
    visitor: TestClient,
    db_session: Session,
    project: Project,
) -> None:
    _workspace, link = _guest_link_app(publisher, project, db_session)

    detail = _page(visitor, link).json()["detail"]

    assert detail["mode"] == "guest_link"
    assert detail["app_name"]
    assert detail["theme"] == _THEME
    # The app's stylesheet stays with the app's own frame.
    assert "css" not in detail


def test_the_sign_in_answer_carries_the_publishers_default_appearance_and_logo(
    publisher: TestClient,
    visitor: TestClient,
    db_session: Session,
    project: Project,
) -> None:
    workspace, link = _guest_link_app(publisher, project, db_session)
    image = io.BytesIO()
    Image.new("RGB", (4, 2), (10, 120, 200)).save(image, format="PNG")
    png = "data:image/png;base64," + base64.b64encode(image.getvalue()).decode()
    theme = {"mode": "system", "tone": "warm", "tokens": {}, "default_appearance": "dark"}
    republished = _publish(
        publisher, workspace, theme={**theme, "logo": png}, anyone_with_the_link=False
    )
    assert republished["token"] == link
    assert republished["logo"].startswith("data:image/png;base64,")

    detail = _page(visitor, link).json()["detail"]

    # The sign-in page opens in the publisher's default and shows the stored
    # logo beside the theme, not inside it.
    assert detail["theme"] == theme
    assert detail["logo"] == republished["logo"]


def test_repeated_sign_in_answers_reuse_the_stored_page_details(
    publisher: TestClient,
    visitor: TestClient,
    db_session: Session,
    project: Project,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The 401 comes before admission control, so asking again reads nothing."""
    import backend.api.public_apps.sign_in_page as scope_module

    _workspace, link = _guest_link_app(publisher, project, db_session)
    looked_up: list[object] = []
    monkeypatch.setattr(
        scope_module,
        "google_sign_in_available",
        lambda tenant_id: looked_up.append(tenant_id) or True,
    )

    answers = [_page(visitor, link).json()["detail"] for _ in range(3)]

    assert len(looked_up) == 1
    assert all(answer == answers[0] for answer in answers)
    assert answers[0]["google_sign_in"] is True
