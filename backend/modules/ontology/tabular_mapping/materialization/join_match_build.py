"""Build or replay the pre-hydration match store for true relationship joins."""

from __future__ import annotations

import uuid
from collections.abc import Callable, Sequence

from sqlmodel import Session

from backend.models.tables.data_tables import DataTable
from backend.models.tables.tabular_ontology import (
    TabularOntologyMapping,
    TabularOntologyMaterializationRun,
)
from backend.modules.ontology.tabular_mapping.materialization.join_match_resume import (
    prepare_or_replay_join_matches,
)
from backend.modules.ontology.tabular_mapping.materialization.join_target_loader import (
    open_join_target_store,
)
from backend.modules.ontology.tabular_mapping.materialization.join_targets import JoinTargetStore
from backend.modules.ontology.tabular_mapping.materialization.progress import (
    ProgressCallback,
    record_stage_timing,
    report_progress,
    start_stage,
)
from backend.modules.ontology.tabular_mapping.materialization.row_source import RowSource
from backend.modules.ontology.tabular_mapping.materialization.run_scratch import RunScratch


def open_prepared_join_target_store(
    session: Session,
    *,
    run: TabularOntologyMaterializationRun | None,
    source_mapping: TabularOntologyMapping | None,
    source_datatable: DataTable | None,
    target_mappings: Sequence[tuple[int, TabularOntologyMapping]],
    relationships: dict[int, dict],
    rows: RowSource,
    scratch: RunScratch | None,
    phase_checkpoint: Callable[[], None] | None,
    project_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
    progress_callback: ProgressCallback | None,
    stage_timings_sec: dict[str, float] | None,
) -> JoinTargetStore:
    def build_store() -> JoinTargetStore:
        store = open_join_target_store(
            session,
            mapping_project_id=project_id,
            mapping_tenant_id=tenant_id,
            relationships=relationships,
            progress_callback=progress_callback,
            stage_timings_sec=stage_timings_sec,
        )
        try:
            _scan_source_rows(
                rows,
                join_store=store,
                progress_callback=progress_callback,
                stage_timings_sec=stage_timings_sec,
            )
            return store
        except BaseException:
            store.close()
            raise

    return prepare_or_replay_join_matches(
        session,
        run=run,
        source_mapping=source_mapping,
        source_datatable=source_datatable,
        target_mappings=target_mappings,
        relationships=relationships,
        rows=rows,
        scratch=scratch,
        phase_checkpoint=phase_checkpoint,
        build_store=build_store,
        progress_callback=progress_callback,
        stage_timings_sec=stage_timings_sec,
    )


def _scan_source_rows(
    rows: RowSource,
    *,
    join_store: JoinTargetStore,
    progress_callback: ProgressCallback | None,
    stage_timings_sec: dict[str, float] | None,
) -> None:
    """Decode only join-key columns and normalize each shared plan once."""

    join_groups: dict[tuple[str, ...], list[int]] = {}
    for rel_index, spec in join_store.specs.items():
        if spec.join_source_columns:
            join_groups.setdefault(tuple(spec.source_columns), []).append(rel_index)
    required_columns = tuple(dict.fromkeys(column for columns in join_groups for column in columns))
    positions = {column: index for index, column in enumerate(required_columns)}
    stage_started = start_stage()
    report_progress(progress_callback, "loading_relationship_source_keys", 0, rows.count)
    for row_index, values in enumerate(rows.iter_columns(required_columns)):
        for source_columns, rel_indexes in join_groups.items():
            join_store.add_source_key(
                rel_indexes,
                row_index,
                [values[positions[column]] for column in source_columns],
            )
        if row_index and row_index % 25_000 == 0:
            report_progress(
                progress_callback, "loading_relationship_source_keys", row_index, rows.count
            )
    report_progress(progress_callback, "loading_relationship_source_keys", rows.count, rows.count)
    if stage_timings_sec is not None:
        record_stage_timing(
            stage_timings_sec,
            "relationship_source_key_scan",
            stage_started,
            items=rows.count,
        )
    stage_started = start_stage()
    report_progress(progress_callback, "building_relationship_join_targets", 0, None)
    join_store.build(
        cancellation_probe=(
            lambda: report_progress(
                progress_callback, "building_relationship_join_targets", 0, None
            )
        )
        if progress_callback is not None
        else None
    )
    join_store.set_cancellation_probe(
        (
            lambda: report_progress(
                progress_callback, "streaming_relationship_join_targets", None, None
            )
        )
        if progress_callback is not None
        else None
    )
    report_progress(progress_callback, "building_relationship_join_targets", 1, 1)
    if stage_timings_sec is not None:
        record_stage_timing(
            stage_timings_sec,
            "relationship_join_build",
            stage_started,
        )


__all__ = ["open_prepared_join_target_store"]
