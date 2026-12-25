"""Bounded cleanup of property provenance produced by source materialization."""

from __future__ import annotations

import uuid
from collections.abc import Callable, Iterable
from typing import Any

from sqlalchemy import and_, delete, text
from sqlmodel import Session, col, select

from backend.models.knowledge.ontology_property_provenance import OntologyPropertyProvenance
from backend.modules.assets import AssetKind
from backend.modules.ontology.tabular_mapping.materialization.affected_scope import AffectedRowScope
from backend.modules.ontology.tabular_mapping.materialization.planner_hints import (
    bitmap_heap_reads,
)
from backend.modules.ontology.tabular_mapping.materialization.progress import (
    ProgressCallback,
    report_progress,
)


def delete_document_property_provenance(
    session: Session,
    *,
    document_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
) -> None:
    statement = delete(OntologyPropertyProvenance).where(
        col(OntologyPropertyProvenance.source_kind) == AssetKind.DOCUMENT.value,
        col(OntologyPropertyProvenance.source_id) == document_id,
    )
    session.execute(_tenant_filter(statement, tenant_id))


# Physical-order page for the fenced path: the covering
# (mapping_id, materialization_run_id) index bounds each candidate scan, a
# bitmap read collects row locations in page order, and the delete hits pages
# already in cache. The previous keyed pages re-scanned the whole mapping's
# provenance for every 5,000 ids and deleted them in random id order.
_PHYSICAL_PAGE_SQL = """
    DELETE FROM ontology_property_provenance
    WHERE ctid = ANY(ARRAY(
        SELECT ctid FROM ontology_property_provenance
        WHERE mapping_id = :mapping_id
          AND tenant_id IS NOT DISTINCT FROM CAST(:tenant_id AS UUID)
          {run_filter}
          AND NOT (target_kind = 'entity_property' AND entity_tabular_contribution_id IS NOT NULL)
        LIMIT :page_size
    ))
"""
_STALE_RUN_PAGE = text(_PHYSICAL_PAGE_SQL.format(run_filter="AND materialization_run_id = :run_id"))
_STALE_PROJECTION_PAGE = text(
    _PHYSICAL_PAGE_SQL.format(
        run_filter=(
            "AND materialization_run_id = :run_id "
            "AND projection_run_id IS DISTINCT FROM CAST(:projection_run_id AS UUID)"
        )
    )
)
_WHOLE_MAPPING_PAGE = text(_PHYSICAL_PAGE_SQL.format(run_filter=""))


def delete_stale_tabular_property_provenance(
    session: Session,
    *,
    mapping_id: uuid.UUID,
    materialization_run_id: uuid.UUID,
    predecessor_mapping_ids: Iterable[uuid.UUID] = (),
    tenant_id: uuid.UUID | None,
    current_projection_run_id: uuid.UUID | None = None,
    affected_scope: AffectedRowScope | None = None,
    page_size: int = 5_000,
    checkpoint: Callable[[], None] | None = None,
    progress_callback: ProgressCallback | None = None,
) -> int:
    """Delete stale rows in bounded, independently checkpointable pages."""

    predecessor_ids = list(predecessor_mapping_ids)
    if affected_scope is not None and predecessor_ids:
        raise ValueError("affected cleanup cannot remove predecessor mapping outputs")
    if checkpoint is not None and affected_scope is None:
        return _delete_stale_physical_pages(
            session,
            mapping_id=mapping_id,
            materialization_run_id=materialization_run_id,
            predecessor_ids=predecessor_ids,
            tenant_id=tenant_id,
            current_projection_run_id=current_projection_run_id,
            page_size=page_size,
            checkpoint=checkpoint,
            progress_callback=progress_callback,
        )
    stale_predicate = col(OntologyPropertyProvenance.materialization_run_id) != (
        materialization_run_id
    )
    # Contribution-owned property rows are the durable desired-state ledger.
    # A rerun may intentionally keep their identity and audit timestamps when
    # the source transaction is unchanged; cleanup must not erase that row
    # merely because the attempt has a new run id.
    if current_projection_run_id is not None:
        stale_predicate = stale_predicate | (
            col(OntologyPropertyProvenance.projection_run_id).is_distinct_from(
                current_projection_run_id
            )
        )
    durable_entity_property = and_(
        col(OntologyPropertyProvenance.target_kind) == "entity_property",
        col(OntologyPropertyProvenance.entity_tabular_contribution_id).is_not(None),
    )
    stale_predicate = stale_predicate & ~durable_entity_property
    current_ids = select(OntologyPropertyProvenance.id).where(
        col(OntologyPropertyProvenance.mapping_id) == mapping_id,
        stale_predicate,
    )
    if affected_scope is not None:
        current_ids = current_ids.where(
            affected_scope.predicate(
                col(OntologyPropertyProvenance.source_locator)["row_key"].astext
            )
        )
    id_statements = [_tenant_filter(current_ids, tenant_id)]
    if predecessor_ids:
        predecessor_ids_stmt = select(OntologyPropertyProvenance.id).where(
            col(OntologyPropertyProvenance.mapping_id).in_(predecessor_ids)
        )
        id_statements.append(_tenant_filter(predecessor_ids_stmt, tenant_id))
    if checkpoint is None:
        for ids_stmt in id_statements:
            _require_single_page(session, ids_stmt=ids_stmt, page_size=page_size)
    return sum(
        _delete_pages(
            session,
            ids_stmt=ids_stmt,
            tenant_id=tenant_id,
            page_size=page_size,
            checkpoint=checkpoint,
        )
        for ids_stmt in id_statements
    )


def _delete_stale_physical_pages(
    session: Session,
    *,
    mapping_id: uuid.UUID,
    materialization_run_id: uuid.UUID,
    predecessor_ids: list[uuid.UUID],
    tenant_id: uuid.UUID | None,
    current_projection_run_id: uuid.UUID | None,
    page_size: int,
    checkpoint: Callable[[], None],
    progress_callback: ProgressCallback | None,
) -> int:
    """Fenced full cleanup: one bounded index range per stale run, physical-order pages."""

    stale_runs = list(
        session.scalars(
            select(OntologyPropertyProvenance.materialization_run_id)
            .where(
                col(OntologyPropertyProvenance.mapping_id) == mapping_id,
                col(OntologyPropertyProvenance.materialization_run_id) != materialization_run_id,
                *(
                    ()
                    if tenant_id is None
                    else (col(OntologyPropertyProvenance.tenant_id) == tenant_id,)
                ),
            )
            .distinct()
        )
    )
    base = {"mapping_id": mapping_id, "tenant_id": tenant_id, "page_size": page_size}
    work: list[tuple[Any, dict[str, Any]]] = [
        (_STALE_RUN_PAGE, {**base, "run_id": stale_run}) for stale_run in stale_runs
    ]
    if current_projection_run_id is not None:
        work.append(
            (
                _STALE_PROJECTION_PAGE,
                {
                    **base,
                    "run_id": materialization_run_id,
                    "projection_run_id": current_projection_run_id,
                },
            )
        )
    work.extend(
        (_WHOLE_MAPPING_PAGE, {**base, "mapping_id": predecessor_id})
        for predecessor_id in dict.fromkeys(predecessor_ids)
    )
    deleted = 0
    report_progress(progress_callback, "property_provenance_cleanup", deleted, None)
    for statement, params in work:
        while True:
            with bitmap_heap_reads(session):
                result = session.execute(statement, params)
            page = max(int(getattr(result, "rowcount", 0) or 0), 0)
            if page == 0:
                break
            deleted += page
            session.flush()
            checkpoint()
            report_progress(progress_callback, "property_provenance_cleanup", deleted, None)
    return deleted


def _require_single_page(session: Session, *, ids_stmt: Any, page_size: int) -> None:
    candidate_ids = list(
        session.scalars(ids_stmt.order_by(col(OntologyPropertyProvenance.id)).limit(page_size + 1))
    )
    if len(candidate_ids) > page_size:
        raise RuntimeError(
            "stale property provenance exceeds one page; "
            "use the queued materialization path with a fenced checkpoint"
        )


def _delete_pages(
    session: Session,
    *,
    ids_stmt: Any,
    tenant_id: uuid.UUID | None,
    page_size: int,
    checkpoint: Callable[[], None] | None,
) -> int:
    if page_size <= 0:
        raise ValueError("page_size must be positive")
    deleted = 0
    while True:
        ids = list(
            session.scalars(ids_stmt.order_by(col(OntologyPropertyProvenance.id)).limit(page_size))
        )
        if not ids:
            return deleted
        statement = delete(OntologyPropertyProvenance).where(
            col(OntologyPropertyProvenance.id).in_(ids)
        )
        result = session.execute(_tenant_filter(statement, tenant_id))
        deleted += max(int(getattr(result, "rowcount", 0) or 0), 0)
        session.flush()
        if checkpoint is None:
            return deleted
        checkpoint()


def _tenant_filter(statement: Any, tenant_id: uuid.UUID | None) -> Any:
    tenant_column = col(OntologyPropertyProvenance.tenant_id)
    if tenant_id is None:
        return statement.where(tenant_column.is_(None))
    return statement.where(tenant_column == tenant_id)


__all__ = [
    "delete_document_property_provenance",
    "delete_stale_tabular_property_provenance",
]
