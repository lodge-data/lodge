"""Asana tasks, Google Calendar events, and Quo tasks, written by id and version.

Each writer refuses an update when the record's version moved (Asana
``modified_at``, the event's ``etag``, the task's ``revision``) and reports
the current value of the fields it was setting, so the executor can tell a
record edited elsewhere from a conflicting edit of the same field.

Only fields these writers can set as one plain value are addressable: Asana
name, notes and due date; event title, description and location (attendees
are never emailed: ``sendUpdates`` is ``none``); Quo task title, description
and open/completed status.
"""

from __future__ import annotations

from datetime import date, datetime
from typing import Any

from backend.core.connectors.providers.asana.writeback import API as ASANA_API
from backend.modules.ontology.source_writeback.addressing import (
    CellWrite,
    Unaddressable,
    WriterCall,
    register_addresser,
    text_value,
)
from backend.modules.ontology.source_writeback.cells import SourceCell
from backend.modules.ontology.source_writeback.record_rows import (
    RecordAddresser,
    one_row,
    provider_field,
    required_text,
    source_record,
)

ASANA_TASKS_PATH = f"{ASANA_API}/tasks"
ASANA_FIELDS = ("name", "notes", "due_on")
CALENDAR_EVENTS_PATH = "google_calendar:events"
CALENDAR_FIELDS = ("summary", "description", "location")
QUO_TASKS_PATH = "quo:tasks"
QUO_TEXT_FIELDS = ("title", "description")
QUO_STATUSES = ("open", "completed")


def _require_path(cell: SourceCell, path: str, what: str) -> None:
    if str(cell.table.source_path or "") != path:
        raise Unaddressable(
            f"{cell.table.display_name!r} is not the {what} table, so Lodge cannot edit its "
            "records."
        )


def _only(field: str, allowed: tuple[str, ...], column: str, provider: str) -> None:
    if field not in allowed:
        raise Unaddressable(
            f"Lodge writes only {', '.join(allowed)} back to {provider}, not {field!r} "
            f"(column {column!r})."
        )


def _plain_text(value: Any) -> str:
    """Text for a provider text field: empty stays empty, other values as written."""
    value = text_value(value)
    return "" if value is None else str(value)


def _due_on(value: Any, column: str) -> str | None:
    if value in (None, ""):
        return None
    if isinstance(value, datetime):
        raise Unaddressable(
            f"Asana due dates are dates; {column!r} holds a date and time, so it is not written."
        )
    if isinstance(value, date):
        return value.isoformat()
    text = str(value).strip()
    try:
        date.fromisoformat(text)
    except ValueError as exc:
        raise Unaddressable(
            f"Asana due dates are dates (YYYY-MM-DD); {text!r} is not one."
        ) from exc
    return text


class AsanaAddresser(RecordAddresser):
    connector_type = "asana"
    version_field = "modified_at"

    def address(self, session: Any, writes: list[CellWrite]) -> WriterCall:
        cell = one_row(writes)
        _require_path(cell, ASANA_TASKS_PATH, "Asana tasks")
        record = source_record(cell, "Asana")
        gid = required_text(record, "gid", cell, "Asana")
        version = required_text(record, "modified_at", cell, "Asana")
        values: dict[str, Any] = {}
        fields: dict[str, str] = {}
        for write in writes:
            column = write.cell.column
            field = provider_field(record, column, write.cell, "Asana")
            _only(field, ASANA_FIELDS, column, "Asana")
            values[field] = (
                _due_on(write.value, column) if field == "due_on" else _plain_text(write.value)
            )
            fields[column] = field
        return WriterCall(
            connector_type=self.connector_type,
            connector_id=writes[0].connector_id,
            record_type="Task",
            operation="update",
            record={"task": gid, "modified_at": version, **values},
            target_key=f"Task:{gid}",
            locations={
                write.cell.column: f"Asana task {gid}, field {fields[write.cell.column]}"
                for write in writes
            },
            fields=fields,
            writes=tuple(writes),
        )


class GoogleCalendarAddresser(RecordAddresser):
    connector_type = "google_calendar"
    version_field = "etag"
    conflict_statuses = (412,)

    def address(self, session: Any, writes: list[CellWrite]) -> WriterCall:
        cell = one_row(writes)
        _require_path(cell, CALENDAR_EVENTS_PATH, "Google Calendar events")
        row = cell.row
        calendar_id = required_text(row, "calendar_id", cell, "Google Calendar")
        event_id = required_text(row, "id", cell, "Google Calendar")
        etag = required_text(row, "etag", cell, "Google Calendar")
        if row.get("status") == "cancelled":
            raise Unaddressable("This Google Calendar event was cancelled, so it is not edited.")
        values: dict[str, Any] = {}
        fields: dict[str, str] = {}
        for write in writes:
            column = write.cell.column
            _only(column, CALENDAR_FIELDS, column, "Google Calendar")
            values[column] = _plain_text(write.value)
            fields[column] = column
        return WriterCall(
            connector_type=self.connector_type,
            connector_id=writes[0].connector_id,
            record_type="Event",
            operation="update",
            # Lodge's edit of a synced value never emails the event's guests.
            record={
                "calendarId": calendar_id,
                "eventId": event_id,
                "etag": etag,
                "sendUpdates": "none",
                **values,
            },
            target_key=f"Event:{calendar_id}:{event_id}",
            locations={
                write.cell.column: f"Google Calendar event {event_id}, {write.cell.column}"
                for write in writes
            },
            fields=fields,
            writes=tuple(writes),
        )


class QuoAddresser(RecordAddresser):
    connector_type = "quo"
    version_field = "revision"

    def address(self, session: Any, writes: list[CellWrite]) -> WriterCall:
        cell = one_row(writes)
        _require_path(cell, QUO_TASKS_PATH, "Quo tasks")
        record = source_record(cell, "Quo")
        task_id = required_text(record, "taskId", cell, "Quo")
        revision = required_text(record, "revision", cell, "Quo")
        fields: dict[str, str] = {}
        values: dict[str, Any] = {}
        for write in writes:
            column = write.cell.column
            field = provider_field(record, column, write.cell, "Quo")
            _only(field, (*QUO_TEXT_FIELDS, "status"), column, "Quo")
            fields[column] = field
            values[field] = _plain_text(write.value)
        if "status" in values:
            if len(values) > 1:
                raise Unaddressable(
                    "Quo changes a task's status separately from its title and description; "
                    "edit them one at a time."
                )
            if values["status"] not in QUO_STATUSES:
                raise Unaddressable(
                    f"Quo task status can be set only to open or completed, not "
                    f"{values['status']!r}."
                )
            body: dict[str, Any] = {"status": values["status"]}
        else:
            # Quo replaces title and description together: the one not edited is
            # resent as Lodge read it, and the writer reports both if either moved.
            body = {
                name: values[name] if name in values else _plain_text(record.get(name))
                for name in QUO_TEXT_FIELDS
            }
            empty = [name for name, value in body.items() if not value.strip()]
            if empty:
                raise Unaddressable(
                    f"A Quo task needs a {' and '.join(empty)}; an empty value is not written."
                )
        return WriterCall(
            connector_type=self.connector_type,
            connector_id=writes[0].connector_id,
            record_type="Task",
            operation="update",
            record={"taskId": task_id, "revision": revision, **body},
            target_key=f"Task:{task_id}",
            locations={
                write.cell.column: f"Quo task {task_id}, {fields[write.cell.column]}"
                for write in writes
            },
            fields=fields,
            writes=tuple(writes),
        )


register_addresser(AsanaAddresser())
register_addresser(GoogleCalendarAddresser())
register_addresser(QuoAddresser())

__all__ = ["AsanaAddresser", "GoogleCalendarAddresser", "QuoAddresser"]
