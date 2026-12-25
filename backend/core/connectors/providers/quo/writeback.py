"""Reviewed Quo messages, contacts, tasks, and conversation updates."""

from __future__ import annotations

import re
from typing import Any
from urllib.parse import quote

import httpx

from backend.core.connectors.writers import (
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
from backend.models.connectors.configs import ConnectorConfig

API = "https://api.quo.com/v1"
PHONE = re.compile(r"\+[1-9]\d{1,14}\Z")
ID = re.compile(r"[A-Za-z0-9_-]{1,128}\Z")


def text(record: dict, name: str, *, required: bool = False, limit: int = 10000) -> str:
    value = record.get(name, "")
    if not isinstance(value, str) or len(value) > limit or (required and not value.strip()):
        raise ConnectorWriteError(
            f"{name} must be {'nonempty ' if required else ''}text of at most {limit} characters."
        )
    return value


def identifier(value: Any, label: str) -> str:
    if not isinstance(value, str) or not ID.fullmatch(value):
        raise ConnectorWriteError(f"{label} must be a valid Quo ID.")
    return value


def _request(method: str, path: str, token: str, *, body: Any = None, before_send=None) -> Any:
    if before_send is not None:
        before_send()
    try:
        with httpx.Client(timeout=30.0, follow_redirects=False) as client:
            response = client.request(
                method,
                API + path,
                headers={"Authorization": token, "Accept": "application/json"},
                json=body,
            )
    except httpx.RequestError as exc:
        raise ConnectorWriteError(
            "Quo did not confirm the request; check Quo before retrying."
        ) from exc
    try:
        payload = response.json() if response.content else None
    except ValueError:
        payload = None
    result = ProviderResponse(response.status_code, response.headers, payload, response.text)
    if response.status_code < 200 or response.status_code >= 300:
        message = f"Quo returned HTTP {response.status_code}."
        if response.status_code == 408 or response.status_code >= 500 or response.status_code < 400:
            message += " Quo may have accepted the request; check Quo before submitting it again."
        error = provider_error(
            "Quo",
            result,
            message,
            references=result.references(("x-request-id",)),
        )
        # Client rejections other than a timeout confirm the request was refused.
        error.provider_details["definitely_not_sent"] = (
            400 <= response.status_code < 500 and response.status_code != 408
        )
        raise error
    if path.startswith("/conversations/") and isinstance(payload, dict) and "id" in payload:
        return payload
    if not isinstance(payload, dict) or not isinstance(payload.get("data"), dict):
        raise ConnectorWriteError(
            "Quo accepted the request but returned an unexpected response; "
            "check Quo before retrying."
        )
    return payload["data"]


class QuoWriter:
    connector_type = "quo"
    requires_dispatch_fence = True
    record_types: tuple[WriteRecordType, ...] = (
        WriteRecordType(
            name="Message",
            label="Text message",
            operations=("create",),
            output_fields=("id", "status"),
            action_labels=(("create", "Send text messages"),),
            fields=(
                WriteField(
                    "from",
                    "Quo number ID or E.164 phone number to send from.",
                    required_for=("create",),
                    label="From",
                ),
                WriteField(
                    "to",
                    "Recipient phone numbers in E.164 format, one per line.",
                    required_for=("create",),
                    kind="list",
                    label="To",
                ),
                WriteField(
                    "content",
                    "Text to send, up to 1,600 characters.",
                    required_for=("create",),
                    label="Message",
                ),
            ),
        ),
        WriteRecordType(
            name="Contact",
            label="Contact",
            operations=("create", "update"),
            output_fields=("id", "updatedAt"),
            fields=(
                WriteField(
                    "id",
                    "Quo contact ID.",
                    required_for=("update",),
                    operations=("update",),
                    label="Contact ID",
                ),
                WriteField(
                    "updatedAt",
                    "Last updated time as reviewed.",
                    required_for=("update",),
                    operations=("update",),
                    label="Last updated",
                ),
                WriteField(
                    "firstName", "First name.", required_for=("create",), label="First name"
                ),
                WriteField("lastName", "Last name.", label="Last name"),
                WriteField("company", "Company."),
                WriteField("role", "Role."),
                WriteField(
                    "emails",
                    "Email addresses, one per line. Replaces existing addresses when provided.",
                    kind="list",
                ),
                WriteField(
                    "phoneNumbers",
                    "Phone numbers, one per line. Replaces existing numbers when provided.",
                    kind="list",
                    label="Phone numbers",
                ),
            ),
        ),
        WriteRecordType(
            name="Task",
            label="Task",
            operations=("create", "update"),
            output_fields=("taskId", "revision"),
            fields=(
                WriteField(
                    "taskId",
                    "Quo task ID.",
                    required_for=("update",),
                    operations=("update",),
                    label="Task ID",
                ),
                WriteField("title", "Task title.", required_for=("create",)),
                WriteField("description", "Task description.", required_for=("create",)),
                WriteField(
                    "status", "For an update, use completed or open.", operations=("update",)
                ),
                WriteField(
                    "revision",
                    "Task revision as reviewed.",
                    required_for=("update",),
                    operations=("update",),
                ),
                WriteField(
                    "conversationId",
                    "Conversation ID to link.",
                    operations=("create",),
                    label="Conversation ID",
                ),
            ),
        ),
        WriteRecordType(
            name="Conversation",
            label="Conversation",
            operations=("update",),
            output_fields=("id",),
            action_labels=(("update", "Update conversation status"),),
            fields=(
                WriteField(
                    "id", "Quo conversation ID.", required_for=("update",), label="Conversation ID"
                ),
                WriteField("status", "Use open, done, or read.", required_for=("update",)),
            ),
        ),
    )

    def validate(self, record_type: str, operation: str, record: dict[str, Any]) -> None:
        allowed = {
            ("Message", "create"): {"from", "to", "content"},
            ("Contact", "create"): {
                "firstName",
                "lastName",
                "company",
                "role",
                "emails",
                "phoneNumbers",
            },
            ("Contact", "update"): {
                "id",
                "updatedAt",
                "firstName",
                "lastName",
                "company",
                "role",
                "emails",
                "phoneNumbers",
            },
            ("Task", "create"): {"title", "description", "conversationId"},
            ("Task", "update"): {"taskId", "title", "description", "status", "revision"},
            ("Conversation", "update"): {"id", "status"},
        }.get((record_type, operation))
        if allowed is None or set(record) - allowed:
            raise ConnectorWriteError("Unsupported Quo operation or fields.")
        if record_type == "Message":
            sender = text(record, "from", required=True, limit=128)
            if not (PHONE.fullmatch(sender) or (sender.startswith("PN") and ID.fullmatch(sender))):
                raise ConnectorWriteError("From must be a Quo number ID or E.164 phone number.")
            recipients = record.get("to")
            if (
                not isinstance(recipients, list)
                or not 1 <= len(recipients) <= 10
                or any(not isinstance(v, str) or not PHONE.fullmatch(v) for v in recipients)
            ):
                raise ConnectorWriteError("To must contain 1–10 E.164 phone numbers.")
            if len(set(recipients)) != len(recipients):
                raise ConnectorWriteError("To cannot list the same phone number twice.")
            text(record, "content", required=True, limit=1600)
        elif record_type == "Contact":
            if operation == "update":
                identifier(record.get("id"), "Contact ID")
                text(record, "updatedAt", required=True, limit=64)
            else:
                text(record, "firstName", required=True)
            for field in ("firstName", "lastName", "company", "role"):
                if field in record:
                    text(record, field)
            for field in ("emails", "phoneNumbers"):
                if field in record and (
                    not isinstance(record[field], list)
                    or any(not isinstance(v, str) or not v.strip() for v in record[field])
                ):
                    raise ConnectorWriteError(f"{field} must be a list of nonempty strings.")
        elif record_type == "Task":
            if operation == "update":
                identifier(record.get("taskId"), "Task ID")
                text(record, "revision", required=True, limit=128)
                if "status" in record:
                    if record["status"] not in ("open", "completed") or set(record) != {
                        "taskId",
                        "status",
                        "revision",
                    }:
                        raise ConnectorWriteError(
                            "Change a task status separately using open or completed."
                        )
                    return
            text(record, "title", required=True)
            text(record, "description", required=True)
            if record.get("conversationId"):
                identifier(record["conversationId"], "Conversation ID")
        else:
            identifier(record.get("id"), "Conversation ID")
            if record.get("status") not in ("open", "done", "read"):
                raise ConnectorWriteError("Conversation status must be open, done, or read.")

    def receipt_key(self, *, record_type, operation, record, target_key, request_key):
        return request_key if operation == "create" else f"{target_key}:{record_digest(record)}"

    def account_identity(self, context: WriteContext) -> str:
        write_connection(context, "quo", "read")
        with context.session_factory() as session:
            connector = session.get(ConnectorConfig, context.connector_id)
            if (
                connector is None
                or connector.project_id != context.project_id
                or connector.tenant_id != context.tenant_id
            ):
                raise ConnectorWriteError("The Quo connection is unavailable in this project.")
            return f"quo:{connector.account_id or connector.id}"

    def write(self, context: WriteContext, *, record_type, operation, record, request_id):
        del request_id
        try:
            connection = write_connection(
                context, "quo", write_action("quo", record_type, operation)
            )
        except ConnectorWriteError as exc:
            exc.provider_details["definitely_not_sent"] = True
            raise
        token = connection.secrets.get("api_key")
        if not isinstance(token, str) or not token.strip() or any(c in token for c in "\r\n"):
            raise ConnectorWriteError(
                "Reconnect Quo with a valid API key.",
                provider_details={"definitely_not_sent": True},
            )
        if record_type == "Message":
            method, path, body = "POST", "/messages", record
        elif record_type == "Conversation":
            method, path, body = (
                "POST",
                f"/conversations/{quote(record['id'], safe='')}/mark-as-{record['status']}",
                None,
            )
        elif record_type == "Task":
            if operation == "update":
                task_path = f"/tasks/{quote(record['taskId'], safe='')}"
                try:
                    current_task = _request("GET", task_path, token)
                except ConnectorWriteError as exc:
                    exc.provider_details["definitely_not_sent"] = True
                    raise
                if current_task.get("taskId") != record["taskId"]:
                    raise ConnectorWriteError(
                        "Quo returned a different task; no update was sent.",
                        provider_details={"definitely_not_sent": True},
                    )
                if current_task.get("revision") != record["revision"]:
                    raise ConnectorWriteError(
                        "The task changed after review. Review it again before writing.",
                        status_code=409,
                        response={
                            "current_version": current_task.get("revision"),
                            "current_values": {
                                name: current_task.get(name)
                                for name in ("title", "description", "status")
                                if name in record
                            },
                        },
                        provider_details={"definitely_not_sent": True},
                    )
            if operation == "create":
                method, path, body = "POST", "/tasks", record
            elif "status" in record:
                action = "complete" if record["status"] == "completed" else "reopen"
                method, path, body = (
                    "POST",
                    f"/tasks/{quote(record['taskId'], safe='')}/{action}",
                    None,
                )
            else:
                method, path, body = (
                    "PUT",
                    f"/tasks/{quote(record['taskId'], safe='')}",
                    {k: record[k] for k in ("title", "description")},
                )
        else:
            method = "POST" if operation == "create" else "PATCH"
            path = (
                "/contacts"
                if operation == "create"
                else f"/contacts/{quote(record['id'], safe='')}"
            )
            fields = {k: v for k, v in record.items() if k not in ("id", "updatedAt")}
            if operation == "update":
                try:
                    current = _request("GET", path, token)
                except ConnectorWriteError as exc:
                    exc.provider_details["definitely_not_sent"] = True
                    raise
                if current.get("id") != record["id"]:
                    raise ConnectorWriteError(
                        "Quo returned a different contact; no update was sent.",
                        provider_details={"definitely_not_sent": True},
                    )
                if current.get("updatedAt") != record["updatedAt"]:
                    raise ConnectorWriteError(
                        "The contact changed after review. Review it again before writing.",
                        provider_details={"definitely_not_sent": True},
                    )
                original = current.get("defaultFields")
                custom = current.get("customFields")
                if (
                    not isinstance(original, dict)
                    or not isinstance(original.get("emails"), list)
                    or not isinstance(original.get("phoneNumbers"), list)
                    or not isinstance(custom, list)
                ):
                    raise ConnectorWriteError(
                        "Quo did not return the complete contact; no update was sent.",
                        provider_details={"definitely_not_sent": True},
                    )
                fields = {**original, **fields}
            for key in ("emails", "phoneNumbers"):
                if key in record:
                    fields[key] = [{"name": "other", "value": value} for value in record[key]]
            body = {"defaultFields": fields}
            if operation == "update":
                body["customFields"] = custom
        result = _request(method, path, token, body=body, before_send=context.before_write)
        result_key = "taskId" if record_type == "Task" else "id"
        result_id = result.get(result_key)
        if not isinstance(result_id, str) or not result_id:
            raise ConnectorWriteError(
                "Quo accepted the request without a record ID; check Quo before retrying."
            )
        expected = record.get("taskId" if record_type == "Task" else "id")
        if operation == "update" and result_id != expected:
            raise ConnectorWriteError(
                "Quo returned a different record than requested; check Quo before retrying."
            )
        return result


register_writer(QuoWriter())
