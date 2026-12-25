"""Release a connection's provider credentials for one read or write.

Every provider request re-checks the connection's project, tenant, status,
and account grant for the requested action, then refreshes an expiring OAuth
token under the account lock so concurrent readers and writers never discard
a rotated refresh token.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from typing import Any, Callable

from fastapi import HTTPException
from sqlmodel import Session, select

from backend.core.connectors.oauth.account_tokens import account_credentials
from backend.core.connectors.oauth.flow import OAuthFlowError, OAuthReconnectRequired
from backend.core.connectors.security.accounts import (
    load_connector_credentials,
    require_connection_owner,
    save_connector_credentials,
)
from backend.core.connectors.service_state import (
    connection_in_service,
    stopped_connection_reason,
)
from backend.models.connectors.accounts import ConnectorAccount
from backend.models.connectors.configs import ConnectorConfig


class ConnectionUnavailable(RuntimeError):
    """The connection cannot be used for this request; the message is operator-safe."""


@dataclass(frozen=True)
class ConnectionGrant:
    """The provider credentials and saved settings released for one request."""

    credentials: dict[str, Any]
    config: dict[str, Any]


def open_connection(
    session_factory: Callable[[], Session],
    *,
    connector_id: uuid.UUID,
    project_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
    connector_type: str,
    actor_id: uuid.UUID | str | None,
    background: bool,
    action: str,
) -> ConnectionGrant:
    with session_factory() as session:
        connector = session.exec(
            select(ConnectorConfig)
            .where(
                ConnectorConfig.id == connector_id,
                ConnectorConfig.project_id == project_id,
                ConnectorConfig.tenant_id == tenant_id,
            )
            .with_for_update()
        ).first()
        if connector is None or connector.connector_type != connector_type:
            raise ConnectionUnavailable("The connection is unavailable in this project.")
        if not connection_in_service(connector.status, connector.last_error_kind):
            raise ConnectionUnavailable(
                stopped_connection_reason(session, connector)
                or "The connection is unavailable in this project."
            )
        account = None
        if connector.account_id is not None:
            account = session.exec(
                select(ConnectorAccount)
                .where(ConnectorAccount.id == connector.account_id)
                .with_for_update()
            ).one_or_none()
        try:
            credentials = load_connector_credentials(
                session, connector, actor_id=actor_id, action=action, background=background
            )
            if account is not None:
                credentials = account_credentials(session, account)
        except HTTPException as exc:
            raise ConnectionUnavailable(str(exc.detail)) from exc
        except OAuthReconnectRequired as exc:
            if account is not None:
                account.status = "expired"
                session.add(account)
                session.commit()
            raise ConnectionUnavailable("Sign-in expired. Reconnect the account.") from exc
        except OAuthFlowError as exc:
            raise ConnectionUnavailable(
                "The provider could not refresh this connection's sign-in. Try again."
            ) from exc
        session.commit()
        return ConnectionGrant(
            credentials={k: v for k, v in credentials.items() if not k.startswith("__lodge_")},
            config=dict(connector.config_json or {}),
        )


def store_credential(
    session_factory: Callable[[], Session],
    connector: Any,
    *,
    actor_id: uuid.UUID | str | None,
    name: str,
    value: str,
) -> None:
    """Save one provider secret on the connection's credentials (owner only)."""
    with session_factory() as session:
        current = session.exec(
            select(ConnectorConfig)
            .where(
                ConnectorConfig.id == connector.id,
                ConnectorConfig.project_id == connector.project_id,
                ConnectorConfig.tenant_id == connector.tenant_id,
            )
            .with_for_update()
        ).first()
        if current is None or actor_id is None:
            raise ConnectionUnavailable("The connection is unavailable in this project.")
        try:
            require_connection_owner(session, current, str(actor_id))
            credentials = load_connector_credentials(session, current, actor_id=actor_id)
        except HTTPException as exc:
            raise ConnectionUnavailable(str(exc.detail)) from exc
        credentials[name] = value
        save_connector_credentials(session, current, credentials)
        session.commit()
