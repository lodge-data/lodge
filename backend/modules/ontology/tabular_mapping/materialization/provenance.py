"""Lineage and property provenance helpers for tabular materialization."""

from __future__ import annotations

import logging
import sys
import uuid
from dataclasses import dataclass
from typing import Any

from sqlmodel import Session

from backend.core.ontology.provenance.properties import (
    insert_property_provenance_values,
)
from backend.models.assets.edges import EmitterEnvelope
from backend.models.base import utcnow
from backend.models.knowledge.entities import Entity, EntityRelationship
from backend.models.tables.data_tables import DataTable
from backend.models.tables.tabular_ontology import (
    EntityTabularContribution,
    TabularOntologyMapping,
    TabularOntologyMaterializationRun,
)
from backend.modules.asset_locators import datatable_row_locator
from backend.modules.assets import AssetKind
from backend.modules.lineage.bulk import insert_asset_edges_bulk
from backend.modules.lineage.service import (
    EMITTER_METADATA_KEY_RUN_ID,
    EMITTER_METADATA_KEY_TOOL_NAME,
    EMITTER_METADATA_KEY_TURN_INDEX,
)
from backend.modules.ontology.projection.contract import ProjectionEnvelope
from backend.modules.ontology.tabular_mapping.common import (
    MappingValidation,
)
from backend.modules.ontology.tabular_mapping.materialization.entity_lineage import (
    write_tabular_entity_lineage_from_contributions,  # noqa: F401 — existing import surface
)
from backend.modules.ontology.tabular_mapping.materialization.input_writes import (
    materialization_input_write,
)
from backend.modules.ontology.tabular_mapping.materialization.property_provenance import (
    EntityOutputLocatorCache,
    preserialize_provenance_json,
    tabular_entity_property_provenance_values,
    tabular_relationship_property_provenance_values,
)
from backend.modules.ontology.tabular_mapping.materialization.set_based_property_provenance import (
    PropertyProvenanceWriteSummary,
)
from backend.modules.ontology.tabular_mapping.materialization.set_based_property_provenance import (
    write_tabular_property_provenance_set_based as _write_tabular_property_provenance_set_based,
)
from backend.modules.ontology.tabular_mapping.materialization.terminal_state import (
    MaterializationTerminalState,
)

logger = logging.getLogger(__name__)

PROPERTY_PROVENANCE_INSERT_BATCH_SIZE = 5000

_TABULAR_LINEAGE_INSERT_BATCH_SIZE = 5000


@dataclass(frozen=True)
class PendingTabularEntityLineage:
    datatable_id: uuid.UUID
    entity_id: uuid.UUID
    row_key: str
    identities: dict[str, Any]
    mapping_id: uuid.UUID
    materialization_run_id: uuid.UUID
    entity_type: str
    tenant_id: uuid.UUID | None
    actor_id: uuid.UUID | None
    emitter: EmitterEnvelope


def _fail_run(
    session: Session,
    run: TabularOntologyMaterializationRun,
    error: str,
    *,
    deferred_terminal_state: MaterializationTerminalState | None = None,
) -> TabularOntologyMaterializationRun:
    """Persist a structured materialization failure instead of raising."""
    # The run row keeps the message and nothing else. A branch scope violation
    # that surfaced only after 40,624 identities had been processed was
    # undiagnosable from it: the message names neither the row nor the write
    # that tripped the guard. Log the traceback when there is one; several
    # callers fail on a validated condition rather than a caught exception, and
    # ``logger.exception`` there would record a traceback of nothing.
    if sys.exc_info()[0] is not None:
        logger.exception("tabular materialization run %s failed: %s", run.id, error)
    else:
        logger.error("tabular materialization run %s failed: %s", run.id, error)
    # Counters are what the run already committed, not 0 and not a fake row
    # failure: the error belongs to the run, not to a source row.
    from backend.modules.ontology.tabular_mapping.materialization.committed_counts import (
        COMMITTED_COUNTS_OPTION,
        failed_run_counts,
    )

    counted = failed_run_counts(session, run.id)
    for column, value in counted.values.items():
        setattr(run, column, value)
    run.failures = [{"error": error}]
    run.execution_options = {
        **(run.execution_options or {}),
        COMMITTED_COUNTS_OPTION: counted.option,
    }
    if deferred_terminal_state is None:
        if run.lease_token is not None:
            raise ValueError("claimed materializations require deferred terminal state")
        run.status = "failed"
        run.completed_at = utcnow()
        run.stage = "failed"
        run.error = error
    else:
        deferred_terminal_state.record("failed", error)
    session.add(run)
    session.flush()
    return run


def write_tabular_entity_lineage(
    session: Session,
    *,
    pending: list[PendingTabularEntityLineage],
) -> int:
    """Bulk emit DATATABLE -> ENTITY lineage for newly created tabular entities."""
    if not pending:
        return 0
    savepoint = session.begin_nested()
    from backend.modules.lineage.registry import validate_edge_type

    try:
        for tenant_id in {item.tenant_id for item in pending}:
            validate_edge_type(session, "produces", tenant_id=tenant_id)
        inserted = 0
        for offset in range(0, len(pending), _TABULAR_LINEAGE_INSERT_BATCH_SIZE):
            batch = pending[offset : offset + _TABULAR_LINEAGE_INSERT_BATCH_SIZE]
            values = [_tabular_entity_lineage_values(item) for item in batch]
            with materialization_input_write(
                session, "asset_edge", (value["id"] for value in values)
            ):
                inserted += insert_asset_edges_bulk(session, values=values)
    except Exception:
        savepoint.rollback()
        logger.exception(
            "failed to emit %s tabular entity lineage edges",
            len(pending),
        )
        raise
    savepoint.commit()
    return inserted


def _tabular_entity_lineage_values(item: PendingTabularEntityLineage) -> dict[str, Any]:
    locator = datatable_row_locator(row_key=item.row_key, identity=item.identities)
    metadata = {
        "mapping_id": str(item.mapping_id),
        "materialization_run_id": str(item.materialization_run_id),
        "entity_type": item.entity_type,
    }
    metadata = _merge_emitter_metadata(metadata, item.emitter)
    return {
        "id": uuid.uuid4(),
        "tenant_id": item.tenant_id,
        "upstream_kind": AssetKind.DATATABLE.value,
        "upstream_id": item.datatable_id,
        "downstream_kind": AssetKind.ENTITY.value,
        "downstream_id": item.entity_id,
        "edge_type": "produces",
        "edge_metadata": metadata,
        "locator": locator,
        "downstream_locator": None,
        "emitter_kind": item.emitter.emitter_kind,
        "model_id": item.emitter.model_id,
        "conversation_id": item.emitter.conversation_id,
        "created_by": item.emitter.user_id if item.emitter.user_id is not None else item.actor_id,
    }


def _merge_emitter_metadata(
    metadata: dict[str, Any],
    emitter: EmitterEnvelope,
) -> dict[str, Any]:
    merged = dict(metadata)
    if emitter.tool_name is not None:
        merged[EMITTER_METADATA_KEY_TOOL_NAME] = emitter.tool_name
    if emitter.turn_index is not None:
        merged[EMITTER_METADATA_KEY_TURN_INDEX] = emitter.turn_index
    if emitter.run_id is not None:
        merged[EMITTER_METADATA_KEY_RUN_ID] = str(emitter.run_id)
    if emitter.extra:
        merged.update(emitter.extra)
    return merged


_TABULAR_PROVENANCE_EMITTER = {
    "kind": "system",
    "tool_name": "tabular_ontology.materialize",
}

_MATERIALIZATION_CONTEXT_EMITTER_KEYS = (
    "producer_kind",
    "producer_id",
    "managed_pipeline_run_id",
    "managed_pipeline_run_node_id",
    "managed_pipeline_definition_id",
    "managed_pipeline_node_id",
    "managed_pipeline_node_key",
    "managed_pipeline_node_type",
    "project_id",
    "trigger_actor_id",
)


def _context_uuid(context: dict[str, Any], key: str) -> uuid.UUID | None:
    raw = context.get(key)
    if raw is None:
        return None
    try:
        return uuid.UUID(str(raw))
    except (TypeError, ValueError):
        return None


def _tabular_lineage_emitter(
    *,
    materialization_context: dict[str, Any],
    actor_id: uuid.UUID | None,
) -> EmitterEnvelope:
    return EmitterEnvelope(
        user_id=_context_uuid(materialization_context, "trigger_actor_id") or actor_id,
        tool_name="tabular_ontology.materialize",
        run_id=_context_uuid(materialization_context, "managed_pipeline_run_id"),
        extra={
            key: materialization_context[key]
            for key in _MATERIALIZATION_CONTEXT_EMITTER_KEYS
            if key in materialization_context
        },
    )


def _tabular_property_provenance_emitter(
    materialization_context: dict[str, Any],
) -> dict[str, Any]:
    emitter = dict(_TABULAR_PROVENANCE_EMITTER)
    for key in _MATERIALIZATION_CONTEXT_EMITTER_KEYS:
        if key in materialization_context:
            emitter[key] = materialization_context[key]
    return emitter


PendingEntityPropertyProvenance = tuple[
    EntityTabularContribution,
    Entity,
    dict[str, Any],
    str,
    dict[str, Any],
    str,
]
PendingRelationshipPropertyProvenance = tuple[
    EntityTabularContribution,
    EntityRelationship,
    uuid.UUID,
    str,
    list[str],
    str,
    dict[str, Any],
]


def write_tabular_property_provenance(
    session: Session,
    *,
    mapping: TabularOntologyMapping,
    datatable: DataTable,
    run: TabularOntologyMaterializationRun,
    validation: MappingValidation,
    tenant_id: uuid.UUID | None,
    entity_projection_envelope: ProjectionEnvelope,
    relationship_projection_envelope: ProjectionEnvelope,
    property_provenance_emitter: dict[str, Any],
    pending_entity_property_provenance: list[PendingEntityPropertyProvenance],
    pending_relationship_property_provenance: list[PendingRelationshipPropertyProvenance],
) -> None:
    property_provenance_batch: list[dict[str, Any]] = []
    entity_output_locator_cache: EntityOutputLocatorCache = {}
    # The emitter document is identical for every provenance row of the run;
    # serialize it exactly once and share it by reference through the builders.
    shared_emitter: Any = preserialize_provenance_json(dict(property_provenance_emitter or {}))

    def insert_property_provenance_batch() -> None:
        if not property_provenance_batch:
            return
        insert_property_provenance_values(
            session,
            property_provenance_batch,
            chunk_size=PROPERTY_PROVENANCE_INSERT_BATCH_SIZE,
        )
        property_provenance_batch.clear()

    for (
        entity_contribution,
        entity,
        row,
        row_key,
        identities,
        canonical_name,
    ) in pending_entity_property_provenance:
        property_provenance_batch.extend(
            tabular_entity_property_provenance_values(
                mapping=mapping,
                datatable=datatable,
                run=run,
                contribution=entity_contribution,
                entity=entity,
                validation=validation,
                row=row,
                row_key=row_key,
                identities=identities,
                canonical_name=canonical_name,
                tenant_id=tenant_id,
                emitter=shared_emitter,
                projection_envelope=entity_projection_envelope,
                output_locator_cache=entity_output_locator_cache,
            )
        )
        if len(property_provenance_batch) >= PROPERTY_PROVENANCE_INSERT_BATCH_SIZE:
            insert_property_provenance_batch()
    insert_property_provenance_batch()
    for (
        relationship_contribution,
        relationship,
        source_entity_id,
        relationship_type,
        source_columns,
        row_key,
        identities,
    ) in pending_relationship_property_provenance:
        property_provenance_batch.append(
            tabular_relationship_property_provenance_values(
                mapping=mapping,
                datatable=datatable,
                run=run,
                contribution=relationship_contribution,
                relationship=relationship,
                source_entity_id=source_entity_id,
                relationship_type=relationship_type,
                source_columns=source_columns,
                row_key=row_key,
                identities=identities,
                tenant_id=tenant_id,
                emitter=shared_emitter,
                projection_envelope=relationship_projection_envelope,
            )
        )
        if len(property_provenance_batch) >= PROPERTY_PROVENANCE_INSERT_BATCH_SIZE:
            insert_property_provenance_batch()
    insert_property_provenance_batch()


def write_tabular_property_provenance_set_based(
    session: Session,
    *,
    mapping: TabularOntologyMapping,
    datatable: DataTable,
    run: TabularOntologyMaterializationRun,
    validation: MappingValidation,
    tenant_id: uuid.UUID | None,
    entity_projection_envelope: ProjectionEnvelope,
    property_provenance_emitter: dict[str, Any],
    contribution_ids: list[uuid.UUID],
) -> PropertyProvenanceWriteSummary:
    """Expand one bounded contribution page using the durable SQL spill."""

    return _write_tabular_property_provenance_set_based(
        session,
        mapping=mapping,
        datatable=datatable,
        run=run,
        validation=validation,
        tenant_id=tenant_id,
        entity_projection_envelope=entity_projection_envelope,
        property_provenance_emitter=property_provenance_emitter,
        contribution_ids=contribution_ids,
    )
