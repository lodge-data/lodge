"""Mapping retirement and worker-backed purge preview, progress, and cancellation."""

from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlmodel import col, select

from backend.api.auth.tenant_capabilities import require_tenant_capability
from backend.api.deps import get_session, parse_actor, verify_project_access
from backend.api.tabular_ontology.common import (
    _latest_purge_run_payload,
    _mapping_or_404,
    _mapping_read,
    _tenant_filter,
)
from backend.api.tabular_ontology.models import MappingPurgeBody, MappingRetireBody
from backend.core.auth.base import AuthUser
from backend.models.tables.tabular_ontology import TabularOntologyMappingRead
from backend.models.tables.tabular_ontology_purge import (
    TabularOntologyMappingPurgeRun,
    TabularOntologyMappingPurgeRunRead,
)
from backend.modules.ontology.tabular_mapping.purge_runs import (
    enqueue_mapping_purge_run,
    request_mapping_purge_cancellation,
)
from backend.modules.ontology.tabular_mapping.retirement import (
    MappingRetireConfirmationError,
    retire_tabular_mapping,
)
from backend.workers.tabular_mapping_purge import enqueue_tabular_mapping_purge_run

router = APIRouter()


@router.post(
    "/ontology/tabular/mappings/{mapping_id}/retire",
    response_model=TabularOntologyMappingRead,
)
def retire_mapping(
    mapping_id: uuid.UUID,
    body: MappingRetireBody,
    user: AuthUser = Depends(require_tenant_capability("tenant.ontology.manage")),
) -> TabularOntologyMappingRead:
    """Stop an active mapping from materializing; repeat calls return its current state.

    The entities and relationships it already wrote stay. On a branch a Main mapping
    is retired only in the branch until it merges.
    """

    with get_session() as session:
        mapping, table, project = _mapping_or_404(session, mapping_id=mapping_id, user=user)
        try:
            mapping = retire_tabular_mapping(
                session,
                mapping=mapping,
                tenant_id=project.tenant_id,
                actor_id=parse_actor(user),
                confirm_mapping_name=body.confirm_mapping_name,
            )
        except MappingRetireConfirmationError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        session.commit()
        session.refresh(mapping)
        return _mapping_read(
            session,
            mapping=mapping,
            datatable=table,
            project=project,
            latest_purge_run=_latest_purge_run_payload(session, mapping=mapping, project=project),
        )


@router.post(
    "/ontology/tabular/mappings/{mapping_id}/purge-runs",
    response_model=TabularOntologyMappingPurgeRunRead,
)
def create_mapping_purge_run(
    mapping_id: uuid.UUID,
    body: MappingPurgeBody,
    user: AuthUser = Depends(require_tenant_capability("tenant.ontology.manage")),
) -> TabularOntologyMappingPurgeRunRead:
    """Queue a non-mutating preview or exact-name-confirmed purge.

    ``scope=links`` limits the purge to relationships only this mapping supports.
    """

    with get_session() as session:
        mapping, _table, project = _mapping_or_404(session, mapping_id=mapping_id, user=user)
        try:
            run = enqueue_mapping_purge_run(
                session,
                mapping=mapping,
                tenant_id=project.tenant_id,
                actor_id=parse_actor(user),
                dry_run=body.dry_run,
                scope=body.scope,
                confirm_mapping_name=body.confirm_mapping_name,
                preview_run_id=body.preview_run_id,
            )
        except ValueError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        run_id = str(run.id)
        session.commit()
        session.refresh(run)
    if run.status in {"queued", "running"}:
        enqueue_tabular_mapping_purge_run(run_id)
    return TabularOntologyMappingPurgeRunRead.model_validate(run)


@router.get(
    "/ontology/tabular/mapping-purge-runs/{run_id}",
    response_model=TabularOntologyMappingPurgeRunRead,
)
def get_mapping_purge_run(
    run_id: uuid.UUID,
    user: AuthUser = Depends(require_tenant_capability("tenant.ontology.manage")),
) -> TabularOntologyMappingPurgeRunRead:
    with get_session() as session:
        run = session.get(TabularOntologyMappingPurgeRun, run_id)
        if run is None:
            raise HTTPException(status_code=404, detail="Purge run not found")
        verify_project_access(session, run.project_id, user, capability="ontology.build.read")
        return TabularOntologyMappingPurgeRunRead.model_validate(run)


@router.get(
    "/ontology/tabular/mappings/{mapping_id}/purge-runs",
    response_model=list[TabularOntologyMappingPurgeRunRead],
)
def list_mapping_purge_runs(
    mapping_id: uuid.UUID,
    limit: int = Query(default=10, ge=1, le=100),
    user: AuthUser = Depends(require_tenant_capability("tenant.ontology.manage")),
) -> list[TabularOntologyMappingPurgeRunRead]:
    with get_session() as session:
        mapping, _table, project = _mapping_or_404(session, mapping_id=mapping_id, user=user)
        stmt = (
            select(TabularOntologyMappingPurgeRun)
            .where(col(TabularOntologyMappingPurgeRun.mapping_id) == mapping.id)
            .order_by(col(TabularOntologyMappingPurgeRun.created_at).desc())
            .limit(limit)
        )
        rows = session.scalars(
            _tenant_filter(stmt, TabularOntologyMappingPurgeRun, project.tenant_id)
        ).all()
        return [TabularOntologyMappingPurgeRunRead.model_validate(row) for row in rows]


@router.post(
    "/ontology/tabular/mapping-purge-runs/{run_id}/cancel",
    response_model=TabularOntologyMappingPurgeRunRead,
)
def cancel_mapping_purge_run(
    run_id: uuid.UUID,
    user: AuthUser = Depends(require_tenant_capability("tenant.ontology.manage")),
) -> TabularOntologyMappingPurgeRunRead:
    with get_session() as session:
        run = session.get(TabularOntologyMappingPurgeRun, run_id)
        if run is None:
            raise HTTPException(status_code=404, detail="Purge run not found")
        verify_project_access(session, run.project_id, user, capability="ontology.build.read")
        request_mapping_purge_cancellation(session, run=run, actor_id=parse_actor(user))
        session.commit()
        session.refresh(run)
        return TabularOntologyMappingPurgeRunRead.model_validate(run)


__all__ = ["router"]
