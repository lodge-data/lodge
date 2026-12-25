"""Runtime queue view for operational ontology objects."""

from __future__ import annotations

import uuid

from sqlmodel import Session, col, select

from backend.core.ontology.branch_scope import branch_scope_clause
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.entity_type_definitions import (
    STRATUM_OPERATIONAL,
    EntityTypeDefinition,
)
from backend.models.knowledge.ontology_operations import OntologyObjectState
from backend.models.projects.projects import Project
from backend.modules.assets.types import AssetKind
from backend.modules.ontology.active_revision_access import active_entity_graph_revision_id
from backend.modules.ontology.entity_survivors import foldable_members_of
from backend.modules.ontology.entity_visibility_ids import active_entity_ids_for_project
from backend.modules.ontology.operations.merged_object_state import effective_state_rows
from backend.modules.ontology.operations.object_state import (
    initial_state_for_type,
    state_display_name_for_type,
    state_pills_from_config,
)
from backend.modules.ontology.operations.protected_values import withheld_disclosure_ids
from backend.modules.ontology.operations.runtime_counts import runtime_type_counts
from backend.modules.ontology.operations.runtime_models import (
    OperationsRuntimeRead,
    RuntimeObjectRead,
    RuntimeObjectTypeRead,
    RuntimeStatePill,
)
from backend.modules.ontology.operations.runtime_queries import pending_approval_entity_ids
from backend.modules.ontology.operations.runtime_related_entities import (
    RELATED_ENTITIES_PER_OBJECT_LIMIT,
    related_entities,
)
from backend.modules.ontology.operations.runtime_run_context import operation_run_context
from backend.modules.ontology.record_rendering import render_entities
from backend.modules.permissions.data_access.record_admission import hidden_ids


def build_operations_runtime(
    session: Session,
    *,
    project: Project,
    entity_types: list[EntityTypeDefinition],
    entity_type: str | None = None,
    search_query: str | None = None,
    limit: int = 200,
    offset: int = 0,
    prioritize_pending: bool = True,
    include_type_counts: bool = True,
    include_related: bool = True,
    include_latest_run: bool = True,
) -> OperationsRuntimeRead:
    """One page of operational objects, newest first, or a pending-first view.

    ``offset`` counts the newest-first order, so only that order is pageable.
    ``prioritize_pending`` lifts records awaiting approval onto a single first
    view; the records it displaces would sit on no later page, so that view
    takes no offset and returns no ``next_offset``.
    """
    if prioritize_pending and offset != 0:
        raise ValueError("A pending-first runtime view is only the first page; pass offset=0")
    operational_types = [row for row in entity_types if row.stratum == STRATUM_OPERATIONAL]
    type_by_name = {row.name: row for row in operational_types}
    all_type_by_name = {row.name: row for row in entity_types}
    if entity_type is not None and entity_type not in type_by_name:
        return OperationsRuntimeRead(
            object_types=[_runtime_type(row) for row in operational_types],
            objects=[],
            limit=limit,
            offset=offset,
            truncated=False,
        )
    if entity_type is None and not type_by_name:
        return OperationsRuntimeRead(
            object_types=[], objects=[], limit=limit, offset=offset, truncated=False
        )

    entity_ids = active_entity_ids_for_project(
        session,
        project_id=project.id,
        tenant_id=project.tenant_id,
        entity_type=entity_type,
        entity_types=None if entity_type else sorted(type_by_name),
        search_query=search_query,
        limit=limit + 1,
        offset=offset,
        world_only=False,
        newest_first=True,
    )
    pending_entity_ids = (
        pending_approval_entity_ids(
            session,
            project=project,
            entity_type=entity_type,
            entity_types=None if entity_type else sorted(type_by_name),
            limit=limit + 1,
        )
        if prioritize_pending
        else []
    )
    # Pending ids come from the run queue, not from a governed entity read, so
    # they pass the same admission as the page before they can be listed.
    denied_pending_ids = hidden_ids(session, project.id, AssetKind.ENTITY, pending_entity_ids)
    pending_entity_ids = [
        entity_id for entity_id in pending_entity_ids if entity_id not in denied_pending_ids
    ]
    if search_query and search_query.strip():
        visible_ids = set(entity_ids)
        pending_entity_ids = [
            entity_id for entity_id in pending_entity_ids if entity_id in visible_ids
        ]
    entity_ids = list(dict.fromkeys([*pending_entity_ids, *entity_ids]))
    has_more = len(entity_ids) > limit
    entity_ids = entity_ids[:limit]

    raw_entities: list[Entity] = []
    if entity_ids:
        rows = session.exec(select(Entity).where(col(Entity.id).in_(entity_ids))).all()
        by_id = {row.id: row for row in rows}
        raw_entities = [by_id[entity_id] for entity_id in entity_ids if entity_id in by_id]

    deduped = {row.id: row for row in raw_entities}
    entities = [deduped[entity_id] for entity_id in entity_ids if entity_id in deduped]

    loaded_entity_ids = [row.id for row in entities]
    active_revision_id = active_entity_graph_revision_id(session, project_id=project.id)
    foldable_members = (
        foldable_members_of(session, canonical_ids=loaded_entity_ids)
        if active_revision_id is not None
        else {}
    )
    state_by_entity = _state_rows(
        session,
        project.id,
        project.tenant_id,
        loaded_entity_ids,
        foldable_members=foldable_members,
    )
    # An inherited state is also withheld when the member that holds it is.
    checked_withheld_ids = list(
        dict.fromkeys(
            loaded_entity_ids + [row.entity_id for row in state_by_entity.values()]
        )
    )
    withheld_states = withheld_disclosure_ids(
        session,
        project.id,
        AssetKind.ENTITY,
        checked_withheld_ids,
    )
    run_counts, latest_runs = (
        operation_run_context(
            session,
            project_id=project.id,
            tenant_id=project.tenant_id,
            entity_ids=loaded_entity_ids,
            withheld_target_ids=withheld_states,
            checked_withheld_ids=set(checked_withheld_ids),
            foldable_members=foldable_members,
        )
        if include_latest_run
        else ({}, {})
    )
    related_by_entity, related_counts = (
        related_entities(
            session,
            project_id=project.id,
            tenant_id=project.tenant_id,
            source_entity_ids=loaded_entity_ids,
            type_by_name=all_type_by_name,
            has_active_revision=active_revision_id is not None,
        )
        if include_related
        else ({}, {})
    )
    type_counts = (
        runtime_type_counts(
            session,
            project=project,
            entity_types=sorted(type_by_name),
            active_revision_id=active_revision_id,
        )
        if include_type_counts
        else {}
    )

    # One batched render for the whole runtime page: what the operate surface
    # shows in its object inspector, with protected values only when readable.
    rendered_by_id = {
        row["id"]: row
        for row in render_entities(
            session, project.id, entities, foldable_members=foldable_members
        )
    }
    object_reads: list[RuntimeObjectRead] = []
    for entity in entities:
        entity_type_row = type_by_name.get(entity.entity_type)
        if entity_type_row is None:
            continue
        state_row = state_by_entity.get(entity.id)
        state_withheld = entity.id in withheld_states or (
            state_row is not None and state_row.entity_id in withheld_states
        )
        state = (
            None
            if state_withheld
            else state_row.state
            if state_row
            else _initial_state(entity_type_row)
        )
        state_context = state_row.state_context if state_row and not state_withheld else {}
        rendered = rendered_by_id.get(entity.id)
        if rendered is None:
            continue
        counts = run_counts.get(entity.id, {"open": 0, "pending": 0})
        rendered_properties = rendered.get("properties") or {}
        object_reads.append(
            RuntimeObjectRead(
                id=entity.id,
                entity_type=entity.entity_type,
                entity_type_display_name=entity_type_row.display_name,
                canonical_name=rendered.get("canonical_name"),
                state=state,
                state_display_name=_state_display_name(entity_type_row, state)
                if state is not None
                else "Unavailable",
                state_visibility="withheld" if state_withheld else "accessible",
                state_context=state_context if isinstance(state_context, dict) else {},
                properties=rendered_properties if isinstance(rendered_properties, dict) else {},
                created_at=entity.created_at,
                updated_at=entity.updated_at,
                open_operation_count=counts["open"],
                pending_approval_count=counts["pending"],
                latest_operation=latest_runs.get(entity.id),
                related_entities=related_by_entity.get(entity.id, []),
                related_entity_count=min(
                    related_counts.get(entity.id, 0), RELATED_ENTITIES_PER_OBJECT_LIMIT
                ),
                related_entities_truncated=(
                    related_counts.get(entity.id, 0) > RELATED_ENTITIES_PER_OBJECT_LIMIT
                ),
            )
        )

    object_types = []
    for type_row in operational_types:
        item = _runtime_type(type_row)
        counts = type_counts.get(type_row.name, {"loaded": 0, "open": 0, "pending": 0})
        item.loaded_count = counts["loaded"]
        item.open_operation_count = counts["open"]
        item.pending_approval_count = counts["pending"]
        object_types.append(item)
    object_types.sort(
        key=lambda item: (
            -item.pending_approval_count,
            -item.open_operation_count,
            item.display_name.casefold(),
        )
    )

    total = None
    if include_type_counts and (not search_query or not search_query.strip()):
        total = (
            type_counts.get(entity_type, {}).get("loaded", 0)
            if entity_type is not None
            else sum(counts["loaded"] for counts in type_counts.values())
        )

    return OperationsRuntimeRead(
        object_types=object_types,
        objects=object_reads,
        limit=limit,
        offset=offset,
        has_more=has_more,
        next_offset=offset + limit if has_more and not prioritize_pending else None,
        total=total,
        truncated=has_more,
    )


def _runtime_type(row: EntityTypeDefinition) -> RuntimeObjectTypeRead:
    return RuntimeObjectTypeRead(
        name=row.name,
        display_name=row.display_name,
        icon=row.icon,
        states=_state_pills(row),
    )


def _state_pills(row: EntityTypeDefinition) -> list[RuntimeStatePill]:
    pills: list[RuntimeStatePill] = []
    for state in state_pills_from_config(row.operational_config):
        pills.append(
            RuntimeStatePill(
                name=str(state["name"]),
                display_name=str(state["display_name"]),
                color=state.get("color") if isinstance(state.get("color"), str) else None,
                terminal=bool(state.get("terminal")),
            )
        )
    return pills


def _initial_state(row: EntityTypeDefinition) -> str:
    return initial_state_for_type(row)


def _state_display_name(row: EntityTypeDefinition, state: str) -> str:
    return state_display_name_for_type(row, state)


def _state_rows(
    session: Session,
    project_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
    entity_ids: list[uuid.UUID],
    foldable_members: dict[uuid.UUID, list[uuid.UUID]] | None = None,
) -> dict[uuid.UUID, OntologyObjectState]:
    """Each entity's state row: its own, else the merged member's it inherits."""
    if not entity_ids:
        return {}
    return effective_state_rows(
        session,
        project_id=project_id,
        tenant_id=tenant_id,
        entity_ids=entity_ids,
        row_scope=lambda stmt: stmt.where(branch_scope_clause(OntologyObjectState)),
        foldable_members=foldable_members,
    )
