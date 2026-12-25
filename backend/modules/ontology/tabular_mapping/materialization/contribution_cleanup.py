"""Reconcile tabular evidence against the completed generation's exact outputs."""

from __future__ import annotations

import uuid
from collections.abc import Callable
from typing import Any

from sqlalchemy import ColumnElement, Text, cast, delete, literal, text, tuple_
from sqlmodel import Session, col, select

from backend.models.tables.tabular_materialization_scratch import (
    TabularMaterializationRunEntity,
    TabularMaterializationRunKey,
)
from backend.models.tables.tabular_ontology import (
    EntityTabularContribution,
    TabularOntologyMapping,
    TabularOntologyMaterializationRun,
)
from backend.modules.ontology.tabular_mapping.common import _tenant_filter
from backend.modules.ontology.tabular_mapping.materialization.affected_scope import AffectedRowScope
from backend.modules.ontology.tabular_mapping.materialization.planner_hints import (
    bitmap_heap_reads,
)
from backend.modules.ontology.tabular_mapping.materialization.progress import (
    ProgressCallback,
    report_progress,
)
from backend.modules.ontology.tabular_mapping.materialization.run_scratch import (
    KIND_CONTRIBUTION_ID,
)

STALE_CONTRIBUTION_DELETE_BATCH_SIZE = 5_000
# Superseded mapping versions are deleted in physical-order pages: a bitmap
# heap scan collects the next page of row locations (prefetched, in page
# order), then the delete hits pages already in cache. Paging 5,000 ids in
# key order read one cold page per row instead.
SUPERSEDED_MAPPING_DELETE_PAGE_SIZE = 50_000
_SUPERSEDED_MAPPING_PAGE_SQL = text(
    """
    DELETE FROM entity_tabular_contributions
    WHERE ctid = ANY(ARRAY(
        SELECT ctid FROM entity_tabular_contributions
        WHERE tenant_id IS NOT DISTINCT FROM CAST(:tenant_id AS UUID)
          AND mapping_id = :mapping_id
          AND project_id = :project_id
        LIMIT :page_size
    ))
    """
)


def delete_stale_contribution_rows(
    session: Session,
    *,
    mapping: TabularOntologyMapping,
    tenant_id: uuid.UUID | None,
    run: TabularOntologyMaterializationRun,
    predecessor_mapping_ids: list[uuid.UUID],
    predecessor_relationship_mapping_ids: list[uuid.UUID],
    current_projection_run_id: uuid.UUID | None = None,
    active_run_generation: uuid.UUID | None = None,
    phase_checkpoint: Callable[[], None] | None = None,
    progress_callback: ProgressCallback | None = None,
    page_size: int = STALE_CONTRIBUTION_DELETE_BATCH_SIZE,
    affected_scope: AffectedRowScope | None = None,
) -> int:
    if page_size <= 0:
        raise ValueError("page_size must be positive")
    deleted_total = 0

    def progress(deleted: int) -> None:
        report_progress(progress_callback, "cleaning_record_sources", deleted_total + deleted, None)

    progress(0)
    # Durable scratch is the active set when present. This lets unchanged rows
    # retain their contribution tuple and provenance stamps while stale rows
    # still disappear after success. The older run/projection predicate remains
    # for synchronous callers without a scratch ledger and for retry cleanup.
    stale_predicate: ColumnElement[bool]
    if active_run_generation is not None:
        # Correlate through existing row-key/set indexes. A run-sized NOT IN
        # can spill into a repeatedly rescanned materialized subplan.
        active_entity = (
            select(TabularMaterializationRunEntity.contribution_id)
            .where(
                col(TabularMaterializationRunEntity.run_id) == run.id,
                col(TabularMaterializationRunEntity.generation) == active_run_generation,
                col(TabularMaterializationRunEntity.row_key)
                == col(EntityTabularContribution.row_key),
                col(TabularMaterializationRunEntity.contribution_id)
                == col(EntityTabularContribution.id),
            )
            .exists()
        )
        active_other = (
            select(TabularMaterializationRunKey.key)
            .where(
                col(TabularMaterializationRunKey.run_id) == run.id,
                col(TabularMaterializationRunKey.generation) == active_run_generation,
                col(TabularMaterializationRunKey.kind) == KIND_CONTRIBUTION_ID,
                col(TabularMaterializationRunKey.key) == cast(EntityTabularContribution.id, Text),
            )
            .exists()
        )
        stale_predicate = ~active_entity & ~active_other
    else:
        stale_predicate = col(EntityTabularContribution.materialization_run_id) != run.id
    if current_projection_run_id is not None and active_run_generation is None:
        stale_predicate = stale_predicate | (
            col(EntityTabularContribution.projection_run_id).is_distinct_from(
                current_projection_run_id
            )
        )
    cleanup_ids = _tenant_filter(
        select(
            EntityTabularContribution.id,
            EntityTabularContribution.row_key,
            stale_predicate.label("is_stale"),
        ).where(col(EntityTabularContribution.mapping_id) == mapping.id),
        EntityTabularContribution,
        tenant_id,
    )
    if affected_scope is not None:
        if predecessor_mapping_ids or predecessor_relationship_mapping_ids:
            raise ValueError("incremental cleanup cannot remove predecessor mappings")
        cleanup_ids = cleanup_ids.where(
            affected_scope.predicate(col(EntityTabularContribution.row_key))
        )
    id_statements = [cleanup_ids]
    # Every row of a superseded version is stale, so on the fenced path one
    # whole-mapping delete subsumes that version's relationship-only statement.
    superseded_ids = (
        list(dict.fromkeys(predecessor_mapping_ids)) if phase_checkpoint is not None else []
    )
    for predecessor_id in dict.fromkeys(predecessor_relationship_mapping_ids):
        if predecessor_id in superseded_ids:
            continue
        id_statements.append(
            _tenant_filter(
                select(
                    EntityTabularContribution.id,
                    EntityTabularContribution.row_key,
                    col(EntityTabularContribution.relationship_id).is_not(None).label("is_stale"),
                ).where(col(EntityTabularContribution.mapping_id) == predecessor_id),
                EntityTabularContribution,
                tenant_id,
            )
        )
    if phase_checkpoint is None:
        # Synchronous callers have no durable fence: keep superseded mappings
        # on the single bounded page path too.
        for predecessor_id in dict.fromkeys(predecessor_mapping_ids):
            id_statements.append(
                _tenant_filter(
                    select(
                        EntityTabularContribution.id,
                        EntityTabularContribution.row_key,
                        literal(True).label("is_stale"),
                    ).where(col(EntityTabularContribution.mapping_id) == predecessor_id),
                    EntityTabularContribution,
                    tenant_id,
                )
            )
    id_statements = [
        statement.where(col(EntityTabularContribution.project_id) == mapping.project_id)
        for statement in id_statements
    ]
    if phase_checkpoint is None:
        for ids_stmt in id_statements:
            progress(0)
            _require_single_contribution_page(
                session,
                ids_stmt=ids_stmt,
                page_size=page_size,
            )
    for ids_stmt in id_statements:
        deleted_total += _delete_contribution_pages(
            session,
            ids_stmt=ids_stmt,
            tenant_id=tenant_id,
            project_id=mapping.project_id,
            phase_checkpoint=phase_checkpoint,
            page_size=page_size,
            progress=progress,
        )
    if phase_checkpoint is not None:
        for predecessor_id in superseded_ids:
            deleted_total += _delete_superseded_mapping_rows(
                session,
                mapping_id=predecessor_id,
                tenant_id=tenant_id,
                project_id=mapping.project_id,
                phase_checkpoint=phase_checkpoint,
                progress=progress,
            )
    return deleted_total


def _delete_superseded_mapping_rows(
    session: Session,
    *,
    mapping_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
    project_id: uuid.UUID,
    phase_checkpoint: Callable[[], None],
    progress: Callable[[int], None],
) -> int:
    """Delete every contribution of one superseded mapping in physical-order pages.

    No candidate or retention check applies: the whole version is stale. Each
    page is fenced by the same checkpoint as the keyed pages, so a lost lease
    or conflict costs at most one page. A row whose location moved between
    the inner read and the delete is simply picked up by the next page.
    """

    deleted = 0
    params = {
        "tenant_id": str(tenant_id) if tenant_id is not None else None,
        "mapping_id": mapping_id,
        "project_id": project_id,
        "page_size": SUPERSEDED_MAPPING_DELETE_PAGE_SIZE,
    }
    while True:
        progress(deleted)
        with bitmap_heap_reads(session):
            result = session.execute(_SUPERSEDED_MAPPING_PAGE_SQL, params)
        page_deleted = max(int(getattr(result, "rowcount", 0) or 0), 0)
        deleted += page_deleted
        session.flush()
        phase_checkpoint()
        if page_deleted == 0:
            progress(deleted)
            return deleted


def _require_single_contribution_page(
    session: Session,
    *,
    ids_stmt: Any,
    page_size: int,
) -> None:
    candidate_ids = list(
        session.scalars(
            ids_stmt.where(ids_stmt.selected_columns.is_stale)
            .order_by(col(EntityTabularContribution.row_key), col(EntityTabularContribution.id))
            .limit(page_size + 1)
        )
    )
    if len(candidate_ids) > page_size:
        raise RuntimeError(
            "stale contributions exceed one page; "
            "use the queued materialization path with a fenced phase checkpoint"
        )


def _delete_contribution_pages(
    session: Session,
    *,
    ids_stmt: Any,
    tenant_id: uuid.UUID | None,
    project_id: uuid.UUID,
    phase_checkpoint: Callable[[], None] | None,
    page_size: int,
    progress: Callable[[int], None],
) -> int:
    """Delete one bounded ID window at a time and fence every durable page."""

    deleted = 0
    last_key: tuple[str, uuid.UUID] | None = None
    while True:
        progress(deleted)
        page = ids_stmt
        if last_key is not None:
            page = page.where(
                tuple_(col(EntityTabularContribution.row_key), col(EntityTabularContribution.id))
                > last_key
            )
        # Eligibility is a boolean output, not a WHERE filter. This bounds
        # retained-row checks too, and lets the covering mapping/row index
        # produce a page without scanning unrelated UUIDs or old merge prefixes.
        candidates = session.execute(
            page.order_by(
                col(EntityTabularContribution.row_key), col(EntityTabularContribution.id)
            ).limit(page_size)
        ).all()
        if not candidates:
            return deleted
        ids = [row.id for row in candidates if row.is_stale]
        if ids:
            statement = _tenant_filter(
                delete(EntityTabularContribution).where(
                    col(EntityTabularContribution.id).in_(ids),
                    col(EntityTabularContribution.project_id) == project_id,
                ),
                EntityTabularContribution,
                tenant_id,
            )
            with bitmap_heap_reads(session):
                result = session.execute(statement)
            deleted += max(int(getattr(result, "rowcount", 0) or 0), 0)
            session.flush()
        if phase_checkpoint is not None:
            phase_checkpoint()
        progress(deleted)
        # Advance even when every candidate is retained. A retry starts a
        # fresh cursor after its fence check and safely revisits retained rows.
        last_key = (candidates[-1].row_key, candidates[-1].id)
