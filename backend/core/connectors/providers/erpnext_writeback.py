"""Create an ERPNext document, or change fields on one that already exists.

ERPNext saves a document together with its lines and refuses a save that
carries an old ``modified`` time. An update therefore reads the document,
applies the reviewed fields, and sends that time back, so a change someone
else saved in between is never overwritten.
"""

from __future__ import annotations

import json
import re
from typing import Any

from backend.core.calendar_dates import calendar_date_iso
from backend.core.connectors.providers.rest_api import refuse
from backend.core.connectors.sources.erpnext import (
    auth_headers,
    doctype_path,
    record_types,
    resource_url,
    split_record_type,
)
from backend.core.connectors.sources.manufacturing_api import ManufacturingApiError, ReadOnlyApi
from backend.core.connectors.writers import (
    ConnectorWriteCancelled,
    ConnectorWriteError,
    WriteContext,
    WriteField,
    WriteRecordType,
    record_digest,
    register_writer,
    write_action,
)
from backend.core.connectors.writers.connection import write_connection
from backend.core.connectors.writers.http import ProviderResponse, provider_error
from backend.core.connectors.writers.tenant_http import tenant_request

RECORD_TYPE = "Document"
_MANAGED_FIELDS = frozenset(
    {
        "name",
        "doctype",
        "owner",
        "creation",
        "modified",
        "modified_by",
        "docstatus",
        "idx",
        "parent",
        "parentfield",
        "parenttype",
        # Not fields: ERPNext reads these as instructions, such as which method to run.
        "cmd",
        "data",
        "flags",
        "run_method",
    }
)
_FIELD = re.compile(r"[a-zA-Z][a-zA-Z0-9_]*")
_TIMESTAMP = re.compile(
    r"(\d{4}-\d{2}-\d{2})[T ](\d{2}:\d{2})(:\d{2}(?:\.\d+)?)?\s*(Z|[+-]\d{2}:?\d{2})?"
)
_NO_OFFSET = frozenset({None, "Z", "+00:00", "-00:00", "+0000", "-0000"})
_NOT_SAVED = frozenset({400, 401, 403, 404, 409, 413, 417, 422, 429})


def is_managed(field: str) -> bool:
    """Whether ERPNext sets this field itself, so Lodge never writes it."""
    return field in _MANAGED_FIELDS or field.startswith("_")


class ERPNextWriter:
    connector_type = "erpnext"
    requires_dispatch_fence = True
    record_types = (
        WriteRecordType(
            RECORD_TYPE,
            ("create", "update", "submit"),
            ("doctype", "name", "modified", "docstatus"),
            label="ERPNext record",
            action_labels=(
                ("create", "Create a draft ERPNext record"),
                ("update", "Update an ERPNext record"),
                ("submit", "Submit an ERPNext record and post its stock and accounting"),
            ),
            fields=(
                WriteField(
                    "doctype",
                    "ERPNext record type, such as Purchase Order.",
                    required_for=("create", "update", "submit"),
                    label="Record type",
                ),
                WriteField(
                    "name",
                    "ID of the existing record, such as PUR-ORD-2026-00012.",
                    required_for=("update",),
                    operations=("update", "submit"),
                    label="Record ID",
                ),
                WriteField(
                    "values",
                    "ERPNext field names and their values. To submit a new record, give its "
                    "values instead of an ID.",
                    kind="mapping",
                    required_for=("create", "update"),
                    label="Fields",
                ),
                WriteField(
                    "line_table",
                    "To change one line, the field that holds the lines, such as items.",
                    operations=("update",),
                    label="Line table",
                ),
                WriteField(
                    "line",
                    "To change one line, its row ID.",
                    operations=("update",),
                    label="Line ID",
                ),
                WriteField(
                    "modified",
                    "Refuse the change if the record was saved after this time.",
                    operations=("update", "submit"),
                    label="Last changed",
                ),
            ),
        ),
    )

    def validate(self, record_type: str, operation: str, record: dict[str, Any]) -> None:
        allowed = {f.name for f in self.record_types[0].fields if f.applies_to(operation)}
        if set(record) - allowed:
            raise refuse(f"ERPNext does not take {', '.join(sorted(set(record) - allowed))} here.")
        try:
            names = split_record_type(record.get("doctype"))
        except ValueError as exc:
            raise refuse(str(exc)) from exc
        if len(names) == 2:
            raise refuse("Name the document the line belongs to, and the line with its ID.")
        if operation == "submit" and bool(record.get("name")) == bool(record.get("values")):
            raise refuse("Give the ID of the record to submit, or the values of a new one.")
        if operation != "submit" or record.get("values"):
            _check_values(record.get("values"))
        if operation != "update":
            return
        if not isinstance(record.get("name"), str) or not record["name"].strip():
            raise refuse("Provide the ID of the ERPNext record to change.")
        if bool(record.get("line")) != bool(record.get("line_table")):
            raise refuse("To change one line, provide both the line table and the line ID.")
        if record.get("line_table") and not _FIELD.fullmatch(str(record["line_table"])):
            raise refuse("The line table must be an ERPNext field name, such as items.")
        if any(isinstance(value, (dict, list)) for value in record["values"].values()):
            raise refuse("Change one line at a time instead of replacing the whole list.")

    def receipt_key(
        self,
        *,
        record_type: str,
        operation: str,
        record: dict[str, Any],
        target_key: str,
        request_key: str,
    ) -> str:
        if not record.get("name"):
            return target_key
        return f"{record['doctype']}:{record['name']}:{record_digest(record)}:{request_key}"

    def account_identity(self, context: WriteContext) -> str:
        return resource_url(write_connection(context, self.connector_type, "read").config)

    def write(
        self,
        context: WriteContext,
        *,
        record_type: str,
        operation: str,
        record: dict[str, Any],
        request_id: str,
    ) -> dict[str, Any]:
        conn = write_connection(
            context, self.connector_type, write_action(self.connector_type, record_type, operation)
        )
        try:
            base, headers = resource_url(conn.config), auth_headers(conn.secrets)
            chosen = {split_record_type(name)[0] for name in record_types(conn.config)}
        except ValueError as exc:
            raise _not_sent(str(exc)) from exc
        if record["doctype"].strip() not in chosen:
            raise _not_sent(
                f"This connection is not set up for {record['doctype']}. Add it to the "
                "connection's record types first."
            )
        url = f"{base}/{doctype_path(record['doctype'].strip())}"
        if record.get("values"):
            record = {**record, "values": _site_times(record["values"])}
        if not record.get("name"):
            saved = _send(context, "POST", url, headers, record["values"])
            _confirm(saved, record["values"])
            if operation == "submit":
                saved = _submit_new(context, url, headers, record, saved)
            return _result(record, saved)
        url = f"{url}/{doctype_path(record['name'])}"
        body = _change(_read(base, headers, url), record)
        saved = _send(context, "PUT", url, headers, body)
        if operation == "update":
            _confirm(_target(saved, record), record["values"])
        return _result(record, saved)


def _check_values(values: Any) -> None:
    """Refuse fields ERPNext manages, in the record and in every line inside it."""
    if not isinstance(values, dict) or not values:
        raise refuse("Provide at least one ERPNext field and its value.")
    for field, value in values.items():
        if isinstance(field, str) and is_managed(field):
            raise refuse(f"ERPNext sets {field} itself, so Lodge does not write it.")
        if not isinstance(field, str) or not _FIELD.fullmatch(field):
            raise refuse(f"{field!r} is not an ERPNext field name.")
        for line in value if isinstance(value, list) else [value]:
            if isinstance(line, dict):
                _check_values(line)
        time = _TIMESTAMP.fullmatch(value.strip()) if isinstance(value, str) else None
        if time and time[4] not in _NO_OFFSET:
            raise refuse(
                f"ERPNext keeps times in its own time zone. Give {field} as the time shown in "
                "ERPNext, without an offset."
            )


def _site_times(value: Any) -> Any:
    """Every timestamp as ERPNext stores it: ``2027-01-06 07:00:00``.

    ERPNext times carry no zone. Lodge reads them as they stand and labels them UTC, so
    dropping that label gives back the time shown in ERPNext, whose database refuses it.
    """
    if isinstance(value, dict):
        return {field: _site_times(item) for field, item in value.items()}
    if isinstance(value, list):
        return [_site_times(item) for item in value]
    time = _TIMESTAMP.fullmatch(value.strip()) if isinstance(value, str) else None
    return f"{time[1]} {time[2]}{time[3] or ':00'}" if time else value


def _not_sent(
    message: str, *, status_code: int | None = 400, response: Any = None
) -> ConnectorWriteError:
    """A refusal made before anything reached ERPNext, so the write may be tried again."""
    return ConnectorWriteError(
        message,
        status_code=status_code,
        response=response,
        provider_details={"definitely_not_sent": True},
    )


def _submit_new(
    context: WriteContext,
    url: str,
    headers: dict[str, str],
    record: dict[str, Any],
    draft: dict[str, Any],
) -> dict[str, Any]:
    """Submit a document just created. ERPNext leaves its status at Draft when both
    happen in one request, so it is saved first and submitted second, as its own
    screens do."""
    try:
        return _send(
            context,
            "PUT",
            f"{url}/{doctype_path(str(draft['name']))}",
            headers,
            {"docstatus": 1, "modified": draft.get("modified")},
        )
    except (ConnectorWriteError, ConnectorWriteCancelled) as exc:
        # The draft exists, so this must never look like a write that can be repeated,
        # even when the write was cancelled in between.
        raise ConnectorWriteError(
            f"ERPNext saved {record['doctype']} {draft['name']} as a draft but did not submit "
            f"it. Open it in ERPNext to finish. {exc}",
            status_code=getattr(exc, "status_code", None),
            response=getattr(exc, "response", None),
        ) from exc


def _read(base: str, headers: dict[str, str], url: str) -> dict[str, Any]:
    try:
        payload = ReadOnlyApi(base, headers, subtree=True).get(url)
    except ManufacturingApiError as exc:
        gone = exc.status == 404
        raise _not_sent(
            "The ERPNext record no longer exists, so nothing was changed."
            if gone
            else f"Could not read the ERPNext record before changing it: {exc}",
            status_code=409 if gone else exc.status or None,
            response={"gone": True} if gone else None,
        ) from exc
    data = payload.get("data") if isinstance(payload, dict) else None
    if not isinstance(data, dict) or not data.get("modified"):
        raise _not_sent("ERPNext did not return the record to change.")
    return data


def _target(document: dict[str, Any], record: dict[str, Any]) -> dict[str, Any] | None:
    """The document itself, or the one line of it being changed."""
    if not record.get("line"):
        return document
    lines = document.get(record["line_table"])
    return next(
        (
            line
            for line in (lines if isinstance(lines, list) else [])
            if isinstance(line, dict) and str(line.get("name")) == str(record["line"])
        ),
        None,
    )


def _change(current: dict[str, Any], record: dict[str, Any]) -> dict[str, Any]:
    """The save that makes the reviewed change to the document as it is now."""
    values, target = record.get("values") or {}, _target(current, record)
    if target is None:
        raise _not_sent(
            f"{record['doctype']} {record['name']} no longer has that line, so nothing was "
            "changed.",
            status_code=409,
            response={"gone": True},
        )
    expected = record.get("modified")
    if expected and str(target.get("modified")) != str(expected):
        raise _not_sent(
            f"{record['doctype']} {record['name']} was changed in ERPNext after Lodge read it.",
            status_code=409,
            response={
                "current_version": str(target.get("modified")),
                # ERPNext leaves empty fields out of a document it returns.
                "current_values": {field: target.get(field) for field in values},
            },
        )
    body: dict[str, Any] = {"modified": current["modified"]}
    if not values:
        return {**body, "docstatus": 1}
    if not record.get("line"):
        return {**values, **body}
    # ERPNext replaces the whole list of lines, so every other line goes back as it was.
    body[record["line_table"]] = [
        {**line, **values} if line is target else line for line in current[record["line_table"]]
    ]
    return body


def _send(
    context: WriteContext, method: str, url: str, headers: dict[str, str], body: dict[str, Any]
) -> dict[str, Any]:
    response = tenant_request(
        "ERPNext",
        method,
        url,
        headers=headers,
        # Inside "data", every key is a field; beside it, some are commands.
        json_body={"data": body},
        before_send=context.before_write,
    )
    data = response.payload.get("data") if isinstance(response.payload, dict) else None
    if response.status_code == 200 and isinstance(data, dict) and data.get("name"):
        return data
    raise provider_error(
        "ERPNext",
        response,
        _refusal(response),
        # ERPNext undoes the whole save when it refuses one.
        references={"definitely_not_sent": response.status_code in _NOT_SAVED},
    )


def _refusal(response: ProviderResponse) -> str:
    """ERPNext's own words for why it refused, without its HTML."""
    payload = response.payload if isinstance(response.payload, dict) else {}
    if payload.get("exc_type") == "TimestampMismatchError":
        return "Someone saved this record in ERPNext at the same moment. Nothing was changed."
    try:
        raw = " ".join(
            str(json.loads(message).get("message") or "")
            for message in json.loads(payload.get("_server_messages") or "[]")
        )
    except (ValueError, TypeError, AttributeError):
        raw = ""
    text = " ".join(re.sub(r"<[^>]+>", " ", raw).split())
    return f"ERPNext refused the change: {text}" if text else "ERPNext did not confirm the change."


def _same(sent: Any, saved: Any) -> bool:
    if sent in (None, "") and saved in (None, "", 0):
        return True
    try:
        return abs(float(sent) - float(saved)) < 1e-9
    except (TypeError, ValueError):
        day = calendar_date_iso(sent)
        return str(saved) == str(sent) or (day is not None and day == calendar_date_iso(saved))


def _confirm(saved: dict[str, Any] | None, values: dict[str, Any]) -> None:
    if saved is None:
        raise ConnectorWriteError(
            "ERPNext saved the record but removed the line Lodge changed. Check the record in "
            "ERPNext."
        )
    kept = sorted(
        field
        for field, value in values.items()
        if not isinstance(value, (dict, list)) and not _same(value, saved.get(field))
    )
    if kept:
        raise ConnectorWriteError(
            f"ERPNext saved the record but did not change {', '.join(kept)}. Check the field "
            "name, and that the user Lodge signs in as may change it.",
            response={field: saved.get(field) for field in kept},
        )


def _result(record: dict[str, Any], saved: dict[str, Any]) -> dict[str, Any]:
    return {
        "doctype": record["doctype"],
        **{field: saved.get(field) for field in ("name", "modified", "docstatus")},
    }


register_writer(ERPNextWriter())
