"""A stand-in for Google's OpenID provider: discovery, signing keys and token endpoint.

``FakeGoogle`` signs real RS256 ID tokens with a key generated per test and
serves its discovery document, JWKS and token endpoint through respx, so the
production code fetches and verifies exactly as it does against Google.
"""

from __future__ import annotations

import json
import time
from dataclasses import dataclass, field
from typing import Any

import httpx
import jwt
import pytest
import respx
from cryptography.hazmat.primitives.asymmetric import rsa
from sqlmodel import Session

from backend.config import settings
from backend.core.auth.google import signin
from backend.core.db.auth_assertions import provision_auth_assertion_key
from backend.tests.support.database_roles import owner_role

CLIENT_ID = "lodge-test.apps.googleusercontent.com"
CLIENT_SECRET = "google-test-secret"
AUTHORIZE_URL = "https://accounts.google.com/o/oauth2/v2/auth"
TOKEN_URL = "https://oauth2.googleapis.com/token"
JWKS_URL = "https://www.googleapis.com/oauth2/v3/certs"


#: The deployment-wide identity provider of tests that sign in without an organization's own.
DEPLOYMENT_ISSUER = "https://idp.deployment.test"


def trust_deployment_issuer(session: Session, monkeypatch: pytest.MonkeyPatch) -> None:
    """Configure a deployment provider, and tell the database about it as provisioning does."""
    monkeypatch.setattr(settings, "oidc_enabled", True)
    monkeypatch.setattr(settings, "oidc_provider_url", DEPLOYMENT_ISSUER)
    with owner_role(session):
        provision_auth_assertion_key(session.connection())


def _key() -> rsa.RSAPrivateKey:
    return rsa.generate_private_key(public_exponent=65537, key_size=2048)


@dataclass
class FakeGoogle:
    router: respx.MockRouter
    key: rsa.RSAPrivateKey = field(default_factory=_key)
    kid: str = "google-key-1"
    #: The claims the next token exchange signs; tests change them per case.
    claims: dict[str, Any] = field(default_factory=dict)
    token_requests: list[dict[str, str]] = field(default_factory=list)
    jwks_fetches: int = 0
    #: The nonce Lodge sent on the authorize URL; the test copies it before the callback.
    pending_nonce: str = ""

    def jwks(self) -> dict[str, Any]:
        public = json.loads(jwt.algorithms.RSAAlgorithm.to_jwk(self.key.public_key()))
        return {"keys": [{**public, "kid": self.kid, "use": "sig", "alg": "RS256"}]}

    def id_token(self, nonce: str, /, **overrides: Any) -> str:
        now = int(time.time())
        claims = {
            "iss": "https://accounts.google.com",
            "aud": CLIENT_ID,
            "azp": CLIENT_ID,
            "sub": "google-subject-1",
            "email": "dana@gmail.com",
            "email_verified": True,
            "name": "Dana Ruiz",
            "iat": now,
            "exp": now + 3600,
            "nonce": nonce,
            **self.claims,
            **overrides,
        }
        claims = {name: value for name, value in claims.items() if value is not None}
        return jwt.encode(claims, self.key, algorithm="RS256", headers={"kid": self.kid})

    def install(self) -> FakeGoogle:
        self.router.get(signin.DISCOVERY_URL).mock(
            return_value=httpx.Response(
                200,
                json={
                    "issuer": "https://accounts.google.com",
                    "authorization_endpoint": AUTHORIZE_URL,
                    "token_endpoint": TOKEN_URL,
                    "jwks_uri": JWKS_URL,
                },
            )
        )

        def _jwks(_request: httpx.Request) -> httpx.Response:
            self.jwks_fetches += 1
            return httpx.Response(200, json=self.jwks())

        self.router.get(JWKS_URL).mock(side_effect=_jwks)
        self.router.post(TOKEN_URL).mock(side_effect=self._token)
        return self

    def _token(self, request: httpx.Request) -> httpx.Response:
        form = dict(httpx.QueryParams(request.content.decode()))
        self.token_requests.append(form)
        token = self.id_token(self.pending_nonce)
        return httpx.Response(200, json={"id_token": token, "token_type": "Bearer"})


def install_fake_google(monkeypatch: pytest.MonkeyPatch, router: respx.MockRouter) -> FakeGoogle:
    monkeypatch.setattr(settings, "google_signin_client_id", CLIENT_ID)
    monkeypatch.setattr(settings, "google_signin_client_secret", CLIENT_SECRET)
    signin.reset_caches()
    return FakeGoogle(router=router).install()
