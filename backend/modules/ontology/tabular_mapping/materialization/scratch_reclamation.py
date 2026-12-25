"""Bounded reclamation of terminal materialization scratch rows."""

from __future__ import annotations

import logging
import uuid
from collections.abc import Iterator
from time import perf_counter, process_time
from typing import Any, cast

from sqlalchemy import bindparam, text
from sqlalchemy.exc import DBAPIError
from sqlmodel import Session

from backend.core.db.owner_operations import truncate_materialization_scratch
from backend.core.ontology.branch_visibility import same_scope_sql
from backend.models.tables.tabular_ontology import MATERIALIZATION_RUN_STATUSES
from backend.modules.ontology.tabular_mapping.materialization.metrics import (
    SCRATCH_RECLAMATION_CALLS,
    SCRATCH_RECLAMATION_CPU_SECONDS,
    SCRATCH_RECLAMATION_ROWS,
    SCRATCH_RECLAMATION_SECONDS,
)
from backend.modules.ontology.tabular_mapping.materialization.scratch_tables import (
    SCRATCH_TABLES,
    cursor_scope,
    scratch_physical_bytes,
    scratch_table,
)
from backend.modules.project_branches.main_references import bounded_statement

_BATCH_SIZE = 10_000
# Pairs evaluated per eligibility statement; a page usually fills from the first.
_PAIR_CHUNK = 64
_BACKLOG_PROBE_LIMIT = 10_001
_PHYSICAL_RECLAIM_MIN_BYTES = 256 * 1024 * 1024
_PHYSICAL_RECLAIM_LOCK_TIMEOUT_MS = 250
# Normal statements take milliseconds to a few seconds; this is the ceiling.
_STATEMENT_TIMEOUT_MS = 30_000
# Remaining tables wait for the next tick once one tick has spent this long.
_TICK_BUDGET_SECONDS = 45.0
_TERMINAL_STATUSES = tuple(MATERIALIZATION_RUN_STATUSES.terminal)
_PROPERTY_INDEX_TERMINAL_STATUSES = ("completed", "failed", "cancelled")
logger = logging.getLogger(__name__)


def _delete_sql(table_name: str) -> str:
    """Delete locked rows whose pair is still reclaimable in this snapshot.

    The rows were locked first, together with their runs. This statement takes
    a fresh snapshot, so a recovery pin or run state published before the lock
    was granted is visible here, and rows of a pair that stopped qualifying
    are left alone.
    """

    table_name = scratch_table(table_name)
    cursor_table, generation_column = cursor_scope(table_name)
    # An empty fingerprint cannot match a published stream and makes resume
    # initialize a fresh generation. Do not mark restart cleanup as already
    # initialized while its checkpoint still names the damaged generation.
    invalidation = (
        "stream_fingerprint = ''"
        if generation_column == "scratch_generation"
        else "preparation_complete = false"
    )
    return f"""
        WITH locked AS MATERIALIZED (
            SELECT candidate.ctid, candidate.run_id, candidate.generation
            FROM {table_name} candidate
            WHERE candidate.ctid = ANY(CAST(:locked_ctids AS tid[]))
        ), eligible AS MATERIALIZED (
            SELECT candidate.run_id, candidate.generation
            FROM (SELECT DISTINCT run_id, generation FROM locked) candidate
            {_eligibility_sql(table_name)}
        ), candidates AS MATERIALIZED (
            SELECT locked.ctid, locked.run_id, locked.generation
            FROM locked
            JOIN eligible
              ON eligible.run_id = locked.run_id
             AND eligible.generation = locked.generation
        ), invalidated AS (
            UPDATE {cursor_table} cursor SET {invalidation}
            FROM candidates
            WHERE cursor.run_id = candidates.run_id
              AND cursor.{generation_column} = candidates.generation
            RETURNING cursor.run_id
        )
        DELETE FROM {table_name} scratch
        WHERE scratch.ctid IN (SELECT ctid FROM candidates)
    """


def _eligibility_sql(table_name: str) -> str:
    """Joins and filter deciding whether ``candidate`` rows may be reclaimed.

    ``candidate`` is any relation with ``run_id`` and ``generation``: a scratch
    table, the distinct pairs enumerated from one, or the pairs of rows already
    locked. The decision depends only on the run and the generation, never on
    the rest of the row, so it is evaluated once per pair. Evaluating it per
    scratch row ran its correlated probes millions of times and held the
    scheduler for a long time on a large backlog.
    """

    table_name = scratch_table(table_name)
    cursor_table, generation_column = cursor_scope(table_name)
    # Obsolete generations of claimed runs wait until ownership ends. Reaping
    # them would hold the run lock through maintenance and block its commit fence.
    # Explicit recovery pins survive terminal-run expiry until recovery succeeds
    # or a newer completed run supersedes it. The retention probe stays a
    # correlated subplan (OFFSET 0); it runs once per pair, not per scratch row.
    return f"""
        JOIN tabular_ontology_materialization_runs run
          ON run.id = candidate.run_id
        LEFT JOIN {cursor_table} cursor
          ON cursor.run_id = candidate.run_id
        LEFT JOIN tabular_ontology_property_index_runs property_index
          ON property_index.materialization_run_id = candidate.run_id
          AND property_index.is_current
        WHERE ((
                run.status IN :terminal_statuses
                AND (
                    run.status != 'failed'
                    OR coalesce(run.completed_at, run.updated_at, run.started_at)
                        < now() - interval '24 hours'
                    OR EXISTS (
                        SELECT 1 FROM tabular_ontology_materialization_runs successor
                        WHERE successor.mapping_id = run.mapping_id
                          AND successor.datatable_id = run.datatable_id
                          AND successor.project_id = run.project_id
                          AND successor.tenant_id IS NOT DISTINCT FROM run.tenant_id
                          AND {
        same_scope_sql(
            "successor.project_branch_id",
            "run.project_branch_id",
            left_table="tabular_ontology_materialization_runs",
            right_table="tabular_ontology_materialization_runs",
        )
    }
                          AND successor.status = 'completed'
                          AND successor.started_at > run.started_at
                    )
                )
                AND (
                    property_index.id IS NULL
                    OR property_index.status IN :property_index_terminal_statuses
                )
              )
           OR (
                run.lease_token IS NULL
                AND run.status NOT IN ('running', 'stalled')
                AND cursor.run_id IS NOT NULL
                AND candidate.generation != cursor.{generation_column}
           ))
          AND NOT EXISTS (
              SELECT 1 FROM tabular_ontology_materialization_runs recovery
              WHERE recovery.mapping_id = run.mapping_id
                AND recovery.datatable_id = run.datatable_id
                AND recovery.project_id = run.project_id
                AND recovery.tenant_id IS NOT DISTINCT FROM run.tenant_id
                AND {
        same_scope_sql(
            "recovery.project_branch_id",
            "run.project_branch_id",
            left_table="tabular_ontology_materialization_runs",
            right_table="tabular_ontology_materialization_runs",
        )
    }
                AND recovery.status != 'completed'
                AND recovery.execution_options->'bounded_recovery'->>'checkpoint_run_id'
                    = run.id::text
                AND candidate.generation::text IN (
                    recovery.execution_options->'bounded_recovery'->>'scratch_generation',
                    recovery.execution_options->'bounded_recovery'->>'prepared_generation'
                )
                AND NOT EXISTS (
                    SELECT 1 FROM tabular_ontology_materialization_runs completed
                    WHERE completed.mapping_id = recovery.mapping_id
                      AND completed.datatable_id = recovery.datatable_id
                      AND completed.project_id = recovery.project_id
                      AND completed.tenant_id IS NOT DISTINCT FROM recovery.tenant_id
                      AND {
        same_scope_sql(
            "completed.project_branch_id",
            "recovery.project_branch_id",
            left_table="tabular_ontology_materialization_runs",
            right_table="tabular_ontology_materialization_runs",
        )
    }
                      AND completed.status = 'completed'
                      AND completed.created_at > recovery.created_at
                )
              OFFSET 0
          )
    """


def _scratch_pairs_sql(table_name: str) -> str:
    """Every distinct (run_id, generation) pair of one scratch table, in key order.

    Each scratch primary key begins with (run_id, generation), so a recursive
    skip scan visits each pair with one index descent instead of reading every
    row.
    """

    table_name = scratch_table(table_name)
    return f"""
        WITH RECURSIVE scratch_pairs(run_id, generation) AS (
            (
                SELECT scratch.run_id, scratch.generation
                FROM {table_name} scratch
                ORDER BY scratch.run_id, scratch.generation
                LIMIT 1
            )
            UNION ALL
            SELECT next_pair.run_id, next_pair.generation
            FROM scratch_pairs previous
            CROSS JOIN LATERAL (
                SELECT scratch.run_id, scratch.generation
                FROM {table_name} scratch
                WHERE (scratch.run_id, scratch.generation)
                    > (previous.run_id, previous.generation)
                ORDER BY scratch.run_id, scratch.generation
                LIMIT 1
            ) next_pair
        )
        SELECT run_id, generation FROM scratch_pairs
    """


def _eligible_among_sql(table_name: str) -> str:
    """The reclaimable subset of the given pairs, in the order they were given."""

    return f"""
        SELECT candidate.run_id, candidate.generation
        FROM unnest(CAST(:run_ids AS uuid[]), CAST(:generations AS uuid[]))
            WITH ORDINALITY AS candidate(run_id, generation, ordinal)
        {_eligibility_sql(table_name)}
        ORDER BY candidate.ordinal
    """


def _lock_pair_sql(table_name: str) -> str:
    """Lock one page of a pair's rows and the run that owns them.

    Serialize reclamation with run claim/recovery, not only scratch writes.
    Run identity is immutable. Keep lease/cursor owners serialized without
    blocking another generation's child-ledger foreign-key checks. The scan is
    one range of the run-leading primary key, bounded by the page budget; a
    statement spanning several pairs could be planned as a join over the whole
    table.
    """

    table_name = scratch_table(table_name)
    return f"""
        SELECT candidate.ctid::text
        FROM {table_name} candidate
        JOIN tabular_ontology_materialization_runs run
          ON run.id = candidate.run_id
        WHERE candidate.run_id = :run_id
          AND candidate.generation = :generation
        ORDER BY candidate.run_id, candidate.generation
        LIMIT :batch_size
        FOR UPDATE OF candidate SKIP LOCKED FOR NO KEY UPDATE OF run SKIP LOCKED
    """


def _execute_eligibility(session: Session, sql: str, params: dict[str, Any]) -> Any:
    statement = text(sql).bindparams(
        bindparam("terminal_statuses", expanding=True),
        bindparam("property_index_terminal_statuses", expanding=True),
    )
    return session.execute(
        statement,
        {
            "terminal_statuses": _TERMINAL_STATUSES,
            "property_index_terminal_statuses": _PROPERTY_INDEX_TERMINAL_STATUSES,
            **params,
        },
    )


Pair = tuple[uuid.UUID, uuid.UUID]


def _pair_params(pairs: list[Pair]) -> dict[str, list[uuid.UUID]]:
    return {
        "run_ids": [run_id for run_id, _ in pairs],
        "generations": [generation for _, generation in pairs],
    }


def _scratch_pairs(session: Session, table_name: str) -> list[Pair]:
    return [
        (row.run_id, row.generation)
        for row in session.execute(text(_scratch_pairs_sql(table_name))).all()
    ]


class _EligiblePairs:
    """One table's reclaimable pairs in key order, evaluated only as far as read.

    A page usually fills from the first pair or two, so eligibility runs over
    a chunk of pairs at a time. Results are kept, so the page lock and the
    backlog probe share one evaluation per pair.
    """

    def __init__(self, session: Session, table_name: str) -> None:
        self._session = session
        self._table_name = table_name
        self._pairs: list[Pair] | None = None
        self._evaluated = 0
        self._eligible: list[Pair] = []

    def __iter__(self) -> Iterator[Pair]:
        index = 0
        while True:
            while index < len(self._eligible):
                yield self._eligible[index]
                index += 1
            if not self._evaluate_next_chunk():
                return

    def _evaluate_next_chunk(self) -> bool:
        if self._pairs is None:
            self._pairs = _scratch_pairs(self._session, self._table_name)
        chunk = self._pairs[self._evaluated : self._evaluated + _PAIR_CHUNK]
        if not chunk:
            return False
        self._evaluated += len(chunk)
        rows = _execute_eligibility(
            self._session, _eligible_among_sql(self._table_name), _pair_params(chunk)
        ).all()
        self._eligible.extend((row.run_id, row.generation) for row in rows)
        return True


def _lock_page(
    session: Session, table_name: str, pairs: _EligiblePairs, *, batch_size: int
) -> list[str]:
    """Lock up to ``batch_size`` rows, walking eligible pairs in key order."""

    statement = text(_lock_pair_sql(table_name))
    locked: list[str] = []
    # Check the budget before drawing a pair: drawing past the last evaluated
    # pair evaluates the next chunk, which a full page does not need.
    remaining_pairs = iter(pairs)
    while len(locked) < batch_size:
        pair = next(remaining_pairs, None)
        if pair is None:
            break
        run_id, generation = pair
        locked.extend(
            session.execute(
                statement,
                {
                    "run_id": run_id,
                    "generation": generation,
                    "batch_size": batch_size - len(locked),
                },
            )
            .scalars()
            .all()
        )
    return locked


def explain_terminal_scratch_reclamation(
    session: Session, *, table_name: str, batch_size: int = _BATCH_SIZE
) -> Any:
    """Return PostgreSQL's plan for the page lock, the only bulk scratch row scan.

    Pair enumeration reads one index entry per pair, eligibility reads only
    pairs, and the delete reads locked rows by ctid, so this statement is
    where a plan regression would turn a bounded page into a table scan.
    """

    return session.execute(
        text(f"EXPLAIN (FORMAT JSON) {_lock_pair_sql(table_name)}"),
        {"run_id": uuid.uuid4(), "generation": uuid.uuid4(), "batch_size": batch_size},
    ).scalar_one()


def delete_terminal_scratch_batch(session: Session, *, batch_size: int = _BATCH_SIZE) -> int:
    """Delete one nonblocking page per table; the minute task owns the backlog.

    Every statement runs under a timeout. The reaper runs inside the
    scheduler's single tick, where one statement running for minutes stops
    every periodic task and connector dispatch behind it, and a backend
    orphaned by a container restart keeps its row locks until its statement
    ends.
    """

    started = perf_counter()
    cpu_started = process_time()
    deleted = 0
    with bounded_statement(session, _STATEMENT_TIMEOUT_MS):
        for table_kind, table_name in SCRATCH_TABLES.items():
            if perf_counter() - started > _TICK_BUDGET_SECONDS:
                logger.warning(
                    "materialization scratch reclamation stopped before %s; the %.0fs "
                    "budget for one tick is spent and the next tick continues",
                    table_kind,
                    _TICK_BUDGET_SECONDS,
                )
                break
            deleted += _reclaim_table(
                session, table_kind=table_kind, table_name=table_name, batch_size=batch_size
            )
        try:
            with session.begin_nested():
                _delete_drained_join_cursors(session, batch_size=batch_size)
        except Exception:  # noqa: BLE001 - cursor cleanup cannot hide reclaimed scratch work
            logger.exception("materialization join preparation cursor reclamation failed")
        try:
            with session.begin_nested():
                from backend.modules.ontology.tabular_mapping.property_index_work_cleanup import (
                    reclaim_property_index_work,
                )

                deleted += reclaim_property_index_work(session, batch_size=min(batch_size, 5_000))
        except Exception:  # noqa: BLE001 - index retention must not stop other maintenance
            logger.exception("certified property index work reclamation failed")
    SCRATCH_RECLAMATION_CALLS.inc()
    SCRATCH_RECLAMATION_ROWS.inc(deleted)
    SCRATCH_RECLAMATION_SECONDS.inc(perf_counter() - started)
    SCRATCH_RECLAMATION_CPU_SECONDS.inc(process_time() - cpu_started)
    return deleted


def _reclaim_page(
    session: Session, table_name: str, pairs: _EligiblePairs, *, batch_size: int
) -> int:
    """Delete one page of a table in the caller's transaction.

    The run locks taken here are held until the caller commits.
    """

    # Lock candidates and their owning runs before taking a fresh statement
    # snapshot of recovery pins. Admission takes the same run lock, so a
    # concurrently published pin cannot be missed.
    locked_ctids = _lock_page(session, table_name, pairs, batch_size=batch_size)
    if not locked_ctids:
        return 0
    result = _execute_eligibility(session, _delete_sql(table_name), {"locked_ctids": locked_ctids})
    return max(cast(Any, result).rowcount or 0, 0)


def _reclaim_table(session: Session, *, table_kind: str, table_name: str, batch_size: int) -> int:
    table_started = perf_counter()
    table_cpu_started = process_time()
    table_deleted = 0
    errors = 0
    pairs = _EligiblePairs(session, table_name)
    try:
        with session.begin_nested():
            table_deleted = _reclaim_page(session, table_name, pairs, batch_size=batch_size)
    except Exception:  # noqa: BLE001 - one scratch kind must not block the others
        logger.exception("materialization scratch reclamation failed for %s", table_kind)
        errors = 1
    backlog_estimate = 0
    try:
        with session.begin_nested():
            backlog_estimate = _bounded_backlog_estimate(
                session,
                table_name=table_name,
                pairs=pairs,
            )
    except Exception:  # noqa: BLE001 - telemetry cannot stop the next scratch kind
        logger.exception("materialization scratch backlog probe failed for %s", table_kind)
        errors = 1
    table_wall = perf_counter() - table_started
    table_cpu = process_time() - table_cpu_started
    try:
        with session.begin_nested():
            _record_table_telemetry(
                session,
                table_kind=table_kind,
                table_name=table_name,
                rows_reclaimed=table_deleted,
                wall_seconds=table_wall,
                cpu_seconds=table_cpu,
                errors=errors,
                backlog_estimate=backlog_estimate,
            )
    except Exception:  # noqa: BLE001 - telemetry cannot stop the next scratch kind
        logger.exception("materialization scratch telemetry write failed for %s", table_kind)
    return table_deleted


def reclaim_empty_scratch_storage(
    session: Session,
    *,
    minimum_bytes: int = _PHYSICAL_RECLAIM_MIN_BYTES,
) -> int:
    """Return disk from fully drained scratch tables without blocking live work.

    Ordinary ``DELETE`` plus autovacuum makes pages reusable but does not shrink
    indexes and does not reliably return an emptied relation to the storage
    volume. These six tables are transient by contract. Once their combined
    physical footprint is material, make a short bounded exclusive-lock attempt,
    recheck every table under that lock, and truncate them together only when
    all are still empty. Concurrent writers either make the lock unavailable or
    become visible to the recheck; neither can lose rows.
    """

    table_names = tuple(SCRATCH_TABLES.values())
    physical_bytes = scratch_physical_bytes(session, table_names)
    if physical_bytes < minimum_bytes:
        return 0

    try:
        with session.begin_nested():
            session.execute(
                text(f"SET LOCAL lock_timeout = '{_PHYSICAL_RECLAIM_LOCK_TIMEOUT_MS}ms'")
            )
            # The owner-privileged function takes the exclusive lock, rechecks
            # every table under it (descending each (run_id, generation)
            # primary key rather than scanning the heap), and truncates only
            # when all are still empty. TRUNCATE is not granted to the runtime
            # role because it bypasses row-level security.
            if not truncate_materialization_scratch(session):
                return 0
    except DBAPIError as exc:
        sqlstate = getattr(exc.orig, "sqlstate", None) or getattr(exc.orig, "pgcode", None)
        if sqlstate == "55P03":
            logger.debug("materialization scratch physical reclaim skipped; tables are busy")
            return 0
        raise

    reclaimed_bytes = max(
        0,
        physical_bytes - scratch_physical_bytes(session, table_names),
    )
    logger.info(
        "materialization scratch physical reclaim returned %d bytes across %d tables",
        reclaimed_bytes,
        len(table_names),
    )
    return reclaimed_bytes


def _delete_drained_join_cursors(session: Session, *, batch_size: int) -> None:
    session.execute(
        text(
            """
            DELETE FROM tabular_materialization_join_preparation_cursors cursor
            WHERE cursor.ctid IN (
                SELECT candidate.ctid
                FROM tabular_materialization_join_preparation_cursors candidate
                JOIN tabular_ontology_materialization_runs run ON run.id = candidate.run_id
                WHERE run.status IN :terminal_statuses
                  AND NOT EXISTS (
                      SELECT 1
                      FROM tabular_materialization_prepared_join_matches match
                      WHERE match.run_id = candidate.run_id
                        AND match.generation = candidate.generation
                  )
                ORDER BY candidate.run_id
                LIMIT :batch_size
                FOR UPDATE OF candidate SKIP LOCKED
            )
            """
        ).bindparams(bindparam("terminal_statuses", expanding=True)),
        {"terminal_statuses": _TERMINAL_STATUSES, "batch_size": batch_size},
    )


def _record_table_telemetry(
    session: Session,
    *,
    table_kind: str,
    table_name: str,
    rows_reclaimed: int,
    wall_seconds: float,
    cpu_seconds: float,
    errors: int,
    backlog_estimate: int,
) -> None:
    """Persist reaper work plus a bounded reclaimable-candidate measurement."""

    session.execute(
        text(
            """
            INSERT INTO tabular_materialization_scratch_telemetry (
                table_kind, reaper_calls, rows_reclaimed, wall_seconds,
                cpu_seconds, errors, rows_written, backlog_estimate, updated_at
            )
            SELECT :table_kind, 1, :rows_reclaimed, :wall_seconds,
                   :cpu_seconds, :errors, coalesce(stats.n_tup_ins, 0),
                   :backlog_estimate, now()
            FROM pg_class class
            LEFT JOIN pg_stat_user_tables stats ON stats.relid = class.oid
            WHERE class.oid = to_regclass(:table_name)
            ON CONFLICT (table_kind) DO UPDATE SET
                reaper_calls = tabular_materialization_scratch_telemetry.reaper_calls + 1,
                rows_reclaimed = tabular_materialization_scratch_telemetry.rows_reclaimed
                    + excluded.rows_reclaimed,
                wall_seconds = tabular_materialization_scratch_telemetry.wall_seconds
                    + excluded.wall_seconds,
                cpu_seconds = tabular_materialization_scratch_telemetry.cpu_seconds
                    + excluded.cpu_seconds,
                errors = tabular_materialization_scratch_telemetry.errors + excluded.errors,
                rows_written = excluded.rows_written,
                backlog_estimate = excluded.backlog_estimate,
                updated_at = excluded.updated_at
            """
        ),
        {
            "table_kind": table_kind,
            "table_name": table_name,
            "rows_reclaimed": rows_reclaimed,
            "wall_seconds": wall_seconds,
            "cpu_seconds": cpu_seconds,
            "errors": errors,
            "backlog_estimate": backlog_estimate,
        },
    )


def _bounded_backlog_estimate(session: Session, *, table_name: str, pairs: _EligiblePairs) -> int:
    """Count reclaimable rows exactly up to the probe cap, never total table rows.

    Every row of an eligible pair is reclaimable, so the count walks those
    pairs' primary-key ranges a chunk at a time and stops at the cap. A return
    equal to ``_BACKLOG_PROBE_LIMIT`` is an explicit lower bound. The reaper's
    next minute will keep draining it; the probe itself stays bounded.
    """

    statement = text(
        f"""
        SELECT count(*)
        FROM (
            SELECT 1
            FROM unnest(CAST(:run_ids AS uuid[]), CAST(:generations AS uuid[]))
                AS pair(run_id, generation)
            CROSS JOIN LATERAL (
                SELECT 1
                FROM {scratch_table(table_name)} candidate
                WHERE candidate.run_id = pair.run_id
                  AND candidate.generation = pair.generation
                LIMIT :remaining
            ) pair_rows
            LIMIT :remaining
        ) reclaimable
        """
    )
    counted = 0
    chunk: list[Pair] = []
    for pair in pairs:
        chunk.append(pair)
        if len(chunk) < _PAIR_CHUNK:
            continue
        counted += _count_chunk(session, statement, chunk, _BACKLOG_PROBE_LIMIT - counted)
        chunk = []
        if counted >= _BACKLOG_PROBE_LIMIT:
            return counted
    if chunk:
        counted += _count_chunk(session, statement, chunk, _BACKLOG_PROBE_LIMIT - counted)
    return counted


def _count_chunk(session: Session, statement: Any, chunk: list[Pair], remaining: int) -> int:
    return int(
        session.execute(statement, {**_pair_params(chunk), "remaining": remaining}).scalar_one()
    )


__all__ = [
    "delete_terminal_scratch_batch",
    "explain_terminal_scratch_reclamation",
    "reclaim_empty_scratch_storage",
]
