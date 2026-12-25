"""Native compilation of aggregate relationship observations."""

from __future__ import annotations

from collections.abc import Callable, Sequence
from datetime import UTC, datetime
from typing import Any

from backend.models.tables.tabular_ontology import TabularOntologyMapping
from backend.modules.ontology.projection.contract import ProjectionEnvelope
from backend.modules.ontology.relationship_contributions.tabular_assertions import branch_scope_id
from backend.modules.ontology.tabular_mapping.common import (
    MappingValidation,
    _ResolvedRelationshipMapping,
)
from backend.modules.ontology.tabular_mapping.materialization import (
    native_relationship_dimensions,
)
from backend.modules.ontology.tabular_mapping.materialization.latest_relationship_rows import (
    EMPTY_SELECTION,
    LatestRowSelection,
)
from backend.modules.ontology.tabular_mapping.materialization.native_operation import (
    NativeOperation,
    execute_native,
    iter_native_batches,
)
from backend.modules.ontology.tabular_mapping.materialization.native_relationship_sql import (
    concat_name,
    join_columns,
    relationship_interval,
    sql_literal,
    uuid5_sql,
    valid_identity,
)
from backend.modules.ontology.tabular_mapping.materialization.native_store import (
    NativeReductionStore,
)
from backend.modules.ontology.tabular_mapping.materialization.native_unresolved_targets import (
    native_mapping_join,
    record_native_unresolved_targets,
    register_superseded_rows,
)
from backend.modules.ontology.tabular_mapping.materialization.progress import start_stage
from backend.modules.ontology.tabular_mapping.materialization.relationship_bundles import (
    BUNDLE_NAMESPACE,
    EDGE_NAMESPACE,
    EVIDENCE_NAMESPACE,
    append_relationship_bundle_observation,
    new_relationship_bundle_value,
)
from backend.modules.ontology.tabular_mapping.materialization.row_source import RowSource
from backend.modules.ontology.tabular_mapping.materialization.state import MaterializedRows
from backend.modules.ontology.tabular_mapping.valid_time import relationship_interval_columns

_PAGE = 5_000
_PRIMITIVE_TYPES = frozenset(
    {"BOOLEAN", "TINYINT", "SMALLINT", "INTEGER", "BIGINT", "HUGEINT", "FLOAT", "DOUBLE", "VARCHAR"}
)


def compile_native_aggregate_relationship_rows(
    *,
    rows: RowSource,
    mapping: TabularOntologyMapping,
    validation: MappingValidation,
    projection_envelope: ProjectionEnvelope,
    relationship_projection_envelope: ProjectionEnvelope,
    resolved_relationship_mappings: list[_ResolvedRelationshipMapping],
    result: MaterializedRows,
    progress_callback: Callable[[str, int | None, int | None], None] | None,
    drain_batch: Callable[[MaterializedRows], None] | None,
    latest_rows: LatestRowSelection = EMPTY_SELECTION,
) -> bool:
    """Compile one narrow Arrow scan into entity-sized durable bundle pages."""
    scratch = getattr(result, "scratch", None)
    if scratch is None or not rows.supports_arrow_columns or rows.columns is None:
        return False
    if not resolved_relationship_mappings:
        result.row_count = rows.count
        return True
    with rows.progress_scope(progress_callback) as progress:
        return _compile(
            rows=rows,
            mapping=mapping,
            validation=validation,
            projection_envelope=projection_envelope,
            relationship_projection_envelope=relationship_projection_envelope,
            resolved_relationship_mappings=resolved_relationship_mappings,
            result=result,
            progress_callback=progress,
            drain_batch=drain_batch,
            latest_rows=latest_rows,
        )


def _compile(
    *,
    rows: RowSource,
    mapping: TabularOntologyMapping,
    validation: MappingValidation,
    projection_envelope: ProjectionEnvelope,
    relationship_projection_envelope: ProjectionEnvelope,
    resolved_relationship_mappings: list[_ResolvedRelationshipMapping],
    result: MaterializedRows,
    progress_callback: Callable[[str, int | None, int | None], None],
    drain_batch: Callable[[MaterializedRows], None] | None,
    latest_rows: LatestRowSelection = EMPTY_SELECTION,
) -> bool:
    scratch = result.scratch
    assert scratch is not None
    progress_callback("preparing_relationship_records", None, None)
    required = _required_columns(validation, resolved_relationship_mappings)
    started = start_stage()
    source_started = start_stage()
    store = NativeReductionStore(rows, required, materialize=False, disk_backed=True)
    try:
        execute_native(
            store,
            NativeOperation.RELATIONSHIP_SOURCE_SPOOL,
            "CREATE TABLE lodge_materialized_source AS SELECT * FROM lodge_source",
        )
        store.release_registered_source()
        execute_native(
            store,
            NativeOperation.RELATIONSHIP_SOURCE_SPOOL_FINALIZE,
            "ALTER TABLE lodge_materialized_source RENAME TO lodge_source",
        )
        rows.record_runtime(
            "runtime.relationship_source_spool_native", source_started, items=rows.count
        )
        if not _supported_join_types(store, validation, resolved_relationship_mappings):
            raise RuntimeError("native relationship source has an unsupported physical join type")
        progress_callback("matching_relationship_sources", None, None)
        dimension_started = start_stage()
        source_entities = native_relationship_dimensions.create_source_entities(
            store,
            scratch=scratch,
            mapping=mapping,
            identity_columns=validation.identity_columns,
            row_filter_keys=tuple(validation.row_filter),
            deduped_entity_source=validation.relationships_from_every_source_row,
            projection_envelope=relationship_projection_envelope,
            source_rows=rows,
        )
        rows.record_runtime(
            "runtime.relationship_source_dimension",
            dimension_started,
            items=source_entities,
        )
        progress_callback("checking_relationship_source_coverage", None, None)
        _validate_source_coverage(store, validation)
        for ordinal, resolved in enumerate(resolved_relationship_mappings):
            progress_callback("matching_relationship_targets", None, None)
            if resolved.join_targets is None:
                native_relationship_dimensions.create_targets(
                    store,
                    ordinal=ordinal,
                    resolved=resolved,
                    result=result,
                    projection_envelope=relationship_projection_envelope,
                    source_rows=rows,
                )
            else:
                native_relationship_dimensions.create_join_targets(
                    store,
                    ordinal=ordinal,
                    resolved=resolved,
                    source_rows=rows,
                )
            progress_callback(
                "linking_relationship_records", ordinal, len(resolved_relationship_mappings)
            )
            join_started = start_stage()
            superseded_rows = register_superseded_rows(
                store, ordinal=ordinal, positions=latest_rows.superseded_positions(ordinal)
            )
            observations = _compile_mapping(
                store,
                ordinal=ordinal,
                resolved=resolved,
                mapping=mapping,
                validation=validation,
                relationship_projection_envelope=relationship_projection_envelope,
                superseded_rows=superseded_rows,
            )
            record_native_unresolved_targets(
                store,
                ordinal=ordinal,
                resolved=resolved,
                validation=validation,
                result=result,
                superseded_rows=superseded_rows,
            )
            rows.record_runtime(
                "runtime.relationship_join_and_uuid_native",
                join_started,
                items=observations,
            )
        progress_callback("checking_relationship_values", None, None)
        observations = _validate_observations(store)
        rows.record_event("runtime.relationship_native_observations", items=observations)
        bundle_count = _drain_bundles(
            store,
            result=result,
            mapping=mapping,
            projection_envelope=projection_envelope,
            relationship_projection_envelope=relationship_projection_envelope,
            drain_batch=drain_batch,
            source_rows=rows,
            progress_callback=progress_callback,
        )
        if observations > 0 and bundle_count == 0:
            raise RuntimeError("native relationship observations produced no bundle rows")
        result.row_count = rows.count
        if progress_callback is not None:
            progress_callback("projecting_relationships", rows.count, rows.count)
        rows.record_runtime("runtime.relationship_compile_native", started, items=rows.count)
        rows.record_event("runtime.relationship_native_bundle_rows", items=bundle_count)
        return True
    except BaseException:
        rows.record_runtime(
            "runtime.relationship_compile_native_failure", started, items=rows.count
        )
        raise
    finally:
        store.close()


def _required_columns(
    validation: MappingValidation, resolved: Sequence[_ResolvedRelationshipMapping]
) -> list[str]:
    columns = list(validation.identity_columns)
    for item in resolved:
        if item.join_targets is None:
            columns.extend(str(column) for column in item.relationship["source_columns"])
        if item.join_targets is None:
            columns.extend(relationship_interval_columns(item.relationship))
    if validation.time_series_timestamp_column:
        columns.append(validation.time_series_timestamp_column)
    return list(dict.fromkeys(columns))


def _supported_join_types(
    store: NativeReductionStore,
    validation: MappingValidation,
    resolved: Sequence[_ResolvedRelationshipMapping],
) -> bool:
    columns = [*validation.identity_columns]
    for item in resolved:
        if item.join_targets is None:
            columns.extend(item.relationship["source_columns"])
    return all(store.column_type(column) in _PRIMITIVE_TYPES for column in columns)


def _validate_source_coverage(store: NativeReductionStore, validation: MappingValidation) -> None:
    joins = join_columns("source", "entity", validation.identity_columns)
    valid = valid_identity(
        "source", validation.identity_columns, validation.allow_blank_identity_values, store
    )
    missing = int(
        execute_native(
            store,
            NativeOperation.RELATIONSHIP_SOURCE_COVERAGE,
            "SELECT count(*) FROM lodge_source source "
            f"LEFT JOIN lodge_source_entities entity ON {joins} "
            f"WHERE {valid} AND entity.row_key IS NULL",
        ).fetchone()[0]
    )
    if missing:
        raise RuntimeError(f"{missing} aggregate source rows have no materialized entity")


def _compile_mapping(
    store: NativeReductionStore,
    *,
    ordinal: int,
    resolved: _ResolvedRelationshipMapping,
    mapping: TabularOntologyMapping,
    validation: MappingValidation,
    relationship_projection_envelope: ProjectionEnvelope,
    superseded_rows: str | None = None,
) -> int:
    rel = resolved.relationship
    is_join = resolved.join_targets is not None
    shape = native_mapping_join(
        store,
        ordinal=ordinal,
        resolved=resolved,
        validation=validation,
        superseded_rows=superseded_rows,
    )
    relationship_id = uuid5_sql(
        EDGE_NAMESPACE,
        concat_name(
            str(relationship_projection_envelope.tenant_id or ""),
            str(mapping.project_id),
            str(relationship_projection_envelope.project_branch_id or "main"),
            "cast(entity.source_entity_id AS VARCHAR)",
            "cast(target.target_entity_id AS VARCHAR)",
            sql_literal(str(rel["relationship_type"])),
        ),
    )
    evidence_id = uuid5_sql(
        EVIDENCE_NAMESPACE,
        concat_name(
            f"cast({relationship_id} AS VARCHAR)",
            str(mapping.id),
            "entity.row_key",
            ",".join(str(column) for column in rel["source_columns"]),
        ),
    )
    scope = branch_scope_id(relationship_projection_envelope.project_branch_id)
    bundle_id = uuid5_sql(
        BUNDLE_NAMESPACE, concat_name(str(scope), str(mapping.id), "entity.row_key")
    )
    if is_join:
        valid_from = (
            "CASE WHEN target.valid_from_us IS NULL THEN NULL ELSE "
            "make_timestamp(target.valid_from_us) AT TIME ZONE 'UTC' END"
        )
        valid_to = (
            "CASE WHEN target.valid_to_us IS NULL THEN NULL ELSE "
            "make_timestamp(target.valid_to_us) AT TIME ZONE 'UTC' END"
        )
        invalid = "false"
    else:
        valid_from, valid_to, invalid = relationship_interval(store, validation, rel)
    append = (
        "CREATE TABLE lodge_relationship_observations AS"
        if ordinal == 0
        else "INSERT INTO lodge_relationship_observations"
    )
    written = execute_native(
        store,
        NativeOperation.RELATIONSHIP_OBSERVATIONS_BUILD,
        f"""
        {append}
        SELECT entity.row_key, entity.source_entity_id, target.target_entity_id,
               {relationship_id} AS relationship_id, {evidence_id} AS evidence_id,
               {bundle_id} AS bundle_id, {ordinal}::SMALLINT AS mapping_ordinal,
               {valid_from} AS valid_from, {valid_to} AS valid_to,
               ({invalid}) AS invalid
        FROM {shape.source_relation} source
        JOIN lodge_source_entities entity ON {shape.entity_join}
        JOIN {shape.target_table} target ON {shape.target_join}
        WHERE {shape.target_present}
        """,
    ).fetchone()
    return int(written[0])


def _validate_observations(store: NativeReductionStore) -> int:
    observations, invalid_count = execute_native(
        store,
        NativeOperation.RELATIONSHIP_OBSERVATIONS_VALIDATE,
        """
            SELECT count(*), count(*) FILTER (WHERE invalid IS DISTINCT FROM FALSE)
            FROM lodge_relationship_observations
        """,
    ).fetchone()
    if invalid_count:
        raise RuntimeError(
            f"{invalid_count} relationship observations contain invalid valid-time values"
        )
    return int(observations)


def _drain_bundles(
    store: NativeReductionStore,
    *,
    result: MaterializedRows,
    mapping: TabularOntologyMapping,
    projection_envelope: ProjectionEnvelope,
    relationship_projection_envelope: ProjectionEnvelope,
    drain_batch: Callable[[MaterializedRows], None] | None,
    source_rows: RowSource,
    progress_callback: Callable[[str, int | None, int | None], None],
) -> int:
    now = datetime.now(UTC)
    progress_callback("consolidating_relationship_values", None, None)
    fold_started = start_stage()
    execute_native(
        store,
        NativeOperation.RELATIONSHIP_BUNDLE_FOLD,
        """
        CREATE TABLE lodge_relationship_observations_folded AS
        SELECT row_key, source_entity_id, bundle_id, relationship_id, target_entity_id,
               evidence_id, mapping_ordinal, min(valid_from) AS valid_from,
               max(valid_to) AS valid_to
        FROM lodge_relationship_observations
        WHERE invalid IS FALSE
        GROUP BY ALL
    """,
    )
    source_rows.record_runtime("runtime.relationship_bundle_fold_native", fold_started, items=0)
    progress_callback("saving_relationship_observations", 0, None)
    drain_started = start_stage()
    cursor = execute_native(
        store,
        NativeOperation.RELATIONSHIP_BUNDLE_DRAIN,
        """
        SELECT row_key, source_entity_id, bundle_id, relationship_id, target_entity_id,
               evidence_id, mapping_ordinal, valid_from, valid_to
        FROM lodge_relationship_observations_folded
        ORDER BY row_key, source_entity_id, bundle_id, mapping_ordinal, relationship_id
    """,
    )
    bundle_count = 0
    current_key: tuple[object, object, object] | None = None
    bundle: dict[str, Any] | None = None
    pending_observations = 0
    drained_observations = 0

    def emit() -> None:
        nonlocal bundle
        if bundle is not None:
            result.pending_tabular_relationship_bundle_values.append(bundle)
            bundle = None

    def flush() -> None:
        nonlocal pending_observations, drained_observations
        emit()
        if drain_batch is None:
            raise RuntimeError("native relationship drain requires a batch callback")
        drain_batch(result)
        drained_observations += pending_observations
        pending_observations = 0
        progress_callback("saving_relationship_observations", drained_observations, None)

    with iter_native_batches(
        cursor, NativeOperation.RELATIONSHIP_BUNDLE_DRAIN, batch_size=_PAGE
    ) as batches:
        for batch in batches:
            source_rows.probe()
            page = batch.to_pylist()
            for row in page:
                key = (row["row_key"], row["source_entity_id"], row["bundle_id"])
                if current_key != key:
                    emit()
                    current_key = key
                    bundle_count += 1
                if bundle is None:
                    bundle = new_relationship_bundle_value(
                        tenant_id=relationship_projection_envelope.tenant_id,
                        project_id=mapping.project_id,
                        project_branch_id=relationship_projection_envelope.project_branch_id,
                        mapping_id=mapping.id,
                        projection_run_id=projection_envelope.run_id,
                        relationship_projection_run_id=relationship_projection_envelope.run_id,
                        source_entity_id=row["source_entity_id"],
                        row_key=row["row_key"],
                    )
                    bundle.update(
                        {
                            "branch_scope_id": branch_scope_id(
                                relationship_projection_envelope.project_branch_id
                            ),
                            "bundle_id": row["bundle_id"],
                            "created_at": now,
                            "updated_at": now,
                        }
                    )
                assert bundle is not None
                append_relationship_bundle_observation(
                    bundle,
                    relationship_id=row["relationship_id"],
                    target_entity_id=row["target_entity_id"],
                    evidence_id=row["evidence_id"],
                    mapping_ordinal=row["mapping_ordinal"],
                    valid_from=row["valid_from"],
                    valid_to=row["valid_to"],
                )
                result.pending_relationship_ids.add(row["relationship_id"])
                result.observe_relationship_id(row["relationship_id"])
                pending_observations += 1
                if pending_observations >= _PAGE:
                    flush()
    emit()
    if pending_observations and drain_batch is not None:
        flush()
    source_rows.record_runtime(
        "runtime.relationship_bundle_drain_native", drain_started, items=bundle_count
    )
    return bundle_count


__all__ = ["compile_native_aggregate_relationship_rows"]
