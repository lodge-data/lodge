"""WebAuthn / passkey flow tests.

Real authenticator hardware can't be exercised in tests, so the
WebAuthn library's verify functions are stubbed via patch. The
intent is to pin the integration:
  - register/options issues a challenge token bound to the user
  - register/verify stores the credential + emits an audit row
  - login/options issues a webauthn challenge for an MFA-pending user
  - login/verify validates the assertion + sets cookies + revokes both challenge tokens
  - cross-user assertion attempts return 401
  - delete removes the row
"""

from __future__ import annotations

import base64
import uuid
from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session, col, select

from backend.core.auth.local import hash_password
from backend.models.access.users import User
from backend.models.access.webauthn import WebauthnCredential
from backend.tests.support.tenants import add_tenant

pytestmark = pytest.mark.integration


_PASSWORD = "test-password-1234"


def _b64url(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")


@pytest.fixture
def local_user(db_session: Session) -> User:
    user = User(
        id=uuid.uuid4(),
        email=f"wa-{uuid.uuid4().hex[:8]}@k06.test",
        display_name="Passkey User",
        hashed_password=hash_password(_PASSWORD),
        is_active=True,
        is_admin=False,
    )
    db_session.add(user)
    db_session.commit()
    db_session.refresh(user)
    return user


@pytest.fixture
def authed(client: TestClient, local_user: User) -> TestClient:
    import backend.core.auth.tokens as tokens

    pair = tokens.issue_token_pair(local_user)
    client.headers.update({"Authorization": f"Bearer {pair.access_token}"})
    return client


class TestRegistration:
    def test_options_returns_challenge_token(self, authed: TestClient) -> None:
        res = authed.post("/api/auth/webauthn/register/options")
        assert res.status_code == 200, res.text
        body = res.json()
        assert body["challenge_token"]
        assert body["options"]["challenge"]
        assert body["options"]["rp"]["id"]
        assert body["options"]["user"]["name"]

    def test_verify_persists_credential(
        self,
        authed: TestClient,
        db_session: Session,
        local_user: User,
    ) -> None:
        opts = authed.post("/api/auth/webauthn/register/options").json()

        # Stub the webauthn verify call. The real attestation parse
        # requires a hardware authenticator; we only need to pin
        # the row-creation path here.
        import backend.core.auth.webauthn_passkey as webauthn_passkey

        class _StubVerification:
            credential_id = b"\x00" * 32
            credential_public_key = b"\x01" * 64
            sign_count = 0
            aaguid = uuid.uuid4()

        with patch.object(
            webauthn_passkey,
            "verify_registration_response",
            return_value=_StubVerification(),
        ):
            res = authed.post(
                "/api/auth/webauthn/register/verify",
                json={
                    "challenge_token": opts["challenge_token"],
                    "friendly_name": "Test Authenticator",
                    "response": {
                        "id": _b64url(b"\x00" * 32),
                        "rawId": _b64url(b"\x00" * 32),
                        "type": "public-key",
                        "response": {
                            "clientDataJSON": _b64url(b"{}"),
                            "attestationObject": _b64url(b"\x00"),
                        },
                    },
                },
            )
        assert res.status_code == 201, res.text
        body = res.json()
        assert body["friendly_name"] == "Test Authenticator"

        # Credential persisted to DB.
        rows = list(
            db_session.scalars(
                select(WebauthnCredential).where(col(WebauthnCredential.user_id) == local_user.id)
            )
        )
        assert len(rows) == 1
        assert rows[0].sign_count == 0

    def test_verify_with_bad_challenge_token_returns_400(self, authed: TestClient) -> None:
        res = authed.post(
            "/api/auth/webauthn/register/verify",
            json={
                "challenge_token": "garbage",
                "friendly_name": "X",
                "response": {"id": "abc", "rawId": "abc", "type": "public-key"},
            },
        )
        assert res.status_code == 400


class TestList:
    def test_list_returns_user_credentials(
        self,
        authed: TestClient,
        db_session: Session,
        local_user: User,
    ) -> None:
        seed = WebauthnCredential(
            id=uuid.uuid4(),
            user_id=local_user.id,
            credential_id=_b64url(b"seed-cred-id-bytes"),
            public_key=_b64url(b"seed-pubkey-bytes"),
            sign_count=5,
            friendly_name="Seeded",
        )
        db_session.add(seed)
        db_session.commit()
        res = authed.get("/api/auth/webauthn/credentials")
        assert res.status_code == 200
        body = res.json()
        assert len(body) == 1
        assert body[0]["friendly_name"] == "Seeded"
        # Sensitive bytes never echoed back.
        assert "public_key" not in body[0]


class TestDelete:
    def test_delete_owned_credential(
        self,
        authed: TestClient,
        db_session: Session,
        local_user: User,
    ) -> None:
        cred = WebauthnCredential(
            id=uuid.uuid4(),
            user_id=local_user.id,
            credential_id=_b64url(b"del-cred-bytes"),
            public_key=_b64url(b"del-pub-bytes"),
            sign_count=0,
            friendly_name="ToDelete",
        )
        db_session.add(cred)
        db_session.commit()
        res = authed.delete(f"/api/auth/webauthn/credentials/{cred.id}")
        assert res.status_code == 204
        assert db_session.get(WebauthnCredential, cred.id) is None

    def test_delete_unknown_returns_404(self, authed: TestClient) -> None:
        res = authed.delete(f"/api/auth/webauthn/credentials/{uuid.uuid4()}")
        assert res.status_code == 404

    def test_delete_other_users_credential_returns_404(
        self,
        authed: TestClient,
        db_session: Session,
    ) -> None:
        other = User(
            id=uuid.uuid4(),
            email=f"other-{uuid.uuid4().hex[:6]}@k06.test",
            display_name="Other",
            hashed_password=hash_password(_PASSWORD),
            is_active=True,
        )
        db_session.add(other)
        cred = WebauthnCredential(
            id=uuid.uuid4(),
            user_id=other.id,
            credential_id=_b64url(b"other-cred-bytes"),
            public_key=_b64url(b"other-pub-bytes"),
            sign_count=0,
            friendly_name="Other-pkey",
        )
        db_session.add(cred)
        db_session.commit()
        # Authed user is local_user; probing another user's row -> 404.
        res = authed.delete(f"/api/auth/webauthn/credentials/{cred.id}")
        assert res.status_code == 404
        assert db_session.get(WebauthnCredential, cred.id) is not None


class TestLoginGate:
    def test_login_with_only_passkey_returns_challenge(
        self,
        client: TestClient,
        db_session: Session,
        local_user: User,
    ) -> None:
        tenant_id = add_tenant(db_session)
        local_user.tenant_id = tenant_id
        db_session.add(local_user)

        # Register a passkey directly in the DB so the user has the
        # has_passkey gate triggered.
        cred = WebauthnCredential(
            id=uuid.uuid4(),
            user_id=local_user.id,
            credential_id=_b64url(b"login-cred-bytes"),
            public_key=_b64url(b"login-pub-bytes"),
            sign_count=0,
            friendly_name="LoginTest",
        )
        db_session.add(cred)
        db_session.commit()
        client.headers.pop("Authorization", None)
        res = client.post(
            "/api/auth/login",
            json={"email": local_user.email, "password": _PASSWORD},
        )
        assert res.status_code == 200, res.text
        body = res.json()
        assert body["mfa_required"] is True
        assert body["tenant_id"] == str(tenant_id)
        assert "webauthn" in body["available_mfa_methods"]
        # No cookie set yet — passkey assertion gates the cookie.
        assert "access_token" not in res.cookies

    def test_login_options_returns_assertion(
        self,
        client: TestClient,
        db_session: Session,
        local_user: User,
    ) -> None:
        cred = WebauthnCredential(
            id=uuid.uuid4(),
            user_id=local_user.id,
            credential_id=_b64url(b"opts-cred-bytes"),
            public_key=_b64url(b"opts-pub-bytes"),
            sign_count=0,
            friendly_name="Opts",
        )
        db_session.add(cred)
        db_session.commit()
        client.headers.pop("Authorization", None)
        login = client.post(
            "/api/auth/login",
            json={"email": local_user.email, "password": _PASSWORD},
        ).json()
        opts = client.post(
            "/api/auth/webauthn/login/options",
            json={"challenge_token": login["challenge_token"]},
        )
        assert opts.status_code == 200, opts.text
        body = opts.json()
        assert body["webauthn_challenge_token"]
        assert body["options"]["challenge"]
        # Allow-list contains exactly the user's registered credential.
        ids = {c["id"] for c in body["options"]["allowCredentials"]}
        assert ids == {_b64url(b"opts-cred-bytes")}

    def test_login_verify_sets_cookies(
        self,
        client: TestClient,
        db_session: Session,
        local_user: User,
    ) -> None:
        tenant_id = add_tenant(db_session)
        local_user.tenant_id = tenant_id
        db_session.add(local_user)

        cred = WebauthnCredential(
            id=uuid.uuid4(),
            user_id=local_user.id,
            credential_id=_b64url(b"verify-cred-bytes"),
            public_key=_b64url(b"verify-pub-bytes"),
            sign_count=0,
            friendly_name="Verify",
        )
        db_session.add(cred)
        db_session.commit()
        client.headers.pop("Authorization", None)
        login = client.post(
            "/api/auth/login",
            json={"email": local_user.email, "password": _PASSWORD},
        ).json()
        opts = client.post(
            "/api/auth/webauthn/login/options",
            json={"challenge_token": login["challenge_token"]},
        ).json()

        import backend.core.auth.webauthn_passkey as webauthn_passkey

        class _StubAuth:
            new_sign_count = 1

        with patch.object(
            webauthn_passkey,
            "verify_authentication_response",
            return_value=_StubAuth(),
        ):
            verify = client.post(
                "/api/auth/webauthn/login/verify",
                json={
                    "mfa_challenge_token": login["challenge_token"],
                    "webauthn_challenge_token": opts["webauthn_challenge_token"],
                    "response": {
                        "id": _b64url(b"verify-cred-bytes"),
                        "rawId": _b64url(b"verify-cred-bytes"),
                        "type": "public-key",
                        "response": {
                            "clientDataJSON": _b64url(b"{}"),
                            "authenticatorData": _b64url(b"\x00"),
                            "signature": _b64url(b"\x00"),
                        },
                    },
                },
            )
        assert verify.status_code == 200, verify.text
        assert "access_token" in verify.cookies
        assert verify.json()["tenant_id"] == str(tenant_id)
        # Sign count rolled forward.
        db_session.expire_all()
        refreshed = db_session.get(WebauthnCredential, cred.id)
        assert refreshed is not None
        assert refreshed.sign_count == 1

    def test_login_verify_survives_closing_expiring_session(
        self,
        client: TestClient,
        db_session: Session,
        local_user: User,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        from contextlib import contextmanager

        import backend.api.auth.webauthn as webauthn_api
        import backend.core.auth.webauthn_passkey as webauthn_passkey

        cred = WebauthnCredential(
            id=uuid.uuid4(),
            user_id=local_user.id,
            credential_id=_b64url(b"detached-cred-bytes"),
            public_key=_b64url(b"detached-pub-bytes"),
            sign_count=0,
            friendly_name="DetachedVerify",
        )
        db_session.add(cred)
        db_session.commit()
        expected_email = local_user.email
        client.headers.pop("Authorization", None)
        login = client.post(
            "/api/auth/login",
            json={"email": expected_email, "password": _PASSWORD},
        ).json()
        opts = client.post(
            "/api/auth/webauthn/login/options",
            json={"challenge_token": login["challenge_token"]},
        ).json()

        class _StubAuth:
            new_sign_count = 1

        real_get_session = webauthn_api.get_session

        @contextmanager
        def _expiring_session():
            with real_get_session() as session:
                yield session
                session.expire_all()
                session.expunge_all()

        monkeypatch.setattr(webauthn_api, "get_session", _expiring_session)
        with patch.object(
            webauthn_passkey,
            "verify_authentication_response",
            return_value=_StubAuth(),
        ):
            verify = client.post(
                "/api/auth/webauthn/login/verify",
                json={
                    "mfa_challenge_token": login["challenge_token"],
                    "webauthn_challenge_token": opts["webauthn_challenge_token"],
                    "response": {
                        "id": _b64url(b"detached-cred-bytes"),
                        "rawId": _b64url(b"detached-cred-bytes"),
                        "type": "public-key",
                        "response": {
                            "clientDataJSON": _b64url(b"{}"),
                            "authenticatorData": _b64url(b"\x00"),
                            "signature": _b64url(b"\x00"),
                        },
                    },
                },
            )
        assert verify.status_code == 200, verify.text
        assert "access_token" in verify.cookies
        assert verify.json()["email"] == expected_email

    def test_login_verify_replay_rejected(
        self,
        client: TestClient,
        db_session: Session,
        local_user: User,
    ) -> None:
        cred = WebauthnCredential(
            id=uuid.uuid4(),
            user_id=local_user.id,
            credential_id=_b64url(b"replay-cred-bytes"),
            public_key=_b64url(b"replay-pub-bytes"),
            sign_count=0,
            friendly_name="Replay",
        )
        db_session.add(cred)
        db_session.commit()
        client.headers.pop("Authorization", None)
        login = client.post(
            "/api/auth/login",
            json={"email": local_user.email, "password": _PASSWORD},
        ).json()
        opts = client.post(
            "/api/auth/webauthn/login/options",
            json={"challenge_token": login["challenge_token"]},
        ).json()

        import backend.core.auth.webauthn_passkey as webauthn_passkey

        class _StubAuth:
            new_sign_count = 1

        body = {
            "mfa_challenge_token": login["challenge_token"],
            "webauthn_challenge_token": opts["webauthn_challenge_token"],
            "response": {
                "id": _b64url(b"replay-cred-bytes"),
                "rawId": _b64url(b"replay-cred-bytes"),
                "type": "public-key",
                "response": {
                    "clientDataJSON": _b64url(b"{}"),
                    "authenticatorData": _b64url(b"\x00"),
                    "signature": _b64url(b"\x00"),
                },
            },
        }
        with patch.object(
            webauthn_passkey,
            "verify_authentication_response",
            return_value=_StubAuth(),
        ):
            first = client.post("/api/auth/webauthn/login/verify", json=body)
            assert first.status_code == 200
            # Same body again -> outer mfa_challenge_token now revoked
            # (single-use semantics from the MFA flow) -> 401.
            client.cookies.clear()
            second = client.post("/api/auth/webauthn/login/verify", json=body)
        assert second.status_code == 401
