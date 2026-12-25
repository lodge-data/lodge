"""Query helpers for the admin ontology completeness endpoint."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import String, Uuid, column, func, or_, union_all, values
from sqlalchemy.sql.selectable import ScalarSelect
from sqlmodel import Session, col, select

from backend.core.ontology.branch_scope import exact_branch_scope_clause
from backend.models.knowledge.ontology_projections import OntologyProjectionRun
from backend.models.tables.read_cursors import CONSUMER_OBSERVATION_MAPPING, DataTableReadCursor
from backend.models.tables.tabular_ontology import (
    TabularOntologyMaterializationRun,
    TabularOntologyProfile,
)

_SUCCESS_STATUSES = {"completed", "completed_with_errors"}


def _normalise(dt: datetime | None) -> datetime | None:
    if dt is None:
        return None
    if dt.tzinfo is None:
        return dt
    # Several legacy projection columns are stored as PostgreSQL
    # timestamp-without-time-zone values. SQLAlchemy hands those back
    # as naive datetimes in the DB/session wall clock, while source
    # assets often use aware timestamps. Normalize aware values into
    # the same local-naive frame before freshness comparisons.
    return dt.astimezone().replace(tzinfo=None)


def _project_tenant_filter(stmt: Any, model: Any, tenant_id: uuid.UUID | None) -> Any:
    """Scope by tenant while preserving project-scoped legacy rows.

    Some pre-tenant backfills stamped ``project_id`` correctly but
    left asset-level ``tenant_id`` NULL. Project access is already
    checked before this filter, so tenanted projects should include
    those legacy rows instead of rendering an empty dashboard.
    """

    tenant_col = col(model.tenant_id)
    if tenant_id is None:
        return stmt.where(tenant_col.is_(None))
    return stmt.where(or_(tenant_col == tenant_id, tenant_col.is_(None)))


def _pipeline_cursors(
    session: Session, *, project_id: uuid.UUID, mapping_ids: list[uuid.UUID]
) -> dict[tuple[uuid.UUID, uuid.UUID], uuid.UUID]:
    """(mapping, table) -> the transaction a live pipeline's mapping step has read up to."""
    if not mapping_ids:
        return {}
    rows = session.exec(
        select(
            col(DataTableReadCursor.consumer_id),
            col(DataTableReadCursor.datatable_id),
            col(DataTableReadCursor.transaction_id),
        )
        .where(col(DataTableReadCursor.project_id) == project_id)
        .where(col(DataTableReadCursor.consumer_kind) == CONSUMER_OBSERVATION_MAPPING)
        .where(col(DataTableReadCursor.consumer_id).in_(mapping_ids))
        .where(col(DataTableReadCursor.transaction_id).is_not(None))
    ).all()
    return {
        (consumer_id, datatable_id): transaction_id
        for consumer_id, datatable_id, transaction_id in rows
        if transaction_id is not None
    }


def _latest_profiles(
    session: Session,
    *,
    table_ids: list[uuid.UUID],
) -> dict[uuid.UUID, TabularOntologyProfile]:
    if not table_ids:
        return {}
    rows = session.scalars(
        select(TabularOntologyProfile)
        .where(col(TabularOntologyProfile.datatable_id).in_(table_ids))
        .distinct(col(TabularOntologyProfile.datatable_id))
        .order_by(
            col(TabularOntologyProfile.datatable_id),
            col(TabularOntologyProfile.captured_at).desc(),
            col(TabularOntologyProfile.id).desc(),
        )
    ).all()
    return {row.datatable_id: row for row in rows}


def _latest_runs(
    session: Session,
    *,
    mapping_ids: list[uuid.UUID],
) -> tuple[
    dict[uuid.UUID, TabularOntologyMaterializationRun],
    dict[uuid.UUID, TabularOntologyMaterializationRun],
]:
    if not mapping_ids:
        return {}, {}
    latest_stmt = (
        select(TabularOntologyMaterializationRun)
        .where(col(TabularOntologyMaterializationRun.mapping_id).in_(mapping_ids))
        .distinct(col(TabularOntologyMaterializationRun.mapping_id))
        .order_by(
            col(TabularOntologyMaterializationRun.mapping_id),
            col(TabularOntologyMaterializationRun.started_at).desc(),
            col(TabularOntologyMaterializationRun.id).desc(),
        )
    )
    latest_any = {row.mapping_id: row for row in session.scalars(latest_stmt).all()}
    latest_success_stmt = latest_stmt.where(
        col(TabularOntologyMaterializationRun.status).in_(_SUCCESS_STATUSES)
    )
    latest_success = {row.mapping_id: row for row in session.scalars(latest_success_stmt).all()}
    return latest_any, latest_success


def _latest_projection_runs(
    session: Session,
    *,
    project_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
    asset_refs: list[tuple[str, uuid.UUID]],
) -> dict[tuple[str, uuid.UUID], OntologyProjectionRun]:
    if not asset_refs:
        return {}
    # Selection rule (kept from the Python dedupe this replaces): per asset,
    # prefer the newest run without a source locator (a whole-asset run);
    # only when every run is locator-scoped fall back to the newest run.
    # ``source_locator`` is JSONB with ``none_as_null=False``, so a Python
    # ``None`` is stored as JSON null — treat SQL NULL and JSON null alike,
    # exactly as the old ``row.source_locator is None`` check did.
    locator_absent = or_(
        col(OntologyProjectionRun.source_locator).is_(None),
        func.jsonb_typeof(col(OntologyProjectionRun.source_locator)) == "null",
    )
    sources = (
        values(column("asset_kind", String), column("asset_id", Uuid), name="requested_sources")
        .data(asset_refs)
        .cte()
    )

    def newest(*, whole_source: bool) -> ScalarSelect:
        candidates = []
        for scope in (tenant_id, None) if tenant_id is not None else (None,):
            probe = select(
                col(OntologyProjectionRun.id), col(OntologyProjectionRun.started_at)
            ).where(
                OntologyProjectionRun.project_id == project_id,
                OntologyProjectionRun.tenant_id == scope,
                exact_branch_scope_clause(OntologyProjectionRun),
                OntologyProjectionRun.source_asset_kind == sources.c.asset_kind,
                OntologyProjectionRun.source_asset_id == sources.c.asset_id,
            )
            if whole_source:
                probe = probe.where(locator_absent)
            candidates.append(
                probe.order_by(
                    col(OntologyProjectionRun.started_at).desc(),
                    col(OntologyProjectionRun.id).desc(),
                )
                .limit(1)
                .correlate(sources)
            )
        newest_per_tenant = union_all(*candidates).subquery()
        return (
            select(newest_per_tenant.c.id)
            .order_by(newest_per_tenant.c.started_at.desc(), newest_per_tenant.c.id.desc())
            .limit(1)
            .scalar_subquery()
        )

    # Keep tenant and legacy-NULL probes separate so the existing source index
    # can seek newest-first. The fallback runs only if no whole-source run exists.
    identifiers = (
        select(func.coalesce(newest(whole_source=True), newest(whole_source=False)).label("id"))
        .select_from(sources)
        .cte("latest_projection_run_ids")
        .prefix_with("MATERIALIZED")
    )
    # Hydrate complete metadata only for selected runs, never their history.
    stmt = select(OntologyProjectionRun).where(
        col(OntologyProjectionRun.id).in_(select(identifiers.c.id))
    )
    return {
        (row.source_asset_kind, row.source_asset_id): row for row in session.scalars(stmt).all()
    }
