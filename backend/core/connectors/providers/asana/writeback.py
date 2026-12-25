"""Asana tasks and task comments as a registered connector writer.

Task create opens a task in the given projects (or workspace); update changes
the listed fields of an existing task and adds it to any listed projects it is
not in yet. A comment is an Asana story on a task.

Asana has no update version or idempotency key. An update may carry the
``modified_at`` the reviewer saw: the writer reads the task first and refuses
the update when Asana reports a different value, so a reviewed change never
lands over an edit made after review. Asana gives no compare-and-set, so an
edit landing between that read and the write is not detected.
"""

from __future__ import annotations

import re
from datetime import date
from typing import Any

from backend.core.connectors.writers import (
    ConnectorWriteError,
    WriteContext,
    WriteField,
    WriteRecordType,
    register_writer,
)
from backend.core.connectors.writers.connection import retire_rejected_token, write_connection
from backend.core.connectors.writers.http import (
    ProviderResponse,
    provider_error,
    provider_request,
)
from backend.modules.communications.email_sender import is_email_shaped

API = "https://app.asana.com/api/1.0"
REQUEST_ID_HEADERS = ("x-request-id",)
TASK_OUTPUT_FIELDS = ("gid", "permalink_url", "modified_at")
TASK_OUTPUT = ",".join(TASK_OUTPUT_FIELDS)
#: Task fields whose current values a refused update reports.
COMPARED_FIELDS = ("name", "notes", "due_on")

_GID = re.compile(r"[0-9]{1,32}")
_TASK_FIELDS = {"name", "notes", "assignee", "due_on", "projects", "custom_fields"}
_ALLOWED = {
    ("Task", "create"): _TASK_FIELDS | {"workspace"},
    ("Task", "update"): _TASK_FIELDS | {"task", "modified_at"},
    ("Story", "create"): {"task", "text"},
}


def _gid(value: Any, label: str) -> str:
    if not isinstance(value, str) or not _GID.fullmatch(value):
        raise ConnectorWriteError(f"{label} must be a numeric Asana ID.")
    return value


def _projects(record: dict[str, Any]) -> list[str]:
    raw = record.get("projects")
    if raw in (None, ""):
        return []
    if not isinstance(raw, list):
        raise ConnectorWriteError("projects must be a list of Asana project IDs.")
    projects = [_gid(item, "Each project") for item in raw if item not in (None, "")]
    if len(set(projects)) != len(projects):
        raise ConnectorWriteError("projects lists the same project more than once.")
    return projects


def _task_fields(record: dict[str, Any]) -> dict[str, Any]:
    """The task fields to send, validated; ``projects`` is handled by the caller."""
    data: dict[str, Any] = {}
    for key in ("name", "notes"):
        if key in record:
            if not isinstance(record[key], str):
                raise ConnectorWriteError(f"{key} must be text.")
            data[key] = record[key]
    if "assignee" in record:
        assignee = record["assignee"]
        if assignee not in (None, "") and not (
            assignee == "me"
            or (
                isinstance(assignee, str)
                and (_GID.fullmatch(assignee) or is_email_shaped(assignee))
            )
        ):
            raise ConnectorWriteError("assignee must be an Asana user ID, an email, or me.")
        data["assignee"] = assignee or None
    if "due_on" in record:
        due = record["due_on"]
        if due not in (None, ""):
            try:
                date.fromisoformat(str(due))
            except ValueError as exc:
                raise ConnectorWriteError("due_on must be a date (YYYY-MM-DD).") from exc
        data["due_on"] = due or None
    if "custom_fields" in record:
        fields = record["custom_fields"]
        if not isinstance(fields, dict) or any(
            not isinstance(key, str) or not _GID.fullmatch(key) for key in fields
        ):
            raise ConnectorWriteError("custom_fields must map Asana custom field IDs to values.")
        data["custom_fields"] = fields
    return data


class AsanaWriter:
    connector_type = "asana"
    record_types: tuple[WriteRecordType, ...] = (
        WriteRecordType(
            name="Task",
            label="Asana task",
            operations=("create", "update"),
            output_fields=TASK_OUTPUT_FIELDS,
            fields=(
                WriteField(
                    "task",
                    "ID of the task to update.",
                    required_for=("update",),
                    operations=("update",),
                    label="Task ID",
                ),
                WriteField("name", "Task name.", required_for=("create",)),
                WriteField("notes", "Task description."),
                WriteField("assignee", "Asana user ID or email of the assignee."),
                WriteField("due_on", "Due date (YYYY-MM-DD).", label="Due date"),
                WriteField(
                    "projects",
                    "Asana project IDs to put the task in.",
                    kind="list",
                    label="Projects",
                ),
                WriteField(
                    "custom_fields", "Custom field ID = value, one per line.", kind="mapping"
                ),
                WriteField(
                    "workspace",
                    "Workspace ID, when the task is in no project.",
                    operations=("create",),
                    label="Workspace ID",
                ),
                WriteField(
                    "modified_at",
                    "When the task was last changed, as reviewed.",
                    operations=("update",),
                    label="Last changed (as reviewed)",
                ),
            ),
        ),
        WriteRecordType(
            name="Story",
            label="Asana task comment",
            operations=("create",),
            output_fields=("gid",),
            fields=(
                WriteField(
                    "task",
                    "ID of the task to comment on.",
                    required_for=("create",),
                    label="Task ID",
                ),
                WriteField("text", "Comment text.", required_for=("create",)),
            ),
        ),
    )

    def validate(self, record_type: str, operation: str, record: dict[str, Any]) -> None:
        unknown = set(record) - _ALLOWED[(record_type, operation)]
        if unknown:
            raise ConnectorWriteError(
                f"An Asana {record_type} {operation} does not accept {', '.join(sorted(unknown))}."
            )
        if record_type == "Story":
            _gid(record.get("task"), "task")
            if not isinstance(record.get("text"), str) or not record["text"].strip():
                raise ConnectorWriteError("An Asana comment requires text.")
            return
        _task_fields(record)
        projects = _projects(record)
        if operation == "create":
            if not isinstance(record.get("name"), str) or not record["name"].strip():
                raise ConnectorWriteError("An Asana task requires a name.")
            if record.get("workspace") not in (None, ""):
                _gid(record["workspace"], "workspace")
            elif not projects:
                raise ConnectorWriteError("Put the task in at least one project or a workspace.")
            return
        _gid(record.get("task"), "task")
        modified = record.get("modified_at")
        if modified not in (None, "") and not isinstance(modified, str):
            raise ConnectorWriteError("modified_at must be the timestamp Asana reported.")
        if set(record) <= {"task", "modified_at"}:
            raise ConnectorWriteError("An Asana task update must change at least one field.")

    def receipt_key(
        self,
        *,
        record_type: str,
        operation: str,
        record: dict[str, Any],
        target_key: str,
        request_key: str,
    ) -> str:
        # Each request opens its own task or comment. An update is keyed by the
        # task, the version it was reviewed against, and the request.
        if operation == "update":
            return f"{record['task']}:{record.get('modified_at') or ''}:{request_key}"
        return request_key

    def account_identity(self, context: WriteContext) -> str:
        token = _token(context, "read")
        me = _call(context, token, "GET", "/users/me", opt_fields="gid", confirms=True)
        return f"asana:{me['gid']}"

    def write(
        self,
        context: WriteContext,
        *,
        record_type: str,
        operation: str,
        record: dict[str, Any],
        request_id: str,
    ) -> dict[str, Any]:
        token = _token(context, f"asana.{record_type}.{operation}")
        if record_type == "Story":
            story = _call(
                context,
                token,
                "POST",
                f"/tasks/{record['task']}/stories",
                {"text": record["text"]},
                opt_fields="gid",
                confirms=True,
                before_send=context.before_write,
            )
            return {"gid": story["gid"]}
        data = _task_fields(record)
        projects = _projects(record)
        if operation == "create":
            if record.get("workspace"):
                data["workspace"] = record["workspace"]
            if projects:
                data["projects"] = projects
            task = _call(
                context,
                token,
                "POST",
                "/tasks",
                data,
                opt_fields=TASK_OUTPUT,
                confirms=True,
                before_send=context.before_write,
            )
            return _task_output(task)
        gid = record["task"]
        # The plain fields being set are read too, so a refusal can report them.
        compared = [name for name in COMPARED_FIELDS if name in data]
        current = _call(
            context,
            token,
            "GET",
            f"/tasks/{gid}",
            opt_fields=",".join([TASK_OUTPUT, "projects", *compared]),
        )
        expected = record.get("modified_at")
        if expected and current.get("modified_at") != expected:
            raise ConnectorWriteError(
                "This Asana task changed after it was reviewed. Review the current task, "
                "then retry.",
                status_code=409,
                response={
                    "expected_modified_at": expected,
                    "task": current,
                    "current_version": current.get("modified_at"),
                    "current_values": {name: current.get(name) for name in compared},
                },
            )
        task = current
        if data:
            task = _call(
                context,
                token,
                "PUT",
                f"/tasks/{gid}",
                data,
                opt_fields=TASK_OUTPUT,
                confirms=True,
                before_send=context.before_write,
            )
        present = {
            project.get("gid")
            for project in current.get("projects") or []
            if isinstance(project, dict)
        }
        for project in (item for item in projects if item not in present):
            _call(
                context,
                token,
                "POST",
                f"/tasks/{gid}/addProject",
                {"project": project},
                before_send=context.before_write,
            )
        if projects and not data:
            task = _call(context, token, "GET", f"/tasks/{gid}", opt_fields=TASK_OUTPUT)
        return _task_output(task)


def _task_output(task: dict[str, Any]) -> dict[str, Any]:
    return {field: task.get(field) for field in TASK_OUTPUT_FIELDS}


def _token(context: WriteContext, action: str) -> str:
    token = write_connection(context, "asana", action).secrets.get("access_token")
    if not isinstance(token, str) or not token:
        raise ConnectorWriteError("Add an Asana access token to this connection, then retry.")
    return token


def _call(
    context: WriteContext,
    token: str,
    method: str,
    path: str,
    data: dict[str, Any] | None = None,
    *,
    opt_fields: str | None = None,
    confirms: bool = False,
    before_send: Any = None,
) -> dict[str, Any]:
    """One Asana request; ``confirms`` requires the returned record's ID."""
    response = provider_request(
        "Asana",
        method,
        API + path,
        token=token,
        json_body={"data": data} if data is not None else None,
        params={"opt_fields": opt_fields} if opt_fields else None,
        before_send=before_send,
    )
    payload = response.payload
    result = payload.get("data") if isinstance(payload, dict) else None
    if not 200 <= response.status_code < 300 or not isinstance(result, dict):
        raise _asana_error(context, token, response)
    if confirms and not result.get("gid"):
        raise ConnectorWriteError(
            "Asana did not confirm the written record's ID.",
            status_code=response.status_code,
            response=response.diagnostic_body(),
            provider_details=response.references(REQUEST_ID_HEADERS),
        )
    return result


def _asana_error(
    context: WriteContext, token: str, response: ProviderResponse
) -> ConnectorWriteError:
    payload = response.payload if isinstance(response.payload, dict) else {}
    errors = payload.get("errors") if isinstance(payload.get("errors"), list) else []
    first = errors[0] if errors and isinstance(errors[0], dict) else {}
    if response.status_code == 401:
        retire_rejected_token(context, token)
    detail = first.get("message") if isinstance(first.get("message"), str) else None
    references = response.references(REQUEST_ID_HEADERS)
    if isinstance(first.get("phrase"), str):
        # Asana's support reference for server errors.
        references["asana_phrase"] = first["phrase"]
    message = f"Asana rejected the request (HTTP {response.status_code})" + (
        f": {detail}" if detail else "."
    )
    return provider_error("Asana", response, message, references=references)


register_writer(AsanaWriter())
