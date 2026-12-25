from __future__ import annotations

import uuid
from typing import Any

from backend.core.auth.viewer_principal import is_app_viewer


class ActorIdentityError(ValueError):
    """Base error for authenticated principals that cannot be write actors."""


class ServiceAccountActorError(ActorIdentityError):
    """Raised when a service account is used where a user actor is required."""


class InvalidActorIdentityError(ActorIdentityError):
    """Raised when the caller identity does not contain a user UUID."""


def parse_user_actor_id(user: Any) -> uuid.UUID:
    """Parse an authenticated user principal into a ``users.id`` actor UUID.

    Write paths that stamp ``created_by`` / ``actor_id`` / ``added_by`` expect a
    real user UUID. Service account IDs live in a separate table, so accepting
    them here would corrupt audit/grant rows or fail late at commit time.
    """
    principal_kind = getattr(user, "principal_kind", "user")
    if principal_kind == "service_account":
        raise ServiceAccountActorError(
            "Service accounts cannot perform this action. "
            "Use a user-owned API key for write operations."
        )
    if is_app_viewer(user):
        # A viewer of a published app (a guest or an anonymous visitor) is never a write actor.
        raise InvalidActorIdentityError("Viewers of a published app cannot perform this action.")
    try:
        return uuid.UUID(user.user_id)
    except (ValueError, AttributeError) as exc:
        raise InvalidActorIdentityError("Invalid caller identity") from exc


def parse_actor(user: Any) -> uuid.UUID:
    """Parse an ``AuthUser.user_id`` into a ``uuid.UUID`` or raise HTTP 401/403."""
    from fastapi import HTTPException, status

    try:
        return parse_user_actor_id(user)
    except ServiceAccountActorError as exc:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=str(exc),
        ) from exc
    except InvalidActorIdentityError as exc:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail=str(exc),
        ) from exc
