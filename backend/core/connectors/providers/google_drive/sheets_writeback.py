"""Google Sheets rows as a registered writer on the Google Drive connection.

Rows are addressed by tab name and column header (row 1), never by cell
position, so a reordered sheet still writes the right cells:

- ``create`` appends a row.
- ``update`` finds the one row whose ``key_column`` equals ``key_value`` and
  sets the listed cells.
- ``move`` appends that row to ``target_sheet`` (matching columns by header,
  with optional ``values`` overrides) and deletes it from ``sheet`` in one
  atomic batch update.

``update`` may instead address one row by position (``row`` plus ``cells`` by
column letter; see ``sheets_cells``), for sheets whose headers are not in
row 1 or that have no unique key column.

``update`` and ``move`` carry ``expected``: the row's values as reviewed. The
writer reads the row first and refuses the write when any expected cell now
differs. Set ``comparison`` to ``exact`` to include surrounding whitespace;
the default ignores it to match normalized synced values.
Sheets has no compare-and-set, so an edit landing in the moment between that
read and the write is not detected.

Values are written as entered data, never parsed as formulas.
"""

from __future__ import annotations

import hashlib
from typing import Any
from urllib.parse import quote

from backend.core.connectors.oauth.flow import OAuthFlowError, access_token_from_credentials
from backend.core.connectors.oauth.providers import (
    GOOGLE_DRIVE_OAUTH,
    GRANTED_SCOPES_CREDENTIAL_KEY,
)
from backend.core.connectors.providers.google_drive.sheets_cells import (
    is_positional,
    positional_key,
    validate_positional,
    write_positional,
)
from backend.core.connectors.providers.google_drive.sheets_rows import (
    Tab,
    _cell_text,
    entered_cell,
    formula_cell_reason,
    moved_cells,
    value_for_cell,
)
from backend.core.connectors.writers import (
    ConnectorWriteError,
    WriteContext,
    WriteField,
    WriteRecordType,
    record_digest,
    register_writer,
)
from backend.core.connectors.writers.connection import retire_rejected_token, write_connection
from backend.core.connectors.writers.http import (
    ProviderResponse,
    provider_error,
    provider_request,
)

API = "https://sheets.googleapis.com/v4/spreadsheets"
SHEETS_SCOPE = "https://www.googleapis.com/auth/spreadsheets"
ABOUT = "https://www.googleapis.com/drive/v3/about"
GRID_FIELDS = (
    "sheets(properties(sheetId,title),"
    "data(rowData(values("
    "formattedValue,userEnteredValue,effectiveValue,userEnteredFormat,effectiveFormat))))"
)
#: The account behind each access token, by the token's digest.
_PERMISSION_BY_TOKEN: dict[str, str] = {}
_REMEMBERED_TOKENS = 1024
_UPDATE_FIELDS = {
    "spreadsheet_id",
    "sheet",
    "key_column",
    "key_value",
    "values",
    "expected",
    "comparison",
}
_ALLOWED = {
    "create": {"spreadsheet_id", "sheet", "values"},
    "update": _UPDATE_FIELDS,
    "move": _UPDATE_FIELDS | {"target_sheet"},
}


def _text(record: dict[str, Any], key: str) -> str:
    value = record.get(key)
    if not isinstance(value, str) or not value.strip():
        raise ConnectorWriteError(f"A Google Sheets row write requires {key}.")
    return value.strip()


def _cells(record: dict[str, Any], key: str, *, required: bool) -> dict[str, Any]:
    value = record.get(key)
    if value in (None, {}) and not required:
        return {}
    if not isinstance(value, dict) or not value:
        raise ConnectorWriteError(f"{key} must map column headers to values.")
    for column, cell in value.items():
        if not isinstance(column, str) or not column.strip():
            raise ConnectorWriteError(f"Every {key} column must be a header name.")
        if cell is not None and not isinstance(cell, (str, int, float, bool)):
            raise ConnectorWriteError(f"{key}[{column!r}] must be text, a number, or true/false.")
    return value


_entered = entered_cell


class GoogleSheetsWriter:
    connector_type = "google_drive"
    record_types: tuple[WriteRecordType, ...] = (
        WriteRecordType(
            name="Row",
            label="Google Sheets row",
            operations=("create", "update", "move"),
            output_fields=("spreadsheet_id", "sheet"),
            oauth_scopes=(SHEETS_SCOPE,),
            reconnect_reason=(
                "This Google Drive connection was made before Lodge could edit Google Sheets. "
                "Sign in to Google again to allow spreadsheet edits."
            ),
            fields=(
                WriteField(
                    "spreadsheet_id",
                    "Spreadsheet ID from the sheet's URL.",
                    required_for=("create", "update", "move"),
                    label="Spreadsheet ID",
                ),
                WriteField(
                    "sheet", "Tab name.", required_for=("create", "update", "move"), label="Tab"
                ),
                WriteField(
                    "values",
                    "Column header = value, one per line. On a move, values to change.",
                    required_for=("create", "update"),
                    kind="mapping",
                    label="Values",
                ),
                WriteField(
                    "key_column",
                    "Header of the column that identifies the row.",
                    required_for=("update", "move"),
                    operations=("update", "move"),
                    label="Find the row by column",
                ),
                WriteField(
                    "key_value",
                    "That column's value in the row.",
                    required_for=("update", "move"),
                    operations=("update", "move"),
                    label="Value in that column",
                ),
                WriteField(
                    "expected",
                    "The row as reviewed: column header = value, one per line.",
                    required_for=("update", "move"),
                    kind="mapping",
                    operations=("update", "move"),
                    label="Row as reviewed",
                ),
                WriteField(
                    "comparison",
                    "Enter exact to compare the reviewed text without trimming whitespace.",
                    operations=("update", "move"),
                    label="Comparison",
                ),
                WriteField(
                    "target_sheet",
                    "Tab to move the row to.",
                    required_for=("move",),
                    operations=("move",),
                    label="Move to tab",
                ),
            ),
        ),
    )

    def validate(self, record_type: str, operation: str, record: dict[str, Any]) -> None:
        if operation == "update" and is_positional(record):
            _text(record, "spreadsheet_id")
            _text(record, "sheet")
            validate_positional(record)
            return
        unknown = set(record) - _ALLOWED[operation]
        if unknown:
            raise ConnectorWriteError(
                f"A Google Sheets row {operation} does not accept {', '.join(sorted(unknown))}."
            )
        _text(record, "spreadsheet_id")
        _text(record, "sheet")
        values = _cells(record, "values", required=operation != "move")
        if operation == "create":
            return
        if record.get("comparison") not in (None, "exact"):
            raise ConnectorWriteError("comparison must be exact when supplied.")
        key_column = _text(record, "key_column")
        if record.get("key_value") in (None, ""):
            raise ConnectorWriteError("A Google Sheets row write requires key_value.")
        reviewed = {
            column.strip(): value
            for column, value in _cells(record, "expected", required=True).items()
        }
        if key_column not in reviewed or _cell_text(reviewed[key_column]) != _cell_text(
            record["key_value"]
        ):
            raise ConnectorWriteError("expected must include the key column with key_value.")
        if operation == "update":
            unreviewed = {column.strip() for column in values} - set(reviewed)
            if unreviewed:
                raise ConnectorWriteError(
                    "expected must include every column being changed: "
                    f"{', '.join(sorted(unreviewed))}."
                )
            return
        if _text(record, "target_sheet") == record["sheet"].strip():
            raise ConnectorWriteError("target_sheet must be a different tab.")

    def receipt_key(
        self,
        *,
        record_type: str,
        operation: str,
        record: dict[str, Any],
        target_key: str,
        request_key: str,
    ) -> str:
        # An append is its own row per request. A change to an existing row is
        # keyed by the row content it was reviewed against (``expected`` is in
        # the digest), so the next reviewed change is a new write.
        if operation == "create":
            return request_key
        if is_positional(record):
            # A cell can go A -> B -> A -> B: the same content again is a new
            # edit, so the request (edit or run) is part of the key; retrying
            # the same request replays its receipt.
            return f"{positional_key(record)}:{request_key}:{record_digest(record)[:16]}"
        row = f"{record['spreadsheet_id']}:{record['sheet']}:{record['key_value']}"
        return f"{row}:{record_digest(record)[:16]}"

    def account_identity(self, context: WriteContext) -> str:
        token = _token(context, "read")
        # A token belongs to one account for as long as it lives, so Google is
        # asked once per token. A token Google has since refused fails the row read.
        digest = hashlib.sha256(token.encode()).hexdigest()
        permission = _PERMISSION_BY_TOKEN.get(digest)
        if permission is None:
            about = _call(context, token, "GET", ABOUT, params={"fields": "user(permissionId)"})
            permission = (about.get("user") or {}).get("permissionId")
            if not permission:
                raise ConnectorWriteError("Google did not identify the connected account.")
            if len(_PERMISSION_BY_TOKEN) >= _REMEMBERED_TOKENS:
                _PERMISSION_BY_TOKEN.clear()
            _PERMISSION_BY_TOKEN[digest] = permission
        return f"google:{permission}"

    def write(
        self,
        context: WriteContext,
        *,
        record_type: str,
        operation: str,
        record: dict[str, Any],
        request_id: str,
    ) -> dict[str, Any]:
        token = _token(context, f"google_drive.Row.{operation}")
        spreadsheet = record["spreadsheet_id"].strip()
        sheet = record["sheet"].strip()
        if operation == "update" and is_positional(record):
            return write_positional(
                record,
                read_row=lambda tab, row: _call(
                    context,
                    token,
                    "GET",
                    f"{API}/{quote(spreadsheet, safe='')}",
                    params={
                        "ranges": [f"{_a1(tab)}!{row}:{row}"],
                        "includeGridData": "true",
                        "fields": GRID_FIELDS,
                    },
                ),
                batch=lambda requests: _batch(context, token, spreadsheet, requests),
                entered=_entered,
                settle=context.settle,
            )
        values = _cells(record, "values", required=False)
        if operation == "create":
            tab = _read(context, token, spreadsheet, [f"{_a1(sheet)}!1:1"])[sheet]
            width = max(tab.column(column) for column in values) + 1
            cells: list[dict[str, Any]] = [{} for _ in range(width)]
            for column, value in values.items():
                cells[tab.column(column)] = _entered(value)
            requests: list[dict[str, Any]] = [_append(tab.id, cells, "userEnteredValue")]
            _batch(context, token, spreadsheet, requests)
            return {"spreadsheet_id": spreadsheet, "sheet": sheet}
        ranges = [_a1(sheet)]
        target_name = str(record.get("target_sheet") or "").strip()
        if target_name:
            ranges.append(f"{_a1(target_name)}!1:1")
        tabs = _read(context, token, spreadsheet, ranges)
        tab = tabs[sheet]
        position = tab.keyed_row(record["key_column"], record["key_value"])
        tab.check_expected(position, record["expected"], exact=record.get("comparison") == "exact")
        if operation == "update":
            row = tab.rows[position]
            for column in values:
                reason = formula_cell_reason(
                    tab.cell(row, tab.column(column)), f"{column} (row {position + 1})"
                )
                if reason is not None:
                    raise ConnectorWriteError(reason, status_code=409)
            requests = [
                {
                    "updateCells": {
                        "rows": [
                            {
                                "values": [
                                    _entered(
                                        value_for_cell(value, tab.cell(row, tab.column(column)))
                                    )
                                ]
                            }
                        ],
                        "fields": "userEnteredValue",
                        "start": {
                            "sheetId": tab.id,
                            "rowIndex": position,
                            "columnIndex": tab.column(column),
                        },
                    }
                }
                for column, value in values.items()
            ]
            _batch(context, token, spreadsheet, requests)
            return {"spreadsheet_id": spreadsheet, "sheet": sheet, "row": position + 1}
        target = tabs[target_name]
        moved = moved_cells(tab, target, position, values)
        requests = [
            _append(target.id, moved, "userEnteredValue,userEnteredFormat"),
            {
                "deleteDimension": {
                    "range": {
                        "sheetId": tab.id,
                        "dimension": "ROWS",
                        "startIndex": position,
                        "endIndex": position + 1,
                    }
                }
            },
        ]
        _batch(context, token, spreadsheet, requests)
        return {"spreadsheet_id": spreadsheet, "sheet": target_name, "moved_from_row": position + 1}


def _append(sheet_id: int, cells: list[dict[str, Any]], fields: str) -> dict[str, Any]:
    return {"appendCells": {"sheetId": sheet_id, "rows": [{"values": cells}], "fields": fields}}


def _a1(sheet: str) -> str:
    return "'" + sheet.replace("'", "''") + "'"


def _token(context: WriteContext, action: str) -> str:
    connection = write_connection(context, "google_drive", action)
    return _token_for_connection(connection, action)


def _token_for_connection(connection: Any, action: str) -> str:
    if action != "read" and SHEETS_SCOPE not in (
        connection.secrets.get(GRANTED_SCOPES_CREDENTIAL_KEY) or []
    ):
        raise ConnectorWriteError(
            GoogleSheetsWriter.record_types[0].reconnect_reason, status_code=409
        )
    if connection.account_linked and connection.secrets.get("access_token"):
        return str(connection.secrets["access_token"])
    try:
        return access_token_from_credentials(GOOGLE_DRIVE_OAUTH, connection.secrets)
    except OAuthFlowError as exc:
        raise ConnectorWriteError(
            f"Reconnect Google Drive before writing to Sheets: {exc}"
        ) from exc


def _read(context: WriteContext, token: str, spreadsheet: str, ranges: list[str]) -> dict[str, Tab]:
    url = f"{API}/{quote(spreadsheet, safe='')}"
    payload = _call(
        context,
        token,
        "GET",
        url,
        params={"ranges": ranges, "includeGridData": "true", "fields": GRID_FIELDS},
    )
    tabs = {tab.title: tab for tab in (Tab(sheet) for sheet in payload.get("sheets") or [])}
    for wanted in ranges:
        name = wanted.split("!")[0][1:-1].replace("''", "'")
        if name not in tabs:
            raise ConnectorWriteError(
                f"The spreadsheet has no tab named {name!r}.", status_code=404
            )
    return tabs


def _batch(
    context: WriteContext, token: str, spreadsheet: str, requests: list[dict[str, Any]]
) -> None:
    _call(
        context,
        token,
        "POST",
        f"{API}/{quote(spreadsheet, safe='')}:batchUpdate",
        {"requests": requests},
        before_send=context.before_write,
    )


def _call(
    context: WriteContext,
    token: str,
    method: str,
    url: str,
    body: dict[str, Any] | None = None,
    *,
    params: dict[str, Any] | None = None,
    before_send: Any = None,
) -> dict[str, Any]:
    response = provider_request(
        "Google Sheets",
        method,
        url,
        token=token,
        json_body=body,
        params=params,
        before_send=before_send,
    )
    if 200 <= response.status_code < 300 and isinstance(response.payload, dict):
        return response.payload
    raise _google_error(context, token, response)


def _google_error(
    context: WriteContext, token: str, response: ProviderResponse
) -> ConnectorWriteError:
    payload = response.payload if isinstance(response.payload, dict) else {}
    raw_error = payload.get("error")
    error: dict[str, Any] = raw_error if isinstance(raw_error, dict) else {}
    raw_status, raw_detail = error.get("status"), error.get("message")
    status = raw_status if isinstance(raw_status, str) else None
    detail = raw_detail if isinstance(raw_detail, str) else ""
    reasons = {
        str(item.get("reason"))
        for item in error.get("details") or []
        if isinstance(item, dict) and item.get("reason")
    }
    if response.status_code == 401:
        retire_rejected_token(context, token)
    if "ACCESS_TOKEN_SCOPE_INSUFFICIENT" in reasons or "insufficient authentication scopes" in (
        detail.lower()
    ):
        message = (
            "This Google Drive connection was made before Lodge could edit spreadsheets. "
            "Reconnect it to allow Sheets edits, then retry."
        )
    elif "SERVICE_DISABLED" in reasons:
        message = "Enable the Google Sheets API in the Google Cloud project, then retry."
    elif response.status_code == 404:
        message = "The spreadsheet was not found, or is not shared with the connected account."
    else:
        message = f"Google Sheets rejected the request (HTTP {response.status_code})" + (
            f": {detail}" if detail else "."
        )
    references = {"google_status": status} if status else {}
    return provider_error("Google Sheets", response, message, references=references)


register_writer(GoogleSheetsWriter())
