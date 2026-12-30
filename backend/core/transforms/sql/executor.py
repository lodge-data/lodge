"""Metered SQL transform dispatcher."""

from __future__ import annotations

import time
import uuid
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Optional

from sqlmodel import Session, select

from backend.core.transforms.errors import TransformExecutionError, TransformResult
from backend.core.transforms.incremental import IncrementalInputs
from backend.core.transforms.sql.inputs import (
    _query_via_duckdb,
    _query_via_registered_inputs,
    _sql_input_alias,
)
from backend.core.transforms.sql.materialization import (
    _execute_via_postgres_legacy,
    _materialize_duckdb_arrow_result,
)
from backend.core.transforms.sql.result_memory import check_room_for_result
from backend.core.transforms.sql.row_trace import trace_sql_rows
from backend.core.transforms.sql.validation import (
    _MSG_NOT_SQL,
    _extract_table_refs_and_ctes,
    _validate_project_scoped,
    _validate_select_only,
)
from backend.core.transforms.write_lock import hold_transform_write
from backend.models.tables.data_tables import DataTable
from backend.models.transforms import Transform, TransformKind
from backend.modules.transforms.metering import (
    OUTCOME_ERROR,
    OUTCOME_SUCCESS,
    record_usage_event,
    record_usage_event_isolated,
)

if TYPE_CHECKING:
    from backend.core.transforms.input_resolution import ResolvedTransformInput


def execute_sql_transform(
    session: Session,
    transform: Transform,
    *,
    downstream_policy: str | None = None,
    materialization_context: dict[str, Any] | None = None,
    incremental: IncrementalInputs | None = None,
) -> TransformResult:
    """Materialize ``transform.source_code`` as a new DataTable.

    The caller commits. On success, this function has:

    - Created (or replaced) the output table under a physical name
      allocated from ``display_name`` that no other table holds.
    - Inserted (or updated) one row in ``data_tables`` pointing
      at that backing table.
    - Stamped ``transform.output_asset_kind = 'datatable'`` and
      ``transform.output_asset_id`` with the new row's id.

    Re-running an existing transform: the underlying Postgres
    table is dropped + recreated; the existing ``DataTable`` row
    is updated in place if its id matches ``output_asset_id``,
    otherwise a fresh row is inserted. If ``display_name``
    changed since the last run, the OLD pg_table_name is also
    dropped first so a rename doesn't leave an orphan table.

    With ``incremental``, each DataTable input reads only the given new rows
    and the result is appended to the existing output table.

    Successful dispatches record metering in the caller's transaction so
    the transform update and its usage event commit atomically. Error-path
    metering uses an isolated session so it can survive the caller's rollback.
    """
    if transform.kind != TransformKind.SQL.value:
        # Pre-condition violation — internal API misuse, not
        # a real run. Don't meter.
        raise TransformExecutionError(_MSG_NOT_SQL)

    from backend.core.ops.spend_gate import assert_metered_quota
    from backend.modules.metering import METRIC_COMPUTE_MS

    assert_metered_quota(session, tenant_id=transform.tenant_id, metric=METRIC_COMPUTE_MS)
    hold_transform_write(session, transform.id)

    # Capture identity-by-value BEFORE the body so a thrown
    # exception that rolled back the session and detached the
    # ORM object can't break the metering call in finally.
    transform_id = transform.id
    project_id = transform.project_id
    tenant_id = transform.tenant_id
    outcome = OUTCOME_ERROR
    row_count_for_meter: Optional[int] = None
    started_at = time.perf_counter()
    try:
        result = _execute_sql_transform_inner(
            session,
            transform,
            downstream_policy=downstream_policy,
            materialization_context=materialization_context,
            incremental=incremental,
        )
        outcome = OUTCOME_SUCCESS
        row_count_for_meter = result.row_count
        return result
    finally:
        duration_ms = int((time.perf_counter() - started_at) * 1000)
        if outcome == OUTCOME_SUCCESS:
            record_usage_event(
                session,
                transform=transform,
                kind=TransformKind.SQL.value,
                outcome=outcome,
                duration_ms=duration_ms,
                output_row_count=row_count_for_meter,
            )
        else:
            record_usage_event_isolated(
                transform_id=transform_id,
                project_id=project_id,
                tenant_id=tenant_id,
                kind=TransformKind.SQL.value,
                outcome=outcome,
                duration_ms=duration_ms,
                output_row_count=row_count_for_meter,
            )


@dataclass(frozen=True)
class SqlTransformPlan:
    """What a SQL transform reads, resolved and validated.

    Real runs and debug previews both build this plan, so a preview reads the
    same inputs under the same aliases and the same namespace checks.
    """

    select_sql: str
    resolved_inputs: list[ResolvedTransformInput]
    referenced_inputs: list[ResolvedTransformInput]
    referenced_dts: list[DataTable]


def plan_sql_transform(session: Session, transform: Transform) -> SqlTransformPlan:
    """Validate ``transform.source_code`` and resolve the inputs it reads.

    Raises :class:`TransformExecutionError` with a caller-safe message when
    the SQL is not a single SELECT, reads outside the project's namespace or
    a system table, or names an input that cannot be resolved.
    """
    from backend.core.transforms.input_resolution import resolve_transform_inputs

    select_sql = _validate_select_only(transform.source_code)
    resolved_inputs = resolve_transform_inputs(
        session,
        transform,
        require_names=False,
        error_cls=TransformExecutionError,
    )
    input_aliases = {
        alias for entry in resolved_inputs if (alias := _sql_input_alias(entry)) is not None
    }
    # Cross-project + system-table read enforcement. Runs after
    # the SELECT-only gate so the rejection messages come in a
    # predictable order (kind → SELECT → DML → keyword → scope).
    _validate_project_scoped(select_sql, transform.project_id, allowed_refs=input_aliases)

    # Resolve referenced input DataTables. Validation already
    # confirmed each ref is in the project's namespace; this is
    # a hot lookup.
    refs, ctes = _extract_table_refs_and_ctes(select_sql)
    real_refs = refs - ctes
    referenced_inputs = [
        entry
        for entry in resolved_inputs
        if (alias := _sql_input_alias(entry)) is not None and alias in real_refs
    ]
    physical_refs = real_refs - {
        alias for entry in referenced_inputs if (alias := _sql_input_alias(entry)) is not None
    }
    referenced_dts: list[DataTable] = []
    if physical_refs:
        referenced_dts = list(
            session.scalars(
                select(DataTable).where(
                    DataTable.project_id == transform.project_id,
                    DataTable.pg_table_name.in_(physical_refs),  # type: ignore[attr-defined]
                )
            ).all()
        )
    return SqlTransformPlan(
        select_sql=select_sql,
        resolved_inputs=resolved_inputs,
        referenced_inputs=referenced_inputs,
        referenced_dts=referenced_dts,
    )


def query_sql_plan(
    session: Session,
    transform: Transform,
    plan: SqlTransformPlan,
    *,
    incremental: IncrementalInputs | None = None,
    max_rows: int | None = None,
) -> tuple[Any, dict[uuid.UUID, uuid.UUID | None]] | None:
    """Run the plan's SELECT through DuckDB, the way a real run reads it.

    Returns ``(arrow_result, input_transaction_ids)``, or ``None`` when the
    plan reads no Parquet-backed input and must run on the legacy Postgres
    path. ``max_rows`` caps the result for debug previews.

    Empty refs (e.g. ``SELECT 1`` with no FROM) deliberately
    fall through to the legacy CTAS path: DuckDB needs at
    least one registered table to scan, and the legacy CTAS
    form ``CREATE TABLE AS (SELECT 1)`` works fine. Once D0f2
    retires the legacy path the dispatcher needs an explicit
    case here, but for the transition window the fall-through
    is intentional.
    """
    from backend.core.tables.source_freshness import assert_sources_present

    assert_sources_present(session, plan.referenced_dts, TransformExecutionError)
    if plan.referenced_inputs or incremental is not None:
        if incremental is not None and not (plan.referenced_inputs or plan.referenced_dts):
            raise TransformExecutionError(
                "An incremental transform must read at least one input table."
            )
        return _query_via_registered_inputs(
            session,
            transform,
            plan.select_sql,
            plan.referenced_inputs,
            plan.referenced_dts,
            incremental=incremental,
            max_rows=max_rows,
        )
    if plan.referenced_dts and all(
        dt.live_transaction_id is not None for dt in plan.referenced_dts
    ):
        return _query_via_duckdb(
            session, transform, plan.select_sql, plan.referenced_dts, max_rows=max_rows
        )
    return None


def _execute_sql_transform_inner(
    session: Session,
    transform: Transform,
    *,
    downstream_policy: str | None = None,
    materialization_context: dict[str, Any] | None = None,
    incremental: IncrementalInputs | None = None,
) -> TransformResult:
    """Body of :func:`execute_sql_transform` — extracted so the
    public wrapper can carry the metering try/finally without
    indenting 80 lines.

    SQL transforms read inputs via DuckDB-on-Parquet and
    write outputs via ``create_table_from_dataframe`` (which
    advances a parquet transaction on the target DataTable) when
    every referenced input has a live transaction. If any input
    is on the legacy Postgres-only DataTable tier, we
    fall through to the legacy CREATE TABLE AS path so existing
    transforms keep running during the transition window. The
    legacy path goes away once the projection is retired
    wholesale.
    """
    from backend.core.transforms.input_resolution import resolved_lineage_assets

    plan = plan_sql_transform(session, transform)
    resolved_input_assets = resolved_lineage_assets(plan.resolved_inputs)
    queried = query_sql_plan(session, transform, plan, incremental=incremental)
    if queried is None:
        return _execute_via_postgres_legacy(
            session,
            transform,
            plan.select_sql,
            downstream_policy=downstream_policy,
            resolved_input_assets=resolved_input_assets,
            materialization_context=materialization_context,
        )
    arrow_result, input_transaction_ids = queried
    check_room_for_result(arrow_result)
    row_sources = trace_sql_rows(
        session, transform, plan, arrow_result, input_transaction_ids, incremental=incremental
    )
    from backend.core.transforms.sql.column_sources import trace_sql_columns

    column_sources = trace_sql_columns(
        session, plan, arrow_result.column_names, input_transaction_ids
    )
    # Handed over, not shared: the writer drops the result once it has the
    # frame, so a long table is not held twice while it is written.
    handed_over = [arrow_result]
    del arrow_result, queried
    return _materialize_duckdb_arrow_result(
        session,
        transform,
        handed_over.pop(),
        downstream_policy=downstream_policy,
        resolved_input_assets=resolved_input_assets,
        materialization_context=materialization_context,
        log_label="SQL transform materialized via DuckDB",
        input_transaction_ids=input_transaction_ids,
        incremental=incremental,
        row_sources=row_sources,
        column_sources=column_sources,
    )


__all__ = [
    "SqlTransformPlan",
    "_execute_sql_transform_inner",
    "execute_sql_transform",
    "plan_sql_transform",
    "query_sql_plan",
]
