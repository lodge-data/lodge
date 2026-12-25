"""Pause and resume a mapping's automatic re-runs; manual runs still work."""

from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, HTTPException
from sqlmodel import Session

from backend.api.auth.tenant_capabilities import require_tenant_capability
from backend.api.deps import get_session, parse_actor
from backend.api.tabular_ontology.common import (
    _latest_purge_run_payload,
    _mapping_or_404,
    _mapping_read,
)
from backend.core.auth.base import AuthUser
from backend.models.projects.projects import Project
from backend.models.tables.data_tables import DataTable
from backend.models.tables.tabular_ontology import (
    TabularOntologyMapping,
    TabularOntologyMappingRead,
)
from backend.modules.ontology.tabular_mapping.refresh_pause import (
    MappingRefreshPauseError,
    set_automatic_refresh_paused,
)

router = APIRouter()


@router.post(
    "/ontology/tabular/mappings/{mapping_id}/pause",
    response_model=TabularOntologyMappingRead,
)
def pause_mapping(
    mapping_id: uuid.UUID,
    user: AuthUser = Depends(require_tenant_capability("tenant.ontology.manage")),
) -> TabularOntologyMappingRead:
    """Stop this mapping's automatic re-runs. Manual runs still work.

    Scheduled refreshes, source-sync triggers, pipeline steps and automatic
    repairs stop, and their runs still waiting in the queue are cancelled. A
    run already in progress finishes. The mapping stays active and keeps its
    outputs. Repeat calls return its current state.
    """

    with get_session() as session:
        mapping, table, project = _mapping_or_404(session, mapping_id=mapping_id, user=user)
        return _set_paused(
            session, mapping, table, project, actor_id=parse_actor(user), paused=True
        )


@router.post(
    "/ontology/tabular/mappings/{mapping_id}/resume",
    response_model=TabularOntologyMappingRead,
)
def resume_mapping(
    mapping_id: uuid.UUID,
    user: AuthUser = Depends(require_tenant_capability("tenant.ontology.manage")),
) -> TabularOntologyMappingRead:
    """Let this mapping's automatic re-runs start again. Repeat calls return its current state."""

    with get_session() as session:
        mapping, table, project = _mapping_or_404(session, mapping_id=mapping_id, user=user)
        return _set_paused(
            session, mapping, table, project, actor_id=parse_actor(user), paused=False
        )


def _set_paused(
    session: Session,
    mapping: TabularOntologyMapping,
    table: DataTable,
    project: Project,
    *,
    actor_id: uuid.UUID | None,
    paused: bool,
) -> TabularOntologyMappingRead:
    try:
        mapping = set_automatic_refresh_paused(
            session,
            mapping=mapping,
            tenant_id=project.tenant_id,
            actor_id=actor_id,
            paused=paused,
        )
    except MappingRefreshPauseError as exc:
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


__all__ = ["router"]
