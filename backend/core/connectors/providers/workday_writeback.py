"""Apply reviewed fields to a configured Workday single-instance custom object."""

from backend.core.connectors.sources.workday import object_base, parent_path
from backend.core.connectors.writers import (
    ConnectorWriteError,
    WriteField,
    WriteRecordType,
    register_writer,
)
from backend.core.connectors.writers.connection import write_connection
from backend.core.connectors.writers.http import provider_error
from backend.core.connectors.writers.tenant_http import tenant_request


class WorkdayWriter:
    connector_type = "workday"
    requires_dispatch_fence = True
    record_types = (
        WriteRecordType(
            "CustomObject",
            ("update",),
            ("parent", "ok"),
            label="Single-instance custom object",
            fields=(
                WriteField(
                    "parent",
                    "Configured parent Workday ID or typed reference ID.",
                    required_for=("update",),
                ),
                WriteField(
                    "fields",
                    "Custom field names and values.",
                    kind="mapping",
                    required_for=("update",),
                ),
            ),
        ),
    )

    def validate(self, record_type, operation, record):
        if (
            set(record) != {"parent", "fields"}
            or not isinstance(record["fields"], dict)
            or not record["fields"]
            or "id" in record["fields"]
        ):
            raise ConnectorWriteError("Provide the parent and editable Workday custom fields.")
        try:
            parent_path(record["parent"])
        except ValueError as exc:
            raise ConnectorWriteError(str(exc)) from exc

    def receipt_key(self, *, record_type, operation, record, target_key, request_key):
        return request_key

    def account_identity(self, context):
        return object_base(
            write_connection(context, "workday", "workday.CustomObject.update").config
        )

    def write(self, context, *, record_type, operation, record, request_id):
        conn = write_connection(context, "workday", "workday.CustomObject.update")
        parent = record["parent"]
        if parent not in conn.config.get("parent_ids", []):
            raise ConnectorWriteError(
                "The Workday parent is outside this connection.",
                provider_details={"definitely_not_sent": True},
            )
        token = conn.secrets.get("access_token")
        if not token:
            raise ConnectorWriteError(
                "Replace the Workday access token.", provider_details={"definitely_not_sent": True}
            )
        url = object_base(conn.config) + "/" + parent_path(parent)
        reply = tenant_request(
            "Workday",
            "PUT",
            url,
            token=token,
            json_body=record["fields"],
            before_send=context.before_write,
        )
        if (
            reply.status_code != 200
            or not isinstance(reply.payload, dict)
            or reply.payload.get("ok") != "OK"
        ):
            raise provider_error(
                "Workday",
                reply,
                "Workday did not confirm the custom object update.",
                references={
                    "definitely_not_sent": reply.status_code in {400, 401, 403, 404, 422, 429}
                },
            )
        return {"parent": parent, **reply.payload}


register_writer(WorkdayWriter())
