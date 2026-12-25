"""Branch-safe access to the connector row a sync must record its state on."""

from __future__ import annotations

import uuid
from typing import Any

from backend.core.ontology.branch_scope import visible_scoped_row_or_none
from backend.models.connectors.configs import ConnectorConfig
from backend.modules.project_branches.copy_on_write import ensure_working_copy


def writable_connector(session: Any, connector_id: uuid.UUID) -> ConnectorConfig | None:
    """Return the connector row the checked-out branch may write, or None.

    Sync bookkeeping (last_sync_at, backoff, error state) is written after the
    sync has already done all of its real work, and the failure handler writes
    it on the error path. Refusing either write inside a branch destroyed the
    bookkeeping and left the connector with no backoff at all.
    """

    connector = visible_scoped_row_or_none(session, ConnectorConfig, connector_id)
    if connector is None:
        return None
    return ensure_working_copy(
        session,
        connector,
        resource_kind="connector",
        display_name=connector.display_name,
    )


__all__ = ["writable_connector"]
