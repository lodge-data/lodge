"""DataTable compaction worker runner."""

from __future__ import annotations

import logging
import uuid
from collections.abc import Callable
from typing import Any

logger = logging.getLogger(__name__)


def run_datatable_compaction(
    datatable_id: str,
    *,
    refresh_settings: Callable[[], None],
    get_session: Callable[[], Any],
) -> None:
    """Run threshold-checked DataTable compaction from a worker actor."""

    from sqlmodel import col, select

    from backend.core.tables.transactions import (
        compact_datatable,
        should_compact,
    )
    from backend.models.tables.files import DataTableFile, DataTableStats

    dtid = uuid.UUID(datatable_id)
    refresh_settings()

    try:
        with get_session() as session:
            stats = session.get(DataTableStats, dtid)
            if stats is None:
                logger.info("Compaction skipped: no stats row for %s", dtid)
                return
            active_data = session.scalars(
                select(DataTableFile).where(
                    DataTableFile.datatable_id == dtid,
                    col(DataTableFile.end_transaction_id).is_(None),
                    DataTableFile.content == "data",
                )
            ).all()
            active_delete = session.scalars(
                select(DataTableFile).where(
                    DataTableFile.datatable_id == dtid,
                    col(DataTableFile.end_transaction_id).is_(None),
                    DataTableFile.content == "delete",
                )
            ).all()
            deleted_rows = sum(f.row_count for f in active_delete)
            if not should_compact(
                active_data_files=len(active_data),
                active_delete_files=len(active_delete),
                deleted_rows=deleted_rows,
                live_rows=stats.record_count,
            ):
                logger.info(
                    "Compaction skipped (threshold not met) for %s: "
                    "data=%d delete=%d deleted_rows=%d live=%d",
                    dtid,
                    len(active_data),
                    len(active_delete),
                    deleted_rows,
                    stats.record_count,
                )
                return

            result = compact_datatable(session, datatable_id=dtid)
            session.commit()
            logger.info(
                "Compaction complete: datatable=%s tx=%s files_compacted=%d rows=%d skipped=%s",
                dtid,
                result.transaction_id,
                result.files_compacted,
                result.rows_in_snapshot,
                result.skipped_reason,
            )
    except Exception:
        logger.exception("Compaction failed for datatable %s", dtid)
        raise
