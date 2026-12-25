"""Narrow, progress-aware loading of relationship join tables."""

from __future__ import annotations

import uuid
from time import perf_counter, process_time
from typing import Any

from sqlmodel import Session, col, select

from backend.core.tables.storage.tiered_read import TieredReadError
from backend.models.tables.data_tables import DataTable
from backend.modules.ontology.tabular_mapping.common import (
    MappingValidationError,
    _ensure_same_tabular_scope,
)
from backend.modules.ontology.tabular_mapping.materialization.join_targets import JoinTargetStore
from backend.modules.ontology.tabular_mapping.materialization.progress import (
    ProgressCallback,
    record_stage_timing,
    report_progress,
)
from backend.modules.ontology.tabular_mapping.valid_time import relationship_interval_columns


def open_join_target_store(
    session: Session,
    *,
    mapping_project_id: uuid.UUID,
    mapping_tenant_id: uuid.UUID | None,
    relationships: dict[int, dict[str, Any]],
    progress_callback: ProgressCallback | None = None,
    stage_timings_sec: dict[str, float] | None = None,
) -> JoinTargetStore:
    """Read each join table once, selecting only required columns."""
    from backend.modules.ontology.tabular_mapping.materialization import input_plan

    rel_indexes_by_table: dict[uuid.UUID, list[int]] = {}
    for rel_index, rel in relationships.items():
        if rel.get("join_table_id"):
            rel_indexes_by_table.setdefault(uuid.UUID(str(rel["join_table_id"])), []).append(
                rel_index
            )

    store = JoinTargetStore(relationships)
    try:
        for join_table_id, rel_indexes in rel_indexes_by_table.items():
            join_table = session.scalars(
                select(DataTable).where(
                    col(DataTable.id) == join_table_id,
                    col(DataTable.project_id) == mapping_project_id,
                    col(DataTable.tenant_id).is_not_distinct_from(mapping_tenant_id),
                )
            ).one_or_none()
            if join_table is None or join_table.archived_at is not None:
                raise MappingValidationError(
                    f"relationship join table {str(join_table_id)!r} was not found"
                )
            _ensure_same_tabular_scope(
                source_project_id=mapping_project_id,
                source_tenant_id=mapping_tenant_id,
                target_project_id=join_table.project_id,
                target_tenant_id=join_table.tenant_id,
                label="relationship join table",
            )
            _load_join_table(
                session,
                store=store,
                join_table=join_table,
                rel_indexes=rel_indexes,
                relationships=relationships,
                progress_callback=progress_callback,
                stage_timings_sec=stage_timings_sec,
                open_row_stream=input_plan.open_row_stream,
            )
    except BaseException:
        store.close()
        raise
    return store


def _load_join_table(
    session: Session,
    *,
    store: JoinTargetStore,
    join_table: DataTable,
    rel_indexes: list[int],
    relationships: dict[int, dict[str, Any]],
    progress_callback: ProgressCallback | None,
    stage_timings_sec: dict[str, float] | None,
    open_row_stream: Any,
) -> None:
    stage_started = perf_counter()
    cpu_started = process_time()
    seen = 0
    report_progress(progress_callback, "loading_relationship_join_rows", 0, join_table.row_count)
    try:
        with open_row_stream(session, join_table, limit=None) as join_stream:
            store.record_input_snapshot(join_table.id, join_stream.snapshot_token)
            if join_stream.iter_columns is None:
                raise MappingValidationError(
                    f"relationship join table {join_table.display_name!r} "
                    "does not support narrow reads"
                )
            required_columns = list(
                dict.fromkeys(
                    column
                    for rel_index in rel_indexes
                    for column in _join_columns(relationships[rel_index])
                )
            )
            for batch in join_stream.iter_columns(required_columns):
                store.add_join_column_rows(rel_indexes, required_columns, batch)
                seen += len(batch)
                report_progress(
                    progress_callback,
                    "loading_relationship_join_rows",
                    seen,
                    join_table.row_count,
                )
    except TieredReadError as exc:
        raise MappingValidationError(
            f"relationship join table {join_table.display_name!r} could not be read: {exc}"
        ) from exc
    if stage_timings_sec is not None:
        record_stage_timing(
            stage_timings_sec,
            "relationship_join_table_scan",
            stage_started,
            cpu_started_at=cpu_started,
            items=seen,
        )


def _join_columns(rel: dict[str, Any]) -> list[str]:
    return [
        *rel["join_source_columns"],
        *rel["join_target_columns"],
        *relationship_interval_columns(rel),
    ]


__all__ = ["open_join_target_store"]
