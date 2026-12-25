"""Account selection, access changes, and revocation without exposing credentials."""

from __future__ import annotations

import uuid
from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import or_
from sqlalchemy.exc import IntegrityError
from sqlmodel import Session, col, select

from backend.api.auth import get_current_user
from backend.api.auth.tenant_capabilities import has_tenant_capability
from backend.api.connectors.account_uses import LoginUses, login_uses, used_elsewhere
from backend.api.connectors.disconnect import disconnect_connection
from backend.api.deps import get_session, verify_project_access
from backend.core.auth.base import AuthUser
from backend.core.connectors.oauth.providers import OAuthConfigError
from backend.core.connectors.providers.quickbooks.revoke import QuickBooksRevokeError, revoke_grant
from backend.core.connectors.security.accounts import require_account_scope
from backend.core.connectors.security.crypto import decrypt_credentials
from backend.core.connectors.security.grants import (
    ConnectionAccess,
    supported_actions,
    validate_access,
)
from backend.core.connectors.security.policy import ConnectorPolicy, tenant_connector_policy
from backend.core.ontology.branch_scope import current_project_branch_id
from backend.core.ops.audit_log import record_event
from backend.models.access.users import User
from backend.models.connectors.accounts import ConnectorAccount
from backend.models.projects.projects import Project

router = APIRouter(prefix="/connectors/accounts", tags=["connectors"])


def account_read(
    account: ConnectorAccount, user: AuthUser, owner_name: str | None = None
) -> dict[str, Any]:
    is_owner = str(account.owner_user_id) == user.user_id
    return account.model_dump(exclude={"credentials_encrypted"}) | {
        "is_owner": is_owner,
        # Shown on every connection so nobody mistakes a teammate's login for their own.
        "owner_name": owner_name,
    }


def shareable_here(session: Session, account: ConnectorAccount, project: Project) -> bool:
    """Whether adding this project to the account's sharing list would make it
    usable here, judged by the same grant and owner-access checks a real use runs."""
    shared = account.model_copy(update={"project_ids": [*account.project_ids, str(project.id)]})
    try:
        require_account_scope(
            shared,
            tenant_id=project.tenant_id,
            project_id=project.id,
            actor_id=account.owner_user_id,
        )
        verify_project_access(
            session, project.id, account.owner_user_id, capability="connector.read"
        )
    except HTTPException:
        return False
    return True


def share_hints(
    session: Session, project: Project, user: AuthUser, seen: set[str]
) -> list[dict[str, str]]:
    """Kinds of account a teammate shared with other projects but not this one.

    Only the provider kind and the owner's name leave the server, never the
    account itself, its name, or which projects it is shared with. Personal
    accounts stay invisible: their owner chose not to share them. A hint
    appears only when sharing with this project would make the account usable
    here. Kinds in `seen` are skipped because the viewer already has one here.
    """
    if project.tenant_id is None:
        return []
    rows = session.exec(
        select(ConnectorAccount, User.display_name)
        .join(User, col(User.id) == col(ConnectorAccount.owner_user_id))
        .where(
            ConnectorAccount.tenant_id == project.tenant_id,
            ConnectorAccount.audience == "projects",
            col(ConnectorAccount.owner_user_id) != uuid.UUID(user.user_id),
            ~col(ConnectorAccount.project_ids).contains([str(project.id)]),
            col(ConnectorAccount.connector_type).notin_(seen),
            col(User.is_active).is_(True),
        )
        .order_by(col(ConnectorAccount.connector_type), col(User.display_name))
    ).all()
    hints: dict[tuple[str, str], dict[str, str]] = {}
    for account, owner_name in rows:
        key = (account.connector_type, owner_name)
        if key not in hints and shareable_here(session, account, project):
            hints[key] = {"connector_type": account.connector_type, "owner_name": owner_name}
    return list(hints.values())


def account_visible(
    account: ConnectorAccount,
    user: AuthUser,
    project: Project,
    *,
    owner_active: bool,
    allow_sharing: bool,
    can_administer: bool,
) -> bool:
    """Whether this project's Connections page shows the login to this user."""
    if account.tenant_id != project.tenant_id:
        return False
    if str(account.owner_user_id) == user.user_id:
        return True
    if can_administer and account.audience != "personal":
        return True
    if not owner_active or not allow_sharing:
        return False
    try:
        require_account_scope(
            account, tenant_id=project.tenant_id, project_id=project.id, actor_id=user.user_id
        )
    except HTTPException:
        return False
    return True


@router.get("")
def list_accounts(project_id: uuid.UUID, user: AuthUser = Depends(get_current_user)) -> dict:
    if user.granted_scopes is not None or user.principal_kind != "user":
        raise HTTPException(status_code=403, detail="Sign in to manage connected accounts.")
    with get_session() as session:
        project = verify_project_access(session, project_id, user, capability="connector.read")
        policy = tenant_connector_policy(session, project.tenant_id)
        can_administer = project.tenant_id is not None and has_tenant_capability(
            user, "tenant.integration.manage", tenant_id=project.tenant_id
        )
        accounts = session.exec(
            select(ConnectorAccount, User.is_active, User.display_name)
            .outerjoin(User, col(User.id) == col(ConnectorAccount.owner_user_id))
            .where(
                ConnectorAccount.tenant_id == project.tenant_id,
                or_(
                    col(ConnectorAccount.owner_user_id) == uuid.UUID(user.user_id),
                    col(ConnectorAccount.audience) == "tenant",
                    col(ConnectorAccount.project_ids).contains([str(project.id)]),
                ),
            )
        ).all()
        shown = [
            (account, owner_name)
            for account, owner_active, owner_name in accounts
            if account_visible(
                account,
                user,
                project,
                owner_active=bool(owner_active),
                allow_sharing=policy.allow_sharing,
                can_administer=can_administer,
            )
        ]
        elsewhere = used_elsewhere(session, [account.id for account, _ in shown], project, user)
        visible = [
            account_read(account, user, owner_name)
            # Connections in other projects, so a login unused here is not mistaken for unused.
            | {"used_elsewhere": elsewhere.get(account.id, [])}
            for account, owner_name in shown
        ]
        usable = {
            item["connector_type"]
            for item in visible
            if item["status"] in ("active", "configuring")
        }
        hints = share_hints(session, project, user, usable) if policy.allow_sharing else []
        from backend.core.connectors.sources.registry import SourceRegistry

        return {
            "supported_actions": {
                kind: supported_actions(kind) for kind in SourceRegistry.list_types()
            },
            "accounts": visible,
            "share_hints": hints,
            "policy": policy.model_dump(),
            "can_share_tenant": project.tenant_id is not None
            and has_tenant_capability(
                user,
                "tenant.integration.manage",
                tenant_id=project.tenant_id,
            ),
        }


class PolicyUpdate(ConnectorPolicy):
    project_id: uuid.UUID


@router.put("/policy")
def update_policy(body: PolicyUpdate, user: AuthUser = Depends(get_current_user)) -> dict:
    from backend.models.tenants.tenants import Tenant
    from backend.modules.tenants.settings import parse_settings, update_settings

    if user.granted_scopes is not None or user.principal_kind != "user":
        raise HTTPException(status_code=403, detail="Sign in to manage connected accounts.")
    with get_session() as session:
        project = verify_project_access(session, body.project_id, user, capability="project.read")
        if project.tenant_id is None or not has_tenant_capability(
            user,
            "tenant.integration.manage",
            tenant_id=project.tenant_id,
        ):
            raise HTTPException(
                status_code=403, detail="Organization administrator access required."
            )
        tenant = session.get(Tenant, project.tenant_id)
        if tenant is None:
            raise HTTPException(status_code=404, detail="Organization not found")
        settings = parse_settings(tenant.settings_json)
        policy = ConnectorPolicy.model_validate(body.model_dump(exclude={"project_id"}))
        settings.connector_policy = policy
        update_settings(session, tenant.id, settings=settings)
        record_event(
            session=session,
            event_type="connector.policy.update",
            actor=user,
            target_type="tenant",
            target_id=str(tenant.id),
            details=policy.model_dump(),
            required=True,
        )
        return policy.model_dump()


class AccountAccessUpdate(ConnectionAccess):
    project_id: uuid.UUID
    resource_config: dict[str, Any]


@router.put("/{account_id}/access")
def update_access(
    account_id: uuid.UUID, body: AccountAccessUpdate, user: AuthUser = Depends(get_current_user)
) -> dict:
    if user.granted_scopes is not None or user.principal_kind != "user":
        raise HTTPException(status_code=403, detail="Sign in to manage connected accounts.")
    with get_session() as session:
        project = verify_project_access(
            session, body.project_id, user, capability="asset.write.content"
        )
        account = session.exec(
            select(ConnectorAccount).where(ConnectorAccount.id == account_id).with_for_update()
        ).one_or_none()
        if (
            account is None
            or account.tenant_id != project.tenant_id
            or str(account.owner_user_id) != user.user_id
        ):
            raise HTTPException(status_code=404, detail="Connection not found")
        validate_access(session, project, user, account.connector_type, body)
        added = set(body.allowed_actions) - set(account.allowed_actions)
        if added and not _consented(account, added):
            raise HTTPException(
                status_code=409, detail="Reconnect to authorize additional actions."
            )
        previous_resources = account.resource_config
        account.audience = body.audience
        account.project_ids = [str(value) for value in body.project_ids]
        account.allowed_actions = body.allowed_actions
        account.background_enabled = body.background_enabled
        # Reducing resources invalidates any broader project binding immediately.
        from backend.core.connectors.security.accounts import enforce_resource_config

        enforce_resource_config(account, body.resource_config)
        account.resource_config = body.resource_config
        session.add(account)
        record_event(
            session=session,
            event_type="connector.account.access.update",
            actor=user,
            target_type="connector_account",
            target_id=str(account.id),
            details={
                "audience": account.audience,
                "project_ids": account.project_ids,
                "allowed_actions": account.allowed_actions,
                "background_enabled": account.background_enabled,
                "previous_resource_config": previous_resources,
                "resource_config": account.resource_config,
            },
            required=True,
        )
        return account_read(account, user)


def _consented(account: ConnectorAccount, actions: set[str]) -> bool:
    """Whether the login's stored grant already covers ``actions``, so no sign-in is needed."""
    from backend.api.connectors.oauth_account_state import granted_covers
    from backend.core.connectors.oauth.providers import GRANTED_SCOPES_CREDENTIAL_KEY

    if not account.credentials_encrypted:
        return False
    stored = decrypt_credentials(account.credentials_encrypted)
    return granted_covers(stored.get(GRANTED_SCOPES_CREDENTIAL_KEY), actions)


def _managed_account(
    session: Session, account_id: uuid.UUID, project: Project, user: AuthUser, *, lock: bool
) -> ConnectorAccount:
    """The login, when the caller owns it or administers the organization's tools.

    `lock` takes a row lock for changes, so they serialize with token refresh
    and Intuit receives the current rotating token. Reads never lock.
    """
    query = select(ConnectorAccount).where(ConnectorAccount.id == account_id)
    account = session.exec(query.with_for_update() if lock else query).first()
    if account is None or account.tenant_id != project.tenant_id:
        raise HTTPException(status_code=404, detail="Connection not found")
    if str(account.owner_user_id) != user.user_id and not has_tenant_capability(
        user,
        "tenant.integration.manage",
        tenant_id=project.tenant_id,
    ):
        raise HTTPException(status_code=404, detail="Connection not found")
    return account


def _withdraw_grant(connector_type: str, credentials_encrypted: str) -> None:
    """Tell the provider to drop the grant, where it supports that."""
    if connector_type != "quickbooks":
        return
    try:
        revoke_grant(decrypt_credentials(credentials_encrypted))
    except OAuthConfigError as exc:
        raise HTTPException(503, "QuickBooks app configuration is unavailable.") from exc
    except QuickBooksRevokeError as exc:
        raise HTTPException(502, str(exc)) from exc


_HIDDEN_USE = (
    "A connection in a project you can't open also uses this login. "
    "Ask an organization admin to remove it."
)


def _refuse_hidden_use() -> HTTPException:
    return HTTPException(409, {"reason": "hidden_use", "message": _HIDDEN_USE})


def _remove_connections(session: Session, uses: LoginUses, user: AuthUser) -> list[str]:
    """Remove every connection the caller can see using the login, or refuse
    before removing any. Does not commit. Returns the removed connection ids."""
    if not uses.connections:
        return []
    if current_project_branch_id() is not None:
        # On a branch, removing a Main connection only records a branch change,
        # so the login's foreign key would still refuse the delete.
        raise HTTPException(
            409,
            {
                "reason": "branch_selected",
                "message": "Switch to Main to delete a login together with its connections.",
            },
        )
    blocked = [view for view in uses.views if not view["can_remove"]]
    if blocked:
        raise HTTPException(
            403,
            {
                "reason": "not_removable",
                "message": "You can't remove these connections: "
                + ", ".join(view["name"] for view in blocked),
                "connections": blocked,
            },
        )
    for connection in uses.connections:
        disconnect_connection(session, connection, user)
    # Flush here, so a failure removing a connection is not mistaken below
    # for a hidden connection still using the login.
    session.flush()
    return [str(connection.id) for connection in uses.connections]


@router.get("/{account_id}/uses")
def account_uses(
    account_id: uuid.UUID, project_id: uuid.UUID, user: AuthUser = Depends(get_current_user)
) -> dict:
    """The connections using a login, so the caller can see what deleting it removes."""
    if user.granted_scopes is not None or user.principal_kind != "user":
        raise HTTPException(status_code=403, detail="Sign in to manage connected accounts.")
    with get_session() as session:
        project = verify_project_access(session, project_id, user, capability="connector.read")
        account = _managed_account(session, account_id, project, user, lock=False)
        uses = login_uses(session, account.id, user)
        return {"connections": uses.views, "hidden": uses.hidden}


@router.delete("/{account_id}")
def revoke_account(
    account_id: uuid.UUID, project_id: uuid.UUID, user: AuthUser = Depends(get_current_user)
) -> dict:
    if user.granted_scopes is not None or user.principal_kind != "user":
        raise HTTPException(status_code=403, detail="Sign in to manage connected accounts.")
    with get_session() as session:
        project = verify_project_access(session, project_id, user, capability="connector.read")
        account = _managed_account(session, account_id, project, user, lock=True)
        if account.status == "revoked":
            return {"status": "revoked"}
        _withdraw_grant(account.connector_type, account.credentials_encrypted)
        account.status = "revoked"
        account.credentials_encrypted = ""
        session.add(account)
        record_event(
            session=session,
            event_type="connector.account.revoke",
            actor=user,
            target_type="connector_account",
            target_id=str(account.id),
            required=True,
        )
        return {"status": "revoked"}


@router.post("/{account_id}/remove")
def remove_account(
    account_id: uuid.UUID,
    project_id: uuid.UUID,
    with_connections: bool = False,
    user: AuthUser = Depends(get_current_user),
) -> dict:
    """Revoke a login and delete it. Refuses while a connection uses it, unless
    `with_connections` asks to remove those connections in the same transaction."""
    if user.granted_scopes is not None or user.principal_kind != "user":
        raise HTTPException(status_code=403, detail="Sign in to manage connected accounts.")
    with get_session() as session:
        project = verify_project_access(session, project_id, user, capability="connector.read")
        account = _managed_account(session, account_id, project, user, lock=True)
        uses = login_uses(session, account.id, user)
        if uses.connections and not with_connections:
            raise HTTPException(
                409,
                {
                    "reason": "in_use",
                    "message": "Remove the connections that use this login first: "
                    + ", ".join(view["name"] for view in uses.views),
                    "connections": uses.views,
                    "hidden": uses.hidden,
                },
            )
        if uses.hidden:
            raise _refuse_hidden_use()
        removed = _remove_connections(session, uses, user)
        kind, credentials, was_revoked = (
            account.connector_type,
            account.credentials_encrypted,
            account.status == "revoked",
        )
        # Delete before withdrawing the grant, so a login still used by a
        # connection row security hides is refused before anything else
        # happens.
        try:
            with session.begin_nested():
                session.delete(account)
                session.flush()
        except IntegrityError as exc:
            # Undo the connection removals above too: a refusal changes nothing.
            session.rollback()
            raise _refuse_hidden_use() from exc
        if not was_revoked:
            _withdraw_grant(kind, credentials)
        # Commits the deletion together with its audit record.
        record_event(
            session=session,
            event_type="connector.account.remove",
            actor=user,
            target_type="connector_account",
            target_id=str(account_id),
            details={
                "connector_type": kind,
                "revoked": not was_revoked,
                # Removing a connection records no audit event of its own.
                "removed_connections": removed,
            },
            required=True,
        )
        return {"status": "removed"}


@router.get("/{account_id}/status")
def account_status(
    account_id: uuid.UUID, project_id: uuid.UUID, user: AuthUser = Depends(get_current_user)
) -> dict:
    if user.granted_scopes is not None or user.principal_kind != "user":
        raise HTTPException(403, "Sign in to check account setup.")
    with get_session() as session:
        project = verify_project_access(session, project_id, user, capability="connector.read")
        account = session.get(ConnectorAccount, account_id)
        if (
            account is None
            or account.tenant_id != project.tenant_id
            or str(account.owner_user_id) != user.user_id
        ):
            raise HTTPException(404, "Connection not found")
        return {"status": account.status}
