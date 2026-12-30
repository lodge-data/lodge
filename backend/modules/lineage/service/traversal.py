"""Lineage traversal and pipeline run-output helpers."""

from __future__ import annotations

import uuid
from typing import Any, Optional, cast

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlmodel import Session, SQLModel, col, select

from backend.core.ontology.branch_scope import branch_scope_clause
from backend.models.assets.edges import AssetEdge
from backend.models.pipelines.pipeline_run_outputs import PipelineRunOutput
from backend.models.pipelines.pipeline_runs import PipelineRun
from backend.models.projects.projects import Project
from backend.modules.assets import AssetKind, model_for


def _tenant_filter(stmt, tenant_id: Optional[uuid.UUID]):
    """Narrow a traversal query to one tenant's edges.

    Matches the write-side contract — the dedup key includes
    ``tenant_id`` with ``nulls_not_distinct``, so reads need the
    mirror predicate so two tenants with a coincident UUID never see
    each other's lineage.
    """
    if tenant_id is None:
        stmt = stmt.where(col(AssetEdge.tenant_id).is_(None))
    else:
        stmt = stmt.where(col(AssetEdge.tenant_id) == tenant_id)
    # Inherited Main assets retain their source chain in a branch. Override
    # the ambient exact-edge filter only after explicitly narrowing the read
    # to this tenant and the Main/selected-branch overlay.
    return stmt.where(branch_scope_clause(AssetEdge)).execution_options(
        include_all_project_branches=True
    )


def lineage_endpoint_ids(
    session: Session,
    *,
    asset_kind: AssetKind,
    asset_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
) -> set[uuid.UUID]:
    """Resolve retained source identities without moving their evidence edges."""
    if asset_kind is not AssetKind.ENTITY:
        return {asset_id}
    from backend.modules.ontology.timeseries.resolution_sources import source_owners

    return set(source_owners(session, entity_ids=[asset_id], tenant_id=tenant_id))


def _visible_endpoint(
    edge: AssetEdge, asset_id: uuid.UUID, source_ids: set[uuid.UUID]
) -> AssetEdge:
    updates = {}
    for endpoint in ("upstream", "downstream"):
        if (
            getattr(edge, f"{endpoint}_kind") == AssetKind.ENTITY.value
            and getattr(edge, f"{endpoint}_id") in source_ids
        ):
            updates[f"{endpoint}_id"] = asset_id
    # Detached copies keep ORM flushes from rewriting original attribution.
    return edge.model_copy(update=updates) if updates else edge


def upstream_of(
    session: Session,
    *,
    asset_kind: AssetKind,
    asset_id: uuid.UUID,
    tenant_id: Optional[uuid.UUID] = None,
) -> list[AssetEdge]:
    """All edges whose downstream endpoint is this asset.

    One hop only — callers compose multiple calls for depth > 1
    (depth-limited recursive traversal lands with the lineage API).
    """
    ids = lineage_endpoint_ids(
        session, asset_kind=asset_kind, asset_id=asset_id, tenant_id=tenant_id
    )
    stmt = (
        select(AssetEdge)
        .where(col(AssetEdge.downstream_kind) == asset_kind.value)
        .where(col(AssetEdge.downstream_id).in_(ids))
        .order_by(col(AssetEdge.created_at).asc())
    )
    stmt = _tenant_filter(stmt, tenant_id)
    return [_visible_endpoint(edge, asset_id, ids) for edge in session.scalars(stmt).all()]


def downstream_of(
    session: Session,
    *,
    asset_kind: AssetKind,
    asset_id: uuid.UUID,
    tenant_id: Optional[uuid.UUID] = None,
) -> list[AssetEdge]:
    """All edges whose upstream endpoint is this asset."""
    ids = lineage_endpoint_ids(
        session, asset_kind=asset_kind, asset_id=asset_id, tenant_id=tenant_id
    )
    stmt = (
        select(AssetEdge)
        .where(col(AssetEdge.upstream_kind) == asset_kind.value)
        .where(col(AssetEdge.upstream_id).in_(ids))
        .order_by(col(AssetEdge.created_at).asc())
    )
    stmt = _tenant_filter(stmt, tenant_id)
    return [_visible_endpoint(edge, asset_id, ids) for edge in session.scalars(stmt).all()]


def edge_counts(
    session: Session,
    *,
    asset_kind: AssetKind,
    asset_id: uuid.UUID,
    tenant_id: Optional[uuid.UUID] = None,
) -> tuple[int, int]:
    """How many edges lead into this asset, and how many lead out of it.

    Counted in the database: one table can feed a million records.
    """
    ids = lineage_endpoint_ids(
        session, asset_kind=asset_kind, asset_id=asset_id, tenant_id=tenant_id
    )

    def count(kind: Any, endpoint: Any) -> int:
        stmt = (
            select(sa.func.count())
            .select_from(AssetEdge)
            .where(col(kind) == asset_kind.value)
            .where(col(endpoint).in_(ids))
        )
        return int(session.exec(_tenant_filter(stmt, tenant_id)).one())

    return (
        count(AssetEdge.downstream_kind, AssetEdge.downstream_id),
        count(AssetEdge.upstream_kind, AssetEdge.upstream_id),
    )


def record_run_output(
    session: Session,
    *,
    pipeline_run_id: uuid.UUID,
    asset_kind: AssetKind,
    asset_id: uuid.UUID,
    materialization_event_id: Optional[uuid.UUID] = None,
    tenant_id: Optional[uuid.UUID] = None,
) -> PipelineRunOutput:
    """Record that a pipeline run materialized this asset.

    Idempotent — retried runs that re-emit the same
    ``(run_id, asset_kind, asset_id)`` tuple get a no-op upsert. The
    optional ``materialization_event_id`` lets the event stream
    cross-reference each output back to its emitted event.
    """
    run = _load_pipeline_run(session, pipeline_run_id)
    project = _load_project(session, run.project_id)
    resolved_tenant_id = tenant_id or project.tenant_id
    if resolved_tenant_id is None:
        raise ValueError("pipeline run output tenant_id is required")
    if tenant_id is not None and project.tenant_id is not None and tenant_id != project.tenant_id:
        raise ValueError("pipeline run output tenant_id does not match project")
    _validate_output_asset(
        session,
        asset_kind=asset_kind,
        asset_id=asset_id,
        project_id=run.project_id,
        tenant_id=resolved_tenant_id,
    )

    values = {
        "id": uuid.uuid4(),
        "tenant_id": resolved_tenant_id,
        "pipeline_run_id": pipeline_run_id,
        "asset_kind": asset_kind.value,
        "asset_id": asset_id,
        "materialization_event_id": materialization_event_id,
    }
    insert_stmt = pg_insert(PipelineRunOutput).values(**values)
    # The SET clause references the table's own column (not the class
    # attribute — that renders as a fully-qualified name that confuses
    # the ON CONFLICT DO UPDATE parser).
    target_col = cast(Any, PipelineRunOutput).__table__.c.materialization_event_id
    upsert_stmt = insert_stmt.on_conflict_do_update(
        # Named constraint rather than ``index_elements``: keeps the
        # ON CONFLICT target tied to the unique constraint so renaming
        # any column in the dedup key fails loudly here.
        constraint="uq_pipeline_run_output_run_asset",
        # ``materialization_event_id`` may arrive with a later value on
        # a follow-up call (e.g., the event is published after the run
        # row is persisted). Let it overwrite only when the new value
        # is not NULL so a bare re-emission doesn't clobber a
        # previously-assigned event id.
        set_={
            "materialization_event_id": sa.func.coalesce(
                insert_stmt.excluded.materialization_event_id,
                target_col,
            )
        },
    ).returning(PipelineRunOutput)
    row = session.scalars(upsert_stmt).one()
    # On conflict, Postgres returns the existing row by primary key;
    # SQLAlchemy's identity map hands back the cached Python instance
    # whose column state predates the update. Force a re-read so the
    # caller sees the post-UPDATE value (notably: a newly-populated
    # ``materialization_event_id``).
    session.refresh(row)
    return row


def _load_pipeline_run(session: Session, pipeline_run_id: uuid.UUID) -> PipelineRun:
    run = session.get(PipelineRun, pipeline_run_id)
    if run is None:
        raise ValueError("pipeline run output references missing pipeline run")
    return run


def _load_project(session: Session, project_id: uuid.UUID) -> Project:
    project = session.get(Project, project_id)
    if project is None:
        raise ValueError("pipeline run output references missing project")
    return project


def _validate_output_asset(
    session: Session,
    *,
    asset_kind: AssetKind,
    asset_id: uuid.UUID,
    project_id: uuid.UUID,
    tenant_id: uuid.UUID,
) -> None:
    model = model_for(asset_kind)
    asset = session.get(cast(type[SQLModel], model), asset_id)
    if asset is None:
        raise ValueError("pipeline run output references missing asset")
    if getattr(asset, "project_id", None) != project_id:
        raise ValueError("pipeline run output asset does not match run project")
    asset_tenant_id = getattr(asset, "tenant_id", None)
    if asset_tenant_id is not None and asset_tenant_id != tenant_id:
        raise ValueError("pipeline run output asset tenant_id does not match run")


def runs_that_produced(
    session: Session,
    *,
    asset_kind: AssetKind,
    asset_id: uuid.UUID,
    tenant_id: Optional[uuid.UUID] = None,
) -> list[PipelineRunOutput]:
    """Every ``pipeline_run_output`` row for this asset, newest first.

    ``tenant_id=None`` matches only rows with NULL tenant (the
    legacy single-tenant slice). Multitenant callers MUST pass
    their tenant id or they'll silently see only the pre-migration
    NULL slice.
    """
    stmt = (
        select(PipelineRunOutput)
        .where(col(PipelineRunOutput.asset_kind) == asset_kind.value)
        .where(col(PipelineRunOutput.asset_id) == asset_id)
        .order_by(col(PipelineRunOutput.created_at).desc())
    )
    if tenant_id is None:
        stmt = stmt.where(col(PipelineRunOutput.tenant_id).is_(None))
    else:
        stmt = stmt.where(col(PipelineRunOutput.tenant_id) == tenant_id)
    return list(session.scalars(stmt).all())


__all__ = ["downstream_of", "record_run_output", "runs_that_produced", "upstream_of"]
