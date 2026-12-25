"""Relationship projection pass for aggregate-per-identity mappings."""

from __future__ import annotations

import uuid
from collections.abc import Callable, Iterator
from itertools import islice

from sqlmodel import Session

from backend.models.assets.edges import EmitterEnvelope
from backend.models.tables.data_tables import DataTable
from backend.models.tables.tabular_ontology import (
    TabularOntologyMapping,
    TabularOntologyMaterializationRun,
)
from backend.modules.ontology.projection.contract import ProjectionEnvelope
from backend.modules.ontology.projection_registry.deterministic_relationships import (
    TABULAR_RELATIONSHIP_JOIN_PROJECTOR_KEY,
    stable_relationship_contribution_key,
)
from backend.modules.ontology.tabular_mapping.common import (
    MappingValidation,
    _json_safe_source_row,
    _ontology_source_column_names,
    _ResolvedRelationshipMapping,
)
from backend.modules.ontology.tabular_mapping.materialization import (
    native_aggregate_relationships,
    relationship_contribution_cache,
)
from backend.modules.ontology.tabular_mapping.materialization.compiled_relationship_bundles import (
    compile_bundled_relationship_edges,
)
from backend.modules.ontology.tabular_mapping.materialization.existing_contributions import (
    ExistingContribution,
)
from backend.modules.ontology.tabular_mapping.materialization.existing_entities import (
    ExistingEntityCache,
)
from backend.modules.ontology.tabular_mapping.materialization.existing_relationships import (
    ExistingRelationshipCache,
    RelationshipKey,
)
from backend.modules.ontology.tabular_mapping.materialization.keys import (
    _identity_values,
    _row_key,
)
from backend.modules.ontology.tabular_mapping.materialization.latest_relationship_rows import (
    latest_row_selection,
)
from backend.modules.ontology.tabular_mapping.materialization.relationship_targets import (
    resolved_mapping_is_self_referential,
    row_relationship_targets,
    self_reference_target_row_keys,
)
from backend.modules.ontology.tabular_mapping.materialization.row_errors import RowDataError
from backend.modules.ontology.tabular_mapping.materialization.row_prefetch import (
    RelationshipWindowKeys,
    direct_target_window_scope,
    self_target_entity_id,
)
from backend.modules.ontology.tabular_mapping.materialization.row_relationships import (
    materialize_row_relationships,
)
from backend.modules.ontology.tabular_mapping.materialization.row_source import RowSource
from backend.modules.ontology.tabular_mapping.materialization.state import MaterializedRows
from backend.modules.ontology.tabular_mapping.materialization.target_errors import (
    RelationshipTargetResolutionError,
)
from backend.modules.ontology.tabular_mapping.materialization.write_window import (
    persisting_window,
)


def compile_aggregate_relationship_rows(
    session: Session,
    *,
    rows: RowSource,
    mapping: TabularOntologyMapping,
    datatable: DataTable,
    validation: MappingValidation,
    projection_envelope: ProjectionEnvelope,
    relationship_projection_envelope: ProjectionEnvelope,
    resolved_relationship_mappings: list[_ResolvedRelationshipMapping],
    result: MaterializedRows,
    progress_callback: Callable[[str, int | None, int | None], None] | None,
    write_batch_size: int | None,
    drain_batch: Callable[[MaterializedRows], None] | None,
    relationship_write_batch_size: int | None = None,
) -> None:
    """Compile every raw row's edges straight into source-row bundles.

    The compiled counterpart of ``materialize_aggregate_relationship_rows``:
    no ORM edge, locator, or contribution object per row. Eligibility
    (``can_compile_new_bundled_rows``) has already proven that every target
    mapping is indexed by identity and that the ledger is bundled, so a row
    resolves to its entity and targets with dict lookups only.
    """

    latest_rows = latest_row_selection(
        session,
        rows,
        mapping=mapping,
        validation=validation,
        resolved=resolved_relationship_mappings,
    )
    if native_aggregate_relationships.compile_native_aggregate_relationship_rows(
        rows=rows,
        latest_rows=latest_rows,
        mapping=mapping,
        validation=validation,
        projection_envelope=projection_envelope,
        relationship_projection_envelope=relationship_projection_envelope,
        resolved_relationship_mappings=resolved_relationship_mappings,
        result=result,
        progress_callback=progress_callback,
        drain_batch=drain_batch,
    ):
        return

    batch_size = relationship_write_batch_size or write_batch_size or max(1, rows.count)
    row_iterator = iter(rows)
    processed = 0
    source_column_names = _ontology_source_column_names(datatable)
    for batch in _direct_target_batches(
        row_iterator,
        batch_size=lambda: batch_size,
        resolved_relationship_mappings=resolved_relationship_mappings,
    ):
        source_row_keys, prepared_rows = _source_row_keys_with_prepared_keys(
            batch, datatable=datatable, validation=validation
        )
        result.prefetch_entity_refs(source_row_keys)
        # A mid-batch persistence drain clears result.entity_refs. Retain this
        # bounded source window so remaining rows do not query scratch individually.
        source_refs = {key: result.entity_ref(key) for key in source_row_keys}
        result.prefetch_unmaterialized_rows(source_row_keys)
        for row_offset, row in enumerate(batch):
            row_index = processed
            processed += 1
            try:
                prepared_row_key = prepared_rows[row_offset]
                if prepared_row_key is None:
                    # Preserve the row-data failure and sampling behavior for
                    # invalid identities caught by the prefetch scan.
                    identities = _identity_values(
                        row,
                        validation.identity_columns,
                        allow_blank_values=validation.allow_blank_identity_values,
                    )
                    row_key = _row_key(datatable.id, identities)
                else:
                    row_key = prepared_row_key
                ref = source_refs.get(row_key)
                entity = ref.entity if ref is not None else None
                if entity is None:
                    if not result.first_unmaterialized_row(row_key):
                        continue
                    raise RuntimeError("aggregated entity was not materialized for source row")
                compile_bundled_relationship_edges(
                    row=row,
                    source_row=_json_safe_source_row(row, source_column_names),
                    row_key=row_key,
                    row_index=row_index,
                    entity=entity,
                    mapping=mapping,
                    validation=validation,
                    projection_envelope=projection_envelope,
                    relationship_projection_envelope=relationship_projection_envelope,
                    resolved_relationship_mappings=resolved_relationship_mappings,
                    result=result,
                    latest_rows=latest_rows,
                )
            except RelationshipTargetResolutionError:
                raise
            except RowDataError as exc:
                result.record_row_failure(row_index, str(exc))
            if progress_callback is not None and (
                processed == rows.count or processed % 1_000 == 0
            ):
                progress_callback("projecting_relationships", processed, rows.count)
        if drain_batch is not None and write_batch_size is not None:
            drain_batch(result)
    result.row_count = rows.count


def materialize_aggregate_relationship_rows(
    session: Session,
    *,
    rows: RowSource,
    mapping: TabularOntologyMapping,
    datatable: DataTable,
    run: TabularOntologyMaterializationRun,
    validation: MappingValidation,
    tenant_id: uuid.UUID | None,
    actor_id: uuid.UUID | None,
    lineage_emitter: EmitterEnvelope,
    projection_envelope: ProjectionEnvelope,
    relationship_projection_envelope: ProjectionEnvelope,
    existing: dict[str, ExistingContribution],
    existing_entities_by_id: ExistingEntityCache,
    relationship_cache: ExistingRelationshipCache,
    relationship_contribution_ids: dict[str, uuid.UUID],
    resolved_relationship_mappings: list[_ResolvedRelationshipMapping],
    result: MaterializedRows,
    progress_callback: Callable[[str, int | None, int | None], None] | None,
    write_batch_size: int | None,
    drain_batch: Callable[[MaterializedRows], None] | None,
    relationship_write_batch_size: int | None = None,
) -> None:
    """Project every raw row onto its already-aggregated source entity."""

    latest_rows = latest_row_selection(
        session,
        rows,
        mapping=mapping,
        validation=validation,
        resolved=resolved_relationship_mappings,
    )
    batch_size = relationship_write_batch_size or write_batch_size or max(1, rows.count)
    # Edge writes here are ORM updates that hold their row locks until the
    # window commits, so the window is sized by its measured cost.
    window = persisting_window(batch_size, drain_batch) if write_batch_size is not None else None
    row_iterator = iter(rows)
    processed = 0
    for batch in _direct_target_batches(
        row_iterator,
        batch_size=window.open if window is not None else lambda: batch_size,
        resolved_relationship_mappings=resolved_relationship_mappings,
    ):
        indexed_batch = list(enumerate(batch, start=processed))
        source_row_keys = _source_row_keys(batch, datatable=datatable, validation=validation)
        result.prefetch_entity_refs(
            source_row_keys
            | self_reference_target_row_keys(
                batch,
                mapping_id=mapping.id,
                resolved_relationship_mappings=resolved_relationship_mappings,
            )
        )
        # Row fanout can drain writes before this source batch is exhausted.
        source_refs = {key: result.entity_ref(key) for key in source_row_keys}
        result.prefetch_unmaterialized_rows(source_row_keys)
        relationship_keys = _relationship_keys_for_batch(
            indexed_batch,
            mapping=mapping,
            datatable=datatable,
            validation=validation,
            resolved_relationship_mappings=resolved_relationship_mappings,
            result=result,
        )
        relationship_cache.prefetch(relationship_keys.relationships)
        result.prefetch_stamped_edges(relationship_keys.relationships)
        if isinstance(
            relationship_contribution_ids,
            relationship_contribution_cache.RelationshipContributionIdCache,
        ):
            relationship_contribution_ids.prefetch(relationship_keys.contributions)
        if result.prior_outputs is not None:
            # Only keys whose generic evidence is absent can need an assertion.
            result.prior_outputs.prefetch_relationship_evidence(
                {
                    key
                    for key in relationship_keys.contributions
                    if relationship_contribution_ids.get(key) is None
                }
            )
        for row_index, row in indexed_batch:
            try:
                identities = _identity_values(
                    row,
                    validation.identity_columns,
                    allow_blank_values=validation.allow_blank_identity_values,
                )
                row_key = _row_key(datatable.id, identities)
                ref = source_refs.get(row_key)
                entity = ref.entity if ref is not None else None
                if entity is None:
                    if not result.first_unmaterialized_row(row_key):
                        continue
                    raise RuntimeError("aggregated entity was not materialized for source row")
                source_row = _json_safe_source_row(row, _ontology_source_column_names(datatable))
                if ref is None:
                    raise RuntimeError("aggregated source row has no entity contribution evidence")
                entity_tabular_contribution_id = ref.contribution_id
                materialize_row_relationships(
                    session,
                    row=row,
                    row_index=row_index,
                    mapping=mapping,
                    datatable=datatable,
                    run_id=run.id,
                    entity=entity,
                    row_key=row_key,
                    identities=identities,
                    validation=validation,
                    tenant_id=tenant_id,
                    actor_id=actor_id,
                    lineage_emitter=lineage_emitter,
                    existing=existing,
                    existing_entities_by_id=existing_entities_by_id,
                    entity_projection_envelope=projection_envelope,
                    relationship_projection_envelope=relationship_projection_envelope,
                    source_row=source_row,
                    relationship_cache=relationship_cache,
                    relationship_contribution_ids=relationship_contribution_ids,
                    resolved_relationship_mappings=resolved_relationship_mappings,
                    # One identity repeats across windowed batches, so a
                    # new endpoint here is not proof its edge is unwritten.
                    entity_created=(ref.is_new and not relationship_cache.releases_windows),
                    declare_new_self_targets=not relationship_cache.releases_windows,
                    entity_tabular_contribution_id=entity_tabular_contribution_id,
                    result=result,
                    drain_batch=drain_batch,
                    latest_rows=latest_rows,
                )
            except RelationshipTargetResolutionError:
                if isinstance(
                    relationship_contribution_ids,
                    relationship_contribution_cache.RelationshipContributionIdCache,
                ):
                    relationship_contribution_ids.release_window()
                raise
            except RowDataError as exc:
                result.record_row_failure(row_index, str(exc))
            processed = row_index + 1
            if progress_callback is not None and (
                processed == rows.count or processed % 1_000 == 0
            ):
                progress_callback("projecting_relationships", processed, rows.count)
        if isinstance(
            relationship_contribution_ids,
            relationship_contribution_cache.RelationshipContributionIdCache,
        ):
            relationship_contribution_ids.release_window()
        if window is not None and drain_batch is not None:
            window.drain(drain_batch, result, rows=len(batch))
            relationship_cache.release_window()
    result.row_count = rows.count


def _direct_target_batches(
    rows: Iterator[dict],
    *,
    batch_size: Callable[[], int],
    resolved_relationship_mappings: list[_ResolvedRelationshipMapping],
) -> Iterator[list[dict]]:
    """Yield aggregate batches while their strict direct-target caches are live."""

    while batch := list(islice(rows, batch_size())):
        with direct_target_window_scope(
            batch,
            resolved_relationship_mappings=resolved_relationship_mappings,
        ):
            yield batch


def _relationship_keys_for_batch(
    indexed_rows: list[tuple[int, dict]],
    *,
    mapping: TabularOntologyMapping,
    datatable: DataTable,
    validation: MappingValidation,
    resolved_relationship_mappings: list[_ResolvedRelationshipMapping],
    result: MaterializedRows,
) -> RelationshipWindowKeys:
    keys: set[RelationshipKey] = set()
    contribution_keys: set[str] = set()
    for row_index, row in indexed_rows:
        try:
            identities = _identity_values(
                row,
                validation.identity_columns,
                allow_blank_values=validation.allow_blank_identity_values,
            )
        except RowDataError:
            continue
        row_key = _row_key(datatable.id, identities)
        ref = result.entity_ref(row_key)
        entity = ref.entity if ref is not None else None
        if entity is None:
            continue
        for resolved_rel in resolved_relationship_mappings:
            if resolved_rel.join_targets is not None:
                continue
            relationship_type = str(resolved_rel.relationship["relationship_type"])
            is_self_reference = resolved_mapping_is_self_referential(
                resolved_rel, mapping_id=mapping.id
            )
            for target_identity, target in row_relationship_targets(
                resolved_rel,
                row=row,
                row_index=row_index,
            ):
                target_id = target.id if target is not None else None
                if target_id is None and is_self_reference:
                    # Every aggregated entity exists before this pass, so the
                    # run's own refs name each self-referential endpoint.
                    target_id = self_target_entity_id(
                        resolved_rel, target_identity, result=result, existing=None
                    )
                if target_id is None:
                    continue
                keys.add((entity.id, target_id, relationship_type))
                contribution_keys.add(
                    stable_relationship_contribution_key(
                        projector_key=TABULAR_RELATIONSHIP_JOIN_PROJECTOR_KEY,
                        source_scope={
                            "mapping_id": str(mapping.id),
                            "row_key": row_key,
                            "source_columns": list(resolved_rel.relationship["source_columns"]),
                        },
                        relationship_type=relationship_type,
                        from_entity_id=entity.id,
                        to_entity_id=target_id,
                    )
                )
    return RelationshipWindowKeys(keys, contribution_keys)


def _source_row_keys(
    rows: list[dict], *, datatable: DataTable, validation: MappingValidation
) -> set[str]:
    keys: set[str] = set()
    for row in rows:
        try:
            identities = _identity_values(
                row,
                validation.identity_columns,
                allow_blank_values=validation.allow_blank_identity_values,
            )
        except RowDataError:
            continue
        keys.add(_row_key(datatable.id, identities))
    return keys


def _source_row_keys_with_prepared_keys(
    rows: list[dict], *, datatable: DataTable, validation: MappingValidation
) -> tuple[set[str], list[str | None]]:
    """Prefetch keys once and retain them for the compiled row loop."""
    keys: set[str] = set()
    prepared_rows: list[str | None] = []
    for row in rows:
        try:
            identities = _identity_values(
                row,
                validation.identity_columns,
                allow_blank_values=validation.allow_blank_identity_values,
            )
        except RowDataError:
            prepared_rows.append(None)
            continue
        row_key = _row_key(datatable.id, identities)
        keys.add(row_key)
        prepared_rows.append(row_key)
    return keys, prepared_rows


__all__ = ["materialize_aggregate_relationship_rows"]
