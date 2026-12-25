"""Resolve governed operation hosts onto visible geographic anchors."""

from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy import text
from sqlmodel import Session, col, select

from backend.models.knowledge.entities import Entity
from backend.models.knowledge.entity_type_definitions import EntityTypeDefinition
from backend.models.knowledge.ontology_operations import OntologyOperationTypeDefinition
from backend.models.projects.projects import Project
from backend.modules.assets.types import AssetKind
from backend.modules.ontology.operations.hidden_target_fields import hidden_target_fields
from backend.modules.ontology.operations.object_state import initial_state_for_type
from backend.modules.ontology.operations.query_filters import tenant_filter
from backend.modules.ontology.operations.run_queries import operation_runs_on
from backend.modules.ontology.operations.state_scope import object_state_scope_sql
from backend.modules.permissions.data_access.record_admission import hidden_ids


def anchored_action_targets(
    session: Session,
    *,
    project: Project,
    visible_ids: set[uuid.UUID],
    state_params: dict[str, Any],
    caller_capabilities: frozenset[str],
) -> dict[str, str]:
    """Map visible anchors to the hidden records whose actions they stand in for."""

    if not {"operation.type.read", "operation.run.read"}.issubset(caller_capabilities):
        return {}

    operation_stmt = select(OntologyOperationTypeDefinition).where(
        OntologyOperationTypeDefinition.project_id == project.id,
        OntologyOperationTypeDefinition.status == "active",
    )
    operation_stmt = tenant_filter(
        operation_stmt,
        OntologyOperationTypeDefinition,
        project.tenant_id,
    )
    anchored_operations: dict[
        uuid.UUID,
        list[tuple[uuid.UUID, OntologyOperationTypeDefinition]],
    ] = {}
    for operation in session.exec(operation_stmt).all():
        config = operation.adapter_config or {}
        try:
            anchor_id = uuid.UUID(str(config.get("map_anchor_entity_id")))
            host_id = uuid.UUID(str(config.get("plan_entity_id")))
        except (TypeError, ValueError, AttributeError):
            continue
        if anchor_id in visible_ids:
            anchored_operations.setdefault(anchor_id, []).append((host_id, operation))
    if not anchored_operations:
        return {}

    candidate_host_ids = {
        host_id for candidates in anchored_operations.values() for host_id, _operation in candidates
    }
    hosts_stmt = select(Entity).where(
        col(Entity.id).in_(candidate_host_ids),
        Entity.project_id == project.id,
        col(Entity.archived_at).is_(None),
    )
    hosts_stmt = tenant_filter(hosts_stmt, Entity, project.tenant_id)
    scoped_hosts = {host.id: host for host in session.exec(hosts_stmt).all()}
    denied_hosts = hidden_ids(session, project.id, AssetKind.ENTITY, scoped_hosts)
    hosts = {host_id: host for host_id, host in scoped_hosts.items() if host_id not in denied_hosts}
    host_types = {host.entity_type for host in hosts.values()}
    definitions_stmt = select(EntityTypeDefinition).where(
        EntityTypeDefinition.project_id == project.id,
        col(EntityTypeDefinition.name).in_(host_types or {""}),
    )
    definitions_stmt = tenant_filter(
        definitions_stmt,
        EntityTypeDefinition,
        project.tenant_id,
    )
    definitions = {
        definition.name: definition for definition in session.exec(definitions_stmt).all()
    }
    host_states = {
        row["entity_id"]: row
        for row in session.execute(
            text(_state_rows_sql()),
            {**state_params, "entity_ids": list(hosts)},
        ).mappings()
    }

    hidden_fields = hidden_target_fields(session, hosts)
    targets: dict[str, str] = {}
    for anchor_id, candidates in anchored_operations.items():
        for host_id, operation in candidates:
            host = hosts.get(host_id)
            if host is None or operation.target_entity_type != host.entity_type:
                continue
            definition = definitions.get(host.entity_type)
            if definition is None:
                continue
            state_row = host_states.get(host_id)
            current_state = (
                state_row["state"]
                if state_row is not None and state_row["state"]
                else initial_state_for_type(definition)
            )
            if operation_runs_on(
                operation, definition, current_state, hidden_fields.get(host_id, set())
            ):
                targets[str(anchor_id)] = str(host_id)
                break
    return targets


def _state_rows_sql() -> str:
    return f"""
        SELECT state.entity_id AS entity_id,
               state.state AS state
          FROM ontology_object_states state
          JOIN entities entity ON entity.id = state.entity_id
         WHERE {object_state_scope_sql("state")}
           AND state.entity_id = ANY(:entity_ids)
           AND entity.project_id = :project_id
           AND entity.archived_at IS NULL
    """
