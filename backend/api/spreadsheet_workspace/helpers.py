"""Shared helpers for spreadsheet workspace routes."""

from __future__ import annotations

import json
import logging
import math
import uuid
from datetime import date, datetime, time, timedelta
from decimal import Decimal
from typing import Any

from fastapi import HTTPException
from sqlmodel import select

from backend.api.deps import parse_actor
from backend.config import settings
from backend.core.auth.base import AuthUser
from backend.core.spreadsheets.importer import (
    SpreadsheetImportError,
    import_source_workbook,
    is_supported_spreadsheet_source,
)
from backend.core.spreadsheets.workbook import (
    DEFAULT_WORKSHEET_COLUMN_COUNT,
    DEFAULT_WORKSHEET_ROW_COUNT,
    normalize_workbook_bounds,
)
from backend.models.documents.collab_documents import CollabDocument
from backend.models.documents.documents import Document
from backend.models.tables.data_tables import DataTable
from backend.models.tables.spreadsheets import SpreadsheetWorkspace, SpreadsheetWorkspaceRead
from backend.modules.assets import AssetKind
from backend.modules.object_storage.base import ObjectNotFoundError, ObjectStorageError


def _preserve_server_lodge_custom(
    next_state: dict[str, Any],
    existing_state: dict[str, Any] | None,
) -> dict[str, Any]:
    """Server-authored slots in ``state_json.custom.lodge`` survive
    client writes.

    The seed path (``_seed_state_from_datatable``) writes
    ``data_table_id`` and ``row_ids`` into ``custom.lodge`` so the
    spreadsheet UI can map cell selections to DataTable row
    identifiers for the cross-filter channel. Those values are
    NEVER client-writable -- a malicious member could otherwise PATCH
    the workspace with a spoofed ``data_table_id`` and have their
    cross-filter publishes attribute selections to a DataTable they
    shouldn't be publishing under.

    This helper sits at every state_json write site (PATCH, action,
    realtime materialize): drop whatever the client supplied for
    ``custom.lodge``, then restore the server's value (read from the
    pre-write row) verbatim. ``existing_state`` may be ``None`` for
    a brand-new workspace, in which case we just strip without a
    restore.
    """
    custom = next_state.get("custom")
    if isinstance(custom, dict) and "lodge" in custom:
        # Build a fresh dict so we don't mutate the caller's state.
        custom = {k: v for k, v in custom.items() if k != "lodge"}
        next_state = (
            {**next_state, "custom": custom}
            if custom
            else {
                **{k: v for k, v in next_state.items() if k != "custom"},
            }
        )
    existing_custom = (existing_state or {}).get("custom") if existing_state else None
    existing_lodge = existing_custom.get("lodge") if isinstance(existing_custom, dict) else None
    if existing_lodge is not None:
        # Re-attach. Preserve any other keys the client may have
        # added to ``custom`` (e.g. their own UI prefs).
        merged_custom = (
            dict(next_state.get("custom") or {})
            if isinstance(next_state.get("custom"), dict)
            else {}
        )
        merged_custom["lodge"] = existing_lodge
        next_state = {**next_state, "custom": merged_custom}
    return next_state


logger = logging.getLogger(__name__)


_VALID_DATA_SOURCE_KINDS = {"blank", "datatable", "document"}

# Row cap on the seed-on-bind path. Synchronously reading + storing
# millions of rows in JSONB on every spreadsheet create would be a
# per-request OOM vector callable by any authenticated user. The
# materialize-back path handles full-dataset edits via the
# parquet transaction layer; the Univer workbook itself is for
# interactive editing of a manageable preview slice. 10k matches
# the kernel's row cap for the equivalent "load DataTable into
# spreadsheet affordance.
_SEED_ROW_CAP = 10_000

# Hard cap on the serialized size of a workbook PATCH body. Without
# this any authenticated project member could submit a multi-MB
# state_json on every save. Wide or long DataTables use a small server-backed
# descriptor instead; this limit protects editable workbook writes.
_MAX_STATE_JSON_BYTES = 10 * 1024 * 1024


def _get_object_storage():
    import backend.api.spreadsheet_workspace as facade

    return facade.get_object_storage()


def _assert_state_json_size(state_json: dict[str, Any]) -> None:
    """Reject workbook blobs that are too large to persist safely.

    DataTable seeding avoids this path by using a server-backed descriptor for
    wide or long tables. The limit still protects direct workbook updates.
    """
    if _state_json_size_bytes(state_json) > _MAX_STATE_JSON_BYTES:
        raise HTTPException(
            status_code=413,
            detail=(
                f"state_json exceeds {_MAX_STATE_JSON_BYTES} bytes; split or materialize first"
            ),
        )


def _state_json_size_bytes(state_json: dict[str, Any]) -> int:
    return len(json.dumps(state_json, separators=(",", ":")).encode("utf-8"))


def _server_backed_datatable_state(
    dt: DataTable,
    *,
    column_names: list[str],
) -> dict[str, Any]:
    """Return a small workbook descriptor for tables too large for JSONB.

    The frontend recognizes ``view_mode=server_backed`` and pages the bound
    DataTable directly. The complete rows remain in the DataTable; this state
    contains no partial row copy that could be mistaken for the full dataset.
    """
    from backend.core.spreadsheets.workbook import blank_workbook_state

    state = blank_workbook_state(dt.display_name)
    state["custom"] = {
        "lodge": {
            "data_table_id": str(dt.id),
            "row_ids": [],
            "view_mode": "server_backed",
            "total_rows": int(dt.row_count or 0),
            "columns": column_names,
        }
    }
    return state


def _read_spreadsheet_workspace(row: SpreadsheetWorkspace) -> SpreadsheetWorkspaceRead:
    body = SpreadsheetWorkspaceRead.model_validate(row, from_attributes=True)
    return body.model_copy(
        update={
            "state_json": normalize_workbook_bounds(
                body.state_json,
                workbook_name=body.name,
            ),
        },
    )


def _seed_cell_value(value: Any) -> str | int | float | bool | None:
    """A DataTable value as a JSON scalar a Univer cell can hold.

    Arrow hands back datetimes (``pandas.Timestamp`` for nanosecond
    columns), decimals, durations and nested values that ``json.dumps``
    rejects. Dates and times become ISO-8601 text, decimals and durations
    become numbers, missing values become empty cells, and nested values
    keep their JSON text."""
    if value is None or isinstance(value, bool | int | str):
        return value
    if isinstance(value, float):
        return value if math.isfinite(value) else None
    if isinstance(value, Decimal):
        return float(value) if value.is_finite() else None
    if isinstance(value, timedelta):
        return value.total_seconds()
    if isinstance(value, datetime | date | time):
        return value.isoformat()
    if str(value) == "NaT":
        # ``pandas.NaT`` is neither a datetime nor None.
        return None
    if isinstance(value, bytes):
        return value.hex()
    if isinstance(value, dict | list | tuple):
        return json.dumps(value, default=str, separators=(",", ":"))
    return str(value)


def _seed_state_from_datatable(session, dt: DataTable) -> dict[str, Any]:
    """Build the initial Univer workbook state for a workspace
    bound to ``dt``. Reads up to ``_SEED_ROW_CAP`` rows of the
    latest transaction as Arrow and produces an
    ``IWorkbookData``-shaped dict that the Univer SDK can hydrate.

    Empty / missing transactions seed an empty workbook with the
    DataTable's schema as the sheet header — operators see column
    names but no rows.

    Column order is taken from the Arrow result, not from
    ``dt.columns``. The Arrow schema returned by
    ``read_datatable_arrow`` is the authoritative ordering of what
    the parquet snapshot actually contains; ``dt.columns`` is
    metadata that can drift from the snapshot if the schema was
    patched between transactions. Driving both header + data
    rows from ``result.columns`` keeps the indexing consistent."""
    rows: list[list[Any]] = []
    column_names: list[str] = []
    # Capture per-row ``__row_id`` values for cross-workspace
    # filter plumbing. Indexed by the data-row position (0-indexed
    # from the first data row, NOT counting the header row at
    # Univer index 0). The frontend ``custom.lodge.row_ids[i]``
    # entry maps to Univer row index ``i + 1``. Empty list when
    # the source table predates the ``__row_id`` column or
    # when the seed falls back to header-only state.
    row_ids: list[str] = []
    if dt.row_count > _SEED_ROW_CAP:
        from backend.core.tables.ingestion.core import is_internal_column

        metadata_columns = [
            str(column.get("name", ""))
            for column in (dt.columns or [])
            if isinstance(column, dict) and not is_internal_column(column.get("name", ""))
        ]
        return _server_backed_datatable_state(dt, column_names=metadata_columns)
    if dt.live_transaction_id is not None:
        from backend.core.tables.duckdb import (
            BlobUnavailableError,
            NoLiveTransactionError,
            read_datatable_arrow,
        )
        from backend.core.tables.ingestion.core import INTERNAL_ROW_ID_COLUMN, is_internal_column

        try:
            table = read_datatable_arrow(
                session,
                dt,
                row_cap=_SEED_ROW_CAP,
            )
            column_names = [
                str(name) for name in table.column_names if not is_internal_column(str(name))
            ]
            for row_dict in table.to_pylist():
                rows.append([_seed_cell_value(row_dict.get(name)) for name in column_names])
                row_id = row_dict.get(INTERNAL_ROW_ID_COLUMN)
                # Coerce to string so the JSON shape is stable;
                # ``None`` for tables without ``__row_id``, kept as
                # ``""`` to preserve positional alignment with ``rows``.
                row_ids.append(str(row_id) if isinstance(row_id, str) else "")
        except NoLiveTransactionError:
            # Pointer-but-no-row case: ``live_transaction_id`` is set
            # but the row vanished (deleted, race during commit).
            # Treat as "freshly bound, nothing to seed yet" — fall
            # through to header-only state from ``dt.columns``.
            # ``BlobUnavailableError`` is deliberately NOT caught
            # here: it means object storage is unreachable or the
            # parquet file is missing, which is an environmental
            # failure the caller (create / reseed endpoint) needs
            # to surface as 502 — silently producing a header-only
            # workbook hides the bug from the operator and yields
            # spreadsheets that look "successfully seeded" but
            # carry no data.
            logger.warning(
                "DataTable %s has live_transaction_id but row not found; seeding empty",
                dt.id,
            )
        except BlobUnavailableError as exc:
            raise HTTPException(
                status_code=502,
                detail="DataTable row storage is unavailable; retry after storage recovers.",
            ) from exc

    # Fallback to ``dt.columns`` metadata when no transaction
    # exists: still gives the operator a meaningful header row
    # for a freshly-bound DataTable that hasn't materialised yet.
    if not column_names:
        from backend.core.tables.ingestion.core import is_internal_column

        column_names = [
            str(c.get("name", ""))
            for c in (dt.columns or [])
            if isinstance(c, dict) and not is_internal_column(c.get("name", ""))
        ]
    else:
        # Arrow schema may include ``__row_id``; never expose
        # it as a spreadsheet header column.
        from backend.core.tables.ingestion.core import is_internal_column

        column_names = [n for n in column_names if not is_internal_column(n)]

    # Univer ``IWorkbookData`` shape. Single sheet, header row +
    # data rows. The SDK accepts plain JSON; the front-end calls
    # ``createUniverSheet(state_json)`` with this dict.
    sheet_id = "sheet1"
    cell_data: dict[str, dict[str, dict[str, Any]]] = {}
    for col_idx, name in enumerate(column_names):
        cell_data.setdefault("0", {})[str(col_idx)] = {"v": name}
    for row_idx, row_values in enumerate(rows, start=1):
        cell_data[str(row_idx)] = {
            str(col_idx): {"v": value} for col_idx, value in enumerate(row_values)
        }
    # Stash per-row identifiers in the workbook's ``custom``
    # slot so the spreadsheet UI can map a selection to a row_id
    # list for the cross-filter channel. ``data_table_id`` lets the
    # frontend match peer cross-filter entries that reference the
    # same DataTable. Both fields are read-only at runtime; the
    # materialize-back path doesn't preserve them (the new
    # transaction's ingest assigns fresh row_ids).
    custom = {
        "lodge": {
            "data_table_id": str(dt.id),
            "row_ids": row_ids,
        }
    }
    state = {
        "id": "workbook-1",
        "name": dt.display_name,
        "sheetOrder": [sheet_id],
        "sheets": {
            sheet_id: {
                "id": sheet_id,
                "name": dt.display_name or "Sheet1",
                "rowCount": max(DEFAULT_WORKSHEET_ROW_COUNT, len(rows) + 1),
                "columnCount": max(
                    DEFAULT_WORKSHEET_COLUMN_COUNT,
                    len(column_names),
                ),
                "cellData": cell_data,
            }
        },
        "custom": custom,
    }
    if _state_json_size_bytes(state) <= _MAX_STATE_JSON_BYTES:
        return state
    return _server_backed_datatable_state(dt, column_names=column_names)


def _seed_state_from_document(doc: Document) -> dict[str, Any]:
    if not doc.original_blob_key:
        raise HTTPException(status_code=404, detail="Original workbook file not found")
    if not is_supported_spreadsheet_source(filename=doc.title, mime_type=doc.mime_type):
        raise HTTPException(
            status_code=422,
            detail="Document is not a supported spreadsheet source",
        )
    try:
        blob = _get_object_storage().get(doc.original_blob_key)
    except ObjectNotFoundError as exc:
        raise HTTPException(status_code=404, detail="Original workbook file not found") from exc
    except ObjectStorageError as exc:
        raise HTTPException(
            status_code=503,
            detail="Original workbook storage is unavailable",
        ) from exc
    if len(blob) > settings.max_upload_bytes:
        raise HTTPException(
            status_code=413,
            detail=(
                f"Original workbook exceeds {settings.max_upload_bytes} bytes; "
                "split the workbook or ingest a smaller source file"
            ),
        )
    try:
        imported = import_source_workbook(
            data=blob,
            filename=doc.title or doc.source_path,
            mime_type=doc.mime_type,
            workbook_name=doc.title,
        )
        _assert_state_json_size(imported.state_json)
        return imported.state_json
    except SpreadsheetImportError as exc:
        raise HTTPException(
            status_code=422,
            detail=f"Original workbook could not be opened: {exc}",
        ) from exc


def _reset_realtime_workbook(
    session,
    workspace_id: uuid.UUID,
    state_json: dict[str, Any],
    *,
    actor_id: uuid.UUID | None,
) -> None:
    """Fence stale spreadsheet Y.Doc rooms after direct state writes."""
    collab_rows = session.scalars(
        select(CollabDocument)
        .where(CollabDocument.asset_kind == AssetKind.SPREADSHEET_WORKSPACE.value)
        .where(CollabDocument.asset_id == workspace_id)
        .where(CollabDocument.doc_key == "workbook")
    ).all()
    for collab in collab_rows:
        collab.materialized_json = state_json
        collab.ydoc_state = None
        collab.schema_version = (collab.schema_version or 1) + 1
        collab.updated_by = actor_id
        session.add(collab)


def _lineage_actor_id(user: AuthUser) -> uuid.UUID | None:
    return parse_actor(user)
