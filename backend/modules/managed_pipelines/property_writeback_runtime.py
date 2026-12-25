"""Write incoming row values onto entity properties.

The one managed-pipeline step that writes back INTO the ontology. Until it
existed a pipeline could land and shape data and notify, but a derived
score (an aggregate a query, a function, or a model produced) had nowhere
to go: nothing put it on the entities a map, a table, or a card reads. This
node stores one column as one property on existing entities of one type.
It never creates entities: a row that matches nothing is reported as
``unmatched`` and left alone, because a typo in a name must not mint a
second Illinois.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from sqlalchemy.orm.attributes import flag_modified
from sqlmodel import Session

import backend.modules.managed_pipelines.graph.execution as _execution_graph
import backend.modules.managed_pipelines.runs.state as _run_state
from backend.core.ontology.branch_scope import current_project_branch_id
from backend.core.ontology.branch_visibility import is_owned_by
from backend.models.knowledge.entities import Entity
from backend.models.pipelines.runs import ManagedPipelineRunNode
from backend.models.projects.projects import Project
from backend.modules.asset_graph.assets.network_graph_projection import (
    enqueue_network_projection_recompute,
)
from backend.modules.managed_pipelines.errors import ManagedPipelineValidationError
from backend.modules.managed_pipelines.node_roles import PROPERTY_WRITEBACK_ROWS_ROLE
from backend.modules.managed_pipelines.property_writeback_lookup import (
    entities_by_key,
    entity_match_from_config,
    match_key,
)
from backend.modules.managed_pipelines.property_writeback_provenance import (
    WritebackProducer,
    record_writeback_provenance,
    writeback_producer,
)
from backend.modules.managed_pipelines.property_writeback_values import (
    cell,
    coerce_property_value,
    inferred_value_type,
    stores_same_value,
)
from backend.modules.managed_pipelines.typed_io import PRIMITIVE_ASSET_BUNDLE
from backend.modules.managed_pipelines.upstream_rows import upstream_output_rows
from backend.modules.ontology.entity_profiles.hand_edits import owned_property_names
from backend.modules.ontology.entity_profiles.ownership import apply_action_writeback
from backend.modules.ontology.operations.errors import OperationValidationError
from backend.modules.ontology.operations.object_state import ensure_branch_entity
from backend.modules.ontology.property_values.entity_bulk import (
    sync_existing_entity_property_values,
)
from backend.modules.ontology.property_values.service import (
    ensure_property_definitions,
    property_definitions_for_project,
    sync_entity_property_values,
)
from backend.modules.ontology.source_writeback.scope import (
    SourceWritebackRefused,
    note_source_edit,
    source_writeback_scope,
)

#: Columns the node adds to every row it passes downstream.
OUTCOME_COLUMN = "lodge_writeback"
ENTITY_ID_COLUMN = "lodge_entity_id"
ERROR_COLUMN = "lodge_writeback_error"

OUTCOME_WRITTEN = "written"
OUTCOME_UNCHANGED = "unchanged"
OUTCOME_UNMATCHED = "unmatched"
OUTCOME_SKIPPED = "skipped"
#: A person's hand edit stands, or a later value does: nothing was changed.
OUTCOME_NOT_APPLIED = "not_applied"
OUTCOME_ERROR = "error"
OUTCOME_AMBIGUOUS = "ambiguous"

_ERROR_SAMPLE_CAP = 10


@dataclass(frozen=True)
class PropertyWritebackSettings:
    entity_type: str
    property_name: str
    value_field: str
    match_by: str
    match_field: str
    match_property: str | None = None


@dataclass(frozen=True)
class PropertyWritebackResult:
    rows: list[dict[str, Any]]
    written: int
    unchanged: int
    unmatched: int
    ambiguous: int
    skipped: int
    not_applied: int
    row_errors: int
    entities_touched: int
    error_samples: list[dict[str, Any]]


def settings_from_config(config: dict[str, Any]) -> PropertyWritebackSettings:
    """The node's settings, or a validation error naming what is missing."""

    entity_type = str(config.get("entity_type") or "").strip()
    property_name = str(config.get("property_name") or "").strip()
    value_field = str(config.get("value_field") or "").strip()
    missing = [
        name
        for name, value in (
            ("entity_type", entity_type),
            ("property_name", property_name),
            ("value_field", value_field),
        )
        if not value
    ]
    if missing:
        raise ManagedPipelineValidationError(
            f"property_writeback needs config {', '.join(missing)}"
        )
    match = entity_match_from_config(config, step="property_writeback")
    return PropertyWritebackSettings(
        entity_type=entity_type,
        property_name=property_name,
        value_field=value_field,
        match_by=match.match_by,
        match_field=match.match_field,
        match_property=match.match_property,
    )


def dispatch_property_writeback_node(
    session: Session,
    *,
    project: Project,
    definition_node: _execution_graph.ExecutionNode,
    run_node: ManagedPipelineRunNode,
    run_nodes: dict[str, ManagedPipelineRunNode],
    ordered_nodes: list[_execution_graph.ExecutionNode],
    actor_id: uuid.UUID | None,
    now: datetime,
) -> None:
    settings = settings_from_config(definition_node.config)
    # No output-role filter: the value can come from any producer; the
    # shared reader hydrates materialized datatable outputs.
    rows = upstream_output_rows(
        session,
        project_id=run_node.project_id,
        tenant_id=run_node.tenant_id,
        definition_node=definition_node,
        run_nodes=run_nodes,
        roles=None,
    )
    # The step's inputs are read before it writes: a value it writes onto an
    # entity it also read must fingerprint the value it read, not its own.
    producer = writeback_producer(
        session,
        definition_node=definition_node,
        run_node=run_node,
        run_nodes=run_nodes,
        ordered_nodes=ordered_nodes,
        actor_id=actor_id,
    )
    _run_state.mark_node_running(run_node, now)
    session.add(run_node)
    session.flush()
    result = write_property_values(
        session,
        project=project,
        settings=settings,
        rows=rows,
        producer=producer,
    )
    if result.error_samples:
        run_node.error_samples = result.error_samples
    _run_state.mark_node_succeeded(
        run_node,
        now=now,
        counts={
            "rows": len(result.rows),
            "written": result.written,
            "unchanged": result.unchanged,
            "unmatched": result.unmatched,
            "ambiguous": result.ambiguous,
            "skipped_no_value": result.skipped,
            "not_applied": result.not_applied,
            "row_errors": result.row_errors,
            "entities_touched": result.entities_touched,
        },
        output_assets=[
            {
                "asset_kind": PRIMITIVE_ASSET_BUNDLE,
                "role": PROPERTY_WRITEBACK_ROWS_ROLE,
                "rows": result.rows,
                "row_count": len(result.rows),
            }
        ],
    )
    session.add(run_node)


def write_property_values(
    session: Session,
    *,
    project: Project,
    settings: PropertyWritebackSettings,
    rows: list[dict[str, Any]],
    producer: WritebackProducer,
) -> PropertyWritebackResult:
    """Store ``rows``' values on the entities they name.

    Runs under the ambient branch scope: entities are read through the
    branch overlay and mutated through ``ensure_branch_entity``, so on a
    branch the write lands on a working copy and Main is untouched. A value
    the entity already holds is ``unchanged``: nothing is written, no working
    copy is made, and it does not count as written. A value a person's hand
    edit keeps from the entity is ``not_applied``, here and at the source. Only entities whose value
    changed re-derive their typed rows and placement, and one projection
    recompute is queued at the end only when one did. Every written or
    confirmed value gets provenance naming ``producer``'s run and step, with
    the inputs the step read, so a re-run whose inputs changed but whose
    result did not still reports the value fresh.
    """
    node_key = producer.node_key

    keys = [match_key(cell(row, settings.match_field), settings.match_by) for row in rows]
    entities, ambiguous_keys = entities_by_key(
        session,
        project_id=project.id,
        tenant_id=project.tenant_id,
        entity_type=settings.entity_type,
        match_by=settings.match_by,
        match_property=settings.match_property,
        keys=[key for key in keys if key],
    )
    definitions = property_definitions_for_project(
        session, tenant_id=project.tenant_id, project_id=project.id
    )
    present_values = [
        value
        for value in (cell(row, settings.value_field) for row in rows)
        if value is not None and value != ""
    ]
    if settings.property_name not in definitions and present_values:
        # Defined on first use, from the values actually present. A run that
        # carries no values defines nothing: a type inferred from nothing
        # would be "string", and the next run's numbers would then be text.
        ensure_property_definitions(
            session,
            tenant_id=project.tenant_id,
            project_id=project.id,
            entries=[
                {
                    "name": settings.property_name,
                    "type": inferred_value_type(present_values),
                }
            ],
        )
        session.flush()
        definitions = property_definitions_for_project(
            session, tenant_id=project.tenant_id, project_id=project.id
        )
    definition = definitions.get(settings.property_name)

    out_rows: list[dict[str, Any]] = []
    error_samples: list[dict[str, Any]] = []
    written = unchanged = unmatched = ambiguous = skipped = 0
    not_applied = row_errors = 0
    # Matched entity id -> the row we write to (its branch copy on a branch).
    working_by_entity: dict[uuid.UUID, Entity] = {}
    # Matched entity id -> (row holding the value, the value it holds after
    # this step). The last row for an entity wins.
    provenance_values: dict[uuid.UUID, tuple[uuid.UUID, Any]] = {}
    # Rows already holding the value that this scope owns (Main's rows on
    # Main, working copies on a branch): their typed rows are checked.
    held: dict[uuid.UUID, Entity] = {}
    branch_id = current_project_branch_id()
    # A value a person or an operation owns is written through that layer:
    # set on the entity alone, the next materialization would undo it after
    # the source had already received it.
    owned = owned_property_names(session, entities.values())
    # Source-backed values are written to their source cells together when
    # the loop finishes; a value that cannot reach its source is a row error.
    with source_writeback_scope(session):
        for index, (row, key) in enumerate(zip(rows, keys, strict=True)):
            out = dict(row)
            out_rows.append(out)
            if key in ambiguous_keys:
                ambiguous += 1
                out[OUTCOME_COLUMN] = OUTCOME_AMBIGUOUS
                continue
            entity = entities.get(key) if key else None
            if entity is None:
                unmatched += 1
                out[OUTCOME_COLUMN] = OUTCOME_UNMATCHED
                continue
            raw = cell(row, settings.value_field)
            if raw is None or raw == "":
                skipped += 1
                out[OUTCOME_COLUMN] = OUTCOME_SKIPPED
                out[ENTITY_ID_COLUMN] = str(entity.id)
                continue
            assert definition is not None  # a present value defined it above
            try:
                value = coerce_property_value(raw, definition.value_type)
            except ValueError as exc:
                row_errors += 1
                out[OUTCOME_COLUMN] = OUTCOME_ERROR
                out[ENTITY_ID_COLUMN] = str(entity.id)
                out[ERROR_COLUMN] = str(exc)
                if len(error_samples) < _ERROR_SAMPLE_CAP:
                    error_samples.append(
                        _run_state.build_error_sample(
                            message=str(exc),
                            kind="ValueError",
                            where=f"node_key={node_key}",
                            row_index=index,
                        )
                    )
                continue
            holder = working_by_entity.get(entity.id, entity)
            if stores_same_value((holder.properties or {}), settings.property_name, value):
                unchanged += 1
                out[OUTCOME_COLUMN] = OUTCOME_UNCHANGED
                out[ENTITY_ID_COLUMN] = str(holder.id)
                provenance_values[entity.id] = (holder.id, value)
                if is_owned_by(holder, branch_id, session):
                    held[holder.id] = holder
                continue
            try:
                if settings.property_name in owned[entity.id]:
                    owner = working_by_entity.get(entity.id) or ensure_branch_entity(
                        session, entity
                    )
                    stored = apply_action_writeback(
                        session,
                        owner,
                        properties={settings.property_name: value},
                        authority="system",
                        actor_id=producer.actor_id,
                        operation_run_id=None,
                    )
                    if stored.not_applied:
                        not_applied += 1
                        out[OUTCOME_COLUMN] = OUTCOME_NOT_APPLIED
                        out[ENTITY_ID_COLUMN] = str(owner.id)
                        continue
                else:
                    note_source_edit(
                        session,
                        holder,
                        {settings.property_name: value},
                        temporal={},
                        actor_id=producer.actor_id,
                        operation_run_id=None,
                        request_key=f"pipeline:{producer.run_id}:{node_key}:{entity.id}",
                        background=True,
                    )
            except (SourceWritebackRefused, OperationValidationError) as exc:
                row_errors += 1
                out[OUTCOME_COLUMN] = OUTCOME_ERROR
                out[ENTITY_ID_COLUMN] = str(holder.id)
                out[ERROR_COLUMN] = str(exc)
                if len(error_samples) < _ERROR_SAMPLE_CAP:
                    error_samples.append(
                        _run_state.build_error_sample(
                            message=str(exc),
                            kind=type(exc).__name__,
                            where=f"node_key={node_key}",
                            row_index=index,
                        )
                    )
                continue
            working = working_by_entity.get(entity.id)
            if working is None:
                working = ensure_branch_entity(session, entity)
                working_by_entity[entity.id] = working
            # Reassign rather than mutate in place: SQLAlchemy tracks a JSONB
            # column by assignment, so an in-place ``dict.__setitem__`` never
            # reaches the UPDATE. Flag it too: the ORM compares JSON with ``==``,
            # which calls ``True`` equal to ``1``, and would skip a real change.
            properties = dict(working.properties or {})
            properties[settings.property_name] = value
            working.properties = properties
            flag_modified(working, "properties")
            provenance_values[entity.id] = (working.id, value)
            session.add(working)
            written += 1
            out[OUTCOME_COLUMN] = OUTCOME_WRITTEN
            out[ENTITY_ID_COLUMN] = str(working.id)
    session.flush()
    touched = {working.id: working for working in working_by_entity.values()}
    for working in touched.values():
        sync_entity_property_values(session, working, definitions_by_name=definitions)
    # The JSON already holds the value, but its typed row may be missing or
    # stale (a failed sync, a changed definition or alias). The check writes
    # only rows that differ, so a true no-op stays a no-op.
    repaired = sync_existing_entity_property_values(
        session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_ids=[holder_id for holder_id in held if holder_id not in touched],
        property_names=[settings.property_name],
    )
    record_writeback_provenance(
        session,
        project=project,
        producer=producer,
        property_name=settings.property_name,
        written=dict(provenance_values.values()),
        unchanged={holder_id for holder_id, _ in provenance_values.values()} - touched.keys(),
    )
    if touched or repaired:
        enqueue_network_projection_recompute(session, project=project, source="property_writeback")
    return PropertyWritebackResult(
        rows=out_rows,
        written=written,
        unchanged=unchanged,
        unmatched=unmatched,
        ambiguous=ambiguous,
        skipped=skipped,
        not_applied=not_applied,
        row_errors=row_errors,
        entities_touched=len(touched),
        error_samples=error_samples,
    )
