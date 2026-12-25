"""Reviewed Airtable record changes scoped to a connection's selected bases."""

import re
from typing import Any

from backend.core.connectors.writers import (
    ConnectorWriteError,
    WriteContext,
    WriteField,
    WriteRecordType,
    register_writer,
)
from backend.core.connectors.writers.connection import retire_rejected_token, write_connection
from backend.core.connectors.writers.http import provider_error, provider_request

_OPERATIONS = ("create", "update")
_API = "https://api.airtable.com/v0"


class AirtableWriter:
    connector_type = "airtable"
    requires_dispatch_fence = True
    record_types = (
        WriteRecordType(
            name="Record",
            label="Airtable record",
            operations=_OPERATIONS,
            output_fields=("id", "fields", "createdTime"),
            fields=(
                WriteField("base", "Airtable base ID.", required_for=_OPERATIONS),
                WriteField("table", "Airtable table ID.", required_for=_OPERATIONS),
                WriteField(
                    "id", "Existing record ID.", required_for=("update",), operations=("update",)
                ),
                WriteField(
                    "fields",
                    "Airtable field names or IDs and their values.",
                    required_for=_OPERATIONS,
                    kind="mapping",
                ),
            ),
            oauth_scopes=("data.records:write",),
            reconnect_reason="Sign in again to allow changes to Airtable records.",
        ),
    )

    def validate(self, record_type: str, operation: str, record: dict[str, Any]) -> None:
        ids = {"base": "app", "table": "tbl"}
        if operation == "update":
            ids["id"] = "rec"
        if set(record) != {*ids, "fields"}:
            raise ConnectorWriteError(
                f"Airtable {operation} needs exactly {', '.join(ids)} and fields."
            )
        for name, prefix in ids.items():
            value = record[name]
            if not isinstance(value, str) or not re.fullmatch(prefix + r"[a-zA-Z0-9]+", value):
                raise ConnectorWriteError(f"Invalid Airtable {name} ID.")
        if not isinstance(record["fields"], dict) or not record["fields"]:
            raise ConnectorWriteError("Provide at least one Airtable field.")

    def receipt_key(self, *, record_type, operation, record, target_key, request_key):
        return request_key

    def account_identity(self, context: WriteContext) -> str:
        connection = write_connection(context, "airtable", context.action)
        token = connection.secrets.get("api_key")
        if not token:
            raise ConnectorWriteError("Reconnect the Airtable account.")
        response = provider_request("Airtable", "GET", f"{_API}/meta/whoami", token=token)
        if (
            response.status_code != 200
            or not isinstance(response.payload, dict)
            or not response.payload.get("id")
        ):
            raise provider_error(
                "Airtable", response, "Cannot identify the Airtable account.", references={}
            )
        return f"airtable:{response.payload['id']}"

    def write(self, context, *, record_type, operation, record, request_id):
        connection = write_connection(context, "airtable", f"airtable.Record.{operation}")
        bases = connection.config.get("base_ids")
        if bases and record["base"] not in bases:
            raise ConnectorWriteError(
                "This base is outside the Airtable connection.",
                provider_details={"definitely_not_sent": True},
            )
        token = connection.secrets.get("api_key")
        if not token:
            raise ConnectorWriteError(
                "Reconnect the Airtable account.", provider_details={"definitely_not_sent": True}
            )
        url = f"{_API}/{record['base']}/{record['table']}"
        if operation == "update":
            url += f"/{record['id']}"
        response = provider_request(
            "Airtable",
            "PATCH" if operation == "update" else "POST",
            url,
            token=token,
            json_body={"fields": record["fields"]},
            before_send=context.before_write,
        )
        if response.status_code == 401:
            retire_rejected_token(context, token)
        data = response.payload
        if not (
            200 <= response.status_code < 300
            and isinstance(data, dict)
            and isinstance(data.get("id"), str)
            and isinstance(data.get("fields"), dict)
            and "details" not in data
            and (operation != "update" or data["id"] == record["id"])
        ):
            raise provider_error(
                "Airtable",
                response,
                "Airtable did not confirm the complete record change.",
                references={
                    "definitely_not_sent": response.status_code in {400, 401, 403, 404, 422, 429}
                },
            )
        return data


register_writer(AirtableWriter())
