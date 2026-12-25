"""Progress helpers for source-defined semantic stress fixtures."""

from __future__ import annotations

import time
from collections.abc import Callable
from typing import Any

from backend.models.tables.tabular_ontology import TabularOntologyMaterializationRun
from backend.modules.ontology.e2e_scale.progress import (
    ScaleProgressCallback,
    emit_progress,
)


def timed_semantic_stage(
    stage_timings_sec: dict[str, float],
    *,
    progress_callback: ScaleProgressCallback | None,
    semantic_stage: str,
    action: Callable[[], Any],
    completion_payload: Callable[[Any], dict[str, Any]] | None = None,
) -> Any:
    emit_progress(
        progress_callback,
        stage="semantic_fact_lift_stage",
        status="started",
        semantic_stage=semantic_stage,
    )
    started_at = time.perf_counter()
    try:
        result = action()
    except Exception as exc:
        duration_sec = _elapsed_sec(started_at)
        stage_timings_sec[semantic_stage] = duration_sec
        emit_progress(
            progress_callback,
            stage="semantic_fact_lift_stage",
            status="failed",
            semantic_stage=semantic_stage,
            duration_sec=duration_sec,
            error=str(exc),
        )
        raise

    duration_sec = _elapsed_sec(started_at)
    stage_timings_sec[semantic_stage] = duration_sec
    payload = completion_payload(result) if completion_payload is not None else {}
    emit_progress(
        progress_callback,
        stage="semantic_fact_lift_stage",
        status="completed",
        semantic_stage=semantic_stage,
        duration_sec=duration_sec,
        **payload,
    )
    return result


def materialization_run_progress_payload(
    run: TabularOntologyMaterializationRun,
) -> dict[str, Any]:
    return {
        "run_id": str(run.id),
        "materialization_status": run.status,
        "row_count": run.row_count,
        "entity_count": run.entity_count,
        "relationship_count": run.relationship_count,
        "failed_row_count": run.failed_row_count,
    }


def _elapsed_sec(started_at: float) -> float:
    return round(time.perf_counter() - started_at, 3)


__all__ = [
    "materialization_run_progress_payload",
    "timed_semantic_stage",
]
