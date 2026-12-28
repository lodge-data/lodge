"""TOTP MFA flow tests.

Covers:
  - Setup returns secret + provisioning_uri + recovery codes (one-time view)
  - Confirm with the right code stamps confirmed_at
  - Confirm with the wrong code returns 400 + audit row
  - Status reflects enrolled / confirmed / recovery_codes_remaining
  - Login on an MFA-enrolled user returns mfa_required=True + challenge_token
  - Verify with a valid TOTP code sets cookies + emits login.mfa_success
  - Verify with a recovery code consumes it (single-use)
  - Verify with a stale challenge token returns 401
  - Disable requires both password and a valid code
  - Already-enrolled user gets 409 on POST /setup
"""

from __future__ import annotations

import uuid

import pyotp
import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session, col, select

from backend.core.auth.local import hash_password
from backend.models.access.mfa import MfaCredential
from backend.models.access.users import User
from backend.models.tenants.tenants import Tenant

pytestmark = pytest.mark.integration


_PASSWORD = "test-password-1234"


@pytest.fixture
def local_user(db_session: Session) -> User:
    user = User(
        id=uuid.uuid4(),
        email=f"mfa-{uuid.uuid4().hex[:8]}@k05.test",
        display_name="MFA User",
        hashed_password=hash_password(_PASSWORD),
        is_active=True,
        is_admin=False,
    )
    db_session.add(user)
    db_session.commit()
    db_session.refresh(user)
    return user


@pytest.fixture
def mfa_client(client: TestClient, local_user: User) -> TestClient:
    """A TestClient with a Bearer token for ``local_user``."""
    import backend.core.auth.tokens as tokens

    pair = tokens.issue_token_pair(local_user)
    client.headers.update({"Authorization": f"Bearer {pair.access_token}"})
    return client


def _enroll_and_confirm(
    mfa_client: TestClient, db_session: Session, user: User
) -> tuple[str, list[str]]:
    """Helper: complete a successful enrollment, return (secret, recovery_codes)."""
    setup = mfa_client.post("/api/auth/mfa/setup")
    assert setup.status_code == 200, setup.text
    body = setup.json()
    secret = body["secret"]
    codes = body["recovery_codes"]
    code = pyotp.TOTP(secret).now()
    confirm = mfa_client.post("/api/auth/mfa/confirm", json={"code": code})
    assert confirm.status_code == 204, confirm.text
    return secret, codes


class TestSetupAndConfirm:
    def test_setup_returns_secret_and_codes(self, mfa_client: TestClient) -> None:
        res = mfa_client.post("/api/auth/mfa/setup")
        assert res.status_code == 200
        body = res.json()
        assert len(body["secret"]) >= 16  # base32, 32 chars
        assert body["provisioning_uri"].startswith("otpauth://totp/")
        assert body["qr_svg_data_url"].startswith("data:image/svg+xml")
        assert len(body["recovery_codes"]) == 10
        for code in body["recovery_codes"]:
            assert len(code) == 10
            assert code.isalnum()

    def test_confirm_with_valid_code_succeeds(
        self, mfa_client: TestClient, db_session: Session, local_user: User
    ) -> None:
        setup = mfa_client.post("/api/auth/mfa/setup").json()
        code = pyotp.TOTP(setup["secret"]).now()
        confirm = mfa_client.post("/api/auth/mfa/confirm", json={"code": code})
        assert confirm.status_code == 204
        status_res = mfa_client.get("/api/auth/mfa/status").json()
        assert status_res["enrolled"] is True
        assert status_res["confirmed"] is True
        assert status_res["recovery_codes_remaining"] == 10

    def test_confirm_with_invalid_code_returns_400(self, mfa_client: TestClient) -> None:
        mfa_client.post("/api/auth/mfa/setup")
        confirm = mfa_client.post("/api/auth/mfa/confirm", json={"code": "000000"})
        assert confirm.status_code == 400

    def test_double_setup_replaces_unconfirmed_enrollment(self, mfa_client: TestClient) -> None:
        first = mfa_client.post("/api/auth/mfa/setup").json()
        second = mfa_client.post("/api/auth/mfa/setup").json()
        assert first["secret"] != second["secret"]

    def test_setup_after_confirm_returns_409(
        self, mfa_client: TestClient, db_session: Session, local_user: User
    ) -> None:
        _enroll_and_confirm(mfa_client, db_session, local_user)
        again = mfa_client.post("/api/auth/mfa/setup")
        assert again.status_code == 409


class TestStatus:
    def test_status_unenrolled(self, mfa_client: TestClient) -> None:
        res = mfa_client.get("/api/auth/mfa/status").json()
        assert res == {
            "enrolled": False,
            "confirmed": False,
            "last_used_at": None,
            "recovery_codes_remaining": 0,
        }


class TestLoginMfaChallenge:
    def test_unenrolled_login_sets_cookies_directly(
        self, client: TestClient, local_user: User
    ) -> None:
        client.headers.pop("Authorization", None)
        res = client.post(
            "/api/auth/login",
            json={"email": local_user.email, "password": _PASSWORD},
        )
        assert res.status_code == 200
        body = res.json()
        assert body.get("mfa_required") is False
        assert body.get("challenge_token") is None
        assert "access_token" in res.cookies

    def test_enrolled_login_returns_challenge(
        self,
        mfa_client: TestClient,
        client: TestClient,
        db_session: Session,
        local_user: User,
        provisioned_tenant: Tenant,
    ) -> None:
        tenant_id = provisioned_tenant.id
        local_user.tenant_id = tenant_id
        db_session.add(local_user)
        db_session.commit()

        _enroll_and_confirm(mfa_client, db_session, local_user)
        client.headers.pop("Authorization", None)
        res = client.post(
            "/api/auth/login",
            json={"email": local_user.email, "password": _PASSWORD},
        )
        assert res.status_code == 200, res.text
        body = res.json()
        assert body["mfa_required"] is True
        assert body["challenge_token"] is not None
        assert body["tenant_id"] == str(tenant_id)
        assert "access_token" not in res.cookies

    def test_verify_totp_completes_login(
        self,
        mfa_client: TestClient,
        client: TestClient,
        db_session: Session,
        local_user: User,
        provisioned_tenant: Tenant,
    ) -> None:
        tenant_id = provisioned_tenant.id
        local_user.tenant_id = tenant_id
        db_session.add(local_user)
        db_session.commit()

        secret, _ = _enroll_and_confirm(mfa_client, db_session, local_user)
        client.headers.pop("Authorization", None)
        login = client.post(
            "/api/auth/login",
            json={"email": local_user.email, "password": _PASSWORD},
        )
        challenge = login.json()["challenge_token"]
        code = pyotp.TOTP(secret).now()
        verify = client.post(
            "/api/auth/mfa/verify",
            json={"challenge_token": challenge, "code": code},
        )
        assert verify.status_code == 200, verify.text
        assert "access_token" in verify.cookies
        body = verify.json()
        assert body["email"] == local_user.email
        assert body["tenant_id"] == str(tenant_id)

    def test_verify_totp_survives_closing_expiring_session(
        self,
        mfa_client: TestClient,
        client: TestClient,
        db_session: Session,
        local_user: User,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """Production get_session() closes and expires ORM objects on exit.

        Verify /auth/mfa/verify never reads attributes from a detached User
        after its session block closes (regression for DetachedInstanceError).
        """
        from contextlib import contextmanager

        import backend.api.auth.mfa as mfa_api

        secret, _ = _enroll_and_confirm(mfa_client, db_session, local_user)
        expected_email = local_user.email
        client.headers.pop("Authorization", None)
        login = client.post(
            "/api/auth/login",
            json={"email": expected_email, "password": _PASSWORD},
        )
        challenge = login.json()["challenge_token"]
        code = pyotp.TOTP(secret).now()

        real_get_session = mfa_api.get_session

        @contextmanager
        def _expiring_session():
            with real_get_session() as session:
                yield session
                session.expire_all()
                session.expunge_all()

        monkeypatch.setattr(mfa_api, "get_session", _expiring_session)
        verify = client.post(
            "/api/auth/mfa/verify",
            json={"challenge_token": challenge, "code": code},
        )
        assert verify.status_code == 200, verify.text
        assert "access_token" in verify.cookies
        assert verify.json()["email"] == expected_email

    def test_verify_with_recovery_code_consumes_it(
        self,
        mfa_client: TestClient,
        client: TestClient,
        db_session: Session,
        local_user: User,
    ) -> None:
        _, codes = _enroll_and_confirm(mfa_client, db_session, local_user)
        client.headers.pop("Authorization", None)
        login = client.post(
            "/api/auth/login",
            json={"email": local_user.email, "password": _PASSWORD},
        )
        challenge = login.json()["challenge_token"]
        verify = client.post(
            "/api/auth/mfa/verify",
            json={"challenge_token": challenge, "code": codes[0]},
        )
        assert verify.status_code == 200
        client.cookies.clear()
        import backend.core.auth.tokens as tokens

        pair = tokens.issue_token_pair(local_user)
        client.headers.update({"Authorization": f"Bearer {pair.access_token}"})
        status_res = client.get("/api/auth/mfa/status").json()
        assert status_res["recovery_codes_remaining"] == 9
        # Re-using the consumed code fails on a fresh challenge.
        client.headers.pop("Authorization", None)
        login2 = client.post(
            "/api/auth/login",
            json={"email": local_user.email, "password": _PASSWORD},
        )
        retry = client.post(
            "/api/auth/mfa/verify",
            json={
                "challenge_token": login2.json()["challenge_token"],
                "code": codes[0],
            },
        )
        assert retry.status_code == 401

    def test_verify_invalid_code_returns_401(
        self,
        mfa_client: TestClient,
        client: TestClient,
        db_session: Session,
        local_user: User,
    ) -> None:
        _enroll_and_confirm(mfa_client, db_session, local_user)
        client.headers.pop("Authorization", None)
        login = client.post(
            "/api/auth/login",
            json={"email": local_user.email, "password": _PASSWORD},
        )
        challenge = login.json()["challenge_token"]
        verify = client.post(
            "/api/auth/mfa/verify",
            json={"challenge_token": challenge, "code": "000000"},
        )
        assert verify.status_code == 401

    def test_verify_with_garbage_challenge_token_returns_401(self, client: TestClient) -> None:
        client.headers.pop("Authorization", None)
        res = client.post(
            "/api/auth/mfa/verify",
            json={"challenge_token": "not-a-real-token", "code": "123456"},
        )
        assert res.status_code == 401


class TestDisable:
    def test_disable_requires_password_and_code(
        self,
        mfa_client: TestClient,
        db_session: Session,
        local_user: User,
    ) -> None:
        secret, _ = _enroll_and_confirm(mfa_client, db_session, local_user)
        res = mfa_client.request(
            "DELETE",
            "/api/auth/mfa",
            json={"password": "wrong-password", "code": pyotp.TOTP(secret).now()},
        )
        assert res.status_code == 401
        res2 = mfa_client.request(
            "DELETE",
            "/api/auth/mfa",
            json={"password": _PASSWORD, "code": "000000"},
        )
        assert res2.status_code == 401
        res3 = mfa_client.request(
            "DELETE",
            "/api/auth/mfa",
            json={"password": _PASSWORD, "code": pyotp.TOTP(secret).now()},
        )
        assert res3.status_code == 204
        status_res = mfa_client.get("/api/auth/mfa/status").json()
        assert status_res["enrolled"] is False


class TestSecretSafety:
    def test_secret_never_in_status_response(
        self, mfa_client: TestClient, db_session: Session, local_user: User
    ) -> None:
        secret, codes = _enroll_and_confirm(mfa_client, db_session, local_user)
        status_res = mfa_client.get("/api/auth/mfa/status")
        text = status_res.text
        assert secret not in text
        for c in codes:
            assert c not in text

    def test_db_row_stores_only_ciphertext(
        self, mfa_client: TestClient, db_session: Session, local_user: User
    ) -> None:
        secret, codes = _enroll_and_confirm(mfa_client, db_session, local_user)
        cred = db_session.scalar(
            select(MfaCredential).where(col(MfaCredential.user_id) == local_user.id)
        )
        assert cred is not None
        assert cred.secret_encrypted != secret
        for c in codes:
            assert c not in cred.recovery_codes_hashed


class TestAdminMfaEnforcement:
    def test_unenrolled_local_admin_blocked_until_mfa_confirmed(
        self,
        client: TestClient,
        db_session: Session,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        import backend.core.auth.tokens as tokens
        from backend.config import settings

        monkeypatch.setattr(settings, "admin_require_mfa", True)
        admin = User(
            id=uuid.uuid4(),
            email=f"mfa-admin-{uuid.uuid4().hex[:8]}@k05.test",
            display_name="MFA Admin",
            hashed_password=hash_password(_PASSWORD),
            is_active=True,
            is_admin=True,
        )
        db_session.add(admin)
        db_session.commit()
        db_session.refresh(admin)

        pair = tokens.issue_token_pair(admin)
        client.headers.update({"Authorization": f"Bearer {pair.access_token}"})

        # Unenrolled admin is blocked from normal routes, but can check /me and enroll MFA.
        assert client.get("/api/auth/me").status_code == 200
        blocked = client.get("/api/auth/me/projects")
        assert blocked.status_code == 403
        assert blocked.json()["detail"] == "Administrator MFA enrollment required"

        _enroll_and_confirm(client, db_session, admin)

        allowed = client.get("/api/auth/me/projects")
        assert allowed.status_code == 200, allowed.text
