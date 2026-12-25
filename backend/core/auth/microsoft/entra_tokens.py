"""Validate tokens Microsoft Entra ID signs: sign-in ID tokens and service tokens.

Both kinds are RS256 JWTs signed with keys published at Entra's common
discovery endpoint. What differs is who may have issued them. A Sign in with
Microsoft ID token comes from whichever Entra tenant the person belongs to, so
its issuer is checked against the tenant named in its own ``tid`` claim. A
service token, such as the bearer token on a Microsoft Marketplace webhook, must
come from one known tenant and one known calling application.
"""

from __future__ import annotations

from dataclasses import dataclass
from functools import lru_cache
from typing import Any

import jwt

#: The signing keys for every Entra tenant and for personal Microsoft accounts.
ENTRA_JWKS_URL = "https://login.microsoftonline.com/common/discovery/v2.0/keys"
#: The ``tid`` of every personal Microsoft account (Outlook.com, Hotmail, Xbox).
PERSONAL_ACCOUNT_TENANT_ID = "9188040d-6c67-4c5b-b112-36a304b66dad"
#: Consumer mail domains Microsoft itself hosts; personal accounts on external
#: domains may outlive mailbox ownership and must not auto-link by email.
_MICROSOFT_MAIL_DOMAINS = frozenset({"outlook.com", "hotmail.com", "live.com", "msn.com"})
_ALGORITHMS = ["RS256"]
_JWKS_LIFESPAN_SECONDS = 24 * 3600
_LEEWAY_SECONDS = 60


class EntraTokenError(ValueError):
    """The token is not one Lodge may accept. The message is safe to log."""


@dataclass(frozen=True)
class MicrosoftIdentity:
    """A person Microsoft authenticated, keyed the way Microsoft keys them.

    ``subject`` is ``<tid>:<oid>``: an Entra object ID is unique only inside
    its tenant, and ``sub`` differs per application, so neither alone is a
    stable identity. ``verified_email`` is set only when Microsoft vouches
    for the address (a personal account, or a work account whose tenant owns
    the email's domain); every other email claim is a display value that the
    account's own administrator could have typed.
    """

    tenant_id: str
    object_id: str
    display_name: str
    email: str | None
    verified_email: str | None

    @property
    def subject(self) -> str:
        return f"{self.tenant_id}:{self.object_id}"

    @property
    def owns_email(self) -> bool:
        """Whether Microsoft controls this mailbox, not merely verified it once."""
        if self.verified_email is None or "@" not in self.verified_email:
            return False
        if self.tenant_id != PERSONAL_ACCOUNT_TENANT_ID:
            return True
        domain = self.verified_email.rsplit("@", 1)[1].lower()
        return domain in _MICROSOFT_MAIL_DOMAINS


@lru_cache(maxsize=1)
def _jwks_client() -> jwt.PyJWKClient:
    return jwt.PyJWKClient(ENTRA_JWKS_URL, cache_keys=True, lifespan=_JWKS_LIFESPAN_SECONDS)


def _signing_key(token: str) -> Any:
    try:
        return _jwks_client().get_signing_key_from_jwt(token).key
    except jwt.PyJWKClientError as exc:
        raise EntraTokenError(f"Entra signing key unavailable: {exc}") from exc
    except jwt.InvalidTokenError as exc:
        raise EntraTokenError(f"Malformed Entra token: {exc}") from exc


def _decode(token: str, *, audience: str, required: list[str]) -> dict[str, Any]:
    try:
        return jwt.decode(
            token,
            _signing_key(token),
            algorithms=_ALGORITHMS,
            audience=audience,
            leeway=_LEEWAY_SECONDS,
            options={"require": ["exp", "iat", "iss", "aud", *required]},
        )
    except jwt.InvalidTokenError as exc:
        raise EntraTokenError(f"Entra token rejected: {exc}") from exc


def _text_claim(claims: dict[str, Any], name: str) -> str | None:
    value = claims.get(name)
    return value.strip() if isinstance(value, str) and value.strip() else None


def validate_signin_id_token(token: str, *, client_id: str, nonce: str) -> MicrosoftIdentity:
    """The identity in a Sign in with Microsoft ID token issued to ``client_id``."""
    claims = _decode(token, audience=client_id, required=["tid", "oid", "nonce"])
    tenant_id = _text_claim(claims, "tid")
    object_id = _text_claim(claims, "oid")
    if tenant_id is None or object_id is None:
        raise EntraTokenError("Entra ID token has no tenant or object ID")
    if claims.get("iss") != f"https://login.microsoftonline.com/{tenant_id}/v2.0":
        raise EntraTokenError("Entra ID token issuer does not match its tenant")
    if claims.get("nonce") != nonce:
        raise EntraTokenError("Entra ID token nonce does not match this sign-in")
    raw_email = _text_claim(claims, "email")
    email = raw_email.lower() if raw_email else None
    # A personal account's email is Microsoft's own; a work account's only
    # when its tenant proved it owns the domain (the ``xms_edov`` claim).
    is_verified = tenant_id == PERSONAL_ACCOUNT_TENANT_ID or claims.get("xms_edov") in (
        True,
        "true",
        "1",
        1,
    )
    name = _text_claim(claims, "name") or (email.split("@")[0] if email else "Microsoft user")
    return MicrosoftIdentity(
        tenant_id=tenant_id,
        object_id=object_id,
        display_name=name,
        email=email,
        verified_email=email if is_verified else None,
    )


def validate_service_token(
    token: str, *, audience: str, tenant_id: str, caller_app_id: str
) -> dict[str, Any]:
    """Claims of an app-to-app token from ``caller_app_id`` in ``tenant_id``.

    Entra issues these as version 1.0 (``sts.windows.net`` issuer, ``appid``)
    or version 2.0 (``login.microsoftonline.com`` issuer, ``azp``) tokens,
    depending on the calling application, so both forms are accepted.
    """
    claims = _decode(token, audience=audience, required=["tid"])
    if claims.get("tid") != tenant_id:
        raise EntraTokenError("Entra service token is from another tenant")
    issuers = {
        f"https://sts.windows.net/{tenant_id}/",
        f"https://login.microsoftonline.com/{tenant_id}/v2.0",
    }
    if claims.get("iss") not in issuers:
        raise EntraTokenError("Entra service token issuer does not match the tenant")
    if (claims.get("appid") or claims.get("azp")) != caller_app_id:
        raise EntraTokenError("Entra service token is from another application")
    return claims


__all__ = [
    "ENTRA_JWKS_URL",
    "PERSONAL_ACCOUNT_TENANT_ID",
    "EntraTokenError",
    "MicrosoftIdentity",
    "validate_service_token",
    "validate_signin_id_token",
]
