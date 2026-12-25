"""Managed-pipeline runtime for ontology operation graph nodes."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Optional

from sqlalchemy import cast, func, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlmodel import Session, col, select

import backend.modules.managed_pipelines.graph.execution as _execution_graph
import backend.modules.managed_pipelines.runs.state as _run_state
from backend.core.auth.api_key_origin import current_api_key_origin
from backend.core.ontology.branch_scope import branch_scope_clause
from backend.core.security.sql_safety import escape_ilike
from backend.models.knowledge.entities import Entity
from backend.models.pipelines.runs import ManagedPipelineRun, ManagedPipelineRunNode
from backend.models.projects.projects import Project
from backend.modules.assets.types import AssetKind
from backend.modules.managed_pipelines.actor_access import actor_reader as _actor_reader
from backend.modules.managed_pipelines.node_roles import (
    ONTOLOGY_ENTITIES_ROLE,
    ONTOLOGY_OPERATION_RUNS_ROLE,
)
from backend.modules.managed_pipelines.ontology_operation_helpers import (
    _bounded_int,
    _entity_rows,
    _target_rows,  # noqa: F401 - re-exported for backward-compatible imports
)
from backend.modules.managed_pipelines.ontology_query_filters import (
    ONTOLOGY_QUERY_DEFAULT_LIMIT,
    ONTOLOGY_QUERY_MAX_LIMIT,
    inherited_object_states,
    linked_to_clause,
    object_state_clause,
    parse_linked_to,
    parse_object_state,
    parse_query_property_filter_groups,
    property_filter_group_clauses,
    query_limit_exceeded_error,
)
from backend.modules.managed_pipelines.service import ManagedPipelineValidationError
from backend.modules.managed_pipelines.typed_io import PRIMITIVE_ASSET_BUNDLE
from backend.modules.ontology.property_filters import PROJECT_ENTITY_IDS_SQL
from backend.modules.permissions.data_access.operation_gate import operation_admitted_sql

__all__ = [
    "dispatch_ontology_operation_node",
    "_dispatch_query",
    "_target_rows",
]


def dispatch_ontology_operation_node(
    session: Session,
    *,
    project: Project,
    definition_node: _execution_graph.ExecutionNode,
    run_node: ManagedPipelineRunNode,
    run_nodes: dict[str, ManagedPipelineRunNode],
    actor_id: Optional[uuid.UUID],
    now: datetime,
    downstream_pending_in_scope: bool = False,
) -> None:
    if definition_node.node_type == "ontology_query":
        _dispatch_query(session, project, definition_node, run_node, actor_id, now)
        return
    raise ManagedPipelineValidationError(
        f"node type {definition_node.node_type!r} is not an ontology operation node"
    )


def _dispatch_query(
    session: Session,
    project: Project,
    definition_node: _execution_graph.ExecutionNode,
    run_node: ManagedPipelineRunNode,
    actor_id: Optional[uuid.UUID],
    now: datetime,
) -> None:
    config = definition_node.config
    limit = _bounded_int(
        config.get("limit"),
        default=ONTOLOGY_QUERY_DEFAULT_LIMIT,
        minimum=1,
        maximum=ONTOLOGY_QUERY_MAX_LIMIT,
    )
    # An export artifact outlives the run that made it and is readable by anyone who
    # can reach the file, so it carries only what the run's initiating actor may
    # export. A run with no actor has no principal for row-level security to
    # evaluate, and the privileged worker connection would publish everything to a
    # downloadable file; the node fails visibly instead of exporting either.
    if actor_id is None:
        raise ManagedPipelineValidationError(
            "an ontology query export needs a run actor; start the run as a person "
            "who may export the records"
        )
    from backend.modules.managed_pipelines.ontology_query_snapshot import query_sources
    from backend.modules.managed_pipelines.runtime.snapshot_access import capture_snapshot

    with _actor_reader(session, project, actor_id) as reader:
        reader.execute(
            text("SELECT pg_advisory_xact_lock(hashtextextended(:p,1963))"),
            {"p": str(project.id)},
        )
        record_kind = config.get("record_kind", "objects")
        if record_kind == "actions":
            from backend.modules.managed_pipelines.ontology_action_source import action_rows

            run = reader.get(ManagedPipelineRun, run_node.run_id)
            if run is None or run.project_id != project.id:
                raise ManagedPipelineValidationError("Pipeline run is unavailable")
            rows, sources, read_tuples, export_tuples = action_rows(
                reader,
                project,
                actor_id,
                config,
                limit=limit,
                origin_keys=run.origin_api_key_ids or (),
            )
            sources.append(
                {
                    "asset_kind": "workflow_automation",
                    "asset_id": str(run_node.definition_id),
                    "action_history": True,
                    "origin_api_keys": sorted(
                        {*map(str, run.origin_api_key_ids or ()), *current_api_key_origin()}
                    ),
                }
            )
            role = ONTOLOGY_OPERATION_RUNS_ROLE
        elif record_kind == "objects":
            rows = _query_rows(reader, project, config, limit=limit)
            sources = query_sources(reader, project, config, rows)
            read_tuples, export_tuples = [], []
            role = ONTOLOGY_ENTITIES_ROLE
        else:
            raise ManagedPipelineValidationError("Unknown ontology record kind")
        asset = capture_snapshot(
            reader,
            project,
            run_node,
            {
                "asset_kind": PRIMITIVE_ASSET_BUNDLE,
                "role": role,
                "rows": rows,
                "row_count": len(rows),
            },
            actor_id=actor_id,
            sources=sources,
            parents=[],
            table_read_tuples=read_tuples,
            table_export_tuples=export_tuples,
        )
        if reader is not session:
            # The immutable receipt may precede publication; no saved values are
            # reachable until the outer node transaction publishes its manifest.
            reader.commit()
    _run_state.mark_node_running(run_node, now)
    _run_state.mark_node_succeeded(
        run_node,
        now=now,
        counts={"actions" if record_kind == "actions" else "entities": len(rows)},
        output_assets=[asset],
    )
    session.add(run_node)


def _query_rows(session: Session, project: Project, config: dict, *, limit: int) -> list[dict]:
    """The export rows, selected after the export gate; more than ``limit`` matches fail."""

    stmt = select(Entity).where(Entity.project_id == project.id)
    if project.tenant_id is None:
        stmt = stmt.where(col(Entity.tenant_id).is_(None))
    else:
        stmt = stmt.where(Entity.tenant_id == project.tenant_id)
    # Queries see Main plus the currently selected branch overlay.
    stmt = stmt.where(branch_scope_clause(Entity))
    stmt = stmt.where(col(Entity.archived_at).is_(None))
    # Records the actor may read but not export never occupy a LIMIT slot.
    export_gate, export_params = operation_admitted_sql(
        kind=AssetKind.ENTITY,
        id_sql="entities.id",
        candidate_ids_sql=PROJECT_ENTITY_IDS_SQL.replace(":project_id", ":export_project"),
        operation="export",
        prefix="export_gate",
        project_param="export_project",
    )
    if export_params:
        stmt = stmt.where(text(export_gate).bindparams(**export_params, export_project=project.id))
    # Multi-select first (entity_types), single kept for saved configs.
    raw_types = config.get("entity_types")
    entity_types = [
        str(item).strip()
        for item in (raw_types if isinstance(raw_types, list) else [])
        if str(item).strip()
    ]
    entity_type = str(config.get("entity_type") or "").strip()
    if entity_types:
        stmt = stmt.where(col(Entity.entity_type).in_(entity_types))
    elif entity_type:
        stmt = stmt.where(Entity.entity_type == entity_type)
    name_query = str(config.get("name_query") or "").strip()
    if name_query:
        safe_query = escape_ilike(name_query)
        stmt = stmt.where(Entity.canonical_name.ilike(f"%{safe_query}%"))  # type: ignore[attr-defined]
    identity_filter = config.get("identity_filter")
    if isinstance(identity_filter, dict):
        identity_field = str(identity_filter.get("field") or "").strip()
        identity_value = str(identity_filter.get("value") or "").strip()
        if identity_field and identity_value:
            stmt = stmt.where(
                cast(func.lodge_readable_properties("entity", Entity.id, Entity.properties), JSONB)[
                    "_tabular"
                ]["identity"][identity_field].astext
                == identity_value
            )
    filter_groups = parse_query_property_filter_groups(config.get("property_filters"))
    for clause in property_filter_group_clauses(
        session,
        filter_groups,
        project_id=project.id,
        tenant_id=project.tenant_id,
    ):
        stmt = stmt.where(clause)
    object_state = parse_object_state(config.get("object_state"))
    linked_to = parse_linked_to(config.get("linked_to"))
    # State filters read stored rows; a survivor's inherited state is handed in.
    inherited_states = (
        inherited_object_states(session, project_id=project.id, tenant_id=project.tenant_id)
        if object_state is not None
        or (linked_to is not None and linked_to.target_object_state is not None)
        else None
    )
    if object_state is not None:
        stmt = stmt.where(
            object_state_clause(
                object_state,
                project_id=project.id,
                tenant_id=project.tenant_id,
                inherited_states=inherited_states,
            )
        )
    if linked_to is not None:
        stmt = stmt.where(
            linked_to_clause(
                linked_to,
                project_id=project.id,
                tenant_id=project.tenant_id,
                inherited_states=inherited_states,
            )
        )
    # One row past the limit proves the match set is larger than the step may
    # carry; the step fails rather than publishing a silently truncated result.
    entities = list(session.exec(stmt.limit(limit + 1)).all())
    if len(entities) > limit:
        raise query_limit_exceeded_error(
            "records", limit, "the entity types, name, or property filters"
        )
    include_operations = bool(config.get("include_operations", True))
    return _entity_rows(session, project.id, entities, include_operations=include_operations)
