"""Google Calendar events as a registered connector writer.

Create inserts an event under a Lodge-chosen event ID, so an uncertain
delivery that already reached Google is found instead of duplicated. Update
patches and cancel deletes only the event version that was reviewed: both
send its etag as ``If-Match``, and Google refuses the write when the event
changed since. Every write states whether Google emails the attendees.
"""

from __future__ import annotations

from typing import Any

from backend.core.connectors.providers.google_calendar.client import (
    SEND_UPDATES,
    GoogleCalendarClient,
    GoogleCalendarError,
    event_id_for,
)
from backend.core.connectors.writers import (
    ConnectorWriteError,
    WriteContext,
    WriteRecordType,
    register_writer,
    write_action,
)

ADDRESS_FIELDS = frozenset({"calendarId", "eventId", "etag", "sendUpdates"})
LODGE_OWNED_FIELDS = frozenset({"id", "iCalUID", "recurringEventId", "htmlLink", "created"})


def _client(context: WriteContext) -> GoogleCalendarClient:
    return GoogleCalendarClient(
        session_factory=context.session_factory,
        connector_id=context.connector_id,
        project_id=context.project_id,
        tenant_id=context.tenant_id,
        actor_id=context.actor_id,
        background=context.background,
        before_write=context.before_write,
    )


def _text(value: Any) -> bool:
    return isinstance(value, str) and bool(value.strip())


def _validate_time(record: dict[str, Any], name: str, required: bool) -> None:
    if name not in record and not required:
        return
    value = record.get(name)
    if not isinstance(value, dict) or not (
        _text(value.get("dateTime")) or _text(value.get("date"))
    ):
        raise ConnectorWriteError(
            f"{name} needs a dateTime (timed event) or a date (all-day event)."
        )


def _validate_attendees(record: dict[str, Any]) -> None:
    attendees = record.get("attendees", [])
    if not isinstance(attendees, list) or any(
        not isinstance(person, dict) or not _text(person.get("email")) for person in attendees
    ):
        raise ConnectorWriteError("Each attendee needs an email address.")


def _event_fields(record: dict[str, Any]) -> dict[str, Any]:
    return {key: value for key, value in record.items() if key not in ADDRESS_FIELDS}


def _validate(operation: str, record: dict[str, Any]) -> None:
    if record.get("sendUpdates") not in SEND_UPDATES:
        raise ConnectorWriteError(
            "Choose whether Google emails attendees: sendUpdates all, externalOnly, or none."
        )
    if "calendarId" in record and not _text(record["calendarId"]):
        raise ConnectorWriteError("calendarId must name a calendar, or be omitted for primary.")
    owned = LODGE_OWNED_FIELDS.intersection(record)
    if owned:
        raise ConnectorWriteError(
            f"Google or Lodge assigns {', '.join(sorted(owned))}; remove them from the record."
        )
    if operation != "create" and not (_text(record.get("eventId")) and _text(record.get("etag"))):
        raise ConnectorWriteError("Changing an event requires its eventId and reviewed etag.")
    if operation == "create" and ({"eventId", "etag"} & set(record)):
        raise ConnectorWriteError("A new event must not name an existing eventId or etag.")
    fields = _event_fields(record)
    if operation == "cancel":
        if fields:
            raise ConnectorWriteError(
                "Cancelling takes only calendarId, eventId, etag, and sendUpdates."
            )
        return
    if operation == "update" and not fields:
        raise ConnectorWriteError("An update must change at least one event field.")
    if operation == "create" and not _text(record.get("summary")):
        raise ConnectorWriteError("A new event needs a summary (its title).")
    _validate_time(record, "start", operation == "create")
    _validate_time(record, "end", operation == "create")
    _validate_attendees(record)


def _confirmed(calendar_id: str, event: dict[str, Any]) -> dict[str, Any]:
    if not _text(event.get("id")):
        raise ConnectorWriteError("Google Calendar did not confirm the event ID.", response=event)
    return {**event, "calendarId": calendar_id}


def _write_error(
    exc: GoogleCalendarError, current: dict[str, Any] | None = None
) -> ConnectorWriteError:
    error = exc.write_error()
    if exc.status_code != 412:
        return error
    return ConnectorWriteError(
        "The event changed in Google Calendar after it was reviewed. Review the current "
        "event and submit a new change.",
        status_code=412,
        response=error.response if current is None else {"provider": error.response, **current},
        provider_details=error.provider_details,
    )


def _current_event(
    client: GoogleCalendarClient, calendar_id: str, record: dict[str, Any], action: str
) -> dict[str, Any]:
    """The event as Google holds it now, for a refused update: its etag and the fields set."""
    try:
        event = client.event(calendar_id, record["eventId"], action)
    except GoogleCalendarError as exc:
        if exc.status_code in (404, 410):
            return {"gone": True}
        raise exc.write_error() from exc
    if event.get("status") == "cancelled":
        return {"gone": True}
    return {
        "current_version": event.get("etag"),
        "current_values": {name: event.get(name) for name in _event_fields(record)},
    }


class GoogleCalendarWriter:
    connector_type = "google_calendar"
    record_types: tuple[WriteRecordType, ...] = (
        WriteRecordType(
            name="Event",
            operations=("create", "update", "cancel"),
            output_fields=("id", "etag", "status", "htmlLink", "iCalUID"),
        ),
    )

    def validate(self, record_type: str, operation: str, record: dict[str, Any]) -> None:
        _validate(operation, record)

    def receipt_key(
        self,
        *,
        record_type: str,
        operation: str,
        record: dict[str, Any],
        target_key: str,
        request_key: str | None = None,
    ) -> str:
        # Changes are keyed by the event version they were reviewed against, so
        # the next reviewed change of the same event is a new write.
        if operation == "create":
            return target_key
        return f"{target_key}:{record.get('eventId', '')}:{record.get('etag', '')}:{operation}"

    def account_identity(self, context: WriteContext) -> str:
        try:
            return _client(context).primary_calendar_id()
        except GoogleCalendarError as exc:
            raise exc.write_error() from exc

    def write(
        self,
        context: WriteContext,
        *,
        record_type: str,
        operation: str,
        record: dict[str, Any],
        request_id: str,
    ) -> dict[str, Any]:
        client = _client(context)
        action = write_action(self.connector_type, record_type, operation)
        calendar_id = record.get("calendarId") or "primary"
        send_updates = record["sendUpdates"]
        try:
            if operation == "create":
                event_id = event_id_for(request_id)
                created = client.insert_event(
                    calendar_id, {**_event_fields(record), "id": event_id}, send_updates, action
                )
                return _confirmed(
                    calendar_id, created or client.event(calendar_id, event_id, action)
                )
            if operation == "update":
                try:
                    patched = client.patch_event(
                        calendar_id,
                        record["eventId"],
                        record["etag"],
                        _event_fields(record),
                        send_updates,
                        action,
                    )
                except GoogleCalendarError as exc:
                    if exc.status_code != 412:
                        raise
                    current = _current_event(client, calendar_id, record, action)
                    raise _write_error(exc, current) from exc
                return _confirmed(calendar_id, patched)
            client.delete_event(
                calendar_id, record["eventId"], record["etag"], send_updates, action
            )
        except GoogleCalendarError as exc:
            raise _write_error(exc) from exc
        return {"id": record["eventId"], "calendarId": calendar_id, "status": "cancelled"}


register_writer(GoogleCalendarWriter())
