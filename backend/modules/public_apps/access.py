"""Who may open a published app: anyone with its link, the app's own signed-in
users, invited guests, or the people of the app's own organization.

In ``signed_in`` mode the app owner's identity provider (Supabase, Auth0, Clerk,
Firebase, Cognito, any OpenID Connect provider, or their own backend) signs a
JWT for each of their users, and Lodge verifies it on every public request
(``end_user_auth``). Each verified viewer reads through their own access keys and clearances;
an anonymous visitor of a ``link`` publication reads open records only.

Everything here was typed by a publisher, so each value is checked for shape
before it is stored, and :func:`sign_in_policy` re-reads a stored row into the
frozen :class:`SignInPolicy` the verifier uses.
"""

from __future__ import annotations

import hashlib
import json
import uuid
from dataclasses import dataclass, field, fields
from functools import cached_property
from typing import Any

import jwt
from cryptography.hazmat.primitives.asymmetric import ec, rsa
from sqlmodel import Session, col, select

from backend.core.connectors.security.crypto import encrypt_string
from backend.models.workspaces.public_app_access import PublicAppAccessPolicy
from backend.modules.public_apps.access_values import (
    CONTROL_CHARACTERS,
    EMBED_ORIGIN,
    InvalidPublicAppAccess,
    embed_origin,
    https_url,
    string_list,
    text_value,
)
from backend.modules.public_apps.providers import PROVIDER_CUSTOM, validate_provider_input

ACCESS_LINK = "link"
ACCESS_SIGNED_IN = "signed_in"
#: Guests an administrator invited, signed in by a Lodge-issued emailed link.
#: Hosted apps only: the page the link opens is the hosted page.
ACCESS_GUEST_LINK = "guest_link"
#: Members of the app's tenant, signed in to Lodge itself (typically on the
#: tenant's own custom domain). Hosted apps only: the hosted page exchanges the
#: member's Lodge session for a short-lived credential bound to this app.
ACCESS_ORGANIZATION = "organization"
ACCESS_MODES = (ACCESS_LINK, ACCESS_SIGNED_IN, ACCESS_GUEST_LINK, ACCESS_ORGANIZATION)
#: Modes whose credential Lodge itself issues, so no sign-in settings are stored.
LODGE_ISSUED_MODES = (ACCESS_GUEST_LINK, ACCESS_ORGANIZATION)
#: A hosted app's audience until its owner chooses; anonymous is always explicit.
HOSTED_DEFAULT_MODE = ACCESS_ORGANIZATION

#: Asymmetric signatures, the default and the recommendation: only the identity
#: provider holds the private key, so only it can mint tokens.
ALLOWED_ALGORITHMS = ("RS256", "RS384", "RS512", "ES256", "ES384", "PS256")
#: HMAC signatures, accepted only when a publisher explicitly chose a shared
#: secret. Whoever holds that secret can mint tokens. An asymmetric policy never
#: accepts these, so a public key can never be used as an HMAC secret (the
#: algorithm-confusion forgery), and ``none`` is accepted by no policy.
SHARED_SECRET_ALGORITHMS = ("HS256", "HS384", "HS512")

KEY_SOURCE_JWKS_URL = "jwks_url"
KEY_SOURCE_JWKS = "jwks"
KEY_SOURCE_SHARED_SECRET = "shared_secret"
KEY_SOURCES = (KEY_SOURCE_JWKS_URL, KEY_SOURCE_JWKS, KEY_SOURCE_SHARED_SECRET)

MAX_CLOCK_SKEW_SECONDS = 120
DEFAULT_CLOCK_SKEW_SECONDS = 60
DEFAULT_CLAIMS = ("sub", "email", "name")

MAX_ISSUER_CHARS = 2048
MAX_AUDIENCES = 10
MAX_AUDIENCE_CHARS = 512
MAX_EMBED_ORIGINS = 20
MAX_CLAIMS = 32
MAX_JWKS_KEYS = 20
MAX_JWKS_BYTES = 64 * 1024
MIN_RSA_BITS = 2048
#: 256 bits as base64 or more; Supabase's legacy JWT secret is longer.
MIN_SHARED_SECRET_CHARS = 32
MAX_SHARED_SECRET_CHARS = 4096

_CLAIM_NAME_CHARS = frozenset("ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789_.:-")
_PRIVATE_KEY_MEMBERS = frozenset({"d", "p", "q", "dp", "dq", "qi", "oth", "k"})
_EC_CURVES = ("P-256", "P-384")


@dataclass(frozen=True)
class SignInPolicy:
    """How the tokens of a ``signed_in`` app are verified, and what the app sees."""

    provider: str
    provider_input: dict[str, str]
    issuer: str
    audiences: tuple[str, ...]
    key_source: str
    jwks_url: str | None
    jwks: dict[str, Any] | None
    algorithms: tuple[str, ...]
    clock_skew_seconds: int
    sign_in_url: str | None
    embed_origins: tuple[str, ...]
    claims: tuple[str, ...]
    #: Encrypted at rest; decrypted only to check a signature. Never shown.
    shared_secret_encrypted: str | None = field(default=None, repr=False)

    @cached_property
    def key_source_fingerprint(self) -> str:
        """Names the key source: a changed URL, key set or secret misses the old cache entry."""
        if self.key_source == KEY_SOURCE_JWKS_URL:
            source = f"url:{self.jwks_url}"
        elif self.key_source == KEY_SOURCE_JWKS:
            source = f"jwks:{canonical_json(self.jwks)}"
        else:
            source = f"secret:{self.shared_secret_encrypted}"
        return hashlib.sha256(source.encode()).hexdigest()


@dataclass(frozen=True)
class AccessSettings:
    """Validated access settings, ready to store."""

    mode: str
    sign_in: SignInPolicy | None


def canonical_json(value: Any) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"))


def _unique(values: list[str]) -> tuple[str, ...]:
    return tuple(dict.fromkeys(values))


def allowed_algorithms(key_source: str) -> tuple[str, ...]:
    """The only ``alg`` values a policy with this key source may accept."""
    return (
        SHARED_SECRET_ALGORITHMS if key_source == KEY_SOURCE_SHARED_SECRET else ALLOWED_ALGORITHMS
    )


def _audiences(value: Any) -> tuple[str, ...]:
    items = string_list(value, field="Audience", max_items=MAX_AUDIENCES)
    audiences = _unique(
        [text_value(item, field="Audience", max_chars=MAX_AUDIENCE_CHARS) for item in items]
    )
    if not audiences:
        raise InvalidPublicAppAccess("Name at least one audience.")
    return audiences


def _algorithms(value: Any, key_source: str) -> tuple[str, ...]:
    allowed = allowed_algorithms(key_source)
    items = string_list(value, field="Algorithms", max_items=len(allowed))
    for item in items:
        if item not in allowed:
            raise InvalidPublicAppAccess(
                f"Algorithm {item!r} is not allowed with this key source. "
                f"Use one of {', '.join(allowed)}."
            )
    algorithms = _unique(items)
    if not algorithms:
        raise InvalidPublicAppAccess("Allow at least one signing algorithm.")
    return algorithms


def _claims(value: Any) -> tuple[str, ...]:
    items = string_list(value, field="Claims", max_items=MAX_CLAIMS)
    for item in items:
        if (
            not isinstance(item, str)
            or not 0 < len(item) <= 64
            or not set(item) <= _CLAIM_NAME_CHARS
        ):
            raise InvalidPublicAppAccess(f"{item!r} is not a claim name.")
    return _unique(items)


def _clock_skew(value: Any) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise InvalidPublicAppAccess("Clock skew must be a whole number of seconds.")
    if not 0 <= value <= MAX_CLOCK_SKEW_SECONDS:
        raise InvalidPublicAppAccess(
            f"Clock skew must be between 0 and {MAX_CLOCK_SKEW_SECONDS} seconds."
        )
    return value


def public_signing_key(jwk: Any) -> Any:
    """The public key one JWK describes, or :class:`InvalidPublicAppAccess`.

    Only RSA (at least 2048 bits) and EC P-256/P-384 signing keys are usable.
    A JWK carrying private members is refused outright: a private key must never
    be handed to Lodge, and storing one would let Lodge mint tokens.
    """

    if not isinstance(jwk, dict):
        raise InvalidPublicAppAccess("Each key must be a JSON object.")
    if _PRIVATE_KEY_MEMBERS & set(jwk):
        raise InvalidPublicAppAccess(
            "A key contains private key material. Provide only the public keys."
        )
    kty = jwk.get("kty")
    if kty not in ("RSA", "EC"):
        raise InvalidPublicAppAccess(f"Key type {kty!r} is not supported; use RSA or EC keys.")
    if jwk.get("use") not in (None, "sig"):
        raise InvalidPublicAppAccess("A key is marked for encryption, not signing.")
    alg = jwk.get("alg")
    if alg is not None and alg not in ALLOWED_ALGORITHMS:
        raise InvalidPublicAppAccess(f"A key names algorithm {alg!r}, which is not allowed.")
    kid = jwk.get("kid")
    if kid is not None and (not isinstance(kid, str) or not 0 < len(kid) <= 256):
        raise InvalidPublicAppAccess("A key id (kid) must be a string of at most 256 characters.")
    if kty == "EC" and jwk.get("crv") not in _EC_CURVES:
        raise InvalidPublicAppAccess("EC keys must use the P-256 or P-384 curve.")
    try:
        key = jwt.PyJWK(jwk).key
    except (jwt.PyJWKError, jwt.InvalidKeyError, ValueError, TypeError, KeyError) as exc:
        raise InvalidPublicAppAccess("A key could not be read as a public signing key.") from exc
    if isinstance(key, rsa.RSAPublicKey):
        if key.key_size < MIN_RSA_BITS:
            raise InvalidPublicAppAccess(f"RSA keys must be at least {MIN_RSA_BITS} bits.")
    elif not isinstance(key, ec.EllipticCurvePublicKey):
        raise InvalidPublicAppAccess("A key is not a public signing key.")
    return key


def validate_jwks(value: Any) -> dict[str, Any]:
    """A JWKS of public signing keys only, with distinct key ids."""

    if not isinstance(value, dict) or not isinstance(value.get("keys"), list):
        raise InvalidPublicAppAccess('The key set must be a JWKS object: {"keys": [...]}.')
    if len(canonical_json(value)) > MAX_JWKS_BYTES:
        raise InvalidPublicAppAccess(f"The key set exceeds {MAX_JWKS_BYTES} bytes.")
    keys = value["keys"]
    if not keys:
        raise InvalidPublicAppAccess("The key set has no keys.")
    if len(keys) > MAX_JWKS_KEYS:
        raise InvalidPublicAppAccess(f"The key set may hold at most {MAX_JWKS_KEYS} keys.")
    for key in keys:
        public_signing_key(key)
    kids = [key.get("kid") for key in keys if key.get("kid") is not None]
    if len(kids) != len(set(kids)):
        raise InvalidPublicAppAccess("Two keys in the set share a key id (kid).")
    return {"keys": keys}


def shared_secret(value: Any) -> str:
    """A shared HMAC secret as typed: long enough to resist guessing, and exact.

    Not stripped: the signature check compares it byte for byte.
    """

    if not isinstance(value, str) or not value:
        raise InvalidPublicAppAccess("Enter the shared secret.")
    if not MIN_SHARED_SECRET_CHARS <= len(value) <= MAX_SHARED_SECRET_CHARS:
        raise InvalidPublicAppAccess(
            f"The shared secret must be {MIN_SHARED_SECRET_CHARS} to "
            f"{MAX_SHARED_SECRET_CHARS} characters."
        )
    if CONTROL_CHARACTERS.search(value):
        raise InvalidPublicAppAccess(
            "The shared secret may not contain spaces or control characters."
        )
    return value


def _key_source_values(
    raw: dict[str, Any], key_source: Any, stored_secret_encrypted: str | None
) -> tuple[str | None, dict[str, Any] | None, str | None]:
    """The JWKS URL, inline JWKS and encrypted secret of the selected key source."""

    if key_source not in KEY_SOURCES:
        raise InvalidPublicAppAccess("The key source must be jwks_url, jwks or shared_secret.")
    values = {
        KEY_SOURCE_JWKS_URL: raw.get("jwks_url"),
        KEY_SOURCE_JWKS: raw.get("jwks"),
        KEY_SOURCE_SHARED_SECRET: raw.get("shared_secret"),
    }
    if any(value is not None for source, value in values.items() if source != key_source):
        raise InvalidPublicAppAccess("Provide only the key source you selected.")
    if key_source == KEY_SOURCE_JWKS_URL:
        if values[key_source] is None:
            raise InvalidPublicAppAccess("Enter the JWKS URL.")
        return https_url(values[key_source], field="JWKS URL"), None, None
    if key_source == KEY_SOURCE_JWKS:
        if values[key_source] is None:
            raise InvalidPublicAppAccess("Paste the JWKS.")
        return None, validate_jwks(values[key_source]), None
    # Write-only: omitting the secret keeps the stored one; a new value replaces it.
    if values[key_source] is not None:
        return None, None, encrypt_string(shared_secret(values[key_source]))
    if stored_secret_encrypted is None:
        raise InvalidPublicAppAccess("Enter the shared secret.")
    return None, None, stored_secret_encrypted


def validate_sign_in(raw: Any, *, stored_secret_encrypted: str | None) -> SignInPolicy:
    """The sign-in settings a publisher submitted, checked.

    ``stored_secret_encrypted`` is the secret already saved, kept when a
    shared-secret policy is saved again without a new one.
    """

    if not isinstance(raw, dict):
        raise InvalidPublicAppAccess("Sign-in settings are required for signed-in access.")
    provider = raw.get("provider", PROVIDER_CUSTOM)
    provider_input = validate_provider_input(provider, raw.get("provider_input", {}))
    key_source = raw.get("key_source", KEY_SOURCE_JWKS_URL)
    jwks_url, jwks, secret_encrypted = _key_source_values(raw, key_source, stored_secret_encrypted)
    default_algorithms = list(allowed_algorithms(key_source)[:1])
    sign_in_url = raw.get("sign_in_url")
    origins = string_list(
        raw.get("embed_origins", []), field="Embed origins", max_items=MAX_EMBED_ORIGINS
    )
    return SignInPolicy(
        provider=provider,
        provider_input=provider_input,
        issuer=text_value(raw.get("issuer"), field="Issuer", max_chars=MAX_ISSUER_CHARS),
        audiences=_audiences(raw.get("audiences")),
        key_source=key_source,
        jwks_url=jwks_url,
        jwks=jwks,
        algorithms=_algorithms(raw.get("algorithms", default_algorithms), key_source),
        clock_skew_seconds=_clock_skew(raw.get("clock_skew_seconds", DEFAULT_CLOCK_SKEW_SECONDS)),
        sign_in_url=(
            https_url(sign_in_url, field="Sign-in URL") if sign_in_url is not None else None
        ),
        embed_origins=_unique([embed_origin(item) for item in origins]),
        claims=_claims(raw.get("claims", list(DEFAULT_CLAIMS))),
        shared_secret_encrypted=secret_encrypted,
    )


def validate_access(
    mode: Any, sign_in: Any, *, stored_secret_encrypted: str | None = None
) -> AccessSettings:
    if mode not in ACCESS_MODES:
        raise InvalidPublicAppAccess(
            "Access must be 'link', 'signed_in', 'guest_link' or 'organization'."
        )
    if mode == ACCESS_LINK or mode in LODGE_ISSUED_MODES:
        if sign_in is not None:
            raise InvalidPublicAppAccess(
                "Anyone-with-the-link, Lodge sign-in link and organization access take no "
                "sign-in settings."
            )
        return AccessSettings(mode=mode, sign_in=None)
    return AccessSettings(
        mode=ACCESS_SIGNED_IN,
        sign_in=validate_sign_in(sign_in, stored_secret_encrypted=stored_secret_encrypted),
    )


def sign_in_policy(row: PublicAppAccessPolicy | None) -> SignInPolicy | None:
    """The verifier's view of a stored policy; ``None`` for anyone-with-the-link."""

    if row is None or row.mode != ACCESS_SIGNED_IN or row.issuer is None:
        return None
    allowed = allowed_algorithms(row.key_source)
    return SignInPolicy(
        provider=row.provider,
        provider_input=dict(row.provider_input or {}),
        issuer=row.issuer,
        audiences=tuple(row.audiences),
        key_source=row.key_source,
        jwks_url=row.jwks_url,
        jwks=row.jwks,
        # Re-checked on read: a policy can only ever narrow to its key source.
        algorithms=tuple(a for a in row.algorithms if a in allowed),
        clock_skew_seconds=min(max(row.clock_skew_seconds, 0), MAX_CLOCK_SKEW_SECONDS),
        sign_in_url=row.sign_in_url,
        # Re-checked on read: these are written into a response header.
        embed_origins=tuple(o for o in row.embed_origins if EMBED_ORIGIN.fullmatch(o)),
        claims=tuple(row.claims),
        shared_secret_encrypted=row.shared_secret_encrypted,
    )


def _policy_columns(policy: SignInPolicy) -> dict[str, Any]:
    """A policy's stored columns: its fields are named after them."""
    return {
        f.name: list(value) if isinstance(value, tuple) else value
        for f in fields(SignInPolicy)
        for value in [getattr(policy, f.name)]
    }


#: What an anyone-with-the-link policy stores: no sign-in settings at all.
_LINK_COLUMNS: dict[str, Any] = {
    "provider": PROVIDER_CUSTOM,
    "provider_input": {},
    "issuer": None,
    "audiences": [],
    "key_source": KEY_SOURCE_JWKS_URL,
    "jwks_url": None,
    "jwks": None,
    "algorithms": list(ALLOWED_ALGORITHMS[:1]),
    "clock_skew_seconds": DEFAULT_CLOCK_SKEW_SECONDS,
    "sign_in_url": None,
    "embed_origins": [],
    "claims": list(DEFAULT_CLAIMS),
    "shared_secret_encrypted": None,
}


@dataclass(frozen=True)
class AccessOwner:
    """The app a policy governs: a hosted app (by workspace) or an external app."""

    tenant_id: uuid.UUID | None
    project_id: uuid.UUID
    app_workspace_id: uuid.UUID | None = None
    external_app_id: uuid.UUID | None = None

    def matches(self) -> Any:
        if self.app_workspace_id is not None:
            return col(PublicAppAccessPolicy.app_workspace_id) == self.app_workspace_id
        return col(PublicAppAccessPolicy.external_app_id) == self.external_app_id


def hosted_access_mode(row: PublicAppAccessPolicy | None) -> str:
    """The audience of a hosted app: its policy's mode, or the organization default."""
    return row.mode if row is not None else HOSTED_DEFAULT_MODE


def access_policy(session: Session, owner: AccessOwner) -> PublicAppAccessPolicy | None:
    return session.scalar(select(PublicAppAccessPolicy).where(owner.matches()))


def locked_access_policy(session: Session, owner: AccessOwner) -> PublicAppAccessPolicy | None:
    """The app's policy row, locked until the caller's transaction ends."""
    return session.scalar(select(PublicAppAccessPolicy).where(owner.matches()).with_for_update())


def save_access(
    session: Session,
    *,
    row: PublicAppAccessPolicy | None,
    owner: AccessOwner,
    settings: AccessSettings,
    actor_id: uuid.UUID,
) -> PublicAppAccessPolicy:
    """Store ``settings`` as the app's access policy (``row`` is the locked current one).

    The caller owns the commit.
    """

    if row is None:
        row = PublicAppAccessPolicy(
            tenant_id=owner.tenant_id,
            project_id=owner.project_id,
            app_workspace_id=owner.app_workspace_id,
            external_app_id=owner.external_app_id,
        )
    columns = _policy_columns(settings.sign_in) if settings.sign_in else _LINK_COLUMNS
    for name, value in columns.items():
        setattr(row, name, value)
    row.mode = settings.mode
    row.updated_by = actor_id
    session.add(row)
    session.flush()
    return row


__all__ = [
    "ACCESS_GUEST_LINK",
    "ACCESS_LINK",
    "ACCESS_MODES",
    "ACCESS_ORGANIZATION",
    "ACCESS_SIGNED_IN",
    "ALLOWED_ALGORITHMS",
    "DEFAULT_CLAIMS",
    "HOSTED_DEFAULT_MODE",
    "KEY_SOURCES",
    "KEY_SOURCE_JWKS",
    "KEY_SOURCE_JWKS_URL",
    "KEY_SOURCE_SHARED_SECRET",
    "LODGE_ISSUED_MODES",
    "MAX_CLOCK_SKEW_SECONDS",
    "SHARED_SECRET_ALGORITHMS",
    "AccessOwner",
    "AccessSettings",
    "SignInPolicy",
    "access_policy",
    "allowed_algorithms",
    "canonical_json",
    "hosted_access_mode",
    "locked_access_policy",
    "public_signing_key",
    "save_access",
    "shared_secret",
    "sign_in_policy",
    "validate_access",
    "validate_jwks",
    "validate_sign_in",
]
