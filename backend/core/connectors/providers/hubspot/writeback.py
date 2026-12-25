"""HubSpot CRM as a registered connector writer.

A record is a flat map of HubSpot property names to values. ``id`` and the
reviewed ``updatedAt`` identify the record an update applies to. A Note names
the records it belongs to with ``contact_id``, ``company_id``, or ``deal_id``
(one id or a list of ids).
"""

from __future__ import annotations

import re
from typing import Any

from backend.core.connectors.providers.hubspot.client import HUBSPOT, HubSpotClient
from backend.core.connectors.providers.rest_api import (
    ProviderApiError,
    refuse,
    require_version,
    writer_client,
)
from backend.core.connectors.writers import (
    ConnectorWriteError,
    WriteContext,
    WriteRecordType,
    register_writer,
    write_action,
)

RECORD_OBJECTS = {"Contact": "contacts", "Company": "companies", "Deal": "deals", "Note": "notes"}
# HubSpot-defined association type ids from a note to each record type.
NOTE_ASSOCIATIONS = {"contact_id": 202, "company_id": 190, "deal_id": 214}
IDENTITY_FIELDS = ("id", "updatedAt")
_ID = re.compile(r"[0-9]{1,20}")


def _record_id(value: Any, field: str) -> str:
    text = str(value) if isinstance(value, (str, int)) and not isinstance(value, bool) else ""
    if not _ID.fullmatch(text):
        raise refuse(f"{field} must be a HubSpot record id (digits).")
    return text


def _note_targets(record: dict[str, Any]) -> list[dict[str, Any]]:
    associations = []
    for field, type_id in NOTE_ASSOCIATIONS.items():
        value = record.get(field)
        if value is None:
            continue
        for item in value if isinstance(value, list) else [value]:
            associations.append(
                {
                    "to": {"id": _record_id(item, field)},
                    "types": [
                        {"associationCategory": "HUBSPOT_DEFINED", "associationTypeId": type_id}
                    ],
                }
            )
    return associations


def _properties(record_type: str, record: dict[str, Any]) -> dict[str, Any]:
    reserved = set(IDENTITY_FIELDS) | (set(NOTE_ASSOCIATIONS) if record_type == "Note" else set())
    return {key: value for key, value in record.items() if key not in reserved}


class HubSpotWriter:
    connector_type = "hubspot"
    record_types: tuple[WriteRecordType, ...] = (
        WriteRecordType(
            name="Company", operations=("create", "update"), output_fields=IDENTITY_FIELDS
        ),
        WriteRecordType(
            name="Contact", operations=("create", "update"), output_fields=IDENTITY_FIELDS
        ),
        WriteRecordType(
            name="Deal", operations=("create", "update"), output_fields=IDENTITY_FIELDS
        ),
        WriteRecordType(name="Note", operations=("create",), output_fields=IDENTITY_FIELDS),
    )

    def validate(self, record_type: str, operation: str, record: dict[str, Any]) -> None:
        properties = _properties(record_type, record)
        if not properties:
            raise refuse("A HubSpot write needs at least one property value.")
        for name, value in properties.items():
            if not isinstance(name, str) or not name:
                raise refuse("HubSpot property names must be nonempty text.")
            if isinstance(value, (dict, list)):
                raise refuse(
                    f"HubSpot property {name!r} must be text, a number, true/false, or empty."
                )
        if operation == "create":
            if any(field in record for field in IDENTITY_FIELDS):
                raise refuse("Create must not include an existing record id or updatedAt.")
        else:
            _record_id(record.get("id"), "id")
            if not isinstance(record.get("updatedAt"), str) or not record["updatedAt"]:
                raise refuse("Update requires the record id and the updatedAt it was reviewed at.")
        if record_type == "Note":
            if not properties.get("hs_timestamp"):
                raise refuse("A HubSpot note requires hs_timestamp.")
            if not _note_targets(record):
                raise refuse("A HubSpot note must name a contact_id, company_id, or deal_id.")

    def receipt_key(
        self,
        *,
        record_type: str,
        operation: str,
        record: dict[str, Any],
        target_key: str,
        request_key: str = "",
    ) -> str:
        # One object can collect many Note records, one per run, so a create
        # is keyed by the run that requested it rather than the object.
        if record_type == "Note" and operation == "create" and request_key:
            return f"{target_key}:{request_key}"
        # Keyed by the reviewed updatedAt so the next reviewed update is a new write.
        if operation == "update":
            return f"{target_key}:{record.get('updatedAt', '')}"
        return target_key

    def account_identity(self, context: WriteContext) -> str:
        client = writer_client(HubSpotClient, HUBSPOT, context)
        try:
            return f"hubspot:{client.account_details()['portalId']}"
        except ProviderApiError as exc:
            raise exc.write_error() from exc
        finally:
            client.close()

    def write(
        self,
        context: WriteContext,
        *,
        record_type: str,
        operation: str,
        record: dict[str, Any],
        request_id: str,
    ) -> dict[str, Any]:
        # HubSpot CRM writes accept no idempotency key; the receipt carries replay.
        del request_id
        object_type = RECORD_OBJECTS[record_type]
        action = write_action(self.connector_type, record_type, operation)
        client = writer_client(HubSpotClient, HUBSPOT, context)
        try:
            if operation == "create":
                body: dict[str, Any] = {"properties": _properties(record_type, record)}
                if record_type == "Note":
                    body["associations"] = _note_targets(record)
                data = client.write(
                    "POST",
                    f"/crm/v3/objects/{object_type}",
                    action=action,
                    before_write=context.before_write,
                    body=body,
                )
            else:
                record_id = _record_id(record["id"], "id")
                written = _properties(record_type, record)
                current = client.get_record(object_type, record_id, sorted(written))
                current_properties = current.get("properties")
                current_properties = (
                    current_properties if isinstance(current_properties, dict) else {}
                )
                require_version(
                    HUBSPOT,
                    current,
                    record["updatedAt"],
                    "updatedAt",
                    current_values={name: current_properties.get(name) for name in written},
                )
                data = client.write(
                    "PATCH",
                    f"/crm/v3/objects/{object_type}/{record_id}",
                    action=action,
                    before_write=context.before_write,
                    body={"properties": _properties(record_type, record)},
                )
        except ProviderApiError as exc:
            raise exc.write_error() from exc
        finally:
            client.close()
        if not isinstance(data, dict) or not data.get("id"):
            raise ConnectorWriteError(
                "HubSpot did not confirm the written record id.", response=data
            )
        return {**data, "id": str(data["id"])}


register_writer(HubSpotWriter())
