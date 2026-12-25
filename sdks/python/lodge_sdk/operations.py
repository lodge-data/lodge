"""Operation reads and writes, the Python twin of the TypeScript
``operations`` module: same methods, options, routes and result shapes
(snake_case here), returning the API's parsed JSON as plain dicts.

This is the mutating surface, so the argument checks matter more than they do
on a read: a malformed apply is rejected here rather than spending a request
to be told 422.
"""

from __future__ import annotations

import re
import uuid as _uuid_module
from typing import Any, Mapping, Optional
from urllib.parse import quote

from lodge_sdk.client import LodgeClient

_UUID = re.compile(
    r"^[0-9a-f]{8}-[0-9a-f]{4}-[1-8][0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$", re.I
)
_OPERATION_NAME = re.compile(r"^[A-Za-z0-9_]{1,64}$")
_IDEMPOTENCY_KEY = re.compile(r"^[\x21-\x7e]{1,200}$")


class OperationRequestError(ValueError):
    """An option failed validation before any request was sent."""


def _uuid(value: Any, name: str) -> str:
    text = str(value)
    if not _UUID.match(text):
        raise OperationRequestError(f"{name} must be a UUID.")
    return text


def _json_object(value: Any, name: str) -> dict[str, Any]:
    """Check the container, not the values.

    An operation type's own schema is the authority on its parameters, and the
    server answers 422 on a mismatch. Guessing at value rules here would
    reject valid operations the moment a type gains a field.
    """
    if value is None:
        return {}
    if not isinstance(value, Mapping):
        raise OperationRequestError(f"{name} must be an object.")
    return dict(value)


def _run_record(value: Any, context: str) -> dict[str, Any]:
    if not isinstance(value, Mapping) or "id" not in value or "status" not in value:
        raise OperationRequestError(f"{context} did not return an operation run.")
    return dict(value)


class Operations:
    """Operation reads and writes scoped to one project."""

    def __init__(self, client: LodgeClient, project_id: str | _uuid_module.UUID) -> None:
        if not project_id:
            raise OperationRequestError("project_id is required.")
        self._client = client
        self._project_id = str(project_id)

    def _params(self, **query: Any) -> dict[str, Any]:
        return {"project_id": self._project_id, **query}

    def _run_path(self, run_id: str, suffix: str) -> str:
        return f"/api/ontology/operation-runs/{quote(run_id, safe='')}{suffix}"

    def list_operation_types(
        self,
        *,
        target_entity_type: Optional[str] = None,
        include_archived: Optional[bool] = None,
    ) -> list[Any]:
        if target_entity_type is not None and (
            not isinstance(target_entity_type, str) or len(target_entity_type) > 64
        ):
            raise OperationRequestError(
                "target_entity_type must be a string of at most 64 characters."
            )
        if include_archived is not None and not isinstance(include_archived, bool):
            raise OperationRequestError("include_archived must be a boolean.")
        result = self._client.get(
            "/api/ontology/operation-types",
            params=self._params(
                target_entity_type=target_entity_type,
                include_archived=include_archived,
            ),
        )
        return list(result) if isinstance(result, list) else []

    def _resolve_operation_type_id(
        self,
        operation_type_name: Optional[str],
        operation_type_id: Optional[str],
    ) -> str:
        """Resolve a name or id to a live operation type id.

        Archived types are excluded rather than left to the server: applying
        to one fails deep in execution with an opaque error, while here the
        caller gets back the name they passed.
        """
        if bool(operation_type_id) == bool(operation_type_name):
            raise OperationRequestError(
                "Provide exactly one of operation_type_name or operation_type_id."
            )
        if operation_type_id is not None:
            _uuid(operation_type_id, "operation_type_id")
        if operation_type_name is not None and not _OPERATION_NAME.match(str(operation_type_name)):
            raise OperationRequestError(
                "operation_type_name must contain only letters, numbers, and underscores."
            )
        for operation_type in self.list_operation_types():
            if not isinstance(operation_type, Mapping):
                continue
            if operation_type.get("status") == "archived":
                continue
            matches = (
                operation_type.get("id") == operation_type_id
                if operation_type_id
                else operation_type.get("name") == operation_type_name
            )
            if matches:
                return str(operation_type["id"])
        raise OperationRequestError(
            f"Operation type not found: {operation_type_name or operation_type_id}"
        )

    def _apply(
        self,
        operation_type_name: Optional[str],
        operation_type_id: Optional[str],
        target_entity_id: str,
        parameters: Optional[Mapping[str, Any]],
        idempotency_key: Optional[str],
    ) -> dict[str, Any]:
        if idempotency_key is not None and (
            not isinstance(idempotency_key, str) or not _IDEMPOTENCY_KEY.match(idempotency_key)
        ):
            raise OperationRequestError(
                "idempotency_key must be 1-200 visible ASCII characters, such as a UUID."
            )
        resolved_id = self._resolve_operation_type_id(operation_type_name, operation_type_id)
        target = _uuid(target_entity_id, "target_entity_id")
        created = _run_record(
            self._client.post(
                "/api/ontology/operation-runs",
                params=self._params(),
                headers=(
                    {"Idempotency-Key": idempotency_key} if idempotency_key is not None else None
                ),
                # Run creation deduplicates by the key, so a 503 may be retried.
                deduplicated=idempotency_key is not None,
                json_body={
                    "operation_type_id": resolved_id,
                    "target_entity_id": target,
                    "parameters": _json_object(parameters, "parameters"),
                    # Executed in the same request when the policy approves it.
                    "execute": True,
                },
            ),
            "Creating an operation run",
        )
        # A run the project's policy approved on creation runs immediately. A
        # server that predates create-and-execute returns it still approved. A
        # keyed call reaches only a server that executes on create, so an
        # approved run there is the original call's execution, not one to start.
        if created.get("status") != "approved" or idempotency_key is not None:
            return created
        return _run_record(
            self._client.post(
                self._run_path(str(created["id"]), "/execute"),
                params=self._params(),
                json_body={},
            ),
            "Executing an operation run",
        )

    def apply_operation(
        self,
        operation_type_name: str,
        *,
        target_entity_id: str,
        parameters: Optional[Mapping[str, Any]] = None,
        idempotency_key: Optional[str] = None,
    ) -> dict[str, Any]:
        """Propose and, when the policy approves it, execute ``operation_type_name``.

        ``idempotency_key`` makes the call safe to retry: a repeat with the same
        key and the same operation, target and parameters returns the run the
        first call created, in its current status, without executing it again;
        the same key with anything different is refused with a 409.
        """
        return self._apply(operation_type_name, None, target_entity_id, parameters, idempotency_key)

    def apply_operation_by_id(
        self,
        operation_type_id: str,
        *,
        target_entity_id: str,
        parameters: Optional[Mapping[str, Any]] = None,
        idempotency_key: Optional[str] = None,
    ) -> dict[str, Any]:
        """:meth:`apply_operation` by operation type id."""
        return self._apply(None, operation_type_id, target_entity_id, parameters, idempotency_key)

    def get_entity_operations(self, entity_id: str) -> Any:
        """The operations recorded against one entity.

        Scoped by ``project_id`` like every other read here: the route
        enforces it, so an entity id from another project reads as not found.
        """
        identifier = _uuid(entity_id, "entity_id")
        return self._client.get(
            f"/api/ontology/entities/{quote(identifier, safe='')}/operations",
            params=self._params(),
        )

    def update_operation_run_parameters(
        self, run_id: str, parameters: Mapping[str, Any]
    ) -> dict[str, Any]:
        return _run_record(
            self._client.patch(
                self._run_path(_uuid(run_id, "run_id"), "/parameters"),
                params=self._params(),
                json_body={"parameters": _json_object(parameters, "parameters")},
            ),
            "Updating run parameters",
        )

    def update_operation_run_target_properties(
        self, run_id: str, properties: Mapping[str, Any]
    ) -> dict[str, Any]:
        return _run_record(
            self._client.patch(
                self._run_path(_uuid(run_id, "run_id"), "/target-properties"),
                params=self._params(),
                json_body={"properties": _json_object(properties, "properties")},
            ),
            "Updating run target properties",
        )

    def list_operation_runs(
        self,
        *,
        status: Optional[str | list[str]] = None,
        target_entity_id: Optional[str] = None,
        limit: Optional[int] = None,
    ) -> list[Any]:
        """Operation runs in this project, newest first. Pass
        ``status=["pending_approval", "pending_output_review"]`` for the runs
        awaiting a decision; a ``pending_output_review`` run holds values its
        agent reported, not yet written."""
        statuses = None if status is None else [status] if isinstance(status, str) else status
        if statuses is not None and (
            not isinstance(statuses, list)
            or not statuses
            or any(not re.fullmatch(r"[a-z_]{1,32}", str(value)) for value in statuses)
        ):
            raise OperationRequestError(
                "status must be a run status such as pending_approval, or a list of them."
            )
        if limit is not None and (
            isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= 500
        ):
            raise OperationRequestError("limit must be an integer from 1 to 500.")
        result = self._client.get(
            "/api/ontology/operation-runs",
            params=self._params(
                status=None if statuses is None else ",".join(statuses),
                target_entity_id=(
                    None
                    if target_entity_id is None
                    else _uuid(target_entity_id, "target_entity_id")
                ),
                limit=limit,
            ),
        )
        return list(result) if isinstance(result, list) else []

    # There is deliberately no approve or request-revision helper: reviewer
    # decisions are not part of the public API-key contract
    # (docs/api/coding-agents.md). A signed-in reviewer approves in Lodge or in
    # an App Workspace app.

    def reject_operation_run(self, run_id: str) -> dict[str, Any]:
        """Reject (cancel) a run that has not finished."""
        return _run_record(
            self._client.post(
                self._run_path(_uuid(run_id, "run_id"), "/cancel"),
                params=self._params(),
                json_body={},
            ),
            "Rejecting an operation run",
        )

    def get_operation_run_events(self, run_id: str) -> list[Any]:
        """The run's audit trail, oldest first."""
        result = self._client.get(
            self._run_path(_uuid(run_id, "run_id"), "/events"),
            params=self._params(),
        )
        return list(result) if isinstance(result, list) else []

    def create_entity(
        self,
        *,
        entity_type: str,
        name: str,
        properties: Optional[Mapping[str, Any]] = None,
        evidence_file_ids: Optional[list[str]] = None,
    ) -> dict[str, Any]:
        """Create an object, such as the receipt an uploaded photo belongs to.

        An operational type starts its lifecycle at its initial state, so the
        project's rules for that state run. ``evidence_file_ids`` (from
        ``assets.upload_file``) become the object's media evidence, which an
        agent-backed operation on the object is handed.
        """
        if not isinstance(entity_type, str) or not entity_type.strip():
            raise OperationRequestError("create_entity requires an entity_type.")
        if not isinstance(name, str) or not name.strip():
            raise OperationRequestError("create_entity requires a name.")
        file_ids = list(evidence_file_ids or [])
        return dict(
            self._client.post(
                "/api/ontology/entities",
                json_body={
                    "project_id": self._project_id,
                    "entity_type": entity_type,
                    "canonical_name": name,
                    "properties": _json_object(properties, "properties"),
                    "evidence_file_ids": [
                        _uuid(file_id, f"evidence_file_ids[{i}]")
                        for i, file_id in enumerate(file_ids)
                    ],
                },
            )
        )
