"""Confirm moving a saved sign-in to a different account.

Replacing a key or password with one that belongs to a different account is
refused with 409 ``login_identity_changed`` and the new credentials are held
server-side for a few minutes (see ``backend.core.connectors.login_identity``).
These routes apply that held change when the same person confirms it, so the
secret never travels back through the browser.
"""

from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from backend.api.auth import get_current_user
from backend.api.deps import (
    ProjectPolicyOperation,
    get_session,
    verify_project_access,
    verify_project_capability,
    verify_project_export_controls,
    verify_project_irb_active,
)
from backend.core.auth.base import AuthUser
from backend.core.connectors.login_identity import PendingChange, take_pending_change
from backend.core.connectors.security.accounts import store_credentials
from backend.core.ontology.branch_scope import logical_row_id, visible_scoped_row_or_none
from backend.core.ops.audit_log import record_event
from backend.models.connectors.accounts import ConnectorAccount
from backend.models.connectors.configs import ConnectorConfig
from backend.modules.assets.types import AssetKind
from backend.modules.project_branches.copy_on_write import ensure_working_copy

router = APIRouter(tags=["connectors"])


class ConfirmAccountSwitch(BaseModel):
    pending_id: str = Field(min_length=16, max_length=64)


class ConfirmLoginSwitch(ConfirmAccountSwitch):
    project_id: uuid.UUID


def _signed_in(user: AuthUser) -> str:
    if user.granted_scopes is not None or user.principal_kind != "user":
        raise HTTPException(403, "Sign in to Lodge to change a connection's sign-in.")
    return user.user_id


def _audit(session, user: AuthUser, kind: str, target_id: uuid.UUID, change: PendingChange) -> None:
    record_event(
        session=session,
        event_type="connector.credentials.identity_switched",
        actor=user,
        target_type=kind,
        target_id=str(target_id),
        details={
            "switched_from_provider_login": change.old.login,
            "provider_login": change.new.login,
        },
        required=True,
    )


def _result(change: PendingChange) -> dict:
    return {"provider_login": change.new.login, "previous_provider_login": change.old.login}


@router.post("/accounts/{account_id}/switch-identity")
def confirm_login_identity_switch(
    account_id: uuid.UUID,
    body: ConfirmLoginSwitch,
    user: AuthUser = Depends(get_current_user),
) -> dict:
    """Apply held credentials for another account to a login its caller owns."""
    actor_id = _signed_in(user)
    with get_session() as session:
        project = verify_project_access(session, body.project_id, user)
        verify_project_capability(
            session, body.project_id, user, "asset.write.content", detail="Project not found"
        )
        account = session.get(ConnectorAccount, account_id)
        if (
            account is None
            or account.tenant_id != project.tenant_id
            or str(account.owner_user_id) != actor_id
        ):
            raise HTTPException(404, "Connection not found")
        change = take_pending_change(
            body.pending_id, actor_id=actor_id, target_kind="account", target_id=account.id
        )
        store_credentials(
            session,
            account,
            account.connector_type,
            dict(account.resource_config or {}),
            change.credentials,
            allow_identity_change=True,
        )
        _audit(session, user, "connector_account", account.id, change)
        session.commit()
        return _result(change)


@router.post("/{connector_id}/switch-identity")
def confirm_connection_identity_switch(
    connector_id: uuid.UUID,
    body: ConfirmAccountSwitch,
    user: AuthUser = Depends(get_current_user),
) -> dict:
    """Apply held credentials for another account to a connection that holds its own key."""
    actor_id = _signed_in(user)
    with get_session() as session:
        connector = visible_scoped_row_or_none(session, ConnectorConfig, connector_id)
        if connector is None or connector.account_id is not None:
            raise HTTPException(404, "Connector not found")
        verify_project_access(session, connector.project_id, user)
        verify_project_capability(
            session, connector.project_id, user, "asset.write.content", detail="Connector not found"
        )
        verify_project_irb_active(
            session, connector.project_id, operation=ProjectPolicyOperation.ASSET_WRITE_CONTENT
        )
        verify_project_export_controls(
            session,
            connector.project_id,
            user,
            operation=ProjectPolicyOperation.ASSET_WRITE_CONTENT,
        )
        change = take_pending_change(
            body.pending_id,
            actor_id=actor_id,
            target_kind="connector",
            target_id=logical_row_id(session, connector),
        )
        # Inside a branch the change lands on the branch's copy, as a rotation does.
        connector = ensure_working_copy(
            session,
            connector,
            resource_kind=AssetKind.CONNECTOR.value,
            display_name=connector.display_name,
            actor_id=uuid.UUID(actor_id),
        )
        store_credentials(
            session,
            connector,
            connector.connector_type,
            dict(connector.config_json or {}),
            change.credentials,
            allow_identity_change=True,
        )
        connector.credentials_saved_by = uuid.UUID(actor_id)
        session.add(connector)
        _audit(session, user, "connector", connector.id, change)
        session.commit()
        return _result(change)
