"""Whether an entity's computed property values are stale, and why.

Read lazily, per entity: the latest operation- or pipeline-written provenance
row of each property, the inputs its run recorded, and the current version of
each input in the reader's checkout. Cost is bounded by the inputs of the runs
behind one entity's values; nothing scans the project.

A value is reported only while it is still the value in force: once a person
or another writer replaces it, it is no longer computed and cannot be stale.
"""

from __future__ import annotations

import uuid
from collections.abc import Callable, Collection, Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from sqlalchemy import cast, func, literal
from sqlalchemy.dialects.postgresql import JSON
from sqlmodel import Session, col, or_, select

from backend.core.ontology.branch_scope import branch_scope_clause, current_project_branch_id
from backend.core.ontology.branch_visibility import owned_by_clause, owner_of_label
from backend.core.utils.datetime import to_aware_utc
from backend.models.knowledge.computed_value_inputs import ComputedValueInput
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.ontology_operations import (
    OntologyOperationRun,
    OntologyOperationTypeDefinition,
)
from backend.models.knowledge.ontology_property_provenance import OntologyPropertyProvenance
from backend.models.pipelines.runs import ManagedPipelineRun
from backend.models.project_branch_changes import ProjectBranchChange
from backend.modules.assets import AssetKind
from backend.modules.ontology.computed_values.inputs import fingerprint_property
from backend.modules.ontology.entity_survivors import survivor_ids

COMPUTED_SOURCE_KINDS = (AssetKind.ONTOLOGY_OPERATION.value, AssetKind.WORKFLOW_AUTOMATION.value)

CHANGE_PROPERTIES = "properties_changed"
CHANGE_VALID_TIME = "valid_time_changed"
CHANGE_UNAVAILABLE = "unavailable"

_PROVENANCE_TABLE = "ontology_property_provenance"


@dataclass(frozen=True)
class InputEntity:
    """The fields of an input entity a staleness check compares and reports.

    ``properties`` holds only the properties some run recorded a fingerprint
    for. A run can read thousands of entities, and their full rows (geometry,
    large arrays) do not need to leave the database to be compared.
    """

    id: uuid.UUID
    project_id: uuid.UUID
    properties: dict[str, Any]
    valid_from: datetime | None
    valid_to: datetime | None
    archived_at: datetime | None
    canonical_name: str | None
    entity_type: str | None
    updated_at: datetime | None


@dataclass(frozen=True)
class _Producer:
    kind: str  # "operation_run" | "pipeline_run"
    run_id: uuid.UUID
    node_key: str | None = None


def computed_value_status(
    session: Session,
    *,
    entity: Entity,
    entity_ids: Sequence[uuid.UUID],
    property_names: Collection[str] | None = None,
    input_denials: Callable[[list[InputEntity]], Mapping[uuid.UUID, Collection[str]]] | None = None,
) -> list[dict[str, Any]]:
    """One status per computed property of ``entity``, ordered by property name.

    ``entity_ids`` are the physical rows that answer for the entity (its
    component ids), exactly as the property provenance read takes them.
    ``input_denials(entities) -> {id: names}`` names what the caller may not
    read of each visible input: a property name hides that property (its
    change is counted, not named); the empty name hides the whole input.
    """

    latest = _latest_computed_rows(session, entity, entity_ids, property_names)
    current = dict(entity.properties or {})
    rows = [
        row
        for row in latest
        if fingerprint_property(current, row.property_name) == row.value_fingerprint
    ]
    if not rows:
        return []
    producers = {row.id: _producer(row) for row in rows}
    inputs = _inputs_by_producer(session, entity.tenant_id, set(producers.values()))
    logical_ids = {item.entity_id for items in inputs.values() for item in items}
    compared = {
        name
        for items in inputs.values()
        for item in items
        for name in item.property_fingerprints or {}
    }
    answering = answering_inputs(session, logical_ids, compared)
    visible = [current for _, current in answering.values()]
    hidden = input_denials(visible) if input_denials is not None and visible else {}
    rerun = _rerun_descriptors(session, set(producers.values()))
    statuses = []
    for row in rows:
        producer = producers[row.id]
        recorded = inputs.get(producer, [])
        changed = [
            change
            for item in recorded
            if (change := _input_change(item, answering.get(item.entity_id), hidden)) is not None
        ]
        statuses.append(
            {
                "property_name": row.property_name,
                "computed_at": _iso(row.created_at),
                "producer": {
                    "kind": producer.kind,
                    "run_id": str(producer.run_id),
                    "node_key": producer.node_key,
                    "source_kind": row.source_kind,
                    "source_id": str(row.source_id),
                },
                "inputs_recorded": bool(recorded),
                "input_count": len(recorded),
                "stale": bool(changed),
                "changed_inputs": changed,
                "rerun": rerun.get(producer),
            }
        )
    return statuses


def answering_inputs(
    session: Session, logical_ids: Iterable[uuid.UUID], property_names: Collection[str]
) -> dict[uuid.UUID, tuple[uuid.UUID, InputEntity]]:
    """Recorded input id -> (logical id, visible row) of the entity answering for it now.

    A merge leaves the merged-away row in place and maps it to its survivor,
    so edits after the merge land on the survivor. Comparing a run's
    fingerprints with the survivor keeps a value read from a since-merged
    input honest. Each input resolves in its own project's active revision.
    An input that is gone, or whose survivor is not visible, is absent. Each
    row carries only ``property_names`` of its properties.
    """

    recorded = _visible_entities(session, logical_ids, property_names)
    by_project: dict[uuid.UUID, list[uuid.UUID]] = {}
    for logical_id, row in recorded.items():
        by_project.setdefault(row.project_id, []).append(logical_id)
    survivor: dict[uuid.UUID, uuid.UUID] = {}
    for project_id, ids in by_project.items():
        survivor.update(survivor_ids(session, project_id=project_id, entity_ids=ids))
    rows = dict(recorded)
    rows.update(_visible_entities(session, set(survivor.values()) - rows.keys(), property_names))
    return {
        logical_id: (answer, rows[answer])
        for logical_id, answer in survivor.items()
        if answer in rows
    }


def _input_columns(property_names: Collection[str]) -> tuple[Any, ...]:
    """The :class:`InputEntity` columns, the properties narrowed in the database."""

    entry = func.json_each(col(Entity.properties)).table_valued("key", "value").alias("entry")
    recorded = (
        select(func.json_object_agg(entry.c.key, entry.c.value))
        .select_from(entry)
        .where(entry.c.key.in_(sorted(property_names)))
        .correlate(Entity)
        .scalar_subquery()
    )
    named = func.coalesce(recorded, cast(literal("{}"), JSON)).label("properties")
    return (
        col(Entity.id),
        col(Entity.project_id),
        named,
        col(Entity.valid_from),
        col(Entity.valid_to),
        col(Entity.archived_at),
        col(Entity.canonical_name),
        col(Entity.entity_type),
        col(Entity.updated_at),
    )


def _input_entity(row: Any) -> InputEntity:
    return InputEntity(**{**row._mapping, "properties": dict(row.properties or {})})


def _visible_entities(
    session: Session, logical_ids: Iterable[uuid.UUID], property_names: Collection[str]
) -> dict[uuid.UUID, InputEntity]:
    """Logical id -> the version of that entity the current checkout sees.

    On Main that is the Main row. On a branch it is the branch's working copy
    when one exists, else the inherited Main row.
    """

    ids = set(logical_ids)
    if not ids:
        return {}
    found: dict[uuid.UUID, InputEntity] = {}
    columns = _input_columns(property_names)
    branch_id = current_project_branch_id()
    if branch_id is not None:
        copies = dict(
            session.exec(
                select(ProjectBranchChange.resource_id, ProjectBranchChange.logical_resource_id)
                .where(ProjectBranchChange.branch_id == branch_id)
                .where(ProjectBranchChange.resource_kind == "entity")
                .where(col(ProjectBranchChange.logical_resource_id).in_(ids))
                .where(
                    col(ProjectBranchChange.resource_id)
                    != col(ProjectBranchChange.logical_resource_id)
                )
                .execution_options(include_all_project_branches=True)
            ).all()
        )
        if copies:
            for row in session.exec(
                select(*columns)
                .where(col(Entity.id).in_(list(copies)))
                .where(
                    owned_by_clause(
                        Entity, owner_of_label(branch_id, table="entities", session=session)
                    )
                )
                .execution_options(include_all_project_branches=True)
            ).all():
                entity = _input_entity(row)
                found[copies[entity.id]] = entity
    # Main (or inherited) rows only for inputs the branch has not copied.
    remaining = ids - found.keys()
    if remaining:
        for row in session.exec(
            select(*columns)
            .where(col(Entity.id).in_(remaining))
            .where(branch_scope_clause(Entity))
            .execution_options(include_all_project_branches=True)
        ).all():
            entity = _input_entity(row)
            found[entity.id] = entity
    return found


def _latest_computed_rows(
    session: Session,
    entity: Entity,
    entity_ids: Sequence[uuid.UUID],
    property_names: Collection[str] | None,
) -> list[OntologyPropertyProvenance]:
    statement = (
        select(OntologyPropertyProvenance)
        .where(
            col(OntologyPropertyProvenance.entity_id).in_(list(dict.fromkeys(entity_ids))),
            col(OntologyPropertyProvenance.tenant_id).is_not_distinct_from(entity.tenant_id),
            col(OntologyPropertyProvenance.project_id) == entity.project_id,
            owned_by_clause(
                OntologyPropertyProvenance,
                owner_of_label(entity.project_branch_id, table=_PROVENANCE_TABLE, session=session),
            ),
            col(OntologyPropertyProvenance.target_kind) == "entity_property",
            col(OntologyPropertyProvenance.source_kind).in_(COMPUTED_SOURCE_KINDS),
            col(OntologyPropertyProvenance.status) == "active",
        )
        .distinct(col(OntologyPropertyProvenance.property_name))
        .order_by(
            col(OntologyPropertyProvenance.property_name),
            col(OntologyPropertyProvenance.created_at).desc(),
            col(OntologyPropertyProvenance.id).desc(),
        )
        .execution_options(include_all_project_branches=True)
    )
    if property_names is not None:
        statement = statement.where(
            col(OntologyPropertyProvenance.property_name).in_(list(property_names))
        )
    return list(session.exec(statement).all())


def _producer(row: OntologyPropertyProvenance) -> _Producer:
    if row.source_kind == AssetKind.ONTOLOGY_OPERATION.value:
        return _Producer(kind="operation_run", run_id=row.source_id)
    locator = row.source_locator or {}
    return _Producer(
        kind="pipeline_run",
        run_id=uuid.UUID(str(locator["run_id"])),
        node_key=str(locator["node_key"]),
    )


def _inputs_by_producer(
    session: Session, tenant_id: uuid.UUID | None, producers: set[_Producer]
) -> dict[_Producer, list[ComputedValueInput]]:
    operation_ids = [p.run_id for p in producers if p.kind == "operation_run"]
    pipeline_ids = [p.run_id for p in producers if p.kind == "pipeline_run"]
    clauses = []
    if operation_ids:
        clauses.append(col(ComputedValueInput.operation_run_id).in_(operation_ids))
    if pipeline_ids:
        clauses.append(col(ComputedValueInput.pipeline_run_id).in_(pipeline_ids))
    grouped: dict[_Producer, list[ComputedValueInput]] = {}
    for item in session.exec(
        select(ComputedValueInput)
        .where(or_(*clauses))
        .where(col(ComputedValueInput.tenant_id).is_not_distinct_from(tenant_id))
        # Stable order, so changed inputs are listed the same way on every read.
        .order_by(col(ComputedValueInput.entity_id))
    ).all():
        if item.operation_run_id is not None:
            producer = _Producer(kind="operation_run", run_id=item.operation_run_id)
        elif item.pipeline_run_id is not None:
            producer = _Producer(
                kind="pipeline_run", run_id=item.pipeline_run_id, node_key=item.node_key
            )
        else:
            continue
        if producer in producers:
            grouped.setdefault(producer, []).append(item)
    return grouped


def _input_change(
    item: ComputedValueInput,
    answer: tuple[uuid.UUID, InputEntity] | None,
    hidden: Mapping[uuid.UUID, Collection[str]],
) -> dict[str, Any] | None:
    if answer is None or answer[1].archived_at is not None:
        # Deleted, archived, or not readable by this caller: indistinguishable
        # on purpose, so the answer never reveals a record the caller cannot see.
        return dict(_UNAVAILABLE_INPUT)
    answering_id, current = answer
    properties = dict(current.properties or {})
    changed = sorted(
        name
        for name, recorded in (item.property_fingerprints or {}).items()
        if fingerprint_property(properties, name) != recorded
    )
    valid_time_moved = _instant(current.valid_from) != _instant(item.valid_from) or _instant(
        current.valid_to
    ) != _instant(item.valid_to)
    if not changed and not valid_time_moved:
        return None
    withheld = set(hidden.get(current.id, ()))
    if "" in withheld:
        # Readable rows, but the caller may not see this record as a whole:
        # the value is stale, and the input stays anonymous.
        return dict(_UNAVAILABLE_INPUT)
    return {
        "entity_id": str(answering_id),
        "entity_name": current.canonical_name,
        "entity_type": current.entity_type,
        "change": CHANGE_PROPERTIES if changed else CHANGE_VALID_TIME,
        "properties": [name for name in changed if name not in withheld],
        "restricted_property_count": sum(1 for name in changed if name in withheld),
        "changed_at": _iso(current.updated_at),
    }


#: An input the caller cannot be told about. No id, so the answer is no oracle
#: for whether a record exists.
_UNAVAILABLE_INPUT: dict[str, Any] = {
    "entity_id": None,
    "entity_name": None,
    "entity_type": None,
    "change": CHANGE_UNAVAILABLE,
    "properties": [],
    "restricted_property_count": 0,
    "changed_at": None,
}


def _rerun_descriptors(session: Session, producers: set[_Producer]) -> dict[_Producer, dict]:
    """How to produce each value again, through the same governed entry points."""

    descriptors: dict[_Producer, dict] = {}
    operation_ids = [p.run_id for p in producers if p.kind == "operation_run"]
    if operation_ids:
        for (
            run_id,
            target_entity_id,
            parameters,
            type_id,
            type_name,
            type_label,
            adapter_config,
        ) in session.exec(
            select(  # type: ignore[call-overload]
                OntologyOperationRun.id,
                OntologyOperationRun.target_entity_id,
                OntologyOperationRun.parameters,
                OntologyOperationTypeDefinition.id,
                OntologyOperationTypeDefinition.name,
                OntologyOperationTypeDefinition.display_name,
                OntologyOperationTypeDefinition.adapter_config,
            )
            .join(
                OntologyOperationTypeDefinition,
                col(OntologyOperationTypeDefinition.id)
                == col(OntologyOperationRun.operation_type_id),
            )
            .where(col(OntologyOperationRun.id).in_(operation_ids))
            .execution_options(include_all_project_branches=True)
        ).all():
            computed = set((adapter_config or {}).get("output_parameters") or ())
            descriptors[_Producer(kind="operation_run", run_id=run_id)] = {
                "kind": "operation_run",
                "operation_type_id": str(type_id),
                "operation_type_name": type_name,
                "operation_type_label": type_label,
                "target_entity_id": str(target_entity_id),
                # The caller's parameters; function-computed ones are produced again.
                "parameters": {
                    key: value for key, value in (parameters or {}).items() if key not in computed
                },
            }
    pipeline_ids = [p.run_id for p in producers if p.kind == "pipeline_run"]
    if pipeline_ids:
        definitions = dict(
            session.exec(
                select(ManagedPipelineRun.id, ManagedPipelineRun.definition_id)
                .where(col(ManagedPipelineRun.id).in_(pipeline_ids))
                .execution_options(include_all_project_branches=True)
            ).all()
        )
        for producer in producers:
            definition_id = definitions.get(producer.run_id)
            if producer.kind == "pipeline_run" and definition_id is not None:
                descriptors[producer] = {
                    "kind": "pipeline_run",
                    "definition_id": str(definition_id),
                    "node_key": producer.node_key,
                }
    return descriptors


def _instant(value: datetime | None) -> datetime | None:
    return to_aware_utc(value) if value is not None else None


def _iso(value: datetime | None) -> str | None:
    return to_aware_utc(value).isoformat() if value is not None else None


__all__ = ["InputEntity", "answering_inputs", "computed_value_status"]
