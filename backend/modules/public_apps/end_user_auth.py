"""Verify the JWT a signed-in public app's user presents.

The token comes from the app owner's identity provider, never from Lodge, and
it admits its user, who is a guest of the app's tenant (``modules.guests``):
what they read comes from their own grants. Verification is complete or the token is refused:

* the raw token is bounded in size and must be a compact JWS before any parsing;
* its ``alg`` must be in the policy's allowlist, which holds only asymmetric
  algorithms unless the publisher explicitly chose a shared secret, so a public
  key can never be used as an HMAC secret and ``none`` is never accepted;
* the signature must verify with a key of the matching type from the policy's
  key source (a ``kid`` it does not name triggers one rate-limited refetch);
* ``iss`` must equal the policy's issuer exactly, ``aud`` must name one of its
  audiences, ``exp`` must be present and in the future, ``nbf`` and ``iat`` must
  not be in the future, all within the policy's clock skew;
* ``sub`` must be a non-empty string.

Every refusal is the same :class:`EndUserTokenInvalid`; the reason is logged
for operators without the token or its claims, and a user is only ever named
in logs by :func:`subject_hash`.
"""

from __future__ import annotations

import hashlib
import logging
import re
from dataclasses import dataclass, field
from typing import Any

import jwt
from cryptography.hazmat.primitives.asymmetric import ec, rsa

from backend.core.connectors.security.crypto import decrypt_string
from backend.modules.public_apps.access import (
    KEY_SOURCE_SHARED_SECRET,
    SHARED_SECRET_ALGORITHMS,
    SignInPolicy,
)
from backend.modules.public_apps.signing_keys import (
    SigningKey,
    SigningKeysUnavailable,
    signing_keys,
)

logger = logging.getLogger(__name__)

#: Longer than any token a mainstream provider issues with ordinary claims,
#: short enough that parsing a hostile one costs nothing.
MAX_TOKEN_CHARS = 8192
MAX_SUBJECT_CHARS = 1024
_COMPACT_JWS = re.compile(r"^[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+$")
_EC_CURVE_BY_ALG = {"ES256": ec.SECP256R1, "ES384": ec.SECP384R1}


class EndUserTokenInvalid(Exception):
    """The token does not admit anyone. The reason is for operator logs only."""


@dataclass(frozen=True)
class EndUser:
    """A verified user of a signed-in public app."""

    subject: str
    #: Names the user in logs and admission lanes without revealing ``sub``.
    subject_hash: str
    #: The token's claims the publication lets the app read.
    claims: dict[str, Any] = field(repr=False)
    #: Every verified claim, for the guest this user is (their verified address,
    #: their name). Never returned to the app: ``claims`` is what the app may read.
    token_claims: dict[str, Any] = field(default_factory=dict, repr=False)


def subject_hash(scope: str, issuer: str, subject: str) -> str:
    return hashlib.sha256(f"{scope}\x00{issuer}\x00{subject}".encode()).hexdigest()[:32]


def bearer_token(authorization: str | None) -> str | None:
    """The token of an ``Authorization: Bearer`` header; ``None`` when there is none."""

    if not authorization:
        return None
    scheme, _, token = authorization.strip().partition(" ")
    if scheme.lower() != "bearer":
        return ""
    return token.strip()


def _key_fits(alg: str, key: Any) -> bool:
    if alg.startswith(("RS", "PS")):
        return isinstance(key, rsa.RSAPublicKey)
    curve = _EC_CURVE_BY_ALG.get(alg)
    return (
        curve is not None
        and isinstance(key, ec.EllipticCurvePublicKey)
        and isinstance(key.curve, curve)
    )


def _verification_key(policy: SignInPolicy, *, scope: str, alg: str, kid: str | None) -> Any:
    if policy.key_source == KEY_SOURCE_SHARED_SECRET:
        if alg not in SHARED_SECRET_ALGORITHMS or policy.shared_secret_encrypted is None:
            raise EndUserTokenInvalid("not a shared-secret algorithm")
        return decrypt_string(policy.shared_secret_encrypted).encode()
    try:
        keys = signing_keys(policy, scope=scope, kid=kid)
    except SigningKeysUnavailable as exc:
        raise EndUserTokenInvalid(f"signing keys unavailable: {exc}") from exc
    candidates: list[SigningKey] = [
        key
        for key in keys
        if (kid is None or key.kid == kid) and key.alg in (None, alg) and _key_fits(alg, key.key)
    ]
    # A token without a kid is accepted only when exactly one key could have signed it.
    if len(candidates) != 1:
        raise EndUserTokenInvalid("no single matching key")
    return candidates[0].key


def verify_end_user_token(policy: SignInPolicy, token: str, *, scope: str) -> EndUser:
    """The user ``token`` admits under ``policy``, or :class:`EndUserTokenInvalid`."""

    if len(token) > MAX_TOKEN_CHARS or not _COMPACT_JWS.fullmatch(token):
        raise EndUserTokenInvalid("malformed or oversized")
    try:
        header = jwt.get_unverified_header(token)
    except jwt.PyJWTError as exc:
        raise EndUserTokenInvalid("unreadable header") from exc
    alg, kid = header.get("alg"), header.get("kid")
    if not isinstance(alg, str) or alg not in policy.algorithms:
        raise EndUserTokenInvalid("algorithm not allowed")
    if kid is not None and not isinstance(kid, str):
        raise EndUserTokenInvalid("kid is not a string")
    if "crit" in header:
        raise EndUserTokenInvalid("critical header extensions are not supported")
    key = _verification_key(policy, scope=scope, alg=alg, kid=kid)
    try:
        claims = jwt.decode(
            token,
            key=key,
            algorithms=[alg],
            audience=list(policy.audiences),
            issuer=policy.issuer,
            leeway=policy.clock_skew_seconds,
            options={
                "require": ["exp", "iss", "aud", "sub"],
                "verify_signature": True,
                "verify_exp": True,
                "verify_nbf": True,
                "verify_iat": True,
                "verify_aud": True,
                "verify_iss": True,
            },
        )
    except jwt.PyJWTError as exc:
        raise EndUserTokenInvalid(type(exc).__name__) from exc
    subject = claims.get("sub")
    # Exact comparison here as well as in the library.
    if claims.get("iss") != policy.issuer:
        raise EndUserTokenInvalid("issuer mismatch")
    if not isinstance(subject, str) or not subject.strip() or len(subject) > MAX_SUBJECT_CHARS:
        raise EndUserTokenInvalid("missing subject")
    return EndUser(
        subject=subject,
        subject_hash=subject_hash(scope, policy.issuer, subject),
        claims={name: claims[name] for name in policy.claims if name in claims},
        token_claims=dict(claims),
    )


__all__ = [
    "MAX_TOKEN_CHARS",
    "EndUser",
    "EndUserTokenInvalid",
    "bearer_token",
    "subject_hash",
    "verify_end_user_token",
]
