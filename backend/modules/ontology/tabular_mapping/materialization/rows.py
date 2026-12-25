"""Row materialization loop for tabular ontology mappings."""

from __future__ import annotations

import json
import logging
import uuid
from collections.abc import Callable
from datetime import datetime
from itertools import islice
from typing import Any

from sqlmodel import Session

from backend.models.assets.edges import EmitterEnvelope
from backend.models.tables.data_tables import DataTable
from backend.models.tables.tabular_ontology import (
    TabularOntologyMapping,
    TabularOntologyMaterializationRun,
)
from backend.modules.ontology.projection.contract import (
    ProjectionEnvelope,
    generated_entity_projection_column_values,
)
from backend.modules.ontology.tabular_mapping.common import (
    _NAME_TEMPLATE_TOKEN_RE,
    MappingValidation,
    _entity_output_properties,
    _native_source_row_types,
    _ontology_source_column_names,
    _ResolvedRelationshipMapping,
)
from backend.modules.ontology.tabular_mapping.identifier_relationships import (
    row_requires_target,
)
from backend.modules.ontology.tabular_mapping.materialization import (
    identifier_targets,
    relationship_contribution_cache,
    scale_policy,
)
from backend.modules.ontology.tabular_mapping.materialization.aggregate_relationships import (
    compile_aggregate_relationship_rows,
    materialize_aggregate_relationship_rows,
)
from backend.modules.ontology.tabular_mapping.materialization.batching import (
    DEFAULT_ROW_WRITE_BATCH_SIZE,
    RELATIONSHIP_PASS_ROW_WRITE_BATCH_SIZE,
)
from backend.modules.ontology.tabular_mapping.materialization.compiled_rows import (
    CompiledRowPlan,
    CompiledRowPreparationError,
    can_compile_new_bundled_rows,
    compile_new_bundled_row,
    prepare_compiled_row_batch,
)
from backend.modules.ontology.tabular_mapping.materialization.deferred_self_relationships import (
    materialize_deferred_self_relationships,
)
from backend.modules.ontology.tabular_mapping.materialization.entity_reuse import (
    reusable_contribution_ids,
)
from backend.modules.ontology.tabular_mapping.materialization.existing_contributions import (
    ExistingContributionCache,
)
from backend.modules.ontology.tabular_mapping.materialization.existing_entities import (
    ExistingEntityCache,
)
from backend.modules.ontology.tabular_mapping.materialization.existing_relationships import (
    ExistingRelationshipCache,
)
from backend.modules.ontology.tabular_mapping.materialization.keys import _safe_row_key
from backend.modules.ontology.tabular_mapping.materialization.relationship_targets import (
    row_links_required_target,
    self_reference_target_row_keys,
)
from backend.modules.ontology.tabular_mapping.materialization.row_errors import RowDataError
from backend.modules.ontology.tabular_mapping.materialization.row_loop_timing import RowLoopClock
from backend.modules.ontology.tabular_mapping.materialization.row_materialization import (
    materialize_one_row as _materialize_one_row,
)
from backend.modules.ontology.tabular_mapping.materialization.row_prefetch import (
    direct_target_batches as _direct_target_batches,
)
from backend.modules.ontology.tabular_mapping.materialization.row_prefetch import (
    prefetch_row_window,
    unresolved_target_row_keys,
)
from backend.modules.ontology.tabular_mapping.materialization.row_source import RowSource
from backend.modules.ontology.tabular_mapping.materialization.row_values import tabular_source_base
from backend.modules.ontology.tabular_mapping.materialization.state import MaterializedRows
from backend.modules.ontology.tabular_mapping.materialization.target_errors import (
    RelationshipTargetResolutionError,
)
from backend.modules.ontology.tabular_mapping.materialization.time_series_shadow_store import (
    TimeSeriesShadowLookup,
    release_entity_phase_sources,
)
from backend.modules.ontology.tabular_mapping.materialization.write_window import persisting_window

logger = logging.getLogger(__name__)


def materialize_rows(
    session: Session,
    *,
    rows: RowSource,
    mapping: TabularOntologyMapping,
    datatable: DataTable,
    run: TabularOntologyMaterializationRun,
    validation: MappingValidation,
    tenant_id: uuid.UUID | None,
    actor_id: uuid.UUID | None,
    relationship_projection_enabled: bool,
    lineage_emitter: EmitterEnvelope,
    projection_envelope: ProjectionEnvelope,
    relationship_projection_envelope: ProjectionEnvelope,
    existing: ExistingContributionCache,
    existing_entities_by_id: ExistingEntityCache,
    relationship_cache: ExistingRelationshipCache,
    relationship_contribution_ids: dict[str, uuid.UUID],
    resolved_relationship_mappings: list[_ResolvedRelationshipMapping],
    progress_callback: Callable[[str, int | None, int | None], None] | None = None,
    ts_shadow_by_row_key: TimeSeriesShadowLookup | None = None,
    trust_prepared_time_series_shadows: bool = False,
    write_batch_size: int | None = None,
    drain_batch: Callable[[MaterializedRows], None] | None = None,
    relationship_write_batch_size: int | None = None,
    relationship_drain_batch: Callable[[MaterializedRows], None] | None = None,
    defer_entity_lineage: bool = False,
    set_based_property_provenance: bool = False,
    relationship_rows: RowSource | None = None,
    result: MaterializedRows | None = None,
    skip_rows: int = 0,
    entity_reuse_before: datetime | None = None,
    stage_timings_sec: dict[str, float] | None = None,
) -> MaterializedRows:
    clock = RowLoopClock(stage_timings_sec)
    drain_batch = clock.timed_drain(drain_batch)
    relationship_drain_batch = clock.timed_drain(relationship_drain_batch)
    if result is None:
        result = MaterializedRows()
    identifier_claim_specs, identifier_namespaces, target_resolver = identifier_targets.prepare(
        session, mapping=mapping, validation=validation, tenant_id=tenant_id
    )
    processed = 0
    if skip_rows:
        if not rows.supports_seek:  # bounded/list fallback has no native seek
            # Do not open the source once through iter_from only to discard
            # that iterator and open it again for the fallback scan.
            row_iterator = iter(rows)
            # Non-seek adapters must consume the committed prefix.
            processed = sum(1 for _row in islice(row_iterator, skip_rows))
        else:
            row_iterator = rows.iter_from(skip_rows)
            processed = min(skip_rows, rows.count)
    else:
        row_iterator = iter(rows)
    # Callers that do not persist per-batch still need a bounded working
    # window; using rows.count here silently rebuilt the historical whole-table
    # list for direct/library callers.
    prefetch_batch_size = write_batch_size or DEFAULT_ROW_WRITE_BATCH_SIZE
    # Hoisted: the ontology source-column list is a pure function of the
    # datatable schema, and recomputing it (with its per-column internal-name
    # checks) once per row cost seconds per million rows.
    source_column_names = _ontology_source_column_names(datatable)
    native_source_rows = _native_source_row_types(datatable)
    name_template_parts = (
        tuple(_NAME_TEMPLATE_TOKEN_RE.split(validation.name_template))
        if validation.name_template
        else ()
    )
    row_key_prefix = (
        '{"datatable_id":' + json.dumps(str(datatable.id), separators=(",", ":")) + ',"identity":'
    )
    projection_values_cache: dict[tuple[str, ...], dict[str, Any]] = {}
    tabular_base = tabular_source_base(mapping, datatable)
    compiled_rows_enabled = not target_resolver.enabled and can_compile_new_bundled_rows(
        relationship_ledger_mode=result.relationship_ledger_mode,
        validation=validation,
        mapping_id=mapping.id,
        projection_envelope=projection_envelope,
        relationship_projection_envelope=relationship_projection_envelope,
        relationship_projection_enabled=relationship_projection_enabled,
        resolved_relationship_mappings=resolved_relationship_mappings,
        ts_shadow_by_row_key=ts_shadow_by_row_key,
        priors_owned_by_branch=lambda: existing.all_entities_owned_by_branch(
            projection_envelope.project_branch_id
        ),
    )
    time_series_property_names = sorted(validation.time_series_property_names)
    # Identifier entries force the row path, so the compiled path never sees one.
    required_targets = [
        resolved
        for resolved in resolved_relationship_mappings
        if row_requires_target(resolved.relationship)
    ]
    compiled_row_plan = (
        CompiledRowPlan.for_validation(validation) if compiled_rows_enabled else None
    )
    if result.relationship_ledger_mode == "bundled" and not compiled_rows_enabled:
        # Bundled storage is deliberately a narrow fast path. Unsupported
        # shapes retain complete physical edges through the compact ledger;
        # never emit a mixture of physical and virtual relationships.
        result.relationship_ledger_mode = "compact"
    compiled_projection_values = (
        generated_entity_projection_column_values(
            projection_envelope,
            properties=_entity_output_properties(
                {
                    **{item["property"]: None for item in validation.property_mappings},
                    "_tabular": None,
                },
                derived=validation.time_series_property_names,
            ),
        )
        if compiled_rows_enabled
        else None
    )
    relationship_pass_batch_size = (
        RELATIONSHIP_PASS_ROW_WRITE_BATCH_SIZE
        if compiled_rows_enabled and rows.count >= scale_policy.LARGE_MATERIALIZATION_ROWS
        else None
    )
    clock.add_setup()
    window = persisting_window(write_batch_size, drain_batch)
    batches = iter(
        _direct_target_batches(
            row_iterator,
            batch_size=window.open if window is not None else lambda: prefetch_batch_size,
            resolved_relationship_mappings=resolved_relationship_mappings,
        )
    )
    while (batch := clock.next_batch(batches)) is not None:
        with clock.part("prepare_batch", items=len(batch)):
            if compiled_rows_enabled:
                prepared_rows = prepare_compiled_row_batch(
                    batch,
                    validation=validation,
                    source_column_names=source_column_names,
                    row_key_prefix=row_key_prefix,
                    native_source_rows=native_source_rows,
                    name_template_parts=name_template_parts,
                    plan=compiled_row_plan,
                )
                source_row_keys = {
                    item.row_key for item in prepared_rows.values() if item.row_key is not None
                }
            else:
                source_row_keys = {
                    row_key
                    for row in batch
                    if (
                        row_key := _safe_row_key(
                            datatable_id=datatable.id, validation=validation, row=row
                        )
                    )
                    is not None
                }
        with clock.part("identifier_targets", items=len(batch)):
            resolved_identifier_targets = target_resolver.resolve(
                batch, datatable_id=datatable.id, validation=validation
            )
        with clock.part("prefetch_existing", items=len(batch)):
            source_row_keys.update(
                unresolved_target_row_keys(
                    batch,
                    datatable_id=datatable.id,
                    resolved_relationship_mappings=resolved_relationship_mappings,
                )
            )
            self_target_row_keys = self_reference_target_row_keys(
                batch,
                mapping_id=mapping.id,
                resolved_relationship_mappings=resolved_relationship_mappings,
            )
            # Self-referential targets resolve to the entity their prior
            # contribution names; the relationship key prefetch derives them.
            existing.prefetch(source_row_keys | self_target_row_keys, source_rows=batch)
            reusable_ids = reusable_contribution_ids(
                session,
                existing=existing,
                row_keys=source_row_keys,
                mapping=mapping,
                entity_type=validation.entity_type,
                before=entity_reuse_before if compiled_rows_enabled else None,
            )
            if ts_shadow_by_row_key is not None:
                ts_shadow_by_row_key.prefetch(source_row_keys)
            result.prefetch_entity_refs(source_row_keys | self_target_row_keys)
        if not compiled_rows_enabled:
            with clock.part("prefetch_window", items=len(batch)):
                prefetch_row_window(
                    batch,
                    start_index=processed,
                    mapping_id=mapping.id,
                    datatable_id=datatable.id,
                    validation=validation,
                    existing=existing,
                    existing_entities_by_id=existing_entities_by_id,
                    relationship_cache=relationship_cache,
                    relationship_contribution_ids=relationship_contribution_ids,
                    resolved_relationship_mappings=resolved_relationship_mappings,
                    resolved_entity_ids=set(resolved_identifier_targets.values()),
                    result=result,
                )
        rows_started = clock.start()
        for offset, row in enumerate(batch):
            index = processed
            processed += 1
            result.row_count += 1
            try:
                if compiled_rows_enabled:
                    if compiled_projection_values is None:
                        raise RuntimeError("compiled row mode requires projection values")
                    prepared = prepared_rows[offset]
                    if isinstance(prepared, CompiledRowPreparationError):
                        if prepared.row_key is not None:
                            result.seen_entity_keys.add(prepared.row_key)
                        raise prepared.error
                    compile_new_bundled_row(
                        session=session,
                        row=row,
                        row_index=index,
                        mapping=mapping,
                        datatable=datatable,
                        run=run,
                        validation=validation,
                        tenant_id=tenant_id,
                        actor_id=actor_id,
                        lineage_emitter=lineage_emitter,
                        projection_envelope=projection_envelope,
                        relationship_projection_envelope=relationship_projection_envelope,
                        resolved_relationship_mappings=resolved_relationship_mappings,
                        result=result,
                        defer_entity_lineage=defer_entity_lineage,
                        source_column_names=source_column_names,
                        projection_column_values=compiled_projection_values,
                        tabular_base=tabular_base,
                        identifier_claim_specs=identifier_claim_specs,
                        identifier_namespaces=identifier_namespaces,
                        existing=existing,
                        ts_shadow_by_row_key=ts_shadow_by_row_key,
                        trust_prepared_time_series_shadows=trust_prepared_time_series_shadows,
                        time_series_property_names=time_series_property_names,
                        name_template_parts=name_template_parts,
                        row_key_prefix=row_key_prefix,
                        native_source_rows=native_source_rows,
                        precomputed_identity=prepared.identities,
                        precomputed_row_key=prepared.row_key,
                        prepared=prepared,
                        reuse_existing=(
                            bool(reusable_ids)
                            and (prior := existing.get(prepared.row_key)) is not None
                            and prior.id in reusable_ids
                        ),
                        plan=compiled_row_plan,
                    )
                elif required_targets and not row_links_required_target(
                    required_targets, row=row, row_index=index
                ):
                    # Not a record: no target this row must name is known. The
                    # row stays unseen, so stale cleanup retires a record an
                    # earlier run wrote for it.
                    pass
                else:
                    _materialize_one_row(
                        session,
                        row_index=index,
                        row=row,
                        mapping=mapping,
                        datatable=datatable,
                        run=run,
                        validation=validation,
                        tenant_id=tenant_id,
                        actor_id=actor_id,
                        relationship_projection_enabled=(
                            relationship_projection_enabled
                            and not validation.relationships_from_every_source_row
                        ),
                        lineage_emitter=lineage_emitter,
                        projection_envelope=projection_envelope,
                        relationship_projection_envelope=relationship_projection_envelope,
                        existing=existing,
                        existing_entities_by_id=existing_entities_by_id,
                        relationship_cache=relationship_cache,
                        relationship_contribution_ids=relationship_contribution_ids,
                        resolved_relationship_mappings=resolved_relationship_mappings,
                        identifier_claim_specs=identifier_claim_specs,
                        identifier_namespaces=identifier_namespaces,
                        ts_shadow_by_row_key=ts_shadow_by_row_key,
                        trust_prepared_time_series_shadows=trust_prepared_time_series_shadows,
                        result=result,
                        defer_entity_lineage=defer_entity_lineage,
                        set_based_property_provenance=set_based_property_provenance,
                        source_column_names=source_column_names,
                        projection_values_cache=projection_values_cache,
                        tabular_base=tabular_base,
                        name_template_parts=name_template_parts,
                        native_source_rows=native_source_rows,
                        drain_batch=drain_batch,
                        resolved_entity_id=resolved_identifier_targets.get(
                            _safe_row_key(
                                datatable_id=datatable.id,
                                validation=validation,
                                row=row,
                            )
                            or ""
                        ),
                    )
            except RelationshipTargetResolutionError:
                if isinstance(
                    relationship_contribution_ids,
                    relationship_contribution_cache.RelationshipContributionIdCache,
                ):
                    relationship_contribution_ids.release_window()
                raise
            except RowDataError as exc:
                if result.record_row_failure(index, str(exc)):
                    logger.warning(
                        "tabular ontology materialization run %s reached failure sample cap",
                        run.id,
                    )
            if progress_callback is not None and (
                processed == rows.count or processed % 1_000 == 0
            ):
                progress_callback("projecting_entities", processed, rows.count)
        clock.stop("rows", rows_started, items=len(batch))
        with clock.part("release_window"):
            if isinstance(
                relationship_contribution_ids,
                relationship_contribution_cache.RelationshipContributionIdCache,
            ):
                relationship_contribution_ids.release_window()
            if window is not None and drain_batch is not None:
                window.drain(drain_batch, result, rows=len(batch))
                existing_entities_by_id.release_window()
                relationship_cache.release_window()
                existing.release_window()
                if ts_shadow_by_row_key is not None:
                    ts_shadow_by_row_key.release_window()
    relationships_started = clock.start()
    release_entity_phase_sources(rows, relationship_rows, ts_shadow_by_row_key)
    if (
        relationship_projection_enabled
        and (validation.relationships_from_every_source_row or compiled_rows_enabled)
        and relationship_rows is not None
        and resolved_relationship_mappings
    ):
        if compiled_rows_enabled:
            compile_aggregate_relationship_rows(
                session,
                rows=relationship_rows,
                mapping=mapping,
                datatable=datatable,
                validation=validation,
                projection_envelope=projection_envelope,
                relationship_projection_envelope=relationship_projection_envelope,
                resolved_relationship_mappings=resolved_relationship_mappings,
                result=result,
                progress_callback=progress_callback,
                write_batch_size=write_batch_size,
                drain_batch=relationship_drain_batch or drain_batch,
                relationship_write_batch_size=(
                    relationship_write_batch_size or relationship_pass_batch_size
                ),
            )
        else:
            materialize_aggregate_relationship_rows(
                session,
                rows=relationship_rows,
                mapping=mapping,
                datatable=datatable,
                run=run,
                validation=validation,
                tenant_id=tenant_id,
                actor_id=actor_id,
                lineage_emitter=lineage_emitter,
                projection_envelope=projection_envelope,
                relationship_projection_envelope=relationship_projection_envelope,
                existing=existing,
                existing_entities_by_id=existing_entities_by_id,
                relationship_cache=relationship_cache,
                relationship_contribution_ids=relationship_contribution_ids,
                resolved_relationship_mappings=resolved_relationship_mappings,
                result=result,
                progress_callback=progress_callback,
                write_batch_size=write_batch_size,
                drain_batch=relationship_drain_batch or drain_batch,
                relationship_write_batch_size=(
                    relationship_write_batch_size or relationship_pass_batch_size
                ),
            )
    elif validation.aggregation == "aggregate_per_identity" and relationship_rows is not None:
        # Report source workload even without a relationship pass.
        result.row_count = relationship_rows.count
    clock.stop("relationship_pass", relationships_started)
    if relationship_projection_enabled:
        with clock.part("deferred_self_relationships"):
            materialize_deferred_self_relationships(
                session,
                mapping=mapping,
                datatable=datatable,
                run_id=run.id,
                validation=validation,
                relationship_projection_envelope=relationship_projection_envelope,
                relationship_cache=relationship_cache,
                relationship_contribution_ids=relationship_contribution_ids,
                resolved_relationship_mappings=resolved_relationship_mappings,
                result=result,
                drain_batch=drain_batch,
            )
    if drain_batch is not None and result.has_pending_writes():
        drain_batch(result)
    result.entity_refs.clear()
    return result
