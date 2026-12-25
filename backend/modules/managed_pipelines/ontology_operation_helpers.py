"""Shared row/id helpers used across the ontology-operation node dispatchers."""

from __future__ import annotations

import uuid
from typing import Any

from sqlmodel import Session, col, select

import backend.modules.managed_pipelines.graph.execution as _execution_graph
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.ontology_operations import (
    OntologyOperationRun,
    OntologyOperationTypeDefinition,
)
from backend.models.pipelines.runs import ManagedPipelineRunNode
from backend.models.projects.projects import Project
from backend.modules.managed_pipelines.node_roles import (
    OPERATION_RUN_ROLES,
    propose_input_role,
)
from backend.modules.managed_pipelines.service import ManagedPipelineValidationError
from backend.modules.managed_pipelines.upstream_rows import upstream_output_rows
from backend.modules.ontology.operations import available_operation_types_for_entity
from backend.modules.ontology.operations.object_state import current_state_for_entity
from backend.modules.ontology.record_rendering import render_entities


def _entity_rows(
    session: Session,
    project_id: uuid.UUID,
    entities: list[Entity],
    *,
    include_operations: bool,
) -> list[dict[str, Any]]:
    """Output rows for an export, rendered for the ``export`` operation.

    A run output downloads as CSV/JSON/XLSX, materializes into a DataTable and
    reaches agent prompts, so it carries only what its reader may export.
    ``entities`` were read on the run actor's governed connection, so row-level
    security already withheld unreadable records and protected values;
    rendering rejoins the protected values the actor may read, then removes
    records the actor may not export (absent, not blanked: an empty row still
    tells the reader a record exists) and the fields the actor may not export.
    One batched probe for the whole export.
    """
    rendered = render_entities(session, project_id, entities, operation="export")
    by_id = {entity.id: entity for entity in entities}
    rows: list[dict[str, Any]] = []
    for item in rendered:
        entity = by_id[uuid.UUID(str(item["id"]))]
        row: dict[str, Any] = {
            "entity_id": str(entity.id),
            "entity_type": item.get("entity_type"),
            "canonical_name": item.get("canonical_name"),
            "properties": item.get("properties") or {},
        }
        if include_operations:
            row["available_operations"] = [
                {
                    "id": str(operation_type.id),
                    "name": operation_type.name,
                    "display_name": operation_type.display_name,
                    "parameter_schema": operation_type.parameter_schema,
                    "approval_policy": operation_type.approval_policy,
                }
                for operation_type in available_operation_types_for_entity(session, entity=entity)
            ]
        rows.append(row)
    return rows


def _run_rows(session: Session, runs: list[OntologyOperationRun]) -> list[dict[str, Any]]:
    """Output rows for a batch of operation runs.

    Carries display fields (operation/entity names, from/to states)
    alongside the ids so run outputs, downloads, and downstream consumers
    are self-describing without a second lookup. Types and entities are
    fetched with two batched ``IN`` queries (the same pattern as
    ``_run_reads_with_context`` in api/ontology/operations_context.py).
    """
    type_ids = {run.operation_type_id for run in runs}
    entity_ids = {run.target_entity_id for run in runs}
    types_by_id: dict[uuid.UUID, OntologyOperationTypeDefinition] = (
        {
            row.id: row
            for row in session.exec(
                select(OntologyOperationTypeDefinition).where(
                    col(OntologyOperationTypeDefinition.id).in_(type_ids)
                )
            ).all()
        }
        if type_ids
        else {}
    )
    entities_by_id: dict[uuid.UUID, Entity] = (
        {
            row.id: row
            for row in session.exec(select(Entity).where(col(Entity.id).in_(entity_ids))).all()
        }
        if entity_ids
        else {}
    )
    rows: list[dict[str, Any]] = []
    for run in runs:
        operation_type = types_by_id.get(run.operation_type_id)
        entity = entities_by_id.get(run.target_entity_id)
        # The policy decision snapshots the state the run was evaluated
        # at, which stays correct after execution transitions the
        # entity; the live state is only a fallback for runs proposed
        # before policy evaluation recorded it.
        evaluated_state = (run.policy_decision or {}).get("object_state")
        from_state = evaluated_state or (
            current_state_for_entity(session, entity) if entity else None
        )
        rows.append(
            {
                "operation_run_id": str(run.id),
                "operation_type_id": str(run.operation_type_id),
                "operation_name": operation_type.name if operation_type else None,
                "operation_display_name": (
                    (operation_type.display_name or operation_type.name) if operation_type else None
                ),
                "target_entity_id": str(run.target_entity_id),
                "target_entity_name": entity.canonical_name if entity else None,
                "target_entity_type": entity.entity_type if entity else None,
                "from_state": from_state,
                "to_state": operation_type.resulting_state if operation_type else None,
                "status": run.status,
                "parameters": run.parameters,
                "policy_decision": run.policy_decision,
                "result": run.result,
                "error": run.error,
                "source_refs": run.source_refs,
            }
        )
    return rows


def _wanted_role(config: dict[str, Any]) -> str:
    """The upstream output role a propose node consumes (shared by the
    row filter, the zero-row skip diagnostic, and the test-mock role check
    so the three cannot drift). Defined in ``node_roles``."""

    return propose_input_role(config)


def _target_rows(
    session: Session,
    project: Project,
    definition_node: _execution_graph.ExecutionNode,
    run_nodes: dict[str, ManagedPipelineRunNode],
) -> list[dict[str, Any]]:
    return upstream_output_rows(
        session,
        project_id=project.id,
        tenant_id=project.tenant_id,
        definition_node=definition_node,
        run_nodes=run_nodes,
        roles={_wanted_role(definition_node.config)},
    )


def _operation_run_ids(
    session: Session,
    project: Project,
    definition_node: _execution_graph.ExecutionNode,
    run_nodes: dict[str, ManagedPipelineRunNode],
) -> list[uuid.UUID]:
    rows = upstream_output_rows(
        session,
        project_id=project.id,
        tenant_id=project.tenant_id,
        definition_node=definition_node,
        run_nodes=run_nodes,
        roles=set(OPERATION_RUN_ROLES),
    )
    ids: list[uuid.UUID] = []
    seen: set[uuid.UUID] = set()
    for row in rows:
        try:
            run_id = _coerce_uuid(row.get("operation_run_id"), "operation_run_id")
        except ManagedPipelineValidationError:
            continue
        if run_id not in seen:
            seen.add(run_id)
            ids.append(run_id)
    return ids


def _operation_type(
    session: Session,
    project: Project,
    raw_id: Any,
) -> OntologyOperationTypeDefinition:
    operation_type_id = _coerce_uuid(raw_id, "operation_type_id")
    operation_type = session.get(OntologyOperationTypeDefinition, operation_type_id)
    if (
        operation_type is None
        or operation_type.project_id != project.id
        or operation_type.tenant_id != project.tenant_id
        or operation_type.status != "active"
    ):
        raise ManagedPipelineValidationError("operation_type_id must reference an active type")
    return operation_type


def _coerce_uuid(value: Any, field: str) -> uuid.UUID:
    try:
        return uuid.UUID(str(value))
    except (TypeError, ValueError) as exc:
        raise ManagedPipelineValidationError(f"{field} must be a UUID") from exc


def _bounded_int(value: Any, *, default: int, minimum: int, maximum: int) -> int:
    try:
        parsed = int(value)
    except (TypeError, ValueError):
        parsed = default
    return min(max(parsed, minimum), maximum)
