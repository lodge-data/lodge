"""Group planning and per-group execution for streaming DataTable compaction.

A compaction run is a sequence of independent, individually committed group
rewrites. Each group is a contiguous run of active data files (contiguous so
row order survives) bounded by live rows and bytes; the group's live rows are
streamed into one new parquet file, the inputs are closed, and any delete
vector that pointed at them is rewritten to hold only positions that still
target active files. Peak memory is one streamed batch, not the table, and a
run that dies between groups leaves a table that is fully readable and that
the next run simply continues.
"""

from __future__ import annotations

import logging
import tempfile
import uuid
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import pandas as pd
from sqlmodel import Session

from backend.core.tables.duckdb import BlobUnavailableError, _load_delete_positions
from backend.core.tables.duckdb.merge import merge_data_files_to_parquet
from backend.core.tables.storage.parquet import (
    ParquetIOError,
    put_parquet_file,
    write_parquet_blob,
)
from backend.core.tables.storage.tenant import datatable_storage_scope
from backend.core.tables.transactions.common import (
    _active_logical_row_count,
    _advance_branch_head,
    _assert_datatable_write_scope,
    _build_delete_file_key,
    _build_transaction_key,
    _ensure_stats_row,
    _resolve_target_branch,
)
from backend.core.tables.transactions.types import TransactionCommitError
from backend.models.tables.data_tables import DataTable
from backend.models.tables.files import CONTENT_DATA, CONTENT_DELETE, DataTableFile
from backend.models.tables.transactions import TRANSACTION_TYPE_SNAPSHOT, DataTableTransaction

logger = logging.getLogger(__name__)

# One merged output holds at most this many live rows / this many stored
# bytes of input. Memory is bounded by the streaming batch size regardless;
# these bound output file size and the scratch disk a single group needs.
DEFAULT_COMPACT_GROUP_MAX_ROWS = 250_000
DEFAULT_COMPACT_GROUP_MAX_BYTES = 256 * 1024 * 1024


@dataclass(frozen=True)
class CompactionGroup:
    """A contiguous run of active data files to rewrite as one file."""

    files: list[DataTableFile]
    live_rows: int
    stored_bytes: int
    has_deletes: bool


@dataclass(frozen=True)
class GroupResult:
    transaction: DataTableTransaction
    parquet_object_key: str
    rows_written: int
    files_closed: int


def delete_targets(delete_file: DataTableFile) -> dict[uuid.UUID, int]:
    """Data file ids a delete vector targets, with the position count per file.

    Upsert commits record this in ``metadata_json["deleted_files"]`` so
    planning never has to decode a delete parquet; older delete files without
    that record are decoded once."""
    recorded = (delete_file.metadata_json or {}).get("deleted_files")
    if isinstance(recorded, dict) and recorded:
        targets: dict[uuid.UUID, int] = {}
        for raw_id, count in recorded.items():
            try:
                targets[uuid.UUID(str(raw_id))] = int(count)
            except (ValueError, TypeError):
                continue
        if targets:
            return targets
    return {fid: len(positions) for fid, positions in _read_delete_vectors([delete_file]).items()}


def _read_delete_vectors(delete_files: list[DataTableFile]) -> Mapping[uuid.UUID, Any]:
    try:
        return _load_delete_positions(delete_files)
    except BlobUnavailableError as exc:
        raise TransactionCommitError(str(exc)) from exc


def stored_size_bytes(session: Session, data_file: DataTableFile) -> int:
    """Stored byte size of a data file, recorded on the row once known.

    Files registered before sizes were recorded carry ``size_bytes == 0``;
    one HEAD fills the gap and the answer is persisted so later runs never
    ask again."""
    if data_file.size_bytes > 0:
        return data_file.size_bytes
    from backend.modules.object_storage.factory import get_object_storage

    try:
        size = int(get_object_storage().stored_size(data_file.parquet_object_key))
    except Exception as exc:
        raise TransactionCommitError(
            f"cannot size data file {data_file.id} at {data_file.parquet_object_key}: {exc}"
        ) from exc
    data_file.size_bytes = size
    session.add(data_file)
    return size


def plan_next_group(
    data_files: list[DataTableFile],
    deleted_by_file: dict[uuid.UUID, int],
    size_of: Callable[[DataTableFile], int],
    *,
    max_rows: int,
    max_bytes: int,
) -> CompactionGroup | None:
    """Return the first contiguous run of files worth rewriting, or ``None``.

    Files are walked in read order. A file is *sealed* when it has no deletes
    and is already at least half the row or byte bound: it is never rewritten
    and it ends the current run, which is what makes a run stable under its
    own output (a merged file is sealed or is the tail of its run, so the next
    run leaves it alone). A run is closed before a file that would push it
    over either bound. A closed run is worth rewriting when it holds more than
    one file or any file with deletes; a lone file without deletes is already
    compact."""
    current: list[DataTableFile] = []
    rows = 0
    nbytes = 0
    has_deletes = False

    def _group() -> CompactionGroup | None:
        if len(current) >= 2 or has_deletes:
            return CompactionGroup(
                files=list(current),
                live_rows=rows,
                stored_bytes=nbytes,
                has_deletes=has_deletes,
            )
        return None

    for data_file in data_files:
        file_deletes = deleted_by_file.get(data_file.id, 0)
        file_rows = max(0, int(data_file.row_count or 0) - file_deletes)
        file_bytes = size_of(data_file)
        sealed = file_deletes == 0 and (file_rows * 2 >= max_rows or file_bytes * 2 >= max_bytes)
        fits = not current or (rows + file_rows <= max_rows and nbytes + file_bytes <= max_bytes)
        if sealed or not fits:
            found = _group()
            if found is not None:
                return found
            current, rows, nbytes, has_deletes = [], 0, 0, False
            if sealed:
                continue
        current.append(data_file)
        rows += file_rows
        nbytes += file_bytes
        has_deletes = has_deletes or file_deletes > 0
    return _group()


def compact_group(
    session: Session,
    *,
    dt: DataTable,
    group: CompactionGroup,
    active_files: list[DataTableFile],
    delete_targets_by_file: dict[uuid.UUID, dict[uuid.UUID, int]],
) -> GroupResult:
    """Rewrite one group and swap the file set in a single transaction.

    Blob writes happen first, so a failure before the metadata swap leaves
    only an orphan object and an untouched table. The swap closes the group's
    data files and every delete vector that targeted them; positions those
    vectors held against files that remain active are rewritten into one new
    delete file so no active vector ever references a closed file. Remaining
    active files are renumbered densely so a later append still lands after
    them. The caller commits."""
    _assert_datatable_write_scope(dt)
    group_ids = {f.id for f in group.files}
    active_data_ids = {f.id for f in active_files if f.content == CONTENT_DATA}
    affected_deletes = [
        f
        for f in active_files
        if f.content == CONTENT_DELETE
        and group_ids.intersection(delete_targets_by_file.get(f.id, {}))
    ]
    positions = _read_delete_vectors(affected_deletes) if affected_deletes else {}
    group_positions = {fid: pos for fid, pos in positions.items() if fid in group_ids}
    remaining_positions = {
        fid: pos
        for fid, pos in positions.items()
        if fid not in group_ids and fid in active_data_ids and len(pos) > 0
    }

    transaction_id = uuid.uuid4()
    data_key = _build_transaction_key(dt.project_id, dt.id, transaction_id)
    original_columns = list(dt.columns or [])
    schema_snapshot = original_columns
    try:
        with datatable_storage_scope(dt.tenant_id), tempfile.TemporaryDirectory() as scratch:
            dest = Path(scratch) / "merged.parquet"
            merged = merge_data_files_to_parquet(
                group.files, group_positions, dest, scratch_dir=Path(scratch)
            )
            from backend.core.middleware.principal_context import get_access_principal
            from backend.core.tables.transactions.schema_reconcile import (
                reconcile_text_columns,
                text_candidates_for_parquet,
            )

            candidates = (
                text_candidates_for_parquet(dt, dest)
                if get_access_principal() is not None
                else set()
            )
            if candidates:
                schema_snapshot = reconcile_text_columns(
                    session, dt, candidates, incoming_text=False
                )
            size_bytes = put_parquet_file(dest, data_key)
            delete_key = _write_remaining_deletes(
                dt=dt, transaction_id=transaction_id, positions=remaining_positions
            )
    except ParquetIOError as exc:
        raise TransactionCommitError(str(exc)) from exc

    target_branch = _resolve_target_branch(session, dt=dt, committed_by=None)
    tx = DataTableTransaction(
        id=transaction_id,
        tenant_id=dt.tenant_id,
        datatable_id=dt.id,
        parent_transaction_id=target_branch.head_transaction_id,
        transaction_type=TRANSACTION_TYPE_SNAPSHOT,
        parquet_object_key=data_key,
        row_count=merged.rows,
        committed_at=datetime.now(timezone.utc),
        committed_by=None,
        schema_snapshot=schema_snapshot,
        idempotency_key=f"compact:{transaction_id}",
        message="compaction",
    )
    session.add(tx)
    session.flush()

    stats = _ensure_stats_row(session, datatable_id=dt.id, tenant_id=dt.tenant_id)
    closed_ids = group_ids | {f.id for f in affected_deletes}
    ordered: list[DataTableFile] = []
    for f in active_files:
        if f.id not in closed_ids:
            ordered.append(f)
            continue
        f.end_transaction_id = tx.id
        session.add(f)
        if f.id == group.files[0].id and merged.rows > 0:
            ordered.append(
                DataTableFile(
                    tenant_id=dt.tenant_id,
                    datatable_id=dt.id,
                    content=CONTENT_DATA,
                    parquet_object_key=data_key,
                    row_count=merged.rows,
                    size_bytes=size_bytes,
                    begin_transaction_id=tx.id,
                    end_transaction_id=None,
                    row_id_start=stats.next_row_id,
                    metadata_json={},
                )
            )
        elif delete_key is not None and f.id == affected_deletes[0].id:
            ordered.append(
                DataTableFile(
                    tenant_id=dt.tenant_id,
                    datatable_id=dt.id,
                    content=CONTENT_DELETE,
                    parquet_object_key=delete_key,
                    row_count=sum(len(pos) for pos in remaining_positions.values()),
                    size_bytes=0,
                    begin_transaction_id=tx.id,
                    end_transaction_id=None,
                    row_id_start=0,
                    metadata_json={
                        "deleted_files": {
                            str(fid): len(pos) for fid, pos in remaining_positions.items()
                        }
                    },
                )
            )
    for order, f in enumerate(ordered):
        f.file_order = order
        session.add(f)
    session.flush()

    stats.record_count = _active_logical_row_count(session, datatable_id=dt.id)
    stats.next_row_id = stats.next_row_id + merged.rows
    stats.active_file_count = len(ordered)
    session.add(stats)
    tx.effective_row_count = stats.record_count
    session.add(tx)
    live_updated = _advance_branch_head(
        session,
        datatable=dt,
        branch=target_branch,
        transaction_id=tx.id,
        schema_snapshot=schema_snapshot,
        row_count=stats.record_count,
    )
    if live_updated and original_columns != schema_snapshot:
        from backend.core.tables.transactions.schema_reconcile import record_reconciled_schema

        record_reconciled_schema(session, dt, schema_snapshot)
    logger.info(
        "datatable compaction group committed: datatable=%s tx=%s inputs=%d "
        "delete_files_rewritten=%d rows=%d bytes=%d active_after=%d key=%s",
        dt.id,
        tx.id,
        len(group.files),
        len(affected_deletes),
        merged.rows,
        size_bytes,
        len(ordered),
        data_key,
    )
    return GroupResult(
        transaction=tx,
        parquet_object_key=data_key,
        rows_written=merged.rows,
        files_closed=len(closed_ids),
    )


def _write_remaining_deletes(
    *,
    dt: DataTable,
    transaction_id: uuid.UUID,
    positions: Mapping[uuid.UUID, Any],
) -> str | None:
    if not positions:
        return None
    records = [
        {"file_id": str(fid), "pos": pos}
        for fid, file_positions in positions.items()
        for pos in sorted(file_positions)
    ]
    delete_key = _build_delete_file_key(dt.project_id, dt.id, transaction_id)
    write_parquet_blob(pd.DataFrame(records), delete_key)
    return delete_key


__all__ = [
    "DEFAULT_COMPACT_GROUP_MAX_BYTES",
    "DEFAULT_COMPACT_GROUP_MAX_ROWS",
    "CompactionGroup",
    "GroupResult",
    "compact_group",
    "delete_targets",
    "plan_next_group",
    "stored_size_bytes",
]
