"""Governed creation of Salesforce cases and ServiceNow incidents."""

from backend.core.connectors.providers.collaboration_writeback import ReviewedCreate, required
from backend.core.connectors.sources.service_records import SalesforceSource, ServiceNowSource
from backend.core.connectors.writers import (
    ConnectorWriteError,
    WriteField,
    WriteRecordType,
    register_writer,
)
from backend.core.connectors.writers.http import provider_error
from backend.core.connectors.writers.tenant_http import tenant_request


class ServiceRecordWriter(ReviewedCreate):
    def __init__(self, source, kind, subject):
        self.source = source
        self.connector_type = source.connector_type
        self.subject = subject
        self.record_types = (
            WriteRecordType(
                kind,
                ("create",),
                ("id",),
                fields=(
                    required("summary", "Case or incident summary."),
                    WriteField(
                        "fields",
                        "Additional provider fields required by your tenant.",
                        kind="mapping",
                    ),
                ),
            ),
        )

    def validate(self, record_type, operation, record):
        super().validate(record_type, operation, record)
        fields = record.get("fields", {})
        if not isinstance(fields, dict) or {str(k).lower() for k in fields} & {
            "id",
            "sys_id",
            "sys_class_name",
            "attributes",
            self.subject.lower(),
        }:
            raise ConnectorWriteError("Supply editable fields for the selected record type.")

    def write(self, context, *, record_type, operation, record, request_id):
        conn = self._connection(context)
        src = self.source(conn.secrets, conn.config)
        response = tenant_request(
            self.connector_type,
            "POST",
            src.source_path(None),
            headers=src.api.headers,
            json_body={**record.get("fields", {}), self.subject: record["summary"]},
            before_send=context.before_write,
        )
        payload = response.payload
        key = None
        if isinstance(payload, dict) and response.status_code == 201:
            if self.connector_type == "salesforce" and payload.get("success") is True:
                key = payload.get("id")
            elif self.connector_type == "servicenow" and isinstance(payload.get("result"), dict):
                key = payload["result"].get("sys_id")
        if not isinstance(key, str) or not key:
            raise provider_error(
                self.connector_type,
                response,
                "Creation was not confirmed.",
                references={
                    "definitely_not_sent": response.status_code in {400, 401, 403, 404, 422, 429}
                },
            )
        return {"id": key}


register_writer(ServiceRecordWriter(SalesforceSource, "Case", "Subject"))
register_writer(ServiceRecordWriter(ServiceNowSource, "Incident", "short_description"))
