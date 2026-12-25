"""The connection and grant-checked secrets a provider write runs with."""

from __future__ import annotations

from dataclasses import dataclass
from types import SimpleNamespace
from typing import Any

from fastapi import HTTPException
from sqlmodel import select

from backend.core.connectors.oauth.flow import OAuthFlowError
from backend.core.connectors.security.accounts import load_connector_credentials
from backend.core.connectors.service_state import (
    connection_in_service,
    stopped_connection_reason,
)
from backend.core.connectors.writers import ConnectorWriteError, WriteContext
from backend.models.connectors.configs import ConnectorConfig


@dataclass(frozen=True)
class WriteConnection:
    """What a writer may read about its connection: config and live secrets.

    ``account_linked`` secrets were refreshed under the shared account's lock,
    so their access token is current; otherwise the writer refreshes itself.
    """

    config: dict[str, Any]
    secrets: dict[str, Any]
    account_linked: bool


def write_connection(context: WriteContext, connector_type: str, action: str) -> WriteConnection:
    """Load the connection for ``context`` and the secrets ``action`` may use.

    Refuses a connection outside the write's project or tenant, of another app,
    or not active, and applies the connection's grants for ``action`` (the
    ``<connector_type>.<record_type>.<operation>`` write action). Account-linked
    connections refresh under the account lock.
    """
    from backend.core.connectors.oauth.account_tokens import credential_reader

    with context.session_factory() as session:
        connector = session.exec(
            select(ConnectorConfig).where(
                ConnectorConfig.id == context.connector_id,
                ConnectorConfig.project_id == context.project_id,
                ConnectorConfig.tenant_id == context.tenant_id,
            )
        ).first()
        if connector is None or connector.connector_type != connector_type:
            raise ConnectorWriteError(
                f"The {connector_type} connection is unavailable in this project."
            )
        if not connection_in_service(connector.status, connector.last_error_kind):
            raise ConnectorWriteError(
                stopped_connection_reason(session, connector)
                or f"The {connector_type} connection is unavailable in this project."
            )
        config = dict(connector.config_json or {})
        account_linked = connector.account_id is not None
        try:
            secrets = load_connector_credentials(
                session,
                connector,
                actor_id=context.actor_id,
                action=action,
                background=context.background,
            )
            if account_linked:
                secrets = credential_reader(
                    context.session_factory, connector, secrets, config, action=action
                )()
        except HTTPException as exc:
            raise ConnectorWriteError(str(exc.detail), status_code=exc.status_code) from exc
        except OAuthFlowError as exc:
            raise ConnectorWriteError(
                f"Reconnect the {connector_type} account before writing: {exc}"
            ) from exc
    return WriteConnection(config=config, secrets=secrets, account_linked=account_linked)


def write_requirement(
    connector_type: str, record_type_name: str, operation: str, *, background: bool
) -> Any:
    """The connection a write needs: its grant action, and any provider scopes."""
    from backend.core.connectors.security.requirements import ConnectionRequirement
    from backend.core.connectors.writers import write_action, write_record_types

    kind = next(
        (item for item in write_record_types(connector_type) if item.name == record_type_name),
        None,
    )
    return ConnectionRequirement(
        connector_type=connector_type,
        actions=[write_action(connector_type, record_type_name, operation)],
        background=background,
        scopes=list(kind.oauth_scopes) if kind else [],
        reason=(kind.reconnect_reason or None) if kind else None,
    )


def retire_rejected_token(context: WriteContext, token: str) -> None:
    """Mark a token the provider rejected so the connection shows it needs reconnecting."""
    from backend.core.connectors.security.step_tokens import record_rejected_token

    record_rejected_token(
        SimpleNamespace(
            id=context.connector_id, project_id=context.project_id, tenant_id=context.tenant_id
        ),
        token,
        session_factory=context.session_factory,
    )
