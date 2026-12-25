"""Copy a completed preparation from an identically scoped failed attempt."""

from __future__ import annotations

import uuid
from collections.abc import Callable

from sqlalchemy import func, select, text
from sqlmodel import Session, col

from backend.core.runtime.sessions import apply_run_timeouts
from backend.models.tables.tabular_materialization_scratch import TabularMaterializationPreparedRow
from backend.models.tables.tabular_ontology import (
    TabularMaterializationPreparationCursor,
    TabularOntologyMaterializationRun,
)
from backend.modules.ontology.projection.materialization_run_kind import MATERIALIZATION_RUN_KIND
from backend.modules.ontology.tabular_mapping.materialization.progress import (
    ProgressCallback,
    report_progress,
)

_PAGE_ROWS = 5_000


class IncompletePreparedRetry(RuntimeError):
    """A published cache lost rows and must be recomputed from its source."""


def copy_failed_preparation(
    session: Session,
    *,
    run: TabularOntologyMaterializationRun,
    cursor: TabularMaterializationPreparationCursor,
    source_transaction_id: uuid.UUID | None,
    phase_checkpoint: Callable[[], None],
    progress_callback: ProgressCallback | None,
) -> int | None:
    """Reuse immutable inputs, never another attempt's output-completion state.

    Copy each page into the new run's ledger so cleanup of the failed run
    cannot invalidate the retry after publication. Missing pages fail closed;
    the new cursor stays incomplete and generation retirement reclaims them.
    """
    if source_transaction_id is None or run.source_transaction_id != source_transaction_id:
        return None
    report_progress(progress_callback, "checking_prepared_rows", 0, None)
    with Session(bind=session.get_bind().engine) as source_guard:
        apply_run_timeouts(source_guard, MATERIALIZATION_RUN_KIND)
        source_guard.execute(
            text("SELECT set_config('application_name', :name, true)"),
            {"name": f"materialization:{run.id}:prep_check"},
        )
        return _copy_guarded_preparation(
            session, source_guard, run, cursor, phase_checkpoint, progress_callback
        )


def _copy_guarded_preparation(
    session: Session,
    source_guard: Session,
    run: TabularOntologyMaterializationRun,
    cursor: TabularMaterializationPreparationCursor,
    phase_checkpoint: Callable[[], None],
    progress_callback: ProgressCallback | None,
) -> int | None:
    # The reaper locks this same run FOR NO KEY UPDATE SKIP LOCKED. Keep
    # its source generation pinned across destination page commits.
    prior = source_guard.scalar(
        select(TabularMaterializationPreparationCursor)
        .join(
            TabularOntologyMaterializationRun,
            col(TabularOntologyMaterializationRun.id)
            == col(TabularMaterializationPreparationCursor.run_id),
        )
        .where(
            col(TabularOntologyMaterializationRun.id) != run.id,
            col(TabularOntologyMaterializationRun.status) == "failed",
            col(TabularOntologyMaterializationRun.lease_token).is_(None),
            col(TabularOntologyMaterializationRun.tenant_id).is_not_distinct_from(run.tenant_id),
            col(TabularOntologyMaterializationRun.project_id) == run.project_id,
            col(TabularOntologyMaterializationRun.project_branch_id).is_not_distinct_from(
                run.project_branch_id
            ),
            col(TabularOntologyMaterializationRun.mapping_id) == run.mapping_id,
            col(TabularOntologyMaterializationRun.datatable_id) == run.datatable_id,
            col(TabularOntologyMaterializationRun.source_transaction_id)
            == run.source_transaction_id,
            col(TabularMaterializationPreparationCursor.preparation_complete).is_(True),
            col(TabularMaterializationPreparationCursor.aggregation) == cursor.aggregation,
            col(TabularMaterializationPreparationCursor.stream_fingerprint)
            == cursor.stream_fingerprint,
            col(TabularMaterializationPreparationCursor.head_row_keys_checksum)
            == cursor.head_row_keys_checksum,
            col(TabularMaterializationPreparationCursor.prepared_row_count) >= 0,
        )
        .order_by(col(TabularMaterializationPreparationCursor.updated_at).desc())
        .limit(1)
        .with_for_update(read=True, skip_locked=True, of=TabularOntologyMaterializationRun)
    )
    if prior is None:
        return None
    prior_run_id, prior_generation, count = prior.run_id, prior.generation, prior.prepared_row_count
    row = TabularMaterializationPreparedRow
    actual_count, payload_count, first, last = source_guard.execute(
        select(
            func.count(),
            func.count(col(row.payload)),
            func.min(col(row.ordinal)),
            func.max(col(row.ordinal)),
        ).where(col(row.run_id) == prior_run_id, col(row.generation) == prior_generation)
    ).one()
    if (
        actual_count != count
        or payload_count != count
        or (count and (first != 0 or last != count - 1))
    ):
        raise IncompletePreparedRetry("failed-attempt prepared row ledger is incomplete")
    destination_run_id, destination_generation = cursor.run_id, cursor.generation
    for start in range(0, count, _PAGE_ROWS):
        end = min(start + _PAGE_ROWS, count)
        report_progress(progress_callback, "reusing_prepared_rows", start, count)
        copied = session.execute(
            text(
                """
                WITH copied AS (
                    INSERT INTO tabular_materialization_prepared_rows
                        (run_id, generation, ordinal, source_position, payload)
                    SELECT :run_id, :generation, ordinal, NULL, payload
                    FROM tabular_materialization_prepared_rows
                    WHERE run_id = :prior_run_id AND generation = :prior_generation
                      AND ordinal >= :start AND ordinal < :end AND payload IS NOT NULL
                    RETURNING 1
                ) SELECT count(*) FROM copied
                """
            ),
            {
                "run_id": destination_run_id,
                "generation": destination_generation,
                "prior_run_id": prior_run_id,
                "prior_generation": prior_generation,
                "start": start,
                "end": end,
            },
        ).scalar_one()
        if copied != end - start:
            raise IncompletePreparedRetry("failed-attempt prepared row ledger is incomplete")
        phase_checkpoint()
    report_progress(progress_callback, "reusing_prepared_rows", count, count)
    return count
