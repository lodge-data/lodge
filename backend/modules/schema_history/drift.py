"""Schema drift detection + alert emission.

``expected_schema`` is the operator's declared canonical
column list. When a new snapshot lands via the save-path hook, the
drift-check compares the latest snapshot to ``expected_schema``; a
non-empty diff becomes a ``datatable.schema.drift`` domain event so
downstream consumers (notifications, search, etc.) can
notify the operator.

Expected schema is opt-in — tables with ``expected_schema=None``
never trigger drift. This keeps new tables quiet until the
operator formally pins what "correct" looks like.
"""

from __future__ import annotations

import logging
from typing import Any, Optional

from sqlmodel import Session

from backend.models.tables.data_tables import DataTable
from backend.modules.schema_history.diff import SchemaDiff, diff_schemas

logger = logging.getLogger(__name__)


def schema_drift(table: DataTable) -> Optional[SchemaDiff]:
    """Return the diff from ``expected_schema`` to the table's
    current columns. ``None`` when no expected schema is declared —
    callers treat that as "no drift signal today"."""
    if table.expected_schema is None:
        return None
    diff = diff_schemas(table.expected_schema, table.columns)
    return diff


def emit_drift_event_if_drifted(
    session: Session,
    *,
    table: DataTable,
    observed_schema: list[dict[str, Any]],
) -> Optional[SchemaDiff]:
    """Check for drift against ``observed_schema`` and persist a
    domain event when the columns diverge from the pinned shape.

    Returns the non-empty diff, or ``None`` when there's no expected
    schema or no drift. Emission failures are logged and swallowed
    — drift alerting is observability, not a critical path.
    """
    if table.expected_schema is None:
        return None
    diff = diff_schemas(table.expected_schema, observed_schema)
    if diff.is_empty:
        return None
    try:
        from backend.modules.events import build_domain_event, publish_and_persist

        event = build_domain_event(
            tenant_id=table.tenant_id,
            actor_id=None,
            verb="datatable.schema.drift",
            asset_kind="datatable",
            asset_id=table.id,
            project_id=table.project_id,
            payload={
                "added": diff.added,
                "removed": diff.removed,
                "type_changed": diff.type_changed,
            },
        )
        publish_and_persist(session, event)
    except Exception:  # noqa: BLE001
        logger.exception("failed to emit schema drift event for datatable=%s", table.id)
    return diff
