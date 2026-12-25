"""Bounded selected values and complete retained evidence from the same read."""

from __future__ import annotations

import hashlib
import json
import uuid
from collections.abc import Iterator, Mapping, Sequence
from contextlib import AbstractContextManager, contextmanager
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Literal

from sqlalchemy import text
from sqlmodel import Session

from backend.core.auth.base import AuthUser
from backend.core.auth.project_access import verify_project_access
from backend.core.middleware.principal_context import get_access_principal
from backend.core.policies.project_policy import ProjectPolicyOperation, enforce_project_policy
from backend.core.tables.access.destination_rows import TableDestinationUnavailable, selection_head
from backend.core.tables.access.governor import CompleteCopyRefused, ReadGovernor
from backend.core.tables.access.row_groups import TableRowGroups
from backend.core.tables.access.row_provenance import (
    OPERATIONS,
    ROW_PROVENANCE_COLUMN,
    InvalidRowProvenance,
    decode_provenance,
    signing_payload,
)
from backend.core.tables.ingestion.column_schema import is_internal_column
from backend.models.tables.data_tables import DataTable

if TYPE_CHECKING:
    import pyarrow as pa

TableOperation = Literal["read", "write", "export", "embed", "agent", "aggregate"]


@dataclass(frozen=True)
class SelectedTableBatch:
    """Only ``values`` is public data; source rows and evidence stay internal."""

    values: pa.Table
    source_rows: pa.Table
    tuple_ids: frozenset[uuid.UUID]
    operation_tuple_ids: Mapping[str, frozenset[uuid.UUID]]
    selector: Mapping[str, Any]


class TableSelection(Iterator[SelectedTableBatch]):
    """Keep the admitted physical schema available even for an empty population."""

    def __init__(self, batches: Iterator[SelectedTableBatch], schema: pa.Schema):
        self._batches = batches
        self.physical_schema = schema
        self.completed = False

    def __iter__(self) -> TableSelection:
        return self

    def __next__(self) -> SelectedTableBatch:
        try:
            return next(self._batches)
        except StopIteration:
            self.completed = True
            raise


def _sources(
    session: Session,
    table: DataTable,
    logical: uuid.UUID,
    rows: list[dict[str, Any]],
    transaction: str,
) -> list[dict[str, dict[str, str]]]:
    sources, evidence = [], []
    for row in rows:
        contributions, mac = decode_provenance(row.get(ROW_PROVENANCE_COLUMN))
        sources.append(contributions)
        evidence.append(
            {"payload": signing_payload(table.project_id, logical, row, contributions), "mac": mac}
        )
    if not session.scalar(
        text(
            "SELECT pg_current_xact_id()::text=:transaction "
            "AND lodge_table_row_provenance_valid(:p,:t,CAST(:rows AS jsonb))"
        ),
        {
            "p": table.project_id,
            "t": table.id,
            "rows": json.dumps(evidence),
            "transaction": transaction,
        },
    ):
        raise InvalidRowProvenance("Stored table data does not match its authentication")
    return sources


def _selected_batches(
    session: Session,
    table: DataTable,
    stream: Any,
    governor: ReadGovernor,
    columns: Sequence[str],
    operation: TableOperation,
    head: Mapping[str, Any],
    *,
    offset: int,
    limit: int | None,
    batch_rows: int,
    target_batch_bytes: int,
    groups: TableRowGroups | None,
    complete: bool,
) -> Iterator[SelectedTableBatch]:
    logical = uuid.UUID(head["logical_id"])
    metadata = {
        op: frozenset(uuid.UUID(value) for value in head["operation_floors"][op])
        for op in OPERATIONS
    }
    # Read complete physical values before checking their MAC. Projection first
    # would authenticate only a subset of the actual stored row.
    physical = list(stream.physical_schema.names)
    reader = getattr(stream, "iter_physical_batches", None) or stream._iter_physical
    batches = reader(
        columns=physical, max_batch_rows=batch_rows, target_batch_bytes=target_batch_bytes
    )
    skipped = 0
    remaining = limit
    transaction = str(table.live_transaction_id) if table.live_transaction_id else None
    seen_groups: set[str] = set()
    for batch in batches:
        if remaining == 0:
            break
        rows = batch.to_pylist()
        if ROW_PROVENANCE_COLUMN not in physical:
            import pyarrow as pa

            from backend.core.tables.access.source_rows import attest_legacy_source_rows
            from backend.core.tables.ingestion.column_schema import INTERNAL_ACCESS_TUPLE_COLUMN

            if groups is not None:
                matched = [index for index, row in enumerate(rows) if groups.key(row) is not None]
                if any(
                    not governor.scope.sees_tuple(rows[index].get(INTERNAL_ACCESS_TUPLE_COLUMN))
                    for index in matched
                ):
                    raise PermissionError("Complete source observations are unavailable")
                batch = batch.take(matched)
                rows = batch.to_pylist()
            visible = [
                index
                for index, row in enumerate(rows)
                if governor.scope.sees_tuple(row.get(INTERNAL_ACCESS_TUPLE_COLUMN))
            ]
            if complete and len(visible) != len(rows):
                raise CompleteCopyRefused("a complete transfer needs access to every row")
            if not visible:
                continue
            batch = batch.take(visible)
            rows = attest_legacy_source_rows(
                session,
                table,
                batch.to_pylist(),
                head=head,
                physical_columns=physical,
                selected_columns=columns,
                operation=operation,
            )
            batch = pa.Table.from_pylist(
                rows, schema=batch.schema.append(pa.field(ROW_PROVENANCE_COLUMN, pa.string()))
            )
        row_sources = _sources(session, table, logical, rows, head["transaction"])
        accepted = []
        for index, sources in enumerate(row_sources):
            group_key = groups.key(rows[index]) if groups is not None else None
            if groups is not None and group_key is None:
                continue
            required = [
                value for op in {"read", operation} for value in sources.get(op, {}).values()
            ]
            if not all(governor.scope.sees_tuple(value) for value in required):
                if groups is not None:
                    raise PermissionError("Complete source observations are unavailable")
                if complete:
                    raise CompleteCopyRefused("a complete transfer needs access to every row")
                continue
            if group_key is not None:
                seen_groups.add(group_key)
            if skipped < offset:
                skipped += 1
                continue
            accepted.append(index)
            if remaining is not None:
                remaining -= 1
                if remaining == 0:
                    break
        if not accepted:
            continue
        emitted = batch.take(accepted)
        floors = {op: set(values) for op, values in metadata.items()}
        digest = hashlib.sha256()
        for index in accepted:
            sources = row_sources[index]
            for op, contributions in sources.items():
                floors[op].update(uuid.UUID(value) for value in contributions.values())
            digest.update(signing_payload(table.project_id, logical, rows[index], sources).encode())
            digest.update(b"\n")
        selector = {
            "type": "table_selection",
            "logical_id": str(logical),
            "transaction_id": transaction,
            "manifest": head["manifest"],
            "columns": list(columns),
            "row_count": len(accepted),
            "row_digest": digest.hexdigest(),
        }
        selected_batch = SelectedTableBatch(
            emitted.select(columns),
            emitted,
            frozenset(floors["read"]),
            {op: frozenset(values) for op, values in floors.items() if op != "read"},
            selector,
        )
        from backend.core.agent.pipeline_read_evidence import record_table_batch

        record_table_batch(session, table, selected_batch)
        yield selected_batch
    if groups is not None and seen_groups != groups.row_keys:
        raise PermissionError("Complete source observations are unavailable")


def _require_every_column(governor: ReadGovernor, table: DataTable) -> None:
    declared = [
        str(column["name"])
        for column in table.columns
        if not is_internal_column(str(column["name"]))
    ]
    if governor.visible_columns(declared) != declared:
        raise CompleteCopyRefused("a complete transfer needs access to every column")


@contextmanager
def open_governed_table_selection(
    session: Session,
    table: DataTable,
    user: AuthUser,
    *,
    columns: Sequence[str] | None = None,
    operation: TableOperation = "read",
    offset: int = 0,
    limit: int | None = None,
    batch_rows: int = 1024,
    target_batch_bytes: int = 1024 * 1024,
    groups: TableRowGroups | None = None,
    complete: bool = False,
    complete_rows: bool = False,
) -> Iterator[TableSelection]:
    """Pin one current source and emit only rows admitted for this operation.

    The SQL transaction must remain open for the entire iterator and evidence
    capture. Public serializers consume ``values``; copies hand ``source_rows``
    to the destination signer without exposing its internal authentication.
    ``complete`` selects every declared column and every stored row, and raises
    :class:`CompleteCopyRefused` instead of omitting anything the viewer cannot
    read for this operation.
    """
    principal = get_access_principal()
    if principal is None or (principal.kind, principal.principal_id) != (
        user.principal_kind,
        user.user_id,
    ):
        raise PermissionError("Table selection requires its current viewer")
    if offset < 0 or (limit is not None and limit < 0) or not 1 <= batch_rows <= 4096:
        raise ValueError("Invalid table selection window or batch size")
    if target_batch_bytes <= 0:
        raise ValueError("Invalid table selection byte target")
    if complete and (columns is not None or groups is not None or offset or limit is not None):
        raise ValueError("A complete selection covers the whole table")
    if groups is not None and (
        groups.table_id != table.id
        or not 1 <= len(groups.row_keys) <= 4096
        or offset
        or limit is not None
    ):
        raise ValueError("Invalid complete source selection")
    from backend.core.tables.ingestion.branching import visible_table_or_none

    if visible_table_or_none(session, table.id) is None:
        raise PermissionError("Selected table is unavailable in this branch")
    verify_project_access(session, table.project_id, user, capability="asset.read.content")
    enforce_project_policy(
        session,
        project_id=table.project_id,
        actor=user,
        operation=ProjectPolicyOperation.ASSET_READ_CONTENT,
    )
    if operation == "write":
        verify_project_access(session, table.project_id, user, capability="asset.write.content")
        enforce_project_policy(
            session,
            project_id=table.project_id,
            actor=user,
            operation=ProjectPolicyOperation.ASSET_WRITE_CONTENT,
        )
    governor = ReadGovernor.for_snapshot(session, table, table.live_transaction_id)
    if complete:
        _require_every_column(governor, table)
    wanted = (
        list(columns)
        if columns is not None
        else governor.visible_columns(
            [
                str(column["name"])
                for column in table.columns
                if not is_internal_column(str(column["name"]))
            ]
        )
    )
    if (
        (
            not wanted
            and columns is None
            and any(not is_internal_column(str(column["name"])) for column in table.columns)
        )
        or any(is_internal_column(name) for name in wanted)
        or governor.visible_columns(wanted) != wanted
    ):
        raise PermissionError("Selected columns are unavailable")
    if groups is not None and not groups.required_columns <= set(wanted):
        raise PermissionError("Source identity and filter columns are unavailable")
    head = selection_head(session, table, wanted, operation=operation)
    session.refresh(table)
    governor = ReadGovernor.for_snapshot(session, table, table.live_transaction_id)
    if columns is None and wanted != governor.visible_columns(
        [
            str(column["name"])
            for column in table.columns
            if not is_internal_column(str(column["name"]))
        ]
    ):
        raise TableDestinationUnavailable("Table schema changed during selection admission; retry.")
    if governor.visible_columns(wanted) != wanted:
        raise PermissionError("Selected columns changed during admission")
    if complete:
        _require_every_column(governor, table)
    if not table.live_transaction_id and not table.archived_parquet_key:
        if groups is not None:
            raise PermissionError("Complete source observations are unavailable")
        if table.row_count != 0:
            raise PermissionError("Stored table data is unavailable")
        from backend.core.tables.duckdb.arrow_schema import _schema_from_datatable

        yield TableSelection(iter(()), _schema_from_datatable(table))
        return
    # This reader still filters physical files by the viewer's read scope. It
    # keeps hidden values only inside this authentication boundary, so a MAC
    # can cover the complete row before public projection.
    physical_governor = ReadGovernor(
        governor.scope,
        frozenset(),
        retain_tuple=True,
        # A complete selection reads every stored file rather than pruning
        # files whose summaries say the viewer sees none of their rows.
        require_all_rows=complete or complete_rows,
        physical_verification="groups" if groups is not None else "visible",
    )
    opened: AbstractContextManager[Any]
    if table.live_transaction_id:
        from backend.core.tables.duckdb.arrow_stream import open_datatable_arrow_stream

        opened = open_datatable_arrow_stream(
            session, table, governor=physical_governor, transaction_id=table.live_transaction_id
        )
    else:
        from backend.core.tables.storage.archive_stream import open_archive_arrow_stream

        opened = open_archive_arrow_stream(table, governor=physical_governor)
    with opened as stream:
        selection = TableSelection(
            _selected_batches(
                session,
                table,
                stream,
                governor,
                wanted,
                operation,
                head,
                offset=offset,
                limit=limit,
                batch_rows=batch_rows,
                target_batch_bytes=target_batch_bytes,
                groups=groups,
                complete=complete or complete_rows,
            ),
            stream.physical_schema,
        )
        yield selection
        if (groups is not None or complete or complete_rows) and not selection.completed:
            raise PermissionError("Complete source observations must be exhausted")
