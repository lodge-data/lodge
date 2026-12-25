"""Entra token validation: who may have issued a sign-in or a service token."""

from __future__ import annotations

import time
from typing import Any

import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa

from backend.core.auth.microsoft import entra_tokens
from backend.core.auth.microsoft.entra_tokens import (
    PERSONAL_ACCOUNT_TENANT_ID,
    EntraTokenError,
    validate_service_token,
    validate_signin_id_token,
)

pytestmark = pytest.mark.unit

CLIENT_ID = "11111111-1111-1111-1111-111111111111"
WORK_TENANT = "22222222-2222-2222-2222-222222222222"
PUBLISHER_TENANT = "33333333-3333-3333-3333-333333333333"
MARKETPLACE_APP = "20e940b3-4c77-4b0b-9a53-9e16a1b010a7"
OFFER_APP = "44444444-4444-4444-4444-444444444444"
NONCE = "nonce-value"

_KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)
_OTHER_KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)


@pytest.fixture(autouse=True)
def _local_signing_key(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(entra_tokens, "_signing_key", lambda token: _KEY.public_key())


def _sign(claims: dict[str, Any], key: Any = _KEY) -> str:
    now = int(time.time())
    return jwt.encode({"iat": now, "exp": now + 600, **claims}, key, algorithm="RS256")


def _id_token(tenant: str = WORK_TENANT, **overrides: Any) -> str:
    claims: dict[str, Any] = {
        "iss": f"https://login.microsoftonline.com/{tenant}/v2.0",
        "aud": CLIENT_ID,
        "tid": tenant,
        "oid": "object-1",
        "nonce": NONCE,
        "name": "Dana Ruiz",
        "email": "Dana@Plant.example",
    }
    claims.update(overrides)
    return _sign({k: v for k, v in claims.items() if v is not None})


def test_work_account_with_verified_domain_carries_its_email() -> None:
    identity = validate_signin_id_token(_id_token(xms_edov=True), client_id=CLIENT_ID, nonce=NONCE)
    assert identity.subject == f"{WORK_TENANT}:object-1"
    assert identity.verified_email == "dana@plant.example"
    assert identity.display_name == "Dana Ruiz"


def test_work_account_email_without_domain_proof_is_not_verified() -> None:
    identity = validate_signin_id_token(_id_token(), client_id=CLIENT_ID, nonce=NONCE)
    assert identity.email == "dana@plant.example"
    assert identity.verified_email is None


def test_personal_account_email_is_verified() -> None:
    identity = validate_signin_id_token(
        _id_token(PERSONAL_ACCOUNT_TENANT_ID), client_id=CLIENT_ID, nonce=NONCE
    )
    assert identity.verified_email == "dana@plant.example"


@pytest.mark.parametrize(
    ("token", "nonce"),
    [
        (_id_token(iss=f"https://login.microsoftonline.com/{PUBLISHER_TENANT}/v2.0"), NONCE),
        (_id_token(aud="another-app"), NONCE),
        (_id_token(), "another-nonce"),
        (_id_token(oid=None), NONCE),
        (_id_token(exp=int(time.time()) - 3600), NONCE),
    ],
    ids=["issuer-from-other-tenant", "wrong-audience", "wrong-nonce", "no-object-id", "expired"],
)
def test_untrustworthy_id_tokens_are_refused(token: str, nonce: str) -> None:
    with pytest.raises(EntraTokenError):
        validate_signin_id_token(token, client_id=CLIENT_ID, nonce=nonce)


def test_token_signed_by_another_key_is_refused() -> None:
    claims = {
        "iss": f"https://login.microsoftonline.com/{WORK_TENANT}/v2.0",
        "aud": CLIENT_ID,
        "tid": WORK_TENANT,
        "oid": "object-1",
        "nonce": NONCE,
    }
    with pytest.raises(EntraTokenError):
        validate_signin_id_token(_sign(claims, _OTHER_KEY), client_id=CLIENT_ID, nonce=NONCE)


def _service_token(**overrides: Any) -> str:
    claims: dict[str, Any] = {
        "iss": f"https://sts.windows.net/{PUBLISHER_TENANT}/",
        "aud": OFFER_APP,
        "tid": PUBLISHER_TENANT,
        "appid": MARKETPLACE_APP,
    }
    claims.update(overrides)
    return _sign({k: v for k, v in claims.items() if v is not None})


@pytest.mark.parametrize(
    "token",
    [
        _service_token(),
        _service_token(
            iss=f"https://login.microsoftonline.com/{PUBLISHER_TENANT}/v2.0",
            appid=None,
            azp=MARKETPLACE_APP,
        ),
    ],
    ids=["v1", "v2"],
)
def test_marketplace_service_tokens_are_accepted(token: str) -> None:
    claims = validate_service_token(
        token, audience=OFFER_APP, tenant_id=PUBLISHER_TENANT, caller_app_id=MARKETPLACE_APP
    )
    assert claims["tid"] == PUBLISHER_TENANT


@pytest.mark.parametrize(
    "token",
    [
        _service_token(tid=WORK_TENANT),
        _service_token(iss=f"https://sts.windows.net/{WORK_TENANT}/"),
        _service_token(appid="some-other-app"),
        _service_token(aud="another-offer"),
    ],
    ids=["other-tenant", "other-issuer", "other-caller", "other-audience"],
)
def test_service_tokens_from_anyone_else_are_refused(token: str) -> None:
    with pytest.raises(EntraTokenError):
        validate_service_token(
            token, audience=OFFER_APP, tenant_id=PUBLISHER_TENANT, caller_app_id=MARKETPLACE_APP
        )
