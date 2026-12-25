"""Never let replaced credentials silently change which account a connection uses.

A connection's saved key or password belongs to one account: a database user,
a cloud identity, a workspace. When someone replaces it with one that belongs
to a different account, every item chosen through the old account can vanish.
So the shared save path compares the two accounts and refuses a change of
account unless the caller allows it. The refusal stashes the new credentials
server-side, encrypted and briefly, so the person can confirm the switch
without sending the secret again.
"""

from __future__ import annotations

import json
import logging
import secrets
import uuid
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from cryptography.fernet import InvalidToken
from fastapi import HTTPException
from sqlmodel import Session

from backend.core.connectors.login_identity_resolvers import RESOLVERS, IdentityResolver
from backend.core.connectors.oauth.identity import IdentityUnavailable, ProviderIdentity
from backend.core.connectors.oauth.providers import PROVIDER_SIGN_IN_CREDENTIAL_KEY
from backend.core.connectors.security.crypto import decrypt_credentials, encrypt_credentials
from backend.core.ontology.branch_scope import logical_row_id

logger = logging.getLogger(__name__)

#: How long a refused change waits for its owner to confirm it.
PENDING_TTL_SECONDS = 600
_PENDING_PREFIX = "lodge:login-identity-switch:"


class MissingIdentityResolver(LookupError):
    """A connector type declares no way to name its account."""


def resolver_for(connector_type: str) -> IdentityResolver:
    try:
        return RESOLVERS[connector_type]
    except KeyError as exc:
        raise MissingIdentityResolver(
            f"Connector type {connector_type!r} declares no identity resolver."
        ) from exc


def _secret_values(values: Mapping[str, Any]) -> dict[str, Any]:
    return {key: value for key, value in values.items() if not key.startswith("__lodge_")}


def _needs_check(
    resolver: IdentityResolver, old: Mapping[str, Any], new: Mapping[str, Any]
) -> bool:
    """Whether replacing ``old`` with ``new`` could change the account.

    A provider sign-in is guarded by the sign-in callback, and renewing its
    tokens never changes the account. Otherwise only a changed input can.
    """
    if resolver.resolve is None or not old:
        return False
    if resolver.provider_sign_in and (
        not resolver.inputs or new.get(PROVIDER_SIGN_IN_CREDENTIAL_KEY) is True
    ):
        return False
    return any(old.get(key) != new.get(key) for key in resolver.inputs)


@dataclass(frozen=True)
class IdentityChange:
    """A credential change that would move a connection to another account."""

    old: ProviderIdentity
    new: ProviderIdentity


def judge_credential_change(
    connector_type: str,
    old: Mapping[str, Any],
    new: Mapping[str, Any],
    config: Mapping[str, Any],
) -> tuple[ProviderIdentity | None, IdentityChange | None]:
    """The account ``new`` belongs to, and the change of account it makes, if any.

    Raises 422 when the old account is known but the new credentials' account
    cannot be told: saving blind is how a connection changes hands.
    """
    resolver = resolver_for(connector_type)
    if not _needs_check(resolver, old, new):
        return None, None
    assert resolver.resolve is not None
    try:
        before: ProviderIdentity | None = resolver.resolve(old, config)
    except IdentityUnavailable as exc:
        logger.warning("Could not name the %s account being replaced: %s", connector_type, exc)
        before = None
    try:
        after = resolver.resolve(new, config)
    except IdentityUnavailable as exc:
        if before is None:
            return None, None
        raise HTTPException(
            422,
            "Lodge couldn't confirm which account these credentials belong to, so it kept "
            "the current ones. Check them and try again.",
        ) from exc
    if before is not None and not before.same_account(after):
        return after, IdentityChange(old=before, new=after)
    return after, None


def _redis():
    from backend.core.clients.redis import get_redis

    return get_redis()


def stash_pending_change(
    *,
    target_kind: str,
    target_id: uuid.UUID,
    actor_id: str,
    credentials: Mapping[str, Any],
    change: IdentityChange,
) -> str:
    """Hold refused credentials, encrypted, for their author to confirm. Returns its id."""
    pending_id = secrets.token_urlsafe(24)
    sealed = encrypt_credentials(
        {
            "target_kind": target_kind,
            "target_id": str(target_id),
            "actor_id": actor_id,
            "credentials": _secret_values(credentials),
            "old": [change.old.subject, change.old.login],
            "new": [change.new.subject, change.new.login],
        }
    )
    _redis().set(f"{_PENDING_PREFIX}{pending_id}", sealed, ex=PENDING_TTL_SECONDS)
    return pending_id


@dataclass(frozen=True)
class PendingChange:
    target_kind: str
    target_id: uuid.UUID
    credentials: dict[str, Any]
    old: ProviderIdentity
    new: ProviderIdentity


def take_pending_change(
    pending_id: str, *, actor_id: str, target_kind: str, target_id: uuid.UUID
) -> PendingChange:
    """Claim a held change for the person who made it, once. 404 for anything else."""
    key = f"{_PENDING_PREFIX}{pending_id}"
    client = _redis()
    sealed = client.get(key)
    gone = HTTPException(404, "That change expired. Enter the new credentials again.")
    if not sealed:
        raise gone
    try:
        held = decrypt_credentials(sealed.decode() if isinstance(sealed, bytes) else sealed)
    except (InvalidToken, ValueError, json.JSONDecodeError) as exc:
        raise gone from exc
    if (
        held.get("actor_id") != actor_id
        or held.get("target_kind") != target_kind
        or held.get("target_id") != str(target_id)
    ):
        raise gone
    if not client.delete(key):
        raise gone
    return PendingChange(
        target_kind=target_kind,
        target_id=target_id,
        credentials=dict(held["credentials"]),
        old=ProviderIdentity(*held["old"]),
        new=ProviderIdentity(*held["new"]),
    )


def refuse_identity_change(
    change: IdentityChange,
    pending_id: str | None,
    *,
    target_kind: str,
    target_id: uuid.UUID,
    connector_type: str,
) -> HTTPException:
    """The 409 the app shows as the switch-account screen, from any credential editor.

    It names the login or connection it refused, so the screen can list what
    reads through it and confirm the held change without the editor's help.
    """
    return HTTPException(
        409,
        detail={
            "reason": "login_identity_changed",
            "target_kind": target_kind,
            "target_id": str(target_id),
            "connector_type": connector_type,
            "message": (
                f"This key is for {change.new.login}, but this login is {change.old.login}. "
                "Lodge did not change anything."
            ),
            "old_identity": change.old.login,
            "new_identity": change.new.login,
            "pending_id": pending_id,
        },
    )


def remember_login(target: Any, identity: ProviderIdentity, change: IdentityChange | None) -> None:
    """Record the account a saved sign-in now belongs to on its account or connection."""
    if change is not None:
        target.previous_provider_login = change.old.login
    target.provider_subject = identity.subject
    target.provider_login = identity.login


def guard_identity_change(
    session: Session,
    target: Any,
    connector_type: str,
    config: dict[str, Any],
    current: dict[str, Any],
    replacement: dict[str, Any],
    *,
    target_kind: str,
    allow: bool,
) -> None:
    """Block a silent account switch when replacing saved credentials."""
    from backend.core.middleware.principal_context import get_access_principal

    identity, change = judge_credential_change(connector_type, current, replacement, config)
    if change is not None and not allow:
        principal = get_access_principal()
        # The refusal rolls back a branch copy made for this request, so the
        # held change names the connection the person knows.
        target_id = logical_row_id(session, target)
        pending_id = (
            stash_pending_change(
                target_kind=target_kind,
                target_id=target_id,
                actor_id=principal.principal_id,
                credentials=replacement,
                change=change,
            )
            if principal is not None and principal.kind == "user"
            else None
        )
        raise refuse_identity_change(
            change,
            pending_id,
            target_kind=target_kind,
            target_id=target_id,
            connector_type=connector_type,
        )
    if identity is not None:
        remember_login(target, identity, change)


__all__ = [
    "IdentityChange",
    "MissingIdentityResolver",
    "PENDING_TTL_SECONDS",
    "PendingChange",
    "guard_identity_change",
    "judge_credential_change",
    "refuse_identity_change",
    "remember_login",
    "resolver_for",
    "stash_pending_change",
    "take_pending_change",
]
