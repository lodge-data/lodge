"""Durable, bounded preparation reuse for reducing aggregation modes."""

from __future__ import annotations

import hashlib
import uuid
from collections.abc import Callable, Iterator, Sequence
from functools import partial
from itertools import islice
from typing import Any

from sqlalchemy import delete, func, select, update
from sqlmodel import Session, col

from backend.core.io.postgres_copy import copy_insert_mapping_rows
from backend.models.base import utcnow
from backend.models.tables.data_tables import DataTable
from backend.models.tables.tabular_materialization_scratch import (
    TabularMaterializationPreparedRow,
)
from backend.models.tables.tabular_ontology import (
    TabularMaterializationPreparationCursor,
    TabularMaterializationRunCursor,
    TabularOntologyMapping,
    TabularOntologyMaterializationRun,
)
from backend.modules.ontology.tabular_mapping.common import (
    MappingValidation,
    _json_hash,
    _json_safe,
    schema_fingerprint,
)
from backend.modules.ontology.tabular_mapping.materialization.aggregate import (
    AGGREGATE_CONFLICT_COLUMNS,
    AGGREGATE_OBSERVED_VALUES,
)
from backend.modules.ontology.tabular_mapping.materialization.keys import _safe_row_key
from backend.modules.ontology.tabular_mapping.materialization.prepare import (
    prepare_materialization_rows,
)
from backend.modules.ontology.tabular_mapping.materialization.prepared_retry import (
    IncompletePreparedRetry,
    copy_failed_preparation,
)
from backend.modules.ontology.tabular_mapping.materialization.progress import (
    ProgressCallback,
    report_progress,
)
from backend.modules.ontology.tabular_mapping.materialization.row_source import RowSource
from backend.modules.ontology.tabular_mapping.materialization.run_scratch import RunScratch
from backend.modules.ontology.tabular_mapping.materialization.terminal_state import (
    MaterializationTerminalState,
)

from . import time_series_shadow_store

_RESUMABLE_AGGREGATIONS = frozenset(
    {"latest_per_identity", "aggregate_per_identity", "time_series"}
)
_PAGE_ROWS = 5_000
_GUARD_ROWS = 100


def prepare_rows_with_durable_resume(
    session: Session,
    *,
    run: TabularOntologyMaterializationRun,
    mapping: TabularOntologyMapping,
    datatable: DataTable,
    validation: MappingValidation,
    source_rows: RowSource,
    scratch: RunScratch | None,
    phase_checkpoint: Callable[[], None] | None,
    deferred_terminal_state: MaterializationTerminalState | None,
    progress_callback: ProgressCallback | None = None,
) -> RowSource | TabularOntologyMaterializationRun:
    """Prepare once, then reopen the exact prepared sequence after a retry.

    Prepared rows are copied into the durable ledger in bounded pages. Native
    selection already gathers representatives with one sequential source scan;
    retaining their payloads here makes every later pass and retry read only
    the selected output instead of replaying broad source row groups.
    """

    capable = (
        validation.aggregation in _RESUMABLE_AGGREGATIONS
        and phase_checkpoint is not None
        and scratch is not None
        and session.get_bind().dialect.name == "postgresql"
    )
    if not capable:
        return prepare_materialization_rows(
            session,
            run=run,
            validation=validation,
            rows=source_rows,
            deferred_terminal_state=deferred_terminal_state,
        )
    assert phase_checkpoint is not None
    assert scratch is not None

    context = _source_context(mapping, datatable, validation, source_rows)
    cursor = session.get(TabularMaterializationPreparationCursor, run.id)
    if cursor is not None and _cursor_matches(cursor, validation, context):
        if _published_rows_exist(session, cursor):
            source_rows.record_event(
                "runtime.prepared_rows_resume_hit",
                items=cursor.prepared_row_count,
            )
            report_progress(
                progress_callback,
                "reusing_prepared_rows",
                cursor.prepared_row_count,
                cursor.prepared_row_count,
            )
            return _prepared_row_source(
                session,
                source=source_rows,
                cursor=cursor,
            )

    if cursor is not None:
        source_rows.record_event("runtime.prepared_rows_resume_invalidated", items=1)
        # Rebuilding preparation cannot certify the old row scratch prefix.
        # Force its normal rejection path to initialize a new generation.
        session.execute(
            update(TabularMaterializationRunCursor)
            .where(col(TabularMaterializationRunCursor.run_id) == run.id)
            .values(stream_fingerprint="")
        )
        # The old prepared generation no longer certifies completed rows.
        # Reset with the invalidation before potentially lengthy preparation.
        run.rows_processed = 0
        session.add(run)
        # Publish the replacement generation with checkpoint invalidation.
        # The reaper retires the old payloads outside the preparation path.
        session.execute(
            delete(TabularMaterializationPreparationCursor).where(
                col(TabularMaterializationPreparationCursor.run_id) == run.id
            )
        )
    run.execution_options = {
        key: value
        for key, value in (run.execution_options or {}).items()
        if key != "identity_preparation"
    }
    preparation_generation = uuid.uuid4()
    cursor = TabularMaterializationPreparationCursor(
        run_id=run.id,
        generation=preparation_generation,
        aggregation=validation.aggregation,
        prepared_row_count=0,
        preparation_complete=False,
        stream_fingerprint=context[0],
        head_row_keys_checksum=context[1],
    )
    session.add(cursor)
    phase_checkpoint()

    try:
        reused_count = copy_failed_preparation(
            session,
            run=run,
            cursor=cursor,
            source_transaction_id=datatable.live_transaction_id,
            phase_checkpoint=phase_checkpoint,
            progress_callback=progress_callback,
        )
    except IncompletePreparedRetry:
        report_progress(progress_callback, "discarding_incomplete_preparation", 0, None)
        # Retire partial output through the existing generation-aware reaper;
        # deleting copied payloads here only delays rebuilding usable inputs.
        preparation_generation = uuid.uuid4()
        cursor.generation = preparation_generation
        cursor.prepared_row_count = 0
        cursor.preparation_complete = False
        session.add(cursor)
        phase_checkpoint()
        source_rows.record_event("runtime.prepared_rows_prior_attempt_incomplete", items=1)
        reused_count = None
    if reused_count is not None:
        cursor.prepared_row_count = reused_count
        cursor.preparation_complete = True
        cursor.updated_at = utcnow()
        session.add(cursor)
        phase_checkpoint()
        source_rows.record_event("runtime.prepared_rows_prior_attempt_hit", items=reused_count)
        return _prepared_row_source(session, source=source_rows, cursor=cursor)

    prepared = prepare_materialization_rows(
        session,
        run=run,
        validation=validation,
        rows=source_rows,
        deferred_terminal_state=deferred_terminal_state,
    )
    if isinstance(prepared, TabularOntologyMaterializationRun):
        return prepared
    source_rows.record_event("runtime.prepared_rows_resume_miss", items=prepared.count)
    report_progress(progress_callback, "persisting_prepared_rows", 0, prepared.count)

    shadow_lookup = None
    payload_page: Callable[[list[dict[str, Any]]], list[dict[str, Any]]] | None = None
    try:
        if validation.aggregation == "time_series" and prepared.count:
            shadow_lookup = time_series_shadow_store.build_recorded_time_series_shadow_lookup(
                time_series_properties=validation.time_series_properties,
                rows=source_rows,
                identity_columns=validation.identity_columns,
                row_key_for=lambda row: _safe_row_key(
                    datatable_id=datatable.id, validation=validation, row=row
                ),
                native_store=prepared.native_store,
                progress_callback=progress_callback,
            )
            payload_page = partial(
                time_series_shadow_store.embed_time_series_shadows,
                datatable_id=datatable.id,
                validation=validation,
                lookup=shadow_lookup,
            )
        count = _stage_payloads(
            session,
            run_id=run.id,
            generation=preparation_generation,
            rows=iter(prepared),
            phase_checkpoint=phase_checkpoint,
            progress_callback=progress_callback,
            total=prepared.count,
            payload_page=payload_page,
        )
    finally:
        if shadow_lookup is not None:
            shadow_lookup.close()
        if prepared is not source_rows:
            prepared.close()
    if count != prepared.count:
        raise RuntimeError(
            f"prepared row ledger count mismatch: staged={count}, expected={prepared.count}"
        )
    run.execution_options = {
        **(run.execution_options or {}),
        "identity_preparation": {
            "source_transaction_id": str(run.source_transaction_id),
            "source_observations": prepared.source_observation_count,
            "generation": str(preparation_generation),
        },
    }
    cursor.prepared_row_count = count
    cursor.preparation_complete = True
    cursor.updated_at = utcnow()
    session.add(cursor)
    phase_checkpoint()
    return _prepared_row_source(session, source=source_rows, cursor=cursor)


def clear_preparation_cursor(session: Session, *, run_id: uuid.UUID) -> None:
    session.execute(
        delete(TabularMaterializationPreparationCursor).where(
            col(TabularMaterializationPreparationCursor.run_id) == run_id
        )
    )


def _source_context(
    mapping: TabularOntologyMapping,
    datatable: DataTable,
    validation: MappingValidation,
    rows: RowSource,
) -> tuple[str, str]:
    fingerprint = _json_hash(
        {
            "format": 2 if validation.aggregation == "time_series" else 1,
            "mapping_id": str(mapping.id),
            "mapping_version": mapping.version,
            "mapping_config": mapping.mapping_config,
            "live_transaction_id": str(datatable.live_transaction_id)
            if datatable.live_transaction_id
            else None,
            "aggregation": validation.aggregation,
            "source_snapshot_token": rows.snapshot_token,
            "source_count": rows.count,
            "source_columns": rows.columns,
            "schema_fingerprint": schema_fingerprint(datatable),
        }
    )
    digest = hashlib.sha256()
    for row in islice(iter(rows), _GUARD_ROWS):
        digest.update(_json_hash(row).encode("ascii"))
        digest.update(b"\n")
    return fingerprint, digest.hexdigest()


def _cursor_matches(
    cursor: TabularMaterializationPreparationCursor,
    validation: MappingValidation,
    context: tuple[str, str],
) -> bool:
    return (
        cursor.preparation_complete
        and cursor.aggregation == validation.aggregation
        and cursor.stream_fingerprint == context[0]
        and cursor.head_row_keys_checksum == context[1]
        and cursor.prepared_row_count >= 0
    )


def _published_rows_exist(
    session: Session, cursor: TabularMaterializationPreparationCursor
) -> bool:
    row = TabularMaterializationPreparedRow
    count, payload_count, first, last = session.execute(
        select(
            func.count(),
            func.count(col(row.payload)),
            func.min(col(row.ordinal)),
            func.max(col(row.ordinal)),
        ).where(col(row.run_id) == cursor.run_id, col(row.generation) == cursor.generation)
    ).one()
    # A last-row probe accepts partially reclaimed ledgers. Unique ordinals,
    # full payload coverage and exact bounds certify the complete sequence.
    return count == payload_count == cursor.prepared_row_count and (
        count == 0 or (first == 0 and last == count - 1)
    )


def _stage_payloads(
    session: Session,
    *,
    run_id: uuid.UUID,
    generation: uuid.UUID,
    rows: Iterator[dict[str, Any]],
    phase_checkpoint: Callable[[], None],
    progress_callback: ProgressCallback | None,
    total: int,
    payload_page: Callable[[list[dict[str, Any]]], list[dict[str, Any]]] | None = None,
) -> int:
    count = 0
    while page := list(islice(rows, _PAGE_ROWS)):
        payloads = payload_page(page) if payload_page is not None else page
        copy_insert_mapping_rows(
            session,
            table_name=TabularMaterializationPreparedRow.__tablename__,
            column_names=("run_id", "generation", "ordinal", "source_position", "payload"),
            rows=(
                {
                    "run_id": run_id,
                    "generation": generation,
                    "ordinal": count + offset,
                    "source_position": None,
                    "payload": _json_safe(row),
                }
                for offset, row in enumerate(payloads)
            ),
            json_columns=("payload",),
        )
        count += len(payloads)
        phase_checkpoint()
        report_progress(progress_callback, "persisting_prepared_rows", count, total)
    return count


def _prepared_row_source(
    session: Session,
    *,
    source: RowSource,
    cursor: TabularMaterializationPreparationCursor,
) -> RowSource:
    count = cursor.prepared_row_count
    is_selection = cursor.aggregation in {"latest_per_identity", "time_series"}
    generation = cursor.generation

    def _records(start: int = 0, limit: int | None = None) -> list[Any]:
        statement = (
            select(TabularMaterializationPreparedRow)
            .where(
                col(TabularMaterializationPreparedRow.run_id) == cursor.run_id,
                col(TabularMaterializationPreparedRow.generation) == generation,
                col(TabularMaterializationPreparedRow.ordinal) >= start,
            )
            .order_by(col(TabularMaterializationPreparedRow.ordinal))
        )
        if limit is not None:
            statement = statement.limit(limit)
        return list(session.scalars(statement))

    def _iter_from(start: int) -> Iterator[dict[str, Any]]:
        offset = start
        while offset < count:
            records = _records(offset, min(_PAGE_ROWS, count - offset))
            expected = min(_PAGE_ROWS, count - offset)
            if len(records) != expected or any(
                record.ordinal != offset + index for index, record in enumerate(records)
            ):
                raise RuntimeError("published prepared row ledger is incomplete")
            yield from (_prepared_payload(record) for record in records)
            offset += len(records)

    def _take(output_positions: Sequence[int]) -> list[dict[str, Any]]:
        requested = [int(position) for position in output_positions]
        if not requested:
            return []
        records = list(
            session.scalars(
                select(TabularMaterializationPreparedRow)
                .where(
                    col(TabularMaterializationPreparedRow.run_id) == cursor.run_id,
                    col(TabularMaterializationPreparedRow.generation) == generation,
                    col(TabularMaterializationPreparedRow.ordinal).in_(requested),
                )
                .order_by(col(TabularMaterializationPreparedRow.ordinal))
            )
        )
        by_ordinal = {record.ordinal: record for record in records}
        if any(position not in by_ordinal for position in requested):
            raise RuntimeError("published prepared row ledger is incomplete")
        ordered = [by_ordinal[position] for position in requested]
        return [_prepared_payload(record) for record in ordered]

    columns = (
        source.columns
        if is_selection or source.columns is None
        else (*source.columns, AGGREGATE_CONFLICT_COLUMNS, AGGREGATE_OBSERVED_VALUES)
    )
    if cursor.aggregation == "time_series" and columns is not None:
        columns = (*columns, time_series_shadow_store.PREPARED_TIME_SERIES_SHADOWS)
    return RowSource(
        count=count,
        columns=columns,
        factory=lambda: _iter_from(0),
        take=_take,
        stage_timings=source._stage_timings,
        probe=source._probe,
        progress_override=source._progress_override,
        seek_factory=_iter_from,
        trusted_prepared_time_series_shadows=cursor.aggregation == "time_series",
        snapshot_token=source.snapshot_token,
    )


def _prepared_payload(record: TabularMaterializationPreparedRow) -> dict[str, Any]:
    if record.payload is None:
        raise RuntimeError(
            "published prepared row ledger uses the obsolete source-position "
            "representation; restart the materialization to gather it sequentially"
        )
    return dict(record.payload)


__all__ = ["clear_preparation_cursor", "prepare_rows_with_durable_resume"]
