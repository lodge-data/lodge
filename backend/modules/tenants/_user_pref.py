"""Shared scaffolding for per-user preference columns
(:mod:`backend.modules.tenants.themes` and
:mod:`backend.modules.tenants.locales`).

The two preference columns share identical service-layer
plumbing:

  - ``read``: load User → return empty pref if column NULL or
    if the stored value is no longer in the allowlist (with a
    WARNING log).
  - ``write``: load User → reject inactive (403) → assign →
    flush.

Each preference module owns its own Pydantic model, allowlist,
and access-denied / invalid-value error types. This helper
keeps the boilerplate in one place so a fix to the
read-fallback or inactive-user-reject pattern lands once.

Private to ``backend.modules.tenants`` — leading underscore
signals "do not import from outside this package; the public
contract is the per-feature wrapper functions like
``get_user_theme`` and ``get_user_locale``."
"""

from __future__ import annotations

import logging
import uuid
from typing import Callable, TypeVar

from sqlmodel import Session

from backend.models.access.users import User

logger = logging.getLogger(__name__)


P = TypeVar("P")


def read_user_pref(
    session: Session,
    *,
    user_id: uuid.UUID,
    column: str,
    allowlist: frozenset[str],
    empty: P,
    populated: Callable[[str], P],
    label: str,
) -> P:
    """Load a per-user preference column and return either the
    stored value (wrapped via ``populated``) or ``empty`` when
    the column is NULL or carries an unsupported value.

    ``label`` is the human-readable preference name used in the
    WARNING log line on stale-value drift; pass e.g. ``"theme"``
    or ``"locale"``.

    Raises :class:`LookupError` when the user doesn't exist."""
    user = session.get(User, user_id)
    if user is None:
        raise LookupError(f"user {user_id} not found")
    raw = getattr(user, column)
    if raw is None:
        return empty
    if raw not in allowlist:
        # Hand-edited row, stale schema, or a value that was
        # removed from the allowlist after a user opted in.
        # Don't crash; fall back to empty so the frontend uses
        # the tenant default. WARNING-level so an operator who
        # removed a value can grep for affected users.
        logger.warning(
            "user %s has unsupported %s_preference %r; treating as None",
            user_id,
            label,
            raw,
        )
        return empty
    return populated(raw)


def write_user_pref(
    session: Session,
    *,
    user_id: uuid.UUID,
    column: str,
    value: str | None,
    access_denied_cls: type[PermissionError],
) -> User:
    """Assign a per-user preference column. ``value=None`` clears
    the column (the user falls back to the tenant default).

    Raises :class:`LookupError` when the user doesn't exist;
    raises ``access_denied_cls`` (a feature-specific
    PermissionError subclass) when the user is soft-deactivated
    so the caller can map it to 403 (distinct from 404)."""
    user = session.get(User, user_id)
    if user is None:
        raise LookupError(f"user {user_id} not found")
    if not user.is_active:
        raise access_denied_cls(f"user {user_id} not active")
    setattr(user, column, value)
    session.add(user)
    session.flush()
    return user


__all__ = ["read_user_pref", "write_user_pref"]
