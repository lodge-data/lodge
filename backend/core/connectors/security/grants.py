"""Validated account grants shared by connector creation and OAuth."""

from __future__ import annotations

import uuid
from typing import Literal

from fastapi import HTTPException
from pydantic import BaseModel, Field
from sqlmodel import Session

from backend.core.auth.base import AuthUser
from backend.core.auth.project_access import verify_project_access
from backend.core.connectors.security.crypto import encrypt_credentials
from backend.models.connectors.accounts import ConnectorAccount
from backend.models.connectors.configs import ConnectorConfig
from backend.models.projects.projects import Project
from backend.modules.permissions.tenant_roles import resolve_tenant_capabilities


class ConnectionAccess(BaseModel):
    audience: Literal["personal", "projects", "tenant"] = "personal"
    project_ids: list[uuid.UUID] = Field(default_factory=list)
    allowed_actions: list[str] = Field(default_factory=lambda: ["read"])
    background_enabled: bool = False


def supported_actions(connector_type: str) -> list[str]:
    actions = ["read"]
    if connector_type == "gmail":
        actions.append("gmail.send")
    from backend.core.connectors.writers import write_actions

    actions.extend(write_actions(connector_type))
    return actions


def validate_access(
    session: Session,
    project: Project,
    user: AuthUser,
    connector_type: str,
    access: ConnectionAccess,
) -> None:
    from backend.core.connectors.security.policy import enforce_tenant_connector_policy

    enforce_tenant_connector_policy(
        session,
        project.tenant_id,
        audience=access.audience,
        actions=access.allowed_actions,
        background=access.background_enabled,
    )
    if access.audience == "personal" and access.background_enabled:
        raise HTTPException(
            status_code=400,
            detail=(
                "A personal login already runs your own scheduled pipelines. Share it "
                "with projects to let pipelines other people own use it unattended."
            ),
        )
    if user.principal_kind != "user":
        raise HTTPException(status_code=403, detail="Connect using an individual account.")
    verify_project_access(session, project.id, user, capability="asset.write.content")
    if access.audience == "tenant":
        if project.tenant_id is None or not (
            user.is_admin
            or (
                user.granted_project_ids is None
                and "tenant.integration.manage"
                in resolve_tenant_capabilities(
                    session, tenant_id=project.tenant_id, user_id=uuid.UUID(user.user_id)
                )
            )
        ):
            raise HTTPException(
                status_code=403,
                detail="Only an organization administrator can share organization-wide.",
            )
    if access.audience == "projects":
        if project.id not in access.project_ids:
            raise HTTPException(
                status_code=400, detail="Include the current project in connection access."
            )
        for project_id in set(access.project_ids):
            target = session.get(Project, project_id)
            if target is None or target.tenant_id != project.tenant_id:
                raise HTTPException(status_code=404, detail="Project not found")
            verify_project_access(session, project_id, user, capability="asset.write.content")
    elif access.project_ids:
        raise HTTPException(
            status_code=400, detail="Project selection requires selected-project access."
        )
    if "read" not in access.allowed_actions or not set(access.allowed_actions) <= set(
        supported_actions(connector_type)
    ):
        raise HTTPException(status_code=400, detail="Choose supported connection permissions.")


def create_account(
    session: Session,
    *,
    project: Project,
    user: AuthUser,
    connector_type: str,
    display_name: str,
    credentials: dict,
    config: dict,
    access: ConnectionAccess,
) -> ConnectorAccount:
    validate_access(session, project, user, connector_type, access)
    account = ConnectorAccount(
        tenant_id=project.tenant_id,
        owner_user_id=uuid.UUID(user.user_id),
        connector_type=connector_type,
        display_name=display_name,
        credentials_encrypted=encrypt_credentials(credentials),
        resource_config=config,
        **access.model_dump(exclude={"project_ids"}),
        project_ids=[str(value) for value in access.project_ids],
    )
    session.add(account)
    session.flush()
    from backend.modules.events.bus import emit_domain_event

    emit_domain_event(
        session,
        "connector.account.created",
        actor_id=uuid.UUID(user.user_id),
        tenant_id=project.tenant_id,
        project_id=project.id,
        payload={
            "account_id": str(account.id),
            "connector_type": connector_type,
            "audience": account.audience,
            "project_ids": account.project_ids,
            "allowed_actions": account.allowed_actions,
            "background_enabled": account.background_enabled,
        },
    )
    return account


def bind_account(connector: ConnectorConfig, account: ConnectorAccount) -> None:
    connector.account_id = account.id
    connector.credentials_encrypted = encrypt_credentials({"__lodge_account_id": str(account.id)})


def credentials_for_configuration(
    session: Session, connector: ConnectorConfig, config: dict, user: AuthUser
) -> dict:
    """Validate an owner edit without requiring an inactive binding to run."""
    from backend.core.connectors.security.accounts import (
        enforce_resource_config,
        require_account_access,
        require_connection_owner,
    )
    from backend.core.connectors.security.crypto import decrypt_credentials

    require_connection_owner(session, connector, user.user_id)
    if connector.account_id is None:
        return decrypt_credentials(connector.credentials_encrypted)
    account = session.get(ConnectorAccount, connector.account_id)
    if (
        account is None
        or account.tenant_id != connector.tenant_id
        or account.status not in {"active", "configuring"}
    ):
        raise HTTPException(403, "Connection unavailable. Reconnect the account.")
    project = session.get(Project, connector.project_id)
    if project is None:
        raise HTTPException(404, "Project not found")
    validate_access(
        session,
        project,
        user,
        connector.connector_type,
        ConnectionAccess.model_validate(account.model_dump()),
    )
    if account.status == "active":
        require_account_access(
            session,
            account,
            tenant_id=connector.tenant_id,
            project_id=connector.project_id,
            actor_id=user.user_id,
        )
        enforce_resource_config(account, config)
    return decrypt_credentials(account.credentials_encrypted)
