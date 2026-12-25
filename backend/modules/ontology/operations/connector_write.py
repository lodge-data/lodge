"""Governed provider writes from object actions (``connector_write`` adapter).

The action declares which connection, record type, and operation it writes,
and takes the record as an object input, from a ``record_template`` filled
with its inputs (see :mod:`.connector_write_template`), or both. Execution is queued to the
operation worker: the run shows progress, can be cancelled until the provider
call, re-checks project policy at the last moment, and writes through the
replay-safe receipt path in :mod:`backend.core.connectors.writers`.
"""

from __future__ import annotations

import uuid
from typing import Any

from sqlmodel import Session

from backend.core.connectors.writers import (
    ConnectorWriteCancelled,
    ConnectorWriteError,
    WriteContext,
    get_writer,
    project_connection,
    write_preview,
    write_record,
    write_target,
)
from backend.core.db.session import get_session
from backend.core.ontology.branch_scope import current_project_branch_id
from backend.core.ontology.branch_visibility import owner_of
from backend.models.base import utcnow
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.ontology_operations import (
    OntologyOperationRun,
    OntologyOperationTypeDefinition,
)
from backend.modules.ontology.operations.authority import run_reports
from backend.modules.ontology.operations.connector_write_template import (
    build_record,
    validate_template,
)
from backend.modules.ontology.operations.errors import (
    OperationPolicyError,
    OperationValidationError,
)
from backend.modules.ontology.operations.progress import record_operation_progress

ADAPTER = "connector_write"


def validate_config(config: dict, parameter_schema: dict | None = None) -> None:
    """Reject an action definition that could never write."""
    try:
        _, kind = write_target(
            str(config.get("connector_type") or ""),
            str(config.get("record_type") or ""),
            str(config.get("operation")),
        )
    except ConnectorWriteError as exc:
        raise OperationValidationError(f"Choose a writable record type and operation: {exc}")
    if config.get("connector_id"):
        try:
            uuid.UUID(str(config["connector_id"]))
        except ValueError as exc:
            raise OperationValidationError("Choose a valid connection.") from exc
    schema = parameter_schema or {}
    properties = schema.get("properties", {})
    if config.get("record_template") is not None:
        validate_template(config["record_template"], set(properties), kind, config["operation"])
    elif (
        not isinstance(properties.get("record"), dict)
        or properties["record"].get("type") != "object"
    ):
        raise OperationValidationError(
            "Fill in the provider record's fields, or declare the record as an object action input."
        )
    outputs = config.get("output_mapping", {})
    if not isinstance(outputs, dict) or any(
        name not in properties
        or name in schema.get("required", [])
        or properties[name].get("type") != "string"
        or source not in kind.output_fields
        for name, source in outputs.items()
    ):
        raise OperationValidationError(
            f"Outputs must map {', '.join(kind.output_fields)} to optional string action inputs."
        )


def enqueue(session: Session, *, operation_type, run) -> dict:
    config = (run.result or {}).get("config") or operation_type.adapter_config
    validate_config(config, operation_type.parameter_schema)
    preview = _preview(config, run)
    record_operation_progress(
        session,
        run=run,
        operation_kind=ADAPTER,
        stage="queued",
        detail=(
            preview["summary"]
            if preview
            else f"Waiting to write the approved {config['connector_type']} record"
        ),
    )
    handoff = {"adapter": ADAPTER, "handed_off": True, "config": dict(config)}
    return {**handoff, "preview": preview} if preview else handoff


def _preview(config: dict, run) -> dict | None:
    """What the write will do (such as credits spent), refused here when it cannot run."""
    record = (run.parameters or {}).get("record")
    if not config.get("connector_id") or not isinstance(record, dict):
        return None
    try:
        return write_preview(
            get_writer(config["connector_type"]),
            WriteContext(
                session_factory=get_session,
                connector_id=config["connector_id"],
                project_id=run.project_id,
                tenant_id=run.tenant_id,
                actor_id=run.executed_by,
                background=False,
            ),
            record_type=config["record_type"],
            operation=config["operation"],
            record=record,
        )
    except ConnectorWriteError as exc:
        raise OperationValidationError(str(exc)) from exc


def _cancellation_check(run) -> Any:
    def check() -> None:
        from backend.core.policies.project_policy import (
            ProjectPolicyOperation,
            enforce_project_policy,
        )

        with get_session() as cancellation_session:
            current = cancellation_session.get(OntologyOperationRun, run.id)
            if (
                current is None
                or current.status != "executing"
                or current.cancel_requested_at is not None
            ):
                raise ConnectorWriteCancelled("Write cancelled before sending")
            enforce_project_policy(
                cancellation_session,
                project_id=run.project_id,
                operation=ProjectPolicyOperation.ASSET_WRITE_CONTENT,
                actor_id=run.executed_by,
            )

    return check


def perform_write(session: Session, *, operation_type: Any, run: Any) -> dict:
    config = (run.result or {}).get("config") or operation_type.adapter_config or {}
    validate_config(config, operation_type.parameter_schema)
    if not config.get("connector_id"):
        raise OperationValidationError("Choose the connection this action writes through.")
    try:
        connector = project_connection(
            session,
            connector_id=config["connector_id"],
            project_id=run.project_id,
            tenant_id=run.tenant_id,
            connector_type=config["connector_type"],
        )
    except ConnectorWriteError as exc:
        raise OperationPolicyError(str(exc)) from exc
    outputs = config.get("output_mapping", {})
    if set(outputs).intersection(run.parameters or {}):
        raise OperationValidationError("Provider output fields cannot be supplied as inputs.")
    writer = get_writer(config["connector_type"])
    record = build_record(config, run.parameters or {}, getattr(writer, "escape_input", None))
    check = _cancellation_check(run)
    check()
    context = WriteContext(
        session_factory=get_session,
        connector_id=connector.id,
        project_id=run.project_id,
        tenant_id=run.tenant_id,
        actor_id=run.executed_by,
        background=False,
        before_write=check,
    )
    key = writer.receipt_key(
        record_type=config["record_type"],
        operation=config["operation"],
        record=record,
        target_key=str(run.target_entity_id),
        request_key=str(run.id),
    )
    result = write_record(
        writer,
        context,
        record_type=config["record_type"],
        operation=config["operation"],
        record=record,
        key=key,
    )
    missing = [source for source in outputs.values() if source not in result]
    if missing:
        raise ConnectorWriteError(
            f"{config['connector_type']} confirmed the write without {', '.join(missing)}."
        )
    return {
        "adapter": ADAPTER,
        "connector_type": config["connector_type"],
        "connector_id": str(connector.id),
        "record": result,
        "computed_parameters": {name: result[source] for name, source in outputs.items()},
    }


def execute(session: Session, *, run_id: uuid.UUID) -> None:
    """Worker entry point for a queued ``connector_write`` run."""
    from backend.modules.ontology.operations.run_execution import (
        _apply_function_parameters,
        _emit_outcome,
        apply_deferred_effects_and_state,
    )
    from backend.modules.ontology.operations.run_lifecycle import _record_event
    from backend.modules.ontology.operations.run_validation import _validate_target

    run = session.get(OntologyOperationRun, run_id)
    if run is None or run.status != "executing":
        return
    if owner_of(run, session) != current_project_branch_id():
        raise OperationValidationError("Provider write is outside the active project branch")
    operation_type = session.get(OntologyOperationTypeDefinition, run.operation_type_id)
    target = session.get(Entity, run.target_entity_id)
    if operation_type is None or target is None:
        raise OperationValidationError("Provider write target is unavailable")
    _validate_target(session, operation_type, target)
    provider = ((run.result or {}).get("config") or operation_type.adapter_config or {}).get(
        "connector_type", "provider"
    )
    record_operation_progress(
        session,
        run=run,
        operation_kind=ADAPTER,
        stage="sending",
        detail=f"Writing the approved record to {provider}",
    )
    session.commit()
    result = None
    try:
        if run.cancel_requested_at is not None:
            raise ConnectorWriteCancelled("Write cancelled before sending")
        # A queued run can outlive a definition edit or a release. Refuse a
        # malformed graph write before making the irreversible provider call.
        from backend.modules.ontology.operations.effect_validation import validate_effect_preflight

        validate_effect_preflight(session, operation_type)
        result = perform_write(session, operation_type=operation_type, run=run)
        with session.begin_nested():
            _apply_function_parameters(operation_type, run, result)
            result.pop("computed_parameters", None)
            effects = apply_deferred_effects_and_state(
                session, operation_type=operation_type, run=run, target=target
            )
            run.result = {**result, **run_reports(run), "graph_effects": effects}
            run.status = "succeeded"
            run.executed_at = utcnow()
            run.error = None
        detail = f"{provider} confirmed the record"
    except ConnectorWriteCancelled as exc:
        run.status = "cancelled"
        run.error = None
        detail = str(exc)
    except Exception as exc:
        run.status = "failed"
        run.error = str(exc)
        if result is not None:
            run.result = {
                key: value for key, value in result.items() if key != "computed_parameters"
            }
            run.error = (
                f"{provider} confirmed the write, but Lodge could not apply its result: {exc}"
            )
        detail = run.error
    session.add(run)
    record_operation_progress(
        session,
        run=run,
        operation_kind=ADAPTER,
        stage=run.status,
        detail=detail,
        status="completed" if run.status == "succeeded" else run.status,
    )
    _record_event(
        session,
        run,
        run.status,
        actor_id=run.executed_by,
        payload=run.result if run.status == "succeeded" else {"error": run.error},
    )
    _emit_outcome(session, run, run.status, actor_id=run.executed_by)
