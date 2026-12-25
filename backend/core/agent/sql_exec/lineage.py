"""Lineage emission for materialized agent SQL outputs."""

from __future__ import annotations

import logging
import uuid
from hashlib import sha256
from typing import Any

from backend.models.tables.data_tables import DataTable

logger = logging.getLogger(__name__)


def _emit_ctas_lineage(
    session: Any,
    *,
    source_tables: list[DataTable],
    output_table: DataTable,
    sql: str,
    save_as: str,
    user_id: uuid.UUID | None,
) -> None:
    """Record table-level lineage for an ``exec_project_sql`` materialization."""
    if not source_tables:
        return

    import backend.core.agent.sql_exec.tool as surface
    from backend.modules.assets import AssetKind
    from backend.modules.lineage.service import record_edge

    with session.begin_nested():
        emitted: set[uuid.UUID] = set()
        for source in source_tables:
            if source.id in emitted:
                continue
            emitted.add(source.id)
            if source.project_id != output_table.project_id:
                logger.warning(
                    "exec_project_sql refused cross-project lineage edge %s -> %s",
                    source.id,
                    output_table.id,
                )
                continue
            record_edge(
                session,
                upstream_kind=AssetKind.DATATABLE,
                upstream_id=source.id,
                downstream_kind=AssetKind.DATATABLE,
                downstream_id=output_table.id,
                edge_type=surface._CTAS_LINEAGE_EDGE_TYPE,
                edge_metadata={
                    "source": "exec_project_sql",
                    "source_pg_table_name": source.pg_table_name,
                    "save_as": save_as,
                    "sql_hash": sha256(sql.encode("utf-8")).hexdigest(),
                },
                tenant_id=output_table.tenant_id,
                created_by=user_id,
            )
    session.commit()
