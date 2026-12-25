"""Post-pass replay for self-referential relationships."""

from __future__ import annotations

import uuid
from collections.abc import Callable
from typing import Any

from sqlmodel import Session

from backend.models.tables.data_tables import DataTable
from backend.models.tables.tabular_ontology import TabularOntologyMapping
from backend.modules.asset_locators import validated_datatable_row_locator
from backend.modules.asset_locators.datatable_builders import _ValidatedDatatableRowLocator
from backend.modules.ontology.projection.contract import ProjectionEnvelope
from backend.modules.ontology.tabular_mapping.common import (
    MappingValidation,
    _EntityEndpointRef,
    _ResolvedRelationshipMapping,
)
from backend.modules.ontology.tabular_mapping.materialization.relationship_buffers import (
    TabularRelationshipRef,
)
from backend.modules.ontology.tabular_mapping.materialization.relationship_match_window import (
    relationship_contribution_key,
)
from backend.modules.ontology.tabular_mapping.materialization.row_prefetch import (
    relationship_contribution_window_scope,
)
from backend.modules.ontology.tabular_mapping.materialization.state import MaterializedRows
from backend.modules.ontology.tabular_mapping.valid_time import relationship_interval_columns


def deferred_self_relationship_payload(
    *,
    rel: dict[str, Any],
    validation: MappingValidation,
    source_row: dict[str, Any],
    **fields: Any,
) -> dict[str, Any]:
    """What a self-relationship whose target row comes later needs at replay.

    Only the source columns the edge reads are kept, so a deferred row does not
    hold the whole source row.
    """

    columns = set(rel["source_columns"])
    columns.update(relationship_interval_columns(rel))
    if validation.time_series_timestamp_column:
        columns.add(validation.time_series_timestamp_column)
    kept = {column: source_row.get(column) for column in columns if column in source_row}
    return {**fields, "source_row": kept}


def materialize_deferred_self_relationships(
    session: Session,
    *,
    mapping: TabularOntologyMapping,
    datatable: DataTable,
    run_id: uuid.UUID,
    validation: MappingValidation,
    relationship_projection_envelope: ProjectionEnvelope,
    relationship_cache: dict[tuple[uuid.UUID, uuid.UUID, str], TabularRelationshipRef],
    relationship_contribution_ids: dict[str, uuid.UUID],
    resolved_relationship_mappings: list[_ResolvedRelationshipMapping],
    result: MaterializedRows,
    drain_batch: Callable[[MaterializedRows], None] | None = None,
) -> None:
    """Replay self-references after all target entities have materialized."""

    if result.scratch is None:
        if result.pending_deferred_self_relationships:
            raise RuntimeError("deferred self relationships require run scratch")
        return

    from backend.modules.ontology.tabular_mapping.materialization.row_relationships import (
        _materialize_relationship_edge,
    )

    for window in result.scratch.deferred_edge_windows(5_000):
        evidence_row_locators: dict[str, _ValidatedDatatableRowLocator] = {}
        target_keys = [target_row_key for _ordinal, target_row_key, _payload in window]
        result.prefetch_entity_refs(target_keys)
        interval_keys: set[tuple[uuid.UUID, uuid.UUID, str]] = set()
        contribution_keys: set[str] = set()
        for mapping_ordinal, target_row_key, entry in window:
            target_ref = result.entity_ref(target_row_key)
            if target_ref is None or target_ref.entity is None:
                continue
            if mapping_ordinal >= len(resolved_relationship_mappings):
                continue
            relationship = resolved_relationship_mappings[mapping_ordinal].relationship
            interval_keys.add(
                (
                    uuid.UUID(str(entry["entity_id"])),
                    target_ref.entity.id,
                    str(relationship["relationship_type"]),
                )
            )
            if not bool(entry["entity_created"]) and not target_ref.is_new:
                contribution_keys.add(
                    relationship_contribution_key(
                        relationship=relationship,
                        mapping_id=mapping.id,
                        row_key=entry["row_key"],
                        from_entity_id=uuid.UUID(str(entry["entity_id"])),
                        to_entity_id=target_ref.entity.id,
                    )
                )
        relationship_cache.prefetch(interval_keys)  # type: ignore[attr-defined]
        result.prefetch_stamped_edges(interval_keys)
        with relationship_contribution_window_scope(
            relationship_contribution_ids, contribution_keys
        ):
            for mapping_ordinal, target_row_key, entry in window:
                if mapping_ordinal >= len(resolved_relationship_mappings):
                    continue
                target_ref = result.entity_ref(target_row_key)
                target = target_ref.entity if target_ref is not None else None
                if target is None:
                    # The named row never materialized in this run.
                    result.unresolved_targets.record(
                        row_key=entry["row_key"],
                        relationship_type=str(
                            resolved_relationship_mappings[mapping_ordinal].relationship[
                                "relationship_type"
                            ]
                        ),
                        target_identity=entry["target_identity"],
                    )
                    continue
                row_key = entry["row_key"]
                evidence_row_locator = evidence_row_locators.get(row_key)
                if evidence_row_locator is None:
                    evidence_row_locator = validated_datatable_row_locator(
                        row_key=row_key,
                        identity=entry["identities"],
                        transaction_id=datatable.live_transaction_id,
                    )
                    evidence_row_locators[row_key] = evidence_row_locator
                resolved = resolved_relationship_mappings[mapping_ordinal]
                source_entity = _EntityEndpointRef(
                    id=uuid.UUID(str(entry["entity_id"])),
                    project_id=mapping.project_id,
                    tenant_id=mapping.tenant_id,
                )
                _materialize_relationship_edge(
                    session,
                    rel=resolved.relationship,
                    target=target,
                    target_identity=entry["target_identity"],
                    row_key=row_key,
                    identities=entry["identities"],
                    evidence_row_locator=evidence_row_locator,
                    mapping=mapping,
                    datatable=datatable,
                    run_id=run_id,
                    entity=source_entity,
                    validation=validation,
                    relationship_projection_envelope=relationship_projection_envelope,
                    source_row=entry["source_row"],
                    relationship_cache=relationship_cache,
                    relationship_contribution_ids=relationship_contribution_ids,
                    entity_created=bool(entry["entity_created"]),
                    target_created=bool(target_ref is not None and target_ref.is_new),
                    entity_tabular_contribution_id=uuid.UUID(
                        str(entry["entity_tabular_contribution_id"])
                    ),
                    result=result,
                    join_interval=entry.get("join_interval"),
                )
        result.entity_refs.clear()
        if drain_batch is not None and result.has_pending_writes():
            drain_batch(result)
        relationship_cache.release_window()  # type: ignore[attr-defined]
    result.pending_deferred_self_relationships.clear()


__all__ = ["materialize_deferred_self_relationships"]
