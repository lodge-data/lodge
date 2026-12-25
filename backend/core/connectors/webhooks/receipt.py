"""Authenticate a provider, enforce connector policy, then durably accept its event."""

import uuid

from fastapi import HTTPException
from sqlalchemy.dialects.postgresql import insert
from sqlmodel import Session

from backend.core.connectors.security.accounts import load_connector_credentials
from backend.core.connectors.service_state import connection_in_service
from backend.core.connectors.webhooks.verifiers import (
    VERIFIERS,
    VerifiedWebhook,
    verify_provider_webhook,
)
from backend.core.middleware.tenant_context import tenant_scope
from backend.core.ontology.branch_scope import current_project_branch_id
from backend.core.ontology.branch_visibility import is_main_owned
from backend.core.policies.project_policy import (
    ProjectPolicyError,
    ProjectPolicyOperation,
    enforce_project_policy,
)
from backend.models.connectors.configs import ConnectorConfig
from backend.models.connectors.webhook_events import ConnectorWebhookEvent
from backend.models.projects.projects import Project


def accept_webhook(
    session: Session, connector_id: uuid.UUID, body: bytes, headers: dict
) -> VerifiedWebhook:
    if current_project_branch_id() is not None:
        raise HTTPException(401, "Webhook authentication failed")
    connector = session.get(ConnectorConfig, connector_id)
    if (
        connector is None
        or connector.connector_type not in VERIFIERS
        or not connection_in_service(connector.status, connector.last_error_kind)
        or not is_main_owned(connector)
        or (connector.config_json or {}).get("webhook_enabled") is not True
    ):
        raise HTTPException(401, "Webhook authentication failed")
    with tenant_scope(connector.tenant_id):
        try:
            credentials = load_connector_credentials(session, connector, background=True)
            verified = verify_provider_webhook(session, connector, credentials, body, headers)
        except (ValueError, UnicodeError, HTTPException):
            raise HTTPException(401, "Webhook authentication failed") from None
        project = session.get(Project, connector.project_id)
        if project is None or project.owner_id is None:
            raise HTTPException(403, "Connector project is unavailable")
        try:
            enforce_project_policy(
                session,
                project_id=connector.project_id,
                operation=ProjectPolicyOperation.WORKSPACE_SYNC,
                actor_id=project.owner_id,
            )
        except ProjectPolicyError:
            raise HTTPException(403, "Project policy blocks webhook ingestion") from None
        event = ConnectorWebhookEvent(
            connector_id=connector.id,
            event_id=verified.event_id,
            project_id=connector.project_id,
            tenant_id=connector.tenant_id,
            raw_body=verified.raw_body,
        )
        session.execute(
            insert(ConnectorWebhookEvent)
            .values(**event.model_dump())
            .on_conflict_do_nothing(index_elements=["connector_id", "event_id"])
        )
        session.commit()
        return verified
