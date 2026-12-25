"""Connection prerequisites, checked before a caller starts an external action."""

from __future__ import annotations

import uuid

from fastapi import HTTPException
from pydantic import BaseModel, Field
from sqlmodel import Session

from backend.core.connectors.security.accounts import load_connector_credentials
from backend.core.connectors.security.policy import tenant_connector_policy
from backend.core.connectors.service_state import (
    connection_in_service,
    stopped_connection_reason,
)
from backend.core.ontology.branch_scope import visible_scoped_row_or_none
from backend.models.connectors.configs import ConnectorConfig


class ConnectionRequired(HTTPException):
    """The step has not executed and needs an explicitly authorized connection."""


class ConnectionRequirement(BaseModel):
    connector_type: str
    actions: list[str] = Field(default_factory=lambda: ["read"], min_length=1)
    background: bool = False
    #: Provider OAuth scopes the step needs. A connection signed in before one
    #: of them was requested must sign in again; ``reason`` then says so.
    scopes: list[str] = Field(default_factory=list)
    reason: str | None = None

    def needed(self, reason: str | None = None) -> HTTPException:
        # No credentials, inaccessible account IDs or resource configuration leave
        # this boundary. A host can offer connection setup using this declaration.
        # Scopes and a reason appear only when a step uses them, so every other
        # requirement keeps its original shape.
        connection = self.model_dump(exclude={"scopes", "reason"})
        if self.scopes:
            connection["scopes"] = self.scopes
        if reason:
            connection["reason"] = reason
        return ConnectionRequired(
            409,
            detail={
                "code": "connection_required",
                "message": reason or "Connect an account with the access this step needs.",
                "connection": connection,
            },
        )


def missing_scopes(requirement: ConnectionRequirement, secrets: dict) -> list[str]:
    """Scopes the step needs that the connection's sign-in did not grant.

    A connection signed in before Lodge recorded granted scopes has none on
    record, which is exactly a connection made before the scope was requested.
    """
    from backend.core.connectors.oauth.providers import GRANTED_SCOPES_CREDENTIAL_KEY

    granted = set(secrets.get(GRANTED_SCOPES_CREDENTIAL_KEY) or [])
    return [scope for scope in requirement.scopes if scope not in granted]


def require_step_connection(
    session: Session,
    *,
    requirement: ConnectionRequirement,
    project_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
    actor_id: uuid.UUID | str | None,
    connector_id: uuid.UUID | None,
) -> ConnectorConfig:
    # A tenant ban cannot be repaired by signing in with a different account.
    policy = tenant_connector_policy(session, tenant_id)
    if (any(action != "read" for action in requirement.actions) and not policy.allow_writes) or (
        requirement.background and not policy.allow_background
    ):
        raise HTTPException(
            403, "This step’s connection access is disabled by organization policy."
        )
    connector = (
        visible_scoped_row_or_none(session, ConnectorConfig, connector_id) if connector_id else None
    )
    if connector is None:
        raise requirement.needed()
    if (
        connector.project_id != project_id
        or connector.tenant_id != tenant_id
        or connector.connector_type != requirement.connector_type
    ):
        raise HTTPException(404, "Connection not found")
    if not connection_in_service(connector.status, connector.last_error_kind):
        raise requirement.needed(stopped_connection_reason(session, connector, name_owner=True))
    try:
        for action in requirement.actions:
            credentials = load_connector_credentials(
                session,
                connector,
                actor_id=actor_id,
                action=action,
                background=requirement.background,
            )
    except HTTPException as exc:
        if exc.status_code not in {403, 404}:
            raise
        raise requirement.needed() from exc
    if missing_scopes(requirement, credentials):
        raise requirement.needed(
            requirement.reason
            or "This connection was signed in before Lodge asked for the access this step "
            "needs. Sign in again to grant it."
        )
    from backend.core.connectors.security.step_tokens import check_step_tokens

    check_step_tokens(connector, credentials, requirement)
    return connector
