"""Shared helpers for tenant admin routes."""

from __future__ import annotations

import uuid
from typing import Optional

from fastapi import HTTPException, status

from backend.api.deps import parse_actor
from backend.core.auth.base import AuthUser


def _actor_or_none(user: AuthUser) -> Optional[uuid.UUID]:
    """Return the UUID actor id when available, preserving service-account rejection."""
    try:
        return parse_actor(user)
    except HTTPException as exc:
        if exc.status_code == status.HTTP_401_UNAUTHORIZED:
            return None
        raise
