"""Finalize row-derived outputs with live stage attribution."""

from __future__ import annotations

from typing import Any

from sqlmodel import Session

from backend.modules.ontology.tabular_mapping.materialization.progress import (
    PhaseCheckpoint,
    ProgressCallback,
    record_stage_timing,
    report_progress,
    start_stage,
)
from backend.modules.ontology.tabular_mapping.materialization.projection_refresh import (
    refresh_changed_entity_projection_columns,
)
from backend.modules.ontology.tabular_mapping.materialization.provenance import (
    write_tabular_entity_lineage_from_contributions,
)
from backend.modules.ontology.tabular_mapping.materialization.state import MaterializedRows
from backend.modules.ontology.tabular_mapping.materialization.unique_identity_delta import (
    record_identity_certificate,
)


def finalize_post_row_outputs(
    session: Session,
    *,
    batch_writer: Any,
    row_result: MaterializedRows,
    projection_envelope: Any,
    run: Any,
    entity_type: str,
    lineage_emitter: Any,
    progress_callback: ProgressCallback | None,
    phase_checkpoint: PhaseCheckpoint | None,
    stage_timings_sec: dict[str, float],
    source_observations: int | None = None,
) -> None:
    """Run the potentially long post-row statements under visible stages."""

    # Reconcile source buckets only in the terminal transaction.  A late
    # graph/profile failure must leave the prior published coverage intact.
    report_progress(
        progress_callback,
        "time_series_source_refs.deferred_until_completion",
        0,
        row_result.row_count,
    )
    report_progress(
        progress_callback,
        "time_series_source_refs.deferred_until_completion",
        row_result.row_count,
        row_result.row_count,
    )
    report_progress(progress_callback, "relationship_bundle_finalize", 0, None)
    batch_writer.finalize_relationship_bundles(row_result)
    report_progress(progress_callback, "relationship_bundle_finalize", 1, 1)

    stage_started = start_stage()
    report_progress(progress_callback, "entity_projection_columns", 0, row_result.entity_count)
    refresh_changed_entity_projection_columns(
        session,
        row_result=row_result,
        projection_envelope=projection_envelope,
    )
    record_stage_timing(
        stage_timings_sec,
        "entity_projection_columns",
        stage_started,
        items=row_result.entity_count,
    )
    report_progress(
        progress_callback,
        "entity_projection_columns",
        row_result.entity_count,
        row_result.entity_count,
    )
    if batch_writer.defer_entity_lineage:
        if row_result.scratch is None:
            raise RuntimeError("deferred entity lineage requires the observed output ledger")
        stage_started = start_stage()
        report_progress(progress_callback, "entity_lineage_write", 0, row_result.entity_count)
        write_tabular_entity_lineage_from_contributions(
            session,
            run=run,
            entity_type=entity_type,
            emitter=lineage_emitter,
            generation=row_result.scratch.generation,
            progress=lambda checked, total: report_progress(
                progress_callback, "entity_lineage_write", checked, total
            ),
        )
        record_stage_timing(
            stage_timings_sec,
            "entity_lineage_write",
            stage_started,
            items=row_result.entity_count,
        )
        report_progress(
            progress_callback,
            "entity_lineage_write",
            row_result.entity_count,
            row_result.entity_count,
        )
    record_identity_certificate(
        session, run, batch_writer.validation, row_result, source_observations
    )
    batch_writer.persist_stage_timings()
    if phase_checkpoint is not None:
        stage_started = start_stage()
        phase_checkpoint()
        record_stage_timing(
            stage_timings_sec,
            "phase_commit.post_row_finalize",
            stage_started,
            items=row_result.entity_count,
        )


__all__ = ["finalize_post_row_outputs"]
