"""Check live API-key grants for work that outlives its initiating request.

Read grants live when work uses them, so revocation or scope changes take
effect before the next action. A rotated key answers through its successor.
An OAuth connection's refresh is such a rotation, and its current access key
answers for the connection while the connection stays approved.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterable
from datetime import datetime, timezone
from typing import Any

from sqlmodel import Session, col, select

from backend.core.auth.scopes import BRANCH_MERGE_SCOPE
from backend.core.middleware.tenant_context import tenant_scope
from backend.models.access.api_keys import ApiKey
from backend.models.access.oauth import OAuthGrant
from backend.models.access.service_accounts import ServiceAccount
from backend.models.access.users import User, belongs_to
from backend.modules.api_keys.service_tokens import is_expired

# Rotation chains are short; the bound only stops a corrupt cycle.
_MAX_ROTATIONS = 32


def keys_without_branch_merge(session: Session, key_ids: Iterable[Any]) -> list[str]:
    """The ids among ``key_ids`` that cannot merge now; empty means every one can."""

    return keys_without_scope(session, key_ids, BRANCH_MERGE_SCOPE)


def keys_without_scope(
    session: Session,
    key_ids: Iterable[Any],
    scope: str,
    *,
    project_id: uuid.UUID | None = None,
    tenant_id: uuid.UUID | None = None,
) -> list[str]:
    """Return origins that no longer grant a scope in the requested project."""

    now = datetime.now(timezone.utc)
    return sorted(
        str(key_id)
        for key_id in set(map(str, key_ids))
        if not _has_scope(session, key_id, now, scope, project_id, tenant_id)
    )


def _key(session: Session, key_id: uuid.UUID) -> ApiKey | None:
    """Read one key, including a platform administrator's key that has no tenant.

    Tenant row security hides a key without a tenant from tenant-scoped work, so
    such a key would read as deleted. The second read returns only keys without a
    tenant: another tenant's key stays hidden.
    """

    row = session.get(ApiKey, key_id, populate_existing=True)
    if row is not None:
        return row
    with tenant_scope(None):
        return session.exec(
            select(ApiKey)
            .where(ApiKey.id == key_id, col(ApiKey.tenant_id).is_(None))
            .execution_options(populate_existing=True)
        ).first()


def _has_scope(
    session: Session,
    key_id: str,
    now: datetime,
    scope: str,
    project_id: uuid.UUID | None,
    tenant_id: uuid.UUID | None,
) -> bool:
    try:
        row = _key(session, uuid.UUID(key_id))
    except ValueError:
        return False
    if row is None:
        return False
    owner = (row.user_id, row.service_account_id, row.tenant_id)
    seen: set[uuid.UUID] = set()
    for _ in range(_MAX_ROTATIONS):
        if row is None or row.successor_id is None:
            break
        if row.id in seen:
            return False
        seen.add(row.id)
        row = _key(session, row.successor_id)
        if row is None or (row.user_id, row.service_account_id, row.tenant_id) != owner:
            return False
    else:
        return False
    if (
        row is None
        or row.revoked_at is not None
        or (project_id is not None and row.tenant_id is not None and row.tenant_id != tenant_id)
    ):
        return False
    if project_id is not None and row.project_ids is not None:
        if str(project_id) not in row.project_ids:
            return False
    if is_expired(row.expires_at, now=now) and not _live_connection_key(session, row, scope):
        return False
    scopes = set(row.scopes or [])
    if row.service_account_id is not None:
        # Runtime authority of a service-account key is the intersection.
        account = session.get(ServiceAccount, row.service_account_id, populate_existing=True)
        if account is None or account.deactivated_at is not None:
            return False
        if row.tenant_id is not None and account.tenant_id != row.tenant_id:
            return False
        scopes &= set(account.scopes or [])
    else:
        user = session.get(User, row.user_id, populate_existing=True) if row.user_id else None
        if user is None or not user.is_active:
            return False
        # A key without a tenant acts where its owner does: in the tenant asked
        # about when there is one, never in a tenant the owner has not joined.
        home = row.tenant_id or tenant_id or user.tenant_id
        if not belongs_to(session, user, home) and not (user.is_admin and user.tenant_id is None):
            return False
    return scope in scopes


def _live_connection_key(session: Session, row: ApiKey, scope: str) -> bool:
    """Whether ``row`` is the current access key of a connection that is still approved.

    An OAuth access key expires after an hour by design; the connection (the
    grant) is the lasting approval and mints the next key on refresh. Work the
    connection started may use its granted scope while the grant remains active.
    """

    grant = session.exec(
        select(OAuthGrant)
        .where(OAuthGrant.access_key_id == row.id)
        .execution_options(populate_existing=True)
    ).first()
    return grant is not None and grant.revoked_at is None and scope in set(grant.scopes or [])


__all__ = ["keys_without_branch_merge", "keys_without_scope"]
