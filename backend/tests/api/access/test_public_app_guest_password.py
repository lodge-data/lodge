"""A guest of a hosted app signs in with their own password and authenticator code."""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone
from typing import Any

import bcrypt
import pyotp
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlmodel import Session

from backend.config import settings
from backend.core.auth.local import hash_password
from backend.core.auth.totp import RECOVERY_CODE_COUNT
from backend.core.connectors.security.crypto import encrypt_string
from backend.models.access.guests import Guest, GuestCredential
from backend.models.access.users import User
from backend.models.projects.projects import Project
from backend.models.tenants.tenants import Tenant
from backend.modules.guests import password_sign_in, passwords
from backend.tests.api.access.test_public_app_guests import (
    _guest_link_app,
    _invite,
    _Mailbox,
    _page,
    _sign_in,
    mailbox,  # noqa: F401 - fixture
)
from backend.tests.api.modeling.test_public_app_serving import _entity
from backend.tests.support.database_fixtures import DEFAULT_TEST_TENANT_ID
from backend.tests.support.database_roles import owner_role

pytestmark = pytest.mark.integration

PASSWORD = "correct horse battery"
EMAIL = "ada@example.com"
OTHER_TENANT = uuid.UUID("cccccccc-3333-4000-8000-000000000001")


@pytest.fixture(autouse=True)
def _administer_the_apps_tenant(
    publisher: TestClient, redis_client: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The administrator works in the app's tenant; attempts count in a fake Redis.

    A test walks one guest through more attempts than the production limit, so
    only the limit test keeps a small one.
    """
    publisher.headers["X-Tenant-Id"] = str(DEFAULT_TEST_TENANT_ID)
    monkeypatch.setattr(settings, "guest_password_attempts_per_email", 100)


class _Clock:
    """Holds the TOTP clock of the password modules still, never the database's.

    Frozen at its start, so a 30-second step boundary passing mid-test never
    turns a reused code into a fresh one; only ``advance`` moves it.
    """

    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        self.start = datetime.now(timezone.utc)
        self.offset = timedelta()
        for module in (passwords, password_sign_in):
            monkeypatch.setattr(module, "_now", self.now)

    def now(self) -> datetime:
        return self.start + self.offset

    def advance(self, seconds: int) -> None:
        self.offset += timedelta(seconds=seconds)

    def code(self, secret: str) -> str:
        return pyotp.TOTP(secret).at(self.now())


@pytest.fixture
def clock(monkeypatch: pytest.MonkeyPatch) -> _Clock:
    return _Clock(monkeypatch)


def _credentials(visitor: TestClient, link: str, headers: dict[str, str]) -> dict[str, Any]:
    response = visitor.get(f"/api/public-apps/{link}/guest/credentials", headers=headers)
    assert response.status_code == 200, response.text
    return response.json()


def _start(
    visitor: TestClient,
    link: str,
    headers: dict[str, str],
    password: str = PASSWORD,
    current: str | None = None,
):
    body: dict[str, Any] = {"password": password}
    if current is not None:
        body["current_password"] = current
    return visitor.post(f"/api/public-apps/{link}/guest/credentials", json=body, headers=headers)


def _confirm(visitor: TestClient, link: str, headers: dict[str, str], code: str):
    return visitor.post(
        f"/api/public-apps/{link}/guest/credentials/confirm", json={"code": code}, headers=headers
    )


def _enroll(
    visitor: TestClient, link: str, headers: dict[str, str], clock: _Clock
) -> dict[str, Any]:
    started = _start(visitor, link, headers)
    assert started.status_code == 200, started.text
    secret = started.json()["authenticator"]["secret"]
    confirmed = _confirm(visitor, link, headers, clock.code(secret))
    assert confirmed.status_code == 200, confirmed.text
    return {**started.json(), "secret": secret, "confirmed": confirmed.json()}


def _password_sign_in(
    visitor: TestClient, link: str, *, code: str, password: str = PASSWORD, email: str = EMAIL
):
    return visitor.post(
        f"/api/public-apps/{link}/guest/password-session",
        json={"email": email, "password": password, "code": code},
    )


def _bearer(response: Any) -> dict[str, str]:
    assert response.status_code == 200, response.text
    return {"Authorization": f"Bearer {response.json()['session']}"}


def _events(db_session: Session, guest_id: str) -> list[tuple[str, str, dict]]:
    db_session.expire_all()
    with owner_role(db_session):
        rows = db_session.execute(
            text(
                "SELECT event_type, outcome, details FROM audit_log "
                "WHERE target_id = :guest ORDER BY created_at"
            ),
            {"guest": guest_id},
        ).all()
    return [(row[0], row[1], row[2] or {}) for row in rows]


def _signed_in_app(
    publisher: TestClient,
    visitor: TestClient,
    db_session: Session,
    project: Project,
    box: _Mailbox,
) -> tuple[dict, str, dict, dict[str, str]]:
    _entity(db_session, project, "Open Record")
    workspace, link = _guest_link_app(publisher, project, db_session)
    guest = _invite(publisher, workspace, EMAIL)
    return workspace, link, guest, _sign_in(visitor, box, link, EMAIL)


def test_a_guest_sets_a_password_after_a_link_sign_in_then_signs_in_with_it(
    publisher: TestClient,
    visitor: TestClient,
    db_session: Session,
    project: Project,
    mailbox: _Mailbox,  # noqa: F811
    clock: _Clock,
) -> None:
    _workspace, link, guest, headers = _signed_in_app(
        publisher, visitor, db_session, project, mailbox
    )
    assert _credentials(visitor, link, headers) == {"password_set": False, "can_reset": True}

    short = _start(visitor, link, headers, password="too short")
    assert (short.status_code, short.json()["detail"]["code"]) == (422, "password_rejected")
    started = _start(visitor, link, headers)
    assert started.status_code == 200, started.text
    body = started.json()
    assert body["kind"] == "set"
    assert len(body["recovery_codes"]) == 10
    assert body["authenticator"]["qr_svg_data_url"].startswith("data:image/svg+xml")
    assert body["authenticator"]["provisioning_uri"].startswith("otpauth://totp/")
    assert started.headers["cache-control"] == "no-store"
    secret = body["authenticator"]["secret"]
    assert _confirm(visitor, link, headers, "000000").status_code == 422
    # Nothing is live until a code proves the authenticator.
    assert _credentials(visitor, link, headers)["password_set"] is False
    confirmed = _confirm(visitor, link, headers, clock.code(secret))
    assert confirmed.json() == {"kind": "set", "sessions_ended": 0}
    assert _page(visitor, link, headers).status_code == 200

    detail = publisher.get(f"/api/admin/guests/{guest['id']}").json()
    assert detail["password_set"] is True
    listed = publisher.get("/api/admin/guests").json()["items"]
    assert [item["password_set"] for item in listed if item["id"] == guest["id"]] == [True]

    clock.advance(30)
    code = clock.code(secret)
    signed_in = _bearer(_password_sign_in(visitor, link, code=code))
    assert _page(visitor, link, signed_in).status_code == 200
    # A code is accepted once.
    assert _password_sign_in(visitor, link, code=code).status_code == 401
    # A recovery code works once too.
    recovery = body["recovery_codes"][0]
    assert _password_sign_in(visitor, link, code=recovery).status_code == 200
    assert _password_sign_in(visitor, link, code=recovery).status_code == 401

    events = _events(db_session, guest["id"])
    kinds = [event for event, _outcome, _details in events]
    assert "guest.password_set" in kinds
    password_sign_ins = [
        details for event, _o, details in events if details.get("method") == "password"
    ]
    assert len(password_sign_ins) == 2
    assert password_sign_ins[1]["recovery_codes_left"] == 9
    flat = str(events)
    assert PASSWORD not in flat and secret not in flat and recovery not in flat


def test_every_password_failure_answers_alike(
    publisher: TestClient,
    visitor: TestClient,
    db_session: Session,
    project: Project,
    mailbox: _Mailbox,  # noqa: F811
    clock: _Clock,
) -> None:
    workspace, link, guest, headers = _signed_in_app(
        publisher, visitor, db_session, project, mailbox
    )
    secret = _enroll(visitor, link, headers, clock)["secret"]
    _invite(publisher, workspace, "grace@example.com")
    clock.advance(30)
    code = clock.code(secret)

    wrong_password = _password_sign_in(visitor, link, code=code, password="not the password")
    wrong_code = _password_sign_in(visitor, link, code="123456")
    unknown = _password_sign_in(visitor, link, code=code, email="nobody@example.com")
    no_password = _password_sign_in(visitor, link, code=code, email="grace@example.com")
    too_long = _password_sign_in(visitor, link, code=code, password="x" * 100)
    answers = [wrong_password, wrong_code, unknown, no_password, too_long]
    assert {response.status_code for response in answers} == {401}
    assert len({response.text for response in answers}) == 1
    assert wrong_password.json()["detail"]["code"] == "password_sign_in_failed"

    assert publisher.post(f"/api/admin/guests/{guest['id']}/suspend", json={}).status_code == 200
    suspended = _password_sign_in(visitor, link, code=code)
    assert (suspended.status_code, suspended.text) == (401, wrong_password.text)
    reasons = [
        details.get("reason")
        for event, outcome, details in _events(db_session, guest["id"])
        if event == "guest.password_sign_in_failed" and outcome == "failure"
    ]
    assert reasons == ["wrong", "wrong", "wrong", "suspended"]


def test_a_failure_costs_the_same_bcrypt_checks_whatever_was_right(
    publisher: TestClient,
    visitor: TestClient,
    db_session: Session,
    project: Project,
    mailbox: _Mailbox,  # noqa: F811
    clock: _Clock,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _workspace, link, _guest, headers = _signed_in_app(
        publisher, visitor, db_session, project, mailbox
    )
    recovery = _enroll(visitor, link, headers, clock)["recovery_codes"][0]
    checks: list[int] = []
    real_checkpw = bcrypt.checkpw

    def counted(password: bytes, hashed: bytes) -> bool:
        checks[-1] += 1
        return real_checkpw(password, hashed)

    monkeypatch.setattr(bcrypt, "checkpw", counted)

    def attempt(**kwargs: Any) -> int:
        checks.append(0)
        assert _password_sign_in(visitor, link, **kwargs).status_code == 401
        return checks[-1]

    unknown = attempt(code=recovery, email="nobody@example.com")
    wrong_password = attempt(code=recovery, password="not the password")
    wrong_code = attempt(code="ZZZZZZZZZZ")

    # A right password is not told apart from a wrong one, or a guest from nobody.
    assert unknown == wrong_password == wrong_code == 1 + RECOVERY_CODE_COUNT
    # The recovery code sent with the wrong password was not used up.
    monkeypatch.setattr(bcrypt, "checkpw", real_checkpw)
    assert _password_sign_in(visitor, link, code=recovery).status_code == 200


def test_the_email_step_answers_alike_and_links_only_a_guest_without_a_password(
    publisher: TestClient,
    visitor: TestClient,
    db_session: Session,
    project: Project,
    mailbox: _Mailbox,  # noqa: F811
    clock: _Clock,
    admin_user: User,
) -> None:
    workspace, link, _guest, headers = _signed_in_app(
        publisher, visitor, db_session, project, mailbox
    )
    _enroll(visitor, link, headers, clock)
    _invite(publisher, workspace, "grace@example.com")
    mallory = _invite(publisher, workspace, "mallory@example.com")
    suspended = publisher.post(f"/api/admin/guests/{mallory['id']}/suspend", json={})
    assert suspended.status_code == 200
    mailbox.sent.clear()

    addresses = [
        EMAIL,  # a guest with a password
        "grace@example.com",  # a guest with none yet
        "mallory@example.com",  # suspended
        admin_user.email,  # a Lodge member
        "nobody@example.com",
        "not an email",
    ]
    answers = [
        visitor.post(f"/api/public-apps/{link}/guest/continue", json={"email": address})
        for address in addresses
    ]

    assert {(answer.status_code, answer.text) for answer in answers} == {
        (202, '{"status":"accepted"}')
    }
    assert [message["to"] for message in mailbox.sent] == ["grace@example.com"]
    # The link signs the guest in; the page then asks them to set a password.
    redeemed = visitor.post(
        f"/api/public-apps/{link}/guest/session",
        json={"link": mailbox.link_for("grace@example.com")},
    )
    grace = _bearer(redeemed)
    assert _credentials(visitor, link, grace) == {"password_set": False, "can_reset": True}


def test_the_password_step_asks_for_a_code_only_after_a_right_password(
    publisher: TestClient,
    visitor: TestClient,
    db_session: Session,
    project: Project,
    mailbox: _Mailbox,  # noqa: F811
    clock: _Clock,
) -> None:
    _workspace, link, guest, headers = _signed_in_app(
        publisher, visitor, db_session, project, mailbox
    )
    secret = _enroll(visitor, link, headers, clock)["secret"]

    right = _password_sign_in(visitor, link, code="")
    wrong = _password_sign_in(visitor, link, code="", password="not the password")
    nobody = _password_sign_in(visitor, link, code="", email="nobody@example.com")

    assert (right.status_code, right.json()["detail"]["code"]) == (401, "code_required")
    assert (wrong.status_code, wrong.text) == (401, nobody.text)
    assert wrong.json()["detail"]["code"] == "password_sign_in_failed"
    clock.advance(30)
    assert _password_sign_in(visitor, link, code=clock.code(secret)).status_code == 200
    reasons = [
        details.get("reason")
        for event, _outcome, details in _events(db_session, guest["id"])
        if event == "guest.password_sign_in_failed"
    ]
    # The password step passing is no failure; the wrong password is one.
    assert reasons == ["wrong"]


def test_wrong_answers_in_a_row_lock_password_sign_in_but_not_the_link(
    publisher: TestClient,
    visitor: TestClient,
    db_session: Session,
    project: Project,
    mailbox: _Mailbox,  # noqa: F811
    clock: _Clock,
) -> None:
    _workspace, link, guest, headers = _signed_in_app(
        publisher, visitor, db_session, project, mailbox
    )
    secret = _enroll(visitor, link, headers, clock)["secret"]
    clock.advance(30)
    for _ in range(settings.guest_password_failures_before_lockout):
        assert _password_sign_in(visitor, link, code="123456").status_code == 401
    locked = _password_sign_in(visitor, link, code=clock.code(secret))
    assert locked.status_code == 401
    events = _events(db_session, guest["id"])
    assert [e for e, outcome, _d in events if e == "guest.password_locked_out"] == [
        "guest.password_locked_out"
    ]
    assert events[-1][2]["reason"] == "locked"
    # The emailed link still signs the guest in.
    assert _page(visitor, link, _sign_in(visitor, mailbox, link, EMAIL)).status_code == 200

    clock.advance(settings.guest_password_lockout_minutes * 60 + 30)
    assert _password_sign_in(visitor, link, code=clock.code(secret)).status_code == 200


def test_attempts_are_limited_per_email_and_refused_without_the_counter(
    publisher: TestClient,
    visitor: TestClient,
    db_session: Session,
    project: Project,
    mailbox: _Mailbox,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _workspace, link, _guest, _headers = _signed_in_app(
        publisher, visitor, db_session, project, mailbox
    )
    monkeypatch.setattr(settings, "guest_password_attempts_per_email", 2)
    for _ in range(2):
        assert _password_sign_in(visitor, link, code="123456").status_code == 401
    limited = _password_sign_in(visitor, link, code="123456")
    assert limited.status_code == 429
    assert int(limited.headers["retry-after"]) > 0

    def _unreachable() -> Any:
        raise ConnectionError("redis down")

    monkeypatch.setattr("backend.core.clients.redis.get_redis", _unreachable)
    refused = _password_sign_in(visitor, link, code="123456", email="other@example.com")
    assert (refused.status_code, refused.json()["detail"]["code"]) == (
        503,
        "sign_in_unavailable",
    )


def test_forgot_password_resets_through_a_fresh_link_and_ends_other_sessions(
    publisher: TestClient,
    visitor: TestClient,
    db_session: Session,
    project: Project,
    mailbox: _Mailbox,  # noqa: F811
    clock: _Clock,
) -> None:
    _workspace, link, guest, first = _signed_in_app(
        publisher, visitor, db_session, project, mailbox
    )
    old_secret = _enroll(visitor, link, first, clock)["secret"]
    clock.advance(30)
    by_password = _bearer(_password_sign_in(visitor, link, code=clock.code(old_secret)))
    # A password session cannot replace the password without the current one.
    refused = _start(visitor, link, by_password, password="a brand new passphrase")
    assert (refused.status_code, refused.json()["detail"]["code"]) == (
        403,
        "current_password_required",
    )
    assert _credentials(visitor, link, by_password) == {"password_set": True, "can_reset": False}

    # Forgot password: the guest gets a link by email and resets from it.
    by_link = _sign_in(visitor, mailbox, link, EMAIL)
    assert _credentials(visitor, link, by_link) == {"password_set": True, "can_reset": True}
    started = _start(visitor, link, by_link, password="a brand new passphrase")
    assert started.json()["kind"] == "reset"
    new_secret = started.json()["authenticator"]["secret"]
    assert new_secret != old_secret
    clock.advance(30)
    confirmed = _confirm(visitor, link, by_link, clock.code(new_secret))
    assert confirmed.json() == {"kind": "reset", "sessions_ended": 2}
    assert _page(visitor, link, first).status_code == 401
    assert _page(visitor, link, by_password).status_code == 401
    assert _page(visitor, link, by_link).status_code == 200

    clock.advance(30)
    assert _password_sign_in(visitor, link, code=clock.code(old_secret)).status_code == 401
    renewed = _password_sign_in(
        visitor, link, code=clock.code(new_secret), password="a brand new passphrase"
    )
    assert renewed.status_code == 200
    assert "guest.password_reset" in [e for e, _o, _d in _events(db_session, guest["id"])]


def test_a_reset_needs_a_recent_link_sign_in(
    publisher: TestClient,
    visitor: TestClient,
    db_session: Session,
    project: Project,
    mailbox: _Mailbox,  # noqa: F811
    clock: _Clock,
) -> None:
    _workspace, link, _guest, headers = _signed_in_app(
        publisher, visitor, db_session, project, mailbox
    )
    _enroll(visitor, link, headers, clock)
    clock.advance(int(passwords.RESET_WINDOW.total_seconds()) + 60)
    stale = _start(visitor, link, headers, password="a brand new passphrase")
    assert (stale.status_code, stale.json()["detail"]["code"]) == (
        403,
        "current_password_required",
    )


def test_changing_the_password_keeps_the_authenticator_and_ends_other_sessions(
    publisher: TestClient,
    visitor: TestClient,
    db_session: Session,
    project: Project,
    mailbox: _Mailbox,  # noqa: F811
    clock: _Clock,
) -> None:
    _workspace, link, guest, by_link = _signed_in_app(
        publisher, visitor, db_session, project, mailbox
    )
    secret = _enroll(visitor, link, by_link, clock)["secret"]
    clock.advance(30)
    current = _bearer(_password_sign_in(visitor, link, code=clock.code(secret)))

    wrong = _start(visitor, link, current, password="another passphrase", current="nope nope")
    assert (wrong.status_code, wrong.json()["detail"]["code"]) == (403, "current_password_wrong")
    started = _start(visitor, link, current, password="another passphrase", current=PASSWORD)
    assert started.status_code == 200, started.text
    assert started.json()["kind"] == "changed"
    assert started.json()["authenticator"] is None
    assert started.json()["recovery_codes"] is None
    # The code that signed in was already used and cannot confirm the change.
    assert _confirm(visitor, link, current, clock.code(secret)).status_code == 422
    clock.advance(30)
    confirmed = _confirm(visitor, link, current, clock.code(secret))
    assert confirmed.json() == {"kind": "changed", "sessions_ended": 1}
    assert _page(visitor, link, by_link).status_code == 401
    assert _page(visitor, link, current).status_code == 200
    kinds = [e for e, _o, _d in _events(db_session, guest["id"])]
    assert "guest.password_changed" in kinds and "guest.password_change_failed" in kinds


def test_admin_reset_suspend_and_remove_end_password_sign_in_at_once(
    publisher: TestClient,
    visitor: TestClient,
    db_session: Session,
    project: Project,
    mailbox: _Mailbox,  # noqa: F811
    clock: _Clock,
) -> None:
    _workspace, link, guest, headers = _signed_in_app(
        publisher, visitor, db_session, project, mailbox
    )
    secret = _enroll(visitor, link, headers, clock)["secret"]
    clock.advance(30)
    session = _bearer(_password_sign_in(visitor, link, code=clock.code(secret)))

    reset = publisher.post(f"/api/admin/guests/{guest['id']}/reset-sign-in")
    assert reset.status_code == 200, reset.text
    assert reset.json()["password_set"] is False
    assert _page(visitor, link, session).status_code == 401
    assert _page(visitor, link, headers).status_code == 401
    clock.advance(30)
    assert _password_sign_in(visitor, link, code=clock.code(secret)).status_code == 401
    events = _events(db_session, guest["id"])
    assert [d for e, _o, d in events if e == "guest.sign_in_reset"] == [
        {"had_password": True, "sessions_ended": 2}
    ]

    headers = _sign_in(visitor, mailbox, link, EMAIL)
    secret = _enroll(visitor, link, headers, clock)["secret"]
    clock.advance(30)
    session = _bearer(_password_sign_in(visitor, link, code=clock.code(secret)))
    assert publisher.post(f"/api/admin/guests/{guest['id']}/suspend", json={}).status_code == 200
    assert _page(visitor, link, session).status_code == 401
    clock.advance(30)
    assert _password_sign_in(visitor, link, code=clock.code(secret)).status_code == 401
    assert publisher.post(f"/api/admin/guests/{guest['id']}/reinstate").status_code == 200
    assert _password_sign_in(visitor, link, code=clock.code(secret)).status_code == 200

    assert publisher.delete(f"/api/admin/guests/{guest['id']}").status_code == 204
    clock.advance(30)
    assert _password_sign_in(visitor, link, code=clock.code(secret)).status_code == 401
    with owner_role(db_session):
        left = db_session.execute(text("SELECT count(*) FROM guest_credentials")).scalar_one()
    assert left == 0


def test_a_password_set_in_another_tenant_does_not_open_this_tenants_app(
    publisher: TestClient,
    visitor: TestClient,
    db_session: Session,
    project: Project,
    mailbox: _Mailbox,  # noqa: F811
    clock: _Clock,
) -> None:
    _workspace, link, _guest, _headers = _signed_in_app(
        publisher, visitor, db_session, project, mailbox
    )
    secret = pyotp.random_base32()
    with owner_role(db_session):
        db_session.add(Tenant(id=OTHER_TENANT, name="Other", slug="other-guest-password"))
        db_session.flush()
        other = Guest(
            tenant_id=OTHER_TENANT,
            email=EMAIL,
            display_name="Ada elsewhere",
            status="active",
            created_via="invite",
        )
        db_session.add(other)
        db_session.flush()
        db_session.add(
            GuestCredential(
                tenant_id=OTHER_TENANT,
                guest_id=other.id,
                password_hash=hash_password(PASSWORD),
                totp_secret_encrypted=encrypt_string(secret),
                confirmed_at=clock.now(),
            )
        )
        db_session.commit()
    refused = _password_sign_in(visitor, link, code=clock.code(secret))
    assert refused.status_code == 401
    assert refused.json()["detail"]["code"] == "password_sign_in_failed"


def test_password_routes_exist_only_for_guest_link_apps(
    publisher: TestClient,
    visitor: TestClient,
    db_session: Session,
    project: Project,
) -> None:
    from backend.tests.api.modeling.test_public_app_serving import _app_workspace, _publish

    workspace = _app_workspace(publisher, project)
    link = _publish(publisher, workspace)["token"]
    assert _password_sign_in(visitor, link, code="123456").status_code == 404
    assert visitor.get(f"/api/public-apps/{link}/guest/credentials").status_code == 404
