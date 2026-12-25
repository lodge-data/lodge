"""Reference checks for a notification step's destination: in-app, email, or Slack."""

from __future__ import annotations

from typing import Any

from sqlmodel import Session

from backend.models.communications.alert_channels import AlertChannel
from backend.models.connectors.configs import ConnectorConfig
from backend.models.projects.projects import Project
from backend.modules.communications.email_sender import EMAIL_PROVIDERS
from backend.modules.managed_pipelines.errors import ManagedPipelineValidationError
from backend.modules.managed_pipelines.validation.refs import coerce_uuid, require_tenant_row


def validate_notification_config(
    session: Session, project: Project, config: dict[str, Any]
) -> None:
    channel_id_value = config.get("channel_id")
    if channel_id_value:
        channel_id = coerce_uuid(channel_id_value, "channel_id")
        require_tenant_row(session, AlertChannel, channel_id, project, "channel_id")
    destination = str(config.get("destination") or "").strip()
    if destination == "slack":
        # A Slack destination is a channel ID, a Slack user ID, or an email,
        # checked against the Slack writer with the connection it names.
        from backend.modules.managed_pipelines.runtime.connector_writeback import (
            validate_slack_notification,
        )

        validate_slack_notification(session, project, config)
        return
    delivery_destination = str(config.get("delivery_destination") or "").strip()
    if delivery_destination and "@" not in delivery_destination:
        raise ManagedPipelineValidationError("delivery_destination must be an email")
    if destination == "email":
        _validate_email(session, project, config, delivery_destination)


def _validate_email(
    session: Session, project: Project, config: dict[str, Any], delivery_destination: str
) -> None:
    if not delivery_destination:
        raise ManagedPipelineValidationError("email destination requires delivery_destination")
    provider = str(config.get("provider") or "").strip().lower()
    if provider and provider not in EMAIL_PROVIDERS:
        raise ManagedPipelineValidationError(f"email provider must be one of {EMAIL_PROVIDERS}")
    if provider == "gmail":
        # Gmail sends AS the connected account, so there is no from_address to
        # validate; an explicit connector_id must reference a Gmail connector in
        # this project.
        if config.get("connector_id"):
            gmail_connector_id = coerce_uuid(config["connector_id"], "connector_id")
            gmail_connector = require_tenant_row(
                session, ConnectorConfig, gmail_connector_id, project, "connector_id"
            )
            if (
                gmail_connector.connector_type != "gmail"
                or gmail_connector.project_id != project.id
            ):
                raise ManagedPipelineValidationError(
                    "connector_id must reference a Gmail connector in this project"
                )
    elif provider == "smtp":
        # SMTP sends as the tenant's smtp.from_address / smtp.username secret,
        # so, like gmail, there is no node-config from_address to validate.
        return
    elif config.get("from_address") and "@" not in str(config.get("from_address")):
        raise ManagedPipelineValidationError("email from_address must be an email address")
