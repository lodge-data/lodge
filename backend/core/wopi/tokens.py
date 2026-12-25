"""Workspace-scoped JWT for the Collabora editor session.

Every Collabora editor open carries an ``access_token`` query parameter
on its WOPI URL; Collabora hands that token back on every server-to-
server WOPI call (CheckFileInfo, GetFile, PutFile, Lock cycle). The
token must:

1. prove the caller is allowed to edit (or just read) the workspace,
2. carry enough identity to attribute saves and lock holders, and
3. expire so a leaked token's blast radius is bounded.

We implement it as an HS256 JWT signed with Lodge's existing
``settings.secret_key``, so verification reuses the same key material
the rest of the auth stack already trusts and we don't add a new
operator-rotatable secret.

The 8-hour TTL supports long-lived document editing sessions: long
enough for a workday of editing, short enough that a leaked token
can't outlive a normal compromise window. The frontend refreshes the
token at ``exp - 10m`` via a separate refresh endpoint.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import timedelta
from typing import Literal, Optional

from backend.core.auth.tokens import create_token, decode_token
from backend.core.ontology.branch_scope import current_project_branch_id

# Discriminator literal that tells :func:`verify_session_token` whether
# the JWT was minted for a WOPI session (versus an auth or realtime
# token). Refusing to validate cross-purpose tokens is the smallest
# possible defense if any of the other JWTs leak — a leaked auth token
# can't be replayed as a WOPI session token.
_TOKEN_TYPE = "wopi_session"

# 8 hours. See module docstring for rationale.
_SESSION_TTL = timedelta(hours=8)

# Schema version on the claims dict. Bump on a backwards-incompatible
# shape change so old tokens stop validating cleanly (rather than
# silently mis-parsing).
_SCHEMA_VERSION = 2

WopiMode = Literal["read", "write"]


@dataclass(frozen=True)
class WopiSessionClaims:
    """Decoded contents of a verified WOPI session token."""

    user_id: uuid.UUID
    project_id: uuid.UUID
    workspace_id: uuid.UUID
    project_branch_id: uuid.UUID | None
    mode: WopiMode
    user_friendly_name: str
    exp: int  # seconds since epoch, the canonical JWT exp claim


def mint_session_token(
    *,
    user_id: uuid.UUID,
    project_id: uuid.UUID,
    workspace_id: uuid.UUID,
    mode: WopiMode,
    user_friendly_name: str,
    ttl: Optional[timedelta] = None,
) -> str:
    """Mint a WOPI session token bound to a single workspace + user.

    Returns the raw JWT string. The caller (typically the edit-session
    endpoint) embeds this in the iframe URL Collabora opens; Collabora
    then echoes it on every WOPI callback.
    """
    project_branch_id = current_project_branch_id()
    payload = {
        "typ": _TOKEN_TYPE,
        "schema_version": _SCHEMA_VERSION,
        "sub": str(user_id),
        "project_id": str(project_id),
        "workspace_id": str(workspace_id),
        "project_branch_id": (
            str(project_branch_id) if project_branch_id is not None else None
        ),
        "mode": mode,
        "user_friendly_name": user_friendly_name[:128],
    }
    return create_token(payload, ttl or _SESSION_TTL)


def verify_session_token(token: str) -> Optional[WopiSessionClaims]:
    """Verify a WOPI session token and return its claims, or ``None``.

    Returns ``None`` when the token is missing, malformed, expired,
    cryptographically invalid, of the wrong type, or carries claims
    that can't be parsed back into UUIDs / the expected enum values.
    Callers translate ``None`` into HTTP 401.
    """
    if not token:
        return None
    payload = decode_token(token)
    if payload is None:
        return None
    if payload.get("typ") != _TOKEN_TYPE:
        return None
    if payload.get("schema_version") != _SCHEMA_VERSION:
        return None
    mode = payload.get("mode")
    if mode not in ("read", "write"):
        return None
    try:
        return WopiSessionClaims(
            user_id=uuid.UUID(payload["sub"]),
            project_id=uuid.UUID(payload["project_id"]),
            workspace_id=uuid.UUID(payload["workspace_id"]),
            project_branch_id=(
                uuid.UUID(payload["project_branch_id"])
                if payload.get("project_branch_id") is not None
                else None
            ),
            mode=mode,
            user_friendly_name=str(payload.get("user_friendly_name", ""))[:128],
            exp=int(payload["exp"]),
        )
    except (KeyError, ValueError, TypeError):
        return None
