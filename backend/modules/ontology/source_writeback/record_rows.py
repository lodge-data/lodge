"""Shared reading of synced provider records for the record-based addressers.

Connectors that sync one provider record per row (HubSpot, Salesloft, Asana,
Quo, Epicor, NetSuite) keep the complete provider record beside the row's
columns (``_lodge_source_json``, stored sanitized as ``lodge_source_json``).
Column names are sanitized on the way in (``updatedAt`` -> ``updatedat``), so
the exact provider field a column came from is found in that record: the one
key whose sanitized form is the column. Nothing is guessed: no match, or more
than one, refuses the write with the column named.

A writer whose check is a whole-record version reports, when it refuses, the
record's current version and the current value of each field it was about to
set (``current_version`` and ``current_values`` in the error response). That
is what tells "the record changed elsewhere" (retry with the new version)
from "the cell Lodge is writing changed" (a conflict).
"""

from __future__ import annotations

import json
from collections.abc import Callable, Mapping
from typing import Any

from backend.core.connectors.providers.rest_tables import SOURCE_JSON_COLUMN
from backend.core.connectors.writers import ConnectorWriteError
from backend.core.tables.ingestion.column_schema import sanitize_column_name
from backend.modules.ontology.source_writeback.addressing import (
    CellWrite,
    Conflict,
    Unaddressable,
    WriterCall,
    text_value,
)
from backend.modules.ontology.source_writeback.cells import SourceCell, same_value

#: The stored name of the complete provider record column.
SOURCE_JSON = sanitize_column_name(SOURCE_JSON_COLUMN)


def one_row(writes: list[CellWrite]) -> SourceCell:
    """The synced row every write sets; one writer call addresses one record."""
    if not writes:
        raise Unaddressable("There is nothing to write.")
    first = writes[0].cell
    if any(
        write.cell.table.id != first.table.id or write.cell.row_id != first.row_id
        for write in writes
    ):
        raise Unaddressable("One write-back call can set cells of only one source record.")
    return first


def source_record(cell: SourceCell, provider: str) -> dict[str, Any]:
    """The complete provider record the sync kept for this row."""
    raw = cell.row.get(SOURCE_JSON)
    try:
        record = json.loads(raw) if isinstance(raw, str) and raw else None
    except ValueError:
        record = None
    if not isinstance(record, dict):
        raise Unaddressable(
            f"The last sync of {cell.table.display_name!r} did not keep the complete {provider} "
            "record for this row, so Lodge cannot tell which field to write. Sync it again, "
            "then retry."
        )
    return record


def provider_field(record: Mapping[str, Any], column: str, cell: SourceCell, provider: str) -> str:
    """The provider field a synced column was read from."""
    matches = [key for key in record if sanitize_column_name(str(key)) == column]
    if len(matches) != 1:
        problem = "no field" if not matches else f"{len(matches)} fields ({', '.join(matches)})"
        raise Unaddressable(
            f"Column {column!r} of {cell.table.display_name!r} matches {problem} of the "
            f"{provider} record, so Lodge cannot tell which {provider} field to write."
        )
    return str(matches[0])


def scalar_field(record: Mapping[str, Any], field: str, column: str, provider: str) -> None:
    """Refuse a field whose value is a nested object or list: it is not one cell."""
    if isinstance(record.get(field), (dict, list)):
        raise Unaddressable(
            f"{provider} field {field!r} (column {column!r}) holds a nested object, not one "
            "value, so Lodge does not write it back."
        )


def scalar_values(
    writes: list[CellWrite],
    record: dict[str, Any],
    *,
    provider: str,
    read_only: Callable[[str], bool],
) -> tuple[dict[str, Any], dict[str, str]]:
    """Provider field -> value to send, and synced column -> provider field."""
    values: dict[str, Any] = {}
    fields: dict[str, str] = {}
    for write in writes:
        cell = write.cell
        field = provider_field(record, cell.column, cell, provider)
        if read_only(field):
            raise Unaddressable(
                f"{provider} sets {field!r} itself (column {cell.column!r}), so Lodge does not "
                "write it back."
            )
        scalar_field(record, field, cell.column, provider)
        values[field] = text_value(write.value)
        fields[cell.column] = field
    return values, fields


def required_text(record: Mapping[str, Any], field: str, cell: SourceCell, provider: str) -> str:
    value = record.get(field)
    if isinstance(value, int) and not isinstance(value, bool):
        value = str(value)
    if not isinstance(value, str) or not value.strip():
        raise Unaddressable(
            f"The {provider} record behind this row of {cell.table.display_name!r} has no "
            f"{field!r}, which Lodge needs to address it. Sync it again, then retry."
        )
    return value


def version_conflict(
    error: ConnectorWriteError,
    call: WriterCall,
    *,
    statuses: tuple[int, ...],
    version_field: str,
) -> Conflict | None:
    """The conflict a whole-record version check reports, or ``None`` for other failures."""
    response = error.response if isinstance(error.response, dict) else None
    if error.status_code not in statuses or response is None:
        return None
    if response.get("gone"):
        return Conflict(
            current={},
            identity_changed=True,
            message="The source record no longer exists, so nothing was written.",
        )
    if "current_version" not in response:
        return None
    values = response.get("current_values")
    written = set(call.fields.values())
    if not isinstance(values, dict) or not written <= set(values):
        # The writer could not say what the fields hold now: never overwrite blind.
        return Conflict(current={}, identity_changed=True, message=str(error))
    current = {column: values[field] for column, field in call.fields.items()}
    # Fields the call resends as Lodge read them (Quo sends title and
    # description together) must still hold that value, or the write would
    # undo someone else's change.
    carried_changed = any(
        not same_value(value, call.record.get(field))
        for field, value in values.items()
        if field not in written
    )
    version = response.get("current_version")
    retry = (
        {**call.record, version_field: version}
        if isinstance(version, str) and version and not carried_changed
        else None
    )
    return Conflict(
        current=current,
        identity_changed=retry is None,
        message=str(error),
        retry_record=retry,
    )


class RecordAddresser:
    """What every record-based addresser shares; subclasses implement ``address``."""

    connector_type: str = ""
    conflict_checked = True
    version_field = ""
    conflict_statuses: tuple[int, ...] = (409,)

    def conflict(self, error: ConnectorWriteError, call: WriterCall) -> Conflict | None:
        if not self.conflict_checked:
            return None
        return version_conflict(
            error, call, statuses=self.conflict_statuses, version_field=self.version_field
        )

    def previous(self, response: Mapping[str, Any], call: WriterCall) -> dict[str, Any]:
        # None of these writers returns the values it replaced.
        return {}

    def preflight(self, context: Any, call: WriterCall) -> None:
        # write_record checks the connection and the write grant; these writers
        # declare no extra provider scopes.
        return None


__all__ = [
    "SOURCE_JSON",
    "RecordAddresser",
    "one_row",
    "provider_field",
    "required_text",
    "scalar_field",
    "scalar_values",
    "source_record",
    "version_conflict",
]
