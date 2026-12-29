"""What an app's actions send to other apps, beside the field edits that write back.

Reads configuration only: no provider is called, and nothing here grants access.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterable

from sqlmodel import Session

from backend.core.connectors.service_state import connection_in_service
from backend.core.connectors.writers import write_action
from backend.core.ontology.branch_scope import visible_scoped_row_or_none
from backend.models.connectors.accounts import ConnectorAccount
from backend.models.connectors.configs import ConnectorConfig
from backend.models.knowledge.ontology_operations import OntologyOperationTypeDefinition
from backend.models.tables.source_writeback_review import WritebackSend


def _problem(session: Session, connector: ConnectorConfig | None, action: str) -> str | None:
    if connector is None:
        return "Lodge can no longer see this connection."
    account = session.get(ConnectorAccount, connector.account_id) if connector.account_id else None
    if not connection_in_service(connector.status, connector.last_error_kind) or (
        account is not None and account.status != "active"
    ):
        return "The connection needs reconnecting."
    if account is not None and action not in account.allowed_actions:
        return "The connection does not allow this yet."
    return None


def connector_sends(
    session: Session, operations: Iterable[OntologyOperationTypeDefinition]
) -> list[WritebackSend]:
    sends = []
    for operation in operations:
        config = operation.adapter_config or {}
        if operation.execution_adapter != "connector_write":
            continue
        try:
            connector_id = uuid.UUID(str(config.get("connector_id")))
        except ValueError:
            continue
        kind = str(config.get("connector_type") or "")
        action = write_action(
            kind, str(config.get("record_type") or ""), str(config.get("operation") or "")
        )
        connector = visible_scoped_row_or_none(session, ConnectorConfig, connector_id)
        sends.append(
            WritebackSend(
                operation=operation.name,
                label=operation.display_name,
                kind=kind,
                connection_name=connector.display_name if connector is not None else kind,
                action=action,
                problem=_problem(session, connector, action),
            )
        )
    return sorted(sends, key=lambda send: (send.connection_name.casefold(), send.label.casefold()))


__all__ = ["connector_sends"]
