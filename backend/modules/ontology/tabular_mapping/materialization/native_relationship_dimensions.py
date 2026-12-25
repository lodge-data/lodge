"""Bounded authoritative identity dictionaries for native relationship joins."""

from __future__ import annotations

import uuid
from collections.abc import Iterator, Sequence
from typing import Any

from sqlalchemy import text

from backend.core.io.postgres_copy import copy_insert_text_rows
from backend.modules.ontology.projection.contract import ProjectionEnvelope
from backend.modules.ontology.tabular_mapping.common import (
    _ResolvedRelationshipMapping,
)
from backend.modules.ontology.tabular_mapping.materialization.keys import _row_key
from backend.modules.ontology.tabular_mapping.materialization.native_dimension_load import (
    load_dimension,
)
from backend.modules.ontology.tabular_mapping.materialization.native_operation import (
    NativeOperation,
    add_native_cleanup_failure_note,
    execute_native,
    iter_native_batches,
    run_native,
)
from backend.modules.ontology.tabular_mapping.materialization.native_relationship_sql import (
    valid_identity,
)
from backend.modules.ontology.tabular_mapping.materialization.native_source_dimension import (
    create_source_entities,
)
from backend.modules.ontology.tabular_mapping.materialization.native_source_fanout import (
    FAN_COLUMN,
    ROW_ORDINAL,
    fanned_source_relation,
    invalid_array_predicate,
)
from backend.modules.ontology.tabular_mapping.materialization.native_store import (
    NativeReductionStore,
    quote,
)
from backend.modules.ontology.tabular_mapping.materialization.progress import start_stage
from backend.modules.ontology.tabular_mapping.materialization.relationship_targets import (
    mapped_target,
)
from backend.modules.ontology.tabular_mapping.materialization.row_errors import RowDataError
from backend.modules.ontology.tabular_mapping.materialization.row_source import RowSource
from backend.modules.ontology.tabular_mapping.materialization.run_scratch import RunScratch
from backend.modules.ontology.tabular_mapping.materialization.state import (
    MAX_FAILURE_SAMPLE,
    MaterializedRows,
)
from backend.modules.ontology.tabular_mapping.materialization.target_entities import (
    _mapping_entity_type,
)
from backend.modules.ontology.tabular_mapping.materialization.target_identity_types import (
    coerce_target_identity,
)
from backend.modules.ontology.tabular_mapping.materialization.target_mapping_lookup import (
    target_mapping_version_ids,
)
from backend.modules.ontology.tabular_mapping.materialization.target_query import (
    relationship_target_endpoint_query,
    target_query_params,
)
from backend.modules.ontology.tabular_mapping.source_value_format import (
    decode_fanned_element,
    fanned_source_values,
    is_fanned,
)

# Enough of each cell to recognise the row. `_preview` truncates to 120 chars,
# so anything past this is discarded before it reaches the failure list.
_FAILURE_CELL_PREFIX = 200

_PAGE = 5_000


def _require_scratch(result: MaterializedRows) -> RunScratch:
    scratch = result.scratch
    if scratch is None:
        raise RuntimeError("native relationship compilation requires durable run scratch")
    return scratch


def create_targets(
    store: NativeReductionStore,
    *,
    ordinal: int,
    resolved: _ResolvedRelationshipMapping,
    result: MaterializedRows,
    projection_envelope: ProjectionEnvelope,
    source_rows: RowSource,
) -> None:
    rel = resolved.relationship
    # A fanned mapping keys its dimension by the unnested element rather than
    # the array cell, so every table built below -- requested targets, the
    # endpoint join, and the compile-time join in the aggregate pass -- agrees
    # on one column name and one element representation.
    fanned = is_fanned(rel)
    source_columns = (FAN_COLUMN,) if fanned else tuple(rel["source_columns"])
    if fanned:
        _record_invalid_fanned_rows(store, rel=rel, result=result, source_rows=source_rows)
    started = start_stage()
    table = f"tmp_tabular_target_row_keys_{uuid.uuid4().hex}"
    scratch = _require_scratch(result)
    scratch.session.execute(
        text(f"CREATE TEMPORARY TABLE {table} (row_key TEXT PRIMARY KEY) ON COMMIT DROP")
    )
    failure: BaseException | None = None
    try:
        requested = _create_requested_targets(
            store,
            ordinal=ordinal,
            resolved=resolved,
            result=result,
            source_columns=source_columns,
            source_rows=source_rows,
            temporary_key_table=table,
        )
        items, encoded_bytes = load_dimension(
            store,
            f"lodge_target_endpoints_{ordinal}",
            _target_records(
                resolved=resolved,
                result=result,
                projection_envelope=projection_envelope,
                source_rows=source_rows,
                temporary_key_table=table,
            ),
            typed_columns=(),
            text_columns=("row_key", "target_entity_id"),
            source_rows=source_rows,
            runtime_prefix="runtime.relationship_target_dimension",
        )
        columns = ", ".join(f"requested.{quote(column)}" for column in source_columns)
        execute_native(
            store,
            NativeOperation.TARGET_DIMENSION_JOIN,
            f"""
                CREATE TABLE lodge_targets_{ordinal} AS
                SELECT {columns}, endpoint.target_entity_id
                FROM lodge_requested_targets_{ordinal} requested
                JOIN lodge_target_endpoints_{ordinal} endpoint USING (row_key)
            """,
        )
    except BaseException as exc:
        failure = exc
        raise
    finally:
        try:
            scratch.session.execute(text(f"DROP TABLE IF EXISTS {table}"))
        except BaseException as cleanup_error:
            if failure is None:
                raise
            failure.add_note(f"target key temp cleanup also failed: {cleanup_error!r}")
    source_rows.record_runtime("runtime.relationship_target_dimension", started, items=items)
    source_rows.record_event(
        "runtime.relationship_target_dimension.requested_distinct", items=requested
    )
    source_rows.record_event("runtime.relationship_target_dimension.resolved", items=items)
    source_rows.record_event(
        "runtime.relationship_target_dimension.missing", items=requested - items
    )
    source_rows.record_event("runtime.relationship_target_history_scan_avoided", items=1)
    source_rows.record_event(
        "runtime.relationship_target_dimension.encoded_bytes", items=encoded_bytes
    )


def create_join_targets(
    store: NativeReductionStore,
    *,
    ordinal: int,
    resolved: _ResolvedRelationshipMapping,
    source_rows: RowSource,
) -> None:
    """Transfer prejoined matches as Arrow; never visit matches in Python."""

    cursor = resolved.join_targets
    if cursor is None:
        raise ValueError("join target cursor is required")
    started = start_stage()
    result = run_native(
        NativeOperation.JOIN_TARGET_MATCH_SELECT,
        lambda: cursor.store.execute_guarded(
            """
            SELECT matched.row_index, target.entity_id AS target_entity_id,
                   matched.valid_from_us, matched.valid_to_us
            FROM matched
            JOIN target_entities target
              ON target.rel_index = matched.rel_index
             AND target.identity_hash = matched.identity_hash
            WHERE matched.rel_index = ?
            ORDER BY matched.row_index, matched.first_ordinal
            """,
            [ordinal],
        ),
    )
    loaded = 0
    table = f"lodge_join_targets_{ordinal}"
    with iter_native_batches(
        result, NativeOperation.JOIN_TARGET_MATCH_DRAIN, batch_size=_PAGE
    ) as batches:
        for batch in batches:
            source_rows.probe()
            store.connection.register("lodge_join_target_page", batch)
            try:
                operation = "CREATE TABLE" if loaded == 0 else "INSERT INTO"
                execute_native(
                    store,
                    (
                        NativeOperation.JOIN_TARGET_PAGE_CREATE
                        if loaded == 0
                        else NativeOperation.JOIN_TARGET_PAGE_APPEND
                    ),
                    f"{operation} {table} AS SELECT * FROM lodge_join_target_page"
                    if loaded == 0
                    else f"{operation} {table} SELECT * FROM lodge_join_target_page",
                )
            finally:
                store.connection.unregister("lodge_join_target_page")
            loaded += batch.num_rows
    if loaded == 0:
        execute_native(
            store,
            NativeOperation.JOIN_TARGET_PAGE_CREATE,
            f"CREATE TABLE {table} (row_index BIGINT, target_entity_id VARCHAR, "
            "valid_from_us BIGINT, valid_to_us BIGINT)",
        )
    source_rows.record_runtime(
        "runtime.relationship_join_target_arrow_transfer", started, items=loaded
    )


def _target_records(
    *,
    resolved: _ResolvedRelationshipMapping,
    result: MaterializedRows,
    projection_envelope: ProjectionEnvelope,
    source_rows: RowSource,
    temporary_key_table: str,
) -> Iterator[dict[str, Any]]:
    scratch = _require_scratch(result)
    params = {
        "tenant_id": projection_envelope.tenant_id,
        "project_id": projection_envelope.project_id,
        "mapping_ids": [
            str(mapping_id)
            for mapping_id in target_mapping_version_ids(scratch.session, mapped_target(resolved))
        ],
        "datatable_id": mapped_target(resolved).datatable_id,
        **target_query_params(scratch.session, project_id=projection_envelope.project_id),
    }
    endpoint_sql = relationship_target_endpoint_query(
        tenant_id=projection_envelope.tenant_id,
        temporary_key_table=temporary_key_table,
    )
    resolver_started = start_stage()
    rows = scratch.session.execute(
        endpoint_sql.execution_options(stream_results=True, yield_per=_PAGE),
        {**params, "entity_type": _mapping_entity_type(mapped_target(resolved))},
    ).yield_per(_PAGE)
    streamed = 0
    try:
        for row_key, entity_id, _project_id, _tenant_id in rows:
            streamed += 1
            yield {"row_key": row_key, "target_entity_id": str(entity_id)}
    finally:
        rows.close()
    source_rows.record_runtime(
        "runtime.relationship_target_dimension_resolver_and_stream",
        resolver_started,
        items=streamed,
    )


def _record_invalid_fanned_rows(
    store: NativeReductionStore,
    *,
    rel: dict[str, Any],
    result: MaterializedRows,
    source_rows: RowSource,
) -> None:
    """Count the rows this fan cannot read, and name the first of them.

    The Python engine raises ``RowDataError`` per row and the caller counts it
    against the run; the native engine has no per-row Python, so the same rows
    are found in one pass here. The message is produced by the shared parser
    on the actual value, so an operator comparing two runs of the same mapping
    on different engines sees the same text, not two descriptions of one fault.
    """

    column = rel["source_columns"][0]
    ordinal = quote(ROW_ORDINAL)
    predicate = invalid_array_predicate(column)
    total = run_native(
        NativeOperation.TARGET_REQUEST_KEYS_SELECT,
        lambda: store.execute(f"SELECT count(*) FROM lodge_source WHERE {predicate}"),
    ).fetchone()[0]
    if not total:
        return
    result.failure_count += int(total)
    source_rows.record_event("runtime.relationship_source_fanout.unreadable_rows", items=int(total))
    # Only the reported sample is fetched, and only a prefix of each cell: the
    # failure that produces these rows is usually a mapping pointed at the
    # wrong column, in which case every row matches and the cells are the
    # whole arrays. Fetching them all to report a hundred would turn a bad
    # mapping into an out-of-memory run.
    sample = run_native(
        NativeOperation.TARGET_REQUEST_KEYS_SELECT,
        lambda: store.execute(
            f"SELECT {ordinal}, "
            f"substr(CAST({quote(column)} AS VARCHAR), 1, {_FAILURE_CELL_PREFIX}) "
            f"FROM lodge_source WHERE {predicate} "
            f"ORDER BY {ordinal} LIMIT {MAX_FAILURE_SAMPLE}"
        ),
    ).fetchall()
    for row_index, value in sample:
        try:
            fanned_source_values(value, column=column, row_index=int(row_index))
        except RowDataError as exc:
            result.record_row_failure(int(row_index), str(exc))
            continue
        # The SQL predicate said unreadable and the parser disagreed. Record
        # the disagreement rather than dropping the row silently: one of the
        # two guards is wrong and the row is the evidence.
        result.record_row_failure(
            int(row_index),
            f"column {column!r} was rejected by the native json_array guard "
            "but parses in Python; the two guards disagree",
        )


def _decoded_fanned_identity(raw_identity: dict[str, Any]) -> dict[str, Any] | None:
    """Turn one fanned element's JSON text back into its Python value.

    ``json_extract`` hands back each element as JSON text so the two engines
    agree on types; decoding it here is what makes that agreement real. The
    fan predicate already excluded every element that cannot decode, so a
    failure means the element survived the SQL guard and the guards disagree
    -- report it as an unusable identity rather than failing the run on a
    single row.
    """

    (target_column,) = tuple(raw_identity)
    value = decode_fanned_element(raw_identity[target_column])
    if value is None:
        return None
    return {target_column: value}


def _create_requested_targets(
    store: NativeReductionStore,
    *,
    ordinal: int,
    resolved: _ResolvedRelationshipMapping,
    source_columns: Sequence[str],
    source_rows: RowSource,
    temporary_key_table: str,
    result: MaterializedRows,
) -> int:
    """Stage only distinct targets named by this source, never target history."""

    rel = resolved.relationship
    target_columns = tuple(rel["target_identity_columns"])
    fanned = is_fanned(rel)
    select_columns = ", ".join(quote(column) for column in source_columns)
    if fanned:
        source_relation = fanned_source_relation(rel["source_columns"][0])
        # The fan already dropped the elements that name nothing, and the
        # element text is never blank, so the scalar identity guard has
        # nothing left to exclude.
        valid = "TRUE"
    else:
        source_relation = "lodge_source"
        valid = valid_identity("source", source_columns, False, store)
    scratch = _require_scratch(result)

    def records() -> Iterator[dict[str, Any]]:
        # Loading a dimension executes SQL on the writer between pages. A separate
        # connection keeps that SQL from replacing the active source query.
        reader = store.additional_connection()
        failure: BaseException | None = None
        try:
            cursor = run_native(
                NativeOperation.TARGET_REQUEST_KEYS_SELECT,
                lambda: store.execute(
                    f"SELECT DISTINCT {select_columns} FROM {source_relation} source WHERE {valid}",
                    connection=reader,
                ),
            )
            with iter_native_batches(
                cursor, NativeOperation.TARGET_REQUEST_KEYS_DRAIN, batch_size=_PAGE
            ) as batches:
                for batch in batches:
                    page: list[dict[str, Any]] = []
                    copy_rows: list[tuple[str]] = []
                    for raw in batch.to_pylist():
                        raw_identity = {
                            target: raw[source]
                            for source, target in zip(source_columns, target_columns, strict=True)
                        }
                        if fanned:
                            decoded = _decoded_fanned_identity(raw_identity)
                            if decoded is None:
                                source_rows.record_event(
                                    "runtime.relationship_target_dimension.invalid_identity",
                                    items=1,
                                )
                                continue
                            raw_identity = decoded
                        identity = coerce_target_identity(
                            raw_identity, resolved.target_identity_types
                        )
                        if identity is None:
                            source_rows.record_event(
                                "runtime.relationship_target_dimension.invalid_identity", items=1
                            )
                            continue
                        row_key = _row_key(mapped_target(resolved).datatable_id, identity)
                        page.append({**raw, "row_key": row_key})
                        copy_rows.append((row_key,))
                    copy_started = start_stage()
                    copied = copy_insert_text_rows(
                        scratch.session,
                        table_name=temporary_key_table,
                        column_names=("row_key",),
                        rows=copy_rows,
                    )
                    source_rows.record_runtime(
                        "runtime.relationship_target_dimension.request_key_copy",
                        copy_started,
                        items=copied,
                    )
                    yield from page
        except GeneratorExit:
            raise
        except BaseException as exc:
            failure = exc
            raise
        finally:
            try:
                store.close_connection(reader)
            except BaseException as cleanup_error:
                if failure is None:
                    raise
                add_native_cleanup_failure_note(failure, cleanup_error)

    items, _bytes = load_dimension(
        store,
        f"lodge_requested_targets_{ordinal}",
        records(),
        typed_columns=source_columns,
        text_columns=("row_key",),
        source_rows=source_rows,
        runtime_prefix="runtime.relationship_target_dimension.requested_distinct",
    )
    return items


__all__ = ["create_join_targets", "create_source_entities", "create_targets"]
