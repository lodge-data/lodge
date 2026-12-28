from __future__ import annotations

import uuid
from urllib.parse import parse_qs, urlsplit

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session, select

from backend.core.auth.local import hash_password, verify_password
from backend.models.access.password_tokens import PasswordSetupToken
from backend.models.access.users import User

pytestmark = pytest.mark.integration


def _token_from_setup_path(path: str) -> str:
    token = parse_qs(urlsplit(path).query).get("token", [None])[0]
    assert token
    return token


def test_admin_create_without_password_issues_setup_link(
    admin_client: TestClient,
    db_session: Session,
) -> None:
    email = f"setup-{uuid.uuid4().hex[:8]}@test.local"

    res = admin_client.post(
        "/api/admin/users",
        json={"email": email, "display_name": "Setup User"},
    )

    assert res.status_code == 201, res.text
    body = res.json()
    assert body["email"] == email
    assert body["force_password_change"] is True
    assert body["password_setup_path"].startswith("/set-password?token=")
    assert body["password_setup_expires_at"] is not None

    user = db_session.exec(select(User).where(User.email == email)).one()
    assert user.hashed_password is None
    assert user.force_password_change is True
    token_rows = db_session.exec(
        select(PasswordSetupToken).where(PasswordSetupToken.user_id == user.id)
    ).all()
    assert len(token_rows) == 1
    assert token_rows[0].used_at is None


def test_password_setup_link_sets_password_and_allows_login(
    admin_client: TestClient,
    db_session: Session,
) -> None:
    email = f"consume-{uuid.uuid4().hex[:8]}@test.local"
    created = admin_client.post(
        "/api/admin/users",
        json={"email": email, "display_name": "Consume User"},
    )
    assert created.status_code == 201, created.text
    token = _token_from_setup_path(created.json()["password_setup_path"])

    consumed = admin_client.post(
        "/api/auth/password-setup",
        json={"token": token, "password": "new-password-1234"},
    )

    assert consumed.status_code == 200, consumed.text
    assert consumed.json()["email"] == email
    db_session.expire_all()
    user = db_session.exec(select(User).where(User.email == email)).one()
    assert user.hashed_password is not None
    assert verify_password("new-password-1234", user.hashed_password)
    assert user.force_password_change is False
    token_row = db_session.exec(
        select(PasswordSetupToken).where(PasswordSetupToken.user_id == user.id)
    ).one()
    assert token_row.used_at is not None

    login = admin_client.post(
        "/api/auth/login",
        json={"email": email, "password": "new-password-1234"},
    )
    assert login.status_code == 200, login.text
    assert login.json()["force_password_change"] is False


def test_forced_password_user_must_change_before_using_app_routes(
    client: TestClient,
    db_session: Session,
) -> None:
    password = "temp-password-1234"
    user = User(
        id=uuid.uuid4(),
        email=f"forced-{uuid.uuid4().hex[:8]}@test.local",
        display_name="Forced User",
        hashed_password=hash_password(password),
        force_password_change=True,
        is_active=True,
    )
    db_session.add(user)
    db_session.commit()
    db_session.refresh(user)

    login = client.post(
        "/api/auth/login",
        json={"email": user.email, "password": password},
    )
    assert login.status_code == 200, login.text
    assert login.json()["force_password_change"] is True

    me = client.get("/api/auth/me")
    assert me.status_code == 200
    blocked = client.get("/api/auth/me/projects")
    assert blocked.status_code == 403
    assert blocked.json()["detail"] == "Password change required"

    changed = client.post(
        "/api/auth/change-password",
        json={
            "current_password": password,
            "new_password": "permanent-password-1234",
        },
    )
    assert changed.status_code == 200, changed.text
    assert changed.json()["force_password_change"] is False

    db_session.expire_all()
    refreshed_user = db_session.get(User, user.id)
    assert refreshed_user is not None
    assert refreshed_user.force_password_change is False
    assert refreshed_user.hashed_password is not None
    assert verify_password("permanent-password-1234", refreshed_user.hashed_password)

    unblocked = client.get("/api/auth/me/projects")
    assert unblocked.status_code == 200, unblocked.text


def _platform_sender(monkeypatch: pytest.MonkeyPatch) -> None:
    from backend.config import settings

    monkeypatch.setattr(settings, "platform_email_api_key", "re_sentinel_test_key")
    monkeypatch.setattr(settings, "platform_email_from_address", "noreply@lodgeplatform.test")
    monkeypatch.setattr(settings, "frontend_url", "https://lodge.test")


def test_create_user_emails_setup_link_when_platform_sender_configured(
    admin_client: TestClient,
    db_session: Session,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import backend.modules.communications.onboarding_email as onboarding

    _platform_sender(monkeypatch)
    sends: list[dict] = []
    monkeypatch.setattr(
        onboarding,
        "send_resend_email",
        lambda **kwargs: sends.append(kwargs) or {"provider": "resend"},
    )
    email = f"emailed-{uuid.uuid4().hex[:8]}@test.local"

    res = admin_client.post(
        "/api/admin/users",
        json={"email": email, "display_name": "Emailed User"},
    )

    assert res.status_code == 201, res.text
    body = res.json()
    assert body["setup_email_sent"] is True
    assert body["setup_email_error"] is None
    # An emailed token is never echoed back: consuming it stamps
    # email_verified_at, so no out-of-band copy may exist.
    assert body["password_setup_path"] is None
    assert len(sends) == 1
    assert sends[0]["to"] == email
    assert sends[0]["api_key"] == "re_sentinel_test_key"
    # Emails need the absolute URL, not a bare path.
    assert "https://lodge.test/set-password?token=" in sends[0]["text"]
    user = db_session.exec(select(User).where(User.email == email)).one()
    token_row = db_session.exec(
        select(PasswordSetupToken).where(PasswordSetupToken.user_id == user.id)
    ).one()
    assert token_row.delivered_via_email is True


def test_consuming_emailed_link_stamps_email_verified(
    admin_client: TestClient,
    db_session: Session,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import backend.modules.communications.onboarding_email as onboarding

    _platform_sender(monkeypatch)
    sends: list[dict] = []
    monkeypatch.setattr(
        onboarding,
        "send_resend_email",
        lambda **kwargs: sends.append(kwargs) or {"provider": "resend"},
    )
    email = f"verified-{uuid.uuid4().hex[:8]}@test.local"
    created = admin_client.post(
        "/api/admin/users",
        json={"email": email, "display_name": "Verified User"},
    )
    assert created.json()["password_setup_path"] is None
    # The emailed link is the ONLY copy of the token; pull it from the
    # captured email body like a real recipient would.
    link_line = next(line for line in sends[0]["text"].splitlines() if "/set-password" in line)
    token = _token_from_setup_path(link_line.strip())

    consumed = admin_client.post(
        "/api/auth/password-setup",
        json={"token": token, "password": "new-password-1234"},
    )

    assert consumed.status_code == 200, consumed.text
    db_session.expire_all()
    user = db_session.exec(select(User).where(User.email == email)).one()
    assert user.email_verified_at is not None


def test_consuming_clipboard_link_does_not_stamp_email_verified(
    admin_client: TestClient,
    db_session: Session,
) -> None:
    email = f"clipboard-{uuid.uuid4().hex[:8]}@test.local"
    created = admin_client.post(
        "/api/admin/users",
        json={"email": email, "display_name": "Clipboard User"},
    )
    body = created.json()
    # No sender configured on the test deployment: clipboard flow.
    assert body["setup_email_sent"] is False
    assert body["setup_email_error"] is None
    token = _token_from_setup_path(body["password_setup_path"])

    consumed = admin_client.post(
        "/api/auth/password-setup",
        json={"token": token, "password": "new-password-1234"},
    )

    assert consumed.status_code == 200, consumed.text
    db_session.expire_all()
    user = db_session.exec(select(User).where(User.email == email)).one()
    assert user.email_verified_at is None


def test_email_failure_never_blocks_user_creation(
    admin_client: TestClient,
    db_session: Session,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import backend.modules.communications.onboarding_email as onboarding
    from backend.modules.communications.email_sender import EmailDeliveryError

    _platform_sender(monkeypatch)

    def boom(**kwargs):
        raise EmailDeliveryError("provider exploded")

    monkeypatch.setattr(onboarding, "send_resend_email", boom)
    email = f"emailfail-{uuid.uuid4().hex[:8]}@test.local"

    res = admin_client.post(
        "/api/admin/users",
        json={"email": email, "display_name": "Email Fail User"},
    )

    assert res.status_code == 201, res.text
    body = res.json()
    assert body["setup_email_sent"] is False
    assert "provider exploded" in body["setup_email_error"]
    assert body["password_setup_path"].startswith("/set-password?token=")
    user = db_session.exec(select(User).where(User.email == email)).one()
    token_row = db_session.exec(
        select(PasswordSetupToken).where(PasswordSetupToken.user_id == user.id)
    ).one()
    assert token_row.delivered_via_email is False


def test_reissue_setup_link_reports_email_outcome(
    admin_client: TestClient,
    db_session: Session,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import backend.modules.communications.onboarding_email as onboarding

    _platform_sender(monkeypatch)
    monkeypatch.setattr(onboarding, "send_resend_email", lambda **kwargs: {"provider": "resend"})
    email = f"reissue-{uuid.uuid4().hex[:8]}@test.local"
    created = admin_client.post(
        "/api/admin/users",
        json={"email": email, "display_name": "Reissue User"},
    )
    user_id = created.json()["id"]

    res = admin_client.post(f"/api/admin/users/{user_id}/password-setup-link")

    assert res.status_code == 200, res.text
    body = res.json()
    assert body["setup_email_sent"] is True
    assert body["setup_email_error"] is None
    assert body["setup_path"] is None


def test_email_configured_but_no_frontend_url_falls_back_to_link(
    admin_client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from backend.config import settings

    monkeypatch.setattr(settings, "platform_email_api_key", "re_sentinel_test_key")
    monkeypatch.setattr(settings, "platform_email_from_address", "noreply@lodgeplatform.test")
    monkeypatch.setattr(settings, "frontend_url", "")
    email = f"nourl-{uuid.uuid4().hex[:8]}@test.local"

    res = admin_client.post(
        "/api/admin/users",
        json={"email": email, "display_name": "No URL User"},
    )

    assert res.status_code == 201, res.text
    body = res.json()
    assert body["setup_email_sent"] is False
    assert body["setup_email_error"] is None


def test_password_setup_enforces_length_and_complexity(
    admin_client: TestClient,
) -> None:
    email = f"complexity-{uuid.uuid4().hex[:8]}@test.local"
    created = admin_client.post(
        "/api/admin/users",
        json={"email": email, "display_name": "Complexity User"},
    )
    assert created.status_code == 201, created.text
    token = _token_from_setup_path(created.json()["password_setup_path"])

    too_short = admin_client.post(
        "/api/auth/password-setup",
        json={"token": token, "password": "Short1!a"},
    )
    assert too_short.status_code == 400
    assert "at least 12 characters" in too_short.json()["detail"]

    weak_classes = admin_client.post(
        "/api/auth/password-setup",
        json={"token": token, "password": "onlylowercase"},
    )
    assert weak_classes.status_code == 400
    assert "at least three" in weak_classes.json()["detail"]

    repeated = admin_client.post(
        "/api/auth/password-setup",
        json={"token": token, "password": "aaaaaaaaaaaa"},
    )
    assert repeated.status_code == 400
    assert "distinct characters" in repeated.json()["detail"]

    accepted = admin_client.post(
        "/api/auth/password-setup",
        json={"token": token, "password": "StrongPass12!"},
    )
    assert accepted.status_code == 200, accepted.text
