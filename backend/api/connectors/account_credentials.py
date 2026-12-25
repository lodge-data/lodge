"""Owner-only sign-in maintenance for reusable connected accounts."""

import uuid
from dataclasses import asdict

from fastapi import APIRouter, Depends, HTTPException, Request
from sqlmodel import select

from backend.api.auth import get_current_user
from backend.api.connectors.credentials import (
    _updated_config,
    _validated_credentials,
    authorize_credential_edit,
    rotate_connector_credentials,
)
from backend.api.connectors.credentials_status import get_connector_credentials_status
from backend.api.connectors.schemas import ConnectorCredentialsRotation, ConnectorCredentialsStatus
from backend.api.connectors.update import connector_source
from backend.api.deps import get_session, verify_project_access
from backend.core.auth.base import AuthUser
from backend.core.connectors.connection_test import untested_outcome
from backend.core.connectors.security.accounts import (
    StoredCredentialsUnreadable,
    save_connector_credentials,
    stored_connector_credentials,
)
from backend.core.connectors.security.grants import ConnectionAccess, validate_access
from backend.core.connectors.security.sign_in import account_signs_in_with_provider
from backend.core.ontology.branch_scope import branch_scope_clause
from backend.core.ops.audit_log import record_event
from backend.models.connectors.accounts import ConnectorAccount
from backend.models.connectors.configs import ConnectorConfig

router = APIRouter(prefix="/connectors/accounts", tags=["connectors"])


def owned_account(session, account_id, project_id, user, *, lock=False):
    if user.granted_scopes is not None or user.principal_kind != "user":
        raise HTTPException(403, "Sign in to manage connected accounts.")
    project = verify_project_access(session, project_id, user, capability="asset.write.content")
    account = (
        session.exec(
            select(ConnectorAccount).where(ConnectorAccount.id == account_id).with_for_update()
        ).one_or_none()
        if lock
        else session.get(ConnectorAccount, account_id)
    )
    if (
        account is None
        or account.tenant_id != project.tenant_id
        or str(account.owner_user_id) != user.user_id
    ):
        raise HTTPException(404, "Connection not found")
    virtual = ConnectorConfig(
        project_id=project_id,
        tenant_id=project.tenant_id,
        account_id=account.id,
        connector_type=account.connector_type,
        display_name=account.display_name,
        config_json=account.resource_config,
        credentials_encrypted="",
    )
    authorize_credential_edit(session, virtual, user)
    return project, account, virtual


def bound_connector(session, account_id, project_id):
    return session.exec(
        select(ConnectorConfig)
        .where(
            ConnectorConfig.account_id == account_id,
            ConnectorConfig.project_id == project_id,
            branch_scope_clause(ConnectorConfig),
        )
        .order_by(ConnectorConfig.created_at, ConnectorConfig.id)
    ).first()


@router.get("/{account_id}/credentials", response_model=ConnectorCredentialsStatus)
def account_credentials_status(
    account_id: uuid.UUID,
    project_id: uuid.UUID,
    user: AuthUser = Depends(get_current_user),
):
    with get_session() as session:
        _, account, virtual = owned_account(session, account_id, project_id, user)
        connector = bound_connector(session, account_id, project_id)
        if connector is not None:
            return get_connector_credentials_status(connector.id, user)
        _, spec = connector_source(account.connector_type)
        saved = []
        unreadable = False
        try:
            saved = sorted(
                key
                for key, value in stored_connector_credentials(session, virtual).items()
                if value not in (None, "")
            )
        except StoredCredentialsUnreadable:
            unreadable = True
        keys = spec.auth.setting_keys() if spec.auth else set()
        return ConnectorCredentialsStatus(
            connector_id=account.id,
            connector_type=account.connector_type,
            sign_in="provider"
            if account_signs_in_with_provider(spec, account)
            else "fields"
            if spec.credentials_schema.get("properties")
            else "none",
            can_edit=True,
            saved=saved,
            unreadable=unreadable,
            auth_settings={
                key: account.resource_config[key] for key in keys if key in account.resource_config
            },
        )


@router.post("/{account_id}/credentials")
async def rotate_account_credentials(
    account_id: uuid.UUID,
    project_id: uuid.UUID,
    body: ConnectorCredentialsRotation,
    request: Request,
    user: AuthUser = Depends(get_current_user),
):
    with get_session() as session:
        project, account, virtual = owned_account(session, account_id, project_id, user, lock=True)
        connector = bound_connector(session, account_id, project_id)
        if connector is not None:
            connector_id = connector.id
        else:
            connector_id = None
            _, spec = connector_source(account.connector_type)
            if account_signs_in_with_provider(spec, account):
                raise HTTPException(400, "Reconnect this account using provider sign-in.")
            if not spec.credentials_schema.get("properties"):
                raise HTTPException(400, "This account does not need a key or password.")
            config = _updated_config(spec, account.resource_config, body.auth_settings)
            credentials = _validated_credentials(session, virtual, spec, body, config)
            validate_access(
                session,
                project,
                user,
                account.connector_type,
                ConnectionAccess.model_validate(account.model_dump()),
            )
            save_connector_credentials(session, virtual, credentials)
            account.resource_config = config
            # Finishing resource selection remains a separate, explicit step.
            if account.status == "revoked":
                account.status = "configuring"
            session.add(account)
            record_event(
                session=session,
                event_type="connector.account.credentials.rotated",
                actor=user,
                target_type="connector_account",
                target_id=str(account.id),
                details={"project_id": str(project_id), "connector_type": account.connector_type},
                required=True,
            )
            session.commit()
    if connector_id is not None:
        result = await rotate_connector_credentials(connector_id, body, request, user)
        return {"connection_test": result.connection_test.model_dump()}
    return {
        "connection_test": asdict(
            untested_outcome("Saved. Add a data source to test this account.")
        )
    }
