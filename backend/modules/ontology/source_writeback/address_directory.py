"""Google Workspace staff accounts, written by user ID and the account as Lodge read it.

The directory sync keeps Google's complete user record beside each row
(``source_json``). The editable columns are the staff fields Google lets an
administrator set as one value; the account's version is the digest of those
fields as read, and the writer refuses when any of them moved since.
"""

from __future__ import annotations

import json
from typing import Any

from backend.core.connectors.providers.google_directory_writeback import user_version
from backend.core.connectors.sources.google_directory import SOURCE_PATH
from backend.modules.ontology.source_writeback.addressing import (
    CellWrite,
    Unaddressable,
    WriterCall,
    register_addresser,
    text_value,
)
from backend.modules.ontology.source_writeback.record_rows import (
    RecordAddresser,
    one_row,
    required_text,
)

DIRECTORY_USERS_PATH = SOURCE_PATH
#: Synced column -> the Google user field it writes.
DIRECTORY_FIELDS = {
    "given_name": "givenName",
    "family_name": "familyName",
    "org_unit": "orgUnitPath",
    "suspended": "suspended",
}
_TRUE = frozenset({"true", "yes", "1", "suspended"})
_FALSE = frozenset({"false", "no", "0", "active", ""})


def _suspended(value: Any) -> bool:
    if isinstance(value, bool):
        return value
    text = str(text_value(value) if value is not None else "").strip().lower()
    if text in _TRUE:
        return True
    if text in _FALSE:
        return False
    raise Unaddressable(f"Suspended must be true or false, not {value!r}.")


def _value(column: str, value: Any) -> Any:
    if column == "suspended":
        return _suspended(value)
    text = "" if value is None else str(text_value(value)).strip()
    if column == "org_unit" and not text.startswith("/"):
        raise Unaddressable(
            f"Organizational unit must be a path such as / or /Staff, not {value!r}."
        )
    if column in ("given_name", "family_name") and not text:
        raise Unaddressable("Google requires a first and last name, so it cannot be cleared.")
    return text


class GoogleDirectoryAddresser(RecordAddresser):
    connector_type = "google_directory"
    version_field = "version"

    def address(self, session: Any, writes: list[CellWrite]) -> WriterCall:
        cell = one_row(writes)
        if str(cell.table.source_path or "") != DIRECTORY_USERS_PATH:
            raise Unaddressable(
                f"{cell.table.display_name!r} is not the Google Workspace users table, so "
                "Lodge cannot edit its accounts."
            )
        record = _record(cell)
        user_id = required_text(record, "id", cell, "Google Workspace")
        account = record.get("primaryEmail") or user_id
        values: dict[str, Any] = {}
        fields: dict[str, str] = {}
        for write in writes:
            column = write.cell.column
            if column not in DIRECTORY_FIELDS:
                raise Unaddressable(
                    "Lodge writes only first name, last name, organizational unit and "
                    f"suspended back to Google Workspace, not {column!r}."
                )
            fields[column] = DIRECTORY_FIELDS[column]
            values[DIRECTORY_FIELDS[column]] = _value(column, write.value)
        return WriterCall(
            connector_type=self.connector_type,
            connector_id=writes[0].connector_id,
            record_type="User",
            operation="update",
            record={"userKey": user_id, "version": user_version(record), **values},
            target_key=f"User:{user_id}",
            locations={
                write.cell.column: f"Google Workspace account {account}, "
                f"{write.cell.column.replace('_', ' ')}"
                for write in writes
            },
            fields=fields,
            writes=tuple(writes),
        )


def _record(cell: Any) -> dict[str, Any]:
    """The Google user record the directory sync kept in ``source_json``."""
    raw = cell.row.get("source_json")
    try:
        record = json.loads(raw) if isinstance(raw, str) and raw else None
    except ValueError:
        record = None
    if not isinstance(record, dict):
        raise Unaddressable(
            f"The last sync of {cell.table.display_name!r} did not keep the complete Google "
            "account for this row, so Lodge cannot check it before writing. Sync it again, "
            "then retry."
        )
    return record


register_addresser(GoogleDirectoryAddresser())

__all__ = ["DIRECTORY_FIELDS", "DIRECTORY_USERS_PATH", "GoogleDirectoryAddresser"]
