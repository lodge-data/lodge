"""Resolve an ``exk_...`` API key to the principal it authenticates.

``get_current_user`` calls this for every bearer token that looks like a key;
a ``None`` answer is a uniform 401.
"""

import asyncio
import uuid
from typing import Any

from backend.core.auth.base import AuthUser


def _key_project_ids(key_row: Any) -> "list[uuid.UUID] | None":
    """Coerce a key's stored project allowlist into UUIDs.

    JSONB round-trips as strings, so the raw column value would never
    compare equal to the ``uuid.UUID`` a route resolves — the allowlist
    would silently admit nothing while looking populated. ``None`` stays
    ``None`` (unrestricted). A malformed entry is dropped rather than
    raising: a corrupt row must narrow the key, never widen it, and
    never 500 a request that would otherwise be denied.
    """
    raw = getattr(key_row, "project_ids", None)
    if raw is None:
        return None
    coerced: list[uuid.UUID] = []
    for value in raw:
        if isinstance(value, uuid.UUID):
            coerced.append(value)
            continue
        try:
            coerced.append(uuid.UUID(str(value)))
        except (ValueError, AttributeError, TypeError):
            continue
    return coerced


def _default_tenant_id(session: Any, project_ids: "list[uuid.UUID] | None") -> uuid.UUID | None:
    """The one organization an untenanted owner's key can mean, else ``None``.

    The account that sets up an instance has no home tenant, so without this its
    key can create an app or table that row-level security then hides from it.
    The organization is the one owning the projects the key may use. Counting
    organizations instead would never settle: a new instance also has the empty
    tenant that migrations seed. Two candidates are ambiguous and stay unscoped.
    """
    from sqlmodel import col, select

    from backend.models.projects.projects import Project
    from backend.models.tenants.tenants import Tenant

    owners = select(Project.tenant_id).where(col(Project.tenant_id).is_not(None))
    if project_ids is not None:
        owners = owners.where(col(Project.id).in_(project_ids))
    candidates = session.exec(
        select(Tenant.id)
        .where(
            col(Tenant.id).in_(owners),
            col(Tenant.deleted_at).is_(None),
            Tenant.status == "active",
        )
        .limit(2)
    ).all()
    return candidates[0] if len(candidates) == 1 else None


async def _resolve_api_key_user(
    plaintext: str,
) -> "tuple[AuthUser, uuid.UUID, int | None, int | None] | None":
    """Every API-key request passes here: off the event loop, on the control pool."""
    return await asyncio.to_thread(_resolve_api_key_user_sync, plaintext)


def _resolve_api_key_user_sync(
    plaintext: str,
) -> "tuple[AuthUser, uuid.UUID, int | None, int | None] | None":
    """Verify an ``exk_...`` plaintext against the api_keys table.

    Returns ``(AuthUser, key_id, rate_limit_per_minute,
    max_concurrent_requests)`` on success so the caller can run the
    rate-limit enforcer and the key's admission lane without a second
    DB round-trip, or ``None`` on missing/revoked/
    orphan-principal rows. Never raises — callers surface a 401
    uniformly. Updates ``last_used_at`` opportunistically inside
    a try/except so a concurrent revoke or DB hiccup doesn't
    fail the verified request.

    Two principal types: human users (resolve against
    the ``users`` table) and service accounts (resolve against
    ``service_accounts`` + synthesize an AuthUser with
    ``is_admin=False`` + a ``svc-...`` display name so downstream
    audit logs make the non-human identity obvious).
    """
    # Local imports avoid a module-import cycle: auth.py is imported
    # at app startup before the api_keys router is registered.
    from datetime import datetime, timezone

    from backend.core.db.session import get_control_session
    from backend.models.access.users import User
    from backend.modules.api_keys.service import verify_api_key
    from backend.modules.service_accounts import get_service_account

    with get_control_session() as session:
        key_row = verify_api_key(session, plaintext)
        if key_row is None:
            return None
        # Service-account path takes precedence when set — XOR
        # constraint means exactly one principal column is
        # populated per row.
        if key_row.service_account_id is not None:
            sa_row = get_service_account(
                session,
                service_account_id=key_row.service_account_id,
            )
            if sa_row is None or (
                key_row.tenant_id is not None and key_row.tenant_id != sa_row.tenant_id
            ):
                # Deactivated service account (or row missing).
                # Keys owned by a deactivated account stop
                # admitting immediately — no cascade revoke
                # needed at the key level.
                return None
            # Service accounts never carry admin. ``email`` is
            # synthetic so audit/notification consumers render a
            # human-readable identifier without needing service-
            # account-awareness. The ``user_id`` field on AuthUser
            # carries the service_account.id — distinct UUID
            # space from users, and any endpoint that resolves
            # project ownership / membership will naturally 404
            # (service accounts have no project access yet).
            # Programmatic principal — stamp the scope
            # intersection of the key's scopes and the SA's defaults.
            # An empty list means the runtime gate refuses every
            # scope-protected endpoint; the bare /me endpoints
            # remain accessible (they declare no required scopes).
            granted = sorted(set(key_row.scopes) & set(sa_row.scopes))
            key_projects = _key_project_ids(key_row)
            auth_user = AuthUser(
                user_id=str(sa_row.id),
                email=f"svc-{sa_row.name}@service.lodge.local",
                display_name=f"svc:{sa_row.name}",
                is_admin=False,
                principal_kind="service_account",
                tenant_id=sa_row.tenant_id,
                granted_scopes=granted,
                granted_project_ids=key_projects,
                api_key_id=key_row.id,
                api_key_name=key_row.name,
            )
        else:
            from backend.models.access.users import belongs_to

            user_row = session.get(User, key_row.user_id)
            key_tenant = key_row.tenant_id or (user_row.tenant_id if user_row else None)
            if (
                user_row is None
                or not user_row.is_active
                or not belongs_to(session, user_row, key_tenant)
            ):
                # A key cannot authenticate a disabled or different-tenant owner.
                return None
            # Snapshot the auth-facing fields BEFORE the
            # opportunistic commit. SQLAlchemy's default
            # ``expire_on_commit=True`` invalidates user_row's
            # attributes after commit; keeping the AuthUser
            # construction above the commit avoids a redundant
            # SELECT when the attributes are accessed post-commit.
            # Programmatic principal — the user's API key
            # carries its own scope list. The owning user's role is
            # NOT granted automatically; an admin who issues a
            # narrow read-only key authenticates with that narrow
            # slice when the request comes via the key. Cookie/JWT
            # sessions for the same user keep full role-based access.
            key_projects = _key_project_ids(key_row)
            auth_user = AuthUser(
                user_id=str(user_row.id),
                email=user_row.email,
                display_name=user_row.display_name or user_row.email,
                # A project-scoped key is not a system admin. Without
                # this the allowlist would only bind on the paths that
                # call ``effective_role``: ``require_admin`` routes read
                # ``is_admin`` directly and mostly never resolve a role,
                # so an admin's one-project key would still reach every
                # admin surface -- export controls, group grants, cross-
                # project deletes. Suppressing the flag here confines the
                # key at principal resolution, which is the only place
                # that covers every route at once. The owning user's
                # cookie session is untouched.
                is_admin=bool(user_row.is_admin)
                and key_tenant == user_row.tenant_id
                and key_projects is None,
                key_owner_is_admin=bool(user_row.is_admin)
                and key_tenant == user_row.tenant_id
                and key_projects is not None,
                tenant_id=key_tenant,
                granted_scopes=list(key_row.scopes),
                granted_project_ids=key_projects,
                force_password_change=bool(user_row.force_password_change),
                api_key_id=key_row.id,
                api_key_name=key_row.name,
                key_default_tenant_id=_default_tenant_id(session, key_projects)
                if key_tenant is None and user_row.is_admin
                else None,
            )
        # Snapshot the rate-limit + id fields too — reason same
        # as the AuthUser snapshot: post-commit attribute access
        # on ``key_row`` would round-trip to the DB to refresh.
        key_id: uuid.UUID = key_row.id
        limit: int | None = key_row.rate_limit_per_minute
        key_concurrency: int | None = key_row.max_concurrent_requests
        try:
            key_row.last_used_at = datetime.now(timezone.utc)
            session.add(key_row)
            session.commit()
        except Exception:
            # last_used_at is advisory — never block the verified
            # request on a bookkeeping write.
            session.rollback()
        return (auth_user, key_id, limit, key_concurrency)
