"""Signing keys, key sets and end-user tokens for public-app sign-in tests.

Stands in for an app owner's identity provider: RSA and P-256 key pairs
generated per test session, their public JWKS, and JWTs signed with them.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import time
from functools import lru_cache
from typing import Any

import jwt
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec, rsa

ISSUER = "https://idp.example.com/"
AUDIENCE = "lodge-app"
SUPABASE_URL = "https://abcdefghijklmnopqrst.supabase.co"
SUPABASE_ISSUER = SUPABASE_URL + "/auth/v1"


@lru_cache(maxsize=None)
def rsa_key(name: str) -> rsa.RSAPrivateKey:
    return rsa.generate_private_key(public_exponent=65537, key_size=2048)


@lru_cache(maxsize=None)
def ec_key(name: str) -> ec.EllipticCurvePrivateKey:
    return ec.generate_private_key(ec.SECP256R1())


def public_jwk(private_key: Any, kid: str, alg: str) -> dict[str, Any]:
    public = private_key.public_key()
    if isinstance(public, rsa.RSAPublicKey):
        jwk = json.loads(jwt.algorithms.RSAAlgorithm.to_jwk(public))
    else:
        jwk = json.loads(jwt.algorithms.ECAlgorithm.to_jwk(public))
    return {**jwk, "kid": kid, "alg": alg, "use": "sig"}


def jwks(*keys: dict[str, Any]) -> dict[str, Any]:
    return {"keys": list(keys)}


def public_pem(private_key: Any) -> bytes:
    return private_key.public_key().public_bytes(
        serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo
    )


def claims(**overrides: Any) -> dict[str, Any]:
    now = int(time.time())
    base: dict[str, Any] = {
        "iss": ISSUER,
        "aud": AUDIENCE,
        "sub": "user-1",
        "iat": now,
        "exp": now + 600,
        "email": "ada@example.com",
        "name": "Ada",
        "role": "owner-internal",
    }
    base.update(overrides)
    return {key: value for key, value in base.items() if value is not None}


def token(
    private_key: Any = None,
    *,
    kid: str = "k1",
    alg: str = "RS256",
    headers: dict[str, Any] | None = None,
    **overrides: Any,
) -> str:
    key = private_key if private_key is not None else rsa_key("primary")
    return jwt.encode(
        claims(**overrides), key, algorithm=alg, headers={"kid": kid, **(headers or {})}
    )


def _b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def raw_token(header: dict[str, Any], payload: dict[str, Any], secret: bytes | None) -> str:
    """A token built by hand, for what a careful library refuses to produce:
    ``alg: none``, or an HMAC keyed with a public key."""

    signing_input = _b64(json.dumps(header).encode()) + "." + _b64(json.dumps(payload).encode())
    if secret is None:
        return signing_input + "."
    digest = hmac.new(secret, signing_input.encode(), hashlib.sha256).digest()
    return signing_input + "." + _b64(digest)


def sign_in_settings(**overrides: Any) -> dict[str, Any]:
    """Access settings verifying :func:`token` with the primary RSA key."""

    settings: dict[str, Any] = {
        "provider": "custom",
        "issuer": ISSUER,
        "audiences": [AUDIENCE],
        "key_source": "jwks",
        "jwks": jwks(public_jwk(rsa_key("primary"), "k1", "RS256")),
        "algorithms": ["RS256"],
        "clock_skew_seconds": 30,
        "sign_in_url": "https://app.example.com/sign-in",
        "embed_origins": ["https://app.example.com"],
        "claims": ["sub", "email", "name"],
    }
    settings.update(overrides)
    return settings


__all__ = [
    "AUDIENCE",
    "ISSUER",
    "SUPABASE_ISSUER",
    "SUPABASE_URL",
    "claims",
    "ec_key",
    "jwks",
    "public_jwk",
    "public_pem",
    "raw_token",
    "rsa_key",
    "sign_in_settings",
    "token",
]
