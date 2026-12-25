"""Match authenticated original table rows to their current access requirements."""

from __future__ import annotations

import hashlib
import json
import sqlite3
import uuid
from collections.abc import Callable, Mapping, Sequence
from dataclasses import replace
from typing import Any

from sqlmodel import Session

from backend.core.tables.access.destination_rows import selection_head
from backend.core.tables.access.governor import ReadGovernor
from backend.core.tables.access.row_provenance import data_payload
from backend.core.tables.access.selected_stream import _sources
from backend.core.tables.duckdb.arrow_stream import open_datatable_arrow_stream
from backend.core.tables.ingestion.column_schema import INTERNAL_ROW_ID_COLUMN
from backend.models.tables.data_tables import DataTable


class OriginalInputIdentityUnavailable(PermissionError):
    """Original rows have no complete, unambiguous current identity match."""


class OriginalInputChanged(PermissionError):
    """The source changed while matching its original rows."""


def input_identity_keys(row: Mapping[str, Any], names: Sequence[str]) -> tuple[str, ...]:
    content = (
        "content:"
        + hashlib.sha256(data_payload({name: row[name] for name in names}).encode()).hexdigest()
    )
    identity = row.get(INTERNAL_ROW_ID_COLUMN)
    if identity is None:
        return (content,)
    stable = (
        "id:"
        + hashlib.sha256(data_payload({INTERNAL_ROW_ID_COLUMN: identity}).encode()).hexdigest()
    )
    return stable, content


def create_input_identities(identities: sqlite3.Connection) -> None:
    """Hold each original row's match key, and its content for a stable-ID row."""
    identities.execute(
        "CREATE TABLE input_rows(id TEXT PRIMARY KEY, content TEXT, expected INTEGER NOT NULL, "
        "seen INTEGER NOT NULL DEFAULT 0) WITHOUT ROWID"
    )
    identities.execute("CREATE INDEX input_rows_content ON input_rows(content)")


def record_input_rows(
    identities: sqlite3.Connection, rows: Sequence[Mapping[str, Any]], names: Sequence[str]
) -> None:
    keys = [input_identity_keys(row, names) for row in rows]
    identities.executemany(
        "INSERT INTO input_rows(id,content,expected) VALUES (?,?,1) "
        "ON CONFLICT(id) DO UPDATE SET expected=expected+1",
        ((row_keys[0], row_keys[1] if len(row_keys) > 1 else None) for row_keys in keys),
    )


def current_input_row_overlap(
    session: Session,
    table: DataTable,
    identities: sqlite3.Connection,
    names: Sequence[str],
    checkpoint: Callable[[], None],
) -> tuple[set[str], set[str]]:
    """Match authenticated original rows on disk; ambiguous identity fails closed."""
    if identities.execute("SELECT 1 FROM input_rows LIMIT 1").fetchone() is None:
        return set(), set()
    current_names = {str(column["name"]) for column in table.columns}
    if not set(names) <= current_names:
        raise OriginalInputIdentityUnavailable()
    head = selection_head(session, table, names, operation="read")
    return _match_current_input_rows(session, table, identities, names, checkpoint, head)


def _match_current_input_rows(
    session: Session,
    table: DataTable,
    identities: sqlite3.Connection,
    names: Sequence[str],
    checkpoint: Callable[[], None],
    head: Mapping[str, Any],
) -> tuple[set[str], set[str]]:
    """Match physical rows only after the caller's canonical current-input admission."""
    if identities.execute("SELECT 1 FROM input_rows LIMIT 1").fetchone() is None:
        return set(), set()
    reads: set[str] = set()
    exports: set[str] = set()
    reads.update(head["operation_floors"]["read"])
    exports.update(head["operation_floors"]["export"])
    # Current rows that matched no original key but share content with an
    # original stable-ID row, kept for the content fallback below.
    identities.execute("CREATE TABLE unclaimed(content TEXT NOT NULL, operations TEXT NOT NULL)")
    identities.execute("CREATE INDEX unclaimed_content ON unclaimed(content)")
    stable_contents = {
        content
        for (content,) in identities.execute(
            "SELECT DISTINCT content FROM input_rows WHERE content IS NOT NULL"
        )
    }
    governor = replace(
        ReadGovernor.for_table(session, table),
        hidden_columns=frozenset(),
        retain_tuple=True,
        require_all_rows=False,
        physical_verification="groups",
    )
    live_head = table.live_transaction_id
    with open_datatable_arrow_stream(
        session, table, transaction_id=live_head, governor=governor
    ) as stream:
        for batch in stream.iter_physical_batches(columns=None, max_batch_rows=1024):
            checkpoint()
            rows = batch.to_pylist()
            from backend.core.tables.access.row_provenance import ROW_PROVENANCE_COLUMN

            if ROW_PROVENANCE_COLUMN not in batch.column_names:
                from backend.core.tables.access.source_rows import attest_legacy_source_rows

                rows = attest_legacy_source_rows(
                    session,
                    table,
                    rows,
                    head=head,
                    physical_columns=batch.column_names,
                    selected_columns=names,
                    operation="read",
                )
            # Verify every complete physical row before matching. An unauthenticated
            # row ID or value must never be able to suppress an original input.
            evidence = _sources(
                session, table, uuid.UUID(head["logical_id"]), rows, head["transaction"]
            )
            keys = [input_identity_keys(row, names) for row in rows]
            candidates = list({value for row_keys in keys for value in row_keys})
            known: set[str] = set()
            for offset in range(0, len(candidates), 500):
                chunk = candidates[offset : offset + 500]
                placeholders = ",".join("?" for _ in chunk)
                known.update(
                    value[0]
                    for value in identities.execute(
                        "SELECT id FROM input_rows WHERE id IN (" + placeholders + ")", chunk
                    )
                )
            matched = []
            unclaimed = []
            for row_keys, operations in zip(keys, evidence, strict=True):
                matches = known.intersection(row_keys)
                if len(matches) > 1:
                    raise OriginalInputIdentityUnavailable()
                if not matches:
                    if row_keys[-1] in stable_contents:
                        unclaimed.append((row_keys[-1], json.dumps(operations)))
                    continue
                matched.append((matches.pop(),))
                reads.update(operations.get("read", {}).values())
                exports.update(operations.get("export", {}).values())
            identities.executemany("UPDATE input_rows SET seen=seen+1 WHERE id=?", matched)
            identities.executemany("INSERT INTO unclaimed VALUES (?,?)", unclaimed)
    _match_reissued_row_ids(identities, reads, exports)
    # A content match is useful only when the complete multiplicity agrees.
    # Extra identical appends or removed rows cannot silently stand in for history.
    if identities.execute(
        "SELECT 1 FROM input_rows WHERE expected<>seen OR (id LIKE 'id:%' AND expected<>1) LIMIT 1"
    ).fetchone():
        raise OriginalInputIdentityUnavailable()
    session.refresh(table)
    if table.live_transaction_id != live_head:
        raise OriginalInputChanged("The input changed during admission; retry")
    return reads, exports


def _match_reissued_row_ids(
    identities: sqlite3.Connection, reads: set[str], exports: set[str]
) -> None:
    """Match original stable-ID rows whose ID was reissued, by their unchanged content.

    A full re-ingest gives identical rows new row IDs. Each such original row
    takes the current requirements of every unclaimed current row with the
    same content; extra identical copies only add requirements. Content with
    fewer current copies than original rows stays unmatched and fails below.
    """
    missing = identities.execute(
        "SELECT content, COUNT(*) FROM input_rows WHERE content IS NOT NULL AND seen=0 "
        "GROUP BY content"
    ).fetchall()
    for content, expected in missing:
        candidates = [
            json.loads(value)
            for (value,) in identities.execute(
                "SELECT operations FROM unclaimed WHERE content=?", (content,)
            )
        ]
        if len(candidates) < expected:
            continue
        for operations in candidates:
            reads.update(operations.get("read", {}).values())
            exports.update(operations.get("export", {}).values())
        identities.execute(
            "UPDATE input_rows SET seen=1 WHERE content=? AND seen=0",
            (content,),
        )
