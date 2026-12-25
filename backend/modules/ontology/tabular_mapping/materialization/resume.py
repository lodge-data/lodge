"""Attempt-level resume for the tabular materialization row loop.

A killed worker's run is requeued as the SAME run row, and every attempt used
to restart from row zero. The row loop's outputs are committed at fenced
phase boundaries (``MaterializedRowBatchWriter.drain``), so the committed
prefix is durable and re-materializing it is pure waste at production scale.

This module records how far the committed prefix reaches (a one-row cursor
per run, written atomically with each batch) and, on the next attempt of the
same run, reopens the run-scoped scratch prefix committed with those outputs
so the stream can resume mid-way. The accumulators cannot simply start empty:
``cleanup_stale_materialized_outputs`` archives every prior entity whose row
key the run did not "see", so a missing scratch prefix invalidates the cursor
and forces a safe full restart.

Resume is refused -- cursor deleted, full restart, the pre-cursor behavior
-- whenever any of the following does not hold:

- reducing aggregations have a published run-scoped preparation ledger;
- the stream fingerprint matches (same live transaction, mapping version,
  identity columns, schema);
- the order guard matches (the stream's first rows hash to the same row
  keys as when the cursor was first written);
- the cursor's projection run belongs to this materialization run;
- the run-scoped scratch prefix still exists (an unlogged scratch table is
  truncated after a PostgreSQL crash, in which case a full rerun is required).

Valid-time interval behavior is identical across uninterrupted and resumed
runs: scratch records exactly which edges the committed prefix already
stamped, so a suffix repeat widens while a suffix-first edge replaces stale
prior-run bounds.
"""

from __future__ import annotations

import hashlib
import logging
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field
from itertools import islice

from sqlalchemy import delete
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlmodel import Session, col

from backend.models.base import utcnow
from backend.models.tables.data_tables import DataTable
from backend.models.tables.tabular_ontology import (
    TabularMaterializationRunCursor,
    TabularOntologyMapping,
    TabularOntologyMaterializationRun,
)
from backend.modules.ontology.projection.contract import ProjectionEnvelope
from backend.modules.ontology.projection.materialization_baseline import (
    semantic_materialization_options,
)
from backend.modules.ontology.projection.materialization_semantics import (
    RELATIONSHIP_IDENTITY_CONTRACT,
)
from backend.modules.ontology.tabular_mapping.common import (
    MappingValidation,
    _json_hash,
    schema_fingerprint,
)
from backend.modules.ontology.tabular_mapping.materialization.keys import _safe_row_key
from backend.modules.ontology.tabular_mapping.materialization.row_source import RowSource
from backend.modules.ontology.tabular_mapping.materialization.run_scratch import (
    KIND_ENTITY_KEY,
    KIND_RELATIONSHIP_KEY,
    RunScratch,
)
from backend.modules.ontology.tabular_mapping.materialization.state import MaterializedRows

logger = logging.getLogger(__name__)

#: Rows whose keys feed the order guard. Enough that an accidental reorder or
#: prepended row cannot slip past on a coincidence; cheap enough that the
#: extra partial pass over the spilled stream is unmeasurable.
HEAD_GUARD_ROWS = 100

# Output checkpoints include resolved foreign identities; raw preparation has
# its own independent source-only fingerprint and remains reusable.
OUTPUT_SCRATCH_CONTRACT = f"{RELATIONSHIP_IDENTITY_CONTRACT}:observed-claim-ids-v1"


@dataclass(frozen=True)
class ResumeCursorContext:
    """The current attempt's identity of the stream, precomputed once."""

    stream_fingerprint: str
    head_row_keys_checksum: str


@dataclass
class MaterializationResumeState:
    """Everything a resumed attempt needs to skip the committed prefix."""

    skip_rows: int
    result: MaterializedRows


@dataclass
class RowCursorRecorder:
    """Upsert the run's cursor inside the batch's fenced transaction.

    Called by the batch writer immediately before the phase commit, so the
    cursor row commits atomically with the outputs it describes.
    """

    session: Session
    run_id: uuid.UUID
    projection_run_id: uuid.UUID
    scratch_generation: uuid.UUID
    context: ResumeCursorContext
    batch_seq: int = field(default=0)

    def record(self, result: MaterializedRows) -> None:
        self.batch_seq += 1
        now = utcnow()
        table = TabularMaterializationRunCursor.__table__  # type: ignore[attr-defined]
        stmt = pg_insert(table).values(
            run_id=self.run_id,
            created_at=now,
            updated_at=now,
            rows_committed=result.row_count,
            batch_seq=self.batch_seq,
            failure_count=result.failure_count,
            identifier_claim_count=result.identifier_claim_count,
            restart_cleanup_pending=False,
            failure_samples=result.failures,
            stream_fingerprint=self.context.stream_fingerprint,
            head_row_keys_checksum=self.context.head_row_keys_checksum,
            projection_run_id=self.projection_run_id,
            scratch_generation=self.scratch_generation,
        )
        stmt = stmt.on_conflict_do_update(
            index_elements=[table.c.run_id],
            set_={
                "updated_at": now,
                "rows_committed": stmt.excluded.rows_committed,
                "batch_seq": stmt.excluded.batch_seq,
                "failure_count": stmt.excluded.failure_count,
                "identifier_claim_count": stmt.excluded.identifier_claim_count,
                "restart_cleanup_pending": False,
                "failure_samples": stmt.excluded.failure_samples,
                "stream_fingerprint": stmt.excluded.stream_fingerprint,
                "head_row_keys_checksum": stmt.excluded.head_row_keys_checksum,
                "projection_run_id": stmt.excluded.projection_run_id,
                "scratch_generation": stmt.excluded.scratch_generation,
            },
        )
        self.session.execute(stmt)


def build_resume_cursor_context(
    *,
    mapping: TabularOntologyMapping,
    datatable: DataTable,
    validation: MappingValidation,
    rows: RowSource,
    source_snapshot_token: str | None = None,
    execution_options: dict | None = None,
) -> ResumeCursorContext:
    fingerprint = _json_hash(
        {
            "scratch_contract": OUTPUT_SCRATCH_CONTRACT,
            "source_snapshot_token": source_snapshot_token or rows.snapshot_token,
            "mapping_id": str(mapping.id),
            "mapping_version": mapping.version,
            "mapping_config": mapping.mapping_config,
            "semantic_options": semantic_materialization_options(execution_options),
            "live_transaction_id": str(datatable.live_transaction_id)
            if datatable.live_transaction_id
            else None,
            "aggregation": validation.aggregation,
            "identity_columns": list(validation.identity_columns),
            "schema_fingerprint": schema_fingerprint(datatable),
        }
    )
    digest = hashlib.sha256()
    for row in islice(iter(rows), HEAD_GUARD_ROWS):
        row_key = _safe_row_key(datatable_id=datatable.id, validation=validation, row=row)
        digest.update((row_key or "\x00blank-identity").encode("utf-8"))
        digest.update(b"\n")
    return ResumeCursorContext(
        stream_fingerprint=fingerprint,
        head_row_keys_checksum=digest.hexdigest(),
    )


def clear_run_cursor(session: Session, *, run_id: uuid.UUID) -> None:
    session.execute(
        delete(TabularMaterializationRunCursor).where(
            col(TabularMaterializationRunCursor.run_id) == run_id
        )
    )


def prepare_resume(
    session: Session,
    *,
    run: TabularOntologyMaterializationRun,
    mapping: TabularOntologyMapping,
    datatable: DataTable,
    tenant_id: uuid.UUID | None,
    validation: MappingValidation,
    rows: RowSource,
    projection_envelope: ProjectionEnvelope,
    relationship_projection_envelope: ProjectionEnvelope,
    phase_checkpoint: Callable[[], None] | None,
    scratch: RunScratch | None = None,
    source_snapshot_token: str | None = None,
) -> tuple[MaterializationResumeState | None, RowCursorRecorder | None]:
    """Decide this attempt's whole resume posture, in one place.

    Owns the capability gate, the cursor verification, and the invariant
    that a cursor must never survive into a shape that cannot verify it.
    Returns ``(resume_state, cursor_recorder)`` -- both None when the run
    cannot record or resume, recorder-only when it records from row zero.
    """

    capable = (
        # The cursor must commit atomically with its batch, so resume exists
        # only where the queued worker's fenced phase commits do.
        phase_checkpoint is not None and session.get_bind().dialect.name == "postgresql"
    )
    if capable and scratch is None:
        scratch = RunScratch(session, run_id=run.id)
    if not capable:
        clear_run_cursor(session, run_id=run.id)
        return None, None
    assert scratch is not None
    context = build_resume_cursor_context(
        mapping=mapping,
        datatable=datatable,
        validation=validation,
        rows=rows,
        source_snapshot_token=source_snapshot_token,
        execution_options=run.execution_options,
    )
    if session.get(TabularMaterializationRunCursor, run.id) is None:
        from .entity_checkpoint_retry import copy_failed_entity_checkpoint

        assert phase_checkpoint is not None
        copy_failed_entity_checkpoint(
            session,
            run=run,
            mapping=mapping,
            datatable=datatable,
            validation=validation,
            rows=rows,
            context=context,
            projection_envelope=projection_envelope,
            scratch=scratch,
            phase_checkpoint=phase_checkpoint,
        )
    resume_state = _load_resume_state(
        session,
        run=run,
        mapping=mapping,
        datatable=datatable,
        tenant_id=tenant_id,
        rows=rows,
        context=context,
        projection_envelope=projection_envelope,
        relationship_projection_envelope=relationship_projection_envelope,
        scratch=scratch,
        phase_checkpoint=phase_checkpoint,
    )
    recorder = RowCursorRecorder(
        session=session,
        run_id=run.id,
        projection_run_id=projection_envelope.run_id,
        scratch_generation=scratch.generation,
        context=context,
    )
    return resume_state, recorder


def _load_resume_state(
    session: Session,
    *,
    run: TabularOntologyMaterializationRun,
    mapping: TabularOntologyMapping,
    datatable: DataTable,
    tenant_id: uuid.UUID | None,
    rows: RowSource,
    context: ResumeCursorContext,
    projection_envelope: ProjectionEnvelope,
    relationship_projection_envelope: ProjectionEnvelope,
    scratch: RunScratch | None,
    phase_checkpoint: Callable[[], None] | None,
) -> MaterializationResumeState | None:
    """Return seeded resume state for this attempt, or None for a full restart.

    Every refusal path deletes the cursor so a later attempt does not retry a
    verification that can no longer pass.
    """

    cursor = session.get(TabularMaterializationRunCursor, run.id)
    if cursor is None:
        # Without a verified cursor, previous attempts cannot certify any
        # completed prefix. Publish the reset before rebuilding its outputs.
        if run.rows_processed:
            run.rows_processed = 0
            session.add(run)
            if phase_checkpoint is not None:
                phase_checkpoint()
        return None
    if scratch is not None:
        scratch.generation = cursor.scratch_generation
    verified = (
        not cursor.restart_cleanup_pending
        and cursor.stream_fingerprint == context.stream_fingerprint
        and cursor.head_row_keys_checksum == context.head_row_keys_checksum
        and cursor.projection_run_id == projection_envelope.run_id
        and 0 < cursor.rows_committed <= rows.count
        and scratch is not None
        and (scratch.count_entities() > 0 or scratch.count_keys(KIND_ENTITY_KEY) > 0)
    )
    if not verified:
        logger.info(
            "materialization run %s resume cursor rejected (fingerprint/order/"
            "attempt mismatch); restarting from row zero",
            run.id,
        )
        assert scratch is not None
        assert phase_checkpoint is not None
        # Replay reuses exact mapping/branch evidence. The final generation's
        # active set removes only outputs the replay no longer produces.
        scratch.start_new_generation()
        clear_run_cursor(session, run_id=run.id)
        run.rows_processed = 0
        session.add(run)
        phase_checkpoint()
        return None

    assert scratch is not None
    # A cursor commit may outlive the subsequent progress side-write. Restore
    # its exact certified prefix before resuming, rather than trusting telemetry.
    if run.rows_processed != cursor.rows_committed:
        run.rows_processed = cursor.rows_committed
        session.add(run)
        assert phase_checkpoint is not None
        phase_checkpoint()
    result = MaterializedRows(scratch=scratch)
    result.row_count = cursor.rows_committed
    result.entity_count = scratch.count_entities()
    result.relationship_count = scratch.count_keys(KIND_RELATIONSHIP_KEY)
    result.failure_count = cursor.failure_count
    result.identifier_claim_count = cursor.identifier_claim_count
    result.failures = list(cursor.failure_samples)
    result.entity_ordinal = scratch.next_entity_ordinal()
    result.deferred_ordinal = scratch.next_deferred_ordinal()
    logger.info(
        "materialization run %s resuming at row %s of %s "
        "(%s entities, %s relationships rebuilt from the ledger)",
        run.id,
        cursor.rows_committed,
        rows.count,
        result.entity_count,
        result.relationship_count,
    )
    return MaterializationResumeState(skip_rows=cursor.rows_committed, result=result)


__all__ = [
    "MaterializationResumeState",
    "RowCursorRecorder",
    "clear_run_cursor",
    "prepare_resume",
]
