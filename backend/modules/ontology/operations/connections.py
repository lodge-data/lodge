"""Bind a connection before an operation is proposed for approval."""

import uuid

from sqlmodel import Session

from backend.core.connectors.security.requirements import (
    ConnectionRequirement,
    require_step_connection,
)
from backend.models.knowledge.ontology_operations import OntologyOperationTypeDefinition
from backend.modules.ontology.operations.errors import OperationValidationError


def operation_connection_requirement(operation_type, *, background=False):
    from backend.core.connectors.security.dependencies import connection_requirement

    config = operation_type.adapter_config or {}
    inferred = None
    if operation_type.execution_adapter == "connector_write":
        from backend.core.connectors.writers.connection import write_requirement

        inferred = write_requirement(
            str(config.get("connector_type") or ""),
            str(config.get("record_type")),
            str(config.get("operation")),
            background=background,
        )
    elif operation_type.execution_adapter == "email" and config.get("provider") == "gmail":
        inferred = ConnectionRequirement(
            connector_type="gmail",
            actions=["gmail.send"],
            background=background,
        )
    try:
        requirement = connection_requirement(config, inferred=inferred, background=background)
    except ValueError as exc:
        raise OperationValidationError(str(exc)) from exc
    if requirement and operation_type.execution_adapter == "noop":
        raise OperationValidationError(
            "An action requiring a service cannot use local-only execution."
        )
    return requirement


def operation_background(session, run):
    from backend.models.pipelines import ManagedPipelineRun

    if run.managed_pipeline_run_id is None:
        return run.proposed_by_kind in {"operational_rule", "managed_pipeline", "system"}
    pipeline = session.get(ManagedPipelineRun, run.managed_pipeline_run_id)
    return pipeline is None or pipeline.trigger_reason != "manual"


def check_operation_connection(session, *, operation_type, run, actor_id):
    """Recheck the reviewed account before any effects; never select another account."""
    from types import SimpleNamespace

    config = (run.result or {}).get("config") or operation_type.adapter_config or {}
    requirement = operation_connection_requirement(
        SimpleNamespace(execution_adapter=operation_type.execution_adapter, adapter_config=config),
        background=operation_background(session, run),
    )
    current_requirement = operation_connection_requirement(
        operation_type, background=operation_background(session, run)
    )
    requirements = [requirement] if requirement else []
    if current_requirement and current_requirement != requirement:
        requirements.append(current_requirement)
    for requirement in requirements:
        connector_id = config.get("connector_id")
        require_step_connection(
            session,
            requirement=requirement,
            project_id=run.project_id,
            tenant_id=run.tenant_id,
            actor_id=actor_id,
            connector_id=uuid.UUID(str(connector_id)) if connector_id else None,
        )


def resolve_operation_connection(
    session: Session,
    *,
    operation_type: OntologyOperationTypeDefinition,
    actor_id: uuid.UUID | None,
    connector_id: uuid.UUID | None,
    background: bool,
) -> dict | None:
    requirement = operation_connection_requirement(operation_type, background=background)
    if requirement is None:
        if connector_id is not None:
            raise OperationValidationError("This action does not use a service connection.")
        return None
    config = dict(operation_type.adapter_config or {})
    if connector_id is None and config.get("connector_id"):
        connector_id = uuid.UUID(str(config["connector_id"]))
    if connector_id is None:
        from fastapi import HTTPException
        from sqlmodel import select

        from backend.core.connectors.security.accounts import load_connector_credentials
        from backend.models.connectors.configs import ConnectorConfig

        available: dict[uuid.UUID, uuid.UUID] = {}
        for candidate in session.exec(
            select(ConnectorConfig).where(
                ConnectorConfig.project_id == operation_type.project_id,
                ConnectorConfig.tenant_id == operation_type.tenant_id,
                ConnectorConfig.connector_type == requirement.connector_type,
                ConnectorConfig.status == "active",
            )
        ).all():
            try:
                for action in requirement.actions:
                    load_connector_credentials(
                        session, candidate, actor_id=actor_id, action=action, background=background
                    )
            except HTTPException:
                continue
            available.setdefault(candidate.account_id or candidate.id, candidate.id)
            if len(available) > 1:
                break
        if len(available) == 1:
            connector_id = next(iter(available.values()))
    connector = require_step_connection(
        session,
        requirement=requirement,
        project_id=operation_type.project_id,
        tenant_id=operation_type.tenant_id,
        actor_id=actor_id,
        connector_id=connector_id,
    )
    return {**config, "connector_id": str(connector.id), "connection_name": connector.display_name}
