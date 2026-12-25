"""The access settings of a hosted or external app: their wire shapes, saving, and testing.

Shared by the hosted app's routes (``access``) and the external apps' routes
(``external_apps``), which differ only in which app the policy governs and in
who may change it.

A shared secret is write-only: no response carries it, the audit log records
only that it was set, replaced or kept, and reads answer ``shared_secret_set``.
"""

from __future__ import annotations

import uuid
from collections.abc import Callable, Coroutine
from typing import Any, Optional

from fastapi import HTTPException, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.routing import APIRoute
from pydantic import BaseModel, Field
from sqlmodel import Session

from backend.core.auth.base import AuthUser
from backend.core.ops.audit_log import record_event
from backend.models.workspaces.public_app_access import PublicAppAccessPolicy
from backend.modules.public_apps import signing_keys
from backend.modules.public_apps.access import (
    ACCESS_LINK,
    ACCESS_ORGANIZATION,
    HOSTED_DEFAULT_MODE,
    KEY_SOURCE_JWKS,
    KEY_SOURCE_JWKS_URL,
    KEY_SOURCE_SHARED_SECRET,
    LODGE_ISSUED_MODES,
    AccessOwner,
    locked_access_policy,
    save_access,
    shared_secret,
    validate_access,
    validate_jwks,
)
from backend.modules.public_apps.access_values import InvalidPublicAppAccess, https_url
from backend.modules.public_apps.providers import derive_settings, validate_provider_input
from backend.modules.public_apps.service import rotate_publication_link
from backend.modules.public_apps.signing_keys import (
    SigningKeysUnavailable,
    discover_openid_configuration,
    usable_keys,
)


class SecretSafeRoute(APIRoute):
    """A route whose validation errors never echo what was sent.

    FastAPI's 422 carries each error's ``input``, which for a missing field is
    the whole enclosing object: a shared secret sent alongside would come back
    in the response, and into whatever logs it. These routes answer with the
    error locations and messages only.
    """

    def get_route_handler(self) -> Callable[[Request], Coroutine[Any, Any, Response]]:
        handler = super().get_route_handler()

        async def handle(request: Request) -> Response:
            try:
                return await handler(request)
            except RequestValidationError as exc:
                raise RequestValidationError(
                    [
                        {k: v for k, v in error.items() if k not in ("input", "ctx")}
                        for error in exc.errors()
                    ]
                ) from None

        return handle


class PublicAppSignInSettings(BaseModel):
    """How the app's users sign in and how their tokens are verified."""

    model_config = {"extra": "forbid"}

    #: ``supabase``, ``auth0``, ``clerk``, ``firebase``, ``cognito``, ``oidc`` or ``custom``.
    provider: str = "custom"
    #: The value the provider preset was given (project URL, domain, ...).
    provider_input: dict[str, str] = {}
    issuer: str
    audiences: list[str]
    #: ``jwks_url``, ``jwks`` or ``shared_secret``.
    key_source: str = KEY_SOURCE_JWKS_URL
    jwks_url: Optional[str] = None
    jwks: Optional[dict[str, Any]] = None
    #: Write-only. Omit to keep the stored secret; send a new one to replace it.
    shared_secret: Optional[str] = Field(default=None, repr=False)
    algorithms: Optional[list[str]] = None
    clock_skew_seconds: int = 60
    sign_in_url: Optional[str] = None
    embed_origins: list[str] = []
    claims: Optional[list[str]] = None


class PublicAppAccessUpdate(BaseModel):
    model_config = {"extra": "forbid"}

    #: ``organization`` (the tenant's signed-in members), ``signed_in`` (the
    #: app's own users), ``guest_link`` (invited guests) or ``link`` (anyone
    #: with the link or app id).
    mode: str
    sign_in: Optional[PublicAppSignInSettings] = None
    #: An external app may be anonymous only when this is true: anyone holding
    #: its app id, which ships in browser code, can then read the project's
    #: published data.
    acknowledge_anonymous: bool = False


class PublicAppSignInRead(BaseModel):
    provider: str
    provider_input: dict[str, str]
    issuer: str
    audiences: list[str]
    key_source: str
    jwks_url: Optional[str]
    jwks: Optional[dict[str, Any]]
    #: Whether a shared secret is stored. The secret itself is never returned.
    shared_secret_set: bool
    algorithms: list[str]
    clock_skew_seconds: int
    sign_in_url: Optional[str]
    embed_origins: list[str]
    claims: list[str]


class PublicAppAccessRead(BaseModel):
    mode: str
    sign_in: Optional[PublicAppSignInRead]


class PublicAppAccessTest(BaseModel):
    """Settings to try. Leave the key location out to use what the preset derives."""

    model_config = {"extra": "forbid"}

    provider: str = "custom"
    provider_input: dict[str, str] = {}
    key_source: str = KEY_SOURCE_JWKS_URL
    jwks_url: Optional[str] = None
    jwks: Optional[dict[str, Any]] = None
    shared_secret: Optional[str] = Field(default=None, repr=False)


class PublicAppDerivedSettings(BaseModel):
    issuer: Optional[str]
    jwks_url: Optional[str]
    audiences: list[str]
    algorithms: list[str]
    claims: list[str]


class PublicAppSigningKeyRead(BaseModel):
    kid: Optional[str]
    kty: str
    alg: Optional[str]


class PublicAppAccessTestResult(BaseModel):
    ok: bool
    #: What the provider preset filled in (with discovery for OpenID Connect).
    derived: PublicAppDerivedSettings
    #: The keys found at the key source.
    keys: list[PublicAppSigningKeyRead]
    #: Why the test failed, in words a publisher can act on.
    error: Optional[str] = None


def default_access_mode(owner: AccessOwner) -> str:
    """Who may open an app whose owner never chose an audience.

    A hosted app is for its organization until opened wider on purpose. An
    external app has always been anonymous until given sign-in settings.
    """
    return HOSTED_DEFAULT_MODE if owner.app_workspace_id is not None else ACCESS_LINK


def access_read(row: PublicAppAccessPolicy | None, owner: AccessOwner) -> PublicAppAccessRead:
    """The policy as the API shows it, or ``owner``'s default with no row."""
    if row is None:
        return PublicAppAccessRead(mode=default_access_mode(owner), sign_in=None)
    return _policy_read(row)


def _policy_read(row: PublicAppAccessPolicy) -> PublicAppAccessRead:
    if row.mode in LODGE_ISSUED_MODES:
        return PublicAppAccessRead(mode=row.mode, sign_in=None)
    if row.mode == ACCESS_LINK or row.issuer is None:
        return PublicAppAccessRead(mode=ACCESS_LINK, sign_in=None)
    return PublicAppAccessRead(
        mode=row.mode,
        sign_in=PublicAppSignInRead(
            provider=row.provider,
            provider_input=dict(row.provider_input or {}),
            issuer=row.issuer,
            audiences=list(row.audiences),
            key_source=row.key_source,
            jwks_url=row.jwks_url,
            jwks=row.jwks,
            shared_secret_set=row.shared_secret_encrypted is not None,
            algorithms=list(row.algorithms),
            clock_skew_seconds=row.clock_skew_seconds,
            sign_in_url=row.sign_in_url,
            embed_origins=list(row.embed_origins),
            claims=list(row.claims),
        ),
    )


def access_audit_details(
    row: PublicAppAccessPolicy, *, previous_mode: str, secret_change: str | None
) -> dict[str, Any]:
    """What the policy now says, for the audit log. Never the shared secret."""

    settings = _policy_read(row).sign_in
    return {
        "project_id": str(row.project_id),
        "mode": row.mode,
        "previous_mode": previous_mode,
        # The read model never carries the secret; the key set is recorded by key id.
        **(settings.model_dump(exclude={"jwks", "shared_secret_set"}) if settings else {}),
        "jwks_key_ids": (
            [key.get("kid") for key in row.jwks.get("keys", [])]
            if isinstance(row.jwks, dict)
            else None
        ),
        "shared_secret": secret_change,
    }


def apply_access_update(
    session: Session,
    request: Request,
    *,
    user: AuthUser,
    actor_id: uuid.UUID,
    owner: AccessOwner,
    body: PublicAppAccessUpdate,
    target_type: str,
    target_id: str,
    audit_details: dict[str, Any],
    deferred_audit_ids: list[str] | None = None,
) -> PublicAppAccessPolicy:
    """Validate, store and audit ``body`` as ``owner``'s access policy. The caller commits.

    An external app becomes anonymous only with ``acknowledge_anonymous``.
    """

    if (
        owner.external_app_id is not None
        and body.mode == ACCESS_LINK
        and not body.acknowledge_anonymous
    ):
        raise HTTPException(
            status_code=422,
            detail=(
                "Anonymous access lets anyone with the app id read this project's published "
                "data. Confirm it explicitly to turn sign-in off."
            ),
        )
    if owner.external_app_id is not None and body.mode in LODGE_ISSUED_MODES:
        raise HTTPException(
            status_code=422,
            detail=(
                "Lodge sign-in links and organization access open the hosted app page, so "
                "an external app signs its users in with its own identity provider."
            ),
        )
    if body.mode == ACCESS_ORGANIZATION and owner.tenant_id is None:
        raise HTTPException(
            status_code=422,
            detail="Organization access needs an app that belongs to an organization.",
        )
    current = locked_access_policy(session, owner)
    stored_secret = current.shared_secret_encrypted if current is not None else None
    previous_mode = current.mode if current is not None else default_access_mode(owner)
    sign_in = body.sign_in.model_dump(exclude_none=True) if body.sign_in else None
    try:
        settings = validate_access(body.mode, sign_in, stored_secret_encrypted=stored_secret)
    except InvalidPublicAppAccess as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    row = save_access(session, row=current, owner=owner, settings=settings, actor_id=actor_id)
    # An organization app's link is listed by its custom-domain landings to
    # anyone who opens the domain; it was safe only while a member credential
    # was required. Opening the app to anyone with the link retires that link.
    link_rotated = (
        previous_mode == ACCESS_ORGANIZATION
        and settings.mode == ACCESS_LINK
        and owner.app_workspace_id is not None
        and rotate_publication_link(session, owner.app_workspace_id)
    )
    if row.key_source != KEY_SOURCE_SHARED_SECRET or row.mode == ACCESS_LINK:
        secret_change = None
    elif body.sign_in is not None and body.sign_in.shared_secret is not None:
        secret_change = "replaced" if stored_secret is not None else "set"
    else:
        secret_change = "kept"
    audit_id = record_event(
        session=session,
        event_type="public_app.access_changed",
        actor=user,
        target_type=target_type,
        target_id=target_id,
        ip_address=request.client.host if request.client else None,
        user_agent=request.headers.get("user-agent"),
        details={
            **({"api_key_id": str(user.api_key_id)} if user.api_key_id else {}),
            **audit_details,
            **access_audit_details(row, previous_mode=previous_mode, secret_change=secret_change),
            "link_rotated": link_rotated,
        },
        required=True,
        defer_commit=deferred_audit_ids is not None,
    )
    if deferred_audit_ids is not None:
        if audit_id is None:
            raise RuntimeError("Deferred audit event did not return an id")
        deferred_audit_ids.append(audit_id)
    return row


def _keys_read(keys: Any) -> list[PublicAppSigningKeyRead]:
    return [PublicAppSigningKeyRead(kid=key.kid, kty=key.kty, alg=key.alg) for key in keys]


def _no_derivation() -> PublicAppDerivedSettings:
    return PublicAppDerivedSettings(
        issuer=None, jwks_url=None, audiences=[], algorithms=[], claims=[]
    )


def _test(body: PublicAppAccessTest, stored_secret_set: bool) -> PublicAppAccessTestResult:
    provider_input = validate_provider_input(body.provider, body.provider_input)
    preset = derive_settings(body.provider, provider_input)
    derived = PublicAppDerivedSettings(
        issuer=preset.issuer,
        jwks_url=preset.jwks_url,
        audiences=list(preset.audiences),
        algorithms=list(preset.algorithms),
        claims=list(preset.claims),
    )

    def failed(error: str) -> PublicAppAccessTestResult:
        return PublicAppAccessTestResult(ok=False, derived=derived, keys=[], error=error)

    try:
        if preset.discovery_url is not None and preset.issuer is not None:
            discovered = discover_openid_configuration(preset.issuer, preset.discovery_url)
            derived.jwks_url = discovered.jwks_url
            derived.algorithms = list(discovered.algorithms)
        if body.key_source == KEY_SOURCE_SHARED_SECRET:
            if body.shared_secret is not None:
                shared_secret(body.shared_secret)
            elif not stored_secret_set:
                return failed("Enter the shared secret.")
            return PublicAppAccessTestResult(ok=True, derived=derived, keys=[])
        if body.key_source == KEY_SOURCE_JWKS:
            keys = usable_keys(validate_jwks(body.jwks))
        elif body.key_source == KEY_SOURCE_JWKS_URL:
            url = body.jwks_url or derived.jwks_url
            if url is None:
                return failed("Enter the JWKS URL, or pick a provider and enter its details.")
            document, _ttl = signing_keys.fetch_json(https_url(url, field="JWKS URL"))
            keys = usable_keys(document)
        else:
            return failed("The key source must be jwks_url, jwks or shared_secret.")
    except (SigningKeysUnavailable, InvalidPublicAppAccess) as exc:
        return failed(str(exc))
    return PublicAppAccessTestResult(ok=True, derived=derived, keys=_keys_read(keys))


def run_access_test(
    body: PublicAppAccessTest, *, stored_secret_set: bool
) -> PublicAppAccessTestResult:
    """Derive, discover and fetch what ``body`` names, without saving anything.

    Network calls (discovery, the key set) go through the egress guard; run this
    off the event loop.
    """

    try:
        return _test(body, stored_secret_set)
    except InvalidPublicAppAccess as exc:
        return PublicAppAccessTestResult(
            ok=False, derived=_no_derivation(), keys=[], error=str(exc)
        )


__all__ = [
    "SecretSafeRoute",
    "PublicAppAccessRead",
    "PublicAppAccessTest",
    "PublicAppAccessTestResult",
    "PublicAppAccessUpdate",
    "PublicAppSignInSettings",
    "access_read",
    "apply_access_update",
    "run_access_test",
]
