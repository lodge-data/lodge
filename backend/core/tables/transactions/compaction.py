"""Compaction policy and execution for DataTable transaction files."""

from __future__ import annotations

import logging
import uuid

from sqlmodel import Session, col, select

from backend.core.ontology.branch_scope import current_project_branch_id
from backend.core.project_branches.runtime import current_project_branch_argument
from backend.core.tables.storage.tenant import datatable_storage_scope
from backend.core.tables.transactions.common import (
    _acquire_datatable_write_lock,
    _assert_datatable_write_scope,
)
from backend.core.tables.transactions.compaction_groups import (
    DEFAULT_COMPACT_GROUP_MAX_BYTES,
    DEFAULT_COMPACT_GROUP_MAX_ROWS,
    GroupResult,
    compact_group,
    delete_targets,
    plan_next_group,
    stored_size_bytes,
)
from backend.core.tables.transactions.types import CompactionResult, TransactionCommitError
from backend.models.tables.files import (
    CONTENT_DATA,
    CONTENT_DELETE,
    DataTableFile,
    DataTableStats,
)

logger = logging.getLogger(__name__)

# DuckLake's defaults from
# ``~/references/ducklake/.../ducklake_metadata_info.hpp:417-468``.
# Compaction triggers when EITHER threshold is exceeded, not both.
DEFAULT_COMPACT_FILE_COUNT_THRESHOLD = 32
DEFAULT_COMPACT_DELETE_RATIO_THRESHOLD = 0.30


def _maybe_enqueue_compaction(
    *,
    datatable_id: uuid.UUID,
    stats: DataTableStats,
) -> None:
    """Auto-trigger background compaction when post-write stats cross the threshold."""
    try:
        from sqlalchemy import func
        from sqlmodel import Session as _Session

        sess = _Session.object_session(stats)
        if sess is None:
            return

        deleted_rows = (
            sess.scalar(
                select(func.coalesce(func.sum(DataTableFile.row_count), 0)).where(
                    DataTableFile.datatable_id == datatable_id,
                    col(DataTableFile.end_transaction_id).is_(None),
                    DataTableFile.content == CONTENT_DELETE,
                )
            )
            or 0
        )
        active_data = (
            sess.scalar(
                select(func.count(col(DataTableFile.id))).where(
                    DataTableFile.datatable_id == datatable_id,
                    col(DataTableFile.end_transaction_id).is_(None),
                    DataTableFile.content == CONTENT_DATA,
                )
            )
            or 0
        )
        active_delete = (
            sess.scalar(
                select(func.count(col(DataTableFile.id))).where(
                    DataTableFile.datatable_id == datatable_id,
                    col(DataTableFile.end_transaction_id).is_(None),
                    DataTableFile.content == CONTENT_DELETE,
                )
            )
            or 0
        )

        if not should_compact(
            active_data_files=int(active_data),
            active_delete_files=int(active_delete),
            deleted_rows=int(deleted_rows),
            live_rows=int(stats.record_count),
        ):
            return

        # Debounce: a streaming sync crosses the threshold on EVERY commit
        # once fragmented, and unconditional sends queue duplicate
        # full-table rewrites, starving the shared connectors queue. One in-flight compaction per
        # table is enough. Successful workers release their own token so a
        # busy stream does not stay fragmented for the rest of the window.
        from backend.core.clients.redis import get_redis

        debounce_key = f"lodge:compaction-enqueued:{datatable_id}"
        enqueue_token: str | None = None
        try:
            token = uuid.uuid4().hex
            if not get_redis().set(debounce_key, token, nx=True, ex=300):
                return
            enqueue_token = token
        except Exception:
            logger.warning(
                "Compaction debounce unavailable; enqueueing anyway for %s",
                datatable_id,
            )

        from backend.workers.ingest import compact_datatable_actor

        try:
            compact_datatable_actor.send_with_options(
                kwargs={
                    "datatable_id": str(datatable_id),
                    "project_branch_id": current_project_branch_argument(),
                    "enqueue_token": enqueue_token,
                },
                tenant_id=str(stats.tenant_id) if stats.tenant_id is not None else None,
            )
        except Exception:
            release_compaction_enqueue(str(datatable_id), enqueue_token)
            raise
        logger.info(
            "Enqueued compaction for datatable=%s "
            "(active_data=%d active_delete=%d deleted_rows=%d live=%d)",
            datatable_id,
            int(active_data),
            int(active_delete),
            int(deleted_rows),
            stats.record_count,
        )
    except Exception:
        logger.warning(
            "Failed to evaluate / enqueue compaction for datatable=%s; "
            "compaction will be re-evaluated on the next commit.",
            datatable_id,
            exc_info=True,
        )


def release_compaction_enqueue(datatable_id: str, enqueue_token: str | None) -> None:
    """Release only this enqueue's claim, never a successor's claim."""
    if enqueue_token is None:
        return
    from redis.exceptions import WatchError

    from backend.core.clients.redis import get_redis

    try:
        with get_redis().pipeline() as pipe:
            key = f"lodge:compaction-enqueued:{datatable_id}"
            pipe.watch(key)
            if pipe.get(key) != enqueue_token.encode():
                return
            pipe.multi()
            pipe.delete(key)
            pipe.execute()
    except WatchError:
        return  # Another delivery replaced the token; its claim must remain.
    except Exception:
        logger.warning(
            "Could not re-arm compaction for %s; its claim will expire", datatable_id, exc_info=True
        )


def should_compact(
    *,
    active_data_files: int,
    active_delete_files: int,
    deleted_rows: int,
    live_rows: int,
    file_count_threshold: int = DEFAULT_COMPACT_FILE_COUNT_THRESHOLD,
    delete_ratio_threshold: float = DEFAULT_COMPACT_DELETE_RATIO_THRESHOLD,
) -> bool:
    """Return True if compaction should run for these stats."""
    if active_data_files + active_delete_files == 0:
        return False
    if active_data_files + active_delete_files >= file_count_threshold:
        return True
    if live_rows > 0:
        ratio = deleted_rows / max(1, live_rows + deleted_rows)
        if ratio >= delete_ratio_threshold:
            return True
    return False


def compact_datatable(
    session: Session,
    *,
    datatable_id: uuid.UUID,
    max_group_rows: int = DEFAULT_COMPACT_GROUP_MAX_ROWS,
    max_group_bytes: int = DEFAULT_COMPACT_GROUP_MAX_BYTES,
) -> CompactionResult:
    """Rewrite a DataTable's fragmented files in bounded, committed groups.

    Every iteration takes the table write lock, re-reads the active file set,
    plans the next group from that fresh state, streams it into one new file,
    swaps the file set, and COMMITS. Peak memory is one streamed batch however
    large the table is, and every commit boundary is a fully readable table:
    a worker killed mid-run loses at most the group in flight, and the next
    run continues from the committed state, because planning skips files that
    are already compact. Lock release between groups lets appends and upserts
    interleave; they see either the pre- or post-swap file set, never a mix.
    """
    from backend.core.tables.ingestion.branching import visible_table_or_none
    from backend.models.tables.data_tables import STORAGE_FORMAT_ICEBERG

    last: GroupResult | None = None
    files_closed = 0
    rows_written = 0
    while True:
        dt = visible_table_or_none(session, datatable_id)
        if dt is None:
            raise TransactionCommitError(f"DataTable {datatable_id} not found.")
        if dt.project_branch_id != current_project_branch_id():
            # Compaction rewrites files without changing a single logical row.
            # Copying an inherited table for it would manufacture a branch
            # change, and therefore a merge conflict, out of pure maintenance.
            # The table is compacted from the scope that owns it instead.
            return _skipped("table is not owned by the selected project branch")
        if dt.storage_format == STORAGE_FORMAT_ICEBERG:
            return _skipped("iceberg tables are compacted by table maintenance")
        _assert_datatable_write_scope(dt)
        _acquire_datatable_write_lock(session, dt.id)

        active = list(
            session.scalars(
                select(DataTableFile)
                .where(
                    DataTableFile.datatable_id == dt.id,
                    col(DataTableFile.end_transaction_id).is_(None),
                )
                .order_by(col(DataTableFile.file_order), col(DataTableFile.created_at))
            )
        )
        if not active and last is None:
            return _skipped("no active files")

        # Delete-vector decoding, HEADs for unrecorded sizes, and the group
        # rewrite all touch object storage, so bind the table's tenant for the
        # whole iteration exactly as the commit paths do.
        with datatable_storage_scope(dt.tenant_id):
            targets_by_delete_file = {
                f.id: delete_targets(f) for f in active if f.content == CONTENT_DELETE
            }
            deleted_by_file: dict[uuid.UUID, int] = {}
            for targets in targets_by_delete_file.values():
                for fid, count in targets.items():
                    deleted_by_file[fid] = deleted_by_file.get(fid, 0) + count
            group = plan_next_group(
                [f for f in active if f.content == CONTENT_DATA],
                deleted_by_file,
                lambda f: stored_size_bytes(session, f),
                max_rows=max_group_rows,
                max_bytes=max_group_bytes,
            )
            if group is None:
                session.commit()
                break
            last = compact_group(
                session,
                dt=dt,
                group=group,
                active_files=active,
                delete_targets_by_file=targets_by_delete_file,
            )
        session.commit()
        files_closed += last.files_closed
        rows_written += last.rows_written

    if last is None:
        return _skipped("already compact")
    return CompactionResult(
        transaction_id=last.transaction.id,
        snapshot_object_key=last.parquet_object_key,
        files_compacted=files_closed,
        rows_in_snapshot=rows_written,
        skipped_reason=None,
    )


def _skipped(reason: str) -> CompactionResult:
    return CompactionResult(
        transaction_id=None,
        snapshot_object_key=None,
        files_compacted=0,
        rows_in_snapshot=0,
        skipped_reason=reason,
    )


__all__ = [
    "DEFAULT_COMPACT_DELETE_RATIO_THRESHOLD",
    "DEFAULT_COMPACT_FILE_COUNT_THRESHOLD",
    "DEFAULT_COMPACT_GROUP_MAX_BYTES",
    "DEFAULT_COMPACT_GROUP_MAX_ROWS",
    "_maybe_enqueue_compaction",
    "compact_datatable",
    "should_compact",
]
