"""Where one table row came from: its place in a synced sheet, its producer and
the input rows it was built from.

A synced spreadsheet row stores ``__lodge_sheet_position`` (sheet row, first
column, tab id) and a transform output row stores ``__lodge_row_sources``
(the input table, snapshot and ``__row_id`` of every row it was built from).
This module reads one row with those columns and names everything they point
at, so a reader can walk from any value back to the spreadsheet cell.
"""

from __future__ import annotations

import json
import re
import uuid
from collections import Counter
from collections.abc import Callable, Iterator, Mapping, Sequence
from dataclasses import dataclass
from pathlib import PurePosixPath
from typing import Any
from urllib.parse import urlsplit, urlunsplit

from openpyxl.utils import get_column_letter
from sqlmodel import Session, col, select

from backend.core.ontology.branch_scope import visible_scoped_row_or_none
from backend.core.ontology.branch_visibility import owned_by_label_clause
from backend.core.tables.ingestion.column_schema import (
    INTERNAL_ROW_ID_COLUMN,
    INTERNAL_ROW_SOURCES_COLUMN,
    INTERNAL_SHEET_POSITION_COLUMN,
    is_internal_column,
)
from backend.core.tables.producers import UPLOAD_PRODUCER_KIND
from backend.core.tables.source_freshness import source_sync_states
from backend.core.tables.storage.tiered_read import open_row_stream
from backend.models.connectors.configs import ConnectorConfig
from backend.models.tables.data_tables import DataTable
from backend.models.tables.transactions import DataTableTransaction
from backend.models.transforms.storage import Transform
from backend.modules.assets import AssetKind
from backend.modules.permissions.data_access.record_admission import hidden_ids

GOOGLE_DRIVE_CONNECTOR = "google_drive"
HTTP_DATASET_CONNECTOR = "http_dataset"
_DRIVE_FILE_ID = re.compile(r"^[A-Za-z0-9_-]{10,200}$")
MAX_SOURCES_PAGE = 200


@dataclass(frozen=True)
class FoundRow:
    """One row read from a table snapshot, with every column it stores."""

    index: int
    values: dict[str, Any]
    matching_rows: int


def _row_at(stream: Any, index: int) -> dict[str, Any]:
    if stream.take_rows is not None:
        return stream.take_rows([index])[0]
    if stream.iter_batches_from is not None:
        return next(stream.iter_batches_from(index))[0]
    offset = 0
    for batch in stream.iter_batches():
        if index < offset + len(batch):
            return batch[index - offset]
        offset += len(batch)
    raise LookupError(f"row {index} is past the end of the table")


def find_row(
    session: Session,
    table: DataTable,
    identity: Mapping[str, Any],
    transaction_id: uuid.UUID | None,
) -> tuple[FoundRow | None, uuid.UUID | None]:
    """The first row whose ``identity`` columns equal it, and the snapshot read."""
    from backend.modules.ontology.tabular_mapping.common import _json_safe_scalar

    columns = sorted(identity)
    expected = tuple(identity[name] for name in columns)
    first: int | None = None
    matching = 0
    with open_row_stream(
        session, table, transaction_id=transaction_id, include_internal_columns=True
    ) as stream:
        pinned = transaction_id or table.live_transaction_id
        served = pinned if stream.source == "transaction" else None
        if not all(name in stream.columns for name in columns):
            return None, served
        assert stream.iter_columns is not None
        # A row id names one row, so its scan stops at the first match. A row key
        # can repeat, and the reader is told how many rows share it.
        unique = columns == [INTERNAL_ROW_ID_COLUMN]
        offset = 0
        for batch in stream.iter_columns(columns):
            for position, identity_values in enumerate(batch):
                if tuple(_json_safe_scalar(value) for value in identity_values) == expected:
                    first = offset + position if first is None else first
                    matching += 1
                    if unique:
                        break
            if unique and first is not None:
                break
            offset += len(batch)
        if first is None:
            return None, served
        values = {name: _json_safe_scalar(value) for name, value in _row_at(stream, first).items()}
    return FoundRow(first, values, matching), served


def _decode(value: Any) -> dict[str, Any] | None:
    if not isinstance(value, str) or not value:
        return None
    try:
        decoded = json.loads(value)
    except ValueError:
        return None
    return decoded if isinstance(decoded, dict) else None


def _is_http_dataset(connector: ConnectorConfig | None) -> bool:
    return connector is not None and connector.connector_type == HTTP_DATASET_CONNECTOR


def _download_url(connector: ConnectorConfig) -> str | None:
    """The page an HTTP dataset row was downloaded from, without its query.

    The query and any sign-in are dropped so a key someone pasted into the
    address is never shown; a dated address (``{date}`` placeholders) names no
    single file.
    """
    url = (connector.config_json or {}).get("dataset_url")
    if not isinstance(url, str) or "{" in url:
        return None
    parts = urlsplit(url.strip())
    if parts.scheme not in ("http", "https") or not parts.hostname:
        return None
    return urlunsplit((parts.scheme, parts.netloc.rsplit("@", 1)[-1], parts.path, "", ""))


def sheet_location(
    session: Session,
    table: DataTable,
    row: Mapping[str, Any],
    *,
    reader_sees_connector: Callable[[ConnectorConfig], bool],
) -> dict[str, Any] | None:
    """The spreadsheet, tab and row a synced row was read from, when recorded.

    A downloaded file's address lives in its connector's settings, so it is
    named only to a reader who may open that connector.
    """
    if table.connector_config_id is None or not table.source_path:
        return None
    file_id, _, suffix = table.source_path.partition("#")
    tab = suffix.removeprefix("sheet=") if suffix.startswith("sheet=") else None
    file_name = table.source_filename.split("#", 1)[0] if table.source_filename else ""
    connector = visible_scoped_row_or_none(session, ConnectorConfig, table.connector_config_id)
    position = _decode(row.get(INTERNAL_SHEET_POSITION_COLUMN))
    sheet_row = position.get("row") if position else None
    first_column = position.get("col") if position else None
    gid = position.get("gid") if position else None
    position_tab = position.get("tab") if position else None
    if isinstance(position_tab, str) and position_tab.strip():
        tab = position_tab.strip()
    valid_gid = isinstance(gid, int) and not isinstance(gid, bool)
    google = (
        connector is not None
        and connector.connector_type == GOOGLE_DRIVE_CONNECTOR
        and _DRIVE_FILE_ID.match(file_id) is not None
    )
    http = _is_http_dataset(connector)
    shown = http and connector is not None and reader_sees_connector(connector)
    download_url = _download_url(connector) if shown and connector else None
    base_url = f"https://docs.google.com/spreadsheets/d/{file_id}/edit" if google else download_url
    # A downloaded CSV names its file on each row; the table's own source name
    # is an address hash for those.
    position_file = position.get("file") if position else None
    if isinstance(position_file, str) and position_file:
        file_name = position_file
    elif http and connector and file_name == table.source_path:
        url_name = PurePosixPath(download_url).name if download_url else ""
        file_name = url_name or connector.display_name or file_name
    tab_url = f"{base_url}#gid={gid}" if google and valid_gid else None
    return {
        "connector": (
            {
                "id": str(connector.id),
                "name": connector.display_name,
                "type": connector.connector_type,
                "last_sync_at": connector.last_sync_at,
                "status": connector.status,
            }
            if connector is not None
            else None
        ),
        "file_id": file_id,
        "file_name": file_name,
        "tab": tab,
        "tab_id": gid if valid_gid else None,
        "row": sheet_row if isinstance(sheet_row, int) else None,
        "first_column": first_column if isinstance(first_column, int) else None,
        "file_url": base_url,
        "tab_url": tab_url,
        "position_recorded": position is not None,
        **source_sync_states(session, [table]).get(table.id, {}),
    }


def row_cells(
    row: Mapping[str, Any], columns: Sequence[str], sheet: Mapping[str, Any] | None
) -> list[dict[str, Any]]:
    """The row's cells the reader may see, each with its sheet cell when known.

    A column withheld from the reader is not in ``row`` and is left out; the
    columns after it keep their own sheet letters.
    """
    sheet_row = sheet.get("row") if sheet else None
    first_column = sheet.get("first_column") if sheet else None
    tab_url = sheet.get("tab_url") if sheet else None
    cells: list[dict[str, Any]] = []
    for offset, name in enumerate(columns):
        if name not in row:
            continue
        cell: dict[str, Any] = {"column": name, "value": row[name]}
        if isinstance(sheet_row, int) and isinstance(first_column, int):
            address = f"{get_column_letter(first_column + offset)}{sheet_row}"
            cell["address"] = address
            cell["url"] = f"{tab_url}&range={address}" if tab_url else None
        cells.append(cell)
    return cells


def user_columns(table: DataTable, snapshot: DataTableTransaction | None = None) -> list[str]:
    """The table's columns in sheet order, without Lodge's own."""
    return [
        str(column["name"])
        for column in (snapshot.schema_snapshot if snapshot else table.columns) or []
        if not is_internal_column(str(column["name"]))
    ]


def producer(session: Session, table: DataTable) -> dict[str, Any] | None:
    """The transform, pipeline step or connector that writes ``table``."""
    transform = session.exec(
        select(Transform)
        .where(col(Transform.project_id) == table.project_id)
        .where(col(Transform.output_asset_id) == table.id)
        .where(col(Transform.archived_at).is_(None))
        .where(owned_by_label_clause(Transform, table.project_branch_id))
        .order_by(col(Transform.last_run_at).desc().nulls_last())
    ).first()
    if transform is not None:
        return {
            "kind": "transform",
            "id": str(transform.id),
            "name": transform.display_name,
            "language": transform.kind,
            "last_run_at": transform.last_run_at,
            "inputs": [
                str(entry["id"])
                for entry in transform.inputs or []
                if entry.get("kind") == "datatable" and entry.get("id")
            ],
        }
    if table.connector_config_id is not None:
        connector = visible_scoped_row_or_none(session, ConnectorConfig, table.connector_config_id)
        if connector is not None:
            return {
                "kind": "connector",
                "id": str(connector.id),
                "name": connector.display_name,
                "language": None,
                "last_run_at": connector.last_sync_at,
                "inputs": [],
            }
    # An uploaded table has no step above it: its rows are the file's.
    if table.producer_kind and table.producer_kind != UPLOAD_PRODUCER_KIND:
        return {
            "kind": table.producer_kind,
            "id": None,
            "name": None,
            "language": None,
            "last_run_at": None,
            "inputs": [],
        }
    return None


def _refs(stored: dict[str, Any]) -> Iterator[tuple[str, str | None, str]]:
    for ref in stored.get("rows") or []:
        if not isinstance(ref, list) or len(ref) != 3:
            continue
        if isinstance(ref[0], str) and isinstance(ref[2], str):
            yield ref[0], ref[1] if isinstance(ref[1], str) else None, ref[2]


def _uuid_or_none(value: str) -> uuid.UUID | None:
    try:
        return uuid.UUID(value)
    except ValueError:
        return None


def _no_sources(status: str, reason: str | None) -> dict[str, Any]:
    return {
        "status": status,
        "reason": reason,
        "total": 0,
        "listed": 0,
        "withheld": 0,
        "unnamed": 0,
        "rows": [],
        "next_offset": None,
        "inputs": [],
    }


def row_sources(
    session: Session,
    table: DataTable,
    row: Mapping[str, Any],
    producer_inputs: Sequence[str],
    *,
    offset: int,
    limit: int,
) -> dict[str, Any]:
    """The input rows this row was built from, one page of them, by table.

    Tables the reader may not see are counted, never named.
    """
    stored = _decode(row.get(INTERNAL_ROW_SOURCES_COLUMN))
    if stored is None:
        return _no_sources("not_recorded", None)
    if "untraced" in stored:
        reason = stored.get("untraced")
        return _no_sources("untraced", reason if isinstance(reason, str) else None)
    refs = list(_refs(stored))
    total = stored.get("n") if isinstance(stored.get("n"), int) else len(refs)
    raw_unnamed = stored.get("unnamed")
    unnamed = {
        str(key): value
        for key, value in (raw_unnamed.items() if isinstance(raw_unnamed, dict) else [])
        if isinstance(value, int) and value > 0
    }
    table_ids = list(dict.fromkeys([*producer_inputs, *(ref[0] for ref in refs), *unnamed.keys()]))
    ids = [parsed for parsed in (_uuid_or_none(value) for value in table_ids) if parsed is not None]
    tables = {
        str(found.id): found
        for found in session.exec(
            select(DataTable)
            .where(col(DataTable.id).in_(ids))
            .where(col(DataTable.project_id) == table.project_id)
        ).all()
    }
    hidden_tables = hidden_ids(session, table.project_id, AssetKind.DATATABLE, ids)
    hidden = {str(value) for value in hidden_tables}
    readable = {key: found for key, found in tables.items() if key not in hidden}
    per_table = Counter(ref[0] for ref in refs)
    contributing = set(per_table) | set(unnamed)
    withheld = sum(count for key, count in per_table.items() if key not in readable) + sum(
        count for key, count in unnamed.items() if key not in readable
    )
    visible_refs = [ref for ref in refs if ref[0] in readable]
    page = visible_refs[offset : offset + limit]
    return {
        "status": "recorded",
        "reason": None,
        "total": total,
        "listed": len(refs),
        "withheld": withheld,
        # Input rows stored without an id: counted, never listed.
        "unnamed": sum(count for key, count in unnamed.items() if key in readable),
        "rows": [
            {
                "table_id": table_id,
                "table_name": readable[table_id].display_name,
                "transaction_id": transaction_id,
                "row_id": row_id,
            }
            for table_id, transaction_id, row_id in page
        ],
        "next_offset": offset + limit if offset + limit < len(visible_refs) else None,
        "inputs": [
            {
                "table_id": table_id,
                "table_name": readable[table_id].display_name,
                "contributed": table_id in contributing,
                "rows": per_table[table_id],
                "unnamed_rows": unnamed.get(table_id, 0),
            }
            for table_id in table_ids
            if table_id in readable
        ],
    }


def row_id_identity(row_id: str) -> dict[str, Any]:
    """The identity that finds a row by its ``__row_id``."""
    return {INTERNAL_ROW_ID_COLUMN: row_id}


__all__ = [
    "MAX_SOURCES_PAGE",
    "FoundRow",
    "find_row",
    "producer",
    "row_cells",
    "row_id_identity",
    "row_sources",
    "sheet_location",
    "user_columns",
]
