"""Provenance-edge recording for entities/relationships typed graph effects create."""

from __future__ import annotations

import uuid
from typing import Any

from sqlmodel import Session

from backend.models.knowledge.entities import Entity, EntityRelationship
from backend.models.knowledge.ontology_operations import OntologyOperationRun
from backend.modules.assets import AssetKind


def _record_operation_entity_lineage(
    session: Session,
    *,
    run: OntologyOperationRun,
    entity: Entity,
    effect_index: int,
) -> None:
    """Record the produces edge ONTOLOGY_OPERATION(run) -> ENTITY(created).

    Gives every operation-created entity a provenance chain back to the
    governed run (which is itself linked to the agent conversation and cited
    evidence). The upstream locator pins the effect that produced the entity;
    that locator plus the run/entity ids are stable across a re-execution, so
    ``record_edge`` dedups instead of stacking duplicate edges (see the
    idempotency contract on ``record_edge``). The edge inherits the checked-out
    branch, so Main and sibling branches never observe it before merge.
    """
    from backend.models.assets.edges import EMITTER_KIND_SYSTEM, EmitterEnvelope
    from backend.modules.lineage import record_edge

    record_edge(
        session,
        upstream_kind=AssetKind.ONTOLOGY_OPERATION,
        upstream_id=run.id,
        downstream_kind=AssetKind.ENTITY,
        downstream_id=entity.id,
        edge_type="produces",
        tenant_id=run.tenant_id,
        edge_metadata={"action": "created"},
        locator={"effect_index": effect_index},
        downstream_locator={"properties": ["canonical_name"]},
        # Governed platform action: attribute the edge to the operation run
        # and the executing actor rather than defaulting to bare system
        # provenance.
        emitter=EmitterEnvelope(
            emitter_kind=EMITTER_KIND_SYSTEM,
            user_id=run.executed_by,
            run_id=run.id,
        ),
    )


def _record_operation_relationship_lineage(
    session: Session,
    *,
    run: OntologyOperationRun,
    relationship: EntityRelationship,
    effect_index: int,
    foreign_target: bool = False,
) -> None:
    """Anchor local links on the target and foreign links on the owned relationship."""
    from backend.models.assets.edges import EMITTER_KIND_SYSTEM, EmitterEnvelope
    from backend.modules.lineage import record_edge

    record_edge(
        session,
        upstream_kind=AssetKind.ONTOLOGY_OPERATION,
        upstream_id=run.id,
        downstream_kind=AssetKind.RELATIONSHIP if foreign_target else AssetKind.ENTITY,
        downstream_id=relationship.id if foreign_target else relationship.to_entity_id,
        edge_type="produces",
        tenant_id=run.tenant_id,
        edge_metadata={"action": "created", "relationship_type": relationship.relationship_type},
        locator={"effect_index": effect_index},
        downstream_locator=None if foreign_target else {"relationship_id": str(relationship.id)},
        # Governed platform action: attribute the edge to the operation run
        # and the executing actor rather than defaulting to bare system
        # provenance.
        emitter=EmitterEnvelope(
            emitter_kind=EMITTER_KIND_SYSTEM,
            user_id=run.executed_by,
            run_id=run.id,
        ),
    )


def _record_operation_property_update_lineage(
    session: Session,
    *,
    run: OntologyOperationRun,
    entity: Entity,
    effect_index: int,
    properties: dict[str, Any],
) -> None:
    """Record the produces edge ONTOLOGY_OPERATION(run) -> ENTITY(updated).

    ``update_target_properties`` mutates an existing entity's properties in
    place rather than minting a new graph object, so it fell outside
    :func:`_record_operation_entity_lineage` and
    :func:`_record_operation_relationship_lineage` (create-only). Without
    this edge a decision package can be walked back to the run that read its
    inputs but not to the run that recorded a score or disposition onto an
    existing entity -- the exact gap that stops a curator walking score ->
    evaluation run -> decision episode.

    Mirrors :func:`_record_operation_entity_lineage`: the upstream locator
    pins the effect that made the write, so a re-execution of the same
    effect dedups to the same edge instead of stacking duplicates (see the
    idempotency contract on ``record_edge``). The downstream locator names
    the properties this write touched, so a later effect that changes a
    different property set on the same entity is recorded as a distinct edge
    rather than silently collapsing into the first one.
    """
    if not properties:
        # A no-op update (e.g. an empty rendered property map) has nothing to
        # attribute; skip rather than record a provenance edge with an empty
        # property list.
        return

    from backend.models.assets.edges import EMITTER_KIND_SYSTEM, EmitterEnvelope
    from backend.modules.lineage import record_edge

    record_edge(
        session,
        upstream_kind=AssetKind.ONTOLOGY_OPERATION,
        upstream_id=run.id,
        downstream_kind=AssetKind.ENTITY,
        downstream_id=entity.id,
        edge_type="produces",
        tenant_id=run.tenant_id,
        edge_metadata={"action": "updated"},
        locator={"effect_index": effect_index},
        downstream_locator={"properties": sorted(str(key) for key in properties)},
        # Governed platform action: attribute the edge to the operation run
        # and the executing actor rather than defaulting to bare system
        # provenance.
        emitter=EmitterEnvelope(
            emitter_kind=EMITTER_KIND_SYSTEM,
            user_id=run.executed_by,
            run_id=run.id,
        ),
    )


def _record_function_run_input_lineage(
    session: Session,
    *,
    run: OntologyOperationRun,
    snapshot: dict[str, Any],
) -> int:
    """Record consumed_by edges ENTITY -> ONTOLOGY_OPERATION(run) for a function adapter's snapshot.

    A function-backed operation run stores the exact graph it evaluated in
    ``ontology_operation_input_snapshots`` (see
    ``backend.modules.ontology.operations.input_snapshots``), but the run
    result only kept the snapshot's digest and entity/relationship ids -- it
    recorded no lineage edge back to the entities that were actually read.
    That leaves the run's inputs unreachable from the graph: an entity that
    fed a scoring decision has no trace of which runs consumed it.

    Mirrors ``backend.modules.managed_pipelines.agent_task_read_lineage``'s
    ``consumed_by`` edges from a document an agent read to the run it fed,
    just with ``ENTITY`` as the upstream kind and the snapshot's entity ids
    in place of the read ledger. Written through
    :func:`~backend.modules.lineage.bulk.record_asset_edges_bulk` rather
    than one ``record_edge`` call per entity: the snapshot is bounded (at
    most 1,000 entities, see ``MAX_INPUT_SNAPSHOT_BYTES``), but a per-row
    query would still be a thousand round trips for one run. The bulk
    helper is idempotent on the same dedup tuple used everywhere else, so
    re-running a function adapter (or a backfill over the same stored
    snapshot) is a no-op rather than a duplicate edge.

    Whole-asset edges (no locator on either side): the snapshot already
    names which entities and relationships were in scope, and the run's own
    stored snapshot is the citation-precision surface for "what exactly did
    the function read" (via ``GET /operation-runs/{id}/input-snapshot``).
    """
    from backend.modules.managed_pipelines.typed_io.common import coerce_uuid

    entity_ids: set[uuid.UUID] = set()
    for row in snapshot.get("entities") or ():
        entity_id = coerce_uuid(row.get("id")) if isinstance(row, dict) else None
        if entity_id is not None:
            entity_ids.add(entity_id)
    if not entity_ids:
        return 0

    from backend.models.assets.edges import EMITTER_KIND_SYSTEM
    from backend.modules.lineage.bulk import record_asset_edges_bulk
    from backend.modules.lineage.registry import validate_edge_type

    validate_edge_type(session, "consumed_by", tenant_id=run.tenant_id)
    values = [
        {
            "id": uuid.uuid4(),
            "tenant_id": run.tenant_id,
            "upstream_kind": AssetKind.ENTITY.value,
            "upstream_id": entity_id,
            "downstream_kind": AssetKind.ONTOLOGY_OPERATION.value,
            "downstream_id": run.id,
            "edge_type": "consumed_by",
            "edge_metadata": {"action": "read", "source": "function_graph_snapshot"},
            "locator": None,
            "downstream_locator": None,
            "emitter_kind": EMITTER_KIND_SYSTEM,
            "model_id": None,
            "conversation_id": None,
            "created_by": run.executed_by,
        }
        for entity_id in entity_ids
    ]
    table_ids = set()
    for source in snapshot.get("timeseries_sources", ()):
        table_id = coerce_uuid(source.get("datatable_id")) if isinstance(source, dict) else None
        if table_id is None:
            from backend.modules.ontology.operations.errors import OperationValidationError

            raise OperationValidationError("function temporal source evidence is unavailable")
        table_ids.add(table_id)
    values.extend(
        {
            "id": uuid.uuid4(),
            "tenant_id": run.tenant_id,
            "upstream_kind": AssetKind.DATATABLE.value,
            "upstream_id": table_id,
            "downstream_kind": AssetKind.ONTOLOGY_OPERATION.value,
            "downstream_id": run.id,
            "edge_type": "consumed_by",
            "edge_metadata": {"action": "read", "source": "function_temporal_snapshot"},
            "locator": None,
            "downstream_locator": None,
            "emitter_kind": EMITTER_KIND_SYSTEM,
            "model_id": None,
            "conversation_id": None,
            "created_by": run.executed_by,
        }
        for table_id in table_ids
    )
    savepoint = session.begin_nested()
    try:
        recorded = record_asset_edges_bulk(session, values=values)
    except Exception:
        savepoint.rollback()
        raise
    savepoint.commit()
    return recorded
