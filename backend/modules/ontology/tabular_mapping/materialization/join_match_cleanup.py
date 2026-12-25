"""Bounded deletion of invalid durable join-match generations."""

from __future__ import annotations

import uuid
from collections.abc import Callable

from sqlalchemy import text
from sqlmodel import Session

from backend.modules.ontology.tabular_mapping.materialization.progress import (
    ProgressCallback,
    add_stage_sample,
    record_stage_timing,
    report_progress,
    start_stage,
)

_DELETE_PAGE_ROWS = 5_000


def delete_join_match_generation(
    session: Session,
    *,
    run_id: uuid.UUID,
    generation: uuid.UUID,
    phase_checkpoint: Callable[[], None],
    progress_callback: ProgressCallback | None,
    stage_timings_sec: dict[str, float] | None,
) -> None:
    """Drain one invalid generation in committed, observable pages."""

    started = start_stage()
    deleted = 0
    while True:
        report_progress(
            progress_callback,
            "discarding_relationship_join_matches",
            deleted,
            None,
        )
        sql_started = start_stage()
        result = session.execute(
            text(
                """
                DELETE FROM tabular_materialization_prepared_join_matches match
                WHERE match.ctid IN (
                    SELECT candidate.ctid
                    FROM tabular_materialization_prepared_join_matches candidate
                    WHERE candidate.run_id = :run_id AND candidate.generation = :generation
                    LIMIT :page_rows
                )
                """
            ),
            {
                "run_id": run_id,
                "generation": generation,
                "page_rows": _DELETE_PAGE_ROWS,
            },
        )
        count = max(int(getattr(result, "rowcount", 0) or 0), 0)
        _record_page(
            stage_timings_sec,
            "relationship_join_match_discard.sql_delete_page",
            sql_started,
            count,
        )
        if not count:
            break
        deleted += count
        commit_started = start_stage()
        phase_checkpoint()
        _record_page(
            stage_timings_sec,
            "relationship_join_match_discard.commit_page",
            commit_started,
            count,
        )
        report_progress(progress_callback, "discarding_relationship_join_matches", deleted, None)
    if stage_timings_sec is not None:
        record_stage_timing(
            stage_timings_sec,
            "relationship_join_match_discard",
            started,
            items=deleted,
        )


def _record_page(
    timings: dict[str, float] | None,
    stage: str,
    started: float,
    items: int,
) -> None:
    if timings is not None:
        add_stage_sample(timings, stage, started, items=items)


__all__ = ["delete_join_match_generation"]
