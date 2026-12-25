"""Update one reviewed BAQ row or quote revision, or commit one SysML element."""

import re
from uuid import UUID

from backend.core.connectors.providers.collaboration_writeback import ReviewedCreate
from backend.core.connectors.sources.epicor import EpicorSource
from backend.core.connectors.sources.paperless_parts import PaperlessPartsSource
from backend.core.connectors.sources.sysml_v2.config import parse_config
from backend.core.connectors.writers import (
    ConnectorWriteError,
    WriteField,
    WriteRecordType,
    register_writer,
)
from backend.core.connectors.writers.http import provider_error
from backend.core.connectors.writers.tenant_http import tenant_request


class EpicorWriter(ReviewedCreate):
    connector_type = "epicor"
    record_types = (
        WriteRecordType(
            "Row",
            ("update",),
            ("key",),
            fields=(
                WriteField(
                    "row",
                    "BAQ key columns and changed fields.",
                    kind="mapping",
                    required_for=("update",),
                ),
            ),
        ),
    )

    def validate(self, record_type, operation, record):
        row = record.get("row")
        if (
            set(record) != {"row"}
            or not isinstance(row, dict)
            or not row
            or any(
                not re.fullmatch(r"[a-zA-Z_][a-zA-Z0-9_]*", name)
                or name.lower() in {"rowmod", "rowmode"}
                or isinstance(value, (dict, list))
                for name, value in row.items()
            )
        ):
            raise ConnectorWriteError("Provide BAQ columns and scalar values for a row update.")

    def write(self, context, *, record_type, operation, record, request_id):
        conn = self._connection(context)
        src = EpicorSource(conn.secrets, conn.config)
        row = record["row"]
        keys = src.keys("baq")
        if any(row.get(k) is None for k in keys) or not set(row) - set(keys):
            raise ConnectorWriteError("Provide every BAQ primary key and a changed field.")
        response = tenant_request(
            "Epicor",
            "PATCH",
            src.api.endpoint,
            headers=src.api.headers,
            json_body=row,
            before_send=context.before_write,
        )
        if response.status_code not in {200, 204}:
            raise provider_error("Epicor", response, "BAQ update was not confirmed.", references={})
        return {"key": {k: row[k] for k in keys}}


class QuoteWriter(ReviewedCreate):
    connector_type = "paperless_parts"
    record_types = (
        WriteRecordType(
            "Quote",
            ("update",),
            ("number", "revision", "status"),
            fields=tuple(
                WriteField(k, d, required_for=("update",))
                for k, d in (
                    ("number", "Quote number."),
                    ("revision", "Quote revision."),
                    ("status", "Outstanding, cancelled, lost or trash."),
                )
            ),
        ),
    )

    def validate(self, record_type, operation, record):
        if (
            set(record) != {"number", "revision", "status"}
            or not re.fullmatch(r"[1-9][0-9]*", str(record["number"]))
            or not re.fullmatch(r"0|[1-9][0-9]*", str(record["revision"]))
            or record["status"] not in ("outstanding", "cancelled", "lost", "trash")
        ):
            raise ConnectorWriteError("Supply a quote number, revision and supported status.")

    def write(self, context, *, record_type, operation, record, request_id):
        conn = self._connection(context)
        src = PaperlessPartsSource(conn.secrets, conn.config)
        if "quotes" not in src.stream_names:
            raise ConnectorWriteError("Select the quotes stream on this connection.")
        quote_url = f"{src.source_path('quotes')}/{record['number']}"
        url = f"{quote_url}/status_change?revision={record['revision']}"
        response = tenant_request(
            "Paperless Parts",
            "PATCH",
            url,
            headers=src.api.headers,
            json_body={"status": record["status"]},
            before_send=context.before_write,
        )
        data = response.payload
        if (
            response.status_code != 200
            or not isinstance(data, dict)
            or data.get("number") != int(record["number"])
            or data.get("revision_number") != int(record["revision"])
            or data.get("status") != record["status"]
        ):
            raise provider_error(
                "Paperless Parts", response, "Quote status was not confirmed.", references={}
            )
        return dict(record)


class SysmlWriter(ReviewedCreate):
    connector_type = "sysml_v2"
    record_types = (
        WriteRecordType(
            "Element",
            ("create",),
            ("commit",),
            fields=(
                WriteField(
                    "previous_commit", "Reviewed parent commit UUID.", required_for=("create",)
                ),
                WriteField(
                    "element",
                    "New model element with its SysML type.",
                    kind="mapping",
                    required_for=("create",),
                ),
            ),
        ),
    )

    def validate(self, record_type, operation, record):
        element = record.get("element")
        if (
            set(record) != {"element", "previous_commit"}
            or not isinstance(element, dict)
            or not isinstance(element.get("@type"), str)
            or not element["@type"]
            or "@id" in element
        ):
            raise ConnectorWriteError(
                "Provide a new element with its SysML type and no existing identity."
            )
        try:
            UUID(str(record["previous_commit"]))
        except ValueError as exc:
            raise ConnectorWriteError("Provide the reviewed parent commit UUID.") from exc

    def write(self, context, *, record_type, operation, record, request_id):
        conn = self._connection(context)
        cfg = parse_config(conn.config, conn.secrets)
        if (
            not cfg.base_url
            or not cfg.base_url.startswith("https://")
            or not cfg.branch_id
            or not cfg.bearer_token
        ):
            raise ConnectorWriteError(
                "Select a writable HTTPS model server, project, branch and token."
            )
        try:
            project, branch = str(UUID(cfg.project_id)), str(UUID(cfg.branch_id))
        except ValueError as exc:
            raise ConnectorWriteError("Select a project and branch by UUID.") from exc
        url = f"{cfg.base_url}/projects/{project}/commits?branchId={branch}"
        body = {
            "@type": "Commit",
            "owningProject": {"@id": project},
            "previousCommit": [{"@id": record["previous_commit"]}],
            "change": [{"@type": "DataVersion", "payload": record["element"]}],
        }
        response = tenant_request(
            "SysML",
            "POST",
            url,
            token=cfg.bearer_token,
            json_body=body,
            before_send=context.before_write,
        )
        data = response.payload
        if response.status_code != 201 or not isinstance(data, dict) or not data.get("@id"):
            raise provider_error(
                "SysML", response, "Model commit was not confirmed.", references={}
            )
        return {"commit": data["@id"]}


for writer in (EpicorWriter(), QuoteWriter(), SysmlWriter()):
    register_writer(writer)
