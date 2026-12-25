"""Google Sheets: a synced row's cell, written back by its place in the sheet.

A sheet synced through a Google Drive connection stores, per row, the sheet
row it was read from and its first column (``__lodge_sheet_position``); the
table's columns are the tab's columns in order. So a synced cell is one sheet
cell, addressed by row number and column letter, which works for tabs whose
headers sit below a title row and for tabs with no unique key column.

The write proves it reaches the same row: a few other text cells of the row,
as Lodge read them, must still be there (a row inserted above would shift
them), and the written cell must still hold the value Lodge read unless the
mapping lets the Lodge edit win. The file must still be in the connection's
selection.
"""

from __future__ import annotations

import json
import re
from collections.abc import Mapping
from typing import Any

from backend.core.connectors.oauth.providers import GRANTED_SCOPES_CREDENTIAL_KEY
from backend.core.connectors.providers.google_drive.live_selection import file_in_selection
from backend.core.connectors.providers.google_drive.sheets_cells import column_letters
from backend.core.connectors.providers.google_drive.sheets_writeback import (
    SHEETS_SCOPE,
    GoogleSheetsWriter,
    _token_for_connection,
)
from backend.core.connectors.writers import ConnectorWriteError, WriteContext
from backend.core.connectors.writers.connection import write_connection
from backend.core.tables.ingestion.column_schema import (
    INTERNAL_SHEET_POSITION_COLUMN,
    is_internal_column,
)
from backend.modules.ontology.source_writeback.addressing import (
    CellWrite,
    Conflict,
    Unaddressable,
    WriterCall,
    register_addresser,
    text_value,
)
from backend.modules.ontology.source_writeback.settings import value_key

_DRIVE_FILE_ID = re.compile(r"^[A-Za-z0-9_-]{10,200}$")
_DATE_TEXT = re.compile(r"^\d{4}-\d{2}-\d{2}([ T]\d{2}:\d{2}(:\d{2})?.*)?$")
#: Cells of the row, besides the written ones, that prove it is the same row.
GUARD_CELLS = 5


def sheet_cell_url(file_id: str, *, gid: int | None = None, cell_ref: str | None = None) -> str:
    """Direct Google Sheets URL to a workbook, tab, or exact cell."""
    base = f"https://docs.google.com/spreadsheets/d/{file_id}/edit"
    if gid is not None and cell_ref:
        return f"{base}?gid={gid}#gid={gid}&range={cell_ref}"
    if gid is not None:
        return f"{base}?gid={gid}#gid={gid}"
    return base


def _sheet_of(table: Any) -> tuple[str, str]:
    file_id, _, suffix = str(table.source_path or "").partition("#sheet=")
    if not suffix or not _DRIVE_FILE_ID.match(file_id):
        raise Unaddressable(
            f"{table.display_name!r} is not a synced Google Sheets tab Lodge can address."
        )
    return file_id, suffix


def _position(row: Mapping[str, Any], table: Any) -> tuple[int, int, int, str | None]:
    raw = row.get(INTERNAL_SHEET_POSITION_COLUMN)
    try:
        position = json.loads(raw) if isinstance(raw, str) else None
    except ValueError:
        position = None
    if (
        not isinstance(position, dict)
        or not isinstance(position.get("row"), int)
        or isinstance(position.get("row"), bool)
    ):
        raise Unaddressable(
            f"The last sync of {table.display_name!r} did not record where its rows sit in the "
            "sheet. Sync it again, then retry."
        )
    gid = position.get("gid")
    if not isinstance(gid, int) or isinstance(gid, bool):
        raise Unaddressable(
            f"{table.display_name!r} comes from an Excel file in Drive, not a Google Sheet; "
            "Lodge can edit only Google Sheets."
        )
    first = position.get("col", 1)
    if type(first) is not int or first < 1:
        raise Unaddressable("The recorded sheet column is invalid. Sync the table again.")
    raw_tab = position.get("tab")
    tab_override = raw_tab.strip() if isinstance(raw_tab, str) and raw_tab.strip() else None
    return position["row"], first, gid, tab_override


def _guard_text(value: Any) -> str | None:
    """A cell value usable to recognize the row: plain text or a whole number."""
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, int) or (isinstance(value, float) and value.is_integer()):
        return value_key(value)
    if isinstance(value, str) and value.strip() and not _DATE_TEXT.match(value.strip()):
        return value.strip()
    return None


class SheetsAddresser:
    connector_type = "google_drive"
    conflict_checked = True

    def address(self, session: Any, writes: list[CellWrite]) -> WriterCall:
        cell = writes[0].cell
        table = cell.table
        file_id, source_tab = _sheet_of(table)
        sheet_row, first_column, gid, recorded_tab = _position(cell.row, table)
        tab = recorded_tab or source_tab
        columns = [name for name in cell.columns if not is_internal_column(name)]

        def letter(column: str) -> str:
            return column_letters(first_column - 1 + columns.index(column))

        written = {write.cell.column for write in writes}
        cells = {letter(write.cell.column): text_value(write.value) for write in writes}
        expected: dict[str, Any] = {
            letter(write.cell.column): value_key(write.cell.read_value)
            for write in writes
            if write.check
        }
        guards = 0
        for column in columns:
            if column in written or guards >= GUARD_CELLS:
                continue
            guard = _guard_text(cell.row.get(column))
            if guard is not None:
                expected[letter(column)] = guard
                guards += 1
        if not guards:
            raise Unaddressable(
                f"Row {sheet_row} of {tab!r} has no other text Lodge can use to confirm it is "
                "still the same row, so it is not written."
            )
        workbook = str(table.source_filename or "").split("#", 1)[0]
        workbook = re.sub(r"\.xlsx$", "", workbook) or tab
        return WriterCall(
            connector_type=self.connector_type,
            connector_id=writes[0].connector_id,
            record_type="Row",
            operation="update",
            record={
                "spreadsheet_id": file_id,
                "sheet": tab,
                "sheet_id": gid,
                "row": sheet_row,
                "cells": cells,
                "expected": expected,
            },
            target_key=f"{file_id}:{tab}:{sheet_row}",
            locations={
                write.cell.column: (
                    f"{workbook} / {tab}, cell {letter(write.cell.column)}{sheet_row}"
                )
                for write in writes
            },
            location_urls={
                write.cell.column: sheet_cell_url(
                    file_id, gid=gid, cell_ref=f"{letter(write.cell.column)}{sheet_row}"
                )
                for write in writes
            },
            fields={write.cell.column: letter(write.cell.column) for write in writes},
            writes=tuple(writes),
        )

    def preflight(self, context: WriteContext, call: WriterCall) -> None:
        connection = write_connection(context, self.connector_type, "read")
        if SHEETS_SCOPE not in (connection.secrets.get(GRANTED_SCOPES_CREDENTIAL_KEY) or []):
            raise ConnectorWriteError(
                GoogleSheetsWriter.record_types[0].reconnect_reason, status_code=409
            )
        token = _token_for_connection(connection, "read")
        if not file_in_selection(context, token, connection.config, call.record["spreadsheet_id"]):
            raise ConnectorWriteError(
                "The spreadsheet is no longer in this connection's selection.", status_code=403
            )

    def conflict(self, error: ConnectorWriteError, call: WriterCall) -> Conflict | None:
        changed = (
            (error.response or {}).get("changed") if isinstance(error.response, dict) else None
        )
        if error.status_code != 409 or not isinstance(changed, dict):
            return None
        current = {
            column: detail.get("current")
            for letters, detail in changed.items()
            if (column := call.column_of(letters)) is not None and isinstance(detail, dict)
        }
        identity_changed = any(call.column_of(letters) is None for letters in changed)
        # Under "Lodge edit wins" the same write goes again, still proving the
        # row is the same by its other cells but no longer by the written ones.
        written = set(call.fields.values())
        retry = {
            **call.record,
            "expected": {
                letters: value
                for letters, value in call.record["expected"].items()
                if letters not in written
            },
        }
        return Conflict(
            current=current,
            identity_changed=identity_changed,
            message=str(error),
            retry_record=None if identity_changed else retry,
        )

    def previous(self, response: Mapping[str, Any], call: WriterCall) -> dict[str, Any]:
        previous = response.get("previous") if isinstance(response, Mapping) else None
        if not isinstance(previous, dict):
            return {}
        return {
            column: value
            for letters, value in previous.items()
            if (column := call.column_of(letters)) is not None
        }


register_addresser(SheetsAddresser())

__all__ = ["GUARD_CELLS", "SheetsAddresser"]
