"""Where each item a login reaches lives, by name, for anyone who can see the login."""

import uuid
from typing import Any

import httpx
from cryptography.fernet import InvalidToken
from fastapi import APIRouter, Depends, HTTPException
from sqlmodel import select

from backend.api.auth import get_current_user
from backend.api.auth.tenant_capabilities import has_tenant_capability
from backend.api.connectors.accounts import account_visible
from backend.api.deps import (
    ProjectPolicyOperation,
    get_session,
    verify_project_access,
    verify_project_export_controls,
)
from backend.core.auth.base import AuthUser
from backend.core.connectors.oauth.account_tokens import account_credentials
from backend.core.connectors.oauth.drive_paths import drive_ids_in, drive_paths
from backend.core.connectors.oauth.flow import OAuthFlowError
from backend.core.connectors.oauth.item_names import can_name, item_ids, item_names
from backend.core.connectors.security.policy import (
    enforce_tenant_connector_policy,
    tenant_connector_policy,
)
from backend.models.access.users import User
from backend.models.connectors.accounts import ConnectorAccount
from backend.models.connectors.configs import ConnectorConfig

router = APIRouter(prefix="/connectors/accounts", tags=["connectors"])


@router.get("/{account_id}/paths")
def account_paths(
    account_id: uuid.UUID,
    project_id: uuid.UUID,
    connector_id: uuid.UUID | None = None,
    user: AuthUser = Depends(get_current_user),
) -> dict:
    """Only ids the login or this project's sources already store are looked
    up, so this never lets anyone browse the owner's account.

    With ``connector_id`` only that source's ids are looked up, so its page
    does not wait on every other source the login serves."""
    if user.granted_scopes is not None or user.principal_kind != "user":
        raise HTTPException(403, "Sign in to view connections")
    with get_session() as session:
        project = verify_project_access(session, project_id, user, capability="connector.read")
        verify_project_export_controls(
            session, project_id, user, operation=ProjectPolicyOperation.ASSET_READ_METADATA
        )
        account = session.exec(
            select(ConnectorAccount).where(ConnectorAccount.id == account_id).with_for_update()
        ).one_or_none()
        owner = (
            session.get(User, account.owner_user_id) if account and account.owner_user_id else None
        )
        policy = tenant_connector_policy(session, project.tenant_id)
        if account is None or not account_visible(
            account,
            user,
            project,
            owner_active=bool(owner and owner.is_active),
            allow_sharing=policy.allow_sharing,
            can_administer=project.tenant_id is not None
            and has_tenant_capability(
                user, "tenant.integration.manage", tenant_id=project.tenant_id
            ),
        ):
            raise HTTPException(404, "Connection not found")
        provider = account.connector_type
        if account.status != "active" or not (provider == "google_drive" or can_name(provider)):
            return {"paths": {}}
        configs = _source_configs(session, account, project, connector_id)
        if connector_id is None:
            configs.insert(0, dict(account.resource_config or {}))
        if provider == "google_drive":
            items: set[str] = set()
            drives: set[str] = set()
            for config in configs:
                more_items, more_drives = drive_ids_in(config)
                items |= more_items
                drives |= more_drives
            if not items and not drives:
                return {"paths": {}}
        else:
            names = set().union(*(item_ids(provider, config) for config in configs))
            if not names:
                return {"paths": {}}
        enforce_tenant_connector_policy(
            session,
            project.tenant_id,
            audience=account.audience,
            actions=["read"],
            background=False,
        )
        try:
            credentials = account_credentials(session, account)
            # Persist rotation even if the lookup fails.
            session.commit()
            if provider == "google_drive":
                return {
                    "paths": drive_paths(
                        credentials.get("access_token", ""), item_ids=items, drive_ids=drives
                    )
                }
            return {
                "paths": item_names(provider, credentials, names, account.resource_config or {})
            }
        except (
            OAuthFlowError,
            InvalidToken,
            httpx.HTTPError,
            KeyError,
            TypeError,
            ValueError,
        ) as exc:
            raise HTTPException(
                502, "Could not look up these items' names. Try again or reconnect."
            ) from exc


def _source_configs(
    session, account: ConnectorAccount, project, connector_id: uuid.UUID | None
) -> list[dict[str, Any]]:
    """The settings of this project's sources on the login, or of the one asked for."""
    query = select(ConnectorConfig.config_json).where(
        ConnectorConfig.account_id == account.id,
        ConnectorConfig.project_id == project.id,
    )
    if connector_id is not None:
        query = query.where(ConnectorConfig.id == connector_id)
    configs = [dict(config or {}) for config in session.exec(query).all()]
    if connector_id is not None and not configs:
        raise HTTPException(404, "Connection not found")
    return configs
