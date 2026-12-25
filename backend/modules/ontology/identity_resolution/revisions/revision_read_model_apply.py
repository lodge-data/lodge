"""Batched application of a staged entity read model.

Split from ``revision_read_model`` so the staging (what the activation
transaction needs) and the rewrite (what runs after it) read separately.
"""

from __future__ import annotations

import time
import uuid
from collections.abc import Callable, Mapping, Sequence
from contextlib import nullcontext
from dataclasses import dataclass
from time import perf_counter

from sqlalchemy import text
from sqlmodel import Session, col, select

from backend.core.ontology.branch_scope import selected_branch_scope
from backend.models.knowledge.entities import Entity
from backend.modules.ontology.identity_resolution.revisions.revision_derived_survivors import (
    AFFECTED_SURVIVORS_TABLE,
    affected_survivors_hold_profile_edits,
    unfold_profile_edits_sql,
)
from backend.modules.ontology.identity_resolution.revisions.revision_derived_survivors_sql import (
    derive_survivor_values_sql,
)
from backend.modules.ontology.identity_resolution.revisions.revision_read_model import (
    REWRITE_OWNER_PREDICATE,
    TENANT_PREDICATE,
    ActivationRunProgress,
    ReadModelStaging,
    read_model_params,
    record_activation_stage_timing,
)

# Rows per batched read-model statement. Sized so a batch's hash join and the
# fold's DISTINCT ON sort stay in memory, and so each batch commits within
# seconds: that is the cancel latency and the longest any row lock is held.
READ_MODEL_BATCH_SIZE = 10_000
# Pause after a committed batch that wrote rows, as a fraction of the time the
# batch took. The rewrite is write-heavy on a table the whole product reads;
# yielding between batches keeps interactive queries moving instead of
# queueing behind saturated I/O for the whole rewrite. Empty batches and the
# last batch of a statement do not pause.
READ_MODEL_BATCH_PAUSE_RATIO = 0.25
READ_MODEL_BATCH_PAUSE_MAX_SECONDS = 2.0


def apply_read_model(
    session: Session,
    *,
    staging: ReadModelStaging,
    actor_id: uuid.UUID | None,
    stage_timings: dict[str, float] | None = None,
    run_progress: ActivationRunProgress | None = None,
    commit_each_batch: bool = False,
    input_review_id: uuid.UUID | None = None,
) -> None:
    """Rewrite ``entities`` from the staged membership tables, in batches.

    ``actor_id`` is the person whose current authority admits each batch's
    writes to records that access rules depend on. It is the activating
    person in the activation transaction, and whoever can authorize the
    owed rewrite when it is finished later (``revision_read_model_sync``).

    ``commit_each_batch`` is the caller's commit policy: the resolution worker
    commits every batch so the rewrite never holds one long transaction or
    its row locks, and the admin path keeps activation atomic. Each statement
    is idempotent, so re-running after an interruption only re-scans rows
    that are already in their final state.
    """

    params = read_model_params(staging)
    archive_ranges = _key_ranges(
        session,
        key_table="tmp_entity_graph_archive_members",
        key_column="member_entity_id",
    )
    canonical_ranges = _key_ranges(
        session,
        key_table="tmp_entity_graph_new_merged_members",
        key_column="canonical_entity_id",
    )
    started = perf_counter()
    _execute_batched(
        session,
        statement=f"""
            UPDATE entities AS entity_row
            SET archived_at = :archived_at,
                archived_reason = :merge_reason,
                updated_at = :timestamp
            FROM tmp_entity_graph_archive_members archive_member
            WHERE entity_row.project_id = :project_id
              {TENANT_PREDICATE}
              {REWRITE_OWNER_PREDICATE}
              AND entity_row.id = archive_member.member_entity_id
              AND entity_row.archived_at IS NULL
              {_batch_predicate("archive_member.member_entity_id")}
            """,
        params=params,
        actor_id=actor_id,
        input_review_id=input_review_id,
        ranges=archive_ranges,
        run_progress=run_progress,
        commit_each_batch=commit_each_batch,
        operation="graph_archive_members",
        label="Retiring merged entities",
    )
    record_activation_stage_timing(stage_timings, "read_model.archive_members", started)
    started = perf_counter()
    _execute_batched(
        session,
        statement=f"""
            UPDATE entities AS entity_row
            SET archived_at = NULL,
                updated_at = :timestamp
            FROM (
                SELECT DISTINCT canonical_entity_id
                FROM tmp_entity_graph_new_merged_members
                WHERE TRUE {_batch_predicate("canonical_entity_id")}
            ) new_canonical
            WHERE entity_row.project_id = :project_id
              {TENANT_PREDICATE}
              {REWRITE_OWNER_PREDICATE}
              AND entity_row.id = new_canonical.canonical_entity_id
              AND entity_row.archived_at IS NOT NULL
            """,
        params=params,
        actor_id=actor_id,
        input_review_id=input_review_id,
        ranges=canonical_ranges,
        run_progress=run_progress,
        commit_each_batch=commit_each_batch,
        operation="graph_restore_canonicals",
        label="Restoring surviving entities",
    )
    record_activation_stage_timing(stage_timings, "read_model.restore_canonicals", started)
    started = perf_counter()
    # A survivor's properties and aliases are derived from its own values and
    # its foldable members' (the member keeps its own, so a split restores
    # it): see ``revision_derived_survivors``. Only survivors whose membership
    # changed in this activation are recomputed.
    derive_statement = derive_survivor_values_sql(
        tenant_predicate=TENANT_PREDICATE,
        owner_predicate=REWRITE_OWNER_PREDICATE,
        batch_predicate=_batch_predicate("canonical_entity_id"),
    )
    affected_ranges = _key_ranges(
        session,
        key_table=AFFECTED_SURVIVORS_TABLE,
        key_column="canonical_entity_id",
    )
    _execute_batched(
        session,
        statement=derive_statement,
        params=params,
        actor_id=actor_id,
        input_review_id=input_review_id,
        ranges=affected_ranges,
        run_progress=run_progress,
        commit_each_batch=commit_each_batch,
        operation="graph_fold_member_identity",
        label="Combining merged entity details",
        on_batch_rows=lambda folded_ids: _resync_typed_values(
            session, params=params, entity_ids=folded_ids
        ),
    )
    record_activation_stage_timing(stage_timings, "read_model.fold_member_identity", started)
    started = perf_counter()
    # Profile edits a split released leave the survivor with the member.
    if affected_survivors_hold_profile_edits(session):
        _execute_batched(
            session,
            statement=unfold_profile_edits_sql(
                tenant_predicate=TENANT_PREDICATE,
                owner_predicate=REWRITE_OWNER_PREDICATE,
                batch_predicate=_batch_predicate("canonical_entity_id"),
            ),
            params=params,
            actor_id=actor_id,
            input_review_id=input_review_id,
            ranges=affected_ranges,
            run_progress=run_progress,
            commit_each_batch=commit_each_batch,
            operation="graph_unfold_profile_edits",
            label="Returning released profile edits",
        )
    record_activation_stage_timing(stage_timings, "read_model.unfold_profile_edits", started)
    if staging.previous_has_memberships:
        started = perf_counter()
        _execute_batched(
            session,
            statement=f"""
                UPDATE entities AS entity_row
                SET archived_at = NULL,
                    updated_at = :timestamp
                FROM tmp_entity_graph_restore_previous_members previous_member
                WHERE entity_row.project_id = :project_id
                  {TENANT_PREDICATE}
                  {REWRITE_OWNER_PREDICATE}
                  AND entity_row.id = previous_member.member_entity_id
                  AND entity_row.archived_at IS NOT NULL
                  {_batch_predicate("previous_member.member_entity_id")}
                """,
            params=params,
            actor_id=actor_id,
            input_review_id=input_review_id,
            ranges=_key_ranges(
                session,
                key_table="tmp_entity_graph_restore_previous_members",
                key_column="member_entity_id",
            ),
            run_progress=run_progress,
            commit_each_batch=commit_each_batch,
            operation="graph_restore_previous_members",
            label="Restoring previously merged entities",
        )
        record_activation_stage_timing(
            stage_timings, "read_model.restore_previous_members", started
        )
    if run_progress is not None:
        run_progress.operation_clear()


def _resync_typed_values(
    session: Session, *, params: Mapping[str, object], entity_ids: Sequence[uuid.UUID]
) -> None:
    """Rebuild the typed property index of canonicals whose properties were folded.

    The fold gap-fills ``entities.properties`` in SQL, so the typed rows
    filters and geo placement read would otherwise keep describing the
    canonical without the properties its members carried.
    """

    from backend.modules.ontology.property_values.entity_bulk import (
        sync_existing_entity_property_values,
    )

    tenant_id = params["tenant_id"]
    branch_id = params["rewrite_branch_id"]
    scope = nullcontext() if branch_id is None else selected_branch_scope(uuid.UUID(str(branch_id)))
    with scope:
        # The fold wrote ``properties`` in SQL; refresh any copy the session
        # already holds so the typed rows are built from the folded values.
        session.scalars(
            select(Entity)
            .where(col(Entity.id).in_(list(entity_ids)))
            .execution_options(populate_existing=True)
        ).all()
        sync_existing_entity_property_values(
            session,
            tenant_id=None if tenant_id is None else uuid.UUID(str(tenant_id)),
            project_id=uuid.UUID(str(params["project_id"])),
            entity_ids=list(entity_ids),
        )


def _batch_predicate(column: str) -> str:
    """Restrict ``column`` to the half-open key range of the current batch.

    Both bounds are always bound (the first batch starts at the zero uuid),
    so the predicate is a plain btree range and each batch is one index
    range probe on the temp table rather than a scan.
    """

    return f"""
              AND {column} > :batch_after
              AND {column} <= :batch_upper"""


_FIRST_BATCH_AFTER = uuid.UUID(int=0)


@dataclass(frozen=True)
class _KeyRanges:
    """Batch boundaries over one temp-table key column, computed in one query."""

    total: int
    key_table: str
    key_column: str
    # (after, upper, cumulative keys through this batch), in key order.
    bounds: tuple[tuple[uuid.UUID, uuid.UUID, int], ...]


def _key_ranges(session: Session, *, key_table: str, key_column: str) -> _KeyRanges:
    rows = session.execute(
        text(
            f"""
            WITH numbered AS (
                SELECT
                    batch_key,
                    row_number() OVER (ORDER BY batch_key) AS position,
                    count(*) OVER () AS total
                FROM (SELECT DISTINCT {key_column} AS batch_key FROM {key_table}) keys
            )
            SELECT batch_key, position
            FROM numbered
            WHERE position % :batch_size = 0 OR position = total
            ORDER BY position
            """
        ),
        {"batch_size": READ_MODEL_BATCH_SIZE},
    ).all()
    bounds: list[tuple[uuid.UUID, uuid.UUID, int]] = []
    after = _FIRST_BATCH_AFTER
    for upper, position in rows:
        bounds.append((after, upper, int(position)))
        after = upper
    return _KeyRanges(
        total=int(rows[-1][1]) if rows else 0,
        key_table=key_table,
        key_column=key_column,
        bounds=tuple(bounds),
    )


def _execute_batched(
    session: Session,
    *,
    statement: str,
    params: Mapping[str, object],
    actor_id: uuid.UUID | None,
    ranges: _KeyRanges,
    run_progress: ActivationRunProgress | None,
    commit_each_batch: bool,
    operation: str,
    label: str,
    input_review_id: uuid.UUID | None = None,
    on_batch_rows: Callable[[list[uuid.UUID]], None] | None = None,
) -> None:
    """Run ``statement`` once per key range in ``ranges``.

    The statement must embed ``_batch_predicate`` on the range's key column;
    without it every batch would rewrite the whole table, so that is checked
    rather than trusted. After every batch the caller's commit policy runs
    and its progress is advanced, which is where an operator cancel is
    observed. A statement given ``on_batch_rows`` must end in
    ``RETURNING <id>``; the callback receives the ids the batch wrote, in the
    batch's transaction, before it commits.
    """

    if ":batch_after" not in statement or ":batch_upper" not in statement:
        raise ValueError("batched statement is missing its key-range predicate")
    if ranges.total == 0:
        return
    if run_progress is not None:
        run_progress.operation_start(
            operation,
            label=label,
            unit="entities",
            total=ranges.total,
        )
    last_upper = ranges.bounds[-1][1]
    for batch_after, batch_upper, completed in ranges.bounds:
        batch_started = time.monotonic()
        from backend.modules.permissions.data_access.grant_inputs import grant_input_writer

        identifiers = []
        if actor_id is not None:
            identifiers = list(
                session.execute(
                    text(
                        f"SELECT DISTINCT {ranges.key_column} FROM {ranges.key_table} "
                        f"WHERE {ranges.key_column}>:after AND {ranges.key_column}<=:upper"
                    ),
                    {"after": batch_after, "upper": batch_upper},
                ).scalars()
            )
        admission = (
            grant_input_writer(
                session,
                uuid.UUID(str(params["project_id"])),
                actor_id,
                kind="entity",
                target_ids=identifiers,
                resolution_review_id=input_review_id,
            )
            if actor_id is not None
            else nullcontext()
        )
        with admission:
            result = session.execute(
                text(statement),
                {**params, "batch_after": batch_after, "batch_upper": batch_upper},
            )
            written = list(result.scalars()) if on_batch_rows is not None else []
        if on_batch_rows is not None and written:
            on_batch_rows(written)
        if commit_each_batch:
            session.commit()
            if batch_upper != last_upper and int(getattr(result, "rowcount", 0) or 0) > 0:
                time.sleep(
                    min(
                        READ_MODEL_BATCH_PAUSE_MAX_SECONDS,
                        (time.monotonic() - batch_started) * READ_MODEL_BATCH_PAUSE_RATIO,
                    )
                )
        if run_progress is not None:
            run_progress.operation_progress_set(completed)


__all__ = [
    "READ_MODEL_BATCH_SIZE",
    "apply_read_model",
]
