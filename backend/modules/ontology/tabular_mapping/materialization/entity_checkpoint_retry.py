"""Adopt a complete entity checkpoint from a retained failed materialization."""

from __future__ import annotations

import uuid
from collections.abc import Callable

from sqlalchemy import func, text
from sqlmodel import Session, col, select

from backend.core.ontology.branch_visibility import same_scope_sql
from backend.core.runtime.sessions import apply_run_timeouts
from backend.models.tables.data_tables import DataTable
from backend.models.tables.tabular_materialization_scratch import TabularMaterializationRunEntity
from backend.models.tables.tabular_ontology import (
    TabularMaterializationPreparationCursor,
    TabularMaterializationRunCursor,
    TabularOntologyMapping,
    TabularOntologyMaterializationRun,
)
from backend.modules.ontology.projection.contract import ProjectionEnvelope
from backend.modules.ontology.projection.materialization_baseline import (
    has_intervening_materialization_attempt,
)
from backend.modules.ontology.projection.materialization_run_kind import MATERIALIZATION_RUN_KIND
from backend.modules.ontology.tabular_mapping.common import MappingValidation
from backend.modules.ontology.tabular_mapping.materialization.resume import (
    ResumeCursorContext,
)
from backend.modules.ontology.tabular_mapping.materialization.row_source import RowSource
from backend.modules.ontology.tabular_mapping.materialization.run_scratch import RunScratch

_REDUCING = frozenset({"latest_per_identity", "aggregate_per_identity", "time_series"})
_PAGE = 5_000


def copy_failed_entity_checkpoint(
    session: Session,
    *,
    run: TabularOntologyMaterializationRun,
    mapping: TabularOntologyMapping,
    datatable: DataTable,
    validation: MappingValidation,
    rows: RowSource,
    context: ResumeCursorContext,
    projection_envelope: ProjectionEnvelope,
    scratch: RunScratch,
    phase_checkpoint: Callable[[], None],
) -> bool:
    """Copy one retained, complete failed prefix into ``run``.

    The source run is locked for the whole bounded copy.  A destination cursor
    is published only after every ledger is copied; any missing or noncontiguous
    source data therefore falls through to the normal full replay.
    """
    if (
        validation.aggregation not in _REDUCING
        or run.source_transaction_id is None
        or (run.execution_options or {}).get("force_rebuild")
    ):
        return False
    source_guard = Session(bind=session.get_bind().engine)
    try:
        apply_run_timeouts(source_guard, MATERIALIZATION_RUN_KIND)
        prior = _find_prior(source_guard, run=run, context=context, rows=rows)
        if prior is None:
            return False
        prior_run, prior_cursor = prior
        if prior_run.source_transaction_id != datatable.live_transaction_id:
            return False
        if has_intervening_materialization_attempt(source_guard, baseline=prior_run, run=run):
            return False
        scratch.generation = uuid.uuid4()
        _copy_tables(
            session,
            prior_run_id=prior_run.id,
            prior_generation=prior_cursor.scratch_generation,
            run_id=run.id,
            generation=scratch.generation,
            rows_committed=prior_cursor.rows_committed,
            phase_checkpoint=phase_checkpoint,
        )
        _publish_cursor(
            session,
            run=run,
            source=prior_cursor,
            scratch_generation=scratch.generation,
            projection_run_id=projection_envelope.run_id,
            context=context,
        )
        run.rows_processed = prior_cursor.rows_committed
        session.add(run)
        phase_checkpoint()
        return True
    finally:
        source_guard.close()


def _find_prior(
    source: Session,
    *,
    run: TabularOntologyMaterializationRun,
    context: ResumeCursorContext,
    rows: RowSource,
) -> tuple[TabularOntologyMaterializationRun, TabularMaterializationRunCursor] | None:
    cursor = TabularMaterializationRunCursor
    candidate = TabularOntologyMaterializationRun
    result = source.exec(
        select(candidate, cursor)
        .join(cursor, col(cursor.run_id) == col(candidate.id))
        .where(
            col(candidate.id) != run.id,
            col(candidate.status) == "failed",
            col(candidate.lease_token).is_(None),
            col(candidate.project_id) == run.project_id,
            col(candidate.mapping_id) == run.mapping_id,
            col(candidate.datatable_id) == run.datatable_id,
            col(candidate.tenant_id).is_not_distinct_from(run.tenant_id),
            col(candidate.project_branch_id).is_not_distinct_from(run.project_branch_id),
            col(candidate.source_transaction_id) == run.source_transaction_id,
            col(cursor.failure_count) == 0,
            col(cursor.rows_committed) > 0,
            col(cursor.rows_committed) == rows.count,
            col(cursor.stream_fingerprint) == context.stream_fingerprint,
            col(cursor.head_row_keys_checksum) == context.head_row_keys_checksum,
            col(cursor.restart_cleanup_pending).is_(False),
        )
        .order_by(col(candidate.started_at).desc(), col(candidate.id).desc())
        .limit(1)
        .with_for_update(read=True, skip_locked=True, of=candidate)
    ).first()
    if result is None:
        return None
    prior_run, prior_cursor = result
    preparation = source.get(TabularMaterializationPreparationCursor, prior_run.id)
    if (
        preparation is None
        or not preparation.preparation_complete
        or preparation.prepared_row_count != rows.count
    ):
        return None
    from .prepared_resume import _published_rows_exist

    if not _published_rows_exist(source, preparation):
        return None
    if not _contiguous(source, prior_run.id, prior_cursor):
        return None
    if not _bindings_intact(source, prior_run, prior_cursor):
        return None
    if not _scratch_in_scope(source, prior_run, prior_cursor, run):
        return None
    return prior_run, prior_cursor


def _scratch_in_scope(
    session: Session,
    prior: TabularOntologyMaterializationRun,
    cursor: TabularMaterializationRunCursor,
    run: TabularOntologyMaterializationRun,
) -> bool:
    """The prior run's scratch was written under the retrying run's owner.

    A merge moves a branch-created mapping's run history to Main
    (``merge_mapping_runs``), failed attempts included, so a Main retry can
    meet a branch run whose relationship observations still carry the
    branch's label and bundle namespace. Copying them would publish bundles
    under the branch's namespace beside Main's.
    """

    # Raw SQL: the ORM would scope the read to the retrying run's owner and
    # never see the rows this looks for.
    return not session.execute(
        text(
            "SELECT 1 FROM tabular_materialization_run_relationship_observations observation "
            "WHERE observation.run_id = :run AND observation.generation = :generation "
            "AND NOT "
            + same_scope_sql("observation.project_branch_id", "CAST(:owner AS uuid)")
            + " LIMIT 1"
        ),
        {
            "run": prior.id,
            "generation": cursor.scratch_generation,
            "owner": run.project_branch_id,
        },
    ).first()


def _bindings_intact(
    session: Session,
    run: TabularOntologyMaterializationRun,
    cursor: TabularMaterializationRunCursor,
) -> bool:
    """A scratch counter cannot certify deleted, reassigned, or foreign outputs."""
    invalid = session.execute(
        text(f"""
        SELECT 1 FROM tabular_materialization_run_entities s
        LEFT JOIN entities e ON e.id = s.entity_id
        LEFT JOIN entity_tabular_contributions c ON c.id = s.contribution_id
        WHERE s.run_id = :run_id AND s.generation = :generation
          AND (e.id IS NULL OR c.id IS NULL OR e.archived_at IS NOT NULL
            OR e.project_id IS DISTINCT FROM :project_id
            OR e.tenant_id IS DISTINCT FROM :tenant_id
            OR c.project_id IS DISTINCT FROM :project_id
            OR c.tenant_id IS DISTINCT FROM :tenant_id
            OR NOT ({
            same_scope_sql(
                "c.project_branch_id", ":branch_id", left_table="entity_tabular_contributions"
            )
        })
            OR c.mapping_id IS DISTINCT FROM :mapping_id
            OR c.datatable_id IS DISTINCT FROM :datatable_id
            OR c.entity_id IS DISTINCT FROM s.entity_id
            OR c.row_key IS DISTINCT FROM s.row_key)
        LIMIT 1
    """),
        {
            "run_id": run.id,
            "generation": cursor.scratch_generation,
            "project_id": run.project_id,
            "tenant_id": run.tenant_id,
            "branch_id": run.project_branch_id,
            "mapping_id": run.mapping_id,
            "datatable_id": run.datatable_id,
        },
    ).first()
    return invalid is None


def _contiguous(
    source: Session, run_id: uuid.UUID, cursor: TabularMaterializationRunCursor
) -> bool:
    entity = TabularMaterializationRunEntity
    count, first, last = source.exec(
        select(func.count(), func.min(entity.ordinal), func.max(entity.ordinal)).where(
            col(entity.run_id) == run_id,
            col(entity.generation) == cursor.scratch_generation,
        )
    ).one()
    return count > 0 and count == cursor.rows_committed and first == 0 and last == count - 1


def _copy_tables(
    session: Session,
    *,
    prior_run_id: uuid.UUID,
    prior_generation: uuid.UUID,
    run_id: uuid.UUID,
    generation: uuid.UUID,
    rows_committed: int,
    phase_checkpoint: Callable[[], None],
) -> None:
    params = {
        "run_id": run_id,
        "generation": generation,
        "prior_run_id": prior_run_id,
        "prior_generation": prior_generation,
        "page": _PAGE,
    }
    for table, columns, keys in (
        (
            "tabular_materialization_run_entities",
            "ordinal,row_key,entity_id,contribution_id,identity_filter_key,"
            "identity_filter,is_new,compiled_existing,changed,property_purged",
            ("ordinal",),
        ),
        (
            "tabular_materialization_run_deferred_edges",
            "ordinal,mapping_ordinal,target_row_key,payload",
            ("ordinal",),
        ),
        ("tabular_materialization_run_keys", "kind,key,is_new", ("kind", "key")),
        (
            "tabular_materialization_run_relationship_observations",
            "mapping_id,row_key,relationship_id,branch_scope_id,bundle_id,"
            "created_at,updated_at,tenant_id,project_id,project_branch_id,projection_run_id,"
            "relationship_projection_run_id,source_entity_id,target_entity_id,evidence_id,"
            "mapping_ordinal,valid_from,valid_to",
            (
                "mapping_id",
                "row_key",
                "relationship_id",
                "target_entity_id",
                "evidence_id",
                "mapping_ordinal",
            ),
        ),
    ):
        after = None
        copied_count = 0
        while True:
            predicate = (
                ""
                if after is None
                else (
                    f"AND ({','.join(keys)}) > "
                    f"({','.join(':after_' + str(i) for i in range(len(keys)))})"
                )
            )
            page_params = dict(params)
            if after is not None:
                page_params.update({f"after_{i}": value for i, value in enumerate(after)})
            copied = session.execute(
                text(f"""
                WITH page AS (
                    SELECT {columns} FROM {table}
                    WHERE run_id=:prior_run_id AND generation=:prior_generation
                    {predicate} ORDER BY {",".join(keys)} LIMIT :page
                ), inserted AS (
                INSERT INTO {table} (run_id,generation,{columns})
                SELECT :run_id,:generation,{columns} FROM page
                RETURNING {",".join(keys)}
                ) SELECT {",".join(keys)}, count(*) OVER () FROM inserted
                ORDER BY {",".join(key + " DESC" for key in keys)} LIMIT 1
            """),
                page_params,
            ).first()
            if copied is None:
                break
            copied_count += copied[-1]
            after = tuple(copied[:-1])
            phase_checkpoint()
        if table == "tabular_materialization_run_entities" and copied_count != rows_committed:
            raise RuntimeError("entity checkpoint changed while copying its committed prefix")


def _publish_cursor(
    session: Session,
    *,
    run: TabularOntologyMaterializationRun,
    source: TabularMaterializationRunCursor,
    scratch_generation: uuid.UUID,
    projection_run_id: uuid.UUID,
    context: ResumeCursorContext,
) -> None:
    session.add(
        TabularMaterializationRunCursor(
            run_id=run.id,
            rows_committed=source.rows_committed,
            batch_seq=source.batch_seq,
            failure_count=0,
            identifier_claim_count=source.identifier_claim_count,
            restart_cleanup_pending=False,
            scratch_generation=scratch_generation,
            failure_samples=list(source.failure_samples),
            stream_fingerprint=context.stream_fingerprint,
            head_row_keys_checksum=context.head_row_keys_checksum,
            projection_run_id=projection_run_id,
        )
    )
